"""Решение Cloudflare Turnstile через RuCaptcha/2Captcha (необязательно)."""

from __future__ import annotations

import time
from typing import Callable

import requests

DEFAULT_BASE = "https://api.rucaptcha.com"


class CaptchaError(RuntimeError):
    pass


class TurnstileSolver:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE, timeout: float = 150):
        self.api_key = api_key.strip()
        self.base_url = (base_url or DEFAULT_BASE).rstrip("/")
        self.timeout = timeout

    def _post(self, path: str, payload: dict) -> dict:
        try:
            response = requests.post(f"{self.base_url}{path}", json=payload, timeout=30)
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise CaptchaError(f"RuCaptcha недоступен: {exc}") from exc
        if data.get("errorId"):
            raise CaptchaError(
                data.get("errorCode") or data.get("errorDescription") or "ошибка сервиса"
            )
        return data

    def solve_hcaptcha(
        self, page_url: str, sitekey: str, on_status: Callable[[str], None] | None = None
    ) -> str:
        return self._solve(
            {
                "type": "HCaptchaTaskProxyless",
                "websiteURL": page_url,
                "websiteKey": sitekey,
            },
            "gRecaptchaResponse",
            on_status,
        )

    def solve(self, params: dict, on_status: Callable[[str], None] | None = None) -> str:
        task = {
            "type": "TurnstileTaskProxyless",
            "websiteURL": params["pageurl"],
            "websiteKey": params["sitekey"],
            "userAgent": params["userAgent"],
        }
        for key, field in (("data", "data"), ("pagedata", "pagedata"), ("action", "action")):
            if params.get(key):
                task[field] = params[key]
        return self._solve(task, "token", on_status)

    def _solve(
        self, task: dict, token_field: str, on_status: Callable[[str], None] | None
    ) -> str:
        created = self._post(
            "/createTask", {"clientKey": self.api_key, "task": task}
        )
        task_id = created.get("taskId")
        if not task_id:
            raise CaptchaError("Сервис не вернул taskId")

        if on_status:
            on_status("задача отправлена")

        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            time.sleep(4)
            result = self._post(
                "/getTaskResult", {"clientKey": self.api_key, "taskId": task_id}
            )
            status = result.get("status")
            if status == "ready":
                token = (result.get("solution") or {}).get(token_field)
                if not token:
                    raise CaptchaError("Пустой токен в ответе")
                return token
            if status == "processing" and on_status:
                on_status("решается")
        raise CaptchaError(f"Капча не решена за {int(self.timeout)} с")
