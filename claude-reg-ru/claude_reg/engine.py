"""Движок пакетной регистрации."""

from __future__ import annotations

import csv
import json
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import settings as cfg
from .crowmail import CrowMailClient, CrowMailError, Mailbox
from .flow import RegistrationFlow
from .proxy_pool import Proxy, ProxyPool

Emit = Callable[[str, str], None]
LEVELS = {"debug", "info", "success", "warning", "error"}


@dataclass
class AccountResult:
    index: int
    email: str = ""
    password: str = ""
    success: bool = False
    message: str = ""
    session_key: str = ""
    phone: bool = False
    created_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    folder: str = ""

    @property
    def short_key(self) -> str:
        key = self.session_key
        if len(key) <= 18:
            return key or "—"
        return f"{key[:10]}…{key[-6:]}"


class RegistrationEngine:
    def __init__(
        self,
        config: dict,
        emit: Emit,
        *,
        results_dir: Path | None = None,
        on_captcha: Callable[[str, str], None] | None = None,
    ) -> None:
        self.config = config
        self.emit = emit
        self.on_captcha = on_captcha
        self.captcha_event = threading.Event()
        self.stop_event = threading.Event()
        self.driver = None
        self.logger = None
        cfg.ensure_dirs()
        self.results_dir = results_dir or cfg.DATA_DIR
        self.proxy_pool = ProxyPool.from_config(config.get("proxy", {}))
        self.client = CrowMailClient(
            base_url=config["crowmail"].get("base_url", "https://api.crowmail.sbs"),
            api_key=config["crowmail"].get("api_key", ""),
        )

    # --- служебное ------------------------------------------------------
    def log(self, level: str, message: str) -> None:
        if level not in LEVELS:
            level = "info"
        if self.logger:
            getattr(self.logger, "warning" if level == "warning" else level if level in ("error", "debug") else "info")(message)
        self.emit(level, message)

    def stop(self) -> None:
        self.stop_event.set()

    def mark_captcha_done(self) -> None:
        self.captcha_event.set()

    def _set_driver(self, driver) -> None:
        self.driver = driver

    def _captcha_pause(self, kind: str, screenshot: str) -> None:
        self.log("warning", f"Ручная капча: {kind}")
        if self.on_captcha:
            self.on_captcha(kind, screenshot)

    @property
    def stopped(self) -> bool:
        return self.stop_event.is_set()

    def _sleep(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.stopped:
            time.sleep(0.25)

    def _save_proxy_pool(self) -> None:
        self.config["proxy"] = self.proxy_pool.to_config()
        cfg.save_config(self.config)

    # --- регистрация ----------------------------------------------------
    def _create_mailbox(self) -> Mailbox:
        crow = self.config["crowmail"]
        domain = (crow.get("domain") or "").strip()
        if not domain:
            domains = self.client.get_domains()
            if not domains:
                raise CrowMailError("CrowMail не вернул доступных доменов")
            domain = domains[0]
        ttl = crow.get("ttl", 86400)
        mailbox = self.client.create_mailbox(
            domain,
            ttl=None if ttl is None else int(ttl),
            local_part_length=int(crow.get("local_part_length", 12)),
        )
        self.log("info", f"Ящик создан: {mailbox.address}")
        return mailbox

    def register_one(self, index: int) -> AccountResult:
        result = AccountResult(index=index)
        mailbox: Mailbox | None = None
        proxy: Proxy | None = None

        try:
            mailbox = self._create_mailbox()
            result.email = mailbox.address
            result.password = mailbox.password

            proxy = self.proxy_pool.acquire()
            if proxy:
                self.log("info", f"Прокси: {proxy.address} (использование {proxy.uses}/{self.proxy_pool.max_uses})")
                self._save_proxy_pool()
            else:
                self.log("warning", "Свободных прокси нет, работаю напрямую")

            folder = self.results_dir / "accounts" / mailbox.address.replace("@", "_at_")
            folder.mkdir(parents=True, exist_ok=True)
            result.folder = str(folder)

            flow = RegistrationFlow(
                client=self.client,
                mailbox=mailbox,
                proxy=proxy,
                settings=self.config,
                emit=self.log,
                is_cancelled=lambda: self.stopped,
                screenshot_dir=cfg.SCREENSHOT_DIR,
                on_captcha=self._captcha_pause,
                manual_done=self.captcha_event,
                on_driver=self._set_driver,
            )
            outcome = flow.run()

            result.success = True
            result.message = "Аккаунт зарегистрирован"
            result.session_key = outcome.get("session_key", "")
            result.phone = bool(outcome.get("phone"))

            (folder / "cookies.json").write_text(
                json.dumps(outcome.get("cookies", []), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            key_name = "sessionKey-phone.txt" if result.phone else "sessionKey.txt"
            (folder / key_name).write_text(result.session_key + "\n", encoding="utf-8")
            (cfg.ROOT / key_name).write_text(result.session_key + "\n", encoding="utf-8")
            (folder / "mailbox.txt").write_text(
                f"{mailbox.address}\n{mailbox.password}\n", encoding="utf-8"
            )
            (folder / "account.json").write_text(
                json.dumps(asdict(result), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self.log("success", f"Готово: {result.email} (sessionKey сохранён)")
            return result

        except CrowMailError as exc:
            result.message = f"Почта: {exc}"
            self.log("error", f"{result.email or 'ящик'}: {result.message}")
            return result
        except Exception as exc:  # noqa: BLE001
            result.message = str(exc) or exc.__class__.__name__
            self.log("error", f"{result.email or 'аккаунт'}: {result.message}")
            return result
        finally:
            self.driver = None
            if proxy:
                self._save_proxy_pool()

    def run(self, count: int, interval: float = 60) -> list[AccountResult]:
        from .logging_setup import setup_file_logger

        self.logger = setup_file_logger(cfg.LOG_DIR)
        results: list[AccountResult] = []
        self.log("info", f"Старт: {count} аккаунт(ов), пауза {int(interval)} с")
        started = time.monotonic()

        for i in range(1, count + 1):
            if self.stopped:
                self.log("warning", "Остановлено до начала следующего аккаунта")
                break
            self.log("info", f"——— Аккаунт {i} из {count} ———")
            result = self.register_one(i)
            results.append(result)
            self._append_result(result)

            if i < count and not self.stopped:
                self.log("info", f"Пауза {int(interval)} с")
                self._sleep(interval)

        ok = sum(1 for r in results if r.success)
        elapsed = int(time.monotonic() - started)
        self.log(
            "success" if ok else "warning",
            f"Завершено: успешно {ok} из {len(results)}, время {elapsed} с",
        )
        self._save_proxy_pool()
        return results

    def _append_result(self, result: AccountResult) -> None:
        self.results_dir.mkdir(parents=True, exist_ok=True)
        jsonl = self.results_dir / "results.jsonl"
        with jsonl.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(result), ensure_ascii=False) + "\n")

        csv_path = self.results_dir / "accounts.csv"
        new_file = not csv_path.exists()
        with csv_path.open("a", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle, delimiter=";")
            if new_file:
                writer.writerow(
                    ["№", "Почта", "Пароль", "Статус", "Сообщение", "sessionKey", "Время"]
                )
            writer.writerow(
                [
                    result.index,
                    result.email,
                    result.password,
                    "успех" if result.success else "ошибка",
                    result.message,
                    result.session_key,
                    result.created_at,
                ]
            )
