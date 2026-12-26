"""Keyboard-first native command palette for the mail workspace."""
import ctypes as C
from dataclasses import dataclass
from datetime import datetime, timedelta

from .desktop_search import header_panel, caption, entry_hint, page_buttons, update_pages
from .i18n import text as _tr
from .ui_actions import ICONS


# ==========================================
# Function: Represent a named user command without evaluating user-entered text.
# Method: Bind a fixed callback, translated title and optional search aliases to a session key.
# ==========================================
@dataclass(frozen=True)
class Command:
    key: str
    title: str
    icon: str
    action: object
    hint: str = ''
    aliases: str = ''


# ==========================================
# Function: Match commands across localized captions, abbreviations and shortcuts.
# Method: Prefer exact titles, prefixes and substrings over ordered fuzzy matches. Break ties by recency.
# ==========================================
def ranked(commands, query, recent=()):
    words = query.casefold().strip().split()
    result = []
    for order,command in enumerate(commands):
        title = str(command.title).casefold()
        text = ' '.join((title,str(command.hint),command.aliases)).casefold()
        score = 0
        for word in words:
            if title==word or word==command.key:continue
            if title.startswith(word):score+=1
            elif word in title:score+=2
            elif word in text:score+=3
            else:
                chars=iter(text)
                if not all(ch in chars for ch in word):break
                score+=5
        else:
            rank = recent.index(command.key) if command.key in recent else len(recent)
            result.append((score,rank,order,command))
    return [row[-1] for row in sorted(result)]


# ==========================================
# Function: Offer context-sensitive mail actions and navigation through a single transient surface.
# Method: Reuse the normal mail controllers and never provide a send or permanent delete command.
# ==========================================
class CommandPalette:
    # ==========================================
    # Function: Prepare one hidden native command menu for the window.
    # Method: Route text edits and keyboard movement independently of mailbox search and editor shortcuts.
    # ==========================================
    def __init__(self, app):
        self.app, self.g = app, app.g
        self.recent = []
        self.results = []
        self.cursor = 0
        self.start = 0
        self.commands = []
        g = self.g
        self.popup,root=header_panel(app,494,7)
        self.entry=g.gtk_entry_new()
        g.gtk_entry_set_max_length(self.entry,120)
        field=g.gtk_overlay_new()
        g.gtk_container_add(field,self.entry)
        entry_hint(g,field,self.entry,_tr('输入命令或查找设置…'))
        g.gtk_box_pack_start(root,field,0,1,0)
        self.rows=g.gtk_box_new(1,2)
        g.gtk_box_pack_start(root,self.rows,0,1,0)
        footer=g.gtk_box_new(0,8)
        g.gtk_box_pack_start(root,footer,0,1,0)
        self.count=caption(g,footer,'',b'quick-secondary',True)
        caption(g,footer,_tr('↑ ↓ 选择    Enter 执行    Esc 关闭'),b'quick-secondary')
        self.pages=page_buttons(g,footer,self.page)
        g.connect(self.entry,'changed',lambda *args:self.filter())
        g.connect(self.entry,'activate',lambda *args:app.run_action(self.execute))
        g.connect(self.entry,'key-press-event',self.key_pressed,count=3,returns=True)
        g.connect(app.widget('commands'),'clicked',lambda *args:app.run_action(self.toggle))

    # ==========================================
    # Function: List commands appropriate to the current account, selection and draft state.
    # Method: Capture exact message identities, expose common actions first and reuse all settings pages.
    # ==========================================
    def available(self):
        from .desktop_settings import PAGES
        from .desktop import VIEWS
        app=self.app
        current=app.current or {}
        identity=app.selected
        mail=bool(identity and current.get('id')==identity and not identity.startswith(('job:','contact:'))
                  and not app.multi and not getattr(app,'pending_read_identity',''))
        if mail:
            yield Command('reply',_tr('回复邮件'),'reader-reply',app.reply,'Ctrl R','reply 回复')
            yield Command('tomorrow',_tr('明天 09:00 提醒我'),'composer-reminder',
                          lambda:self.tomorrow(identity),_tr('当前邮件'),'reminder follow up 跟进')
            archived=current.get('done') or current.get('archived')
            yield Command('archive',_tr('移回收件箱') if archived else _tr('完成并归档'),'spark-layout-archive',
                          lambda:app.quick_action(identity,'done'),_tr('当前邮件'),'archive 归档')
        yield Command('compose',_tr('写邮件'),'spark-layout-compose',app.open_composer,'Ctrl N','compose new 写信')
        yield Command('search',_tr('搜索邮件或附件'),'spark-layout-search',lambda:app.show_search(True),'Ctrl F','find 搜索 筛选')
        yield Command('files',_tr('浏览全部附件'),'composer-attachment',
                      lambda:app.search_panel.files('has:attachment'),_tr('搜索'),'attachments files 文件')
        yield Command('pdf',_tr('查找 PDF 附件'),'file-pdf',
                      lambda:app.search_panel.files('type:pdf'),_tr('搜索'),'pdf files 文档')
        yield Command('today',_tr('今日待处理'),'activity-calendar',app.today.open,_tr('概览'),'today reminders 待办 提醒')
        if app.undo_bar.changes:
            yield Command('undo',_tr('撤销邮件操作'),'action-back',app.undo_bar.revert,'Ctrl Z','undo 撤回')
        if mail:
            yield Command('reply-all',_tr('全部回复'),'reader-reply-all',lambda:app.reply_extended('all'),'Ctrl Shift R','reply all')
            yield Command('forward',_tr('转发'),'reader-forward',lambda:app.reply_extended('forward'),_tr('当前邮件'),'forward')
            yield Command('seen',_tr('标为未读') if current.get('seen') else _tr('标为已读'),'spark-layout-seen',
                          lambda:app.quick_action(identity,'seen'),_tr('当前邮件'),'read unread')
            yield Command('pin',_tr('取消置顶') if current.get('pinned') else _tr('置顶'),'spark-layout-pin',
                          lambda:app.undo_bar.bulk([identity],'pinned',not bool(current.get('pinned'))),_tr('当前邮件'),'pin')
            yield Command('move',_tr('移动到文件夹'),'spark-layout-move',app.move_dialog,_tr('当前邮件'),'move')
            yield Command('snooze',_tr('稍后处理'),'spark-layout-snooze',lambda:app.date_action('snoozed_until'),_tr('当前邮件'),'snooze')
        yield Command('sync',_tr('同步邮件'),'spark-layout-sync',app.request_sync,_tr('邮箱'),'sync refresh 刷新')
        yield Command('theme',_tr('切换深浅主题'),'settings-appearance',self.theme,_tr('外观'),'theme dark light 深色 浅色')
        yield Command('settings',_tr('打开设置'),'spark-layout-preferences',app.preferences,'Ctrl ,','settings')
        for key in ('inbox','drafts','sent','unread','archive','reminders','pinned','snoozed','all'):
            yield Command('view:'+key,_tr('打开{0}').format(VIEWS[key]),'spark-layout-folder',
                          lambda name=key:app.set_view(name),_tr('跳转'),key)
        for key,(title,address) in app.account_scope_entries.items():
            yield Command('account:'+key,_tr('切换到{0}').format(title),'spark-layout-account',
                          lambda name=key:app.choose_account_scope(name),_tr('账户'),'account 账号 账户 '+address)
        for key,title in PAGES:
            yield Command('settings:'+key,_tr('设置 · {0}').format(title),'spark-layout-preferences',
                          lambda name=key:app.navigation_settings(name),_tr('偏好设置'),'settings '+key)

    # ==========================================
    # Function: Schedule a real next-day reminder independent of locale date strings.
    # Method: Use tomorrow's civil date and the shared reversible organization command.
    # ==========================================
    def tomorrow(self, identity):
        due = (datetime.now()+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0)
        self.app.undo_bar.bulk([identity],'reminder',due.timestamp())

    # ==========================================
    # Function: Toggle the configured theme from the resolved desktop appearance.
    # Method: Apply the same preference and native refresh used by Settings.
    # ==========================================
    def theme(self):
        from .desktop_preferences import resolved_theme
        self.app.service.store.set_preference('theme','light' if resolved_theme(self.app)=='dark' else 'dark')
        self.app.apply_appearance()

    # ==========================================
    # Function: Show commands without changing an active search, contact or selection.
    # Method: Close sibling flyouts, capture current context and give the command entry native focus.
    # ==========================================
    def toggle(self):
        app,g=self.app,self.g
        if self.popup in g.surfaces.opened:
            g.gtk_popover_popdown(self.popup)
            return
        if any(g.surfaces.states[key]['kind']=='dialog' for key in g.surfaces.opened):return
        app.close_navigation(immediate=True)
        self.origin=app.selected
        self.receipt=app.undo_bar.expires
        self.commands=list(self.available())
        if g.text(self.entry):g.text(self.entry,'')
        else:self.filter()
        g.gtk_popover_popup(self.popup)
        g.gtk_widget_grab_focus(self.entry)

    # ==========================================
    # Function: Reset the highlighted result when a query changes.
    # Method: Rank the in-memory command list without opening any mail or database message.
    # ==========================================
    def filter(self):
        self.results=ranked(self.commands,self.g.text(self.entry),self.recent)
        self.cursor=0
        self.start=0
        self.render()

    # ==========================================
    # Function: Present a short keyboard window into all matching commands.
    # Method: Keep eight visible choices and use the shared scroller for large type or narrow windows.
    # ==========================================
    def render(self):
        g=self.g
        g.disconnect('command-rows')
        g.clear(self.rows)
        self.buttons=[]
        if not self.results:caption(g,self.rows,_tr('没有匹配的命令'),b'quick-secondary')
        update_pages(g,self.pages,self.start,self.size,len(self.results))
        for index,cmd in enumerate(self.results[self.start:self.start+self.size],self.start):
            button=g.gtk_button_new()
            self.buttons.append(button)
            g.gtk_style_context_add_class(g.gtk_widget_get_style_context(button),b'command-row')
            line=g.gtk_box_new(0,10)
            g.gtk_container_add(button,line)
            g.gtk_box_pack_start(line,g.image_file(ICONS/(cmd.icon+'.svg'),17),0,0,0)
            caption(g,line,cmd.title,b'command-title',True,28)
            hint=cmd.hint if not cmd.hint.startswith('Ctrl') or self.app.shortcuts_visible else ''
            caption(g,line,hint,b'quick-secondary',False,16)
            g.gtk_widget_set_tooltip_text(button,cmd.title.encode())
            g.gtk_box_pack_start(self.rows,button,0,1,0)
            g.connect(button,'clicked',lambda *args,n=index:self.app.run_action(lambda:self.execute(n)),group='command-rows')
        g.gtk_widget_show_all(self.rows)
        self.highlight()
        if self.popup in g.surfaces.opened:g.surfaces.position(g.surfaces.states[self.popup])

    # ==========================================
    # Function: Fit a short page in the available vertical workspace, including large text modes.
    # Method: Limit the initial result set to eight items and leave room for the input and footer.
    # ==========================================
    @property
    def size(self):
        height = self.g.gtk_widget_get_allocated_height(self.app.widget('workspace_overlay'))
        return max(3,min(8,int((height-150)/max(42,getattr(self.app,'ui_font_size',14)*2.6))))

    # ==========================================
    # Function: Move one page without moving focus away from the text entry.
    # Method: Select the first item of the requested page and retain the current query.
    # ==========================================
    def page(self, step):
        position=self.start+step*self.size
        if 0<=position<len(self.results):
            self.cursor=self.start=position
            self.render()
            self.g.gtk_widget_grab_focus(self.entry)

    # ==========================================
    # Function: Keep arrow-key navigation inexpensive and visibly distinct from hover.
    # Method: Change the active style without recreating buttons while the window remains stable.
    # ==========================================
    def highlight(self):
        g=self.g
        for index,button in enumerate(self.buttons,self.start):
            (g.gtk_style_context_add_class if index==self.cursor else g.gtk_style_context_remove_class)(
                g.gtk_widget_get_style_context(button),b'active')
        g.label(self.count,f'{self.cursor+1} / {len(self.results)}' if self.results else '')

    # ==========================================
    # Function: Move through results without stealing text input or the IME's confirmation key.
    # Method: Handle only arrow navigation here and leave activation to the native entry.
    # ==========================================
    def key_pressed(self, widget, event, unused):
        key=C.c_uint()
        if not self.g.gdk_event_get_keyval(event,C.byref(key)) or key.value not in (65362,65364):return False
        if not self.results:return True
        self.cursor=(self.cursor+(-1 if key.value==65362 else 1))%len(self.results)
        page=self.cursor//self.size*self.size
        if page!=self.start:self.start=page;self.render()
        else:self.highlight()
        return True

    # ==========================================
    # Function: Dispatch exactly one explicit command after checking that its scope is still valid.
    # Method: Re-resolve by key, guard captured mail identity and keep recent choices only in memory.
    # ==========================================
    def execute(self, index=None):
        if not self.results or self.popup not in self.g.surfaces.opened:return
        cmd=self.results[self.cursor if index is None else index]
        self.g.gtk_popover_popdown(self.popup)
        current=next((entry for entry in self.available() if entry.key==cmd.key),None)
        if (not current or current.title!=cmd.title or self.app.selected!=self.origin
                or cmd.key=='undo' and self.app.undo_bar.expires!=self.receipt):
            self.app.message(_tr('选择已更改，请重新打开命令面板'))
            return
        self.recent=[cmd.key]+[item for item in self.recent if item!=cmd.key][:4]
        current.action()
