"""Общий контроллер запуска для бота и внешних интерфейсов."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from . import settings as cfg
from .engine import AccountResult, RegistrationEngine

Notifier = Callable[[str, str, str | None], None]


class Controller:
    def __init__(self, config: dict | None = None, notify: Notifier | None = None):
        cfg.ensure_dirs()
        self.config = config or cfg.load_config()
        self.notify = notify
        self.engine: RegistrationEngine | None = None
        self.running = False
        self.logs: deque[str] = deque(maxlen=200)
        self.last_results: list[AccountResult] = []
        self._lock = threading.Lock()

    def _emit(self, level: str, message: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} [{level}] {message}"
        self.logs.append(line)
        if self.notify and level in ("warning", "error", "success"):
            self.notify(level, message, None)

    def _on_captcha(self, kind: str, screenshot: str) -> None:
        if self.notify:
            self.notify("captcha", kind, screenshot)

    def start(self, count: int, interval: int) -> str:
        with self._lock:
            if self.running:
                return "Уже выполняется"
            self.running = True
        self.config["register"]["count"] = count
        self.config["register"]["interval"] = interval
        cfg.save_config(self.config)

        self.engine = RegistrationEngine(
            self.config, self._emit, on_captcha=self._on_captcha
        )

        def work():
            try:
                self.last_results = self.engine.run(count, interval)
            except Exception as exc:  # noqa: BLE001
                self._emit("error", f"Критическая ошибка: {exc}")
            finally:
                self.running = False
                self._emit("info", "Работа завершена")

        threading.Thread(target=work, daemon=True).start()
        return f"Запущено: {count} аккаунт(ов), пауза {interval} с"

    def stop(self) -> str:
        if not self.running or not self.engine:
            return "Ничего не выполняется"
        self.engine.stop()
        return "Останавливаю после текущего шага"

    def mark_captcha_done(self) -> str:
        if self.engine:
            self.engine.mark_captcha_done()
            return "Отмечено"
        return "Нет активного запуска"

    def status(self) -> str:
        state = "выполняется" if self.running else "свободен"
        stats = self.engine.proxy_pool.stats() if self.engine else {}
        lines = [f"Состояние: {state}"]
        if stats:
            lines.append(
                f"Прокси: {stats.get('usable', 0)} свободно из {stats.get('total', 0)}"
            )
        ok = sum(1 for item in self.last_results if item.success)
        if self.last_results:
            lines.append(f"Последний пакет: {ok} успешно из {len(self.last_results)}")
        return "\n".join(lines)

    def tail(self, limit: int = 25) -> str:
        return "\n".join(list(self.logs)[-limit:]) or "Лог пуст"
