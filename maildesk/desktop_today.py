"""A compact, account-scoped mail checklist that leaves the reader and list intact."""
from datetime import datetime
import time

from .desktop_search import caption, header_panel, page_buttons, update_pages
from .i18n import text as _tr
from .today import OUTBOX, PAGE, complete, snapshot
from .ui_actions import ICONS, icon_action

TASKS = {
    'reminder': (_tr('跟进提醒'),'composer-reminder',_tr('完成跟进')),
    'snoozed_until': (_tr('稍后邮件已返回'),'spark-layout-snooze',_tr('已处理')),
    'priority': (_tr('优先未读'),'spark-layout-priority',_tr('标为已读')),
    'failed': (_tr('发送失败'),'composer-send',_tr('已核对')),
    'partial': (_tr('部分接受，需核对'),'composer-send',_tr('已核对')),
    'uncertain': (_tr('发送结果待核对'),'composer-send',_tr('已核对')),
}


# ==========================================
# Function: Keep follow-ups discoverable without adding another navigation rail or persistent sidebar.
# Method: Show a count in the existing overview heading and open a shared, paged command surface.
# ==========================================
class TodayPanel:
    # ==========================================
    # Function: Prepare a quiet entry point and a reusable checklist.
    # Method: Use ordinary native buttons and the same dismiss and focus rules as search.
    # ==========================================
    def __init__(self, app, host):
        self.app, self.g = app, app.g
        g = self.g
        self.data = self.key = self.pending = None
        self.offset = 0
        self.busy = False
        self.button = g.gtk_button_new_with_label(b'')
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(self.button),b'today-count')
        g.gtk_widget_set_no_show_all(self.button,1)
        g.gtk_box_pack_start(host,self.button,0,0,0)
        g.connect(self.button,'clicked',lambda *args:app.run_action(self.open),group='activity')
        self.popup,root = header_panel(app,478,6)
        top = g.gtk_box_new(0,6)
        g.gtk_box_pack_start(root,top,0,1,0)
        caption(g,top,_tr('今日待处理'),b'quick-heading',True)
        self.count = caption(g,top,'',b'quick-secondary')
        self.pages = page_buttons(g,top,self.page)
        self.host = g.gtk_box_new(1,2)
        g.gtk_box_pack_start(root,self.host,0,1,0)
        self.rows = []

    # ==========================================
    # Function: Resolve the account filter, including an inbox definition or a provider folder.
    # Method: Keep an empty intersection distinct from an unrestricted profile.
    # ==========================================
    def scope(self):
        app = self.app
        account = app.folder_account or (self.g.gtk_combo_box_get_active_id(app.widget('account_filter')) or b'all').decode()
        configured = app.inboxes.active()['accounts'] if app.view=='inbox' else []
        if account=='all':return tuple(configured) if configured else None
        return (account,) if not configured or account in configured else ()

    # ==========================================
    # Function: Show tasks from either the overview badge or the command palette.
    # Method: Revalidate account and date before showing any cached rows.
    # ==========================================
    def open(self):
        self.offset = 0
        self.refresh(force=True)
        self.render()
        self.g.gtk_popover_popup(self.popup)

    # ==========================================
    # Function: Page a busy day without constructing an unbounded set of native controls.
    # Method: Load the next small group, letting the storage snapshot clamp a shrinking list.
    # ==========================================
    def page(self, step):
        if self.pending or self.busy:return
        self.offset += step*PAGE
        self.refresh()

    # ==========================================
    # Function: Check for a time or storage change without rereading inbox preferences during idle ticks.
    # Method: Consult the cached clock boundary and committed revision before resolving account scope.
    # ==========================================
    def check_time(self):
        if self.pending or not (self.app.activity.visible or self.popup in self.g.surfaces.opened):return
        if (not self.data or self.key[2]!=self.app.service.store.work_revision
                or time.time()>=self.data['wake'] or datetime.now().date()!=self.key[1]):
            self.refresh()

    # ==========================================
    # Function: Update outstanding counts after commits, new local days or returning snoozes.
    # Method: Check an in-memory revision and a single wake time. Never poll the mail table on GTK.
    # ==========================================
    def refresh(self, force=False, scope=...):
        app, g = self.app, self.g
        opened = self.popup in g.surfaces.opened
        if app.closing or not (force or opened or app.activity.visible) or not getattr(app,'local_loader',None):return
        store = app.service.store
        if scope is ...:scope = self.scope()
        now = time.time()
        key = (scope,datetime.fromtimestamp(now).date(),store.work_revision,self.offset)
        if not force and (key==self.pending or key==self.key and self.data and now<self.data['wake']):return
        if not self.key or self.key[:2]!=key[:2]:
            self.data = None
            g.gtk_widget_hide(self.button)
            if opened:self.render()
        self.pending = key

        # ==========================================
        # Function: Publish the current count and repaint only an open menu.
        # Method: Reject a stale account or superseded request even if the worker was already started.
        # ==========================================
        def ready(result):
            if self.pending!=key:return
            self.pending = None
            if scope!=self.scope():return
            self.offset = result['offset']
            self.key = (*key[:3],self.offset)
            self.data = result
            g.label(self.button,_tr('今日待处理 · {0}  ›').format(result['total']),button=True)
            g.gtk_widget_set_visible(self.button,bool(result['total']))
            if self.popup in g.surfaces.opened:self.render()
        app.local_loader.request('today',lambda:snapshot(store,scope,key[3],now),ready)

    # ==========================================
    # Function: Paint at most one page with meaningful task types and actions.
    # Method: Use plain ellipsized subjects, secondary account and time details, and neutral completion controls.
    # ==========================================
    def render(self):
        g = self.g
        g.disconnect('today-rows')
        g.clear(self.host)
        self.rows = []
        data = self.data or dict(items=[],offset=0,total=0)
        total,offset = data['total'], data['offset']
        update_pages(g,self.pages,offset,PAGE,total)
        g.label(self.count,f'{offset+1}–{offset+len(data["items"])} / {total}' if total>PAGE else str(total) if total else '')
        if not total:
            caption(g,self.host,_tr('今天的事项已处理完毕') if self.data else _tr('正在整理今日事项…'),b'today-empty')
        for item in data['items']:
            self.add_row(item)
        g.gtk_widget_show_all(self.host)
        if self.popup in g.surfaces.opened:g.surfaces.position(g.surfaces.states[self.popup])

    # ==========================================
    # Function: Open an individual mail or explicitly mark just its displayed task handled.
    # Method: Capture each immutable descriptor separately and use the actual delivery status as the label.
    # ==========================================
    def add_row(self, item):
        g = self.g
        kind,icon,action = TASKS[item['kind']]
        title = ' '.join((item['title'] or '').replace('\0','').split()) or _tr('无主题')
        account = self.app.service.accounts.get(item['account'])
        address = account.email if account else item['account']
        stamp = datetime.fromtimestamp(item['stamp'])
        when = stamp.strftime('%H:%M' if stamp.date()==datetime.now().date() else '%m-%d %H:%M')
        line = g.gtk_box_new(0,4)
        g.gtk_box_pack_start(self.host,line,0,1,0)
        read = g.gtk_button_new()
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(read),b'command-row')
        g.gtk_box_pack_start(line,read,1,1,0)
        inner = g.gtk_box_new(0,10)
        g.gtk_container_add(read,inner)
        g.gtk_box_pack_start(inner,g.image_file(ICONS/(icon+'.svg'),18),0,0,0)
        text = g.gtk_box_new(1,3)
        g.gtk_box_pack_start(inner,text,1,1,0)
        caption(g,text,title,b'command-title',True,42)
        detail = f'{kind}  ·  {when}  ·  {address}'
        caption(g,text,detail,b'quick-secondary',True,44)
        g.gtk_widget_set_tooltip_text(read,(title+'\n'+detail).encode())
        g.connect(read,'clicked',lambda *args:self.app.run_action(lambda:self.read(item)),group='today-rows')
        done = icon_action(g,g.gtk_button_new(),action,'spark-layout-done',16)
        g.gtk_widget_set_valign(done,3)
        g.gtk_box_pack_start(line,done,0,0,0)
        g.connect(done,'clicked',lambda *args:self.app.run_action(lambda:self.finish(item)),group='today-rows')
        self.rows.append((read,done))

    # ==========================================
    # Function: Navigate to the source of the selected task without initiating any outbound action.
    # Method: Use normal reader transitions, including draft preservation and account-scoped navigation.
    # ==========================================
    def read(self, item):
        app = self.app
        self.g.gtk_popover_popdown(self.popup)
        if item['kind'] in OUTBOX:
            app.set_view('drafts',reveal_job=item['id'])
            return
        if app.contact_mode() or app.view=='drafts':
            app.set_view('all')
            if app.view!='all':return
        app.read(item['id'])

    # ==========================================
    # Function: Complete just this task and offer an immediate inverse.
    # Method: Serialize local state changes and ignore additional clicks until the transaction finishes.
    # ==========================================
    def finish(self, item):
        if self.busy:return
        app = self.app
        self.busy = True
        self.g.gtk_widget_set_sensitive(self.host,0)

        # ==========================================
        # Function: Reconcile the visible page after either success or a stale selection.
        # Method: Replace the page on the next local read and preserve the existing message reader.
        # ==========================================
        def finished(outcome=None,error=None):
            self.busy=False
            self.g.gtk_widget_set_sensitive(self.host,1)
            if error is not None:app.show_error(error)
            else:
                action,changes=outcome
                if action!='review':app.mail_changed([item['id']])
                app.undo_bar.offer(action,changes)
            self.refresh(force=True)
        app.local_loader.action(lambda:complete(app.service,item),finished,lambda error:finished(error=error))
