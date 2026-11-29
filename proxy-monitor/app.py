import argparse
import csv
import json
import math
import queue
import signal
import sqlite3
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None

try:
    import monitor
    from settings import address, file_path

    CONFIG = file_path("PROXYMON_SOURCES_FILE", "sources.txt")
    CLEANIP_WEB_URL = address("CLEANIP_WEB_URL", "https://cleanip.io/")
    TWOWHOIS_URL = address("TWOWHOIS_URL", "https://2whois.ru/blacklist/")
except (ValueError, OSError) as error:
    raise SystemExit(f"Настройки приложения: {error}") from None


COLUMNS = (
    ("uri", "Прокси", 220),
    ("status", "Статус", 142),
    ("exit_ip", "Выходной IP", 140),
    ("ms", "мс", 55),
    ("country", "Страна", 85),
    ("city", "Город", 185),
    ("reputation", "Репутация", 200),
    ("checked", "Проверено", 148),
)
STATUS = {
    "up": "Работает",
    "down": "Нет HTTPS-ответа",
    "same_ip": "Совпадает с моим IP",
}


def source_text():
    return CONFIG.read_text(encoding="utf-8-sig") if CONFIG.exists() else ""


def all_sources(text):
    return [*monitor.SOURCES, *monitor.custom_sources(text)]


def local_time(timestamp):
    return (
        datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y %H:%M:%S")
        if timestamp
        else "—"
    )


def reputation(item):
    reports = item["reports"]
    positive = []
    checked = 0
    for name in monitor.LISTS:
        report = reports.get(name)
        if report and not report["error"]:
            checked += 1
            if report["data"]["listed"]:
                positive.append("Tor" if name == "Tor Exit List" else name)
    if positive:
        return "В списке: " + ", ".join(positive)
    return f"Совпадений: 0 из {checked}" if checked else "Нет данных"


def fields(item):
    return [
        item["uri"],
        STATUS.get(item["status"], item["status"]),
        item["exit_ip"] or "",
        "" if item["ms"] is None else item["ms"],
        item["country"],
        item["city"],
        reputation(item),
        local_time(item["checked"]),
    ]


def details(item):
    lines = [
        item["uri"],
        f"{STATUS[item['status']]} · {local_time(item['checked'])}",
        f"Источники прокси: {item['sources']}",
        f"Последняя успешная проверка: {local_time(item['last_up'])}",
    ]
    if not item["exit_ip"]:
        return "\n".join(lines)
    lines.extend(
        [
            f"Фактический выходной IP: {item['exit_ip']} · {item['ms']} мс",
            "Геобазы расходятся по стране или городу." if item["conflict"] else "",
            "",
        ]
    )
    for name in ("MyIP", "2IP", "IPWhois", "CleanIP", *monitor.LISTS):
        report = item["reports"].get(name)
        if not report:
            message = (
                "Нет данных"
                if name == "MyIP" or name in monitor.LISTS
                else "Ожидает запроса"
            )
            lines.append(f"{name} · {message}")
            continue
        data = report["data"]
        if report["error"]:
            lines.append(f"{name} · {report['error']}")
        if "listed" in data:
            label = "есть в списке" if data["listed"] else "совпадений нет"
            lines.append(
                f"{name} · {label} · список от {local_time(data['retrieved'])}"
            )
            continue
        if data:
            place = ", ".join(
                str(data[key]) for key in ("country", "region", "city") if data.get(key)
            )
            lines.append(f"{name} · {place or 'без геоданных'}")
            if data.get("latitude") is not None and data.get("longitude") is not None:
                lines.append(
                    f"    Координаты GeoIP: {data['latitude']}, {data['longitude']}"
                )
            if data.get("asn"):
                lines.append(
                    f"    AS{data['asn']} · {data.get('org') or data.get('isp') or '—'}"
                )
            if data.get("hosting") is not None:
                lines.append(
                    f"    Хостинг по 2IP: {'да' if data['hosting'] else 'нет'}"
                )
            if name == "CleanIP":
                extra = {
                    key: value
                    for key, value in data["report"].items()
                    if key not in ("ip", "location", "network", "report_url", "note")
                }
                if extra:
                    lines.append(json.dumps(extra, ensure_ascii=False, indent=2))
                else:
                    lines.append(
                        "    Для оценки и сигналов CleanIP задайте CLEANIP_API_KEY перед запуском."
                    )
    lines.append(
        "\nГеолокация по IP приблизительная. Отсутствие совпадений относится к проверенным спискам."
    )
    return "\n".join(lines)


class App:
    def __init__(self, root, autostart=True):
        self.root = root
        self.root.title("Монитор прокси")
        self.root.geometry("1180x760")
        self.root.minsize(850, 570)
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.running = False
        self.next_run = None
        self.items = {}
        self.status = tk.StringVar(value="Готов к проверке")
        self.schedule = tk.StringVar()
        self.active = tk.BooleanVar(value=True)
        self.filter = tk.StringVar()
        self.config_text = source_text()
        self.build()
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(250, self.poll)
        if autostart:
            root.after(300, self.start)

    def build(self):
        base = ttk.Frame(self.root, padding=14)
        base.pack(fill="both", expand=True)
        controls = ttk.Frame(base)
        controls.pack(fill="x", pady=(0, 10))
        self.check_button = ttk.Button(
            controls, text="Проверить сейчас", command=self.start
        )
        self.check_button.pack(side="left")
        ttk.Button(controls, text="Источники", command=self.edit_sources).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(controls, text="Экспорт CSV / TXT", command=self.export).pack(
            side="left", padx=8
        )
        ttk.Checkbutton(
            controls, text="Только рабочие", variable=self.active, command=self.refresh
        ).pack(side="left")
        ttk.Entry(controls, textvariable=self.filter, width=26).pack(side="right")
        ttk.Label(controls, text="Поиск").pack(side="right", padx=8)
        self.filter.trace_add("write", lambda *_: self.populate())

        split = ttk.Panedwindow(base, orient="vertical")
        split.pack(fill="both", expand=True)
        table = ttk.Frame(split)
        split.add(table, weight=3)
        self.tree = ttk.Treeview(
            table,
            columns=[key for key, _, _ in COLUMNS],
            show="headings",
            selectmode="browse",
        )
        for key, label, width in COLUMNS:
            self.tree.heading(key, text=label)
            self.tree.column(
                key,
                width=width,
                minwidth=min(55, width),
                stretch=key in ("uri", "city", "reputation"),
            )
        self.tree.tag_configure("conflict", foreground="#8c4600")
        self.tree.bind("<<TreeviewSelect>>", self.show_details)
        self.tree.bind("<Double-1>", lambda _: self.copy_selected())
        self.tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(xscrollcommand=xscroll.set)
        xscroll.grid(row=1, column=0, sticky="ew")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)

        lower = ttk.Notebook(split)
        split.add(lower, weight=2)
        report = ttk.Frame(lower, padding=6)
        logs = ttk.Frame(lower, padding=6)
        lower.add(report, text="Проверка IP")
        lower.add(logs, text="Журнал")
        actions = ttk.Frame(report)
        actions.pack(fill="x", pady=(0, 4))
        ttk.Button(actions, text="Копировать прокси", command=self.copy_selected).pack(
            side="left"
        )
        ttk.Button(
            actions, text="CleanIP", command=lambda: self.open_report("cleanip")
        ).pack(side="left", padx=6)
        ttk.Button(
            actions,
            text="2whois · чёрные списки",
            command=lambda: self.open_report("2whois"),
        ).pack(side="left")
        self.detail = self.text_box(report, 10)
        self.log = self.text_box(logs, 10)
        footer = ttk.Frame(base)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Label(footer, textvariable=self.status).pack(side="left")
        ttk.Label(footer, textvariable=self.schedule).pack(side="right")

    @staticmethod
    def text_box(parent, height):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        widget = tk.Text(
            frame, height=height, wrap="word", state="disabled", padx=8, pady=6
        )
        scrollbar = ttk.Scrollbar(frame, command=widget.yview)
        widget.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        widget.pack(side="left", fill="both", expand=True)
        return widget

    def edit_sources(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Источники прокси")
        dialog.transient(self.root)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="Встроенные списки — Proxifly, ProxyScrape и TheSpeedX.\n"
            "Добавьте ссылки по одной на строку. Перед ссылкой можно указать тип, например socks5 https://example.org/list.txt.\n"
            "Для адресов без схемы по умолчанию используется HTTP.",
            wraplength=610,
        ).pack(anchor="w", pady=(0, 10))
        edit = tk.Text(frame, width=76, height=11)
        edit.insert("1.0", self.config_text)
        edit.pack(fill="both", expand=True)

        def save():
            new_text = edit.get("1.0", "end-1c")
            try:
                all_sources(new_text)
                CONFIG.parent.mkdir(parents=True, exist_ok=True)
                temp = CONFIG.with_suffix(".tmp")
                temp.write_text(new_text, encoding="utf-8")
                temp.replace(CONFIG)
            except (ValueError, OSError) as error:
                messagebox.showerror("Источники", str(error), parent=dialog)
                return
            self.config_text = new_text
            dialog.destroy()

        ttk.Button(frame, text="Сохранить", command=save).pack(anchor="e", pady=(8, 0))

    def selected(self):
        selected = self.tree.selection()
        return self.items.get(selected[0]) if selected else None

    def refresh(self):
        self.items = {item["uri"]: item for item in monitor.snapshot(self.active.get())}
        self.populate()

    def populate(self):
        selected = self.tree.selection()
        rows = self.tree.get_children()
        if rows:
            self.tree.delete(*rows)
        query = self.filter.get().strip().casefold()
        for uri, item in self.items.items():
            values = fields(item)
            if query in " ".join(map(str, values)).casefold():
                self.tree.insert(
                    "",
                    "end",
                    iid=uri,
                    values=values,
                    tags=("conflict",) if item["conflict"] else (),
                )
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        self.show_details()

    def show_details(self, _event=None):
        item = self.selected()
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert(
            "1.0", details(item) if item else "Выберите прокси в таблице."
        )
        self.detail.configure(state="disabled")

    def copy_selected(self):
        item = self.selected()
        if item:
            self.root.clipboard_clear()
            self.root.clipboard_append(item["uri"])

    def open_report(self, name):
        item = self.selected()
        if not item or not item["exit_ip"]:
            return
        if name == "cleanip":
            webbrowser.open(CLEANIP_WEB_URL.rstrip("/") + "/" + item["exit_ip"])
        else:
            self.root.clipboard_clear()
            self.root.clipboard_append(item["exit_ip"])
            webbrowser.open(TWOWHOIS_URL)

    def export(self):
        path = filedialog.asksaveasfilename(
            parent=self.root,
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv"), ("Рабочие прокси", "*.txt")],
        )
        if not path:
            return
        items = [self.items[uri] for uri in self.tree.get_children()]
        try:
            if Path(path).suffix.lower() == ".txt":
                urls = "".join(
                    item["uri"] + "\n" for item in items if item["status"] == "up"
                )
                Path(path).write_text(urls, encoding="utf-8")
                return
            with open(path, "w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file, delimiter=";")
                writer.writerow(
                    [label for _, label, _ in COLUMNS] + ["Источники", "Отчёты"]
                )
                for item in items:
                    report = json.dumps(item["reports"], ensure_ascii=False)
                    row = fields(item) + [item["sources"], report]
                    for index, value in enumerate(row):
                        if isinstance(value, str) and value.lstrip().startswith(
                            ("=", "+", "-", "@")
                        ):
                            row[index] = "'" + value
                    writer.writerow(row)
        except OSError as error:
            messagebox.showerror("Экспорт", str(error), parent=self.root)

    def start(self):
        if self.running:
            return
        try:
            sources = all_sources(self.config_text)
        except ValueError as error:
            self.status.set(str(error))
            self.next_run = time.monotonic() + monitor.INTERVAL
            return
        self.running = True
        self.next_run = time.monotonic() + monitor.INTERVAL
        self.check_button.configure(state="disabled")
        self.status.set("Загрузка списков и проверка прокси…")

        def work():
            try:
                monitor.run_cycle(sources, self.events.put, self.stop)
            except Exception as error:
                self.events.put("Ошибка цикла: " + monitor.describe_error(error))
            finally:
                self.events.put(None)

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        for _ in range(50):
            try:
                message = self.events.get_nowait()
            except queue.Empty:
                break
            if message is None:
                self.running = False
                self.check_button.configure(state="normal")
                self.refresh()
                count = sum(item["status"] == "up" for item in self.items.values())
                self.status.set(
                    f"Работают по последней проверке: {count} · подробнее в журнале"
                )
                if self.stop.is_set():
                    self.root.destroy()
                    return
                continue
            self.log.configure(state="normal")
            self.log.insert("end", f"{datetime.now():%H:%M:%S}  {message}\n")
            if int(self.log.index("end-1c").split(".")[0]) > 500:
                self.log.delete("1.0", "51.0")
            self.log.see("end")
            self.log.configure(state="disabled")
            if not self.stop.is_set():
                self.status.set(message)
        if self.next_run:
            remaining = max(0, math.ceil(self.next_run - time.monotonic()))
            self.schedule.set(
                f"Следующий запуск через {remaining // 60:02d}:{remaining % 60:02d}"
            )
            if remaining == 0 and not self.running and not self.stop.is_set():
                self.start()
        self.root.after(250, self.poll)

    def close(self):
        if self.running:
            self.stop.set()
            self.status.set("Завершение текущей группы запросов…")
        else:
            self.root.destroy()


def run_console(once):
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())

    def log(message):
        print(message, flush=True)

    try:
        while not stop.is_set():
            started = time.monotonic()
            try:
                monitor.run_cycle(all_sources(source_text()), log, stop)
            except (ValueError, OSError, sqlite3.Error) as error:
                log("Ошибка цикла: " + monitor.describe_error(error))
                if once:
                    raise SystemExit(1)
            if once:
                return
            elapsed = time.monotonic() - started
            stop.wait(max(0, monitor.INTERVAL - elapsed))
    except KeyboardInterrupt:
        return


def main():
    parser = argparse.ArgumentParser(description="Монитор общедоступных прокси")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="один цикл в консоли")
    mode.add_argument(
        "--watch", action="store_true", help="циклы каждые 30 минут в консоли"
    )
    options = parser.parse_args()
    if options.once or options.watch:
        run_console(options.once)
        return
    if tk is None:
        parser.error("Для окна нужен Tkinter. Для консоли укажите --watch или --once.")
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
