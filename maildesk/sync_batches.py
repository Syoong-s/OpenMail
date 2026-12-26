"""Bounded, UID-verified IMAP fetch batches with cooperative foreground checkpoints."""
from .i18n import text as _tr
import re
from datetime import datetime,timedelta,timezone
from .mime import MAX_MESSAGE_BYTES

SIZE_BATCH=100
BODY_BATCH=16
BODY_BYTES=4*1024*1024

# ==========================================
# Function: Leave an incomplete background poll without treating user interaction as a network failure.
# Method: Carry control flow to the owning sync session, whose context manager still disconnects normally.
# ==========================================
class SyncInterrupted(Exception):pass

# ==========================================
# Function: Give a queued interactive operation the next provider turn.
# Method: Test only at safe command/commit boundaries so server mutations never overlap local sync reconciliation.
# ==========================================
def checkpoint(should_yield):
    if should_yield and should_yield():raise SyncInterrupted()

# ==========================================
# Function: Read the server's actual receipt time independently of the sender-controlled Date header.
# Method: Parse standard IMAP INTERNALDATE with an explicit numeric timezone and reject missing/malformed metadata conservatively.
# ==========================================
def received_time(header):
    if len(re.findall(rb'\bINTERNALDATE\b', header, re.I)) != 1:
        return None
    match=re.search(rb'\bINTERNALDATE "\s*(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2}) ([+-])(\d{2})(\d{2})"',header,re.I)
    if not match or int(match[8]) > 23 or int(match[9]) > 59:return None
    try:
        month=(b'jan',b'feb',b'mar',b'apr',b'may',b'jun',b'jul',b'aug',b'sep',b'oct',b'nov',b'dec').index(match[2].lower())+1
        offset=timedelta(hours=int(match[8]),minutes=int(match[9]))*(1 if match[7]==b'+' else -1)
        return datetime(int(match[3]),month,int(match[1]),int(match[4]),int(match[5]),int(match[6]),tzinfo=timezone(offset)).timestamp()
    except (ValueError,OverflowError):return None

# ==========================================
# Function: Partition candidate bodies by both count and advertised memory footprint.
# Method: Limit ordinary batches to16 messages/4MiB while allowing one valid larger message on its own.
# ==========================================
def body_batches(candidates):
    batch=[];size=0
    for uid,length in candidates:
        if batch and (len(batch)>=BODY_BATCH or size+length>BODY_BYTES):yield batch;batch=[];size=0
        batch.append(uid);size+=length
    if batch:yield batch

# ==========================================
# Function: Associate IMAP literals with the attributes on both sides of each literal.
# Method: Join only imaplib's continuation line, ignoring body bytes and unrelated FETCH responses.
# ==========================================
def body_literals(rows):
    for index, row in enumerate(rows):
        if not isinstance(row, tuple) or len(row) != 2:
            continue
        header, body = row
        if not isinstance(header, bytes) or not isinstance(body, bytes):
            continue
        if index + 1 < len(rows):
            tail = rows[index + 1]
            if isinstance(tail, bytes) and tail.startswith(b' '):
                header += tail
        uids = re.findall(rb'\bUID (\d+)\b', header, re.I)
        if len(uids) == 1:
            yield uids[0].decode('ascii'), header, body

# ==========================================
# Function: Cache new UID sources using a bounded number of network round trips and database commits.
# Method: Fetch sizes in bulk, then match each MIME literal to its own UID regardless of response order.
# ==========================================
def fetch_new(client,store,account,folder,validity,uids,should_yield=None,progress=None,*,stars=None,seen=None,known=None):
    from .transport import checked,message_flags
    imported=skipped=0
    for start in range(0,len(uids),SIZE_BATCH):
        checkpoint(should_yield);page=uids[start:start+SIZE_BATCH]
        data=checked(client.uid('FETCH',','.join(page),'(UID RFC822.SIZE INTERNALDATE)'),_tr('读取邮件大小'));sizes={};received={}
        for row in data:
            header=row[0] if isinstance(row,tuple) else row
            if not isinstance(header,bytes):continue
            uid=re.search(rb'\bUID (\d+)\b',header,re.I);size=re.search(rb'\bRFC822\.SIZE (\d+)\b',header,re.I)
            if uid and size and uid[1].decode() in page:sizes[uid[1].decode()]=int(size[1]);received[uid[1].decode()]=received_time(header)
        candidates=[];page_skipped=0;oversized=[]
        for uid in page:
            size=sizes.get(uid)
            if size is None or size>MAX_MESSAGE_BYTES:
                page_skipped+=1
                if size is not None:
                    oversized.append((account,folder,validity,uid))
            else:candidates.append((uid,size))
        if oversized:
            with store.db() as db:
                db.executemany('INSERT OR IGNORE INTO oversized_messages VALUES(?,?,?,?)', oversized)
        skipped+=page_skipped
        if progress:progress(0,page_skipped)
        for batch in body_batches(candidates):
            checkpoint(should_yield)
            rows=checked(client.uid('FETCH',','.join(batch),'(UID FLAGS BODY.PEEK[])'),_tr('读取邮件'))
            sources={}
            for identity,header,body in body_literals(rows):
                if identity not in batch:continue
                if identity in sources or len(body)>MAX_MESSAGE_BYTES:raise RuntimeError(_tr('IMAP 邮件内容重复或超过大小限制'))
                source={'uid':identity,'raw':body,'received_at':received.get(identity)}
                for uid,read,pinned in message_flags([header]):
                    source['seen']=read
                    if seen is not None:seen[uid]=read
                    if stars is not None:stars[uid]=pinned
                sources[identity]=source
            if set(sources)!=set(batch):raise RuntimeError(_tr('IMAP 未返回完整邮件内容，请稍后重试'))
            store.ingest_many(account,folder,validity,[sources[uid] for uid in batch]);imported+=len(batch)
            if known is not None:
                known.update(sources)
            if progress:progress(len(batch),0)
            checkpoint(should_yield)
    return imported,skipped
