"""Explicit cloud-verified cache cleanup, preserving local mail and starred people."""
from .i18n import text as _tr
import hashlib
import shutil
from pathlib import Path

from . import transport
from .folders import parse_folder
from .participant_identity import parse_participants

# ==========================================
# Function: Obtain authoritative existence evidence without downloading bodies or changing server mail.
# Method: Require LIST plus successful read-only UIDVALIDITY/SEARCH for every selectable mailbox.
# ==========================================
def cloud_snapshot(account):
    snapshot={}
    with transport.imap_connection(account) as client:
        listing=transport.checked(client.list('""','"*"'),_tr('核对云端文件夹'))
        for row in listing or ():
            if row == b'':continue  # imaplib may append an empty tail after a mailbox literal.
            item=parse_folder(row)
            if not item or not item['name']:
                raise ValueError(_tr('云端文件夹列表不完整，保留该账号缓存'))
            folder=item['name']
            key='INBOX' if folder.upper()=='INBOX' else folder
            if key in snapshot:
                raise ValueError(_tr('云端文件夹列表不完整，保留该账号缓存'))
            if not item['selectable']:
                snapshot[key]=None;continue
            transport.checked(client.select(transport.mailbox_name(folder),readonly=True),_tr('核对云端文件夹'))
            validity=transport.uid_validity(client)
            rows=transport.checked(client.uid('SEARCH',None,'ALL'),_tr('核对云端邮件'))
            snapshot[key]=(validity,frozenset(transport.search_uids(rows)))
        if snapshot.get('INBOX') is None:
            raise ValueError(_tr('云端文件夹列表不完整，保留该账号缓存'))
    return snapshot

# ==========================================
# Function: Identify a message's extracted files without materializing large MIME data.
# Method: Read the SQLite blob in fixed chunks within the caller's transaction.
# ==========================================
def raw_digest(db, rowid):
    digest = hashlib.sha256()
    with db.blobopen('messages', 'raw', rowid, readonly=True) as raw:
        while block := raw.read(256 * 1024):
            digest.update(block)
    return digest.hexdigest()

# ==========================================
# Function: Delete only physical cache copies disproven by a complete account snapshot.
# Method: Page candidate IDs, then check possible shared cache entries in one pass across survivors.
# ==========================================
def purge_messages(store,account,snapshot):
    from .local_mail import LOCAL_ACCOUNT
    if account==LOCAL_ACCOUNT or snapshot.get('INBOX') is None:return 0
    attachment_root=Path(store.cache_dir)/'attachments' if getattr(store,'cache_dir',None) else None
    has_cache = attachment_root and not attachment_root.is_symlink() and attachment_root.is_dir()
    removed=0;attachment_dirs=set();sizes=set()
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        last = 0
        while True:
            # The account/message-id index would re-sort the entire account on each page.
            rows = db.execute("""SELECT rowid,id,folder,validity,uid,length(raw) AS bytes FROM messages NOT INDEXED
                WHERE account=? AND rowid>? AND folder NOT LIKE '@%' AND validity NOT IN ('local','pending')
                AND id NOT IN (SELECT message FROM pending_moves) ORDER BY rowid LIMIT 256""", (account,last)).fetchall()
            for rowid,identity,folder,validity,uid,length in rows:
                if not uid.isdigit():continue
                folder='INBOX' if folder.upper()=='INBOX' else folder
                evidence=snapshot.get(folder)
                if folder in snapshot and evidence is None:continue
                if evidence and validity==evidence[0] and uid in evidence[1]:continue
                if has_cache:
                    digest = raw_digest(db,rowid)
                    if (attachment_root / digest).is_dir():
                        attachment_dirs.add(digest)
                        sizes.add(length)
                for table in ('message_labels','pending_read_flags','contact_envelopes','contact_attachment_candidates','contact_payload_fingerprints'):
                    db.execute('DELETE FROM '+table+' WHERE message=?',(identity,))
                db.execute('DELETE FROM messages WHERE id=?',(identity,));removed+=1
            if len(rows)<256:break
            last=rows[-1]['rowid']
        if attachment_dirs:
            for rowid,length in db.execute('SELECT rowid,length(raw) FROM messages'):
                if length in sizes:
                    attachment_dirs.discard(raw_digest(db,rowid))
                    if not attachment_dirs:break
        db.execute('''DELETE FROM thread_links WHERE account=? AND NOT EXISTS(
            SELECT 1 FROM messages m WHERE m.account=thread_links.account AND m.message_id=thread_links.source)''',(account,))
    for digest in attachment_dirs:
        target=attachment_root/digest
        if target.is_dir() and not target.is_symlink():
            try:shutil.rmtree(target)
            except OSError:pass  # The database is authoritative; locked reusable files can be retried later.
    return removed

# ==========================================
# Function: Prune nonstarred people with no remaining cached mail referencing any saved alias.
# Method: Stream original participant headers into a temporary indexed set in the same transaction.
# ==========================================
def prune_contacts(store):
    with store.db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TEMP TABLE cached_addresses(address TEXT PRIMARY KEY)')
        cursor=db.execute("SELECT sender,json_extract(parsed,'$.headers.from'),json_extract(parsed,'$.headers.to'),json_extract(parsed,'$.headers.cc'),json_extract(parsed,'$.headers.bcc') FROM messages")
        for row in cursor:
            addresses={item['address'] for item in parse_participants([value for value in row if value])}
            db.executemany('INSERT OR IGNORE INTO cached_addresses VALUES(?)',[(address,) for address in addresses])
        db.execute('''CREATE TEMP TABLE orphan_people AS SELECT p.id FROM address_people p WHERE p.starred=0
            AND NOT EXISTS(SELECT 1 FROM address_mailboxes a JOIN cached_addresses c ON c.address=a.address
                WHERE a.person=p.id AND a.suppressed=0)''')
        count=db.execute('SELECT count(*) FROM orphan_people').fetchone()[0]
        db.execute('DELETE FROM contact_preferences WHERE person IN (SELECT id FROM orphan_people)')
        # Cache pruning is not a manual suppression: fresh future mail may observe these people again.
        db.execute('DELETE FROM address_mailboxes WHERE person IN (SELECT id FROM orphan_people)')
        db.execute('DELETE FROM address_people WHERE id IN (SELECT id FROM orphan_people)')
    return count

# ==========================================
# Function: Run the user's explicit cache maintenance request under the remote-operation lock.
# Method: Isolate failures by account and prune contacts only after verified cache deletions finish.
# ==========================================
def clean_cache(service):
    result={'messages':0,'contacts':0,'verified':[],'skipped':[]}
    with service.lock:
        paused=service.store.preference('paused_accounts',[])
        for account in tuple(service.accounts.values()):
            if service.demo or account.id in paused:
                result['skipped'].append(account.id);continue
            try:snapshot=cloud_snapshot(account)
            except Exception:
                result['skipped'].append(account.id);continue
            result['messages']+=purge_messages(service.store,account.id,snapshot)
            result['verified'].append(account.id)
        result['contacts']=prune_contacts(service.store)
        if result['messages']:
            try:
                with service.store.db() as db:
                    db.execute('PRAGMA wal_checkpoint(TRUNCATE)');db.execute('VACUUM')
            except Exception:result['compaction_deferred']=True
    return result
