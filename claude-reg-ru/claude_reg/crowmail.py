"""Клиент CrowMail API: временные ящики и чтение писем.

Документация: https://crowmail.sbs/en/api-docs
"""

from __future__ import annotations

import html as html_module
import re
import secrets
import string
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable
from urllib.parse import urlparse

import requests

BASE_URL = "https://api.crowmail.sbs"

MAGIC_LINK_RE = re.compile(
    r"https?://(?:www\.)?claude\.(?:ai|com)/[^\s\"'<>\\]+",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"<[^>]+>")


class CrowMailError(RuntimeError):
    """Ошибка CrowMail API."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class Mailbox:
    address: str
    password: str
    account_id: str | None = None


def _local_part(length: int = 12) -> str:
    alphabet = string.ascii_lowercase + string.digits
    first = secrets.choice(string.ascii_lowercase)
    return first + "".join(secrets.choice(alphabet) for _ in range(max(0, length - 1)))


def _password(length: int = 18) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def extract_verification_link(message: dict) -> str | None:
    """Достаёт ссылку подтверждения из письма (HTML или текст)."""
    chunks: list[str] = []
    value = message.get("html")
    if isinstance(value, str):
        chunks.append(value)
    elif isinstance(value, (list, tuple)):
        chunks.extend(str(item) for item in value if item)
    for key in ("text", "intro"):
        if isinstance(message.get(key), str):
            chunks.append(message[key])

    links: list[str] = []
    for chunk in chunks:
        decoded = html_module.unescape(chunk)
        for match in MAGIC_LINK_RE.finditer(decoded):
            link = match.group(0).rstrip(").,;:!?»" + "'")
            if link not in links:
                links.append(link)

    if not links:
        return None

    for link in links:
        if "magic-link" in link.lower() or "verify" in link.lower():
            return link
    for link in links:
        if "login" in link.lower():
            return link
    return links[0]


class CrowMailClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        api_key: str = "",
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "claude-reg-ru/1.0",
            }
        )

    # --- низкий уровень -------------------------------------------------
    def _request(self, method: str, path: str, *, token: str | None = None, **kwargs):
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif self.api_key and path.startswith(("/domains", "/accounts")):
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            response = self.session.request(
                method,
                f"{self.base_url}{path}",
                headers=headers,
                timeout=self.timeout,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise CrowMailError(f"Сеть недоступна: {exc}") from exc

        if response.status_code >= 400:
            detail = response.text.strip()
            try:
                payload = response.json()
                detail = (
                    payload.get("message")
                    or payload.get("detail")
                    or payload.get("error")
                    or detail
                )
            except ValueError:
                pass
            raise CrowMailError(detail or f"HTTP {response.status_code}", response.status_code)
        return response

    # --- домены ---------------------------------------------------------
    def get_domains(self) -> list[str]:
        domains: list[str] = []
        page = 1
        while True:
            response = self._request("GET", "/domains", params={"page": page})
            payload = response.json()
            members = payload.get("hydra:member") or []
            for item in members:
                domain = item.get("domain")
                if domain and item.get("isVerified", True) and domain not in domains:
                    domains.append(domain)
            total = int(payload.get("hydra:totalItems") or 0)
            if not members or len(domains) >= total or page >= 20:
                break
            page += 1
        return domains

    def create_mailbox(
        self,
        domain: str,
        ttl: int | None = 86400,
        local_part_length: int = 12,
    ) -> Mailbox:
        last_error: CrowMailError | None = None
        for _ in range(5):
            address = f"{_local_part(local_part_length)}@{domain}"
            password = _password()
            body: dict = {"address": address, "password": password}
            if ttl is not None:
                body["expiresIn"] = ttl
            try:
                response = self._request("POST", "/accounts", json=body)
                created = response.json()
                return Mailbox(address, password, created.get("id"))
            except CrowMailError as exc:
                if exc.status == 409:
                    last_error = exc
                    continue
                raise
        raise last_error or CrowMailError("Не удалось подобрать свободный адрес")

    def get_token(self, address: str, password: str) -> str:
        response = self._request(
            "POST", "/token", json={"address": address, "password": password}
        )
        token = response.json().get("token")
        if not token:
            raise CrowMailError("Сервер не вернул токен")
        return token

    def delete_account(self, token: str, account_id: str) -> None:
        self._request("DELETE", f"/accounts/{account_id}", token=token)

    # --- письма ---------------------------------------------------------
    def list_messages(self, token: str, page: int = 1) -> list[dict]:
        response = self._request(
            "GET", "/messages", token=token, params={"page": page}
        )
        payload = response.json()
        return list(payload.get("hydra:member") or [])

    def get_message(self, token: str, message_id: str) -> dict:
        return self._request("GET", f"/messages/{message_id}", token=token).json()

    def wait_for_link(
        self,
        token: str,
        *,
        timeout: float = 180,
        interval: float = 4,
        cancel: Callable[[], bool] | None = None,
        on_poll: Callable[[int, int], None] | None = None,
        on_resend: Callable[[], None] | None = None,
        known_ids: Iterable[str] = (),
    ) -> tuple[str, dict]:
        """Опрашивает ящик, пока не появится письмо со ссылкой входа."""
        seen = set(known_ids)
        started = time.monotonic()
        deadline = started + timeout
        attempt = 0
        last_subject = None
        resent = False

        while time.monotonic() < deadline:
            if cancel and cancel():
                raise CrowMailError("Ожидание письма прервано")
            attempt += 1
            try:
                messages = self.list_messages(token)
            except CrowMailError as exc:
                if exc.status in (401, 403):
                    raise
                messages = []

            fresh = [m for m in messages if m.get("id") not in seen]
            fresh.sort(key=lambda m: m.get("createdAt") or "", reverse=True)
            for item in fresh[:8]:
                sender = (item.get("from") or {}).get("address", "")
                subject = item.get("subject") or ""
                if sender and "claude" not in sender.lower() and "anthropic" not in sender.lower():
                    if "claude" not in subject.lower():
                        continue
                try:
                    full = self.get_message(token, item["id"])
                except CrowMailError:
                    continue
                link = extract_verification_link(full)
                if link:
                    return link, full
                last_subject = subject

            if on_poll:
                remaining = max(0, int(deadline - time.monotonic()))
                on_poll(attempt, remaining)
            if on_resend and not resent and time.monotonic() - started > min(60, timeout / 2):
                resent = True
                try:
                    on_resend()
                except Exception:  # noqa: BLE001
                    pass
            time.sleep(interval)

        suffix = f" Последнее письмо: «{last_subject}»." if last_subject else ""
        raise CrowMailError(f"Письмо со ссылкой не пришло за {int(timeout)} с.{suffix}")


def describe_link(link: str) -> str:
    try:
        parsed = urlparse(link)
        return f"{parsed.netloc}{parsed.path}"
    except ValueError:
        return link


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
