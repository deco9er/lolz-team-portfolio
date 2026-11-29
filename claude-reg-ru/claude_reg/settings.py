"""Конфигурация приложения: загрузка, сохранение, пути."""

from __future__ import annotations

import json
import os
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
LOG_DIR = DATA_DIR / "logs"
SCREENSHOT_DIR = DATA_DIR / "screenshots"
ACCOUNTS_DIR = DATA_DIR / "accounts"
CONFIG_PATH = ROOT / "config.json"

DEFAULTS: dict[str, Any] = {
    "crowmail": {
        "base_url": "https://api.crowmail.sbs",
        "domain": "crowmail.sbs",
        "api_key": "",
        "ttl": 86400,
        "poll_timeout": 180,
        "poll_interval": 4,
        "local_part_length": 12,
    },
    "browser": {
        "headless": False,
        "block_assets": True,
        "channel": "auto",
        "engine": "auto",
        "stealth": True,
        "persistent_profile": False,
        "window_x": 40,
        "window_y": 40,
    },
    "captcha": {
        "mode": "manual",
        "api_key": "",
        "base_url": "https://api.rucaptcha.com",
        "timeout": 150,
        "manual_timeout": 300,
    },
    "telegram": {
        "token": "",
        "allowed_users": [],
    },
    "proxy": {
        "max_uses": 3,
        "list": [],
    },
    "register": {
        "count": 1,
        "interval": 60,
    },
}


def ensure_dirs() -> None:
    for directory in (DATA_DIR, LOG_DIR, SCREENSHOT_DIR, ACCOUNTS_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config() -> dict[str, Any]:
    """Читает config.json, подставляя значения по умолчанию."""
    config = deepcopy(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                config = _merge(config, raw)
        except (OSError, json.JSONDecodeError):
            pass
    return config


def save_config(config: dict[str, Any]) -> None:
    """Атомарно сохраняет конфигурацию."""
    ensure_dirs()
    payload = json.dumps(config, ensure_ascii=False, indent=2)
    fd, tmp_name = tempfile.mkstemp(dir=ROOT, prefix=".config-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, CONFIG_PATH)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def get(config: dict[str, Any], path: str, default: Any = None) -> Any:
    """Доступ по пути вида "crowmail.domain"."""
    node: Any = config
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node
