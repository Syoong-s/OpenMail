"""Capture and check the real GTK surface tree in an isolated, provider-free demo."""
import argparse
import ctypes as C
from datetime import date, datetime
import os
from pathlib import Path
import sys
import time
import traceback
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_localization import LocalizationScenario
from verify_mail_responsiveness import main


# ==========================================
# Function: Exercise the application's layered windows, menus and editors on a synthetic profile.
# Method: Use real GTK activation, allocation and cancellation, then persist named PNGs and geometry checks.
# ==========================================
class SurfaceScenario(LocalizationScenario):
    # ==========================================
    # Function: Wait for GTK allocations and queued mailbox work without blocking the native event loop.
    # Method: Dispatch pending events up to a bounded deadline while allowing a minimum paint interval.
    # ==========================================
    def settle(self, delay=.09, condition=None):
        start = time.monotonic()
        while time.monotonic()-start < delay or (condition and not condition()):
            if time.monotonic()-start > 12:
                raise TimeoutError(self.checks[-1:] or 'startup')
            if not self.iterate(None, 0):
                time.sleep(.002)

    # ==========================================
    # Function: Verify that real GTK panels fit their host and have a visible allocation.
    # Method: Measure translated frame coordinates after layout, independently of the requested placement.
    # ==========================================
    def capture(self, name, window=None, delay=.09):
        from maildesk.desktop_general import bind, P
        print('Capture', name, flush=True)
        self.settle(delay)
        g = self.app.g
        root = window or self.app.window
        assert g.gtk_widget_get_mapped(root) and name not in self.checks, name
        bind(self.app,'gtk','gtk_container_check_resize',None,P)(root)
        size = [g.gtk_widget_get_allocated_width(root), g.gtk_widget_get_allocated_height(root)]
        panels = []
        for key in g.surfaces.opened:
            state = g.surfaces.states[key]
            if state['root'] != root:
                continue
            frame = state['frame']
            assert g.gtk_widget_get_mapped(frame), name
            x,y,w,h = g.surfaces.rectangle(frame,root)
            panels.append([state['kind'],x,y,w,h])
            if min(w,h) < 12 or min(x,y) < -1 or x+w > size[0]+1 or y+h > size[1]+1:
                self.overflow.append((name,panels[-1],size))
        self.metrics[name] = {'size':size,'panels':panels}
        self.snapshot(name+'.png',root)
        self.checks.append(name)

    # ==========================================
    # Function: Inspect a managed popover and its optional submenus.
    # Method: Activate the production toggle, preserve the parent chain, then dismiss the same child.
    # ==========================================
    def menu(self,name,button=None,popup=None,inspect=None):
        g = self.app.g
        if button:
            popup = g.surfaces.links[button]
            g.gtk_toggle_button_set_active(button,1)
        else:
            g.gtk_popover_popup(popup)
        try:
            self.settle(.11)
            assert popup in g.surfaces.opened, name
            state = g.surfaces.states[popup]
            self.capture(name,state['root'],.025)
            if inspect:
                inspect(state)
        finally:
            g.gtk_popover_popdown(popup)
            self.settle(.03)

    # ==========================================
    # Function: Locate real child popover buttons without depending on translated labels.
    # Method: Filter the live menu registry by native container ancestry.
    # ==========================================
    def submenus(self,parent):
        g = self.app.g
        return [button for button in list(g.surfaces.links) if g.gtk_widget_is_ancestor(button,parent)]

    # ==========================================
    # Function: Run a real blocking editor and its cancel path without external side effects.
    # Method: Dispatch the checks from a retained one-shot callback inside GtkDialog's nested main loop.
    # ==========================================
    def dialog(self,name,open_dialog,inspect=None,response=-6,follow=None):
        g = self.app.g
        previous = list(g.surfaces.opened)
        errors = []
        visited = []

        # ==========================================
        # Function: Capture the topmost dialog after its child controls are allocated.
        # Method: Close through the normal response signal, including when a nested assertion fails.
        # ==========================================
        def respond(unused):
            opened = [key for key in g.surfaces.opened if key not in previous and g.surfaces.states[key]['kind']=='dialog']
            if not opened:
                return 1
            key = opened[-1]
            visited.append(key)
            second = len(visited)>1
            try:
                form = next(form for form in reversed(self.app.active_forms) if form.window==key)
                self.capture(follow if second else name,g.surfaces.states[key]['root'],.06)
                if inspect and not second:
                    inspect(form)
            except Exception as error:
                errors.append(error)
            finally:
                g.gtk_dialog_response(key,-6 if errors or second else response)
            return int(bool(follow and not second and not errors))

        callback = C.CFUNCTYPE(C.c_int,C.c_void_p)(respond)
        source = g.g_timeout_add(100,C.cast(callback,C.c_void_p),None)
        try:
            result = open_dialog()
        finally:
            if not visited or (follow and len(visited)==1 and not errors):
                g.g_source_remove(source)
        if errors:
            raise errors[0]
        assert visited and visited[0] not in g.surfaces.opened, name
        if follow:
            assert len(visited)==2, follow
        self.settle(.035)
        return result

    # ==========================================
    # Function: Route a key through GTK with a valid keyboard and a focused application window.
    # Method: Attach a native GDK event to this test window, without sending global window-manager input.
    # ==========================================
    def send_key(self,key,modifiers=0):
        from maildesk.desktop_general import bind, P, I
        g = self.app.g
        dispatch = bind(self.app,'gtk','gtk_main_do_event',None,P)
        create = bind(self.app,'gdk','gdk_event_new',P,I)
        free = bind(self.app,'gdk','gdk_event_free',None,P)
        display = bind(self.app,'gdk','gdk_display_get_default',P)()
        seat = bind(self.app,'gdk','gdk_display_get_default_seat',P,P)(display)
        keyboard = bind(self.app,'gdk','gdk_seat_get_keyboard',P,P)(seat)
        set_device = bind(self.app,'gdk','gdk_event_set_device',None,P,P)
        event = create(8)  # GDK_KEY_PRESS
        try:
            sample = KeyPress.from_address(event)
            sample.keyval = key
            sample.state = modifiers
            # GTK's default entry bindings also resolve the hardware key through the active keymap.
            keymap = bind(self.app,'gdk','gdk_keymap_get_for_display',P,P)(display)
            lookup = bind(self.app,'gdk','gdk_keymap_get_entries_for_keyval',I,P,C.c_uint,P,P)
            entries,count = C.c_void_p(),C.c_int()
            if lookup(keymap,key,C.byref(entries),C.byref(count)):
                sample.hardware_keycode = C.c_uint.from_address(entries.value).value
                g.g_free(entries)
            sample.window = g.g_object_ref(g.gtk_widget_get_window(self.app.window))
            set_device(event,keyboard)
            dispatch(event)
        finally:
            free(event)

    # ==========================================
    # Function: Verify the mailbox list, search, floating navigation and top-level editors.
    # Method: Exercise their actual shortcuts and popover anchors with the account still selected.
    # ==========================================
    def workspace(self):
        app,g = self.app,self.app.g
        self.capture('overview')
        app.show_search(True)
        self.capture('search',delay=.24)
        app.show_search(False)
        self.menu('inbox-switcher',app.widget('view_toggle'))
        self.menu('accounts',app.account_pill)
        app.toggle_selection()
        self.capture('bulk-actions')
        app.toggle_selection()
        g.gtk_button_clicked(app.widget('toast_close'))
        assert not g.gtk_revealer_get_reveal_child(app.widget('toast_revealer'))
        app.open_navigation('navigation_menu')
        self.capture('mailbox-sidebar',delay=.25)
        app.close_navigation(immediate=True)
        app.open_navigation('folders_menu')
        self.capture('folder-sidebar',delay=.25)
        section = next(iter(app.folder_account_sections.values()))
        self.menu('account-palette',self.submenus(section['root'])[0])
        self.menu('folder-account-actions',section['more'])
        folder = next(row for row in app.folder_row_widgets.values() if not row['row']['special'])
        self.menu('folder-actions',folder['more'],inspect=self.folder_actions)
        app.begin_folder_edit(folder['row']['account'])
        self.capture('folder-edit')
        app.cancel_folder_edit()
        app.close_navigation(immediate=True)
        pins = [w for key,w in app.rail_widgets.items() if not key.startswith('core:')]
        self.menu('pin-actions',popup=next(s['id'] for s in g.surfaces.states.values() if s['anchor'] in pins))
        self.dialog('inbox-add',app.choose_inbox_mode)
        self.dialog('inbox-create',lambda:app.inbox_dialog('smart'))
        self.dialog('inbox-edit',app.inbox_dialog)
        self.dialog('inbox-card',lambda:app.inbox_card_dialog('notification'))
        self.dialog('account-colors',app.account_colors_dialog)
        self.dialog('smart-folder',app.smart_folder_dialog)
        self.dialog('folder-manager',app.manage_folders,self.folder_manager)
        for mode in ('classic','smart','focused'):
            app.select_inbox_mode(mode)
            self.settle(.18,self.list_ready)
            assert app.inboxes.active()['mode']==mode,mode
            self.capture('inbox-'+mode)

    # ==========================================
    # Function: Validate keyboard navigation, compact chrome and the real reversible Today checklist.
    # Method: Drive synthetic task dates and an ambiguous delivery without allowing any network transport.
    # ==========================================
    def quick_actions(self):
        app,g = self.app,self.app.g
        store = app.service.store
        today,commands = app.today,app.commands
        en = self.lang=='en'
        app.set_view('inbox')
        self.settle(.15,self.list_ready)
        now = time.time()
        store.organize(self.ids[0],reminder=now-120)
        store.organize(self.ids[1],snoozed_until=now-2)
        job = store.save_draft('demo',dict(to='studio@example.invalid',
            subject='Updated design specifications' if en else '新一版设计规范与交付清单',body='Review'))
        with store.db() as db:
            db.execute("UPDATE jobs SET state='uncertain',message_id='<review@example.invalid>' WHERE id=?",(job,))
        today.refresh()
        self.settle(.15,lambda:today.data and today.data['total']>=2 and not today.pending)
        assert g.gtk_widget_get_mapped(today.button)
        self.capture('today-overview')
        chrome = {name:g.surfaces.rectangle(app.widget(name),app.window) for name in
                  ('header','header_search','quick_prompt','rail','list_header','listpane','reader')}
        self.metrics['workspace-geometry'] = chrome
        if args.font_size==14:
            assert chrome['header'][3]<=50 and chrome['rail'][2]<=48,chrome
            assert chrome['reader'][2]>chrome['listpane'][2],chrome
        g.gtk_button_clicked(today.button)
        self.settle(.12,lambda:today.rows and not today.pending)
        self.capture('today-tasks')
        assert today.data['items'][0]['id']==job
        g.gtk_button_clicked(today.rows[0][1])
        self.settle(.12,lambda:not today.pending and app.undo_bar.changes and today.data['items'][0]['id']!=job)
        assert store.job(job)['state']=='uncertain'
        self.capture('today-reviewed')
        g.gtk_button_clicked(app.undo_bar.undo)
        self.settle(.12,lambda:not today.pending and today.data['items'][0]['id']==job)
        self.send_key(65307)
        self.settle(.08)
        assert today.popup not in g.surfaces.opened
        g.gtk_button_clicked(app.widget('toast_close'))
        g.gtk_button_clicked(today.button)
        self.settle(.12,lambda:today.rows and not today.pending)
        g.gtk_button_clicked(today.rows[0][0])
        self.settle(.2,lambda:app.view=='drafts' and self.list_ready() and app.current and app.current['id']==job)
        assert app.selected=='job:'+job and app.current['state']=='uncertain'
        app.set_view('inbox')
        self.settle(.15,self.list_ready)
        self.send_key(ord('k'),4)
        self.settle(.12)
        assert commands.popup in g.surfaces.opened and g.gtk_window_get_focus(app.window)==commands.entry
        self.capture('command-palette')
        self.send_key(65364)
        assert commands.cursor==1
        g.gtk_button_clicked(commands.pages[1])
        assert commands.start>0
        self.send_key(65362)
        assert commands.start==0
        g.text(commands.entry,'no such item 671984')
        assert not commands.results
        g.text(commands.entry,'files')
        self.capture('command-files')
        assert commands.results[0].key=='files'
        self.send_key(65293)
        self.settle(.18,self.list_ready)
        assert app.view=='all' and app.search_panel.options=='has:attachment',(
            app.view,app.search_panel.options,commands.recent,commands.popup in g.surfaces.opened,
            g.gtk_window_get_focus(app.window)==commands.entry,self.inspect(app.window)[:10])
        self.quick_files()
        self.quick_composer()
        with store.db() as db:
            db.execute('DELETE FROM jobs WHERE id=?',(job,))
        store.organize(self.ids[0],reminder=0)
        store.organize(self.ids[1],snoozed_until=0)
        app.set_view('inbox')
        self.settle(.15,self.list_ready)

    # ==========================================
    # Function: Verify the desktop file browser from selection through preview, export and undo.
    # Method: Use real MIME parts, capture native widgets and redirect only the destination picker to the test folder.
    # ==========================================
    def quick_files(self):
        from email.message import EmailMessage
        from tempfile import TemporaryDirectory
        app,g = self.app,self.app.g
        en = self.lang=='en'
        store,panel = app.service.store,app.search_panel
        mail = EmailMessage()
        mail['From'] = 'Maya Lin <maya@example.invalid>' if en else '林夏 <maya@example.invalid>'
        mail['To'] = 'demo@example.com'
        mail['Subject'] = 'Field notes and measurements' if en else '观测记录与数据表'
        mail['Message-ID'] = '<quick-files@example.invalid>'
        mail.set_content('For our next meeting.' if en else '附上下次讨论要用的两份记录。')
        name = 'Field notes' if en else '本周观测记录'
        mail.add_attachment(b'First,10\n',maintype='text',subtype='csv',filename=name+' A.csv')
        mail.add_attachment(b'Second,12\n',maintype='text',subtype='csv',filename=name+' B.csv')
        mail.add_attachment(b'# Notes\n',maintype='text',subtype='markdown',filename='Notes.md')
        identity = store.ingest('demo','INBOX','quick','301',mail.as_bytes())
        g.gtk_button_clicked(app.widget('filters'))
        for key in ('days:1','days:7','type:sheet','is:unread'):
            g.gtk_toggle_button_set_active(panel.chips[key],1)
        g.text(panel.fields['from'],'maya')
        g.text(panel.fields['file'],name)
        self.settle(.26,lambda:self.list_ready() and identity in app.result_buttons)
        assert 'days:1' not in panel.options and 'has:attachment' not in panel.options
        assert app.total==1 and len(app.items[0]['matching_files'])==2
        self.capture('visual-filters')
        self.metrics['workspace-geometry']['search-open']=g.surfaces.rectangle(app.widget('header'),app.window)
        g.gtk_button_clicked(panel.done)
        preview,cycle,save = app.result_buttons[identity]
        g.gtk_button_clicked(cycle)
        self.capture('attachment-results')
        g.gtk_button_clicked(preview)
        self.settle(.13,lambda:app.document and app.document.origin_id==identity)
        assert app.document.tabs[app.document.active_key]['data']==b'Second,12\n'
        self.capture('result-preview')
        assert app.document.in_reader and g.gtk_widget_get_mapped(app.document.root)
        assert self.metrics['result-preview']['size']==self.metrics['attachment-results']['size']
        assert not store.state(identity)['seen']
        with TemporaryDirectory() as temp:
            target = Path(temp)/'copy.csv'
            with patch.object(g,'choose',return_value=target):
                g.gtk_button_clicked(save)
                self.settle(.18,lambda:target.exists() and target.stat().st_size)
            assert target.read_bytes()==b'Second,12\n'
        app.close_document()
        app.show_search(False)
        self.settle(.22,self.list_ready)
        app.read(identity)
        self.settle(.2,lambda:app.selected==identity and not app.pending_read_identity)
        g.gtk_button_clicked(app.widget('commands'))
        self.capture('command-message')
        g.text(app.commands.entry,'tomorrow' if en else '明天')
        assert app.commands.results[0].key=='tomorrow'
        g.gtk_button_clicked(app.commands.buttons[0])
        self.settle(.14,lambda:app.undo_bar.changes and store.state(identity)['reminder']>0)
        self.capture('undo-reminder')
        g.gtk_button_clicked(app.undo_bar.undo)
        self.settle(.14,lambda:not store.state(identity)['reminder'] and self.list_ready())
        app.quick_action(identity,'trash')
        self.settle(.15,lambda:app.undo_bar.changes and store.state(identity)['trashed'])
        self.capture('undo-trash')
        self.send_key(ord('f'),4)
        self.settle(.1)
        assert panel.popup in g.surfaces.opened
        self.send_key(65307)
        self.settle(.08)
        entry=app.widget('search')
        g.gtk_widget_grab_focus(entry)
        assert g.gtk_window_get_focus(app.window)==entry
        self.send_key(ord('z'),4)
        assert app.undo_bar.changes and store.state(identity)['trashed']
        app.show_search(False)
        g.gtk_widget_grab_focus(app.widget('messages'))
        self.send_key(ord('z'),4)
        self.settle(.15,lambda:not store.state(identity)['trashed'] and self.list_ready())
        g.gtk_button_clicked(app.widget('toast_close'))
        app.clear_reader()
        with store.db() as db:db.execute('DELETE FROM messages WHERE id=?',(identity,))
        app.refresh()
        self.settle(.15,self.list_ready)

    # ==========================================
    # Function: Inspect the missing-file intervention and a genuine queue-to-draft cancellation.
    # Method: Queue a fixture directly in the isolated database with an unclaimed deadline and assert draft identity.
    # ==========================================
    def quick_composer(self):
        from tempfile import TemporaryDirectory
        app,g = self.app,self.app.g
        en = self.lang=='en'
        store = app.service.store
        app.open_composer()
        editor = app.composer
        subject = 'Notes for the next session' if en else '下周讨论会的准备材料'
        body = 'Please see the attached notes.' if en else '你好，\n\n下周讨论的准备材料请查收附件。'
        for key,value in (('to','maya@example.invalid'),('subject',subject),('body',body)):editor.value(key,value)
        editor.response(editor.window,2,None)
        self.settle(.15)
        hint = editor.attachment_hint
        assert g.gtk_widget_get_mapped(hint.row) and not editor.busy
        self.capture('missing-attachment')
        editor.response(editor.window,2,None)
        assert g.gtk_widget_get_visible(hint.row) and not editor.busy
        with patch.object(app.service,'compose',wraps=app.service.compose) as compose:
            g.gtk_button_clicked(hint.anyway)
            self.settle(.12,lambda:compose.called and not editor.busy)
            assert compose.call_count==1 and compose.call_args.kwargs['send']
            assert not editor.closed and not g.gtk_widget_get_visible(hint.row)
        editor.response(editor.window,2,None)
        assert g.gtk_widget_get_visible(hint.row) and not editor.busy
        with TemporaryDirectory() as temp:
            source = Path(temp)/'Notes.txt'
            source.write_text('Meeting notes',encoding='utf-8')
            with patch.object(g,'choose',return_value=source):
                g.gtk_button_clicked(hint.add)
            assert editor.attachments and not g.gtk_widget_get_visible(hint.row)
        self.capture('attachment-added')
        attachments = list(editor.attachments)
        editor.close()
        app.composer = None
        due = time.time()+60
        draft = dict(to='maya@example.invalid',subject=subject,body=body,attachments=attachments)
        mid = '<quick-undo@example.invalid>'
        identity = store.save_draft('demo',draft,delivery=(b'message',[],mid,due))
        app.undo_bar.queued(dict(id=identity,message_id=mid,due=due),subject)
        self.capture('undo-send')
        second = store.save_draft('demo',dict(draft,subject='Other'),delivery=(b'other',[],'<other@example.invalid>',due))
        app.undo_bar.queued(dict(id=second,message_id='<other@example.invalid>',due=due),'Other')
        assert app.undo_bar.visible==second and g.gtk_widget_get_visible(app.undo_bar.next)
        from maildesk.desktop_general import bind,P
        bind(app,'gtk','gtk_button_pressed',None,P)(app.undo_bar.cancel)
        g.gtk_button_clicked(app.undo_bar.next)
        assert app.undo_bar.visible==identity
        g.gtk_button_clicked(app.undo_bar.cancel)
        assert len(app.undo_bar.deliveries)==2
        g.gtk_button_clicked(app.undo_bar.cancel)
        self.settle(.25,lambda:app.composer and app.composer.identity==identity and self.list_ready())
        assert store.job(identity)['state']=='draft' and app.composer.value('body')==body
        assert app.undo_bar.visible==second and store.job(second)['state']=='queued'
        app.undo_bar.hide_delivery()
        assert store.job(second)['state']=='queued'
        store.cancel(second)
        store.delete_draft(second)
        assert app.composer.attachments==attachments and not app.undo_bar.deliveries
        self.capture('send-restored')
        app.composer.close()
        app.composer = None
        store.delete_draft(identity)

    # ==========================================
    # Function: Visit each second-level command in a folder's context menu.
    # Method: Use a synthetic folder and dismiss each child without activating the final operation.
    # ==========================================
    def folder_actions(self,state):
        children = self.submenus(state['content'])
        assert len(children)==3
        for name,button in zip(('folder-color','folder-delete','folder-move'),children):
            self.menu(name,button)

    # ==========================================
    # Function: Inspect the folder manager's sidebar, triage menu and destructive state.
    # Method: Click a saved demo row and change only unsaved controls.
    # ==========================================
    def folder_manager(self,form):
        g = self.app.g
        g.gtk_button_clicked(next(iter(form.folder_buttons.values())))
        self.menu('folder-manager-actions',self.submenus(g.object(form.builder,'folder_manager_tree'))[0])
        form.value('operation','delete')
        self.capture('folder-manager-delete')

    # ==========================================
    # Function: Review each settings page with the same form and sidebar.
    # Method: Select each entry in order and inspect a real dropdown without saving preferences.
    # ==========================================
    def settings_pages(self,form):
        from maildesk.desktop_settings import PAGES
        g = self.app.g
        stack = g.object(form.builder,'settings_stack')
        for key,unused in PAGES:
            g.gtk_button_clicked(g.object(form.builder,'settings_nav_'+key))
            assert g.gtk_stack_get_visible_child_name(stack)==key.encode(), key
            self.capture('settings-'+key,delay=.14)
            if key=='appearance':
                choice = next(choice for choice in form.choices if choice.key=='theme')
                self.menu('settings-theme-options',choice.button)
                self.menu('settings-color-picker',form.colors[0].button)
            if key=='contacts':
                self.contacts(form.contacts_page)
            if key=='filters':
                self.filters(form.filters_page)

    # ==========================================
    # Function: Verify a displayed GTK style context actually resolves the current accent.
    # Method: Query a named color on the existing widgets, not the source string of a CSS provider.
    # ==========================================
    def accent(self,widget):
        from maildesk.desktop_general import bind, P, I, S
        lookup = bind(self.app,'gtk','gtk_style_context_lookup_color',I,P,S,P)
        color = (C.c_double*4)()
        assert lookup(self.app.g.gtk_widget_get_style_context(widget),b'tm_accent',C.byref(color))
        return '#'+''.join(f'{round(component*255):02x}' for component in color[:3])

    # ==========================================
    # Function: Verify live theme changes on both the main window and the open settings panel.
    # Method: Cancel a preset and compare the provider, resolved colors and persistent settings to baseline.
    # ==========================================
    def appearance(self):
        from maildesk.desktop_settings import settings_dialog
        from maildesk.appearance_theme import PRESETS
        from maildesk.message_style import BUBBLE_DEFAULTS
        app = self.app
        before = app.palette_css_source
        original = self.accent(app.window)
        provider = app.palette_provider
        assert original==app.reader_palette['accent']

        # ==========================================
        # Function: Preview the opposite theme, then a preset with one custom bubble.
        # Method: Let the production debounce timer run and test how existing menus inherit the new color.
        # ==========================================
        def preview(form):
            self.send_key(ord('f'),4)
            assert not app.g.gtk_revealer_get_reveal_child(app.widget('search_revealer'))
            other = 'light' if args.theme=='dark' else 'dark'
            form.value('theme',other)
            self.settle(.35)
            expected = PRESETS['paper' if other=='light' else 'codex'][1][4]
            assert self.accent(form.window)==expected==self.accent(app.window)
            assert form.value('bubble_color_own')==BUBBLE_DEFAULTS[other][0]
            self.capture('preview-theme')
            form.value('bubble_color_own','#428396')
            form.value('appearance_scheme','ocean')
            self.settle(.35)
            assert self.accent(form.window)==PRESETS['ocean'][1][4]
            assert form.value('bubble_color_own')=='#428396'
            assert app.service.store.preference('theme','dark')==args.theme
            self.capture('preview-palette')
            choice = next(choice for choice in form.choices if choice.key=='appearance_scheme')
            self.menu('preview-menu',choice.button)

        self.dialog('appearance',lambda:settings_dialog(app,'appearance'),preview)
        assert app.palette_provider==provider and app.palette_css_source==before
        assert self.accent(app.window)==original

    # ==========================================
    # Function: Enumerate mapped top-levels in this isolated GTK process.
    # Method: Free only the list nodes as the underlying windows remain owned by GTK.
    # ==========================================
    def mapped(self):
        from maildesk.desktop_general import bind
        from maildesk.gtk_native import GList
        app,g = self.app,self.app.g
        windows = bind(app,'gtk','gtk_window_list_toplevels',C.POINTER(GList))

        head = cursor = windows()
        result = set()
        try:
            while cursor:
                window = cursor.contents.data
                if g.gtk_widget_get_mapped(window):
                    result.add(window)
                cursor = cursor.contents.next
            return result
        finally:
            g.g_list_free(head)

    # ==========================================
    # Function: Inspect a true GtkEntryCompletion window once native suggestions have appeared.
    # Method: Identify the additional mapped top-level after editing the To entry and dismiss it by clearing.
    # ==========================================
    def completion(self):
        from maildesk.desktop_general import bind,P,I
        app,g = self.app,self.app.g
        g.gtk_window_present(app.window)
        app.open_composer()
        editor = app.composer
        self.settle(.25)
        entry = editor.fields['to'][0]
        g.gtk_widget_grab_focus(entry)
        self.settle(.13,lambda:bind(app,'gtk','gtk_widget_has_focus',I,P)(entry))
        before = self.mapped()
        assert editor.completions[0].suggestions
        if os.name=='nt':
            # ==========================================
            # Function: Commit one synthetic character on GTK's Win32 IME backend.
            # Method: Insert through GtkEditable while the test key has a native keyboard device.
            # ==========================================
            def commit(widget,event,unused):
                insert=bind(app,'gtk','gtk_editable_insert_text',None,P,C.c_char_p,I,C.POINTER(I))
                insert(entry,b'e',1,C.byref(I()))
                return True
            g.connect(entry,'key-press-event',commit,count=3,returns=True,group=editor.group)
        self.send_key(ord('e'))
        self.settle(.5)
        extra = self.mapped()-before
        assert len(extra)==1,(extra,editor.value('to'),g.gtk_window_get_focus(app.window)==entry,
                              bind(app,'gtk','gtk_widget_has_focus',I,P)(entry),len(editor.completions[0].suggestions))
        self.capture('recipient-suggestions',extra.pop())
        width = self.metrics['recipient-suggestions']['size'][0]
        assert 200<=width<=g.gtk_widget_get_allocated_width(app.window),width
        editor.value('to','')
        self.settle(.25)
        editor.close()
        app.composer = None

    # ==========================================
    # Function: Visit new, edit and bulk confirmation states on the address book.
    # Method: Resolve only generated contacts and dismiss all changes and merge/delete prompts.
    # ==========================================
    def contacts(self,page):
        self.settle(.12,lambda:len(page.items)>=2)
        people = list(page.items)
        self.person = people[0]
        page.new()
        self.capture('new-contact')
        page.dismiss_editor()
        page.open_person(self.person)
        self.settle(.1,lambda:page.person==self.person)
        self.capture('edit-contact')
        page.dismiss_editor()
        page.toggle_select()
        self.settle(.2)
        page.selected.update(people[:2])
        page.update_bulk()
        self.capture('contact-selection')
        for name,handler in [('contact-delete',page.bulk_delete),('contact-merge',page.bulk_merge)]:
            handler()
            self.capture(name)
            self.app.g.gtk_popover_popdown(page.confirmation)

    # ==========================================
    # Function: Check rule cards, nested editors and manual run selectors.
    # Method: Exercise disabled sample data and cancel before any filtering or training starts.
    # ==========================================
    def filters(self,page):
        identity = next(iter(page.card_views))
        page.card_views[identity].toggle_details()
        self.capture('filter-expanded')
        self.dialog('filter-add',page.edit)
        self.dialog('filter-edit',lambda:page.edit(identity),
                    lambda unused:self.dialog('filter-sources',page.editor.choose_sources))
        self.dialog('filter-delete',lambda:page.operation(identity,'delete'))
        self.dialog('filter-learn',lambda:page.learn(identity))
        self.dialog('filter-scope',page.manual.choose_source)
        self.dialog('filter-pick',page.manual.choose_rule)

    # ==========================================
    # Function: Exercise a configured account's status, color menu and removal confirmation.
    # Method: Mock only the disposable profile listing and credential-state text, never the Cancel button.
    # ==========================================
    def accounts(self):
        from maildesk.config import Account
        from maildesk.desktop_settings import settings_dialog
        app = self.app
        account = Account('sample','test@example.invalid','imap.invalid','smtp.invalid')

        # ==========================================
        # Function: Verify a name-only edit leaves the previous credentials and connection untouched.
        # Method: Enter the metadata confirmation page without starting a worker, then cancel before persistence.
        # ==========================================
        def metadata(form):
            from maildesk.credentials import identity
            form.value('title','Studio')
            assert form.allow_metadata and not form.value('secret') and form.value('method')=='password'
            assert identity(form.read_candidate())==identity(account)
            form.begin()
            assert form.stage=='success' and form.metadata_only and form.receipt is None
            self.capture('account-details-confirm')

        # ==========================================
        # Function: Inspect account-specific controls inside the actual settings window.
        # Method: Invoke the remove button with a cancel-only dialog runner.
        # ==========================================
        def account_page(form):
            host = app.g.object(form.builder,'page_accounts')
            self.menu('account-color-menu',self.submenus(host)[0])
            self.dialog('account-edit',lambda:app.g.gtk_button_clicked(form.account_buttons[(account.id,'edit')]),metadata)
            self.dialog('account-login',lambda:app.g.gtk_button_clicked(form.account_buttons[(account.id,'login')]))
            self.dialog('account-forget',lambda:app.g.gtk_button_clicked(form.account_buttons[(account.id,'forget')]))
            self.dialog('account-remove',lambda:app.g.gtk_button_clicked(form.account_buttons[(account.id,'remove')]))

        with patch.object(app.profile,'demo',False),patch.object(app.profile,'accounts',return_value=[account]), \
                patch.object(app.profile,'credential_state',return_value='Demo'):
            self.dialog('account-card',lambda:settings_dialog(app,'accounts'),account_page)

    # ==========================================
    # Function: Exercise the settings editors, sign-in flow and scheduling controls.
    # Method: Reuse the demo account and cancel all actions before connecting, writing or sending anything.
    # ==========================================
    def editors(self):
        from maildesk.desktop_settings import settings_dialog,template_settings,label_settings
        from maildesk.settings_composer import auto_copy_settings
        from maildesk.settings_inbox import policy_settings,gatekeeper_settings
        from maildesk.desktop_signin import SignInWizard
        from maildesk.settings_contacts import contact_details_dialog
        from maildesk import filter_rules
        app = self.app
        filter_rules.save(app.service.store,{'name':'Studio','account':'','enabled':False,'mode':'all',
                          'conditions':[{'field':'subject','op':'contains','value':'Review'}],
                          'source_mode':'all','sources':{},'subfolders':False,'destinations':{'demo':'Archive'}})
        self.dialog('preferences',lambda:settings_dialog(app),self.settings_pages)
        self.dialog('contact-details',lambda:contact_details_dialog(app,self.person))
        for name,action in [('template-settings',template_settings),('label-settings',label_settings),
                            ('auto-copy',auto_copy_settings),('recognition',policy_settings),
                            ('gatekeeper',gatekeeper_settings)]:
            self.dialog(name,lambda:action(app))
        self.dialog('priority-senders',lambda:policy_settings(app,True))
        self.dialog('sign-in',lambda:SignInWizard(app).run(),self.sign_in_pages)

    # ==========================================
    # Function: Confirm the picker, date entry and preset synchronize without queuing a message.
    # Method: Exercise calendar boundaries and accept only a future synthetic schedule before clearing it.
    # ==========================================
    def scheduling(self):
        from maildesk.scheduling import choose_schedule,preset_time
        app = self.app
        result = self.dialog('schedule',lambda:choose_schedule(app),self.calendar_controls,response=1)
        assert result==preset_time('tomorrow',app.service.store).isoformat(timespec='minutes'),result
        cleared = self.dialog('reschedule',lambda:choose_schedule(app,current=result),response=2)
        assert cleared==''
        assert self.dialog('schedule-cancel',lambda:choose_schedule(app,clear=False)) is None

    # ==========================================
    # Function: Check pointer and keyboard interaction with a leap day in the displayed calendar.
    # Method: Exercise native GTK buttons and send key events to the active date, preserving the time.
    # ==========================================
    def calendar_controls(self,form):
        grid,g = form.calendar,form.g
        form.value('when','2028-01-31 13:42')
        assert grid.day==date(2028,1,31) and form.value('preset')=='custom'
        grid.move_month(1)
        assert form.value('when')=='2028-02-29 13:42'
        self.capture('leap-day')
        g.gtk_button_clicked(grid.buttons[grid.cells.index(date(2028,3,1))])
        assert form.value('when')=='2028-03-01 13:42'
        for key,expected in ((65361,date(2028,2,29)),(65366,date(2028,3,29)),(65364,date(2028,4,5))):
            focus = grid.buttons[grid.cells.index(grid.day)]
            assert g.gtk_window_get_focus(self.app.window)==focus
            self.send_key(key)
            self.settle(.04)
            assert grid.day==expected,(key,expected,grid.day)
        assert datetime.fromisoformat(form.value('when')).strftime('%H:%M')=='13:42'
        form.value('when','2028-')
        assert grid.day==date(2028,4,5)
        form.value('preset','tomorrow')
        assert grid.day==datetime.fromisoformat(form.value('when')).date()

    # ==========================================
    # Function: Check native notices, the tray context menu and the separate migration window.
    # Method: Use isolated app windows, skip the migration worker and release their signal groups.
    # ==========================================
    def utility(self):
        from maildesk.desktop_general import bind, P
        from maildesk.desktop_notifications import NotificationCards
        from maildesk.storage_runtime import StorageProgress
        app,g = self.app,self.app.g
        app.tray_popup(None,3,0,None)
        try:
            self.capture('tray',g.gtk_widget_get_toplevel(app.tray_menu))
        finally:
            bind(app,'gtk','gtk_menu_popdown',None,P)(app.tray_menu)
        cards = NotificationCards(app)
        try:
            assert cards.show('Studio','Project notes',explicit=True)
            assert cards.show('TeleMail','Private content',preview=False,explicit=True)

            # ==========================================
            # Function: Require two complete, non-overlapping notification cards before capture.
            # Method: Measure allocated rectangles because label wrapping depends on the actual width.
            # ==========================================
            def stacked():
                if len(cards.cards)!=2:
                    return False
                width = g.gtk_widget_get_allocated_width(cards.window)
                height = g.gtk_widget_get_allocated_height(cards.window)
                bottom = 0
                for card in cards.cards:
                    widget = card['widget']
                    x,y,w,h = g.surfaces.rectangle(widget,cards.window)
                    if not g.gtk_widget_get_mapped(widget) or min(w,h)<=1 or y<bottom:
                        return False
                    if x<0 or x+w>width or y+h>height:
                        return False
                    bottom = y+h
                return True

            self.settle(.12,stacked)
            self.capture('notifications',cards.window)
            assert stacked()
            assert 'Private content' not in self.inspect(cards.window)
        finally:
            cards.close()
        for name,error in (('storage-progress',None),('storage-error','Folder unavailable')):
            progress = StorageProgress(app,error=error)
            try:
                self.capture(name,progress.window)
            finally:
                g.disconnect(progress.group)
                g.gtk_widget_destroy(progress.window)
                g.g_main_loop_unref(progress.loop)

    # ==========================================
    # Function: Review the provider, configuration, progress and completion layouts without authenticating.
    # Method: Feed synthetic events through the production worker queue and cancel before accepting credentials.
    # ==========================================
    def sign_in_pages(self,form):
        from types import SimpleNamespace
        from maildesk.i18n import text as tr
        from maildesk.desktop_general import bind,P,S,I
        g = form.g
        has_class = bind(self.app,'gtk','gtk_style_context_has_class',I,P,S)
        for provider in ('gmail','outlook','microsoft365','other'):
            form.choose_provider(provider)
            self.capture('sign-in-'+provider)
            if provider in ('gmail','other'):
                choice = next(choice for choice in form.choices if choice.key=='method')
                self.menu('sign-in-'+provider+'-methods',choice.button)
                form.value('method','password' if provider=='gmail' else 'token')
                self.capture('sign-in-'+form.value('method'))
        adj = g.gtk_scrolled_window_get_vadjustment(g.object(form.builder,'details_scroll'))
        scroll = bind(self.app,'gtk','gtk_adjustment_set_value',None,P,C.c_double)
        scroll(adj,10000)
        self.capture('sign-in-advanced')
        assert bind(self.app,'gtk','gtk_adjustment_get_value',C.c_double,P)(adj)>0
        scroll(adj,0)
        form.candidate = SimpleNamespace(email='studio@example.invalid',login_name='studio@example.invalid',
                                         imap_host='imap.example.invalid',smtp_host='smtp.example.invalid',auth='oauth2')
        form.candidate_method = 'token'
        form.show_stage('checking')
        form.status(tr('可随时取消；只有两项验证都成功并点击完成才会保存。'))
        form.events.put((form.generation,'progress',('imap','verified')))
        form.events.put((form.generation,'progress',('smtp','connecting')))
        form.poll()
        self.capture('sign-in-checking')
        form.events.put((form.generation,'error',tr('连接验证未完成，请检查网络、服务器与认证设置后重试。')))
        form.poll()
        assert form.stage=='details' and has_class(g.gtk_widget_get_style_context(form.note),b'signin-error')
        self.capture('sign-in-error')
        form.events.put((form.generation,'success',(None,'')))
        form.poll()
        assert form.stage=='success' and not has_class(g.gtk_widget_get_style_context(form.note),b'signin-error')
        self.capture('sign-in-success')

    # ==========================================
    # Function: Check the GTK file, folder, export and Google client configuration choosers.
    # Method: Run each production picker against a temporary home and respond Cancel from its nested loop.
    # ==========================================
    def choosers(self):
        from maildesk.desktop_signin import SignInWizard
        from maildesk.i18n import text as tr
        app,g = self.app,self.app.g
        folder = Path(os.environ['HOME'])
        (folder/'Documents').mkdir(exist_ok=True)
        (folder/'notes.txt').write_text('Review',encoding='utf-8')
        self.chooser('open-file',lambda:g.choose(app.window,tr('打开图片或文档')))
        self.chooser('save-file',lambda:g.choose(app.window,tr('保存附件'),'notes.pdf'))
        self.chooser('select-folder',lambda:g.choose_folder(app.window,tr('选择储存位置'),folder))

        # ==========================================
        # Function: Exercise the provider-specific picker with no authorization attempt.
        # Method: Cancel before any JSON document is parsed or assigned to the wizard.
        # ==========================================
        def google(form):
            form.choose_provider('gmail')
            self.chooser('import-google',form.import_google)
            assert not form.value('client_id')

        self.dialog('sign-in-import',lambda:SignInWizard(app).run(),google)

    # ==========================================
    # Function: Check the Linux GTK print dialog without sending any print job.
    # Method: Restrict the disposable process to the file backend, then cancel a synthetic preview.
    # ==========================================
    def printing(self):
        from maildesk.desktop_print import print_message
        from maildesk.desktop_general import bind,P,S,I
        app,g = self.app,self.app.g
        settings=g.gtk_widget_get_settings(app.window)
        set_string=C.CFUNCTYPE(None,P,S,S,P)(C.cast(g.libs['object'].g_object_set,P).value)
        set_string(settings,b'gtk-print-backends',b'file',None)
        dialog_type=bind(app,'gtk','gtk_print_unix_dialog_get_type',C.c_size_t)()
        errors=[]
        before=self.mapped()

        # ==========================================
        # Function: Inspect the sheet once GTK has loaded file printing options.
        # Method: Resolve the new print window by type and guarantee a negative response.
        # ==========================================
        def cancel(unused):
            windows=[w for w in self.mapped()-before if g.g_type_check_instance_is_a(w,dialog_type)]
            if not windows:return 1
            try:
                window=windows[0]
                self.capture('print',window,.17)
                notebook_type=bind(app,'gtk','gtk_notebook_get_type',C.c_size_t)()
                container_type=bind(app,'gtk','gtk_container_get_type',C.c_size_t)()
                pending=[window]
                while pending:
                    node=pending.pop()
                    if g.g_type_check_instance_is_a(node,notebook_type):
                        bind(app,'gtk','gtk_notebook_set_current_page',None,P,I)(node,1)
                        self.capture('print-page',window,.24)
                        break
                    if g.g_type_check_instance_is_a(node,container_type):
                        head=cursor=g.gtk_container_get_children(node)
                        while cursor:
                            pending.append(cursor.contents.data)
                            cursor=cursor.contents.next
                        g.g_list_free(head)
                assert 'print-page' in self.checks
            except Exception as error:errors.append(error)
            finally:g.gtk_dialog_response(windows[0],-6)
            return 0

        callback = C.CFUNCTYPE(C.c_int,P)(cancel)
        source=g.g_timeout_add(300,C.cast(callback,P),None)
        try:
            print_message(app,{'subject':'Project review','sender':'studio@example.invalid',
                               'parsed':{'recipients':'demo@example.invalid'},'body':'Meeting notes'})
        finally:
            if not errors and 'print' not in self.checks:g.g_source_remove(source)
        if errors:raise errors[0]
        assert 'print' in self.checks

    # ==========================================
    # Function: Capture one GtkFileChooserNative using GTK's own Linux fallback.
    # Method: Identify the dialog by type and keep signal ownership with the real chooser.
    # ==========================================
    def chooser(self,name,action):
        from maildesk.desktop_general import bind,P
        app,g = self.app,self.app.g
        dialog_type = bind(app,'gtk','gtk_file_chooser_dialog_get_type',C.c_size_t)()
        original = g.gtk_native_dialog_run
        before = self.mapped()
        errors = []

        # ==========================================
        # Function: Close a native file window after capturing its initialized view.
        # Method: Leave unowned windows untouched and unwind even when a host uses a portal.
        # ==========================================
        def cancel(native):
            from maildesk.desktop_notifications import WorkArea
            windows = [w for w in self.mapped()-before if g.g_type_check_instance_is_a(w,dialog_type)]
            try:
                assert len(windows)==1,(name,'GTK file chooser is not available')
                self.capture(name,windows[0],.16)
                display = bind(app,'gdk','gdk_display_get_default',P)()
                monitor = bind(app,'gdk','gdk_display_get_monitor_at_window',P,P,P)(
                    display,g.gtk_widget_get_window(windows[0]))
                if monitor:
                    area = WorkArea()
                    bind(app,'gdk','gdk_monitor_get_workarea',None,P,C.POINTER(WorkArea))(monitor,C.byref(area))
                    width,height = self.metrics[name]['size']
                    assert width<=area.width and height<=area.height,(name,width,height,area.width,area.height)
            except Exception as error:
                errors.append(error)
            finally:
                if windows:g.gtk_dialog_response(windows[0],-6)
                else:bind(app,'gtk','gtk_native_dialog_hide',None,P)(native)
            return 0

        # ==========================================
        # Function: Schedule a cancellation on the GTK loop for this picker only.
        # Method: Give every file selection the same disposable working directory.
        # ==========================================
        def run(native):
            g.gtk_file_chooser_set_current_folder(native,os.fsencode(os.environ['HOME']))
            callback = C.CFUNCTYPE(C.c_int,P)(cancel)
            source=g.g_timeout_add(350,C.cast(callback,P),native)
            try:return original(native)
            finally:
                if not errors and name not in self.checks:g.g_source_remove(source)

        with patch.object(g,'gtk_native_dialog_run',run):
            assert action() is None
        if errors:raise errors[0]
        assert name in self.checks

    # ==========================================
    # Function: Review the conversation toolbar, reader menus and confirmation dialogs.
    # Method: Use a disposable message with synthetic unsubscribe and attachment metadata, then cancel every action.
    # ==========================================
    def reader(self):
        from maildesk.reply_options import reply_attachments
        app = self.app
        app.read(self.ids[0])
        self.settle(.2,lambda:not app.pending_read_identity and app.current)
        self.capture('reader')
        self.menu('reader-actions',app.widget('more_actions'),inspect=self.reader_classification)
        card = next(iter(app.conversation_cards.values()))
        self.menu('mail-details',card['details_button'])
        app.reply_message(self.ids[0])
        assert app.composer.inline
        self.capture('reply-inline',delay=.25)
        app.composer.toggle_surface()
        self.capture('reply-expanded',delay=.24)
        app.composer.close()
        app.composer = None
        self.settle(.12)
        for name,action in [('move',app.move_dialog),('copy',lambda:app.move_dialog(True)),
                            ('snooze',lambda:app.date_action('snoozed_until')),
                            ('remind',lambda:app.date_action('remind_at')),
                            ('labels',app.labels_dialog),('sender-policy',app.sender_dialog),
                            ('delete',app.delete_dialog)]:
            self.dialog(name,action)
        app.current['parsed']['headers']['list-unsubscribe'] = '<mailto:leave@example.invalid>'
        self.dialog('unsubscribe',app.unsubscribe)
        app.service.store.set_preference('reply_attachments','ask')
        self.dialog('reply-attachment',lambda:reply_attachments(app,{'parsed':{'attachments':[{}]}}))
        store = app.service.store
        store.set_preference('thread_new_window',True)
        store.set_preference('layout_mode','fullScreen')
        app.ensure_thread_window()
        self.capture('reader-window',app.thread_window,.25)
        app.close_thread_window()
        store.set_preference('thread_new_window',False)
        store.set_preference('layout_mode','splitView')
        app.close_mail()

    # ==========================================
    # Function: Verify the current attachment cards plus the retained footer popovers.
    # Method: Ingest a synthetic MIME message and exercise the two dormant builder links programmatically.
    # ==========================================
    def attachments(self):
        from email.message import EmailMessage
        app,g = self.app,self.app.g
        mail = EmailMessage()
        mail['From'] = 'Studio <studio@example.invalid>'
        mail['To'] = 'demo@example.com'
        mail['Subject'] = 'Project notes'
        mail['Message-ID'] = '<preview-ui@example.invalid>'
        mail.set_content('Meeting notes and next steps')
        mail.add_attachment(b'Notes',maintype='text',subtype='plain',filename='notes.txt')
        mail.add_attachment(b'1,2,3',maintype='text',subtype='csv',filename='measurements.csv')
        identity = app.service.store.ingest('demo','INBOX','readme','review',mail.as_bytes())
        app.read(identity)
        self.settle(.24,lambda:not app.pending_read_identity and app.current and app.current['id']==identity)
        assert len(app.current['parsed']['attachments'])==2
        self.capture('attachments')
        app.dynamic_button('thread','Studio · Project notes',lambda:None)
        g.gtk_widget_show(app.widget('mail_footer'))
        g.gtk_widget_show(app.widget('thread_toggle'))
        self.settle(.1)
        self.menu('attachment-menu',app.widget('attachments_toggle'))
        self.menu('thread-menu',app.widget('thread_toggle'))
        app.close_mail()

    # ==========================================
    # Function: Inspect the reader's classification expander and nested category dropdown.
    # Method: Expose the real combo proxy and restore the collapsed menu after capture.
    # ==========================================
    def reader_classification(self,state):
        app,g = self.app,self.app.g
        expander = g.gtk_widget_get_parent(g.gtk_widget_get_parent(app.widget('reason')))
        g.gtk_expander_set_expanded(expander,1)
        self.capture('reader-classification',delay=.24)
        self.menu('reader-category',app.category_choice.button)
        g.gtk_expander_set_expanded(expander,0)

    # ==========================================
    # Function: Inspect the composer, secondary recipients, format controls and discard prompt.
    # Method: Operate only on a new demo composition and close without adding a send job.
    # ==========================================
    def composer(self):
        app = self.app
        app.open_composer()
        editor = app.composer
        self.capture('compose')
        assert editor.value('body')=='' and app.g.gtk_widget_get_visible(editor.body_hint)
        signal=C.CFUNCTYPE(None,C.c_void_p,C.c_char_p,C.c_char_p)(C.cast(app.g.libs['object'].g_signal_emit_by_name,C.c_void_p).value)
        signal(editor.fields['body'][0],b'preedit-changed',b'ni')
        assert not app.g.gtk_widget_get_visible(editor.body_hint)
        signal(editor.fields['body'][0],b'preedit-changed',b'')
        assert app.g.gtk_widget_get_visible(editor.body_hint)
        editor.value('body','Project notes')
        assert not app.g.gtk_widget_get_visible(editor.body_hint)
        editor.reveal_recipients()
        self.capture('compose-copy')
        editor.value('body','')
        assert app.g.gtk_widget_get_visible(editor.body_hint)
        self.menu('compose-format',editor.format_button)
        self.menu('compose-more',editor.more_button)
        self.menu('compose-account',editor.account_button)
        picker = editor.recipient_pickers[0]
        self.menu('recipients',picker.button,inspect=lambda unused:self.aliases(picker))
        editor.attachments = [{'name':'notes.txt','base64':'YWJj'}]
        editor.refresh_chips()
        self.dialog('compose-remove',editor.remove_attachment)
        template = app.service.store.save_template('Review','Review','{{project}}')
        self.dialog('compose-templates',editor.template_dialog,lambda form:form.value('template',template),
                    response=1,follow='template-variables')
        editor.value('subject','Draft')
        self.dialog('compose-discard',editor.discard)
        editor.detach_surface()
        self.capture('compose-window',editor.surface_window,.22)
        self.menu('compose-window-more',editor.more_button)
        editor.close()
        app.composer = None
        app.service.store.set_preference('composer_new_window',True)
        app.open_composer()
        editor = app.composer
        assert not editor.embedded
        self.capture('compose-separate',editor.window,.3)
        self.menu('compose-separate-format',editor.format_button)
        editor.close()
        app.composer = None
        app.service.store.set_preference('composer_new_window',False)

    # ==========================================
    # Function: Verify a second-level address chooser beside a real recipient row.
    # Method: Provide two synthetic mailboxes without modifying the stored address book.
    # ==========================================
    def aliases(self,picker):
        self.settle(.1,lambda:bool(picker.row_buttons))
        picker.show_aliases(next(iter(picker.row_buttons.values())),
                            {'name':'Studio','addresses':['one@example.invalid','two@example.invalid']})
        self.capture('recipient-aliases')
        self.app.g.gtk_popover_popdown(picker.alias_popup)

    # ==========================================
    # Function: Check the contact conversation layout, account chooser and file sidebar.
    # Method: Use real ingested messages and a small in-memory UTF-8 document.
    # ==========================================
    def conversations(self):
        app = self.app
        app.service.store.set_preference('active_inbox_view','conversations')
        app.set_view('inbox')
        self.settle(.2,self.list_ready)
        item = next(item for item in app.items if item.get('contact_address'))
        app.read_chat(item['key'])
        self.settle(.3,lambda:not app.chat_loading and app.chat_composer)
        self.capture('chat')
        self.menu('chat-account',app.chat_composer.account_choice.button)
        app.g.gtk_widget_grab_focus(app.chat_composer.body)
        app.chat_composer.expand()
        self.capture('chat-expanded',delay=.28)
        self.chat_hint()
        app.leave_chat()
        app.service.store.set_preference('active_inbox_view','focused')
        app.set_view('inbox')
        self.settle(.2,self.list_ready)
        before = app.g.gtk_widget_get_allocated_width(app.window)
        app.show_document('notes.txt',b'Project notes\nReview the brief.\n')
        receipt = app.workspace_geometry.preview_growth
        self.settle(.2,lambda:not receipt or receipt['settled'])
        self.capture('file-sidebar',delay=.2)
        assert app.g.gtk_widget_get_allocated_width(app.widget('document_host'))>=270
        app.close_document()
        self.settle(.15,lambda:abs(app.g.gtk_widget_get_allocated_width(app.window)-before)<=2)

    # ==========================================
    # Function: Check attachment reminders inside the contact reply bubble without contacting a provider.
    # Method: Exercise a synthetic permitted route, retaining the service's immutable demo send prohibition.
    # ==========================================
    def chat_hint(self):
        from maildesk.config import Account
        from types import SimpleNamespace
        app,g = self.app,self.app.g
        editor = app.chat_composer
        account = Account('fixture','user@example.invalid','imap.example.invalid','smtp.example.invalid')
        previous = editor.payload()
        g.gtk_combo_box_text_append(editor.account,account.id.encode(),account.email.encode())
        with patch.dict(app.service.accounts,{account.id:account}),patch.dict(editor.route,safe=True):
            g.gtk_combo_box_set_active_id(editor.account,account.id.encode())
            g.text(editor.body,'Please see attached.' if self.lang=='en' else '请查收附件。',view=True)
            self.settle(.14,lambda:not editor.busy and not editor.animation_source)
            editor.send_armed=True
            with patch.object(app,'profile',SimpleNamespace(demo=False)):
                editor.send()
            assert g.gtk_widget_get_visible(editor.attachment_hint.row) and not editor.busy
            self.capture('chat-missing-attachment')
            g.text(editor.body,previous['body'],view=True)
            assert not g.gtk_widget_get_visible(editor.attachment_hint.row)
            g.gtk_combo_box_set_active_id(editor.account,previous['account'].encode())

    # ==========================================
    # Function: Prepare consistent demo data, then check every requested view at the selected size.
    # Method: Reuse the localization fixture and record real host geometry without connecting to mail servers.
    # ==========================================
    def tick(self,*unused):
        app,g = self.app,self.app.g
        if not app.service:
            return 1
        try:
            self.overflow = []
            self.iterate = g.libs['glib'].g_main_context_iteration
            self.iterate.restype,self.iterate.argtypes = C.c_int,[C.c_void_p,C.c_int]
            self.seed()
            store = app.service.store
            for key,value in (('theme',args.theme),('interface_language',self.lang),('notifications','off'),
                              ('close_to_tray',False),('mark_read_on_open',False),('motion','off'),
                              ('ui_font_size',args.font_size),('active_inbox_view','focused')):
                store.set_preference(key,value)
            app.apply_appearance()
            if args.size:
                resize = g.libs['gtk'].gtk_window_resize
                resize.restype,resize.argtypes = None,[C.c_void_p,C.c_int,C.c_int]
                resize(app.window,*map(int,args.size.split('x')))
            app.set_view('inbox')
            self.settle(.3,lambda:self.list_ready() and app.activity.data and not app.activity.pending)
            for group in args.groups:
                getattr(self,group)()
            assert not g.surfaces.opened, g.surfaces.opened
            assert not self.overflow, self.overflow
            self.complete = True
        except Exception as error:
            traceback.print_exc()
            self.error = repr(error)
        finally:
            app.on_delete(force=True)
        return 0


# ==========================================
# Function: Represent the public leading fields of a GdkEventKey in a GTK test.
# Method: Preserve native pointer alignment and let GDK own the complete event allocation.
# ==========================================
class KeyPress(C.Structure):
    _fields_ = [('kind',C.c_int),('window',C.c_void_p),('send_event',C.c_int8),
                ('time',C.c_uint32),('state',C.c_uint),('keyval',C.c_uint),('length',C.c_int),
                ('string',C.c_char_p),('hardware_keycode',C.c_uint16)]


if __name__=='__main__':
    groups = ['workspace','quick_actions','editors','appearance','scheduling','accounts','completion','reader','composer',
              'conversations','attachments','utility']
    if sys.platform.startswith('linux'):
        os.environ['GTK_USE_PORTAL'] = '0'
        os.environ['GSETTINGS_BACKEND'] = 'memory'
        groups.extend(['choosers','printing'])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    parser.add_argument('--language',choices=['en','zh_CN'],default='zh_CN')
    parser.add_argument('--theme',choices=['dark','light'],default='dark')
    parser.add_argument('--groups',nargs='+',choices=groups,default=groups)
    parser.add_argument('--size',help='Requested GTK window size, e.g. 1024x720')
    parser.add_argument('--font-size',type=int,default=14)
    args = parser.parse_args()
    os.environ['TELEMAIL_LANGUAGE'] = args.language
    sys.argv = [sys.argv[0],'--output',args.output]
    raise SystemExit(main(SurfaceScenario))
