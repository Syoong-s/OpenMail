"""MIME parsing, safe text previews, attachment metadata and composition."""
from .i18n import text as _tr
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.feedparser import BytesFeedParser
from email.parser import BytesHeaderParser
from email.utils import format_datetime, getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
import base64
import hashlib
import mimetypes
import re

MAX_MESSAGE_BYTES = 30 * 1024 * 1024
MIME_CHUNK_BYTES = 64 * 1024

# ==========================================
# Function: Parse a bounded message without a whole-message Unicode copy or newline translation.
# Method: Feed the standard byte parser in chunks so it handles split lines and MIME boundaries.
# ==========================================
def parse_mime(raw):
    if len(raw) > MAX_MESSAGE_BYTES:
        raise ValueError(_tr('邮件超过 30 MiB 上限'))
    parser = BytesFeedParser(policy=policy.default)
    for start in range(0, len(raw), MIME_CHUNK_BYTES):
        parser.feed(raw[start:start + MIME_CHUNK_BYTES])
    return parser.close()

# ==========================================
# Function: Recover the intended sender of an older queued job that has no saved account address.
# Method: Read only a bounded, complete header and require exactly one unambiguous From mailbox.
# ==========================================
def queued_sender(raw):
    if not isinstance(raw, bytes):
        return None
    end = re.search(rb'\r?\n\r?\n', raw[:256 * 1024])
    if not end:
        return None
    try:
        header = BytesHeaderParser(policy=policy.default).parsebytes(raw[:end.end()])
        values = header.get_all('From', [])
        if len(values) == 1 and not values[0].defects and len(values[0].addresses) == 1:
            return values[0].addresses[0].addr_spec
    except (LookupError, ValueError, TypeError, IndexError, RecursionError):
        pass
    return None

# ==========================================
# Function: Convert HTML mail into inert readable text.
# Method: Drop scripts/styles and collect text without loading remote content.
# ==========================================
class TextExtractor(HTMLParser):
    # ==========================================
    # Function: Initialize the text collector.
    # Method: Track hidden elements and collected output separately.
    # ==========================================
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output = []
        self.hidden = 0

    # ==========================================
    # Function: Handle opening HTML elements.
    # Method: Suppress active elements and preserve paragraph separators.
    # ==========================================
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head'):
            self.hidden += 1
        if tag in ('br', 'p', 'div', 'tr', 'li'):
            self.output.append('\n')

    # ==========================================
    # Function: Handle closing HTML elements.
    # Method: End suppression and separate block text.
    # ==========================================
    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'head'):
            self.hidden = max(0, self.hidden - 1)
        if tag in ('p', 'div', 'li'):
            self.output.append('\n')

    # ==========================================
    # Function: Collect visible text.
    # Method: Ignore data while inside suppressed elements.
    # ==========================================
    def handle_data(self, data):
        if not self.hidden:
            self.output.append(data)

# ==========================================
# Function: Decode a MIME text part robustly.
# Method: Use declared encoding with UTF-8 replacement fallback.
# ==========================================
def part_text(part):
    payload = part.get_payload(decode=True) or b''
    try:
        return payload.decode(part.get_content_charset() or 'utf-8', errors='replace')
    except LookupError:
        return payload.decode('utf-8', errors='replace')

# ==========================================
# Function: Recover attachment bytes, including attached RFC messages.
# Method: Decode transfer encoding or serialize encapsulated message payloads.
# ==========================================
def attachment_content(part):
    decoded = part.get_payload(decode=True)
    if decoded is not None:
        return decoded
    payload = part.get_payload()
    if isinstance(payload, list):
        return b'\r\n'.join(child.as_bytes(policy=policy.SMTP) for child in payload)
    return str(payload or '').encode('utf-8')

# ==========================================
# Function: Measure ordinary incoming Base64 attachments without decoding the full file.
# Method: Count validated transport characters and padding, falling back for malformed or nested MIME.
# ==========================================
def attachment_length(part):
    if not part.is_multipart() and str(part.get('Content-Transfer-Encoding','')).strip().lower()=='base64':
        value=part.get_payload()
        if isinstance(value,str) and re.fullmatch(r'[a-zA-Z0-9+/\r\n]*+={0,2}[\r\n]*+',value):
            length=len(value)-value.count('\n')-value.count('\r')
            if length%4==0:
                return length//4*3-value.count('=')
    return len(attachment_content(part))

# ==========================================
# Function: Enumerate user-visible attachments for indexing and downloads.
# Method: Preserve walk indices but exclude the contents of a forwarded attachment.
# ==========================================
def attachment_parts(msg):
    excluded = set()
    for index, part in enumerate(msg.walk()):
        if id(part) in excluded:
            continue
        name = part.get_filename()
        if name or part.get_content_disposition() == 'attachment':
            yield index, part, name or 'attachment'
            if part.is_multipart():
                excluded.update(id(child) for child in part.walk())

# ==========================================
# Function: Parse an RFC message into the local canonical model.
# Method: Decode MIME and references, retain inert text and attachment descriptors.
# ==========================================
def parse_message(raw):
    msg = parse_mime(raw)
    sender_name, sender = parseaddr(str(msg.get('From', '')))
    attachments = [{'index': index, 'name': name, 'type': part.get_content_type(), 'size': attachment_length(part)}
                   for index, part, name in attachment_parts(msg)]
    html_part=msg.get_body(preferencelist=('html',))
    html_body=part_text(html_part) if html_part is not None else ''
    selected = msg.get_body(preferencelist=('plain', 'html'))
    body = html_body if selected is html_part else part_text(selected) if selected is not None else ''
    if selected is not None and selected.get_content_type() == 'text/html':
        extractor = TextExtractor()
        extractor.feed(body)
        body = ''.join(extractor.output)
    body = body.strip()
    try:
        date = parsedate_to_datetime(str(msg.get('Date', '')))
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        timestamp = date.timestamp()
    except (ValueError, TypeError, OverflowError):
        timestamp = datetime.now(timezone.utc).timestamp()
    message_id = str(msg.get('Message-ID', '')).strip() or '<' + hashlib.sha256(raw).hexdigest() + '@local>'
    references = re.findall(r'<[^<>]+>', str(msg.get('References', '')))
    in_reply_to = re.findall(r'<[^<>]+>', str(msg.get('In-Reply-To', '')))
    headers={k.lower():str(v) for k,v in msg.items()}
    headers['from']=', '.join(str(value) for value in msg.get_all('From',[]))
    from .participant_identity import _single_from
    from_valid=len(msg.get_all('From',[]))==1 and _single_from(headers['from'])
    return {'from_valid':from_valid,'message_id': message_id, 'references': references, 'in_reply_to': in_reply_to,
            'sender': sender.lower(), 'sender_name': sender_name, 'recipients': str(msg.get('To', '')),
            'subject': str(msg.get('Subject', '(无主题)')), 'body': body, 'timestamp': timestamp,
            'html':html_body, 'headers':headers, 'attachments': attachments}

# ==========================================
# Function: Validate recipients and prevent malformed envelope/header input.
# Method: Parse address lists, require basic mailbox syntax, reject line breaks.
# ==========================================
def addresses(value):
    if not isinstance(value, str) or any(c in value for c in '\r\n'):
        raise ValueError(_tr('收件人格式无效'))
    parsed = getaddresses([value])
    if not parsed or any(not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+', address) for _, address in parsed):
        raise ValueError(_tr('请输入完整邮箱地址；多个收件人用逗号分隔'))
    return [address for _, address in parsed]

# ==========================================
# Function: Check a draft's attachment count, transfer encoding and aggregate decoded size.
# Method: Compute exact lengths from validated Base64 padding without retaining decoded files.
# ==========================================
def attachment_size(items):
    if not isinstance(items, list) or len(items) > 20:
        raise ValueError(_tr('每封邮件最多 20 个附件'))
    total = 0
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not isinstance(item.get('base64'), str):
            raise ValueError(_tr('附件格式无效'))
        if any(c in item['name'] for c in '\r\n\x00'):
            raise ValueError(_tr('附件格式无效'))
        encoded = item['base64']
        padding = 2 if encoded.endswith('==') else int(encoded.endswith('='))
        total += len(encoded) // 4 * 3 - padding
        if total > MAX_MESSAGE_BYTES:
            raise ValueError(_tr('附件过大'))
        if len(encoded) % 4 or not re.fullmatch(r'[A-Za-z0-9+/]*={0,2}', encoded):
            raise ValueError(_tr('附件编码无效'))
    return total

# ==========================================
# Function: Read a single user-selected file within the remaining compose budget.
# Method: Check size before opening and cap the actual read even if the file grows.
# ==========================================
def file_attachment(filename, items):
    path = Path(filename)
    remaining = MAX_MESSAGE_BYTES - attachment_size(items)
    size = path.stat().st_size
    if len(items) >= 20 or not path.is_file() or size > remaining:
        raise ValueError(_tr('附件最多 20 个，总大小上限 30 MiB'))
    with path.open('rb') as source:
        data = source.read(size + 1)
    if len(data) != size:
        raise ValueError(_tr('读取时附件大小发生变化，请重新选择文件'))
    return {'name': path.name, 'base64': base64.b64encode(data).decode('ascii')}

# ==========================================
# Function: Compose standards-based outgoing mail.
# Method: Serialize the final wire representation once for size checking and optional durable submission.
# ==========================================
def compose(sender, draft, message_id=None, *, serialized=False):
    from .reply_history import with_history
    draft=with_history(draft)
    targets = addresses(draft.get('to', ''))
    cc = addresses(draft['cc']) if draft.get('cc') else []
    bcc = addresses(draft['bcc']) if draft.get('bcc') else []
    msg = EmailMessage(policy=policy.SMTP)
    msg['From'] = sender
    msg['To'] = draft['to']
    if cc:
        msg['Cc'] = draft['cc']
    msg['Subject'] = draft.get('subject', '')
    msg['Date'] = format_datetime(datetime.now(timezone.utc))
    msg['Message-ID'] = message_id or make_msgid()
    if draft.get('request_receipt'):msg['Disposition-Notification-To']=sender
    if draft.get('in_reply_to'):
        msg['In-Reply-To'] = draft['in_reply_to']
        msg['References'] = draft.get('references', draft['in_reply_to'])
    msg.set_content(draft.get('body', ''))
    if draft.get('html'):
        msg.add_alternative(draft['html'],subtype='html')
    for attachment in draft.get('attachments', []):
        data = attachment['data']
        content_type = mimetypes.guess_type(attachment['name'])[0] or 'application/octet-stream'
        maintype, subtype = content_type.split('/', 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=attachment['name'])
        del data, attachment
    raw = msg.as_bytes()
    if len(raw) > MAX_MESSAGE_BYTES:
        raise ValueError(_tr('邮件和附件总大小超过 30 MiB'))
    return (raw if serialized else msg), list(dict.fromkeys(targets + cc + bcc))
