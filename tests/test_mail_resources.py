"""Offline regressions for bounded mailbox work and existing profile upgrades."""
from contextlib import contextmanager
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sqlite3
import unittest
from unittest.mock import Mock, patch

from maildesk import navigation_index
from maildesk.desktop_loading import LocalLoader, body_size
from maildesk.desktop_mail_updates import MailUpdatesUI
from maildesk.desktop_preferences import cached_attachments
from maildesk.mime import MIME_CHUNK_BYTES, attachment_content, attachment_length, parse_message, parse_mime
from maildesk.store import Store


# ==========================================
# Function: Exercise real SQLite projections and cache operations without native windows.
# Method: Build disposable synthetic messages and count actual database reads and updates.
# ==========================================
class MailResourceTests(unittest.TestCase):
    # ==========================================
    # Function: Isolate all generated mail and expanded files.
    # Method: Allocate one private temporary profile per test.
    # ==========================================
    def setUp(self):
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.root = Path(profile.name)
        self.store = Store(self.root / 'mail.db')
        self.store.cache_dir = self.root / 'cache'

    # ==========================================
    # Function: Supply one ordinary message with a real MIME attachment.
    # Method: Preserve a known Unicode sender name and preview for migration comparisons.
    # ==========================================
    def attachment(self):
        mail = EmailMessage()
        mail['From'] = '读者 <sender@example.invalid>'
        mail.set_content('原始内容')
        mail.add_attachment(b'example data', maintype='application', subtype='octet-stream', filename='file.bin')
        return self.store.ingest('account', 'INBOX', '7', '1', mail.as_bytes())

    # ==========================================
    # Function: Preserve MIME structure, binary bytes and line endings across input chunks.
    # Method: Compare the previous standard parser on a split CRLF, an 8-bit part and forwarded mail.
    # ==========================================
    def test_chunked_mime_preserves_parts(self):
        head = b'Content-Type: application/octet-stream\r\nContent-Transfer-Encoding: binary\r\n\r\n'
        binary = head + b'A' * (MIME_CHUNK_BYTES - len(head) - 1) + b'\r\n\x00\xff\rB\n'
        mail = EmailMessage()
        mail.set_content('第一行\nNext line', cte='8bit')
        mail.add_attachment(bytes(range(256)) * 520, maintype='application', subtype='octet-stream',
                            filename='附件.bin')
        nested = EmailMessage()
        nested.set_content('转发内容')
        nested.add_attachment(b'inside', maintype='application', subtype='octet-stream', filename='inside.bin')
        mail.add_attachment(nested, filename='message.eml')
        self.assertEqual([item['name'] for item in parse_message(mail.as_bytes())['attachments']],
                         ['附件.bin', 'message.eml'])
        for raw in (binary, mail.as_bytes(policy=policy.SMTP)):
            expected = BytesParser(policy=policy.default).parsebytes(raw)
            actual = parse_mime(raw)
            self.assertEqual(actual.as_bytes(), expected.as_bytes())
            for left, right in zip(actual.walk(), expected.walk(), strict=True):
                self.assertEqual(left.get_content_type(), right.get_content_type())
                self.assertEqual(left.get_payload(decode=True), right.get_payload(decode=True))
        with patch('maildesk.mime.MAX_MESSAGE_BYTES', 16), self.assertRaises(ValueError):
            parse_mime(binary)

    # ==========================================
    # Function: Preserve exact sizes while avoiding eager Base64 expansion on routine ingestion.
    # Method: Compare lengths around line breaks and padding, then check noncanonical fallback behavior.
    # ==========================================
    def test_attachment_length_without_body_decode(self):
        for size in (0,1,2,3,56,57,58,4096):
            part=EmailMessage()
            part.set_content(b'X'*size,maintype='application',subtype='octet-stream',filename='sample.bin')
            with self.subTest(size=size),patch('maildesk.mime.attachment_content',side_effect=AssertionError('eager decode')):
                self.assertEqual(parse_message(part.as_bytes())['attachments'][0]['size'],size)
        part.set_payload('Y Q==\n')
        with patch('maildesk.mime.attachment_content',wraps=attachment_content) as fallback:
            self.assertEqual(attachment_length(part),len(attachment_content(part)))
            fallback.assert_called_once()

    # ==========================================
    # Function: Resume independent draft and mail projection pages after a restart.
    # Method: Remove only compact projections, interrupt the upgrade, then verify both completion cursors.
    # ==========================================
    def test_navigation_backfill_resumes_both_tables(self):
        self.store.ingest_many('one','INBOX','7',[
            {'uid':str(i),'raw':f'From: u@example.invalid\r\nSubject: {i}\r\n\r\nTest'.encode()}
            for i in range(1,131)])
        for i in range(35):
            self.store.save_draft('one',{'body':str(i)},f'job-{i}')
        with self.store.db() as db:
            db.execute('DELETE FROM message_display')
            db.execute('DELETE FROM chat_job_index')
        self.assertFalse(navigation_index.backfill(self.store))
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM message_display').fetchone()[0],128)
            self.assertEqual(db.execute('SELECT count(*) FROM chat_job_index').fetchone()[0],32)
        self.assertTrue(navigation_index.backfill(Store(self.store.path)))
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM message_display').fetchone()[0],130)
            self.assertEqual(db.execute('SELECT count(*) FROM chat_job_index').fetchone()[0],35)
            self.assertEqual(dict(db.execute("SELECT * FROM address_migrations WHERE key LIKE 'navigation-%'")),
                             {'navigation-complete':'2'})

    # ==========================================
    # Function: Keep the inexpensive verification precheck conservative across supported languages.
    # Method: Compare the full recognition path for Chinese, English, quoted and normalized examples.
    # ==========================================
    def test_verification_cue_precheck(self):
        from maildesk.verification_mail import CODE_CUE, possible_code_cue, verification_reason
        cues = ['验证码', '校验码', '验证代码', '认证码', '动态密码', '一次性密码', '安全代码', '登录代码',
                '登入代碼', '驗證碼', 'One-Time Password', 'ONE TIME PASSCODE', 'otp']
        cues.extend(prefix + ' ' + suffix for prefix in
                    ('verification', 'security', 'authentication', 'login', 'sign-in', 'access', 'confirmation')
                    for suffix in ('code', 'PASSCODE', 'PIN', 'PİN', 'PıN'))
        for cue in cues:
            self.assertRegex(cue, CODE_CUE)
            self.assertTrue(possible_code_cue(cue), cue)
        for subject, body in [('验证码', '请输入 814295'), ('Login', 'code 932436 valid for 5 minutes'),
                              ('ＯＴＰ', 'Your code is 516287'), ('登入代碼', '請輸入 512630'),
                              ('Re: hello', 'Hello\n> Verification code 674234 valid for 2 minutes'),
                              ('普通工作邮件', '讨论下周报告的时间。' * 1000)]:
            message = {'subject': subject, 'body': body}
            with patch('maildesk.verification_mail.possible_code_cue', return_value=True):
                expected = verification_reason(message)
            self.assertEqual(verification_reason(message), expected, subject)
        self.assertFalse(possible_code_cue('Ordinary mail. 普通工作邮件。'))

    # ==========================================
    # Function: Skip redundant scans for new profiles while completing interrupted legacy upgrades.
    # Method: Reopen an older mailbox, stop after one row and verify manual corrections survive resumption.
    # ==========================================
    def test_verification_upgrade_only_for_legacy_mail(self):
        from maildesk.classification_upgrade import upgrade_verification
        self.assertEqual(self.store.preference('verification_classifier_revision', 0), 1)
        raw = (b'From: sender@example.invalid\r\nSubject: Verification code\r\n\r\n'
               b'Your code is 586172 and is valid for 2 minutes.')
        ids = self.store.ingest_many('test', 'INBOX', '1', [{'uid': str(i), 'raw': raw} for i in range(1, 4)])
        self.assertEqual(self.store.state(ids[0])['category'], 'verification')
        self.store.update(ids[2], {'category': 'personal'})
        with self.store.db() as db:
            db.execute("UPDATE messages SET category='notification' WHERE override IS NULL")
            db.execute("DELETE FROM preferences WHERE key='verification_classifier_revision'")
        reopened = Store(self.store.path)
        self.assertEqual(reopened.preference('verification_classifier_revision', 0), 0)
        clock = SimpleNamespace(perf_counter=Mock(side_effect=[0, .2]))
        with patch('maildesk.classification_upgrade.time', clock):
            self.assertEqual(upgrade_verification(reopened), 1)
        self.assertFalse(reopened.preference('verification_classifier_revision', 0))
        self.assertEqual(upgrade_verification(reopened), 1)
        self.assertEqual(reopened.preference('verification_classifier_revision', 0), 1)
        self.assertEqual([reopened.state(i)['category'] for i in ids], ['verification', 'verification', 'personal'])
        self.assertEqual(upgrade_verification(reopened), 0)

    # ==========================================
    # Function: Let a temporary database error delay background upgrades without disabling them.
    # Method: Fail both real worker channels once and let the next desktop tick finish indexing.
    # ==========================================
    def test_background_migration_recovers_after_failure(self):
        errors = []
        app = SimpleNamespace(service=SimpleNamespace(store=self.store), closing=False,
                              show_error=errors.append, queue=Queue())
        loader = LocalLoader(app)
        self.addCleanup(loader.close)
        loader.classification_policy = True
        loader.address_due = loader.classification_due = 1
        with patch('maildesk.address_book.backfill', side_effect=sqlite3.OperationalError('busy')), \
                patch('maildesk.classification_upgrade.upgrade_verification', side_effect=sqlite3.OperationalError('busy')):
            loader.tick()
            for _ in range(2):
                complete, result = app.queue.get(timeout=5)
                complete(result)
        self.assertEqual(len(errors), 2)
        self.assertFalse(loader.address_running)
        self.assertGreater(loader.address_due, 1)
        self.assertGreater(loader.classification_due, 1)
        loader.address_due = loader.classification_due = 1
        loader.tick()
        for _ in range(2):
            complete, result = app.queue.get(timeout=5)
            complete(result)
        self.assertEqual(len(errors), 2)
        self.assertFalse(loader.address_running)
        with self.store.db() as db:
            self.assertEqual(db.execute("SELECT value FROM address_migrations WHERE key='navigation-complete'").fetchone()[0], '2')

    # ==========================================
    # Function: Ensure older display tables remain readable before and after background indexing.
    # Method: Replace the disposable projection with its previous schema and old completion marker.
    # ==========================================
    def test_upgrade_old_display_and_refresh(self):
        identity = self.attachment()
        original = self.store.list_messages()
        with self.store.db() as db:
            db.executescript('''DROP TABLE message_display;
                CREATE TABLE message_display(message TEXT PRIMARY KEY,sender_name TEXT,recipients TEXT,raw_from TEXT);
                INSERT INTO message_display SELECT id,json_extract(parsed,'$.sender_name'),'','' FROM messages;
                INSERT OR REPLACE INTO address_migrations VALUES('navigation-complete','1');''')
        store = Store(self.store.path)
        self.assertEqual(store.list_messages(), original)
        self.assertTrue(navigation_index.backfill(store))
        self.assertEqual(store.list_messages(), original)
        with store.db() as db:
            self.assertEqual(tuple(db.execute('SELECT preview,attachment_count FROM message_display').fetchone()),
                             ('原始内容', 1))
            db.execute('UPDATE messages SET body=? WHERE id=?', ('updated', identity))
        self.assertEqual(store.list_messages()['items'][0]['preview'], 'updated')
        self.assertEqual(store.raw_message(identity), self.store.get(identity, raw=True)['raw'])
        with self.assertRaises(KeyError):
            store.raw_message('unknown')

    # ==========================================
    # Function: Confirm that a warm attachment sweep never reads raw or parsed messages.
    # Method: Deny those columns in SQLite, then delete the cached target and verify recovery.
    # ==========================================
    def test_attachment_hit_uses_only_metadata(self):
        identity = self.attachment()
        self.store.set_preference('autodownload_attachments', True)
        self.assertTrue(navigation_index.backfill(self.store))
        self.assertEqual(cached_attachments(self.store), 1)
        original = self.store.db

        # ==========================================
        # Function: Detect accidental payload reads independently of the store API in use.
        # Method: Refuse queries accessing the large columns while the marker is present.
        # ==========================================
        @contextmanager
        def metadata_only():
            with original() as db:
                db.set_authorizer(lambda op, table, column, *rest: sqlite3.SQLITE_DENY
                                  if op == sqlite3.SQLITE_READ and table == 'messages' and column in ('body', 'raw', 'parsed')
                                  else sqlite3.SQLITE_OK)
                yield db

        with patch.object(self.store, 'db', metadata_only):
            self.assertEqual(cached_attachments(self.store), 0)
        next(self.store.cache_dir.rglob('.complete-v2')).unlink()
        target = next(self.store.cache_dir.rglob('*.bin'))
        target.unlink()
        self.assertEqual(cached_attachments(self.store), 1)
        self.assertEqual(target.read_bytes(), b'example data')
        with self.store.db() as db:
            db.execute('UPDATE messages SET raw=raw WHERE id=?', (identity,))
            self.assertIsNone(db.execute('SELECT attachment_digest FROM message_display').fetchone()[0])

    # ==========================================
    # Function: Keep reclassification bounded across pages, accounts and user overrides.
    # Method: Count per-account rule reads and reject redundant category updates on a second pass.
    # ==========================================
    def test_reclassify_pages_and_manual_overrides(self):
        for account, category in [('one', 'newsletter'), ('two', 'notification')]:
            ids = self.store.ingest_many(account, 'INBOX', '7', [
                {'uid': str(i), 'raw': f'From: user@example.invalid\r\nSubject: {i}\r\n\r\nSample'.encode()}
                for i in range(1, 132)])
            self.store.update(ids[-1], {'category': 'verification'})
            self.store.category_rule(account, '@example.invalid', category)
        with patch.object(self.store, 'sender_rules', wraps=self.store.sender_rules) as rules:
            self.assertEqual(self.store.reclassify(), 260)
            self.assertEqual(rules.call_count, 2)
        self.assertEqual(self.store.list_messages(category='newsletter', account='one')['total'], 130)
        self.assertEqual(self.store.list_messages(category='notification', account='two')['total'], 130)
        self.assertEqual(self.store.list_messages(category='verification')['total'], 2)
        with self.store.db() as db:
            db.execute("""CREATE TRIGGER reject_rewrites BEFORE UPDATE OF category ON messages
                BEGIN SELECT RAISE(ABORT,'unchanged category'); END""")
        self.assertEqual(self.store.reclassify(), 260)

    # ==========================================
    # Function: Show new categories, reasons and labels while keeping the selected MIME body intact.
    # Method: Commit real changes and forbid loading another full message when the UI receives them.
    # ==========================================
    def test_open_reader_uses_current_compact_state(self):
        identity = self.attachment()
        message = self.store.get(identity)
        original = message['parsed']
        category = 'notification' if message['category'] != 'notification' else 'personal'
        app = SimpleNamespace(current=message, selected=identity, view='inbox', g=Mock(), widget=lambda name:name,
                              service=SimpleNamespace(store=self.store), refresh=Mock(), update_quick_buttons=Mock(),
                              sync_mail_menu=Mock(), render_message_tags=Mock())
        self.store.update(identity, {'category': category, 'priority': True})
        self.store.organize(identity, labels=['项目'], reminder=1234)
        with patch.object(self.store, 'get', side_effect=AssertionError('reloaded body')), \
                patch('maildesk.desktop_mail_updates.state_action'):
            MailUpdatesUI.mail_changed(app, [identity])
        self.assertIs(app.current['parsed'], original)
        self.assertEqual(app.current['category'], category)
        self.assertEqual(app.current['override'], category)
        self.assertEqual(app.current['reason'], '你手动设置的分类')
        self.assertTrue(app.current['effective_priority'])
        self.assertEqual((app.current['labels'], app.current['reminder']), (['项目'], 1234))
        app.render_message_tags.assert_called_once_with(app.current)
        app.g.gtk_combo_box_set_active_id.assert_called_once_with('message_category', category.encode())

    # ==========================================
    # Function: Keep the rich body cache bounded without repeatedly counting shared image data.
    # Method: Test aliasing, content invalidation and an entry too large for a small test budget.
    # ==========================================
    def test_body_cache_accounts_for_shared_nodes(self):
        shared = 'a' * 100000
        self.assertLess(body_size([shared] * 10), 110000)
        loader = LocalLoader(SimpleNamespace())
        self.addCleanup(loader.close)
        parsed = {'body': 'plain', 'html': '', 'headers': {}, 'attachments': []}
        first = loader.prepare_body('id', parsed)
        self.assertIs(loader.prepare_body('id', dict(parsed)), first)
        self.assertIsNot(loader.prepare_body('id', dict(parsed, body='different')), first)
        with patch('maildesk.desktop_loading.BODY_CACHE_BYTES', 4096):
            large = loader.prepare_body('another', dict(parsed, body=shared))
            self.assertGreater(large['_bytes'], 4096)
            self.assertEqual(len(loader.bodies), 2)
