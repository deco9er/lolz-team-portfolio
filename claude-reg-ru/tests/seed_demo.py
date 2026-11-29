"""Заполняет историю демонстрационными строками (для проверки интерфейса)."""

import json
from pathlib import Path

ROWS = [
    {
        "index": 1,
        "email": "demo1@crowmail.sbs",
        "password": "secret1",
        "success": True,
        "message": "Аккаунт зарегистрирован",
        "session_key": "sk-ant-sid01-demo-abcdefghijklmnop",
        "phone": False,
        "created_at": "2026-11-29 10:00:00",
        "folder": "",
    },
    {
        "index": 2,
        "email": "demo2@crowmail.sbs",
        "password": "secret2",
        "success": False,
        "message": "Письмо со ссылкой не пришло за 240 с",
        "session_key": "",
        "phone": False,
        "created_at": "2026-11-29 10:05:00",
        "folder": "",
    },
]

target = Path(__file__).resolve().parent.parent / "data" / "results.jsonl"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(
    "\n".join(json.dumps(row, ensure_ascii=False) for row in ROWS) + "\n",
    encoding="utf-8",
)
print(f"Записано: {target}")
