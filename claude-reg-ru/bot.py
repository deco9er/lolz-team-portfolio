#!/usr/bin/env python3
"""Запуск Telegram-бота управления (без GUI)."""

from __future__ import annotations

import os
import sys

from claude_reg import settings as cfg
from claude_reg.control import Controller
from claude_reg.telegram_bot import TelegramBot


def main() -> int:
    config = cfg.load_config()
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or config.get("telegram", {}).get("token", "")
    if not token:
        print("Укажите telegram.token в config.json или переменную TELEGRAM_BOT_TOKEN")
        return 1

    allowed_raw = os.environ.get("TELEGRAM_ALLOWED") or ",".join(
        str(item) for item in config.get("telegram", {}).get("allowed_users", [])
    )
    allowed = [int(item) for item in allowed_raw.split(",") if item.strip().isdigit()]

    bot_holder: dict[str, TelegramBot] = {}

    def notify(level: str, message: str, screenshot: str | None) -> None:
        bot = bot_holder.get("bot")
        if bot:
            bot.notify(level, message, screenshot)

    controller = Controller(config, notify)
    bot = TelegramBot(controller, token, allowed)
    bot_holder["bot"] = bot

    try:
        bot.run()
    except KeyboardInterrupt:
        controller.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
