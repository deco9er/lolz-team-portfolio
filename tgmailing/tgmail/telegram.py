import asyncio
import os
from pathlib import Path
from contextlib import asynccontextmanager
from dataclasses import dataclass

from telethon import TelegramClient, errors, types, utils, functions
from .storage import database, require_ready, save_wait
from .sessions import import_session

FLOOD_ERRORS = (errors.FloodWaitError, errors.FloodPremiumWaitError)
ACCOUNT_ERRORS = (
    errors.PeerFloodError,
    errors.AuthKeyDuplicatedError,
    errors.UnauthorizedError,
)


@dataclass(frozen=True)
class ConnectionSettings:
    api_id: int
    api_hash: str
    proxy: dict | None


def socks5_settings(host, port, username, password):
    host = host.strip()
    if (
        not host
        or any(char.isspace() for char in host)
        or any(char in host for char in "/@?#")
    ):
        raise ValueError("Укажите IP-адрес или имя хоста SOCKS5.")
    try:
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ValueError("Порт SOCKS5 должен быть числом от 1 до 65535.") from None
    if password and not username:
        raise ValueError("Укажите логин для SOCKS5 с паролем.")
    return dict(
        proxy_type="socks5",
        addr=host,
        port=port,
        username=username or None,
        password=password or None,
        rdns=True,
    )


@asynccontextmanager
async def connect(path, credentials):
    if not Path(path).is_file():
        raise ValueError("Файл сессии отсутствует")
    path_key = os.path.normcase(str(Path(path).resolve()))
    db = database()
    try:
        saved = db.execute(
            "SELECT account FROM session_account WHERE path = ?", (path_key,)
        ).fetchone()
        account = saved["account"] if saved else None
        if account is not None:
            require_ready(db, account)
        session, _ = import_session(path)
        client = TelegramClient(
            session,
            credentials.api_id,
            credentials.api_hash,
            proxy=credentials.proxy,
            receive_updates=False,
            connection_retries=0 if credentials.proxy else 5,
            flood_sleep_threshold=0,
            request_retries=0,
            raise_last_call_error=True,
        )
        try:
            await asyncio.wait_for(client.connect(), 30)
            me = await asyncio.wait_for(client.get_me(), 30)
            if me is None:
                raise ValueError("Требуется повторный вход в аккаунт")
            if me.bot:
                raise ValueError("Нужна сессия пользовательского аккаунта")
            account = me.id
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO session_account VALUES (?, ?)",
                    (path_key, account),
                )
            require_ready(db, account)
            yield client, me
        except FLOOD_ERRORS as exc:
            save_wait(db, account, exc)
            raise
        finally:
            await client.disconnect()
    finally:
        db.close()


def name(user):
    display = utils.get_display_name(user) or str(user.id)
    return f"{display} (@{user.username})" if user.username else display


def explain(exc):
    if isinstance(exc, FLOOD_ERRORS):
        return f"Telegram ограничил запросы на {exc.seconds} сек."
    if isinstance(exc, errors.PeerFloodError):
        return "Telegram ограничил отправку. Проверьте аккаунт через @SpamBot."
    if isinstance(exc, errors.AuthKeyDuplicatedError):
        return "Telegram аннулировал ключ сессии. Требуется повторный вход."
    if isinstance(exc, TimeoutError):
        return "Истекло время ответа Telegram"
    return f"{type(exc).__name__}: {exc}"


def candidate(user, me, path, source):
    if user.id == me.id or user.bot or user.deleted or user.support:
        return None
    try:
        peer = utils.get_input_peer(user, allow_self=False)
    except (TypeError, ValueError):
        return None
    if not isinstance(peer, types.InputPeerUser):
        return None
    return (user.id, name(user), me.id, name(me), str(path), peer.access_hash, source)
