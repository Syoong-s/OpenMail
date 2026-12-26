"""Local general/appearance policy shared by native views and settings."""
from .i18n import text as _tr, join_text as _join_ui
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs,unquote,urlsplit

# ==========================================
# Function: Decode explicit OS mailto requests into an unsent editable draft.
# Method: Whitelist safe fields, bound lengths and reject header/file injection; never enqueue.
# ==========================================
def parse_mailto(uri):
    if not isinstance(uri,str) or len(uri)>65536 or any(character in uri for character in '\r\n\x00\t'):raise ValueError(_tr('邮件链接过长'))
    parsed=urlsplit(uri)
    if parsed.scheme.lower()!='mailto' or parsed.netloc or parsed.fragment:raise ValueError(_tr('无效邮件链接'))
    values=parse_qs(parsed.query,keep_blank_values=True)
    if set(values)-{'to','cc','subject','body'}:raise ValueError(_tr('邮件链接包含不支持的字段；密送和附件请在编辑器中手动添加'))
    result={'to':unquote(parsed.path)}
    for key,items in values.items():
        if len(items)!=1:raise ValueError(_tr('邮件链接包含重复字段'))
        result[key]=(result[key]+',' if key=='to' and result[key] else '')+items[0]
    for key,value in result.items():
        if '\x00' in value or (key!='body' and any(character in value for character in '\r\n')):raise ValueError(_tr('邮件链接包含无效换行'))
    from .composer_options import validated_addresses
    for key in ('to','cc'):
        if result.get(key):result[key]=_join_ui(', ',(validated_addresses(result[key])))
    return result

# ==========================================
# Function: Translate Spark-style list preview options into bounded row presentation.
# Method: Keep the compact default while full-list and split modes apply their own controls.
# ==========================================
def row_presentation(store):
    layout=store.preference('layout_mode','splitView')
    if layout=='fullScreen':lines=2 if store.preference('mail_list_preview','expanded')=='expanded' else 0
    else:
        try:lines=min(3,max(0,int(store.preference('email_preview_lines',1))))
        except (ValueError,TypeError):lines=1
    return {'preview_lines':lines,'row_height':max(48,63+(lines-1)*16),
        'labels_list':bool(store.preference('labels_list',True)),
        'labels_reader':bool(store.preference('labels_reader',True)),
        'labels_system':bool(store.preference('labels_system',False)),
        'layout':layout}

# ==========================================
# Function: Resolve a saved theme using the actual operating-system preference.
# Method: Honor explicit dark/light choice and fall back to dark if the desktop exposes no setting.
# ==========================================
def resolved_theme(app):
    chosen=app.service.store.preference('theme','dark')
    if chosen=='system':chosen=getattr(app,'system_theme','dark')
    return 'light' if chosen=='light' else 'dark'

# ==========================================
# Function: Enumerate attachment metadata without retaining a mailbox-sized list or long-lived read lock.
# Method: Use the partial attachment index after backfill and support older rows during migration.
# ==========================================
def attachment_sources(store):
    last = ''
    with store.db() as db:
        complete = db.execute("SELECT 1 FROM address_migrations WHERE key='navigation-complete' AND value='2'").fetchone()
    while True:
        with store.db() as db:
            if complete:
                rows = db.execute('''SELECT d.message,d.attachment_digest FROM message_display d
                    JOIN messages m ON m.id=d.message WHERE d.attachment_count>0 AND m.remote_gone=0
                    AND d.message>? ORDER BY d.message LIMIT 128''', (last,)).fetchall()
            else:
                rows = db.execute("""SELECT m.id,d.attachment_digest FROM messages m
                    LEFT JOIN message_display d ON d.message=m.id WHERE m.remote_gone=0
                    AND coalesce(d.attachment_count,json_array_length(m.parsed,'$.attachments'))>0
                    AND m.id>? ORDER BY m.id LIMIT 128""", (last,)).fetchall()
        yield from rows
        if len(rows) < 128:
            break
        last = rows[-1][0]

# ==========================================
# Function: Determine whether the private attachment cache already contains one complete source.
# Method: Validate digest syntax before using any persisted value as a directory component.
# ==========================================
def attachment_target(root, digest):
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError(_tr('附件缓存目录无效'))
    target = root / digest
    if target.is_symlink():
        raise ValueError(_tr('附件缓存目录无效'))
    marker = target / '.complete-v2'
    if marker.is_symlink():
        raise ValueError(_tr('附件缓存标记无效'))
    return target, marker.is_file()

# ==========================================
# Function: Extract one incomplete source without retaining its buffers during the next parse.
# Method: Read descriptors alongside raw MIME, then release the raw bytes before decoding individual parts.
# ==========================================
def cache_source(store, root, identity, digest):
    from .mime import MAX_MESSAGE_BYTES, attachment_content, parse_mime
    with store.db() as db:
        row = db.execute("""SELECT raw,json_extract(parsed,'$.attachments') FROM messages
            WHERE id=? AND remote_gone=0 AND length(raw)<=?""", (identity, MAX_MESSAGE_BYTES)).fetchone()
        if row is None:
            return 0
        raw, descriptors = row
        actual = hashlib.sha256(raw).hexdigest()
        if actual != digest:
            db.execute('UPDATE message_display SET attachment_digest=? WHERE message=?', (actual, identity))
    target, complete = attachment_target(root, actual)
    if complete:
        return 0
    target.mkdir(mode=0o700,exist_ok=True)
    mail=parse_mime(raw)
    del raw, row
    parts=list(mail.walk())
    count=0
    for attachment in json.loads(descriptors):
        index=attachment['index']
        if not isinstance(index,int) or not 0<=index<len(parts):
            raise ValueError(_tr('附件格式无效'))
        part=parts[index]
        name=re.sub(r'[\x00-\x1f/\\:*?"<>|]','_',Path(part.get_filename() or 'attachment').name).rstrip(' .')
        name=name.encode('utf-8')[:180].decode('utf-8',errors='ignore')
        file=target/(str(index)+'-'+(name or 'attachment'))
        if file.is_symlink():raise ValueError(_tr('附件缓存文件无效'))
        if file.exists():continue
        data=attachment_content(part)
        if len(data)>MAX_MESSAGE_BYTES:continue
        descriptor,temporary=tempfile.mkstemp(prefix='.attachment-',dir=target)
        try:
            with os.fdopen(descriptor,'wb') as output:output.write(data)
            os.chmod(temporary,0o600);os.replace(temporary,file);count+=1
        finally:
            if os.path.exists(temporary):os.unlink(temporary)
        del data
    (target/'.complete-v2').touch(mode=0o600,exist_ok=True)
    return count

# ==========================================
# Function: Expand locally cached MIME attachments into private reusable files.
# Method: Check completion before loading raw bytes and persist a reusable digest for future polls.
# ==========================================
def cached_attachments(store,should_yield=None):
    if not store.preference('autodownload_attachments',False):return 0
    from .storage_paths import active_cache
    root=Path(getattr(store,'cache_dir',None) or active_cache())/'attachments'
    if root.is_symlink():raise ValueError(_tr('附件缓存目录不能是符号链接'))
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    count=0
    for identity, digest in attachment_sources(store):
        if should_yield and should_yield():break
        if digest and attachment_target(root, digest)[1]:
            continue
        count += cache_source(store, root, identity, digest)
    return count
