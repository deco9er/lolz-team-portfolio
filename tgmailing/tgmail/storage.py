import os
import sqlite3
import time
from pathlib import Path

DATA = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ClientMailTG"
DATA.mkdir(exist_ok=True)
DB = DATA / "campaigns.sqlite3"
UNKNOWN = "Исход неизвестен"
PENDING = "В очереди"
SENT = "Отправлено"
FAILED = "Ошибка"
DELETED = "Удалено у себя"
DELETE_PENDING = "Ожидает удаления"
DELETE_FAILED = "Ошибка удаления"


def database():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS campaign (
            id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
            body TEXT NOT NULL, delete_copy INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS preference (
            name TEXT PRIMARY KEY, value INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_wait (
            account INTEGER PRIMARY KEY, until REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS session_account (
            path TEXT PRIMARY KEY, account INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS delivery (
            campaign INTEGER NOT NULL, recipient INTEGER NOT NULL,
            name TEXT NOT NULL, account INTEGER NOT NULL, sender TEXT NOT NULL,
            session TEXT NOT NULL, access_hash INTEGER NOT NULL,
            status TEXT NOT NULL, cleanup TEXT NOT NULL DEFAULT '',
            message_id INTEGER, detail TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (campaign, recipient)
        );
    """)
    return db


class AccountWaiting(ValueError):
    def __init__(self, seconds):
        super().__init__(f"Telegram запросил паузу. Осталось {seconds} сек.")


def require_ready(db, account):
    row = db.execute(
        "SELECT until FROM account_wait WHERE account = ?", (account,)
    ).fetchone()
    if row:
        remaining = row["until"] - time.time()
        if remaining > 0:
            raise AccountWaiting(int(remaining) + 1)


def save_wait(db, account, exc):
    if account is None:
        return
    with db:
        db.execute(
            """INSERT INTO account_wait (account, until) VALUES (?, ?)
            ON CONFLICT(account) DO UPDATE SET until = max(until, excluded.until)""",
            (account, time.time() + max(1, exc.seconds)),
        )


def update(db, row, **fields):
    assignments = ", ".join(f"{field} = ?" for field in fields)
    with db:
        db.execute(
            f"UPDATE delivery SET {assignments} WHERE campaign = ? AND recipient = ?",
            (*fields.values(), row["campaign"], row["recipient"]),
        )


def csv_value(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
