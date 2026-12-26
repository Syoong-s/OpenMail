"""Deterministic local tests for outbox races, attachment limits and worker recovery."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from maildesk.composer_window import Composer
from maildesk.config import Account
from maildesk.desktop_loading import LocalLoader
from maildesk.mime import attachment_size, file_attachment
from maildesk.service import MailService


# ==========================================
# Function: Verify the service boundary without contacting an SMTP or IMAP provider.
# Method: Exercise actual SQLite transactions in a fresh profile with synthetic mail only.
# ==========================================
class OutboxIntegrityTests(unittest.TestCase):
    # ==========================================
    # Function: Prepare a stable draft identity and one non-routable test account.
    # Method: Keep automatic polling off except for the isolated worker test.
    # ==========================================
    def setUp(self):
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = Path(profile.name)
        self.account = Account('test', 'me@example.invalid', 'imap.invalid', 'smtp.invalid')
        self.service = MailService(self.root, [self.account])
        self.addCleanup(self.service.close)
        self.store = self.service.store
        self.payload = {'account': 'test', 'id': 'shared', 'to': 'friend@example.invalid', 'body': 'draft'}

    # ==========================================
    # Function: Exercise the native editor's autosave logic without loading GTK.
    # Method: Use a real local worker and database with replaceable text and label controls.
    # ==========================================
    def editor(self):
        editor=Composer.__new__(Composer)
        app=SimpleNamespace(service=self.service,update_reply_draft_cards=Mock())
        app.local_loader=LocalLoader(app)
        self.addCleanup(app.local_loader.close)
        editor.app=app
        editor.identity='shared'
        editor.g=Mock()
        editor.note=0
        editor.closed=editor.busy=False
        editor.attachments=[{'name':'sample.txt','base64':'YWJj' * 128}]
        editor.editor_baseline={}
        editor.reply={}
        editor.value=lambda key:self.payload.get(key,'')
        editor.rich=Mock()
        editor.rich.html.return_value=''
        editor.last_snapshot=None
        editor.last_autosave=0
        editor.draft_changed()
        return editor

    # ==========================================
    # Function: Keep typing and attachment removals independent of an earlier timer save.
    # Method: Hold the worker, edit fields and verify the captured and forced versions separately.
    # ==========================================
    def test_editor_autosave_tracks_new_edits(self):
        editor=self.editor()
        entered=threading.Event()
        release=threading.Event()
        write=self.service.compose

        # ==========================================
        # Function: Pause persistence without blocking the test's simulated GTK thread.
        # Method: Release the real service call after a second edit is complete.
        # ==========================================
        def delayed(payload):
            entered.set()
            self.assertTrue(release.wait(5))
            return write(payload)

        with patch.object(self.service,'compose',side_effect=delayed):
            try:
                self.assertTrue(editor.autosave())
                self.assertTrue(entered.wait(3))
                self.assertIs(editor.pending_autosave[1]['attachments'][0]['base64'],editor.attachments[0]['base64'])
                self.payload['body']='newer edit'
                editor.attachments.clear()
                editor.editor_baseline['subject']='new baseline'
                editor.draft_changed()
                self.assertTrue(editor.autosave())
            finally:
                release.set()
            editor.pending_autosave[0].result(timeout=3)
            self.assertTrue(editor.autosave())
        self.assertEqual(editor.draft_state,'dirty')
        old=self.store.job('shared')['draft']
        self.assertEqual(old['body'],'draft')
        self.assertEqual(old['editor_baseline'],{})
        self.assertEqual(len(old['attachments']),1)
        self.assertTrue(editor.autosave(force=True))
        new=self.store.job('shared')['draft']
        self.assertEqual(new['body'],'newer edit')
        self.assertEqual(new['attachments'],[])
        editor.last_autosave=0
        editor.rich.html.reset_mock()
        self.assertTrue(editor.autosave())
        editor.rich.html.assert_not_called()

    # ==========================================
    # Function: Prevent a failed background write from being treated as a successful close.
    # Method: Reject the first timer write, then save again through the real durable path.
    # ==========================================
    def test_editor_autosave_failure_blocks_close(self):
        editor=self.editor()
        with patch.object(self.service,'compose',side_effect=OSError('disk full')):
            self.assertTrue(editor.autosave())
            self.assertFalse(editor.autosave(force=True))
            self.assertEqual(editor.draft_state,'error')
            self.assertFalse(editor.closed)
            self.assertEqual(self.store.jobs(),[])
        self.assertTrue(editor.autosave(force=True))
        self.assertEqual(self.store.job('shared')['draft']['body'],'draft')

    # ==========================================
    # Function: Prevent a failed final preference write from leaving a deliverable job behind.
    # Method: Force SQLite to abort the last write and inspect the unchanged editor state.
    # ==========================================
    def test_failed_commit_preserves_previous_draft(self):
        self.service.compose(self.payload)
        with self.store.db() as db:
            db.execute("""CREATE TRIGGER block_sender BEFORE INSERT ON preferences
                WHEN new.key='last_from_account' BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.compose(dict(self.payload, body='new content'), send=True)
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.job('shared')['draft']['body'], 'draft')

    # ==========================================
    # Function: Keep chat routing and previews consistent with the committed message version.
    # Method: Replace legacy triggers, edit, queue and reschedule, then verify rollback on index failure.
    # ==========================================
    def test_chat_projection_and_reschedule_are_atomic(self):
        with self.store.db() as db:
            db.executescript("""CREATE TRIGGER chat_job_insert_v2 AFTER INSERT ON jobs
                BEGIN SELECT RAISE(ABORT,'legacy insert'); END;
                CREATE TRIGGER chat_job_update_v2 AFTER UPDATE OF draft ON jobs
                BEGIN SELECT RAISE(ABORT,'legacy update'); END;""")
        self.store = self.service.store = type(self.store)(self.store.path)
        first = dict(self.payload, chat_key='first', subject='First subject', body='测试' * 64)
        second = dict(first, chat_key='second', subject='Revised subject', body='edited',
                      attachments=[{'name':'text.txt','base64':'YWJj'}])
        self.service.compose(first)
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM chat_job_index").fetchone()),
                             ('shared', 'first', first['body'][:100], 'First subject'))
            db.execute("""CREATE TRIGGER no_chat BEFORE UPDATE ON chat_job_index
                BEGIN SELECT RAISE(ABORT,'index failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.service.compose(second, send=True)
        self.assertEqual(self.store.job('shared')['draft']['body'], first['body'])
        self.assertIsNone(self.store.claim())
        with self.store.db() as db:
            db.execute('DROP TRIGGER no_chat')
        self.service.compose(second, send=True)
        self.store.reschedule('shared', time.time() + 300)
        changed = self.store.job('shared')['draft']
        self.assertTrue(changed['scheduled_at'])
        self.assertEqual(changed['attachments'], second['attachments'])
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM chat_job_index").fetchone()),
                             ('shared', 'second', 'edited', 'Revised subject'))
        self.store.cancel('shared')
        self.store.delete_draft('shared')
        with self.store.db() as db:
            self.assertIsNone(db.execute("SELECT * FROM chat_job_index").fetchone())

    # ==========================================
    # Function: Keep the one winning draft, envelope and MIME body consistent under concurrent saves.
    # Method: Start distinct senders of the same draft together and reject all late updates.
    # ==========================================
    def test_concurrent_submit_queues_one_coherent_message(self):
        barrier = threading.Barrier(4)

        # ==========================================
        # Function: Submit conflicting versions after all test threads are ready.
        # Method: Return the winning version and count ordinary state rejections as expected losses.
        # ==========================================
        def submit(index):
            payload = dict(self.payload, to=f'user{index}@example.invalid', body=f'body {index}')
            barrier.wait(timeout=5)
            try:
                self.service.compose(payload, send=True)
            except ValueError:
                return None
            return payload

        with ThreadPoolExecutor(max_workers=4) as workers:
            winners = [value for value in workers.map(submit, range(4)) if value]
        self.assertEqual(len(winners), 1)
        with self.assertRaises(ValueError):
            self.service.compose(self.payload)
        self.assertEqual(self.store.job('shared')['draft']['body'], winners[0]['body'])
        job = self.store.claim()
        self.assertIsNone(self.store.claim())
        self.assertEqual(json.loads(job['envelope']), [winners[0]['to']])
        self.assertEqual(BytesParser(policy=policy.default).parsebytes(job['raw']).get_content().strip(), winners[0]['body'])

    # ==========================================
    # Function: Reject invalid attachment shapes and excess size before allocating outgoing MIME.
    # Method: Use small limits to test padding and aggregate budgets shared by both editors.
    # ==========================================
    def test_attachment_budget_and_invalid_inputs(self):
        path = self.root / 'attachment.bin'
        path.write_bytes(b'1234')
        items = [file_attachment(path, [])]
        self.assertEqual(attachment_size(items), 4)
        self.assertEqual(attachment_size([{'name': 'f', 'base64': 'YWI='}]), 2)
        with patch('maildesk.mime.MAX_MESSAGE_BYTES', 7):
            with self.assertRaises(ValueError):
                file_attachment(path, items)
            with patch('maildesk.service.compose') as serialize, self.assertRaises(ValueError):
                self.service.compose(dict(self.payload, attachments=items * 2), send=True)
            serialize.assert_not_called()
        for invalid in (None, [42], [{}], [{'name': 'f', 'base64': '===='}],
                        [{'name': 'f', 'base64': 'AA!A'}], [{'name': 'f\nx', 'base64': 'YQ=='}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.service.compose(dict(self.payload, attachments=invalid))
        self.assertEqual(self.store.jobs(), [])

    # ==========================================
    # Function: Keep autosave free of binary expansion and prevent double MIME serialization.
    # Method: Count actual decoder and wire generator calls on a synthetic attachment.
    # ==========================================
    def test_one_serialization_and_lazy_draft(self):
        payload = dict(self.payload, attachments=[{'name': 'file.bin', 'base64': 'eHl6'}])
        with patch('maildesk.service.base64.b64decode', side_effect=AssertionError('decoded draft')):
            self.service.compose(payload)
        original = EmailMessage.as_bytes
        with patch.object(EmailMessage, 'as_bytes', autospec=True, side_effect=original) as serialized:
            self.service.compose(payload, send=True)
            self.assertEqual(serialized.call_count, 1)
        job = self.store.claim()
        self.assertNotIn('draft', job)
        message = BytesParser(policy=policy.default).parsebytes(job['raw'])
        self.assertEqual(next(message.iter_attachments()).get_payload(decode=True), b'xyz')

    # ==========================================
    # Function: Never deliver a scheduled message through a replacement email address.
    # Method: Reuse a stable configuration ID with a new mailbox before claiming the job.
    # ==========================================
    def test_reused_account_id_blocks_delivery(self):
        self.service.compose(self.payload, send=True)
        self.service.accounts['test'] = replace(self.account, email='other@example.invalid')
        with patch('maildesk.transport.deliver') as deliver:
            self.assertTrue(self.service.process_one())
            deliver.assert_not_called()
        self.assertEqual(self.store.job('shared')['state'], 'failed')

    # ==========================================
    # Function: Protect pre-upgrade scheduled jobs even though they have no saved sender address.
    # Method: Use the older enqueue path with a matching, changed, absent or ambiguous From header.
    # ==========================================
    def test_legacy_queue_requires_matching_sender(self):
        headers = [b'From: Example <me@example.invalid>', b'From: other@example.invalid',
                   b'Subject: empty', b'From: me@example.invalid\r\nFrom: other@example.invalid']
        with patch('maildesk.transport.deliver', return_value={}) as deliver, \
                patch('maildesk.transport.append_sent', return_value='saved'):
            for i, header in enumerate(headers):
                job = self.store.save_draft('test', {'body':'old'})
                raw = header + b'\r\nTo: friend@example.invalid\r\n\r\nold'
                self.store.enqueue(job, raw, ['friend@example.invalid'], f'<{i}@example.invalid>', 1)
                self.assertTrue(self.service.process_one())
                self.assertEqual(self.store.job(job)['state'], 'sent' if i == 0 else 'failed')
            self.assertEqual(deliver.call_count, 1)

    # ==========================================
    # Function: Continue draining the outbox when a background sync fails outside an account loop.
    # Method: Fail one sync, stop at the first delivery attempt and check sanitized status.
    # ==========================================
    def test_poll_failure_does_not_kill_delivery(self):
        with patch.object(self.service, 'sync', side_effect=OSError('private test string')), \
                patch.object(self.service, 'process_one', side_effect=self.service.stop_event.set) as process, \
                patch.object(self.service.sync_event, 'wait'):
            self.service.run()
        process.assert_called_once()
        self.assertIn('sync_error', self.service.status)
        self.assertNotIn('private test string', str(self.service.status))
