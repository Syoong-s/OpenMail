"""Compact transactionally maintained display and draft routing metadata."""

# ==========================================
# Function: Add compact projections without decoding cached MIME/draft payloads at startup.
# Method: Maintain mail and revision triggers while Store.save_draft supplies compact job fields directly.
# ==========================================
def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS message_display(
        message TEXT PRIMARY KEY,sender_name TEXT,recipients TEXT,raw_from TEXT,
        preview TEXT,attachment_count INTEGER,attachment_digest TEXT)''')
    existing = {row[1] for row in db.execute('PRAGMA table_info(message_display)')}
    for name, kind in (('preview', 'TEXT'), ('attachment_count', 'INTEGER'), ('attachment_digest', 'TEXT'),
                       ('attachment_info', 'TEXT')):
        if name not in existing:
            db.execute(f'ALTER TABLE message_display ADD COLUMN {name} {kind}')
    db.executescript('''CREATE TABLE IF NOT EXISTS navigation_revision(topic TEXT PRIMARY KEY,value INTEGER NOT NULL);
        INSERT OR IGNORE INTO navigation_revision VALUES('jobs',0);
        CREATE TRIGGER IF NOT EXISTS jobs_revision_insert AFTER INSERT ON jobs BEGIN UPDATE navigation_revision SET value=value+1 WHERE topic='jobs'; END;
        CREATE TRIGGER IF NOT EXISTS jobs_revision_update AFTER UPDATE ON jobs BEGIN UPDATE navigation_revision SET value=value+1 WHERE topic='jobs'; END;
        CREATE TRIGGER IF NOT EXISTS jobs_revision_delete AFTER DELETE ON jobs BEGIN UPDATE navigation_revision SET value=value+1 WHERE topic='jobs'; END;
        CREATE INDEX IF NOT EXISTS display_attachments ON message_display(message) WHERE attachment_count>0;
        CREATE TABLE IF NOT EXISTS chat_job_index(job TEXT PRIMARY KEY,chat_key TEXT NOT NULL,preview TEXT);
        CREATE INDEX IF NOT EXISTS chat_job_contact ON chat_job_index(chat_key,job);
        DROP TRIGGER IF EXISTS display_message_insert;
        DROP TRIGGER IF EXISTS display_message_update;
        DROP TRIGGER IF EXISTS display_message_insert_v2;
        DROP TRIGGER IF EXISTS display_message_update_v2;
        CREATE TRIGGER IF NOT EXISTS display_message_insert_v3 AFTER INSERT ON messages BEGIN
          INSERT OR REPLACE INTO message_display(message,sender_name,recipients,raw_from,preview,attachment_count,attachment_info)
          VALUES(new.id,json_extract(new.parsed,'$.sender_name'),json_extract(new.parsed,'$.recipients'),
                 json_extract(new.parsed,'$.headers.from'),substr(new.body,1,160),coalesce(json_array_length(new.parsed,'$.attachments'),0),
                 nullif(json_extract(new.parsed,'$.attachments'),'[]'));
        END;
        CREATE TRIGGER IF NOT EXISTS display_message_update_v3 AFTER UPDATE OF parsed ON messages BEGIN
          INSERT OR REPLACE INTO message_display(message,sender_name,recipients,raw_from,preview,attachment_count,attachment_info)
          VALUES(new.id,json_extract(new.parsed,'$.sender_name'),json_extract(new.parsed,'$.recipients'),
                 json_extract(new.parsed,'$.headers.from'),substr(new.body,1,160),coalesce(json_array_length(new.parsed,'$.attachments'),0),
                 nullif(json_extract(new.parsed,'$.attachments'),'[]'));
          DELETE FROM contact_envelopes WHERE message=new.id;
          DELETE FROM contact_attachment_candidates WHERE message=new.id;
          DELETE FROM contact_payload_fingerprints WHERE message=new.id;
          DELETE FROM address_observed WHERE message=new.id;
          INSERT OR IGNORE INTO address_pending VALUES(new.id);
        END;
        CREATE TRIGGER IF NOT EXISTS display_message_body AFTER UPDATE OF body ON messages BEGIN
          UPDATE message_display SET preview=substr(new.body,1,160) WHERE message=new.id;
        END;
        CREATE TRIGGER IF NOT EXISTS display_message_raw AFTER UPDATE OF raw ON messages BEGIN
          UPDATE message_display SET attachment_digest=NULL WHERE message=new.id;
        END;
        CREATE TRIGGER IF NOT EXISTS display_message_delete AFTER DELETE ON messages BEGIN
          DELETE FROM message_display WHERE message=old.id;
          DELETE FROM address_observed WHERE message=old.id;
          DELETE FROM address_pending WHERE message=old.id;
        END;
        DROP TRIGGER IF EXISTS chat_job_insert;
        DROP TRIGGER IF EXISTS chat_job_update;
        DROP TRIGGER IF EXISTS chat_job_insert_v2;
        DROP TRIGGER IF EXISTS chat_job_update_v2;
        CREATE TRIGGER IF NOT EXISTS chat_job_delete AFTER DELETE ON jobs BEGIN
          DELETE FROM chat_job_index WHERE job=old.id;
        END;''')
    if 'subject' not in {row[1] for row in db.execute('PRAGMA table_info(chat_job_index)')}:
        db.execute('ALTER TABLE chat_job_index ADD COLUMN subject TEXT')

# ==========================================
# Function: Resume a bounded projection upgrade at the last committed source ID.
# Method: Collect IDs up to the byte limit, then update the page and its cursor atomically.
# ==========================================
def fill_page(db, key, select, write, limit):
    cursor = db.execute('SELECT value FROM address_migrations WHERE key=?', (key,)).fetchone()
    if cursor and cursor[0] == '':
        return True
    page = []
    admitted = 0
    complete = True
    for identity, length in db.execute(select, (cursor[0] if cursor else '', limit)):
        if page and admitted + length > 4 * 1024 * 1024:
            complete = False
            break
        page.append((identity,))
        admitted += length
    db.executemany(write, page)
    complete = complete and len(page) < limit
    db.execute('INSERT OR REPLACE INTO address_migrations VALUES(?,?)', (key, '' if complete else page[-1][0]))
    return complete

# ==========================================
# Function: Populate old compact projections in finite background transactions.
# Method: Advance independently through the message and draft indexes, preserving current rows.
# ==========================================
def backfill(store):
    with store.db() as db:
        if db.execute("""SELECT count(*) FROM address_migrations WHERE (key='navigation-complete' AND value='2')
                        OR (key='file-list-v1' AND value='')""").fetchone()[0]==2:return True
        db.execute('BEGIN IMMEDIATE')
        messages = fill_page(db, 'navigation-display-v2',
            '''SELECT m.id,length(CAST(m.parsed AS BLOB)) FROM messages m
               LEFT JOIN message_display d ON d.message=m.id
               WHERE m.id>? AND d.attachment_count IS NULL ORDER BY m.id LIMIT ?''',
            """INSERT INTO message_display(message,sender_name,recipients,raw_from,preview,attachment_count,attachment_info)
                SELECT id,json_extract(parsed,'$.sender_name'),json_extract(parsed,'$.recipients'),
                       json_extract(parsed,'$.headers.from'),substr(body,1,160),coalesce(json_array_length(parsed,'$.attachments'),0),
                       nullif(json_extract(parsed,'$.attachments'),'[]')
                FROM messages WHERE id=? ON CONFLICT(message) DO UPDATE SET
                    preview=excluded.preview,attachment_count=excluded.attachment_count,attachment_info=excluded.attachment_info""", 128)
        jobs = fill_page(db, 'navigation-jobs-v2',
            '''SELECT j.id,length(CAST(j.draft AS BLOB)) FROM jobs j
               LEFT JOIN chat_job_index x ON x.job=j.id WHERE j.id>? AND x.job IS NULL ORDER BY j.id LIMIT ?''',
            """INSERT OR IGNORE INTO chat_job_index(job,chat_key,preview,subject)
               SELECT id,coalesce(json_extract(draft,'$.chat_key'),''),substr(json_extract(draft,'$.body'),1,100),
               substr(json_extract(draft,'$.subject'),1,160) FROM jobs WHERE id=?""", 32)
        files = fill_page(db, 'file-list-v1',
            '''SELECT d.message,length(CAST(m.parsed AS BLOB)) FROM message_display d JOIN messages m ON m.id=d.message
               WHERE d.message>? AND d.attachment_count>0 AND d.attachment_info IS NULL ORDER BY d.message LIMIT ?''',
            """UPDATE message_display SET attachment_info=(SELECT json_extract(parsed,'$.attachments')
                FROM messages WHERE id=message_display.message) WHERE message=?""", 64)
        complete = messages and jobs and files
        if complete:
            db.execute("INSERT OR REPLACE INTO address_migrations VALUES('navigation-complete','2')")
            db.execute("DELETE FROM address_migrations WHERE key IN ('navigation-display-v2','navigation-jobs-v2')")
    return complete
