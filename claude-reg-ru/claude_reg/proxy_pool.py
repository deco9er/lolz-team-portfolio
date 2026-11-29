"""Пул прокси: разбор строк, проверка доступности, учёт расхода."""

from __future__ import annotations

import re
import socket
import time
from dataclasses import dataclass, field
from typing import Iterable

_SCHEME_RE = re.compile(r"^(?P<scheme>https?|socks5h?|socks4)://", re.IGNORECASE)


class ProxyFormatError(ValueError):
    pass


@dataclass
class Proxy:
    raw: str
    scheme: str
    host: str
    port: int
    username: str = ""
    password: str = ""
    uses: int = 0
    alive: bool | None = None
    latency: float | None = None
    last_error: str = ""

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def chrome_url(self) -> str:
        """Строка для --proxy-server (без учётных данных)."""
        return f"{self.scheme}://{self.address}"

    @property
    def has_auth(self) -> bool:
        return bool(self.username)

    def to_dict(self) -> dict:
        return {
            "raw": self.raw,
            "uses": self.uses,
            "alive": self.alive,
            "latency": self.latency,
        }

    def label(self) -> str:
        return self.raw


def parse_proxy(line: str, default_scheme: str = "http") -> Proxy:
    text = line.strip()
    if not text or text.startswith("#"):
        raise ProxyFormatError("пустая строка")

    scheme = default_scheme
    match = _SCHEME_RE.match(text)
    if match:
        scheme = match.group("scheme").lower()
        text = text[match.end():]
    if scheme == "socks5h":
        scheme = "socks5"

    username = password = ""
    if "@" in text:
        credentials, text = text.rsplit("@", 1)
        if ":" in credentials:
            username, password = credentials.split(":", 1)
        else:
            username = credentials

    if text.count(":") == 3:
        host, port, username, password = text.split(":", 3)
    elif ":" in text:
        host, port = text.rsplit(":", 1)
    else:
        raise ProxyFormatError("нет порта")

    host = host.strip("[] ")
    if not host or not port.isdigit():
        raise ProxyFormatError("неверный адрес или порт")
    port_number = int(port)
    if not 0 < port_number < 65536:
        raise ProxyFormatError("порт вне диапазона")

    return Proxy(
        raw=line.strip(),
        scheme=scheme,
        host=host,
        port=port_number,
        username=username,
        password=password,
    )


def parse_many(lines: Iterable[str]) -> tuple[list[Proxy], list[str]]:
    proxies: list[Proxy] = []
    errors: list[str] = []
    seen: set[str] = set()
    for line in lines:
        candidate = line.strip()
        if not candidate or candidate.startswith("#"):
            continue
        try:
            proxy = parse_proxy(candidate)
        except ProxyFormatError as exc:
            errors.append(f"{candidate} — {exc}")
            continue
        key = f"{proxy.scheme}://{proxy.username}:{proxy.password}@{proxy.address}"
        if key in seen:
            continue
        seen.add(key)
        proxies.append(proxy)
    return proxies, errors


def check_proxy(proxy: Proxy, timeout: float = 7.0) -> tuple[bool, float, str]:
    started = time.monotonic()
    try:
        with socket.create_connection((proxy.host, proxy.port), timeout=timeout):
            return True, time.monotonic() - started, ""
    except OSError as exc:
        return False, 0.0, str(exc)


@dataclass
class ProxyPool:
    max_uses: int = 3
    items: list[Proxy] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.max_uses = max(1, int(self.max_uses))

    @classmethod
    def from_config(cls, config: dict) -> "ProxyPool":
        pool = cls(max_uses=config.get("max_uses", 3))
        for entry in config.get("list", []):
            raw = entry.get("raw") if isinstance(entry, dict) else str(entry)
            if not raw:
                continue
            try:
                proxy = parse_proxy(raw)
            except ProxyFormatError:
                continue
            if isinstance(entry, dict):
                proxy.uses = int(entry.get("uses", 0) or 0)
                proxy.alive = entry.get("alive")
                proxy.latency = entry.get("latency")
            pool.items.append(proxy)
        return pool

    def to_config(self) -> dict:
        return {
            "max_uses": self.max_uses,
            "list": [proxy.to_dict() for proxy in self.items],
        }

    def add_many(self, lines: Iterable[str]) -> tuple[int, list[str]]:
        parsed, errors = parse_many(lines)
        existing = {f"{p.scheme}://{p.address}" for p in self.items}
        added = 0
        for proxy in parsed:
            key = f"{proxy.scheme}://{proxy.address}"
            if key in existing:
                continue
            existing.add(key)
            self.items.append(proxy)
            added += 1
        return added, errors

    def remove(self, indexes: Iterable[int]) -> None:
        for index in sorted(set(indexes), reverse=True):
            if 0 <= index < len(self.items):
                del self.items[index]

    def usable(self) -> list[Proxy]:
        return [p for p in self.items if p.uses < self.max_uses and p.alive is not False]

    def acquire(self) -> Proxy | None:
        candidates = sorted(
            self.usable(),
            key=lambda p: (p.uses, p.alive is not True, p.latency or 99),
        )
        if not candidates:
            return None
        chosen = candidates[0]
        chosen.uses += 1
        return chosen

    def stats(self) -> dict:
        return {
            "total": len(self.items),
            "usable": len(self.usable()),
            "used_up": sum(1 for p in self.items if p.uses >= self.max_uses),
            "dead": sum(1 for p in self.items if p.alive is False),
        }
