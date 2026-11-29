"""Простой Telegram-бот на long polling для управления регистратором."""

from __future__ import annotations

import html
import time
from pathlib import Path
from typing import Callable

import requests

from . import settings as cfg
from .control import Controller

API = "https://api.telegram.org/bot{token}/{method}"

HELP = (
    "Регистратор Claude\n\n"
    "/run 3 60 — запустить 3 аккаунта с паузой 60 с\n"
    "/stop — остановить\n"
    "/status — состояние\n"
    "/log — последние строки\n"
    "/shot — скриншот браузера\n"
    "/done — отметить ручную капчу пройденной\n"
)


class TelegramBot:
    def __init__(self, controller: Controller, token: str, allowed: list[int]):
        self.controller = controller
        self.token = token
        self.allowed = set(allowed)
        self.offset = 0
        self.chat_id: int | None = None

    # --- API ------------------------------------------------------------
    def _call(self, method: str, **kwargs):
        try:
            response = requests.post(
                API.format(token=self.token, method=method), timeout=40, **kwargs
            )
            return response.json()
        except requests.RequestException:
            return {"ok": False}

    def send(self, text: str, keyboard: dict | None = None) -> None:
        targets = self.allowed or ([self.chat_id] if self.chat_id else [])
        for user in targets:
            payload = {"text": text[:3900], "chat_id": user}
            if keyboard:
                payload["reply_markup"] = keyboard
            self._call("sendMessage", json=payload)

    def send_photo(self, path: str, caption: str) -> None:
        if not path or not Path(path).exists():
            self.send(caption)
            return
        targets = self.allowed or ([self.chat_id] if self.chat_id else [])
        for user in targets:
            data = {"caption": caption[:900], "chat_id": user}
            with open(path, "rb") as handle:
                self._call("sendPhoto", data=data, files={"photo": handle})

    # --- события --------------------------------------------------------
    def notify(self, level: str, message: str, screenshot: str | None) -> None:
        if level == "captcha":
            label = "Cloudflare" if message == "cloudflare" else "hCaptcha"
            keyboard = {
                "inline_keyboard": [
                    [{"text": "✔ Я прошёл капчу", "callback_data": "captcha_done"}]
                ]
            }
            self.send(
                f"⚠️ Нужно пройти {label} в браузере.\nПосле прохождения нажмите кнопку.",
                keyboard,
            )
            self.send_photo(screenshot or "", f"Капча: {label}")
            return
        icon = {"warning": "⚠️", "error": "❌", "success": "✅"}.get(level, "•")
        self.send(f"{icon} {message}")

    # --- команды --------------------------------------------------------
    def allowed_user(self, user_id: int) -> bool:
        return not self.allowed or user_id in self.allowed

    def handle(self, update: dict) -> None:
        callback = update.get("callback_query")
        if callback:
            user_id = callback["from"]["id"]
            if not self.allowed_user(user_id):
                return
            if callback.get("data") == "captcha_done":
                self.controller.mark_captcha_done()
                self._call("answerCallbackQuery", json={"callback_query_id": callback["id"]})
                self.send("Принято, продолжаю")
            return

        message = update.get("message") or {}
        text = (message.get("text") or "").strip()
        chat_id = (message.get("chat") or {}).get("id")
        user_id = (message.get("from") or {}).get("id")
        if not text or not chat_id:
            return
        self.chat_id = chat_id
        if not self.allowed_user(user_id):
            self._call("sendMessage", json={"chat_id": chat_id, "text": "Нет доступа"})
            return

        parts = text.split()
        command = parts[0].lower().split("@")[0]

        if command in ("/start", "/help"):
            reply = HELP
        elif command == "/status":
            reply = self.controller.status()
        elif command == "/log":
            reply = self.controller.tail()
        elif command == "/stop":
            reply = self.controller.stop()
        elif command == "/done":
            reply = self.controller.mark_captcha_done()
        elif command == "/shot":
            shot = self._screenshot()
            if shot:
                self._call("sendMessage", json={"chat_id": chat_id, "text": "Скриншот:"})
                self.send_photo(shot, "Текущий экран")
                return
            reply = "Скриншот недоступен"
        elif command == "/run":
            try:
                count = int(parts[1]) if len(parts) > 1 else 1
                interval = int(parts[2]) if len(parts) > 2 else 60
            except ValueError:
                reply = "Формат: /run 3 60"
            else:
                reply = self.controller.start(count, interval)
        else:
            reply = "Неизвестная команда\n\n" + HELP

        self._call(
            "sendMessage",
            json={"chat_id": chat_id, "text": reply[:3900], "parse_mode": "HTML"},
        )

    def _screenshot(self) -> str:
        engine = self.controller.engine
        driver = getattr(engine, "driver", None) if engine else None
        if not driver:
            return ""
        cfg.ensure_dirs()
        path = cfg.SCREENSHOT_DIR / f"bot-{int(time.time())}.png"
        try:
            driver.save_screenshot(str(path))
            return str(path)
        except Exception:  # noqa: BLE001
            return ""

    # --- цикл -----------------------------------------------------------
    def run(self) -> None:
        print("Бот запущен")
        while True:
            try:
                response = requests.get(
                    API.format(token=self.token, method="getUpdates"),
                    params={"offset": self.offset, "timeout": 30},
                    timeout=45,
                ).json()
            except requests.RequestException:
                time.sleep(3)
                continue
            for update in response.get("result", []):
                self.offset = update["update_id"] + 1
                try:
                    self.handle(update)
                except Exception as exc:  # noqa: BLE001
                    print("Ошибка обработки:", exc)
