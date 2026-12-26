"""Compact, local mail search controls shared with saved folders and command actions."""
import time

from .i18n import text as _tr
from .search import with_filters
from .ui_actions import ICONS, icon_action

GROUPS = (
    (_tr('状态'), (('is:unread',_tr('未读')),('is:pinned',_tr('置顶')),('is:priority',_tr('优先')))),
    (_tr('时间'), (('days:1',_tr('今天')),('days:7',_tr('近 7 天')),('days:30',_tr('近 30 天')))),
    (_tr('附件'), (('has:attachment',_tr('有附件')),('type:pdf','PDF'),('type:image',_tr('图片')),
                    ('type:sheet',_tr('表格')),('type:document',_tr('文档')))),
)


# ==========================================
# Function: Build a theme-aware popup below the single header search field.
# Method: Use the native surface broker so flyouts share keyboard dismissal and reader occlusion.
# ==========================================
def header_panel(app, width, spacing):
    g = app.g
    popup = g.gtk_popover_new(app.widget('header_search'))
    g.surfaces.states[popup].update(placement='header', width=width)
    root = g.gtk_box_new(1,spacing)
    g.gtk_style_context_add_class(g.gtk_widget_get_style_context(root),b'quick-panel')
    g.gtk_container_add(popup,root)
    return popup,root


# ==========================================
# Function: Add a compact label with a known style and finite natural width.
# Method: Use plain text so addresses, filenames and subjects cannot supply native markup.
# ==========================================
def caption(g, host, text, role, expand=False, length=32):
    label = g.gtk_label_new(text.encode())
    g.gtk_label_set_xalign(label,0)
    g.gtk_label_set_single_line_mode(label,1)
    g.gtk_label_set_ellipsize(label,3)
    g.gtk_label_set_max_width_chars(label,length)
    g.gtk_style_context_add_class(g.gtk_widget_get_style_context(label),role)
    g.gtk_box_pack_start(host,label,expand,1,0)
    return label


# ==========================================
# Function: Show a passive hint inside an empty focused entry, including active filter choices.
# Method: Reuse the native editor's IME-aware hint binding without inserting text into the search.
# ==========================================
def entry_hint(g, overlay, entry, text, inset=14):
    label = g.gtk_label_new(text.encode())
    g.gtk_widget_set_no_show_all(label,1)
    g.gtk_label_set_ellipsize(label,3)
    g.gtk_label_set_single_line_mode(label,1)
    g.gtk_label_set_xalign(label,0)
    g.gtk_widget_set_margin_start(label,inset)
    g.gtk_widget_set_margin_end(label,10)
    g.gtk_widget_set_valign(label,3)
    g.gtk_style_context_add_class(g.gtk_widget_get_style_context(label),b'quick-secondary')
    g.gtk_overlay_add_overlay(overlay,label)
    g.bind_text_hint(overlay,entry,label,'app',entry=True)
    g.gtk_widget_set_tooltip_text(entry,text.encode())
    return label


# ==========================================
# Function: Offer pointer and keyboard access to every page of a compact workspace flyout.
# Method: Share the same accessible previous/next icons without reserving space on short lists.
# ==========================================
def page_buttons(g, host, callback):
    buttons = []
    for step,title,icon in ((-1,_tr('上一页'),'action-back'),(1,_tr('下一页'),'action-next')):
        button = icon_action(g,g.gtk_button_new(),title,icon,14)
        g.gtk_box_pack_start(host,button,0,0,0)
        g.gtk_widget_set_no_show_all(button,1)
        g.connect(button,'clicked',lambda *args,n=step:callback(n))
        buttons.append(button)
    return buttons


# ==========================================
# Function: Keep page controls in sync with a bounded set of visible rows.
# Method: Hide both ends on a single page and disable navigation beyond either limit.
# ==========================================
def update_pages(g, buttons, start, size, total):
    for button,enabled in zip(buttons,(start>0,start+size<total)):
        g.gtk_widget_set_sensitive(button,enabled)
        g.gtk_widget_set_visible(button,total>size)


# ==========================================
# Function: Combine visible filter choices with unrestricted keyboard search.
# Method: Keep the query entry separate from typed options and compile one saved-folder expression.
# ==========================================
class MailFilters:
    # ==========================================
    # Function: Construct a compact set of reusable filter controls.
    # Method: Reveal them only during mail search and commit changes through the normal list worker.
    # ==========================================
    def __init__(self, app):
        self.app, self.g = app, app.g
        g = self.g
        self.chips, self.fields = {}, {}
        self.options = ''
        self.pending_at = 0
        self.updating = False
        self.summary = entry_hint(g,app.widget('search_field'),app.widget('search'),_tr('搜索邮件或附件'),35)
        self.popup,root = header_panel(app,460,9)
        header = g.gtk_box_new(0,6)
        g.gtk_box_pack_start(root,header,0,1,0)
        caption(g,header,_tr('筛选邮件'),b'quick-heading',True)
        self.clear_button = self.button(header,_tr('重置'),self.reset)
        for title,group in GROUPS:
            line = g.gtk_box_new(0,5)
            g.gtk_box_pack_start(root,line,0,1,0)
            label = caption(g,line,title,b'quick-secondary')
            g.gtk_label_set_width_chars(label,6)
            for key,description in group:
                button = g.gtk_toggle_button_new()
                g.label(button,description,button=True)
                g.gtk_style_context_add_class(g.gtk_widget_get_style_context(button),b'filter-chip')
                g.gtk_box_pack_start(line,button,0,0,0)
                self.chips[key] = button
                g.connect(button,'toggled',lambda *args,k=key:self.toggle(k))
        for pairs in ((('from',_tr('发件人')),('to',_tr('收件人'))),(('file',_tr('附件名称')),)):
            line = g.gtk_box_new(0,8)
            g.gtk_box_pack_start(root,line,0,1,0)
            for key,title in pairs:
                field = g.gtk_entry_new()
                g.gtk_entry_set_width_chars(field,9)
                g.gtk_entry_set_max_length(field,240)
                g.gtk_entry_set_placeholder_text(field,title.encode())
                g.gtk_widget_set_tooltip_text(field,title.encode())
                g.gtk_box_pack_start(line,field,1,1,0)
                self.fields[key]=field
                g.connect(field,'changed',self.edited)
                g.connect(field,'activate',lambda *args:self.finish())
        footer = g.gtk_box_new(0,8)
        g.gtk_box_pack_start(root,footer,0,1,0)
        self.save_button = self.button(footer,_tr('存为智能文件夹'),self.save)
        caption(g,footer,'',b'quick-secondary',True)
        self.done = self.button(footer,_tr('查看结果'),self.finish,primary=True)
        g.connect(app.widget('filters'),'clicked',lambda *args:app.run_action(self.open))
        g.connect(app.widget('search'),'changed',self.edited)
        g.connect(app.widget('search'),'activate',lambda *args:self.finish())

    # ==========================================
    # Function: Bind a localized action inside the search flyout.
    # Method: Use established native button roles and report errors through the main application.
    # ==========================================
    def button(self, host, title, callback, primary=False):
        g = self.g
        button = g.gtk_button_new_with_label(title.encode())
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(button),b'suggested-action' if primary else b'quiet')
        g.gtk_box_pack_start(host,button,0,0,0)
        g.connect(button,'clicked',lambda *args:self.app.run_action(callback))
        return button

    # ==========================================
    # Function: Preserve specialized draft and contact searches until the user requests mail filters.
    # Method: Switch those scopes to all mail explicitly, keeping the selected account.
    # ==========================================
    def mail_scope(self):
        app = self.app
        return app.view!='drafts' and not app.contact_mode()

    # ==========================================
    # Function: Synchronize search hints for the current type of result.
    # Method: Present ordinary mail filters only in a compatible scope.
    # ==========================================
    def hint(self):
        g, app = self.g, self.app
        mail = self.mail_scope()
        title = _tr('搜索邮件或附件') if mail else _tr('搜索草稿与发件箱') if app.view=='drafts' else _tr('搜索联系人')
        g.label(app.widget('search_hint'),title)
        label = _tr('筛选') if mail else _tr('搜索邮件')
        selected = [str(description) for _,group in GROUPS for key,description in group
                    if g.gtk_toggle_button_get_active(self.chips[key])]
        selected.extend(g.text(entry).strip() for entry in self.fields.values() if g.text(entry).strip())
        count = len(selected)
        summary = ' · '.join(selected) if mail and selected else title
        g.label(self.summary,summary)
        g.gtk_widget_set_tooltip_text(app.widget('search'),summary.encode())
        if count and mail:label = _tr('筛选 · {0}').format(count)
        g.label(app.widget('filters'),label,button=True)
        context = g.gtk_widget_get_style_context(app.widget('filters'))
        (g.gtk_style_context_add_class if count and mail else g.gtk_style_context_remove_class)(context,b'active')

    # ==========================================
    # Function: Let keyboard and pointer users open the exact same filter surface.
    # Method: Retain account selection while leaving a specialized contact or draft search.
    # ==========================================
    def open(self):
        if not self.mail_scope():
            self.app.set_view('all')
            if not self.mail_scope():return
            self.app.show_search(True)
            return
        self.hint()
        self.g.gtk_popover_popup(self.popup)

    # ==========================================
    # Function: Hide configuration while keeping the selected chips in effect.
    # Method: Close only this menu and restore keyboard focus to the query.
    # ==========================================
    def finish(self):
        self.g.gtk_popover_popdown(self.popup)
        self.g.gtk_widget_grab_focus(self.app.widget('search'))
        self.tick(force=True)

    # ==========================================
    # Function: Avoid rescanning the mailbox for each intermediate keystroke in a name or search phrase.
    # Method: Invalidate outdated native rows and coalesce text edits without deferring explicit chip clicks.
    # ==========================================
    def edited(self, widget, unused):
        app=self.app
        if self.updating or app.rendering or app.closing:return
        if widget!=app.widget('search'):self.update(refresh=False)
        if getattr(app,'local_loader',None):app.local_loader.cancel('list')
        app.cancel_list_render()
        self.pending_at=time.monotonic()+.15

    # ==========================================
    # Function: Run just the latest typed search after a brief pause or on explicit submission.
    # Method: Reuse the workspace timer and leave draft and contact search semantics unchanged.
    # ==========================================
    def tick(self, force=False):
        if self.pending_at and (force or time.monotonic()>=self.pending_at):
            self.pending_at=0
            self.app.filter_changed(self.app.widget('search'))

    # ==========================================
    # Function: Maintain mutually exclusive time and attachment chips.
    # Method: Allow multiple state flags and suppress intermediate list refreshes.
    # ==========================================
    def toggle(self, key):
        if self.updating:return
        self.updating=True
        try:
            if self.g.gtk_toggle_button_get_active(self.chips[key]):
                for _,group in GROUPS[1:]:
                    if any(name==key for name,_ in group):
                        for name,_ in group:
                            if name!=key:self.g.gtk_toggle_button_set_active(self.chips[name],0)
        finally:self.updating=False
        self.update()

    # ==========================================
    # Function: Reflect active filters without inserting control syntax into the main field.
    # Method: Send changed predicates only through the normal, latest-only local search pipeline.
    # ==========================================
    def update(self, refresh=True):
        if self.updating:return
        options = [key for key,b in self.chips.items() if self.g.gtk_toggle_button_get_active(b)]
        fields = {key:self.g.text(entry) for key,entry in self.fields.items()}
        self.options = with_filters('',options,fields)
        self.hint()
        if refresh:self.app.filter_changed(self.app.widget('search'))

    # ==========================================
    # Function: Restore neutral filter choices or apply a shortcut such as PDF files.
    # Method: Clear field values and apply the preset together, refreshing at most once.
    # ==========================================
    def reset(self, refresh=True, preset=''):
        self.pending_at=0
        self.updating=True
        try:
            for key,b in self.chips.items():self.g.gtk_toggle_button_set_active(b,key==preset)
            for entry in self.fields.values():self.g.text(entry,'')
        finally:self.updating=False
        self.update(refresh)

    # ==========================================
    # Function: Compile the actual list query from free text and current visual choices.
    # Method: Keep folder constraints orthogonal and preserve literal contact and draft searches.
    # ==========================================
    def query(self):
        text = self.g.text(self.app.widget('search'))
        if not self.mail_scope():return text
        return ' '.join(filter(None,(self.app.smart_query,text.strip(),self.options)))

    # ==========================================
    # Function: Save a reusable search, including relative dates, to the existing smart-folder editor.
    # Method: Close the current flyout before opening the form so it remains a primary dialog.
    # ==========================================
    def save(self):
        self.finish()
        self.app.smart_folder_dialog()

    # ==========================================
    # Function: Open the attachment browser from the command palette.
    # Method: Use normal message results with in-place file controls and the same filter choices.
    # ==========================================
    def files(self, preset):
        app = self.app
        app.set_view('all')
        if app.view!='all':return
        app.show_search(True)
        self.g.text(app.widget('search'),'')
        self.reset(preset=preset)
        self.finish()


# ==========================================
# Function: Replace a search result snippet with one compact, actionable attachment row.
# Method: Reuse row callbacks and browse multiple matching parts without expanding the list.
# ==========================================
def file_row(app, host, identity, parts):
    from .attachment_cards import size_label
    g = app.g
    group = 'list-row-'+identity
    line = g.gtk_box_new(0,2)
    g.gtk_style_context_add_class(g.gtk_widget_get_style_context(line),b'result-files')
    g.gtk_box_pack_start(host,line,0,1,0)
    preview = g.gtk_button_new()
    g.gtk_box_pack_start(line,preview,1,1,0)
    content = g.gtk_box_new(0,5)
    g.gtk_container_add(preview,content)
    g.gtk_box_pack_start(content,g.image_file(ICONS/'composer-attachment.svg',14),0,0,0)
    label = caption(g,content,'',b'result-filename',True,26)
    g.gtk_label_set_ellipsize(label,2)
    index = -1
    cycle = None
    if len(parts)>1:
        cycle = g.gtk_button_new_with_label(b'')
        g.gtk_widget_set_tooltip_text(cycle,_tr('切换到下一个匹配的附件').encode())
        g.gtk_box_pack_start(line,cycle,0,0,0)
    save = icon_action(g,g.gtk_button_new(),_tr('另存附件'),'action-save',14)
    g.gtk_box_pack_start(line,save,0,0,0)

    # ==========================================
    # Function: Update the file caption while retaining the source identity and MIME part number.
    # Method: Advance in the filtered descriptor list without reading the part.
    # ==========================================
    def advance(*args):
        nonlocal index
        index = (index+1)%len(parts)
        part = parts[index]
        name = ' '.join(part['name'].replace('\0','').split()) or _tr('未命名附件')
        g.label(label,name)
        g.gtk_widget_set_tooltip_text(preview,_tr('预览 {0} · {1}').format(name,size_label(part.get('size'))).encode())
        if cycle:g.label(cycle,f'{index+1}/{len(parts)} ›',button=True)

    advance()
    if cycle:g.connect(cycle,'clicked',advance,group=group)
    g.connect(preview,'clicked',lambda *args:app.run_action(lambda:open_file(app,identity,parts[index])),group=group)
    g.connect(save,'clicked',lambda *args:app.run_action(lambda:open_file(app,identity,parts[index],save=True)),group=group)
    return preview,cycle,save


# ==========================================
# Function: Open or save just the requested result without marking its source mail as read.
# Method: Resolve the original MIME part off GTK and drop stale preview requests after navigation.
# ==========================================
def open_file(app, identity, descriptor, save=False):
    from .mime import attachment_content,attachment_parts,parse_mime
    name = descriptor['name'].replace('\x00','').replace('\\','/').split('/')[-1]
    if name in ('','.','..'):name='attachment'
    if save:
        destination = app.g.choose(app.window,_tr('保存附件'),name)
        if not destination:return
    else:
        app.document_request_serial = getattr(app,'document_request_serial',0)+1
        serial = app.document_request_serial

    # ==========================================
    # Function: Read only matching attachment bytes on a worker.
    # Method: Verify index, filename and media type against current MIME before preview or export.
    # ==========================================
    def read():
        mail = parse_mime(app.service.store.raw_message(identity))
        for index,part,filename in attachment_parts(mail):
            if index==descriptor['index'] and filename==descriptor['name'] and part.get_content_type()==descriptor['type']:
                data = attachment_content(part)
                if save:
                    destination.write_bytes(data)
                    return None
                return data
        raise ValueError(_tr('附件已改变，请重新搜索'))

    # ==========================================
    # Function: Prepare CSV, Office and other attachment previews outside the GTK event loop.
    # Method: Release the parsed MIME tree before decoding the selected file into a document model.
    # ==========================================
    def prepare():
        from .file_previews import preview
        data=read()
        return data,preview(name,data,descriptor['type'],native_text=True)

    # ==========================================
    # Function: Deliver export status or a preview to the current application window.
    # Method: Reuse the file workspace, its existing tabs and private document reader.
    # ==========================================
    def ready(result):
        if save:app.message(_tr('附件已保存'))
        elif app.document_request_serial==serial:
            data,model=result
            app.show_document(name,data,lambda:open_file(app,identity,descriptor,True),
                              descriptor['type'],identity,model,from_results=True)

    if save:app.background(read,ready)
    else:app.local_loader.request('result-file',prepare,ready)
