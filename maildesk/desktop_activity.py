"""Native idle-reader dashboard: a calendar and an actionable daily mail timeline."""
from .i18n import text as _tr
import ctypes as C
from datetime import date,datetime,timedelta
from .desktop_general import bind,P,I
from .ui_actions import ICONS,icon_action,state_action
from .i18n import date_label


# ==========================================
# Function: Turn the unused reader pane into a calm local mail overview.
# Method: Retain native widgets and query metadata on the existing bounded background loader.
# ==========================================
class MailActivity:
    # ==========================================
    # Function: Build the overview once without taking focus from the message list.
    # Method: Add an independent stack page with compact statistics, calendar and timeline hosts.
    # ==========================================
    def __init__(self,app):
        self.app=app;self.g=g=app.g;self.selected=date.today();self.limit=60;self.data=None;self.rows={};self.visible=False;self.key=None;self.pending=None;self.scope_key=None
        from .activity_cache import ActivityCache
        self.cache=ActivityCache(app.service.store);self.update_queued=False
        app.service.store.activity_listeners.add(self.changed)
        self.root=g.gtk_scrolled_window_new(None,None);g.gtk_scrolled_window_set_policy(self.root,2,1);g.gtk_widget_set_name(self.root,b'mail_activity')
        self.body=g.gtk_box_new(1,20);self.style(self.body,'activity-body');g.gtk_container_add(self.root,self.body)
        header=g.gtk_box_new(0,10);g.gtk_box_pack_start(self.body,header,0,1,0)
        self.label(header,_tr('邮件概览'),'activity-title',True)
        from .desktop_today import TodayPanel
        app.today=TodayPanel(app,header)
        self.subtitle=self.label(header,date_label(self.selected),'activity-muted')
        stats=g.gtk_box_new(0,0);self.style(stats,'activity-stats')
        bind(app,'gtk','gtk_box_set_homogeneous',None,P,I)(stats,1);g.gtk_box_pack_start(self.body,stats,0,1,0)
        self.stats={}
        for key,title,role,icon in (('received',_tr('今天收到'),'activity-incoming','spark-layout-inbox'),
                                    ('sent',_tr('今天发出'),'activity-outgoing','spark-layout-send'),
                                    ('active_days',_tr('活跃天数'),'activity-neutral','activity-calendar')):
            box=g.gtk_box_new(1,2);self.style(box,'activity-stat');g.gtk_box_pack_start(stats,box,1,1,0)
            caption=g.gtk_box_new(0,7);g.gtk_box_pack_start(box,caption,0,1,0)
            image=g.image_file(ICONS/(icon+'.svg'),16);self.style(image,role)
            g.gtk_box_pack_start(caption,image,0,0,0)
            self.stats[key]=(self.label(caption,title,'activity-muted'),self.label(box,'—','activity-number'))
        g.gtk_widget_set_tooltip_text(self.stats['active_days'][0],_tr('近一年活跃天数').encode())
        calendar=g.gtk_box_new(1,13);self.style(calendar,'activity-calendar');g.gtk_box_pack_start(self.body,calendar,0,1,0)
        heading=g.gtk_box_new(0,10);g.gtk_box_pack_start(calendar,heading,0,1,0);self.label(heading,_tr('收发热力图'),'activity-section',True);self.label(heading,_tr('近一年'),'activity-chip')
        from .activity_heatmap import ActivityHeatmap
        self.heatmap=ActivityHeatmap(self);g.gtk_box_pack_start(calendar,self.heatmap.widget,0,1,0)
        footer=g.gtk_box_new(0,6);g.gtk_box_pack_start(calendar,footer,0,1,0)
        self.year_total=self.label(footer,_tr('正在整理邮件记录…'),'activity-muted',True);self.label(footer,_tr('少'),'activity-muted')
        for index in range(5):
            swatch=g.gtk_box_new(0,0);self.style(swatch,'activity-level-'+str(index));self.style(swatch,'activity-swatch');g.gtk_widget_set_valign(swatch,3);g.gtk_box_pack_start(footer,swatch,0,0,0)
        self.label(footer,_tr('多'),'activity-muted')
        line=g.gtk_box_new(0,8);g.gtk_box_pack_start(self.body,line,0,1,0)
        self.day_title=self.label(line,_tr('今天'),'activity-section')
        self.day_count=self.label(line,_tr('正在载入当天邮件…'),'activity-muted',True)
        self.previous=self.button(line,_tr('前一天'),'action-back',lambda:self.select_day(self.selected-timedelta(days=1)))
        self.today_button=g.gtk_button_new_with_label(_tr('今天').encode());self.style(self.today_button,'activity-today');g.gtk_box_pack_start(line,self.today_button,0,0,0)
        g.connect(self.today_button,'clicked',lambda *unused:self.select_day(date.today()),group='activity')
        self.next=self.button(line,_tr('后一天'),'action-next',lambda:self.select_day(self.selected+timedelta(days=1)))
        self.timeline=g.gtk_box_new(1,0);g.gtk_widget_set_no_show_all(self.timeline,1);g.gtk_box_pack_start(self.body,self.timeline,0,1,0)
        self.empty=g.gtk_box_new(1,8);self.style(self.empty,'activity-empty');g.gtk_widget_set_no_show_all(self.empty,1);g.gtk_box_pack_start(self.body,self.empty,0,1,0)
        self.label(self.empty,_tr('这一天还没有邮件往来'),'activity-empty-title');self.empty_note=self.label(self.empty,_tr('选择其他日期，回顾之前的邮件'),'activity-muted')
        self.more=g.gtk_button_new_with_label(_tr('展开更多邮件').encode());self.style(self.more,'activity-more');g.gtk_box_pack_start(self.body,self.more,0,1,0);g.gtk_widget_set_no_show_all(self.more,1)
        g.connect(self.more,'clicked',lambda *unused:self.load_more(),group='activity')
        coverage=self.label(self.body,_tr('统计已同步邮件 · 不含垃圾邮件、废纸篓与草稿'),'activity-footnote')
        g.gtk_widget_set_tooltip_text(coverage,_tr('按邮件日期统计；已归档邮件仍保留在概览中，同一账户的重复文件夹副本合并显示。').encode())
        bind(app,'gtk','gtk_stack_add_named',None,P,P,C.c_char_p)(app.widget('reader_stack'),self.root,b'activity')
        g.gtk_widget_show_all(self.root)

    # ==========================================
    # Function: Attach one semantic CSS role to a native widget.
    # Method: Keep palette choices in the shared theme instead of per-widget providers.
    # ==========================================
    def style(self,widget,role):self.g.gtk_style_context_add_class(self.g.gtk_widget_get_style_context(widget),role.encode())

    # ==========================================
    # Function: Create a single-line label with bounded width and meaningful visual hierarchy.
    # Method: Let expanding labels absorb available space and ellipsize without widening the window.
    # ==========================================
    def label(self,host,text,role,expand=False):
        g=self.g;widget=g.gtk_label_new(text.encode());g.gtk_label_set_xalign(widget,0);g.gtk_label_set_ellipsize(widget,3);g.gtk_label_set_max_width_chars(widget,60)
        self.style(widget,role);g.gtk_box_pack_start(host,widget,expand,1,0);return widget

    # ==========================================
    # Function: Connect one persistent action in its owning row's lifecycle group.
    # Method: Let the caller supply the correct static or state-dependent artwork exactly once.
    # ==========================================
    def action_button(self,host,callback,group):
        g=self.g
        button=g.gtk_button_new()
        self.style(button,'activity-action')
        g.gtk_widget_set_valign(button,3)
        g.gtk_box_pack_start(host,button,0,0,0)
        g.connect(button,'clicked',lambda *unused:self.app.run_action(callback),group=group)
        return button

    # ==========================================
    # Function: Add a compact accessible action with a fixed title and icon.
    # Method: Use the shared artwork helper for date navigation and the trash action.
    # ==========================================
    def button(self,host,title,icon,callback,group='activity'):
        return icon_action(self.g,self.action_button(host,callback,group),title,icon,15)

    # ==========================================
    # Function: Reveal retained overview widgets whenever no document, mail or chat owns the reader.
    # Method: Restore the stack page immediately and request fresh local metadata independently.
    # ==========================================
    def show(self):
        self.visible=True;self.g.gtk_stack_set_visible_child_name(self.app.widget('reader_stack'),b'activity');self.refresh()

    # ==========================================
    # Function: Stop obsolete overview work when the user begins reading or composing.
    # Method: Invalidate its worker channel without destroying retained dashboard widgets.
    # ==========================================
    def hide(self):
        if self.visible:
            self.visible=False;self.pending=None
            if getattr(self.app,'local_loader',None):self.app.local_loader.cancel('activity')

    # ==========================================
    # Function: Coalesce committed mail events into one native-loop refresh.
    # Method: Queue a callback from worker threads; the retained cache resolves changed IDs on its worker.
    # ==========================================
    def changed(self,revision):
        if self.app.closing or self.update_queued:return
        self.update_queued=True;self.app.queue.put((self.flush_changes,None))

    # ==========================================
    # Function: Refresh visible activity after a batch of mail commits.
    # Method: Hidden pages retain their cache and consume accumulated journal entries when next opened.
    # ==========================================
    def flush_changes(self,unused=None):
        self.update_queued=False;self.refresh()

    # ==========================================
    # Function: Follow local midnight without polling mail or annual statistics.
    # Method: Compare civil dates in memory; only a changed day needs a new calendar window.
    # ==========================================
    def check_date(self):
        self.app.today.check_time()
        if self.visible and self.data and self.data['today']!=date.today().isoformat():self.refresh()

    # ==========================================
    # Function: Refresh only when account scope, calendar date or committed local data changes.
    # Method: Compare an in-memory commit revision and reuse cached envelopes across date, scope and pagination changes.
    # ==========================================
    def refresh(self):
        if not self.visible or self.app.closing:return
        app=self.app;g=self.g;store=app.service.store
        scope=app.today.scope()
        app.today.refresh(scope=scope)
        accounts={key:value.email for key,value in app.service.accounts.items()}
        if app.profile.demo:accounts['demo']='demo@example.com'
        today=date.today()
        if self.data and self.selected.isoformat()==self.data['today'] and today.isoformat()!=self.data['today']:self.selected=today;self.limit=60
        revision=store.activity_revision
        scope_key=(scope,tuple(accounts.items()));key=(revision,scope_key,today,self.selected,self.limit)
        if key==self.pending or (not self.pending and key==self.key):return
        if self.scope_key!=scope_key:
            # Hide the previous account immediately, but reuse any rows common
            # to both scopes once the worker returns the new membership.
            self.scope_key=scope_key;self.key=None;self.data=None;self.heatmap.data=None
            g.gtk_widget_hide(self.timeline);g.gtk_widget_queue_draw(self.heatmap.widget)
            for title,value in self.stats.values():g.label(value,'—')
            g.label(self.year_total,_tr('正在整理邮件记录…'));g.label(self.day_count,_tr('正在载入当天邮件…'))
            g.gtk_widget_hide(self.empty);g.gtk_widget_hide(self.more)
        self.pending=key
        if not getattr(app,'local_loader',None):
            from .desktop_loading import LocalLoader
            app.local_loader=LocalLoader(app)

        # ==========================================
        # Function: Apply one current local calendar snapshot on GTK's own thread.
        # Method: Discard superseded scope/date results and update stable timeline controls in place.
        # ==========================================
        def ready(result):
            if not self.visible or self.pending!=key:return
            self.pending=None;self.key=key;self.data=result;self.heatmap.data=result;self.render(result)
        app.local_loader.request('activity',lambda:self.cache.snapshot(accounts,scope,key[3],key[4],today),ready)

    # ==========================================
    # Function: Change the displayed civil day without losing the calendar or account context.
    # Method: Bound selections to the available year and reset only timeline pagination.
    # ==========================================
    def select_day(self,day):
        from .mail_activity import calendar_bounds
        self.selected=max(calendar_bounds(date.today())[0],min(day,date.today()));self.limit=60
        self.g.gtk_widget_queue_draw(self.heatmap.widget);self.refresh()

    # ==========================================
    # Function: Make all of a busy day's messages reachable without eager widget construction.
    # Method: Increase the local page in finite 60-message increments.
    # ==========================================
    def load_more(self):self.limit+=60;self.refresh()

    # ==========================================
    # Function: Update statistics and day navigation from a coherent completed query.
    # Method: Show real zero states, exact coverage and independent incoming/outgoing counts.
    # ==========================================
    def render(self,result):
        g=self.g;day=self.selected;today=date.fromisoformat(result['today']);counts=result['days'].get(day.isoformat(),{})
        g.label(self.day_title,_tr('今天') if day==today else date_label(day))
        g.gtk_widget_set_tooltip_text(self.day_title,date_label(day).encode())
        g.label(self.subtitle,date_label(today))
        for key,title in (('received',_tr('收到')),('sent',_tr('发出'))):
            label=str(_tr('今天收到') if key=='received' else _tr('今天发出')) if day==today else str(title)+' · '+date_label(day,True)
            g.label(self.stats[key][0],label);g.gtk_widget_set_tooltip_text(self.stats[key][0],label.encode())
            g.label(self.stats[key][1],str(counts.get(key,0)))
        g.label(self.stats['active_days'][1],str(result['active_days']))
        g.label(self.year_total,_tr('共 {0} 封 · 收到 {1} / 发出 {2}').format(result['received']+result['sent'],result['received'],result['sent']))
        g.label(self.day_count,_tr('{0} 封邮件  ·  收到 {1}  /  发出 {2}').format(result['total'],counts.get('received',0),counts.get('sent',0)))
        g.gtk_widget_set_sensitive(self.next,day<today);g.gtk_widget_set_sensitive(self.previous,day.isoformat()>result['start']);g.gtk_widget_set_sensitive(self.today_button,day!=today)
        self.render_rows(result['items']);g.gtk_widget_show(self.timeline);g.gtk_widget_queue_draw(self.heatmap.widget)
        g.gtk_widget_set_visible(self.empty,not result['items'])
        if not result['items']:
            g.gtk_widget_set_no_show_all(self.empty,0);g.gtk_widget_show_all(self.empty);g.gtk_widget_set_no_show_all(self.empty,1)
        g.gtk_widget_set_visible(self.more,len(result['items'])<result['total'])

    # ==========================================
    # Function: Reconcile timeline membership while preserving unaffected native rows.
    # Method: Track visual order by ID and keep fresh copy IDs even when only metadata changed.
    # ==========================================
    def render_rows(self,items):
        g=self.g
        order=[item['id'] for item in items]
        keep=set(order)
        for identity in list(self.rows):
            if identity not in keep:
                g.disconnect('activity-row-'+identity)
                g.gtk_widget_destroy(self.rows.pop(identity)['root'])
        reordered=list(self.rows)!=order
        for index,item in enumerate(items):
            identity=item['id']
            entry=self.rows.get(identity)
            signature=tuple(item[key] for key in ('sender','sender_name','recipients','subject','preview','direction','timestamp'))
            if entry and entry['signature']!=signature:
                g.disconnect('activity-row-'+identity)
                g.gtk_widget_destroy(entry['root'])
                entry=None
            created=entry is None
            if created:
                entry=self.rows[identity]=self.create_row(item)
                entry['signature']=signature
            entry['item']=item
            if reordered or created:
                g.gtk_box_reorder_child(self.timeline,entry['root'],index)
            self.update_actions(entry,item)
            if created:
                g.gtk_widget_show_all(entry['root'])
        if reordered:
            self.rows={identity:self.rows[identity] for identity in order}

    # ==========================================
    # Function: Refresh the action image, accessible name and unread weight only for changed flags.
    # Method: Remember the painted booleans independently of potentially mutable message snapshots.
    # ==========================================
    def update_actions(self,entry,item):
        g=self.g
        for key in ('done','seen'):
            active=bool(item[key])
            if entry['flags'].get(key)==active:
                continue
            if key=='done':
                title=_tr('移回收件箱') if active else _tr('完成并归档')
            else:
                title=_tr('标为未读') if active else _tr('标为已读')
                context=g.gtk_widget_get_style_context(entry['subject'])
                (g.gtk_style_context_remove_class if active else g.gtk_style_context_add_class)(context,b'activity-unread')
            state_action(g,entry[key],title,'spark-layout-'+key,active,14)
            entry['flags'][key]=active

    # ==========================================
    # Function: Create one linked mail overview with an explicit source and three compact actions.
    # Method: Separate reading from mutation buttons and keep sender/body text bounded in the native row.
    # ==========================================
    def create_row(self,item):
        g=self.g;identity=item['id'];group='activity-row-'+identity;root=g.gtk_box_new(0,12);self.style(root,'activity-row')
        rail=g.gtk_box_new(1,0);g.gtk_box_pack_start(root,rail,0,1,0)
        node=self.label(rail,'↑' if item['direction']=='sent' else '↓','activity-node');self.style(node,'activity-outgoing' if item['direction']=='sent' else 'activity-incoming')
        g.gtk_label_set_xalign(node,.5)
        connector=g.gtk_box_new(1,0);self.style(connector,'activity-connector');g.gtk_widget_set_halign(connector,3);g.gtk_box_pack_start(rail,connector,1,1,3)
        open_button=g.gtk_button_new();self.style(open_button,'activity-open');g.gtk_box_pack_start(root,open_button,1,1,0)
        content=g.gtk_box_new(1,5);g.gtk_container_add(open_button,content)
        sender=(_tr('发给 ')+(item['recipients'] or _tr('收件人'))) if item['direction']=='sent' else item['sender_name'] or item['sender']
        self.label(content,sender,'activity-author');subject=self.label(content,item['subject'] or _tr('无主题'),'activity-subject');self.label(content,item['preview'] or _tr('无文字正文'),'activity-preview')
        g.gtk_widget_set_tooltip_text(open_button,(sender+'\n'+item['subject']).encode())
        g.connect(open_button,'clicked',lambda *unused:self.app.run_action(lambda:self.app.read(identity)),group=group)
        trailing=g.gtk_box_new(1,9);g.gtk_widget_set_valign(trailing,1);g.gtk_widget_set_margin_top(trailing,3);g.gtk_box_pack_start(root,trailing,0,0,0)
        stamp=self.label(trailing,datetime.fromtimestamp(item['timestamp']).strftime('%H:%M'),'activity-time');g.gtk_label_set_xalign(stamp,1)
        actions=g.gtk_box_new(0,3);g.gtk_box_pack_start(trailing,actions,0,0,0)
        entry={'root':root,'subject':subject,'open':open_button,'flags':{}}
        for code in ('done','seen'):
            entry[code]=self.action_button(actions,lambda code=code:self.act(identity,code),group)
        entry['trash']=self.button(actions,_tr('移到废纸篓'),'spark-layout-trash',lambda:self.act(identity,'trash'),group)
        g.gtk_box_pack_start(self.timeline,root,0,1,0);return entry

    # ==========================================
    # Function: Apply timeline actions locally without changing the reader/list selection.
    # Method: Serialize one captured identity's mutation through the same durable action worker as mail views.
    # ==========================================
    def act(self,identity,action):
        app=self.app
        copies=list(self.rows.get(identity,{}).get('item',{}).get('copy_ids',[identity]))

        # ==========================================
        # Function: Resolve the latest committed state immediately before executing a quick action.
        # Method: Preserve click order and use actual archive/trash mappings rather than display-only flags.
        # ==========================================
        def operation():
            state=app.service.store.state(identity)
            if action=='seen':return app.service.bulk_flags(copies,'seen',not all(app.service.store.state(copy)['seen'] for copy in copies))
            return app.service.move_message(identity,special=('inbox' if state['done'] else 'archive') if action=='done' else 'trash')
        from .reversible import record
        targets = copies if action=='seen' else [identity]
        app.local_loader.action(lambda:record(app.service.store,targets,action,operation),
                                lambda outcome:(app.mail_changed(targets),app.undo_bar.offer(action,outcome[1])),app.show_error)
