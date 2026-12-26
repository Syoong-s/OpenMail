"""One inline, explicit send check shared by the full and conversation composers."""
import re

from .i18n import text as _tr

HISTORY = re.compile(
    r'^\s*(?:--\s*$|[-‐—]{2,}\s*(?:original message|forwarded message|转发邮件|原始邮件)'
    r'|On .{1,400} wrote:\s*$|在.{1,400}写道[:：]\s*$|发件人[:：].+<[^>]+>)', re.I)
PROMISE = re.compile(
    r'(?:请(?:查收|参阅|查看|见)|详见|见|查收|参见|见下方|查看|见随信|附上|提供|作为|在|放在|请看|已加上|已添加)\s*(?:此|本|邮件|随信|随附的)?附件'
    r'|(?:附件(?:中|里|为|是|包含|如|见|内|有|请|[:：])|(?:^|[，, ])附件\s*$|随信附上|随函附上|特此附上|已附上|附上了|文件已附|^附上|随邮件附)'
    r'|\b(?:attached|attaching|enclosed|enclosing|see (?:the |my )?attachments?|find (?:the |my )?attachments?|as an attachment)\b', re.I)
NEGATIVE = re.compile(
    r'(?:无|没有|未|无需|不含|不用|不带|忘了|未加|不需要)\s*(?:添加|附上|发送|附)?附件|(?:没有|未|不|无需)附上'
    r'|\b(?:not|isn.t|wasn.t|no|never|haven.t|hasn.t|without)\s+(?:(?:an?|any|been|file|files|is|are|was|were) )*'
    r'attach(?:ment|ed|ing)s?\b', re.I)


# ==========================================
# Function: Detect a probable missing file only in the newly authored part of a message.
# Method: Exclude attachments, generated signatures, quoted and forwarded history and negative phrases.
# ==========================================
def missing_attachment(payload):
    if payload.get('attachments'):return False
    body = payload.get('body') or ''
    baseline = (payload.get('editor_baseline') or {}).get('body','')
    if baseline and body.endswith(baseline):body = body[:-len(baseline)]
    for line in body.splitlines():
        if HISTORY.match(line):break
        if line.lstrip().startswith(('>', '＞')):continue
        for phrase in re.split(r'[。！？!?;；\u2028]', line):
            if PROMISE.search(phrase) and not NEGATIVE.search(phrase):return True
    return False


# ==========================================
# Function: Offer adding the missing file or deliberately proceeding without it.
# Method: Reuse the owning editor's signal group and send validation instead of a modal dialog.
# ==========================================
class AttachmentHint:
    # ==========================================
    # Function: Prepare a lightweight warning near the composer footer.
    # Method: Keep the entire row outside show-all layout until a send actually needs attention.
    # ==========================================
    def __init__(self, editor, host, attach, proceed):
        g = self.g = editor.g
        self.row = g.gtk_box_new(0, 5)
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(self.row), b'attachment-hint')
        g.gtk_box_pack_start(host, self.row, 0, 1, 0)
        text = _tr('提到了附件，尚未添加文件')
        label = g.gtk_label_new(text.encode())
        g.gtk_widget_set_tooltip_text(label, text.encode())
        g.gtk_label_set_ellipsize(label,3)
        g.gtk_label_set_xalign(label,0)
        g.gtk_box_pack_start(self.row,label,1,1,0)
        self.add = g.gtk_button_new_with_label(_tr('添加附件').encode())
        self.anyway = g.gtk_button_new_with_label(_tr('仍然发送').encode())
        for button,callback in ((self.add,attach),(self.anyway,proceed)):
            g.gtk_box_pack_start(self.row,button,0,0,0)
            g.connect(button,'clicked',lambda *args,fn=callback:editor.app.run_action(fn),group=editor.group)
        g.gtk_widget_show_all(self.row)
        g.gtk_widget_set_no_show_all(self.row,1)
        self.hide()

    # ==========================================
    # Function: Show an explicit exception only while the draft still matches the hint.
    # Method: A second press of Send or Ctrl+Enter cannot silently bypass the warning.
    # ==========================================
    def stop(self, payload, confirmed):
        warn = not (confirmed and self.g.gtk_widget_get_visible(self.row)) and missing_attachment(payload)
        self.g.gtk_widget_set_visible(self.row, warn)
        return warn

    # ==========================================
    # Function: Invalidate the previous confirmation opportunity after an edit.
    # Method: Remove the transient row without consuming editor space.
    # ==========================================
    def hide(self):
        self.g.gtk_widget_hide(self.row)
