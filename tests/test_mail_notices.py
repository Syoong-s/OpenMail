"""Regression checks for incremental, offline mail notifications."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maildesk.desktop_general import GeneralUI
from maildesk.desktop_organization import OrganizationUI
from maildesk.store import Store


# ==========================================
# Function: Verify idle polling and delivery transitions independent of native display services.
# Method: Use real SQLite transactions and collect notification arguments without a provider.
# ==========================================
class NotificationTests(unittest.TestCase):
    # ==========================================
    # Function: Create a temporary mailbox and a desktop facade.
    # Method: Keep persisted state in a disposable folder and mock only UI callbacks.
    # ==========================================
    def setUp(self):
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.store = Store(Path(profile.name) / 'mail.db')
        self.app = SimpleNamespace(service=SimpleNamespace(store=self.store), known_messages=None,
                                   sent_sound_known=None, notify=Mock(), refresh=Mock(), play_system_sound=Mock())

    # ==========================================
    # Function: Create an inbox message with a selectable RFC identity.
    # Method: Give physical copies distinct provider UIDs while keeping the logical identity fixed.
    # ==========================================
    def mail(self, uid, mid='source', account='one'):
        raw = f'From: a@example.invalid\r\nMessage-ID: <{mid}@example.invalid>\r\nSubject: Test\r\n\r\nHi'.encode()
        return self.store.ingest(account, 'INBOX', '7', str(uid), raw)

    # ==========================================
    # Function: Forbid a desktop idle tick from loading the historical inbox, contacts or sent jobs.
    # Method: Use SQLite's read authorizer after establishing the initial notification position.
    # ==========================================
    def test_idle_poll_reads_only_indexes_and_preferences(self):
        self.mail(1)
        OrganizationUI.check_notifications(self.app)
        GeneralUI.check_send_sound(self.app)
        self.assertIsInstance(self.app.known_messages, int)
        original = self.store.db

        # ==========================================
        # Function: Reject any access to mailbox payloads or per-contact rows during an idle tick.
        # Method: Interpose the authorizer on all newly opened store connections.
        # ==========================================
        @contextmanager
        def restricted():
            with original() as db:
                db.set_authorizer(lambda op, table, *rest: sqlite3.SQLITE_DENY if op == sqlite3.SQLITE_READ
                                  and table in ('messages','jobs','address_mailboxes','message_display') else sqlite3.SQLITE_OK)
                yield db

        with patch.object(self.store, 'db', restricted):
            OrganizationUI.check_notifications(self.app)
            GeneralUI.check_send_sound(self.app)
        self.app.notify.assert_not_called()

    # ==========================================
    # Function: Keep physical copies silent and distinguish independent mailbox identities.
    # Method: Mix duplicate arrivals, a read-before-poll source and a different account in one interval.
    # ==========================================
    def test_new_arrivals_and_deletion(self):
        OrganizationUI.check_notifications(self.app)
        self.mail(1)
        self.mail(2)
        self.mail(1, account='two')
        self.store.mark_opened(self.mail(3, 'read'))
        OrganizationUI.check_notifications(self.app)
        self.app.notify.assert_called_once_with('收到新邮件', '2 封新邮件已同步')
        self.app.notify.reset_mock()
        with self.store.db() as db:
            db.execute('DELETE FROM messages')
            self.assertEqual(db.execute('SELECT count(*) FROM notice_arrivals').fetchone()[0], 0)
        self.mail(4, 'different')
        OrganizationUI.check_notifications(self.app)
        self.app.notify.assert_called_once_with('收到新邮件', '1 封新邮件已同步')

    # ==========================================
    # Function: Prevent repeated alerts after more than 500 acknowledgements or a restart.
    # Method: Drain a large due set in finite pages and check that rescheduling creates one new event.
    # ==========================================
    def test_deadlines_over_legacy_limit(self):
        ids = self.store.ingest_many('one', 'INBOX', '7', [
            {'uid':str(i), 'raw':f'From: u@example.invalid\r\nSubject: {i}\r\n\r\nTest'.encode()}
            for i in range(1, 504)])
        now = time.time()
        with self.store.db() as db:
            db.execute('UPDATE messages SET reminder=?', (now-10,))
        OrganizationUI.check_notifications(self.app)
        self.assertEqual(self.app.notify.call_count, 64)
        for _ in range(9):
            OrganizationUI.check_notifications(self.app)
        self.assertEqual(self.app.notify.call_count, len(ids))
        self.app.service.store = Store(self.store.path)
        self.app.known_messages = None
        self.app.notify.reset_mock()
        OrganizationUI.check_notifications(self.app)
        self.app.notify.assert_not_called()
        self.app.service.store.organize(ids[0], reminder=now-1)
        OrganizationUI.check_notifications(self.app)
        self.app.notify.assert_called_once_with('邮件跟进提醒', '1')

    # ==========================================
    # Function: Retain a new reminder entered while the previous deadline is being shown.
    # Method: Reschedule in the display callback and require an acknowledgement of the exact old value.
    # ==========================================
    def test_acknowledgement_does_not_erase_reschedule(self):
        identity = self.mail(1)
        now = time.time()
        self.store.organize(identity, reminder=now-10)
        self.app.notify.side_effect = lambda *_: self.store.organize(identity, reminder=now-1)
        OrganizationUI.check_notifications(self.app)
        self.app.notify.side_effect = None
        OrganizationUI.check_notifications(self.app)
        OrganizationUI.check_notifications(self.app)
        self.assertEqual(self.app.notify.call_count, 2)

    # ==========================================
    # Function: Migrate previously acknowledged deadlines and preserve unacknowledged snoozes.
    # Method: Reconstruct the prior preference and reload the store without the new migration marker.
    # ==========================================
    def test_legacy_reminder_acknowledgements(self):
        identity = self.mail(1)
        due = time.time()-1
        self.store.organize(identity, reminder=due, snoozed_until=due)
        self.store.set_preference('notified_deadlines', {identity+':reminder':due})
        with self.store.db() as db:
            db.execute('DELETE FROM notice_deadlines')
            db.execute("DELETE FROM address_migrations WHERE key='notice-deadlines'")
        self.app.service.store = Store(self.store.path)
        OrganizationUI.check_notifications(self.app)
        self.app.notify.assert_called_once_with('稍后邮件已回到收件箱', 'Test')

    # ==========================================
    # Function: Play the sent sound once even if later sent-copy updates repeat the terminal state.
    # Method: Exercise the normal claim, acceptance and append-status transitions.
    # ==========================================
    def test_send_sound_is_transition_based(self):
        self.store.set_preference('play_send_sound', True)
        GeneralUI.check_send_sound(self.app)
        job = self.store.save_draft('one', {'body':'Hello'}, delivery=(b'Hello', ['to@example.invalid'], '<m>', 1))
        self.store.claim()
        self.store.finish(job, 'sent')
        GeneralUI.check_send_sound(self.app)
        self.store.finish(job, 'sent', copy_status='Saved')
        GeneralUI.check_send_sound(self.app)
        self.app.play_system_sound.assert_called_once()
