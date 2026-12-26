"""Configurable account-scoped inbox retention with durable daily scheduling."""
from .i18n import text as _tr
from datetime import datetime
import json
import math

from . import transport
from .folders import transfer_selected,select_message

DEFAULT_DAYS=365
MAX_DAYS=36500
CHECK_INTERVAL=24*60*60

# ==========================================
# Function: Validate the saved enable switch and age threshold before any mail can move.
# Method: Require a real boolean and an integer number of days between1 and36500.
# ==========================================
def validate_policy(enabled,days):
    if not isinstance(enabled,bool):raise ValueError(_tr('自动清理开关无效'))
    if type(days) is not int or not 1<=days<=MAX_DAYS:raise ValueError(_tr('保留天数须为 1 至 36500 的整数'))
    return enabled,days

# ==========================================
# Function: Read a coherent current retention policy independently of a rendering preference snapshot.
# Method: Fetch both persisted values in one SQLite snapshot and preserve enabled/365-day defaults on upgrade.
# ==========================================
def get_policy(store):
    import json
    with store.db() as db:
        values={row['key']:json.loads(row['value']) for row in db.execute("SELECT key,value FROM preferences WHERE key IN ('mail_retention_enabled','mail_retention_days')")}
    return validate_policy(values.get('mail_retention_enabled',True),values.get('mail_retention_days',DEFAULT_DAYS))

# ==========================================
# Function: Save the complete explicitly approved policy without exposing a partially changed threshold.
# Method: Persist both typed values atomically and invalidate completed checks only on effective changes.
# ==========================================
def save_policy(store,enabled,days):
    enabled,days=validate_policy(enabled,days)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        values={row['key']:json.loads(row['value']) for row in db.execute("SELECT key,value FROM preferences WHERE key IN ('mail_retention_enabled','mail_retention_days','mail_retention_revision')")}
        previous=(values.get('mail_retention_enabled',True),values.get('mail_retention_days',DEFAULT_DAYS))
        if previous!=(enabled,days):
            revision=values.get('mail_retention_revision',0)+1
            db.execute('INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',('mail_retention_revision',json.dumps(revision)))
        db.executemany('INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
            [('mail_retention_enabled',json.dumps(enabled)),('mail_retention_days',json.dumps(days))])

# ==========================================
# Function: Read a coherent policy generation and per-account durable completion marker.
# Method: Use one SQLite snapshot so restart and settings changes cannot borrow another policy's completion.
# ==========================================
def schedule_snapshot(db,account_id):
    key='mail_retention_completed:'+str(account_id)
    values={row['key']:json.loads(row['value']) for row in db.execute('SELECT key,value FROM preferences WHERE key IN (?,?,?,?)',
        ('mail_retention_enabled','mail_retention_days','mail_retention_revision',key))}
    policy=validate_policy(values.get('mail_retention_enabled',True),values.get('mail_retention_days',DEFAULT_DAYS))
    token=(*policy,values.get('mail_retention_revision',0))
    return key,token,values.get(key,{})

# ==========================================
# Function: Run a due account's retention check, including catch-up after the app was closed.
# Method: Resume completed pages under the same policy and timestamp only the final page.
# ==========================================
def run_due(account,store,client,limit=200,now=None,should_yield=None):
    stamp=(now or datetime.now().astimezone()).timestamp()
    with store.db() as db:key,token,state=schedule_snapshot(db,account.id)
    if not token[0]:return {'moved':0,'disabled':True}
    completed=state.get('at') if isinstance(state,dict) else None
    if (isinstance(state,dict) and state.get('policy')==list(token) and type(completed) in (int,float)
            and math.isfinite(completed) and 0<=stamp-completed<CHECK_INTERVAL):
        return {'moved':0,'skipped':True}
    after=state.get('after') if isinstance(state,dict) and state.get('policy')==list(token) else None
    if not (isinstance(after,list) and len(after)==2 and type(after[0]) in (int,float)
            and math.isfinite(after[0]) and isinstance(after[1],str)):
        after=None
    result=expire_inbox(account,store,client,limit,now,should_yield,after=after)
    if result.get('disabled') or result.get('pending'):return result
    cursor=result.pop('after',None)
    if result.get('more') and not cursor:return result
    from .sync_batches import checkpoint
    checkpoint(should_yield)
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        _,current,_=schedule_snapshot(db,account.id)
        if current==token:
            saved={'policy':list(token)}
            if cursor:saved['after']=cursor
            else:saved['at']=(now or datetime.now().astimezone()).timestamp()
            db.execute('INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                (key,json.dumps(saved)))
    return result

# ==========================================
# Function: Calculate the exact elapsed-day age boundary independently of leap years and daylight saving.
# Method: Subtract the configured count of24-hour days from the reference timestamp.
# ==========================================
def days_cutoff(days,now=None):
    validate_policy(True,days)
    return (now or datetime.now().astimezone()).timestamp()-days*86400

# ==========================================
# Function: Move old unpinned inbox mail to this account's mapped cloud trash after successful sync.
# Method: Require old header and server dates and recheck pins, source identity and policy after network I/O.
# ==========================================
def expire_inbox(account,store,client,limit=200,now=None,should_yield=None,*,after=None):
    with store.db() as db:_,policy,_=schedule_snapshot(db,account.id)
    enabled,days=policy[:2]
    if not enabled:return {'moved':0,'disabled':True}
    destination=store.special_folder(account.id,'trash')
    if not destination:return {'moved':0,'pending':_tr('未设置已删除邮件文件夹')}
    inbox=store.special_folder(account.id,'inbox') or 'INBOX'
    if destination.casefold()==inbox.casefold():return {'moved':0,'pending':_tr('收件箱与已删除邮件映射相同')}
    cutoff=days_cutoff(days,now);limit=max(1,int(limit))
    with store.db() as db:
        candidates=[dict(row) for row in db.execute('''SELECT id,account,folder,validity,uid,remote_gone,timestamp FROM messages
            WHERE account=? AND (upper(folder)='INBOX' OR folder=?) AND remote_gone=0 AND pinned=0
            AND timestamp>0 AND (timestamp,id)>(?,?) AND timestamp<? AND (received_at IS NULL OR received_at<?)
            AND validity NOT IN ('local','pending') AND id NOT IN (SELECT message FROM pending_moves)
            AND id NOT IN (SELECT message FROM pending_pinned_flags)
            ORDER BY timestamp,id LIMIT ?''',(account.id,inbox,*(after or (0,'')),cutoff,cutoff,limit+1))]
    moved=0
    from .sync_batches import checkpoint, received_time
    for message in candidates[:limit]:
        checkpoint(should_yield)
        if get_policy(store)!=policy[:2]:break
        select_message(client,message)
        checkpoint(should_yield)
        rows=transport.checked(client.uid('FETCH',message['uid'],'(UID FLAGS INTERNALDATE)'),_tr('核对过期邮件星标'))
        # Unsolicited updates can refer to another UID. Require one unambiguous response.
        matches = [(row, starred) for row in rows if isinstance(row, bytes)
                   for uid, _, starred in transport.message_flags((row,)) if uid == message['uid']]
        if len(matches) != 1:
            continue
        header, starred = matches[0]
        received = received_time(header)
        checkpoint(should_yield)
        if not starred and received and 0 < received < cutoff:
            if (store.special_folder(account.id,'trash') != destination
                    or (store.special_folder(account.id,'inbox') or 'INBOX') != inbox):
                return {'moved':moved,'pending':_tr('过期邮件移动未完成，将在下次同步重试')}
        with store.db() as db:
            if schedule_snapshot(db,account.id)[1] != policy:
                break
            source = (message['id'], account.id, message['folder'], message['validity'], message['uid'])
            guard = ''' WHERE id=? AND account=? AND folder=? AND validity=? AND uid=?
                AND remote_gone=0 AND pinned=0 AND id NOT IN (SELECT message FROM pending_moves)
                AND id NOT IN (SELECT message FROM pending_pinned_flags)'''
            if starred:
                db.execute('UPDATE messages SET pinned=1' + guard, source)
                continue
            if received is None or received <= 0:
                continue
            if received >= cutoff:
                db.execute('UPDATE messages SET received_at=?' + guard, (received, *source))
                continue
            if not db.execute('SELECT 1 FROM messages' + guard, source).fetchone():
                continue
        mapping=transfer_selected(client,message,destination)
        store.transfer_local(message['id'],destination,local=False,mapping=mapping);moved+=1
    if len(candidates)>limit:
        last=candidates[limit-1]
        return {'moved':moved,'more':True,'after':[last['timestamp'],last['id']]}
    return {'moved':moved,'more':False}
