"""Compact sender-composition summaries and stable per-message quick actions."""
from .i18n import text as _tr, join_text as _join_ui
from pathlib import Path
from .desktop_focus_cache import FocusPreviewUI,summary_title

# ==========================================
# Function: Bound ordinary row widgets while keeping every category summary reachable.
# Method: Apply pagination only to individual rows and retain complete summary objects.
# ==========================================
def focused_render_items(sections,limit):
    result=[];remaining=limit;more=False
    for section in sorted(sections,key=lambda section:not section.get('summary',False)):
        if section.get('summary'):
            result.append({'_summary':section,'account':''});continue
        values=section['shown'][:1] if section['collapsed'] else section['shown']
        result.extend(values[:remaining]);more=more or len(values)>remaining
        remaining=max(0,remaining-len(values))
    return result,more

# ==========================================
# Function: Add focused summary navigation and stable mail action controls.
# Method: Render native GTK rows backed by complete scoped membership snapshots.
# ==========================================
class FocusUI(FocusPreviewUI):
    # ==========================================
    # Function: Open a complete group as a paginated sublist.
    # Method: Retain the active view and account filters while replacing only list composition.
    # ==========================================
    def open_focus_group(self,key):
        if not self.close_document():return
        self.focus_group=key;self.limit=100;self.refresh()

    # ==========================================
    # Function: Return from a group sublist to its compact summaries.
    # Method: Clear the transient group key without changing stored view definitions.
    # ==========================================
    def close_focus_group(self,*unused):
        self.focus_group='';self.limit=100;self.refresh()

    # ==========================================
    # Function: Keep each focused category a single compact, keyboard-accessible destination.
    # Method: Align the category icon, name, sender preview and count in a retained row.
    # ==========================================
    def summary_row(self,section):
        g=self.g
        row=g.gtk_list_box_row_new()
        category=section['key'].split(':')[0]
        icons={'pinned':'spark-layout-pin','verification':'focus-key',
               'notification':'settings-notifications','newsletter':'inbox-list'}
        context=g.gtk_widget_get_style_context(row)
        g.gtk_style_context_add_class(context,b'focus-summary')
        if category in icons:
            g.gtk_style_context_add_class(context,('focus-'+category).encode())
        button=g.gtk_button_new()
        line=g.gtk_box_new(0,9)
        icon=Path(__file__).parent/'desktop_assets/icons'/(icons.get(category,'spark-layout-inbox')+'.svg')
        g.gtk_box_pack_start(line,g.image_file(icon,17),0,0,0)
        entry={'row':row,'button':button}
        for role in ('title','senders','count'):
            label=g.gtk_label_new(b'')
            g.gtk_style_context_add_class(g.gtk_widget_get_style_context(label),('focus-'+role).encode())
            if role!='count':
                g.gtk_label_set_xalign(label,0)
                g.gtk_label_set_ellipsize(label,3)
                g.gtk_label_set_max_width_chars(label,13 if role=='title' else 28)
            g.gtk_box_pack_start(line,label,role=='senders',1,0)
            entry[role]=label
        g.connect(button,'clicked',lambda *unused,key=section['key']:self.open_focus_group(key),group='focus-summaries')
        self.summary_rows[section['key']]=entry
        self.update_summary_senders(entry,section)
        g.gtk_container_add(button,line)
        g.gtk_container_add(row,button)
        g.gtk_container_add(self.widget('focus_summaries'),row)
        g.gtk_list_box_row_set_selectable(row,0)
        return row

    # ==========================================
    # Function: Refresh compact category labels without recreating the controls.
    # Method: Keep total and unread counts distinguishable and expose full details on hover.
    # ==========================================
    def update_summary_senders(self,entry,section):
        g=self.g
        entry['section']=section
        count=section.get('count',len(section.get('items',())))
        unread=section.get('unread',0)
        names=_join_ui('、',((item.get('sender_name') or item['sender'].split('@')[0]) for item in section['recent_senders']))
        g.label(entry['title'],section['title'])
        g.label(entry['senders'],names)
        g.label(entry['count'],'…' if count is None else _tr('{0} 未读').format(unread) if unread else str(count))
        context=g.gtk_widget_get_style_context(entry['count'])
        (g.gtk_style_context_add_class if unread else g.gtk_style_context_remove_class)(context,b'has-unread')
        g.gtk_widget_set_tooltip_text(entry['button'],(summary_title(section).rstrip(' ›')+('\n'+names if names else '')).encode())

    # ==========================================
    # Function: Construct the three compact left-side actions for one message.
    # Method: Capture the durable identity independently of current GTK selection.
    # ==========================================
    def row_actions(self,identity,item=None):
        g=self.g;box=g.gtk_box_new(1,0);buttons={};item=item or {}
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(box),b'row-action-column')
        for action,title,icon in [('done',_tr('完成'),'done'),('seen',_tr('已读 / 未读'),'seen'),('trash',_tr('移到废纸篓'),'trash')]:
            button=g.gtk_button_new();g.gtk_button_set_image(button,g.image_file(Path(__file__).parent/'desktop_assets/icons'/('spark-layout-'+icon+'.svg'),12));g.gtk_button_set_always_show_image(button,1)
            g.gtk_widget_set_tooltip_text(button,title.encode());g.gtk_widget_set_size_request(button,14,17)
            g.gtk_style_context_add_class(g.gtk_widget_get_style_context(button),b'row-quick-action')
            if action=='seen' and not item.get('seen',True):
                g.gtk_button_set_image(button,None);g.gtk_button_set_label(button,'●'.encode());g.gtk_style_context_add_class(g.gtk_widget_get_style_context(button),b'unread-action');g.gtk_widget_set_tooltip_text(button,_tr('标为已读').encode())
            g.connect(button,'clicked',lambda *unused,target=identity,code=action:self.run_action(lambda:self.quick_action(target,code)),group='list-row-'+identity)
            g.gtk_box_pack_start(box,button,0,0,0);buttons[action]=button
        self.quick_buttons[identity]=buttons
        self.update_quick_buttons(identity,item)
        return box

    # ==========================================
    # Function: Execute a mail action and finish navigation only after confirmed success.
    # Method: Snapshot pre-action neighbors, apply service semantics and preserve selection on errors.
    # ==========================================
    def quick_action(self,identity,action):
        if not identity or identity.startswith('job:'):return
        from .reversible import record
        ids=[item['id'] for item in self.items]
        policy=self.service.store.preference('main_action_policy','close');target=''
        if identity in ids:
            index=ids.index(identity);offset=1 if policy=='next' else -1
            if policy in ('next','previous') and 0<=index+offset<len(ids):target=ids[index+offset]
        selected=self.selected;finishing=action in ('done','trash','archive')
        # ==========================================
        # Function: Mutate exactly the captured mail and optional pin state.
        # Method: Delegate read/trash/provider archive to shared services and retain ordinary safe trash.
        # ==========================================
        def operation():
            message=self.service.store.state(identity)
            unpin=finishing and bool(message['pinned']) and self.service.store.preference('main_action_unpin',True)
            if unpin and action in ('trash','archive'):self.service.bulk_flags([identity],'pinned',False)
            if action=='seen':result=self.service.bulk_flags([identity],'seen',not bool(message['seen']))
            elif action=='done':result=self.service.move_message(identity,special='inbox' if message['done'] or message['archived'] else 'archive')
            else:result=self.service.bulk_action([identity],action)
            if unpin and action=='done':self.service.bulk_flags([identity],'pinned',False)
            return result
        # ==========================================
        # Function: Apply precomputed finishing navigation without overriding a newer user selection.
        # Method: Close or move only when the acted message remains selected and the save boundary succeeds.
        # ==========================================
        def success(outcome):
            if getattr(self,'undo_bar',None):self.undo_bar.offer(action,outcome[1])
            following=False
            closing=finishing and self.selected==identity and selected==identity
            if closing:
                if not self.close_document():self.refresh();return
                self.selected=target;following=bool(target)
            self.mail_changed([identity])
            if closing and not target and not getattr(self,'selected_chat',''):self.clear_reader()
            if following:
                self.layout_override=None;self.read(target)
        self.local_loader.action(lambda:record(self.service.store,[identity],action,operation),success,self.show_error)
