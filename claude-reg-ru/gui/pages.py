"""Страницы интерфейса."""

from __future__ import annotations

import csv
import json
import os
import subprocess
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from claude_reg import settings as cfg
from claude_reg.crowmail import CrowMailClient, CrowMailError
from claude_reg.proxy_pool import check_proxy

from .theme import COLORS, FONTS, LOG_COLORS
from .widgets import Card, button, field, hint, section_label, styled_tree

TTL_OPTIONS = {
    "24 часа": 86400,
    "7 дней": 604800,
    "30 дней": 2592000,
    "Бессрочно": 0,
}


class Page(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=COLORS["bg"])
        self.app = app
        self.config = app.config

    def header(self, title: str, subtitle: str) -> None:
        bar = tk.Frame(self, bg=COLORS["bg"])
        bar.pack(fill=tk.X, pady=(0, 12))
        tk.Label(
            bar,
            text=title,
            font=FONTS["title"],
            bg=COLORS["bg"],
            fg=COLORS["text"],
            anchor="w",
        ).pack(fill=tk.X)
        tk.Label(
            bar,
            text=subtitle,
            font=FONTS["body"],
            bg=COLORS["bg"],
            fg=COLORS["muted"],
            anchor="w",
        ).pack(fill=tk.X, pady=(2, 0))

    def nav(self, parent, next_command=None, back_command=None, next_text="Далее →"):
        row = tk.Frame(parent, bg=COLORS["bg"])
        row.pack(fill=tk.X, pady=(18, 0))
        if next_command:
            button(row, next_text, next_command, "primary").pack(side=tk.RIGHT)
        if back_command:
            button(row, "← Назад", back_command, "ghost").pack(
                side=tk.RIGHT, padx=(0, 8)
            )


class MailPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.domains: list[str] = []
        self.build()
        self.load()

    def build(self) -> None:
        self.header(
            "Почта CrowMail",
            "Ящики создаются через CrowMail API — Cloudflare не нужен.",
        )
        card = Card(
            self,
            "Подключение к CrowMail",
            "Домен должен быть в списке разрешённых у CrowMail. API-ключ нужен только "
            "для приватных доменов и необязателен для публичных.",
        )
        card.pack(fill=tk.X)

        self.domain_var = tk.StringVar()
        self.api_key_var = tk.StringVar()

        section_label(card.body, "Домен для адресов")
        row = tk.Frame(card.body, bg=COLORS["card"])
        row.pack(fill=tk.X)
        self.domain_box = ttk.Combobox(
            row,
            textvariable=self.domain_var,
            font=FONTS["body"],
            values=[],
            state="normal",
        )
        self.domain_box.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=4)
        button(row, "Обновить", self.refresh_domains, "ghost").pack(
            side=tk.LEFT, padx=(8, 0)
        )
        hint(card.body, "Список загружается с сервера. Свой домен можно ввести вручную.")

        field(
            card.body,
            "API-ключ CrowMail (dk_…, необязательно)",
            self.api_key_var,
            show="•",
        )

        section_label(card.body, "Срок жизни ящика")
        self.ttl_var = tk.StringVar(value="24 часа")
        ttl_box = ttk.Combobox(
            card.body,
            textvariable=self.ttl_var,
            values=list(TTL_OPTIONS),
            state="readonly",
            font=FONTS["body"],
            width=20,
        )
        ttl_box.pack(anchor="w", ipady=4)

        actions = tk.Frame(card.body, bg=COLORS["card"])
        actions.pack(fill=tk.X, pady=(18, 0))
        button(actions, "Проверить API", self.test_api, "warning").pack(side=tk.LEFT)
        hint(
            card.body,
            "Адрес и пароль ящика придумываются автоматически. Ящик и доступ к нему "
            "сохраняются вместе с результатом.",
        )

        self.nav(self, next_command=lambda: self.app.show("proxy"))

    def load(self) -> None:
        mail = self.config["crowmail"]
        self.domain_var.set(mail.get("domain", "crowmail.sbs"))
        self.api_key_var.set(mail.get("api_key", ""))
        for label, seconds in TTL_OPTIONS.items():
            if seconds == mail.get("ttl"):
                self.ttl_var.set(label)
                break

    def collect(self) -> str | None:
        domain = self.domain_var.get().strip()
        if not domain or "." not in domain:
            return "Укажите домен почты, например crowmail.sbs"
        self.config["crowmail"]["domain"] = domain
        self.config["crowmail"]["api_key"] = self.api_key_var.get().strip()
        self.config["crowmail"]["ttl"] = TTL_OPTIONS.get(self.ttl_var.get(), 86400)
        self.app.persist()
        return None

    def client(self) -> CrowMailClient:
        return CrowMailClient(
            base_url=self.config["crowmail"]["base_url"],
            api_key=self.api_key_var.get().strip(),
        )

    def refresh_domains(self) -> None:
        def work():
            try:
                domains = self.client().get_domains()
                self.app.post(lambda: self._set_domains(domains))
            except CrowMailError as exc:
                self.app.post(lambda: self.app.set_status(f"Домены: {exc}", "error"))

        threading.Thread(target=work, daemon=True).start()

    def _set_domains(self, domains: list[str]) -> None:
        self.domains = domains
        self.domain_box.configure(values=domains)
        if domains and not self.domain_var.get():
            self.domain_var.set(domains[0])
        self.app.set_status(f"Доступно доменов: {len(domains)}", "success")

    def test_api(self) -> None:
        error = self.collect()
        if error:
            messagebox.showerror("Проверка", error)
            return
        self.app.set_status("Проверяю CrowMail API…", "running")

        def work():
            client = self.client()
            try:
                domains = client.get_domains()
                domain = self.domain_var.get().strip()
                if domains and domain not in domains:
                    self.app.post(
                        lambda: self.app.set_status(
                            f"Домен {domain} не в списке сервера", "warning"
                        )
                    )
                box = client.create_mailbox(domain, ttl=3600)
                token = client.get_token(box.address, box.password)
                if box.account_id:
                    client.delete_account(token, box.account_id)
                self.app.post(
                    lambda: self.app.set_status(
                        f"API работает: создан и удалён {box.address}", "success"
                    )
                )
            except CrowMailError as exc:
                self.app.post(lambda: self.app.set_status(f"Ошибка API: {exc}", "error"))

        threading.Thread(target=work, daemon=True).start()


class ProxyPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.build()
        self.refresh()

    def build(self) -> None:
        self.header("Прокси", "Один прокси выдерживает несколько регистраций, лимит настраивается.")

        add_card = Card(
            self,
            "Добавление",
            "Форматы: host:port, user:pass@host:port, socks5://host:port, "
            "http://user:pass@host:port. По одной строке.",
        )
        add_card.pack(fill=tk.X)

        self.entry_var = tk.StringVar()
        add_row = tk.Frame(add_card.body, bg=COLORS["card"])
        add_row.pack(fill=tk.X)
        entry = tk.Entry(
            add_row,
            textvariable=self.entry_var,
            font=FONTS["mono"],
            bg=COLORS["input"],
            relief="flat",
            highlightthickness=1,
            highlightbackground=COLORS["border"],
        )
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        entry.bind("<Return>", lambda _e: self.add_from_entry())
        button(add_row, "Добавить", self.add_from_entry, "primary").pack(
            side=tk.LEFT, padx=(8, 0)
        )
        button(add_row, "Импорт файла", self.import_file, "ghost").pack(
            side=tk.LEFT, padx=(8, 0)
        )

        list_card = Card(self, "Список прокси")
        list_card.pack(fill=tk.BOTH, expand=True, pady=12)

        top = tk.Frame(list_card.body, bg=COLORS["card"])
        top.pack(fill=tk.X, pady=(0, 8))
        self.stats_label = tk.Label(
            top, text="", font=FONTS["body"], bg=COLORS["card"], fg=COLORS["muted"]
        )
        self.stats_label.pack(side=tk.LEFT)

        tk.Label(
            top, text="Лимит использований:", font=FONTS["small"],
            bg=COLORS["card"], fg=COLORS["muted"],
        ).pack(side=tk.RIGHT, padx=(10, 4))
        self.max_var = tk.StringVar(value=str(self.config["proxy"].get("max_uses", 3)))
        spin = tk.Spinbox(
            top, from_=1, to=99, width=4, textvariable=self.max_var,
            font=FONTS["body"], relief="flat", highlightthickness=1,
            highlightbackground=COLORS["border"], command=self.apply_max,
        )
        spin.pack(side=tk.RIGHT)

        tree_wrap = tk.Frame(list_card.body, bg=COLORS["card"])
        tree_wrap.pack(fill=tk.BOTH, expand=True)
        self.tree = styled_tree(tree_wrap, ("Прокси", "Статус", "Использовано"), 9)
        self.tree.column("Прокси", width=380)
        self.tree.column("Статус", width=140)
        self.tree.column("Использовано", width=110, anchor="center")

        actions = tk.Frame(list_card.body, bg=COLORS["card"])
        actions.pack(fill=tk.X, pady=(10, 0))
        button(actions, "Проверить выбранные", self.test_selected, "warning").pack(side=tk.LEFT)
        button(actions, "Проверить все", self.test_all, "ghost").pack(side=tk.LEFT, padx=8)
        button(actions, "Удалить выбранные", self.remove_selected, "danger").pack(side=tk.LEFT)

        self.nav(
            list_card.body,
            next_command=lambda: self.app.show("run"),
            back_command=lambda: self.app.show("mail"),
        )

    def apply_max(self) -> None:
        try:
            value = max(1, int(self.max_var.get()))
        except ValueError:
            value = 3
        self.app.proxy_pool.max_uses = value
        self.config["proxy"]["max_uses"] = value
        self.app.persist()
        self.refresh()

    def add_from_entry(self) -> None:
        text = self.entry_var.get().strip()
        if not text:
            return
        added, errors = self.app.proxy_pool.add_many([text])
        if errors and not added:
            messagebox.showerror("Прокси", "\n".join(errors))
            return
        self.entry_var.set("")
        self.app.persist()
        self.refresh()

    def import_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Файл со списком прокси",
            filetypes=[("Текст", "*.txt"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            messagebox.showerror("Прокси", str(exc))
            return
        added, errors = self.app.proxy_pool.add_many(lines)
        self.app.persist()
        self.refresh()
        message = f"Добавлено: {added}"
        if errors:
            message += f"\nПропущено: {len(errors)}"
        messagebox.showinfo("Импорт", message)

    def refresh(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for index, proxy in enumerate(self.app.proxy_pool.items):
            status = (
                "не проверен" if proxy.alive is None
                else f"работает, {int((proxy.latency or 0) * 1000)} мс" if proxy.alive
                else "недоступен"
            )
            self.tree.insert(
                "", "end", iid=str(index),
                values=(proxy.raw, status, f"{proxy.uses}/{self.app.proxy_pool.max_uses}"),
            )
        stats = self.app.proxy_pool.stats()
        self.stats_label.config(
            text=f"Всего {stats['total']} · свободно {stats['usable']} · "
                 f"исчерпано {stats['used_up']} · не работают {stats['dead']}"
        )

    def _selected(self) -> list[int]:
        return [int(i) for i in self.tree.selection()]

    def remove_selected(self) -> None:
        indexes = self._selected()
        if not indexes:
            return
        self.app.proxy_pool.remove(indexes)
        self.app.persist()
        self.refresh()

    def test_selected(self) -> None:
        self._test(self._selected())

    def test_all(self) -> None:
        self._test(range(len(self.app.proxy_pool.items)))

    def _test(self, indexes) -> None:
        items = [(i, self.app.proxy_pool.items[i]) for i in indexes
                 if 0 <= i < len(self.app.proxy_pool.items)]
        if not items:
            return
        self.app.set_status(f"Проверяю прокси: {len(items)}…", "running")

        def work():
            for index, proxy in items:
                ok, latency, error = check_proxy(proxy)
                proxy.alive, proxy.latency, proxy.last_error = ok, latency, error
                self.app.post(self.refresh)
            self.app.post(lambda: self.app.set_status("Проверка прокси завершена", "success"))
            self.app.persist()

        threading.Thread(target=work, daemon=True).start()


class RunPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.build()

    def build(self) -> None:
        self.header("Запуск", "Параметры пакета и живой лог. Браузер открывается для каждого аккаунта.")

        settings_card = Card(self, "Параметры")
        settings_card.pack(fill=tk.X)

        grid = tk.Frame(settings_card.body, bg=COLORS["card"])
        grid.pack(fill=tk.X)
        self.count_var = tk.StringVar(value=str(self.config["register"].get("count", 1)))
        self.interval_var = tk.StringVar(value=str(self.config["register"].get("interval", 60)))
        self.headless_var = tk.BooleanVar(value=bool(self.config["browser"].get("headless")))
        self.block_var = tk.BooleanVar(value=bool(self.config["browser"].get("block_assets", True)))
        self.stealth_var = tk.BooleanVar(value=bool(self.config["browser"].get("stealth", True)))

        for col, (label, var, width) in enumerate(
            (("Сколько аккаунтов", self.count_var, 8), ("Пауза, сек", self.interval_var, 8))
        ):
            tk.Label(
                grid, text=label, font=FONTS["h2"], bg=COLORS["card"],
                fg=COLORS["text"], anchor="w",
            ).grid(row=0, column=col * 2, sticky="w", padx=(0, 8))
            tk.Entry(
                grid, textvariable=var, width=width, font=FONTS["body"],
                bg=COLORS["input"], relief="flat", highlightthickness=1,
                highlightbackground=COLORS["border"],
            ).grid(row=0, column=col * 2 + 1, sticky="w", padx=(0, 24), ipady=5)

        checks = tk.Frame(settings_card.body, bg=COLORS["card"])
        checks.pack(fill=tk.X, pady=(14, 0))
        self.channel_var = tk.StringVar(
            value={"chrome": "Chrome", "edge": "Edge"}.get(
                self.config["browser"].get("channel", "auto"), "Авто"
            )
        )
        ttk.Combobox(
            checks, textvariable=self.channel_var, values=["Авто", "Chrome", "Edge"],
            state="readonly", width=9, font=FONTS["small"],
        ).pack(side=tk.RIGHT)
        tk.Label(
            checks, text="Браузер:", font=FONTS["small"], bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(side=tk.RIGHT, padx=(10, 4))
        tk.Checkbutton(
            checks, text="Скрытый браузер (headless)", variable=self.headless_var,
            font=FONTS["body"], bg=COLORS["card"], activebackground=COLORS["card"],
            anchor="w",
        ).pack(side=tk.LEFT)
        tk.Checkbutton(
            checks, text="Не грузить CSS и шрифты", variable=self.block_var,
            font=FONTS["body"], bg=COLORS["card"], activebackground=COLORS["card"],
            anchor="w",
        ).pack(side=tk.LEFT, padx=(18, 0))
        tk.Checkbutton(
            checks, text="Антидетект", variable=self.stealth_var,
            font=FONTS["body"], bg=COLORS["card"], activebackground=COLORS["card"],
            anchor="w",
        ).pack(side=tk.LEFT, padx=(18, 0))

        captcha_row = tk.Frame(settings_card.body, bg=COLORS["card"])
        captcha_row.pack(fill=tk.X, pady=(14, 0))
        self.captcha_mode_var = tk.StringVar(
            value="Вручную" if self.config["captcha"].get("mode") == "manual" else "Авто"
        )
        ttk.Combobox(
            captcha_row, textvariable=self.captcha_mode_var, values=["Авто", "Вручную"],
            state="readonly", width=10, font=FONTS["small"],
        ).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(
            captcha_row, text="Капча:", font=FONTS["small"],
            bg=COLORS["card"], fg=COLORS["muted"],
        ).pack(side=tk.LEFT, padx=(0, 8))
        self.captcha_var = tk.StringVar(value=self.config["captcha"].get("api_key", ""))
        tk.Entry(
            captcha_row, textvariable=self.captcha_var, font=FONTS["mono"],
            bg=COLORS["input"], relief="flat", highlightthickness=1,
            highlightbackground=COLORS["border"], show="•",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=4)
        tk.Label(
            captcha_row, text="если Cloudflare не пускает", font=FONTS["small"],
            bg=COLORS["card"], fg=COLORS["muted"],
        ).pack(side=tk.LEFT, padx=(8, 0))

        actions = tk.Frame(settings_card.body, bg=COLORS["card"])
        actions.pack(fill=tk.X, pady=(16, 0))
        self.start_btn = button(actions, "▶ Запустить", self.start, "success")
        self.start_btn.pack(side=tk.LEFT)
        self.stop_btn = button(actions, "■ Остановить", self.stop, "danger", state="disabled")
        self.stop_btn.pack(side=tk.LEFT, padx=8)
        self.captcha_btn = button(actions, "✔ Капча пройдена", self.captcha_done, "warning", state="disabled")
        self.captcha_btn.pack(side=tk.LEFT)

        self.progress = ttk.Progressbar(settings_card.body, mode="determinate", maximum=1)
        self.progress.pack(fill=tk.X, pady=(14, 0))
        self.progress_label = tk.Label(
            settings_card.body, text="Готов к запуску", font=FONTS["small"],
            bg=COLORS["card"], fg=COLORS["muted"], anchor="w",
        )
        self.progress_label.pack(fill=tk.X)

        log_card = Card(self, "Лог")
        log_card.pack(fill=tk.BOTH, expand=True, pady=12)
        wrap = tk.Frame(log_card.body, bg=COLORS["log_bg"])
        wrap.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(
            wrap, height=10, font=FONTS["mono"], bg=COLORS["log_bg"],
            fg=COLORS["log_text"], relief="flat", wrap=tk.WORD, state="disabled",
        )
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        for level, color in LOG_COLORS.items():
            self.log_text.tag_configure(level, foreground=color)

        nav_row = tk.Frame(log_card.body, bg=COLORS["card"])
        nav_row.pack(fill=tk.X, pady=(10, 0))
        button(nav_row, "← Прокси", lambda: self.app.show("proxy"), "ghost").pack(side=tk.LEFT)
        button(nav_row, "Результаты →", lambda: self.app.show("results"), "ghost").pack(side=tk.RIGHT)

    def append(self, level: str, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{datetime.now():%H:%M:%S}] {message}\n", level)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def start(self) -> None:
        if self.app.running:
            return
        error = self.app.mail_page.collect()
        if error:
            messagebox.showerror("Запуск", error)
            return
        try:
            count = int(self.count_var.get())
            interval = int(self.interval_var.get())
            if count < 1 or interval < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Запуск", "Количество и пауза должны быть целыми числами")
            return

        if not messagebox.askyesno(
            "Запуск",
            f"Зарегистрировать {count} аккаунт(ов) с паузой {interval} с?",
        ):
            return

        self.config["register"]["count"] = count
        self.config["register"]["interval"] = interval
        self.config["browser"]["headless"] = self.headless_var.get()
        self.config["browser"]["block_assets"] = self.block_var.get()
        self.config["browser"]["stealth"] = self.stealth_var.get()
        self.config["browser"]["channel"] = {
            "Chrome": "chrome", "Edge": "edge",
        }.get(self.channel_var.get(), "auto")
        self.config["captcha"]["api_key"] = self.captcha_var.get().strip()
        self.config["captcha"]["mode"] = "manual" if self.captcha_mode_var.get() == "Вручную" else "auto"
        self.app.persist()

        self.progress.configure(maximum=count, value=0)
        self.progress_label.config(text=f"0 из {count}")
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.app.show("run")
        self.app.start_engine(count, interval)

    def stop(self) -> None:
        self.app.stop_engine()
        self.stop_btn.config(state="disabled")
        self.progress_label.config(text="Останавливаю…")

    def captcha_prompt(self) -> None:
        self.captcha_btn.config(state="normal")

    def captcha_done(self) -> None:
        self.app.mark_captcha_done()
        self.captcha_btn.config(state="disabled")

    def progress_update(self, done: int, total: int) -> None:
        self.progress.configure(value=done)
        self.progress_label.config(text=f"{done} из {total}")

    def finish(self, ok: int, total: int) -> None:
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.progress_label.config(text=f"Завершено: успешно {ok} из {total}")
        self.app.results_page.reload()


class ResultsPage(Page):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.build()
        self.reload()

    def build(self) -> None:
        self.header("Результаты", "Успешные аккаунты и причины ошибок сохраняются в data/accounts.csv.")

        stats = tk.Frame(self, bg=COLORS["bg"])
        stats.pack(fill=tk.X, pady=(0, 12))
        self.badges = {}
        for key, title, color, soft in (
            ("ok", "Успешно", COLORS["success"], COLORS["success_soft"]),
            ("fail", "Ошибки", COLORS["danger"], COLORS["danger_soft"]),
            ("total", "Всего", COLORS["primary"], COLORS["primary_soft"]),
        ):
            frame = tk.Frame(stats, bg=soft, highlightthickness=0)
            frame.pack(side=tk.LEFT, padx=(0, 10))
            tk.Label(frame, text=title, font=FONTS["small"], bg=soft, fg=color).pack(
                padx=18, pady=(8, 0)
            )
            value = tk.Label(frame, text="0", font=FONTS["title"], bg=soft, fg=color)
            value.pack(padx=18, pady=(0, 8))
            self.badges[key] = value

        card = Card(self, "История")
        card.pack(fill=tk.BOTH, expand=True)
        wrap = tk.Frame(card.body, bg=COLORS["card"])
        wrap.pack(fill=tk.BOTH, expand=True)
        self.tree = styled_tree(
            wrap, ("№", "Почта", "Статус", "Сообщение", "sessionKey", "Время"), 11
        )
        self.tree.column("№", width=40, anchor="center", stretch=False)
        self.tree.column("Почта", width=180)
        self.tree.column("Статус", width=75, anchor="center", stretch=False)
        self.tree.column("Сообщение", width=215)
        self.tree.column("sessionKey", width=130)
        self.tree.column("Время", width=125, stretch=False)

        actions = tk.Frame(card.body, bg=COLORS["card"])
        actions.pack(fill=tk.X, pady=(10, 0))
        button(actions, "Обновить", self.reload, "ghost").pack(side=tk.LEFT)
        button(actions, "Экспорт CSV", self.export_csv, "success").pack(side=tk.LEFT, padx=8)
        button(actions, "Открыть папку", self.open_folder, "ghost").pack(side=tk.LEFT)
        button(actions, "Очистить историю", self.clear, "danger").pack(side=tk.LEFT, padx=8)
        button(actions, "← К запуску", lambda: self.app.show("run"), "ghost").pack(side=tk.RIGHT)

    def records(self) -> list[dict]:
        path = cfg.DATA_DIR / "results.jsonl"
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def reload(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        rows = self.records()
        ok = 0
        for row in rows:
            success = bool(row.get("success"))
            ok += 1 if success else 0
            key = row.get("session_key", "")
            short = f"{key[:10]}…{key[-6:]}" if len(key) > 18 else key or "—"
            self.tree.insert(
                "", "end",
                values=(
                    row.get("index", ""),
                    row.get("email", ""),
                    "успех" if success else "ошибка",
                    row.get("message", ""),
                    short,
                    row.get("created_at", ""),
                ),
            )
        self.badges["ok"].config(text=str(ok))
        self.badges["fail"].config(text=str(len(rows) - ok))
        self.badges["total"].config(text=str(len(rows)))

    def export_csv(self) -> None:
        if not self.records():
            messagebox.showinfo("Экспорт", "Пока нет результатов")
            return
        target = filedialog.asksaveasfilename(
            title="Сохранить результаты",
            defaultextension=".csv",
            initialfile=f"claude-{time.strftime('%Y%m%d-%H%M')}.csv",
            filetypes=[("CSV", "*.csv")],
        )
        if not target:
            return
        with open(target, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(["№", "Почта", "Пароль", "Успех", "Сообщение", "sessionKey", "Время"])
            for row in self.records():
                writer.writerow([
                    row.get("index"), row.get("email"), row.get("password"),
                    "да" if row.get("success") else "нет",
                    row.get("message"), row.get("session_key"), row.get("created_at"),
                ])
        self.app.set_status(f"Экспортировано: {target}", "success")

    def open_folder(self) -> None:
        cfg.ensure_dirs()
        try:
            os.startfile(cfg.DATA_DIR)  # type: ignore[attr-defined]
        except AttributeError:
            subprocess.Popen(["xdg-open", str(cfg.DATA_DIR)])

    def clear(self) -> None:
        if not messagebox.askyesno("Очистка", "Удалить файл истории? Сами аккаунты останутся."):
            return
        for name in ("results.jsonl", "accounts.csv"):
            path = cfg.DATA_DIR / name
            if path.exists():
                path.unlink()
        self.reload()
