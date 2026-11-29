import asyncio
import logging
from pathlib import Path

from telethon import functions, types
from .telegram import connect, name, candidate, explain, FLOOD_ERRORS, ACCOUNT_ERRORS

log = logging.getLogger("tgmail")
CONTACT = "Контакт"
DIALOG = "Личный чат"


async def collect(client, me, path, stopped, emit):
    found = {}
    issues = []
    changed = {}

    def add(user, source):
        if not isinstance(user, types.User):
            return
        row = candidate(user, me, path, source)
        if row:
            old = found.get(user.id)
            if old and old[-1] != source:
                row = (*row[:-1], "Контакт и чат")
            found[user.id] = changed[user.id] = row

    def flush():
        if changed:
            emit("recipients", list(changed.values()))
            changed.clear()

    def issue(stage, exc):
        log.warning("scan.%s %s", stage, type(exc).__name__)
        issues.append(f"{stage} — {explain(exc)}")

    try:
        contacts = await asyncio.wait_for(
            client(functions.contacts.GetContactsRequest(hash=0)), 30
        )
        saved = {c.user_id for c in contacts.contacts}
        for user in contacts.users:
            if user.id in saved:
                add(user, CONTACT)
        flush()
    except FLOOD_ERRORS + ACCOUNT_ERRORS:
        raise
    except Exception as exc:
        issue("Контакты", exc)
    try:
        dialogs = client.iter_dialogs().__aiter__()
        while not stopped.is_set():
            try:
                dialog = await asyncio.wait_for(dialogs.__anext__(), 40)
            except StopAsyncIteration:
                break
            if dialog.is_user:
                add(dialog.entity, DIALOG)
            if len(changed) >= 50:
                flush()
    except FLOOD_ERRORS + ACCOUNT_ERRORS:
        raise
    except Exception as exc:
        issue("Диалоги", exc)
    finally:
        flush()
    return len(found), issues


async def scan(paths, settings, stopped, emit, probe=False):
    for path in paths:
        if stopped.is_set():
            break
        label = str(path)

        def state(value):
            emit("account", (label, value))

        state("Подключение…")
        try:
            async with connect(path, settings) as (client, me):
                if probe:
                    state(f"{name(me)} · SOCKS5 доступен")
                    continue
                state(f"{name(me)} · Загрузка")
                count, issues = await collect(client, me, path, stopped, emit)
                state(" · ".join([name(me), f"Получателей: {count}", *issues]))
                log.info("scan.account recipients=%d issues=%d", count, len(issues))
        except Exception as exc:
            log.warning("scan.account %s", type(exc).__name__)
            state(explain(exc))
