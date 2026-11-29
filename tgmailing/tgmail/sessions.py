import sqlite3
from contextlib import closing
from pathlib import Path

from telethon.crypto import AuthKey
from telethon.sessions import MemorySession

PRODUCTION = {
    1: "149.154.175.53",
    2: "149.154.167.51",
    3: "149.154.175.100",
    4: "149.154.167.91",
    5: "91.108.56.130",
    203: "91.105.192.100",
}
TEST = {1: "149.154.175.10", 2: "149.154.167.40", 3: "149.154.175.117"}


def import_session(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        columns = {row["name"] for row in db.execute("PRAGMA table_info(sessions)")}
        if {"dc_id", "server_address", "port", "auth_key"} <= columns:
            kind = "Telethon"
        elif {"dc_id", "test_mode", "user_id", "auth_key", "is_bot"} <= columns:
            kind = "Pyrogram"
        else:
            raise ValueError(
                "Неизвестная схема SQLite. Нужен файл Telethon или Pyrogram."
            )
        rows = db.execute("SELECT * FROM sessions LIMIT 2").fetchall()
    if (
        len(rows) != 1
        or not isinstance(rows[0]["auth_key"], bytes)
        or len(rows[0]["auth_key"]) != 256
    ):
        raise ValueError("В сессии отсутствует однозначный ключ авторизации.")
    row = rows[0]
    if kind == "Pyrogram":
        address = (TEST if row["test_mode"] else PRODUCTION).get(row["dc_id"])
        port = 80 if row["test_mode"] else 443
    else:
        address, port = row["server_address"], row["port"]
    if not address or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Некорректный адрес дата-центра в сессии.")
    session = MemorySession()
    session.set_dc(row["dc_id"], address, port)
    session.auth_key = AuthKey(row["auth_key"])
    return session, kind
