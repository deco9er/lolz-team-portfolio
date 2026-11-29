"""Главное окно приложения."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from claude_reg import settings as cfg
from claude_reg.engine import RegistrationEngine
from claude_reg.proxy_pool import ProxyPool

from .pages import MailPage, ProxyPage, ResultsPage, RunPage
from .theme import COLORS, FONTS
from .widgets import ScrollFrame

STEPS = (
    ("mail", "1", "Почта", "CrowMail API"),
    ("proxy", "2", "Прокси", "Список и проверка"),
    ("run", "3", "Запуск", "Параметры и лог"),
    ("results", "4", "Результаты", "Готовые аккаунты"),
)

STATUS_COLORS = {
    "ready": COLORS["muted"],
    "info": COLORS["muted"],
    "running": COLORS["primary"],
    "success": COLORS["success"],
    "warning": COLORS["warning"],
    "error": COLORS["danger"],
}


class App:
    def __init__(self, root: tk.Tk):
        cfg.ensure_dirs()
        self.root = root
        self.config = cfg.load_config()
        self.proxy_pool = ProxyPool.from_config(self.config.get("proxy", {}))
        self.running = False
        self.engine: RegistrationEngine | None = None
        self.events: queue.Queue = queue.Queue()
        self.active_page = ""

        self.setup_window()
        self.build()
        self.show("mail")
        self.apply_proxy_config()
        self.root.after(80, self.drain_events)

    # --- окно -----------------------------------------------------------
    def setup_window(self) -> None:
        self.root.title("Регистратор Claude · CrowMail")
        width, height = 1120, 760
        x = max(20, (self.root.winfo_screenwidth() - width) // 2)
        y = max(20, (self.root.winfo_screenheight() - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self.root.minsize(940, 640)
        self.root.configure(bg=COLORS["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", padding=4)

    def build(self) -> None:
        shell = tk.Frame(self.root, bg=COLORS["bg"])
        shell.pack(fill=tk.BOTH, expand=True)

        sidebar = tk.Frame(shell, bg=COLORS["sidebar"], width=232)
        sidebar.pack(side=tk.LEFT, fill=tk.Y)
        sidebar.pack_propagate(False)

        brand = tk.Frame(sidebar, bg=COLORS["sidebar"])
        brand.pack(fill=tk.X, padx=20, pady=(24, 8))
        tk.Label(
            brand, text="Claude", font=("Segoe UI", 17, "bold"),
            bg=COLORS["sidebar"], fg="white", anchor="w",
        ).pack(fill=tk.X)
        tk.Label(
            brand, text="авторегистратор + CrowMail", font=FONTS["small"],
            bg=COLORS["sidebar"], fg=COLORS["sidebar_muted"], anchor="w",
        ).pack(fill=tk.X)

        tk.Frame(sidebar, bg=COLORS["sidebar_hover"], height=1).pack(
            fill=tk.X, padx=18, pady=14
        )

        self.nav_items: dict[str, dict] = {}
        for key, number, title, subtitle in STEPS:
            item = tk.Frame(sidebar, bg=COLORS["sidebar"], cursor="hand2")
            item.pack(fill=tk.X, padx=12, pady=2)
            circle = tk.Label(
                item, text=number, font=FONTS["button"], width=3,
                bg=COLORS["sidebar_hover"], fg=COLORS["sidebar_text"],
            )
            circle.pack(side=tk.LEFT, padx=(6, 10), pady=8)
            text = tk.Frame(item, bg=COLORS["sidebar"])
            text.pack(side=tk.LEFT, fill=tk.X, expand=True)
            name = tk.Label(
                text, text=title, font=FONTS["h2"], bg=COLORS["sidebar"],
                fg=COLORS["sidebar_text"], anchor="w",
            )
            name.pack(fill=tk.X)
            desc = tk.Label(
                text, text=subtitle, font=FONTS["small"], bg=COLORS["sidebar"],
                fg=COLORS["sidebar_muted"], anchor="w",
            )
            desc.pack(fill=tk.X)

            for widget in (item, circle, text, name, desc):
                widget.bind("<Button-1>", lambda _e, k=key: self.show(k))
                widget.bind("<Enter>", lambda _e, k=key: self.hover(k, True))
                widget.bind("<Leave>", lambda _e, k=key: self.hover(k, False))
            self.nav_items[key] = {
                "frame": item, "circle": circle, "name": name, "desc": desc,
            }

        tk.Label(
            sidebar,
            text="Данные остаются локально\nв папке data",
            font=FONTS["small"],
            bg=COLORS["sidebar"],
            fg=COLORS["sidebar_muted"],
            justify="left",
        ).pack(side=tk.BOTTOM, padx=24, pady=20, anchor="w")

        right = tk.Frame(shell, bg=COLORS["bg"])
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.scroller = ScrollFrame(right)
        self.scroller.pack(fill=tk.BOTH, expand=True)
        self.content = self.scroller.inner

        self.pages = {
            "mail": MailPage(self.content, self),
            "proxy": ProxyPage(self.content, self),
            "run": RunPage(self.content, self),
            "results": ResultsPage(self.content, self),
        }
        self.mail_page = self.pages["mail"]
        self.run_page = self.pages["run"]
        self.results_page = self.pages["results"]

        status = tk.Frame(right, bg=COLORS["card"], height=36)
        status.pack(fill=tk.X)
        status.pack_propagate(False)
        self.status_label = tk.Label(
            status, text="Готово к работе", font=FONTS["small"],
            bg=COLORS["card"], fg=COLORS["muted"], anchor="w",
        )
        self.status_label.pack(side=tk.LEFT, padx=18)
        self.clock = tk.Label(
            status, text="", font=FONTS["small"], bg=COLORS["card"], fg=COLORS["muted"]
        )
        self.clock.pack(side=tk.RIGHT, padx=18)
        self.tick()

    # --- навигация ------------------------------------------------------
    def show(self, key: str) -> None:
        for page in self.pages.values():
            page.pack_forget()
        self.pages[key].pack(fill=tk.BOTH, expand=True, padx=26, pady=22)
        self.active_page = key
        for name, widgets in self.nav_items.items():
            active = name == key
            widgets["frame"].config(bg=COLORS["sidebar_hover"] if active else COLORS["sidebar"])
            for widget in (widgets["circle"], widgets["name"], widgets["desc"]):
                widget.config(
                    bg=COLORS["sidebar_hover"] if active else COLORS["sidebar"]
                )
            widgets["circle"].config(
                bg=COLORS["primary"] if active else COLORS["sidebar_hover"],
                fg="white" if active else COLORS["sidebar_text"],
            )
            widgets["name"].config(fg="white" if active else COLORS["sidebar_text"])

    def hover(self, key: str, entering: bool) -> None:
        if key == self.active_page:
            return
        widgets = self.nav_items[key]
        color = COLORS["sidebar_hover"] if entering else COLORS["sidebar"]
        for widget in (widgets["frame"], widgets["circle"], widgets["name"], widgets["desc"]):
            widget.config(bg=color)

    # --- статус и события ----------------------------------------------
    def set_status(self, message: str, level: str = "info") -> None:
        self.status_label.config(text=message, fg=STATUS_COLORS.get(level, COLORS["muted"]))

    def tick(self) -> None:
        self.clock.config(text=datetime.now().strftime("%d.%m.%Y %H:%M:%S"))
        self.root.after(1000, self.tick)

    def post(self, callback) -> None:
        self.events.put(callback)

    def drain_events(self) -> None:
        try:
            while True:
                self.events.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(80, self.drain_events)

    def emit_from_engine(self, level: str, message: str) -> None:
        self.post(lambda: self.handle_log(level, message))

    def handle_log(self, level: str, message: str) -> None:
        self.run_page.append(level, message)
        self.set_status(message, level)
        if level == "error" and "———" not in message:
            pass

    # --- конфигурация ---------------------------------------------------
    def persist(self) -> None:
        self.config["proxy"] = self.proxy_pool.to_config()
        self.config["proxy"]["max_uses"] = self.proxy_pool.max_uses
        try:
            cfg.save_config(self.config)
        except OSError as exc:
            self.set_status(f"Не удалось сохранить конфиг: {exc}", "error")

    def apply_proxy_config(self) -> None:
        self.config["proxy"] = self.proxy_pool.to_config()
        self.persist()

    # --- запуск ---------------------------------------------------------
    def start_engine(self, count: int, interval: int) -> None:
        self.running = True
        self.engine = RegistrationEngine(
            self.config,
            self.emit_from_engine,
            on_captcha=self.on_captcha,
        )
        self.run_page.progress_update(0, count)

        def work():
            try:
                results = self.engine.run(count, interval)
            except Exception as exc:  # noqa: BLE001
                self.emit_from_engine("error", f"Критическая ошибка: {exc}")
                results = []
            ok = sum(1 for item in results if item.success)
            self.post(lambda: self.finish(ok, len(results)))

        threading.Thread(target=work, daemon=True).start()

    def stop_engine(self) -> None:
        if self.engine:
            self.engine.stop()
        self.set_status("Останавливаю после текущего шага…", "warning")

    def on_captcha(self, kind: str, screenshot: str) -> None:
        label = "Cloudflare" if kind == "cloudflare" else "hCaptcha"

        def update():
            self.run_page.append("warning", f"Нужна ручная капча: {label}. Пройдите в браузере")
            self.run_page.captcha_prompt()
            self.set_status(f"Жду ручного прохождения {label}", "warning")

        self.post(update)

    def mark_captcha_done(self) -> None:
        if self.engine:
            self.engine.mark_captcha_done()
        self.set_status("Отмечено, продолжаю", "info")

    def finish(self, ok: int, total: int) -> None:
        self.running = False
        self.engine = None
        self.run_page.captcha_btn.config(state="disabled")
        self.run_page.finish(ok, total)
        self.set_status(f"Завершено: успешно {ok} из {total}", "success" if ok else "warning")
        self.persist()

    def on_close(self) -> None:
        if self.running:
            if not messagebox.askyesno(
                "Выход", "Регистрация идёт. Остановить и закрыть?"
            ):
                return
            if self.engine:
                self.engine.stop()
        self.persist()
        self.root.destroy()
