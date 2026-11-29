#!/usr/bin/env python3
"""Запуск графического интерфейса."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import messagebox

REQUIRED = (
    ("selenium", "selenium"),
    ("undetected_chromedriver", "undetected-chromedriver"),
    ("requests", "requests"),
)


def check_dependencies() -> bool:
    missing = []
    for module, package in REQUIRED:
        try:
            __import__(module)
        except Exception:  # noqa: BLE001 - битый пакет тоже считаем отсутствующим
            missing.append(package)
    if missing:
        messagebox.showerror(
            "Не хватает зависимостей",
            "Установите пакеты:\n\npip install -r requirements.txt\n\n"
            f"Отсутствуют: {', '.join(missing)}",
        )
        return False
    return True


def main() -> int:
    if not check_dependencies():
        return 1
    from gui.app import App

    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
