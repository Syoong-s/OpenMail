"""Bound, composable search predicates for cached mail and smart folders."""
from .i18n import text as _tr
from datetime import datetime, timedelta
from dataclasses import dataclass, field
import json
import shlex

from .attachment_cards import file_kind, TYPES

FILES = """CASE WHEN d.attachment_count=0 THEN NULL ELSE
           coalesce(d.attachment_info,json_extract(messages.parsed,'$.attachments')) END"""
SENDER_NAME = "coalesce(d.sender_name,json_extract(messages.parsed,'$.sender_name'),'')"
FILE_NAME = "json_extract(part.value,'$.name')"
FILE_TYPE = "json_extract(part.value,'$.type')"


# ==========================================
# Function: Assemble optional visual filters without interpreting a typed address or filename as a command.
# Method: Keep the free query intact and quote chip values individually for the same saved-folder grammar.
# ==========================================
def with_filters(query, options, fields):
    tokens = [query.strip(), *options]
    for key in ('from','to','file'):
        value = fields.get(key,'').strip()
        if value:tokens.append(key+':'+shlex.quote(value))
    return ' '.join(filter(None,tokens))


# ==========================================
# Function: Carry one compiled predicate and the file metadata needed by the desktop result rows.
# Method: Keep positive file constraints together and expose only matching descriptors for the current page.
# ==========================================
@dataclass
class SearchPlan:
    clauses: list = field(default_factory=list)
    values: list = field(default_factory=list)
    names: list = field(default_factory=list)
    kinds: set = field(default_factory=set)
    words: list = field(default_factory=list)
    attachments: bool = False

    # ==========================================
    # Function: Show direct file actions for explicit filters and ordinary filename hits.
    # Method: Read only small attachment descriptors, never raw mail or decoded file contents.
    # ==========================================
    def matches(self, descriptors):
        if not descriptors:return []
        matched = []
        for part in json.loads(descriptors):
            name = part.get('name','').lower()
            if self.kinds and file_kind(name,part.get('type','')) not in self.kinds:continue
            if not all(value in name for value in self.names):continue
            if self.attachments or any(word in name for word in self.words):matched.append(part)
        return matched


# ==========================================
# Function: Compile one attachment predicate over a single MIME descriptor.
# Method: Restrict the JSON scan to compact metadata, falling back to parsed descriptors on older profiles.
# ==========================================
def has_part(conditions):
    return f"EXISTS (SELECT 1 FROM json_each({FILES}) AS part WHERE "+' AND '.join(conditions)+')'


# ==========================================
# Function: Compile a human-readable mail query into bound SQLite predicates.
# Method: Tokenize quoted phrases and recognized operators, never interpolate values.
# ==========================================
def compile_search(query, now=None):
    if len(query)>2000:
        raise ValueError(_tr('搜索条件过长'))
    try:
        tokens=shlex.split(query)
    except ValueError:
        raise ValueError(_tr('搜索引号尚未闭合')) from None
    plan = SearchPlan()
    clauses,values=plan.clauses,plan.values
    conditions,arguments=[],[]
    for token in tokens:
        if not token:continue
        negative=token.startswith('-')
        token=token[1:] if negative else token
        key,sep,value=token.partition(':')
        key=key.lower()
        clause,params='',[]
        if sep and key in ('from','to','subject','body','in','folder','account','category'):
            column={'from':'sender','to':"coalesce(d.recipients,json_extract(parsed,'$.recipients'))",'in':'folder'}.get(key,key)
            clause=f'{column} LIKE ? ESCAPE \'\\\''
            params=['%'+value.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%']
            if key=='from':
                clause += f" OR {SENDER_NAME} LIKE ? ESCAPE '\\'"
                params *= 2
        elif sep and key=='is':
            from .store import EFFECTIVE_PRIORITY_SQL
            clause={'unread':'seen=0','read':'seen=1','pinned':'pinned=1','starred':'pinned=1','priority':EFFECTIVE_PRIORITY_SQL,'done':'done=1','aside':'aside=1','snoozed':'snoozed_until>strftime(\'%s\',\'now\')'}.get(value.lower(),'')
            if not clause:
                raise ValueError(_tr('未知 is: 条件'))
        elif sep and key=='has' and value=='attachment':
            clause="coalesce(d.attachment_count,json_array_length(parsed,'$.attachments'),0)>0"
            if not negative:plan.attachments=True
        elif sep and key in ('file','type'):
            if not value:raise ValueError(_tr('请输入附件名或类型'))
            if key=='type':
                if value.lower() not in TYPES:raise ValueError(_tr('未知附件类型'))
                condition=f"tm_file_kind({FILE_NAME},{FILE_TYPE})=?"
            else:condition=f"instr(lower({FILE_NAME}),lower(?))>0"
            if negative:
                clause,params=has_part([condition]),[value.lower() if key=='type' else value]
            else:
                plan.attachments=True
                conditions.append(condition)
                arguments.append(value.lower() if key=='type' else value)
                if key=='type':plan.kinds.add(value.lower())
                else:plan.names.append(value.lower())
                continue
        elif sep and key=='days':
            if not value.isascii() or not value.isdigit() or len(value)>4 or not 1<=int(value)<=3650:
                raise ValueError(_tr('天数应为 1 至 3650'))
            tomorrow=(now or datetime.now()).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
            clause='timestamp>=? AND timestamp<?'
            params=[(tomorrow-timedelta(days=int(value))).timestamp(),tomorrow.timestamp()]
        elif sep and key in ('before','after'):
            try:
                moment=datetime.fromisoformat(value).timestamp()
            except ValueError:
                raise ValueError(_tr('日期格式应为 YYYY-MM-DD')) from None
            clause='timestamp'+('<' if key=='before' else '>=')+'?';params=[moment]
        elif sep and key=='label':
            clause='id IN (SELECT message FROM message_labels WHERE label=?)';params=[value]
        else:
            name_match = has_part([f"instr(lower({FILE_NAME}),lower(?))>0"])
            clause=f'(subject LIKE ? OR sender LIKE ? OR {SENDER_NAME} LIKE ? OR body LIKE ? OR {name_match})'
            params=['%'+token+'%']*4+[token]
            if not negative:plan.words.append(token.lower())
        clauses.append(('NOT ('+clause+')') if negative else '('+clause+')')
        values.extend(params)
    if conditions:
        clauses.append(has_part(conditions))
        values.extend(arguments)
    return plan


# ==========================================
# Function: Keep the predicate-only API for callers validating smart folders.
# Method: Validate both traditional tokens and the new visual filters with the shared compiler.
# ==========================================
def search_terms(query):
    plan=compile_search(query)
    return plan.clauses,plan.values
