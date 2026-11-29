import csv
from collections import Counter

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QComboBox,
    QLabel,
    QFileDialog,
    QMessageBox,
)
from .widgets import button, table, put
from .storage import csv_value


class Report(QWidget):
    def __init__(self, db, resume):
        super().__init__()
        self.db = db
        self.history = QComboBox()
        self.history.currentIndexChanged.connect(self.refresh)
        self.summary = QLabel()
        self.details = table(
            ["Получатель", "Аккаунт", "Отправка", "Удаление", "Подробности"]
        )
        self.send = button("Продолжить очередь", lambda: resume(False))
        self.clean = button("Повторить удаление", lambda: resume(True))
        tools = QHBoxLayout()
        for widget in (
            self.history,
            self.send,
            self.clean,
            button("Экспорт CSV", self.export),
        ):
            tools.addWidget(widget)
        layout = QVBoxLayout(self)
        layout.addLayout(tools)
        layout.addWidget(self.summary)
        layout.addWidget(self.details)
        self.reload()

    def reload(self):
        self.history.clear()
        for row in self.db.execute(
            "SELECT id, datetime(created,'localtime') FROM campaign ORDER BY id DESC"
        ):
            self.history.addItem(f"№ {row[0]} · {row[1]}", row[0])

    def rows(self):
        return self.db.execute(
            "SELECT * FROM delivery WHERE campaign=? ORDER BY sender,name",
            (self.history.currentData(),),
        ).fetchall()

    def refresh(self):
        rows = self.rows()
        self.details.setRowCount(0)
        for index, row in enumerate(rows):
            put(
                self.details,
                index,
                [row[k] for k in ("name", "sender", "status", "cleanup", "detail")],
            )
        self.summary.setText(
            "   ·   ".join(
                f"{k}: {n}" for k, n in Counter(r["status"] for r in rows).items()
            )
            or "Здесь появятся результаты отправки."
        )

    def export(self):
        if self.history.currentData() is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт", "report.csv", "CSV (*.csv)"
        )
        if path:
            try:
                with open(path, "w", newline="", encoding="utf-8-sig") as stream:
                    writer = csv.writer(stream, delimiter=";")
                    writer.writerow(
                        [
                            "ID аккаунта",
                            "Аккаунт",
                            "ID клиента",
                            "Клиент",
                            "Статус",
                            "Удаление",
                            "ID сообщения",
                            "Подробности",
                        ]
                    )
                    for row in self.rows():
                        writer.writerow(
                            [
                                csv_value(row[k])
                                for k in (
                                    "account",
                                    "sender",
                                    "recipient",
                                    "name",
                                    "status",
                                    "cleanup",
                                    "message_id",
                                    "detail",
                                )
                            ]
                        )
            except OSError as exc:
                QMessageBox.warning(self, "Экспорт", str(exc))
