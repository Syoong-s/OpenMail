"""Local follow-ups for the current civil day, independent of notification delivery."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import time

from .i18n import text as _tr
from .reversible import record

PAGE = 6
OUTBOX = ('failed', 'partial', 'uncertain')


# ==========================================
# Function: Index outstanding work without retaining bodies or duplicating delivery state.
# Method: Use sparse date indexes and drop local acknowledgements whenever a job leaves its state.
# ==========================================
def initialize(db):
    db.executescript("""
        CREATE INDEX IF NOT EXISTS today_reminders ON messages(reminder) WHERE reminder>0;
        CREATE INDEX IF NOT EXISTS today_snoozes ON messages(snoozed_until) WHERE snoozed_until>0;
        CREATE INDEX IF NOT EXISTS today_jobs ON jobs(created) WHERE state IN ('failed','partial','uncertain');
        CREATE TABLE IF NOT EXISTS reviewed_jobs(job TEXT PRIMARY KEY);
        CREATE TRIGGER IF NOT EXISTS review_cleanup AFTER DELETE ON jobs BEGIN
            DELETE FROM reviewed_jobs WHERE job=old.id;
        END;
        CREATE TRIGGER IF NOT EXISTS review_changed AFTER UPDATE OF state,message_id ON jobs
        WHEN new.state<>old.state OR new.message_id IS NOT old.message_id BEGIN
            DELETE FROM reviewed_jobs WHERE job=old.id;
        END;
    """)


# ==========================================
# Function: List outstanding mail and delivery issues in the current account scope.
# Method: Page only small descriptors. Use local midnight boundaries, including on clock-change days.
# ==========================================
def snapshot(store, scope=None, offset=0, now=None):
    from .store import EFFECTIVE_PRIORITY_SQL, SENDER_POLICY_SQL
    now = time.time() if now is None else now
    day = datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0)
    start, end = day.timestamp(), (day+timedelta(days=1)).timestamp()
    params = {'start':start, 'end':end, 'now':now, 'limit':PAGE}
    account = ''
    if scope is not None:
        keys = {'a'+str(i):key for i,key in enumerate(scope)}
        if not keys:return dict(total=0, items=[], offset=0, wake=end)
        account = ' AND account IN ('+','.join(':'+k for k in keys)+')'
        params.update(keys)
    visible = """remote_gone=0 AND spam=0 AND trashed=0 AND NOT EXISTS(
        SELECT 1 FROM folders f WHERE f.account=messages.account AND f.folder=messages.folder
        AND f.special IN ('spam','trash','drafts'))""" + account + ' AND ' + SENDER_POLICY_SQL + "<>'blocked'"
    # A priority mail with a more specific follow-up appears only under that follow-up.
    tasks = f"""
        WITH tasks AS (
            SELECT id, account, message_id, state AS kind, created AS stamp, 0 AS rank
              FROM jobs WHERE state IN ('failed','partial','uncertain') {account}
               AND NOT EXISTS(SELECT 1 FROM reviewed_jobs WHERE job=jobs.id)
            UNION ALL
            SELECT id, account, message_id, 'reminder', reminder, 1 FROM messages
             WHERE reminder>0 AND reminder<:end AND {visible}
            UNION ALL
            SELECT id, account, message_id, 'snoozed_until', snoozed_until, 2 FROM messages
             WHERE snoozed_until>0 AND snoozed_until>=:start AND snoozed_until<=:now AND {visible}
               AND NOT (reminder>0 AND reminder<:end) AND done=0 AND archived=0
            UNION ALL
            SELECT id, account, message_id, 'priority', timestamp, 3 FROM messages
             WHERE timestamp>=:start AND timestamp<:end AND seen=0 AND {visible}
               AND archived=0 AND done=0 AND aside=0 AND folder<>'@sent'
               AND NOT EXISTS(SELECT 1 FROM folders f WHERE f.account=messages.account
                  AND f.folder=messages.folder AND f.special IN ('archive','sent'))
               AND snoozed_until<:start AND reminder=0 AND {EFFECTIVE_PRIORITY_SQL}
        ) """
    with store.db() as db:
        db.execute('BEGIN')
        total = db.execute(tasks+'SELECT count(*) FROM tasks', params).fetchone()[0]
        offset = max(0,min(offset,(total-1)//PAGE*PAGE))
        params['offset'] = offset
        items = db.execute(tasks+"""
            SELECT page.*,coalesce(nullif(m.subject,''),nullif(j.subject,''),
                  CASE WHEN page.rank=0 AND j.subject IS NULL THEN (
                      SELECT nullif(substr(json_extract(draft,'$.subject'),1,160),'')
                      FROM jobs WHERE id=page.id) END,j.preview,'') AS title
              FROM (SELECT * FROM tasks ORDER BY rank,stamp,id LIMIT :limit OFFSET :offset) page
              LEFT JOIN messages m ON page.rank<>0 AND m.id=page.id
              LEFT JOIN chat_job_index j ON page.rank=0 AND j.job=page.id
             ORDER BY rank,stamp,page.id""", params).fetchall() if total else []
        wake = db.execute(f"""SELECT min(snoozed_until) FROM messages WHERE snoozed_until>0
            AND snoozed_until>:now AND snoozed_until<:end AND {visible}""", params).fetchone()[0]
    return dict(total=total,items=[dict(row) for row in items],offset=offset,wake=wake or end)


# ==========================================
# Function: Keep a local review receipt separate from the immutable delivery outcome.
# Method: Require the exact job, creation time, message ID and result when acknowledging or undoing.
# ==========================================
@dataclass(frozen=True)
class Review:
    identity: str
    account: str
    message_id: str
    kind: str
    stamp: float

    # ==========================================
    # Function: Change only whether this delivery result needs local attention.
    # Method: Match the result and update the review marker under one writer, without retrying delivery.
    # ==========================================
    def apply(self, store, undo=False):
        with store.local_action() as db:
            match = db.execute("""SELECT 1 FROM jobs WHERE id=? AND account=? AND message_id IS ?
                AND state=? AND created=?""", (self.identity,self.account,self.message_id,self.kind,self.stamp))
            if self.kind not in OUTBOX or not match.fetchone():
                raise ValueError(_tr('发件箱已更新，请重新查看'))
            statement = 'DELETE FROM reviewed_jobs WHERE job=?' if undo else 'INSERT OR IGNORE INTO reviewed_jobs VALUES(?)'
            if not db.execute(statement,(self.identity,)).rowcount:
                raise ValueError(_tr('发件箱已更新，请重新查看'))
            db.execute("UPDATE navigation_revision SET value=value+1 WHERE topic='jobs'")


# ==========================================
# Function: Complete the single task displayed by the user without touching a newly scheduled reminder.
# Method: Compare its original value inside the reversible action or store a local delivery review.
# ==========================================
def complete(service, item):
    identity, kind = item['id'], item['kind']
    store = service.store
    if kind in OUTBOX:
        review = Review(identity,item['account'],item['message_id'],kind,item['stamp'])
        review.apply(store)
        return 'review', (review,)
    field = {'priority':'timestamp','reminder':'reminder','snoozed_until':'snoozed_until'}[kind]
    action = 'seen' if kind=='priority' else kind

    # ==========================================
    # Function: Validate the selected mail datum before clearing it.
    # Method: Reuse the writer opened by record and the ordinary provider flag journal for read state.
    # ==========================================
    def finish():
        with store.db() as db:
            if not db.execute(f'''SELECT 1 FROM messages WHERE id=? AND account=? AND message_id=?
                AND {field}=? AND remote_gone=0 AND trashed=0 AND spam=0''',
                (identity,item['account'],item['message_id'],item['stamp'])).fetchone():
                raise ValueError(_tr('邮件状态已改变，请重新查看'))
            if kind=='priority':return service.bulk_flags([identity], 'seen', True)
            db.execute(f'UPDATE messages SET {field}=0 WHERE id=?',(identity,))
    return action, record(store,[identity],action,finish)[1]
