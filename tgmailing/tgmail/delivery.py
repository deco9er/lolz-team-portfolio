import asyncio
import time
from pathlib import Path

from python_socks import ProxyError
from telethon import types, functions, errors
from .telegram import FLOOD_ERRORS, ACCOUNT_ERRORS, connect, explain, name
from .storage import (
    database,
    require_ready,
    save_wait,
    update,
    UNKNOWN,
    PENDING,
    SENT,
    FAILED,
    DELETED,
    DELETE_PENDING,
    DELETE_FAILED,
)

SEND_INTERVAL = 3.0


async def clean_copy(db, row, client, peer, message_id):
    try:
        result = await asyncio.wait_for(
            client(
                functions.messages.DeleteMessagesRequest(id=[message_id], revoke=False)
            ),
            30,
        )
        if not getattr(result, "pts_count", 0):
            raise ValueError("Telegram не подтвердил удаление сообщения.")
    except Exception as exc:
        if isinstance(exc, FLOOD_ERRORS):
            save_wait(db, row["account"], exc)
        update(db, row, cleanup=DELETE_FAILED, detail=explain(exc))
        return isinstance(exc, FLOOD_ERRORS + ACCOUNT_ERRORS)
    update(db, row, cleanup=DELETED, detail="")
    return False


async def deliver(db, row, client, campaign, retry_cleanup):
    peer = types.InputPeerUser(row["recipient"], row["access_hash"])
    if retry_cleanup:
        return await clean_copy(db, row, client, peer, row["message_id"])

    update(db, row, status=UNKNOWN, detail="Подтверждение отправки не записано")
    try:
        message = await asyncio.wait_for(
            client.send_message(
                peer, campaign["body"], parse_mode=None, link_preview=False
            ),
            45,
        )
        if not message or not isinstance(message.id, int) or message.id <= 0:
            raise ValueError("Telegram не вернул ID сообщения")
    except FLOOD_ERRORS as exc:
        with db:
            save_wait(db, row["account"], exc)
            update(db, row, status=PENDING, detail=explain(exc))
        return True
    except (errors.BadRequestError, errors.ForbiddenError) + ACCOUNT_ERRORS as exc:
        update(db, row, status=FAILED, detail=explain(exc))
        return isinstance(exc, ACCOUNT_ERRORS)
    except Exception as exc:
        update(db, row, detail=explain(exc))
        return True

    update(
        db,
        row,
        status=SENT,
        message_id=message.id,
        detail="",
        cleanup=DELETE_PENDING if campaign["delete_copy"] else "",
    )
    if campaign["delete_copy"]:
        return await clean_copy(db, row, client, peer, message.id)
    return False


async def run_campaign(campaign_id, credentials, stopped, emit, retry_cleanup):
    db = database()
    try:
        campaign = db.execute(
            "SELECT * FROM campaign WHERE id = ?", (campaign_id,)
        ).fetchone()
        if retry_cleanup:
            rows = db.execute(
                """SELECT * FROM delivery
                WHERE campaign = ? AND status = ? AND cleanup IN (?, ?)
                ORDER BY session, recipient""",
                (campaign_id, SENT, DELETE_PENDING, DELETE_FAILED),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT * FROM delivery WHERE campaign = ? AND status = ?
                ORDER BY session, recipient""",
                (campaign_id, PENDING),
            ).fetchall()
        accounts = {}
        for row in rows:
            accounts.setdefault(row["session"], []).append(row)
        next_send = 0.0
        for path, batch in accounts.items():
            if stopped.is_set():
                break
            try:
                require_ready(db, batch[0]["account"])
                async with connect(path, credentials) as (client, me):
                    if me.id != batch[0]["account"]:
                        raise ValueError("В файле сессии изменился аккаунт")
                    if credentials.proxy:
                        emit(
                            "account",
                            (
                                Path(path).name,
                                f"{name(me)} • Telegram доступен через SOCKS5",
                            ),
                        )
                    for row in batch:
                        if stopped.is_set():
                            break
                        if not retry_cleanup:
                            remaining = next_send - time.monotonic()
                            if remaining > 0 and await asyncio.to_thread(
                                stopped.wait, remaining
                            ):
                                break
                        halt = await deliver(db, row, client, campaign, retry_cleanup)
                        next_send = time.monotonic() + SEND_INTERVAL
                        emit("refresh", campaign_id)
                        if halt:
                            emit(
                                "note",
                                "Обработка приостановлена. Подробности в отчёте.",
                            )
                            return
            except (OSError, ValueError, ProxyError, errors.RPCError) as exc:
                if isinstance(exc, FLOOD_ERRORS):
                    save_wait(db, batch[0]["account"], exc)
                reason = explain(exc)
                transport = " через SOCKS5" if credentials.proxy else ""
                emit("account", (Path(path).name, reason))
                emit(
                    "note",
                    f"Проверка аккаунта {batch[0]['sender']}{transport}: {reason}. Очередь приостановлена.",
                )
                return
    finally:
        db.close()
