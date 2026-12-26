"""Measure local mailbox operations with a disposable synthetic profile and no provider."""
import argparse
import base64
import gc
import json
from functools import partial
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace


# ==========================================
# Function: Measure one synchronous operation independently of synthetic setup.
# Method: Use either per-call Python allocations or the Linux process high-water mark without tracing.
# ==========================================
def measure(operation, *, rss):
    gc.collect()
    if rss:
        import resource
    else:
        tracemalloc.start()
    try:
        start = time.perf_counter()
        result = operation()
        elapsed = time.perf_counter() - start
        if rss:
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        else:
            peak = tracemalloc.get_traced_memory()[1] / 1048576
    finally:
        if not rss:
            tracemalloc.stop()
    label = 'process_peak_to_date_mib' if rss else 'python_peak_mib'
    return {'seconds': round(elapsed, 6), label: round(peak, 3)}, result


# ==========================================
# Function: Keep functional checks active when Python optimization is enabled.
# Method: Abort a run before reporting timings for an incomplete or incorrect operation.
# ==========================================
def check(condition, operation):
    if not condition:
        raise RuntimeError(f'Unexpected result from {operation}')


# ==========================================
# Function: Measure delivery preparation in a fresh process with no earlier mailbox workload.
# Method: Save, queue and claim one draft with a chosen attachment size and no running sender.
# ==========================================
def outbox_sample(service, account, sample, size):
    encoded = base64.b64encode(b'F' * (size * 1048576)).decode('ascii')
    payload = {'account': account.id, 'id': 'test', 'to': 'test@example.invalid', 'body': 'hello',
               'attachments': [{'name': 'f.txt', 'base64': encoded}]}
    metrics = {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version, 'attachment_mib': size}
    metrics['save'], saved = sample(lambda: service.compose(payload))
    check(saved['state'] == 'draft', 'draft')
    metrics['queue'], queued = sample(lambda: service.compose(payload, send=True))
    check(queued['state'] == 'queued', 'queue')
    metrics['claim'], job = sample(service.store.claim)
    check(job['id'] == saved['id'] == queued['id'] and len(job['raw']) > size * 1048576, 'claim')
    return metrics


# ==========================================
# Function: Supply the same 32 KiB text messages to both storage and desktop runs.
# Method: Ingest small batches and finish navigation backfill before measuring.
# ==========================================
def populate(store, account, uids):
    from maildesk.navigation_index import backfill
    body = b'Plain example.  ' * 2048
    for offset in range(0, len(uids), 16):
        sources = [{'uid': uid, 'raw': b'From: user@example.invalid\r\nMessage-ID: <' +
                    uid.encode() + b'@example.invalid>\r\nSubject: Benchmark\r\n\r\n' + body}
                   for uid in uids[offset:offset + 16]]
        store.ingest_many(account, 'INBOX', '7', sources)
    while not backfill(store):
        pass


# ==========================================
# Function: Prepare a disposable desktop inbox outside the measured GTK process.
# Method: Use the demo account and keep the first page independent of grouping preferences.
# ==========================================
def seed_desktop(directory, count):
    from maildesk.store import Store
    store = Store(directory / 'mail.sqlite3')
    populate(store, 'demo', [str(i + 1) for i in range(count)])
    store.set_preference('active_inbox_view', 'classic')
    store.set_preference('notifications', 'off')


# ==========================================
# Function: Measure idle Linux desktop memory and CPU with the real GTK event loop.
# Method: Wait for the list to settle, then sample resident memory for ten seconds.
# ==========================================
def desktop_sample(root, count):
    import ctypes
    import multiprocessing
    import os
    from statistics import median
    from unittest.mock import patch
    for key in ('APPDATA', 'LOCALAPPDATA', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_CACHE_HOME'):
        (root / key).mkdir()
        os.environ[key] = str(root / key)
    directory = root / 'mail'
    seed = multiprocessing.get_context('spawn').Process(target=seed_desktop, args=(directory, count))
    seed.start()
    seed.join()
    check(seed.exitcode == 0, 'desktop setup')
    from maildesk.desktop import DesktopApp
    options = SimpleNamespace(demo=True, config=root / 'accounts.json', data=directory,
                              self_test=False, report=None, screenshot=None)
    samples, errors = [], []
    metrics = {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version, 'extra_messages': count}
    displayed = ready = started = cpu = None
    deadline = time.monotonic() + max(60, count / 20)

    # ==========================================
    # Function: Sample a settled first page without blocking GTK or keeping an open mail.
    # Method: Measure the current process only, then shut down through normal desktop cleanup.
    # ==========================================
    def observe(unused):
        nonlocal displayed, ready, started, cpu
        try:
            now = time.monotonic()
            check(now < deadline, 'desktop timeout')
            if app.total < count or not app.rows or getattr(app, 'list_renderer', None):
                ready = None
                check(not samples, 'stable inbox')
                return 1
            displayed = displayed or now
            if ready is None:
                with app.service.store.db() as db:
                    done = db.execute("""SELECT EXISTS(SELECT 1 FROM address_migrations WHERE key='complete')
                        AND EXISTS(SELECT 1 FROM preferences WHERE key='verification_classifier_revision'
                                   AND CAST(value AS INTEGER)>=1)""").fetchone()[0]
                if not done or app.local_loader.address_running:
                    return 1
                ready = now
                metrics['background_seconds'] = round(ready - displayed, 3)
            if now - ready < 4:
                return 1
            if started is None:
                started, cpu = now, time.process_time()
            if now - started < len(samples):
                return 1
            status = Path('/proc/self/status').read_text().splitlines()
            samples.append(next(int(line.split()[1]) for line in status if line.startswith('VmRSS:')) / 1024)
            if len(samples) < 11:
                return 1
            metrics.update(inbox_total=app.total, visible_rows=len(app.rows), idle_rss_mib=round(median(samples), 3),
                           cpu_percent=round(100 * (time.process_time() - cpu) / (now - started), 3),
                           seconds=round(now - started, 3))
        except Exception as exc:
            errors.append(exc)
        app.on_delete(force=True)
        return 0

    with (patch('maildesk.transport.imap_connection', side_effect=AssertionError('Unexpected IMAP')) as imap,
          patch('maildesk.transport.deliver', side_effect=AssertionError('Unexpected SMTP')) as smtp):
        app = DesktopApp(options)
        callback = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(observe)
        app.g.g_timeout_add(200, ctypes.cast(callback, ctypes.c_void_p), None)
        app.run()
        if errors:
            raise errors[0]
        check(not imap.called and not smtp.called and 'idle_rss_mib' in metrics, 'isolated GTK run')
    return metrics


# ==========================================
# Function: Benchmark cache operations against an isolated source checkout.
# Method: Populate a real store in small batches, then verify each measured result.
# ==========================================
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--messages', type=int, default=500)
    parser.add_argument('--desktop', action='store_true', help='Measure idle GTK on a Linux desktop with a demo inbox')
    parser.add_argument('--rss', action='store_true',
                        help='Disable tracing and measure cumulative Linux process peak RSS including setup')
    parser.add_argument('--outbox-mib', type=int, metavar='SIZE',
                        help='Run only draft, queue and claim with one attachment of 1 to 20 MiB')
    args = parser.parse_args()
    if (args.rss or args.desktop) and sys.platform != 'linux':
        parser.error('--rss and --desktop require Linux')
    if args.desktop and (args.rss or args.outbox_mib is not None):
        parser.error('Run --desktop separately from --rss and --outbox-mib')
    sample = partial(measure, rss=args.rss)
    if args.messages < 1:
        parser.error('--messages must be positive')
    if args.outbox_mib is not None and not 1 <= args.outbox_mib <= 20:
        parser.error('--outbox-mib requires a size from 1 to 20 MiB')
    if not (args.source / 'maildesk/store.py').is_file():
        parser.error('--source must point to a TeleMail source tree')
    sys.path.insert(0, str(args.source.resolve()))
    if args.desktop:
        with tempfile.TemporaryDirectory(prefix='telemail-desktop-') as temporary:
            print(json.dumps(desktop_sample(Path(temporary), args.messages), indent=2))
        return
    from maildesk.cache_maintenance import purge_messages
    from maildesk.config import Account
    from maildesk.desktop_forms import Composer
    from maildesk.desktop_general import GeneralUI
    from maildesk.desktop_organization import OrganizationUI
    from maildesk.desktop_preferences import cached_attachments
    from maildesk.mime import parse_message
    from maildesk.service import MailService

    metrics = {'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version,
               'messages': args.messages, 'body_kib': 32}
    with tempfile.TemporaryDirectory(prefix='telemail-benchmark-') as directory:
        account = Account('test', 'me@example.invalid', 'imap.invalid', 'smtp.invalid')
        service = MailService(directory, [account])
        store = service.store
        store.cache_dir = Path(directory) / 'cache'
        if args.outbox_mib:
            try:
                print(json.dumps(outbox_sample(service, account, sample, args.outbox_mib), indent=2))
            finally:
                service.close()
            return
        uids = [str(i + 1) for i in range(args.messages)]
        started = time.perf_counter()
        populate(store, account.id, uids)
        metrics['ingest_and_index'] = {'seconds': round(time.perf_counter() - started, 6)}
        notices = []
        app = SimpleNamespace(service=service, known_messages=None, sent_sound_known=None,
                              notify=lambda *args: notices.append(args), refresh=lambda: None,
                              update_reply_draft_cards=lambda: None)

        # ==========================================
        # Function: Poll both periodic desktop notification sources.
        # Method: Exercise production SQLite queries without creating any real GTK windows.
        # ==========================================
        def poll():
            GeneralUI.check_send_sound(app)
            OrganizationUI.check_notifications(app)

        poll()
        metrics['idle_notifications'], _ = sample(poll)
        check(not notices, 'idle notifications')
        membership = set(uids)
        seen = dict.fromkeys(uids, False)
        metrics['unchanged_sync'], _ = sample(lambda: store.reconcile(account.id, 'INBOX', '7', membership, seen))
        metrics['inbox'], inbox = sample(lambda: store.list_messages(all_items=True))
        check(len(inbox['items']) == args.messages, 'inbox')
        del inbox
        store.category_rule(account.id, '@example.invalid', 'newsletter')
        metrics['reclassify'], count = sample(store.reclassify)
        check(count == args.messages and store.list_messages(category='newsletter')['total'] == count, 'reclassification')
        store.set_preference('autodownload_attachments', True)
        metrics['attachment_messages'] = 32
        attachment = base64.encodebytes(b'X' * 131072)
        for i in range(metrics['attachment_messages']):
            raw = (f'From: user@example.invalid\r\nMessage-ID: <file{i}@example.invalid>\r\n'
                   'Content-Type: application/octet-stream\r\nContent-Transfer-Encoding: base64\r\n'
                   'Content-Disposition: attachment; filename="sample.bin"\r\n\r\n').encode() + attachment
            store.ingest(account.id, 'Files', '8', str(i + 1), raw)
        check(cached_attachments(store) == metrics['attachment_messages'], 'initial attachment expansion')
        metrics['cached_attachments'], written = sample(lambda: cached_attachments(store))
        check(written == 0, 'warm attachment sweep')
        encoded = base64.b64encode(b'X' * 2097152).decode()
        payload = {'account': account.id, 'id': 'draft', 'to': 'you@example.invalid', 'body': 'Sample',
                   'attachments': [{'name': 'sample.bin', 'base64': encoded}]}
        editor = Composer.__new__(Composer)
        editor.app, editor.identity, editor.attachments = app, payload['id'], payload['attachments']
        editor.editor_baseline, editor.reply = {}, {}
        editor.value = lambda key: payload.get(key, '')
        editor.rich = SimpleNamespace(html=lambda: '')
        editor.g, editor.note = SimpleNamespace(label=lambda *args: None), 0
        editor.closed = editor.busy = False
        editor.last_autosave, editor.last_snapshot = 0, ''
        check(editor.autosave(force=True), 'initial draft autosave')
        editor.last_autosave = 0
        metrics['idle_autosave_2mib'], saved = sample(editor.autosave)
        check(saved, 'idle autosave')
        metrics['queue_2mib'], job = sample(lambda: service.compose(payload, send=True))
        check(job['state'] == 'queued', 'outbox')
        metrics['claim_2mib'], claimed = sample(store.claim)
        check(claimed['id'] == job['id'] and len(claimed['raw']) > 2097152, 'outbox claim')
        metrics['parse_2mib'], parsed = sample(lambda: parse_message(claimed['raw']))
        check(parsed['attachments'][0]['size'] == 2097152, 'MIME attachment size')
        del claimed
        evidence = {'INBOX': ('7', membership), 'Files': ('8', set())}
        metrics['purge_files'], deleted = sample(lambda: purge_messages(store, account.id, evidence))
        check(deleted == metrics['attachment_messages'], 'cache cleanup')
        service.close()
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()
