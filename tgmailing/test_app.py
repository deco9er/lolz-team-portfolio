import asyncio
import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sandbox = tempfile.TemporaryDirectory()
os.environ["LOCALAPPDATA"] = sandbox.name
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication, QPushButton
from telethon import types
from telethon.crypto import AuthKey
from telethon.sessions import SQLiteSession
from tgmail import storage
from tgmail.delivery import deliver
from tgmail.discovery import collect
from tgmail.sessions import import_session
from tgmail.window import Window


class SessionTests(unittest.TestCase):
    def test_telethon(self):
        path = Path(sandbox.name, "тест.session")
        session = SQLiteSession(str(path))
        session.set_dc(2, "149.154.167.51", 443)
        session.auth_key = AuthKey(bytes(range(256)))
        session.save()
        session.close()
        self.check_import(path, "Telethon")

    def test_pyrogram(self):
        path = Path(sandbox.name, "тест pyrogram.session")
        with closing(sqlite3.connect(path)) as db:
            db.execute(
                "CREATE TABLE sessions(dc_id, api_id, test_mode, auth_key, date, user_id, is_bot)"
            )
            db.execute(
                "INSERT INTO sessions VALUES(2,1,0,?,0,123,0)", (bytes(range(256)),)
            )
            db.commit()
        self.check_import(path, "Pyrogram")

    def check_import(self, path, kind):
        before = hashlib.sha256(path.read_bytes()).digest()
        session, detected = import_session(path)
        self.assertEqual(detected, kind)
        self.assertEqual(session.auth_key.key, bytes(range(256)))
        self.assertEqual(
            (session.dc_id, session.server_address, session.port),
            (2, "149.154.167.51", 443),
        )
        self.assertEqual(hashlib.sha256(path.read_bytes()).digest(), before)


class FakeTelegram:
    def __init__(self, fail_contacts=False, fail_dialogs=False):
        self.fail_contacts = fail_contacts
        self.fail_dialogs = fail_dialogs
        self.people = [
            types.User(id=i, access_hash=i, first_name=str(i)) for i in range(1, 5)
        ]

    async def __call__(self, request):
        if self.fail_contacts:
            raise TimeoutError
        return SimpleNamespace(
            users=self.people[:3],
            contacts=[SimpleNamespace(user_id=i) for i in (1, 2, 3)],
        )

    async def iter_dialogs(self):
        for user in self.people[2:]:
            yield SimpleNamespace(
                is_user=True, entity=user, message=SimpleNamespace(out=True)
            )
        if self.fail_dialogs:
            raise OSError


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def collect_rows(self, client):
        result = {}

        def emit(kind, rows):
            result.update((r[0], r[-1]) for r in rows)

        count, issues = await collect(
            client, client.people[0], "demo.session", threading.Event(), emit
        )
        self.assertEqual(count, len(result))
        return result, issues

    async def test_contact_dialog_and_overlap(self):
        rows, issues = await self.collect_rows(FakeTelegram())
        self.assertEqual(rows, {2: "Контакт", 3: "Контакт и чат", 4: "Личный чат"})
        self.assertFalse(issues)

    async def test_dialogs_survive_contact_error(self):
        rows, issues = await self.collect_rows(FakeTelegram(fail_contacts=True))
        self.assertEqual(set(rows), {3, 4})
        self.assertTrue(issues)

    async def test_partial_page_survives_error(self):
        rows, issues = await self.collect_rows(FakeTelegram(fail_dialogs=True))
        self.assertEqual(set(rows), {2, 3, 4})
        self.assertTrue(issues)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_sender_copy(self):
        with closing(storage.database()) as db:
            with db:
                db.execute(
                    "INSERT INTO campaign (id,body,delete_copy) VALUES (1,'test',1)"
                )
                db.execute(
                    """INSERT INTO delivery (campaign,recipient,name,account,sender,session,
                           access_hash,status) VALUES (1,2,'Demo',1,'Sender','demo.session',2,?)""",
                    (storage.PENDING,),
                )
            row = db.execute("SELECT * FROM delivery").fetchone()
            client = AsyncMock(return_value=SimpleNamespace(pts_count=1))
            client.send_message.return_value = SimpleNamespace(id=37)
            await deliver(db, row, client, {"delete_copy": True, "body": "test"}, False)
            request = client.await_args.args[0]
            self.assertIs(request.revoke, False)
            self.assertEqual(request.id, [37])
            result = db.execute(
                "SELECT status,cleanup,message_id FROM delivery"
            ).fetchone()
            self.assertEqual(tuple(result), (storage.SENT, storage.DELETED, 37))


class InterfaceTests(unittest.TestCase):
    def test_scan_displays_recipients_after_worker_exits(self):
        app = QApplication.instance() or QApplication([])
        window = Window()
        window.choose([Path(sandbox.name, "offline.session")])
        window.api_id.setText("1")
        window.api_hash.setText("a" * 32)
        client = FakeTelegram()

        @asynccontextmanager
        async def connect(path, settings):
            yield client, client.people[0]

        with patch("tgmail.discovery.connect", connect):
            window.show()
            loop = QEventLoop()
            timeout = QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(loop.quit)
            window.start_scan(False)
            window.worker.finished.connect(loop.quit)
            timeout.start(5000)
            loop.exec()
            self.assertTrue(timeout.isActive())
            timeout.stop()
            app.processEvents()
        self.assertIsNone(window.worker)
        self.assertTrue(window.isVisible())
        self.assertEqual(window.people.rowCount(), 3)
        self.assertTrue(window.panel.isEnabled())
        self.assertEqual(window.tabs.currentIndex(), 0)
        window.close()

    def test_repeated_scan_from_button(self):
        app = QApplication.instance() or QApplication([])
        window = Window()
        path = Path(sandbox.name, "empty.session")
        path.touch()
        window.choose([path])
        window.api_id.setText("1")
        window.api_hash.setText("a" * 32)
        scan_button = next(
            b for b in window.findChildren(QPushButton) if b.text() == "Сканировать"
        )
        window.show()
        for attempt in range(2):
            loop = QEventLoop()
            timeout = QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(loop.quit)
            scan_button.click()
            window.worker.finished.connect(loop.quit)
            timeout.start(5000)
            loop.exec()
            self.assertTrue(timeout.isActive())
            timeout.stop()
            app.processEvents()
            self.assertIsNone(window.worker)
            self.assertTrue(window.isVisible())
            self.assertTrue(scan_button.isEnabled())
            self.assertIn("Неизвестная схема", window.account_table.item(0, 1).text())
        window.close()

    def test_results_reach_table_and_selection(self):
        app = QApplication.instance() or QApplication([])
        window = Window()
        row = (2, "Получатель", 1, "Рабочий", "demo.session", 2, "Контакт")
        window.on_event("recipients", [row, (*row[:-1], "Контакт и чат")])
        window.people.selectAll()
        self.assertEqual(window.people.rowCount(), 1)
        self.assertIn("Выбрано: 1", window.count.text())
        self.assertEqual(window.people.item(0, 2).text(), "Контакт и чат")
        window.close()
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
