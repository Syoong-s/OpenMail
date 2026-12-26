"""Short-lived inverses for explicit user actions. No MIME, drafts or credentials in undo records."""
from dataclasses import dataclass

from .i18n import text as _tr
from .mail_mutations import flags, move

MOVES = {'archive', 'inbox', 'done', 'trash', 'move', 'spam'}
FLAGS = {'seen', 'pinned', 'priority'}
LOCAL = {'reminder', 'snoozed_until', 'aside'}
LOCATION = ('folder', 'archived', 'done', 'trashed', 'spam', 'aside', 'snoozed_until')


# ==========================================
# Function: Describe one committed, reversible change to an exact logical mail record.
# Method: Compare just the affected fields, keeping unrelated later edits intact.
# ==========================================
@dataclass(frozen=True)
class Change:
    identity: str
    account: str
    message_id: str
    before: dict
    after: dict


# ==========================================
# Function: Read the compact state required to undo an explicit mail action.
# Method: Use a stable identity across IMAP UID changes and reject vanished sources.
# ==========================================
def snapshot(db, identity):
    row = db.execute('''SELECT account,message_id,folder,seen,pinned,priority,archived,done,
                        trashed,spam,aside,snoozed_until,reminder FROM messages
                        WHERE id=? AND remote_gone=0''', (identity,)).fetchone()
    if not row:
        raise ValueError(_tr('邮件已不在本机，无法执行此操作'))
    return dict(row)


# ==========================================
# Function: Record the inverse of an explicit, local-only action in the same transaction.
# Method: Apply existing service policy under a single writer. Skip unchanged rows and irreversible actions.
# ==========================================
def record(store, identities, action, operation):
    if action not in MOVES | FLAGS | LOCAL:
        return operation(), ()
    with store.local_action() as db:
        original = {identity: snapshot(db, identity) for identity in dict.fromkeys(identities)}
        result = operation()
        changes = []
        for identity, old in original.items():
            new = snapshot(db, identity)
            fields = LOCATION if action in MOVES else (action,)
            if action in MOVES and old['pinned'] != new['pinned']:
                fields += ('pinned',)
            if all(old[key] == new[key] for key in fields):
                continue
            if 'folder' in fields and old['folder'] != new['folder'] and not db.execute(
                '''SELECT 1 FROM folders WHERE account=? AND folder=? AND present=1 AND selectable=1''',
                (old['account'], old['folder'])).fetchone():
                # Never offer a partial undo for a batch with a missing original folder.
                return result, ()
            changes.append(Change(identity, old['account'], old['message_id'],
                                  {k: old[k] for k in fields}, {k: new[k] for k in fields}))
    return result, tuple(changes)


# ==========================================
# Function: Restore a whole action without overriding another view's newer intent.
# Method: Check committed values again inside one writer and journal inverse provider changes normally.
# ==========================================
def restore(service, changes):
    with service.store.local_action() as db:
        for item in changes:
            current = snapshot(db, item.identity)
            if (current['account'] != item.account or current['message_id'] != item.message_id
                    or any(current[k] != v for k, v in item.after.items())):
                raise ValueError(_tr('邮件状态已改变，未撤销本次操作'))
            old = item.before
            if 'folder' in old:
                if old['folder'] != current['folder']:
                    move(service, item.identity, old['folder'])
                db.execute('''UPDATE messages SET archived=?,done=?,trashed=?,spam=?,aside=?,snoozed_until=?
                              WHERE id=?''', (*[old[key] for key in LOCATION[1:]], item.identity))
            else:
                for key in LOCAL.intersection(old):
                    db.execute('UPDATE messages SET '+key+'=? WHERE id=?', (old[key], item.identity))
            for key in FLAGS.intersection(old):
                flags(service, [item.identity], key, bool(old[key]))
    return [item.identity for item in changes]
