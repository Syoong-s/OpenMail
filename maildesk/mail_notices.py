"""Indexed desktop notification candidates and durable, exact reminder acknowledgements."""
import json
import time

from .address_book import own_addresses
from .contact_policies import allows_message_notice, allows_notice, quiet_addresses
from .i18n import text as _tr


# ==========================================
# Function: Track new logical inbox deliveries, completed sends and active deadlines.
# Method: Maintain small indexed records in the same transactions as mail and job changes.
# ==========================================
def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS notice_arrivals(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS notice_deadlines(
            message TEXT NOT NULL, kind TEXT NOT NULL, due REAL NOT NULL, PRIMARY KEY(message,kind));
        CREATE INDEX IF NOT EXISTS notice_due ON notice_deadlines(due);
        CREATE TRIGGER IF NOT EXISTS notice_arrival AFTER INSERT ON messages
        WHEN new.account<>'@local' AND upper(new.folder)='INBOX' AND new.seen=0
          AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.account=new.account
              AND m.message_id=new.message_id AND m.id<>new.id)
        BEGIN INSERT INTO notice_arrivals(message) VALUES(new.id); END;
        CREATE TRIGGER IF NOT EXISTS notice_cleanup AFTER DELETE ON messages BEGIN
            DELETE FROM notice_arrivals WHERE message=old.id;
            DELETE FROM notice_deadlines WHERE message=old.id;
        END;
        INSERT OR IGNORE INTO navigation_revision VALUES('sent',0);
        CREATE TRIGGER IF NOT EXISTS notice_sent AFTER UPDATE OF state ON jobs
        WHEN old.state<>'sent' AND new.state='sent' BEGIN
            UPDATE navigation_revision SET value=value+1 WHERE topic='sent';
        END;
    """)
    for kind in ('snoozed_until', 'reminder'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS notice_{kind} AFTER UPDATE OF {kind} ON messages
            WHEN old.{kind}<>new.{kind} BEGIN
                DELETE FROM notice_deadlines WHERE message=new.id AND kind='{kind}';
                INSERT INTO notice_deadlines SELECT new.id,'{kind}',new.{kind} WHERE new.{kind}>0;
            END""")
    if not db.execute("SELECT 1 FROM address_migrations WHERE key='notice-deadlines'").fetchone():
        # Existing deadlines predate the triggers. Preserve acknowledgements from older versions.
        db.execute("""INSERT OR IGNORE INTO notice_deadlines
            SELECT id,'snoozed_until',snoozed_until FROM messages WHERE snoozed_until>0
            UNION ALL SELECT id,'reminder',reminder FROM messages WHERE reminder>0""")
        old = db.execute("SELECT value FROM preferences WHERE key='notified_deadlines'").fetchone()
        if old:
            for name, due in json.loads(old[0]).items():
                identity, _, kind = name.rpartition(':')
                db.execute('DELETE FROM notice_deadlines WHERE message=? AND kind=? AND due=?', (identity, kind, due))
        db.execute("INSERT INTO address_migrations VALUES('notice-deadlines','1')")


# ==========================================
# Function: Count unread arrivals since the previous poll without loading mail contents.
# Method: Read a fixed sequence range and apply the inbox's effective priority and contact policies.
# ==========================================
def incoming(db, store, previous, latest, quiet, own, known):
    from .store import EFFECTIVE_PRIORITY_SQL
    priority = ' AND ' + EFFECTIVE_PRIORITY_SQL if store.preference('notify_priority_only', False) else ''
    rows = db.execute("""SELECT id,account,message_id,coalesce(d.raw_from,sender) AS raw_from
        FROM notice_arrivals a JOIN messages ON messages.id=a.message
        LEFT JOIN message_display d ON d.message=a.message
        WHERE a.sequence>? AND a.sequence<=? AND remote_gone=0 AND seen=0
        AND upper(folder)='INBOX'""" + priority, (previous, latest))
    return sum(1 for row in rows if row['id'] not in known and (row['account'],row['message_id']) not in known
               and allows_message_notice(store, row, quiet, own))


# ==========================================
# Function: Dispatch only new notifications and reminders currently due.
# Method: Read indexed positions first, defer contact lookups and acknowledge exact deadline versions.
# ==========================================
def check(app):
    store = app.service.store
    now = time.time()
    previous = app.known_messages
    # Convert any caller-supplied identity snapshot to a single cursor on its first poll.
    known = previous if isinstance(previous, set) else ()
    if isinstance(previous, set):
        previous = 0
    with store.db() as db:
        db.execute('BEGIN')
        latest, due, receipts, known_receipts, enabled = db.execute("""
            SELECT coalesce((SELECT max(sequence) FROM notice_arrivals),0),
                   EXISTS(SELECT 1 FROM notice_deadlines WHERE due<=?),
                   (SELECT count(*) FROM read_receipts),
                   coalesce((SELECT json_extract(value,'$') FROM preferences WHERE key='notified_receipt_count'),0),
                   coalesce((SELECT json_extract(value,'$') FROM preferences WHERE key='receipt_notifications'),'on')
        """, (now,)).fetchone()
        check_mail = previous is not None and latest > previous
        check_receipts = enabled == 'on' and receipts != known_receipts
        if not check_mail and not check_receipts and not due:
            app.known_messages = latest
            return
        quiet = quiet_addresses(db)
        own = own_addresses(store)
        visible = 0
        if check_receipts and receipts > known_receipts:
            recent = db.execute('SELECT recipient FROM read_receipts ORDER BY received DESC LIMIT ?',
                                (receipts - known_receipts,))
            visible = sum(1 for row in recent if allows_notice(row[0], quiet))
        new = incoming(db, store, previous, latest, quiet, own, known) if check_mail else 0
        deadlines = db.execute("""SELECT m.id,n.kind,n.due,m.subject,coalesce(d.raw_from,m.sender) AS raw_from
            FROM notice_deadlines n JOIN messages m ON m.id=n.message
            LEFT JOIN message_display d ON d.message=m.id
            WHERE n.due<=? AND m.remote_gone=0 ORDER BY n.due LIMIT 64""", (now,)).fetchall() if due else []
    if visible:
        app.notify(_tr('收到阅读回执'), _tr('{0} 位收件人返回了显示回执').format(visible))
    if check_receipts:
        store.set_preference('notified_receipt_count', receipts)
    if new:
        app.notify(_tr('收到新邮件'), _tr('{0} 封新邮件已同步').format(new))
    app.known_messages = latest
    if deadlines:
        for row in deadlines:
            if allows_message_notice(store, row, quiet, own):
                title = _tr('稍后邮件已回到收件箱') if row['kind']=='snoozed_until' else _tr('邮件跟进提醒')
                app.notify(title, row['subject'])
        with store.db() as db:
            db.executemany('DELETE FROM notice_deadlines WHERE message=? AND kind=? AND due=?',
                           [(row['id'],row['kind'],row['due']) for row in deadlines])
        app.refresh()
