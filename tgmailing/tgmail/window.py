import asyncio
import logging
import re
import threading
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QMainWindow,
    QWidget,
    QLabel,
    QLineEdit,
    QTextEdit,
    QTabWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QFileDialog,
    QCheckBox,
    QMessageBox,
)
from .delivery import run_campaign
from .discovery import scan
from .report import Report
from .storage import database, PENDING
from .telegram import ConnectionSettings, socks5_settings, explain
from .widgets import button, table, put

log = logging.getLogger("tgmail")


class Worker(QThread):
    progress = pyqtSignal(str, object)

    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.stop = threading.Event()

    def run(self):
        try:
            asyncio.run(self.operation(self.stop, self.progress.emit))
        except Exception as exc:
            log.error("worker.failed %s", type(exc).__name__)
            self.progress.emit("note", explain(exc))


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TgMailing")
        self.resize(980, 760)
        self.db = database()
        self.paths = []
        self.rows = {}
        self.indexes = {}
        self.accounts = {}
        self.worker = None
        self.closing = False
        page = QWidget()
        page.setObjectName("page")
        self.setCentralWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 12, 18, 12)
        title = QLabel("TgMailing")
        title.setObjectName("title")
        layout.addWidget(title)
        self.setup_connection(layout)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.setup_recipients()
        self.account_table = table(["Файл сессии", "Результат"])
        self.tabs.addTab(self.account_table, "Аккаунты")
        self.report = Report(self.db, self.resume)
        self.tabs.addTab(self.report, "Отчёт")
        self.statusBar().showMessage(
            "Выберите файлы сессий или папку и укажите данные Telegram API."
        )

    def setup_connection(self, layout):
        panel = QWidget()
        self.panel = panel
        form = QGridLayout(panel)
        form.setContentsMargins(0, 0, 0, 0)
        self.source = QLineEdit()
        self.source.setReadOnly(True)
        self.source.setPlaceholderText("Файлы .session Telethon или Pyrogram")
        form.addWidget(self.source, 0, 0, 1, 4)
        form.addWidget(button("Файлы…", self.files), 0, 4)
        form.addWidget(button("Папка…", self.folder), 0, 5)
        self.api_id, self.api_hash = QLineEdit(), QLineEdit()
        self.api_hash.setEchoMode(QLineEdit.EchoMode.Password)
        self.proxy = QCheckBox("SOCKS5")
        for i, field in enumerate(
            (
                QLabel("API ID"),
                self.api_id,
                QLabel("API Hash"),
                self.api_hash,
                self.proxy,
            )
        ):
            form.addWidget(field, 1, i)
        self.proxy_fields = QWidget()
        proxy_layout = QHBoxLayout(self.proxy_fields)
        proxy_layout.setContentsMargins(0, 0, 0, 0)
        self.proxy_edits = []
        for hint in ("Хост", "Порт", "Логин", "Пароль"):
            field = QLineEdit()
            field.setPlaceholderText(hint)
            self.proxy_edits.append(field)
            proxy_layout.addWidget(field)
        self.proxy_edits[-1].setEchoMode(QLineEdit.EchoMode.Password)
        proxy_layout.addWidget(
            button("Проверить прокси", lambda: self.start_scan(True))
        )
        form.addWidget(self.proxy_fields, 2, 0, 1, 6)
        self.proxy_fields.hide()
        self.proxy.toggled.connect(self.proxy_fields.setVisible)
        form.addWidget(
            button("Сканировать", lambda: self.start_scan(False), True), 1, 5
        )
        layout.addWidget(panel)
        self.stop_button = button("Остановить", self.stop)
        self.statusBar().addPermanentWidget(self.stop_button)
        self.stop_button.setEnabled(False)

    def setup_recipients(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.tabs.addTab(page, "Получатели")
        tools = QHBoxLayout()
        self.count = QLabel()
        self.people = table(["Получатель", "Рабочий аккаунт", "Источник"])
        self.people.itemSelectionChanged.connect(self.count_selected)
        tools.addWidget(self.count)
        tools.addStretch()
        tools.addWidget(button("Выбрать всех", self.people.selectAll))
        tools.addWidget(button("Снять выбор", self.people.clearSelection))
        layout.addLayout(tools)
        layout.addWidget(self.people, 1)
        layout.addWidget(QLabel("Сообщение"))
        self.body = QTextEdit()
        self.body.setPlaceholderText("Введите текст для выбранных получателей…")
        self.body.setMaximumHeight(100)
        layout.addWidget(self.body)
        bottom = QHBoxLayout()
        self.cleanup = QCheckBox("После отправки удалить копию только у меня")
        pref = self.db.execute(
            "SELECT value FROM preference WHERE name='delete_copy'"
        ).fetchone()
        self.cleanup.setChecked(bool(pref[0]) if pref else False)
        self.cleanup.toggled.connect(self.save_preference)
        bottom.addWidget(self.cleanup)
        bottom.addStretch()
        self.send = button("Проверить и отправить", self.new_campaign, True)
        bottom.addWidget(self.send)
        layout.addLayout(bottom)
        self.count_selected()

    def save_preference(self, enabled):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO preference VALUES ('delete_copy',?)", (enabled,)
            )

    def count_selected(self):
        self.count.setText(
            f"Получателей: {self.people.rowCount()}   ·   Выбрано: {len(self.people.selectionModel().selectedRows())}"
        )

    def choose(self, paths):
        self.paths = sorted(set(Path(p).resolve() for p in paths))
        self.source.setText(
            f"Файлов: {len(self.paths)}"
            + (f"   ·   {self.paths[0]}" if self.paths else "")
        )
        self.clear_results()

    def folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка с сессиями")
        if folder:
            self.choose(Path(folder).glob("*.session"))

    def files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Импорт сессий", "", "Telegram (*.session)"
        )
        if files:
            self.choose(files)

    def settings(self):
        try:
            api_id = int(self.api_id.text().strip())
            token = self.api_hash.text().strip()
            if not 0 < api_id < 2**31 or not re.fullmatch("[0-9a-fA-F]{32}", token):
                raise ValueError
        except ValueError:
            self.warn(
                "Введите числовой API ID и 32-значный шестнадцатеричный API Hash."
            )
            return
        try:
            proxy = (
                socks5_settings(*(f.text() for f in self.proxy_edits))
                if self.proxy.isChecked()
                else None
            )
            return ConnectionSettings(api_id, token, proxy)
        except ValueError as exc:
            self.warn(str(exc))

    def warn(self, message):
        QMessageBox.warning(self, "TgMailing", message)

    def clear_results(self):
        self.rows.clear()
        self.indexes.clear()
        self.accounts.clear()
        self.people.setRowCount(0)
        self.account_table.setRowCount(0)
        self.count_selected()

    def start_scan(self, probe):
        if not self.paths:
            self.warn("Выберите хотя бы один файл .session.")
            return
        settings = self.settings()
        if settings:
            if probe:
                self.tabs.setCurrentWidget(self.account_table)
            else:
                self.clear_results()
            self.start(
                lambda stop, emit: scan(self.paths, settings, stop, emit, probe),
                "Проверка прокси" if probe else "Сканирование",
            )

    def start(self, operation, title):
        self.last_note = ""
        self.job = title
        self.worker = Worker(operation)
        self.worker.progress.connect(self.on_event)
        self.worker.finished.connect(self.finished)
        for widget in (self.panel, self.send, self.report.send, self.report.clean):
            widget.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.statusBar().showMessage(title + "…")
        log.info("Начато: %s", title)
        self.worker.start()

    def stop(self):
        if self.worker:
            self.worker.stop.set()
            self.statusBar().showMessage("Завершается текущий запрос…")

    def finished(self):
        stopped = self.worker.stop.is_set()
        self.worker.deleteLater()
        self.worker = None
        log.info("Завершено: %s stopped=%s", self.job, stopped)
        if self.closing:
            self.close()
            return
        for widget in (self.panel, self.send, self.report.send, self.report.clean):
            widget.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.statusBar().showMessage(
            "Остановлено" if stopped else self.last_note or f"{self.job} завершено"
        )
        if self.job == "Сканирование" and not self.rows:
            self.tabs.setCurrentWidget(self.account_table)
        self.report.refresh()

    def on_event(self, kind, data):
        if kind == "recipients":
            for row in data:
                key = row[0]
                if key in self.rows and self.rows[key][2] != row[2]:
                    continue
                index = self.indexes.setdefault(key, len(self.indexes))
                self.rows[key] = row
                put(self.people, index, (row[1], row[3], row[-1]))
            self.count_selected()
        elif kind == "account":
            path, state = data
            index = self.accounts.setdefault(path, len(self.accounts))
            put(self.account_table, index, (path, state))
        elif kind == "note":
            self.last_note = data
            self.statusBar().showMessage(data)
        elif kind == "refresh" and self.report.history.currentData() == data:
            self.report.refresh()

    def new_campaign(self):
        selected = {item.row() for item in self.people.selectionModel().selectedRows()}
        recipients = [
            self.rows[key] for key, index in self.indexes.items() if index in selected
        ]
        body = self.body.toPlainText()
        if not recipients or not body.strip() or len(body.encode("utf-16-le")) > 8192:
            self.warn(
                "Выберите получателей и введите сообщение длиной до 4096 единиц UTF-16."
            )
            return
        settings = self.settings()
        if not settings:
            return
        cleanup = self.cleanup.isChecked()
        detail = "Удалить копию только у меня" if cleanup else "Сохранить копию у меня"
        answer = QMessageBox(self)
        answer.setWindowTitle("Подтверждение")
        from PyQt6.QtCore import Qt

        answer.setTextFormat(Qt.TextFormat.PlainText)
        answer.setText(
            f"Отправить выбранным получателям ({len(recipients)})?\n{detail}\n\n{body[:400]}"
        )
        answer.setDetailedText("\n".join(f"{r[1]} · {r[3]}" for r in recipients))
        answer.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        answer.setDefaultButton(QMessageBox.StandardButton.No)
        if answer.exec() != QMessageBox.StandardButton.Yes:
            return
        with self.db:
            campaign = self.db.execute(
                "INSERT INTO campaign (body,delete_copy) VALUES (?,?)", (body, cleanup)
            ).lastrowid
            self.db.executemany(
                """INSERT INTO delivery
                (campaign,recipient,name,account,sender,session,access_hash,status)
                VALUES (?,?,?,?,?,?,?,?)""",
                [(campaign, *r[:-1], PENDING) for r in recipients],
            )
        self.report.reload()
        self.tabs.setCurrentWidget(self.report)
        self.start(
            lambda stop, emit: run_campaign(campaign, settings, stop, emit, False),
            "Отправка",
        )

    def resume(self, cleanup):
        campaign = self.report.history.currentData()
        if campaign is None:
            return
        settings = self.settings()
        if settings:
            action = "Повторить удаление копий" if cleanup else "Продолжить отправку"
            if (
                QMessageBox.question(
                    self,
                    "Подтверждение",
                    f"{action} для очереди № {campaign}?",
                    defaultButton=QMessageBox.StandardButton.No,
                )
                == QMessageBox.StandardButton.Yes
            ):
                self.start(
                    lambda stop, emit: run_campaign(
                        campaign, settings, stop, emit, cleanup
                    ),
                    action,
                )

    def closeEvent(self, event):
        if self.worker:
            self.closing = True
            self.stop()
            event.ignore()
        else:
            self.db.close()
            event.accept()
