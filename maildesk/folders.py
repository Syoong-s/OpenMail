"""IMAP mailbox discovery and mutation without executing foreign application code."""
from .i18n import text as _tr
import base64
import re

SPECIAL_NAMES={
    'inbox':'inbox','sent':'sent','sent items':'sent','sent messages':'sent','已发送':'sent',
    'drafts':'drafts','草稿':'drafts','trash':'trash','deleted items':'trash','deleted messages':'trash','已删除邮件':'trash','废纸篓':'trash','已删除':'trash',
    'junk':'spam','spam':'spam','junk email':'spam','垃圾邮件':'spam','archive':'archive','archives':'archive','归档':'archive'}

# ==========================================
# Function: Decode an IMAP modified UTF-7 mailbox name.
# Method: Preserve ASCII and decode each ampersand-delimited UTF-16BE base64 sequence.
# ==========================================
def decode_mailbox(value):
    text=value.decode('utf-8') if isinstance(value,bytes) else value
    # ==========================================
    # Function: Decode one modified-base64 segment.
    # Method: Restore slash/padding and strictly decode UTF-16BE.
    # ==========================================
    def segment(match):
        encoded=match[1]
        if not encoded:
            return '&'
        try:
            return base64.b64decode(encoded.replace(',','/')+'='*((-len(encoded))%4),validate=True).decode('utf-16be')
        except (ValueError,UnicodeError):
            raise ValueError(_tr('服务器返回无效文件夹编码')) from None
    return re.sub(r'&([^-]*)-',segment,text)

# ==========================================
# Function: Parse quoted, atom and literal IMAP LIST/LSUB mailbox rows.
# Method: Consume the flags/delimiter prefix separately from arbitrary mailbox names.
# ==========================================
def parse_folder(row):
    header,literal=row if isinstance(row,tuple) else (row,None)
    if not isinstance(header,bytes):
        return None
    match=re.fullmatch(rb'\(([^)]*)\)\s+(NIL|"(?:[^"\\]|\\.)*")\s+(.+)',header,re.I|re.S)
    if not match:
        raise ValueError(_tr('服务器返回无效 LIST 行'))
    # ==========================================
    # Function: Unescape an IMAP quoted string.
    # Method: Remove only protocol escape prefixes, preserving mailbox bytes.
    # ==========================================
    def unquote(value):
        if value.startswith(b'"') and value.endswith(b'"'):
            return re.sub(rb'\\(.)',rb'\1',value[1:-1])
        return value
    delimiter=None if match[2].upper()==b'NIL' else unquote(match[2]).decode('utf-8')
    name=literal if literal is not None else unquote(match[3])
    path=decode_mailbox(name)
    flags=[v.decode('ascii').lower() for v in match[1].split()]
    special=next((v[1:] for v in flags if v in ('\\inbox','\\sent','\\drafts','\\trash','\\junk','\\archive','\\all')), '')
    special={'junk':'spam','all':'all'}.get(special,special)
    leaf=path.rsplit(delimiter,1)[-1] if delimiter else path
    special=special or SPECIAL_NAMES.get(leaf.casefold(),'')
    return {'name':path,'delimiter':delimiter,'flags':flags,'special':special,'selectable':'\\noselect' not in flags,'subscribed':True}

# ==========================================
# Function: Discover server folders and subscriptions.
# Method: LIST is authoritative; LSUB enriches it and configured folders remain a fallback.
# ==========================================
def discover(client, account, counts=True, should_yield=None):
    from .transport import checked
    from .sync_batches import checkpoint
    checkpoint(should_yield)
    raw=checked(client.list('""','"*"'),_tr('获取文件夹'))
    result=[item for row in raw if row and (item:=parse_folder(row))]
    if not result:
        result=[{'name':path,'delimiter':'/','flags':[],'special':SPECIAL_NAMES.get(path.casefold(),''),'selectable':True,'subscribed':True} for path in account.folders]
    try:
        checkpoint(should_yield)
        response,rows=client.lsub('""','"*"')
        if response=='OK' and rows and any(rows):
            subscriptions={item['name'] for row in rows if row and (item:=parse_folder(row))}
            for item in result:
                item['subscribed']=item['name'] in subscriptions
    except (AttributeError,ValueError):
        pass
    from .transport import mailbox_name
    if not counts:return result
    for item in result:
        if not item['selectable']:continue
        checkpoint(should_yield)
        response,data=client.status(mailbox_name(item['name']),'(MESSAGES UNSEEN)')
        if response=='OK':
            raw=b' '.join(row for row in data if isinstance(row,bytes))
            for name,key in ((b'MESSAGES','remote_total'),(b'UNSEEN','remote_unread')):
                match=re.search(rb'\b'+name+rb' (\d+)\b',raw,re.I)
                if match:item[key]=int(match[1])
    return result

# ==========================================
# Function: Validate a mailbox path before any remote command.
# Method: Reject empty/control/reserved local paths while allowing Unicode and spaces.
# ==========================================
def valid_path(path):
    if not isinstance(path,str) or not path.strip() or len(path)>1000 or path.startswith('@') or any(ord(c)<32 or ord(c)==127 for c in path):
        raise ValueError(_tr('文件夹名称为空、过长或包含控制字符'))
    return path.strip()

# ==========================================
# Function: Create, rename, delete or subscribe to one server folder.
# Method: Use imaplib commands and quote Unicode paths through the existing transport.
# ==========================================
def mutate_folder(account, operation, path, target=''):
    from .transport import imap_connection,mailbox_name,checked,search_uids
    path=valid_path(path)
    if operation not in ('create','rename','delete','subscribe','unsubscribe'):
        raise ValueError(_tr('未知文件夹操作'))
    if operation in ('delete','rename') and path.upper()=='INBOX':
        raise ValueError(_tr('不能删除或重命名收件箱'))
    if operation=='delete':
        with imap_connection(account) as client:
            checked(client.select(mailbox_name(path),readonly=True),_tr('检查文件夹'))
            snapshot=checked(client.uid('SEARCH',None,'ALL'),_tr('检查剩余邮件'))
            if search_uids(snapshot):
                raise ValueError(_tr('服务器文件夹仍有邮件，请先移出全部邮件'))
        # Reconnect in authenticated state; neither CLOSE nor optional UNSELECT is required.
    with imap_connection(account) as client:
        method=getattr(client,operation)
        args=[mailbox_name(path)]
        if operation=='rename':
            args.append(mailbox_name(valid_path(target)))
        checked(method(*args),_tr('修改文件夹'))
        if operation=='create':
            client.subscribe(mailbox_name(path))
        return discover(client,account,counts=False)

# ==========================================
# Function: Verify an exact message generation before remote mutation.
# Method: Refuse stale UIDs and never use sequence numbers as message identities.
# ==========================================
def select_message(client, message):
    from .transport import checked,mailbox_name,uid_validity
    if message['remote_gone'] or not str(message['uid']).isdigit():
        raise ValueError(_tr('邮件已不在原文件夹，请先同步'))
    checked(client.select(mailbox_name(message['folder']),readonly=False),_tr('选择文件夹'))
    if uid_validity(client)!=message['validity']:
        raise ValueError(_tr('邮箱 UID 世代已变化，请先同步后重试'))

# ==========================================
# Function: Copy or safely move one UID to a destination mailbox.
# Method: Prefer UID MOVE; otherwise require UIDPLUS for a targeted COPY/STORE/EXPUNGE.
# ==========================================
def transfer(account, message, destination, copy=False):
    from .transport import imap_connection
    destination=valid_path(destination)
    if destination==message['folder']:
        raise ValueError(_tr('邮件已经在此文件夹中'))
    with imap_connection(account) as client:
        select_message(client,message)
        return transfer_selected(client,message,destination,copy)

# ==========================================
# Function: Transfer one previously generation-verified UID using an existing authenticated connection.
# Method: Share targeted MOVE/UIDPLUS behavior with serialized retention; never expunge unrelated mail.
# ==========================================
def transfer_selected(client,message,destination,copy=False):
    from .transport import mailbox_name,checked
    destination=valid_path(destination)
    if destination==message['folder']:raise ValueError(_tr('邮件已经在此文件夹中'))
    capabilities={v.decode().upper() if isinstance(v,bytes) else v.upper() for v in client.capabilities}
    if not copy and 'MOVE' not in capabilities and 'UIDPLUS' not in capabilities:
        raise ValueError(_tr('服务器不支持 MOVE 或 UIDPLUS；可使用“复制到”，原邮件会保留'))
    if not copy and 'MOVE' in capabilities:
        checked(client.uid('MOVE',message['uid'],mailbox_name(destination)),_tr('移动邮件'))
    else:
        checked(client.uid('COPY',message['uid'],mailbox_name(destination)),_tr('复制邮件'))
        if not copy:
            checked(client.uid('STORE',message['uid'],'+FLAGS.SILENT','(\\Deleted)'),_tr('移除原邮件'))
            checked(client.uid('EXPUNGE',message['uid']),_tr('完成移动'))
    code,data=client.response('COPYUID')
    if data and isinstance(data[0],bytes):
        match=re.fullmatch(rb'(\d+) (\d+) (\d+)',data[0])
        if match and match[2].decode()==str(message['uid']):
            return {'validity':match[1].decode(),'uid':match[3].decode()}
    return None

# ==========================================
# Function: Recover a MOVE whose connection closed before its UID mapping arrived.
# Method: Verify source generation and compare destination MIME bytes before acknowledging or retrying.
# ==========================================
def recover_transfer(account,source,destination,message,confirmed=False):
    import hashlib
    from .transport import imap_connection,checked,mailbox_name,uid_validity,search_uids
    from .mime import MAX_MESSAGE_BYTES
    with imap_connection(account) as client:
        checked(client.select(mailbox_name(source['folder']),readonly=True),_tr('核对移动来源'))
        if uid_validity(client)!=source['validity']:raise ValueError(_tr('移动来源的 UID 世代已变化，需要核对服务器'))
        rows=checked(client.uid('FETCH',source['uid'],'(UID)'),_tr('核对来源 UID'))
        exists=any(re.search(rb'\bUID '+source['uid'].encode()+rb'\b',r[0] if isinstance(r,tuple) else r,re.I) for r in rows if isinstance(r,(bytes,tuple)))
        checked(client.select(mailbox_name(destination),readonly=True),_tr('核对移动目标'))
        validity=uid_validity(client)
        mid=message['message_id']
        if not mid or any(ord(c)<32 or ord(c)>126 for c in mid):raise ValueError(_tr('邮件标识不可用于安全恢复'))
        quoted='"'+mid.replace('\\','\\\\').replace('"','\\"')+'"'
        rows=checked(client.uid('SEARCH',None,'HEADER','Message-ID',quoted),_tr('查找移动结果'))
        candidates=search_uids(rows)
        if len(candidates)>32:raise ValueError(_tr('移动结果不唯一，需要核对服务器'))
        digest=message['digest'];matches=[]
        for uid in candidates:
            sizes=checked(client.uid('FETCH',uid,'(UID RFC822.SIZE)'),_tr('核对移动内容大小'))
            size=next((int(m[1]) for r in sizes if isinstance(r,bytes) and re.search(rb'\bUID '+uid.encode()+rb'\b',r,re.I)
                       and (m:=re.search(rb'\bRFC822\.SIZE (\d+)',r,re.I))),None)
            if size is None:raise ValueError(_tr('移动结果不唯一，需要核对服务器'))
            if size>MAX_MESSAGE_BYTES:continue
            data=checked(client.uid('FETCH',uid,'(UID BODY.PEEK[])'),_tr('核对移动内容'))
            from .sync_batches import body_literals
            bodies = [body for found,_,body in body_literals(data) if found == uid]
            if len(bodies)!=1:raise ValueError(_tr('移动结果不唯一，需要核对服务器'))
            if hashlib.sha256(bodies[0]).hexdigest()==digest:matches.append(uid)
            del bodies,data
        if len(matches)==1 and (confirmed or not exists):return {'validity':validity,'uid':matches[0]}
        if not matches and exists and not confirmed:return None
        # COPY/STORE/EXPUNGE failures can leave two copies; never delete/re-copy on a guess.
        raise ValueError(_tr('移动结果待确认；已保留本地更改，不会重复移动或删除邮件'))

# ==========================================
# Function: Permanently delete only the explicitly selected message UID.
# Method: Require UIDPLUS and never issue mailbox-wide EXPUNGE or CLOSE.
# ==========================================
def delete_message(account, message):
    from .transport import imap_connection,checked
    with imap_connection(account) as client:
        select_message(client,message)
        if b'UIDPLUS' not in client.capabilities and 'UIDPLUS' not in client.capabilities:
            raise ValueError(_tr('服务器不支持定向删除 UIDPLUS，请使用移动到废纸篓'))
        checked(client.uid('STORE',message['uid'],'+FLAGS.SILENT','(\\Deleted)'),_tr('标记删除'))
        checked(client.uid('EXPUNGE',message['uid']),_tr('永久删除'))
