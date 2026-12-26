"""Bounded acceptance scenario for isolated native GTK demo windows."""
import json
import ctypes as C
from pathlib import Path
import sys
import time
import traceback

# ==========================================
# Function: Exercise actual GTK activation and selection signals.
# Method: Advance a timed scenario through the native application event loop.
# ==========================================
class NativeSmoke:
    # ==========================================
    # Function: Initialize isolated acceptance state.
    # Method: Set a deadline and record completed assertions only.
    # ==========================================
    def __init__(self, app):
        self.app, self.step, self.done = app, 0, False
        self.deadline, self.checks = time.monotonic() + 85, []
        self.scenario = self.run()

    # ==========================================
    # Function: Drive the current native demo one ready action at a time.
    # Method: Resume the scenario from the regular GTK tick and bound every outstanding wait.
    # ==========================================
    def tick(self):
        if self.done:
            return
        try:
            if time.monotonic() > self.deadline:
                raise TimeoutError('Timed out waiting for the desktop')
            next(self.scenario)
        except StopIteration:
            self.finish(True)
        except Exception as error:
            frame = traceback.extract_tb(error.__traceback__)[-1]
            self.finish(False, f'{self.step} ({Path(frame.filename).name} line {frame.lineno}) - '
                               f'{type(error).__name__} {error}')

    # ==========================================
    # Function: Wait for the correct list and its actual GTK rows before selecting a message.
    # Method: Observe both the latest-only worker and the incremental idle renderer.
    # ==========================================
    def wait_list(self, label, count=None):
        self.step = label
        app = self.app
        yield
        while True:
            channel = app.local_loader.channels.get('list', {})
            if (not channel.get('running') and not channel.get('wanted')
                    and not getattr(app, 'list_renderer', None) and not app.rendering
                    and getattr(app, 'rendered_mail_context', None) == app.mail_list_context()):
                break
            yield
        if count is not None:
            assert app.total == len(app.items) == count, (app.total, len(app.items), count)

    # ==========================================
    # Function: Select a live native row and wait for the matching reader.
    # Method: Use stable IDs across row reuse and let normal local completions reach GTK.
    # ==========================================
    def select_first(self):
        app, g = self.app, self.app.g
        row = g.gtk_list_box_get_row_at_index(app.widget('messages'), 0)
        assert row and row in app.rows, 'No native row'
        identity = app.rows[row]
        g.gtk_list_box_select_row(app.widget('messages'), row)
        yield
        while (app.pending_read_identity or app.reader_fade or app.selected != identity
               or not app.current or app.current['id'] != identity.removeprefix('job:')):
            yield

    # ==========================================
    # Function: Exercise reading, classification, draft persistence and editing.
    # Method: Use the classic view of the eight synthetic messages and actual application controls.
    # ==========================================
    def run(self):
        app, g = self.app, self.app.g
        store = app.service.store
        for key, value in (('active_inbox_view', 'classic'), ('close_to_tray', False), ('mark_read_on_open', False)):
            store.set_preference(key, value)
        app.set_view('inbox')
        yield from self.wait_list('Initial inbox', 8)
        assert app.profile.demo and app.service.demo
        assert 'maildesk.web' not in sys.modules
        if 'http.server' in sys.modules:
            import gc
            server = sys.modules['http.server'].HTTPServer
            assert not any(isinstance(item, server) and item.fileno() >= 0 for item in gc.get_objects())
        assert g.gtk_widget_get_allocated_width(app.window) > 900
        self.checks += ['linux-native-window', 'no-browser-or-http', 'inbox-8']
        yield from self.select_first()
        assert '研究讨论' in app.current['subject']
        header = g.gtk_list_box_row_get_header(g.gtk_list_box_get_row_at_index(app.widget('messages'), 0))
        assert header and g.gtk_widget_get_allocated_height(header) > 0, 'Missing group header'
        self.checks.append('native-persistent-group-headers')
        assert len(store.thread(app.selected)) == 2
        assert '你好' in g.text(app.widget('body'), view=True)
        if app.options.screenshot:
            g.screenshot(app.window, app.options.screenshot)
            self.checks.append('native-window-screenshot')
        self.checks += ['native-reader', 'reference-thread']
        g.gtk_combo_box_set_active_id(app.widget('category_filter'), b'newsletter')
        yield from self.wait_list('Newsletter filter', 2)
        g.gtk_combo_box_set_active_id(app.widget('category_filter'), b'all')
        g.text(app.widget('search'), '登录提醒')
        yield from self.wait_list('Search', 1)
        yield from self.select_first()
        g.gtk_combo_box_set_active_id(app.widget('message_category'), b'personal')
        g.gtk_toggle_button_set_active(app.widget('learn'), 1)
        g.gtk_button_clicked(app.widget('apply_category'))
        self.checks += ['native-category-filter', 'native-search']
        self.step = 'Sender override'
        while not app.current or app.current.get('category') != 'personal':
            yield
        assert store.sender_rules('demo')['no-reply@security.example.com'] == 'personal'
        g.text(app.widget('search'), '')
        yield from self.wait_list('Compose', 8)
        g.gtk_button_clicked(app.widget('compose'))
        assert app.composer
        app.composer.value('to', 'test@example.invalid')
        app.composer.value('subject', '原生窗口验证草稿')
        body = '在 GTK 原生撰写窗口保存，不向外发送。'
        app.composer.value('body', body)
        identity = app.composer.identity
        g.gtk_button_clicked(app.composer.save_button)
        self.checks += ['native-sender-correction', 'native-composer']
        while app.composer is not None:
            yield
        assert store.job(identity)['state'] == 'draft'
        g.gtk_button_clicked(app.widget('nav_drafts'))
        yield from self.wait_list('Saved drafts', 1)
        yield from self.select_first()
        g.gtk_button_clicked(app.widget('edit_draft'))
        assert app.composer.value('body') == body
        app.composer.on_delete()
        self.checks += ['native-draft-save', 'native-draft-edit', 'demo-no-send']
        yield from self.folders()
        yield from self.preferences()

    # ==========================================
    # Function: Verify real folder dialogs, durable labels, deadlines and bulk archive.
    # Method: Wait for each committed move and scoped mailbox before using its new widgets.
    # ==========================================
    def folders(self):
        from datetime import datetime
        app, g = self.app, self.app.g
        store = app.service.store
        source, target = '工作/界面验收', '工作/验收完成'
        self.step = 'Create folder'
        self.dialog('folders_manage', {'account':'demo', 'operation':'create', 'path':source})
        while ('demo', source) not in app.folder_buttons:
            yield
        app.set_view('inbox')
        yield from self.wait_list('Move source', 8)
        yield from self.select_first()
        subject = app.current['subject']
        self.dialog('move', {'folder':source})
        self.checks.append('native-create-folder-dialog')
        while store.list_messages(folder=source, account='demo')['total'] != 1:
            yield
        yield from self.wait_list('Mailbox after move')
        g.gtk_button_clicked(app.folder_buttons[('demo', source)])
        yield from self.wait_list('New folder contents', 1)
        yield from self.select_first()
        assert app.current['subject'] == subject
        self.dialog('folders_manage', {'account':'demo', 'folder':source, 'path':source,
                                       'operation':'rename', 'target':target})
        self.checks += ['native-move-dialog', 'native-folder-tree-open']
        while ('demo', target) not in app.folder_buttons:
            yield
        g.gtk_button_clicked(app.folder_buttons[('demo', target)])
        yield from self.wait_list('Renamed folder', 1)
        yield from self.select_first()
        assert app.current['subject'] == subject
        identity = app.selected
        self.dialog('labels', {'labels':'验收, 研究'})
        self.checks.append('native-rename-preserves-mail')
        self.step = 'Labels and smart folder'
        while '验收' not in store.get(identity)['labels']:
            yield
        self.dialog('smart_add', {'name':'验收智能文件夹', 'query':'label:验收', 'account':''})
        item = next(r for r in store.smart_folders() if r['name'] == '验收智能文件夹')
        app.open_smart(item)
        yield from self.wait_list('Smart folder results', 1)
        yield from self.select_first()
        when = datetime.fromtimestamp(time.time() + 3600).isoformat(timespec='minutes')
        self.dialog('snooze', {'when':when})
        self.checks += ['native-label-dialog', 'native-smart-folder-query']
        while store.list_messages(view='snoozed')['total'] != 1:
            yield
        app.set_view('snoozed')
        yield from self.wait_list('Snoozed mail', 1)
        yield from self.select_first()
        assert app.current['snoozed_until'] > time.time()
        self.dialog('reminder', {'when':when})
        self.checks.append('native-snooze-dialog')
        while store.list_messages(view='reminders')['total'] != 1:
            yield
        app.set_view('inbox')
        yield from self.wait_list('Bulk archive', 7)
        yield from self.select_first()
        g.gtk_button_clicked(app.widget('selection'))
        for index in (0, 1):
            g.gtk_list_box_select_row(app.widget('messages'), g.gtk_list_box_get_row_at_index(app.widget('messages'), index))
        assert len(app.selected_ids()) == 2
        g.gtk_button_clicked(app.widget('bulk_done'))
        while store.list_messages(view='done')['total'] != 2:
            yield
        if app.multi:
            app.toggle_selection()
        app.set_view('done')
        yield from self.wait_list('Archived messages', 2)
        yield from self.select_first()
        self.checks += ['native-reminder-dialog', 'native-bulk-selection-and-done']

    # ==========================================
    # Function: Exercise printing, settings, contact edits, rich draft saves and attachment previews.
    # Method: Use the current contacts page and file workspace with synthetic local records.
    # ==========================================
    def preferences(self):
        from .address_book import sender_detail
        from .desktop_print import print_message
        from .desktop_settings import signature_for
        app, g = self.app, self.app.g
        store = app.service.store
        self.step = 'PDF print'
        output = app.profile.data / 'native-print.pdf'
        print_message(app, app.current, output)
        assert output.read_bytes().startswith(b'%PDF-') and output.stat().st_size > 1000
        self.step = 'Appearance and signature'
        self.dialog('preferences', {'theme':'dark', 'motion':'off', 'signature':'TeleMail 验收签名'})
        yield from self.wait_list('Appearance')
        assert not app.motion and signature_for(store, 'demo') == 'TeleMail 验收签名'
        self.checks += ['native-pdf-print', 'native-preferences-dialog']
        if app.options.screenshot:
            path = app.options.screenshot
            g.screenshot(app.window, path.with_name(path.stem + '-dark.png'))

        # ==========================================
        # Function: Submit a synthetic contact through the integrated address book.
        # Method: Open the current editor and populate its real GTK entries before saving.
        # ==========================================
        def edit_contact(form):
            page = form.contacts_page
            g.gtk_button_clicked(page.new_button)
            g.text(page.name, '测试联系人')
            g.text(page.addresses, 'contact@example.invalid', view=True)
            page.save()

        self.step = 'Contacts'
        self.dialog('contacts', {}, response=-6, prepare=edit_contact)
        while sender_detail(store, 'contact@example.invalid')['name'] != '测试联系人':
            yield
        self.checks += ['native-dark-theme', 'native-reduced-motion', 'native-address-book']
        self.step = 'Rich text draft'
        app.open_composer()
        app.composer.value('to', 'test@example.invalid')
        app.composer.value('subject', '富文本草稿')
        app.composer.value('body', '富文本正文')
        rich = app.composer.rich
        rich.gtk.gtk_text_buffer_apply_tag(rich.buffer, rich.tags['bold'], rich.iterator(0), rich.iterator(3))
        identity = app.composer.identity
        g.gtk_button_clicked(app.composer.save_button)
        while app.composer is not None:
            yield
        draft = store.job(identity)['draft']
        assert '<strong>' in draft['html'] and draft['body'] == '富文本正文'
        self.checks += ['native-rich-text-save', 'native-signature-preference']
        store.set_preference('theme', 'light')
        store.set_preference('motion', 'on')
        app.apply_appearance()
        app.set_view('inbox')
        yield from self.wait_list('Close and autosave')
        app.open_composer()
        app.composer.value('to', 'autosave@example.invalid')
        app.composer.value('subject', '自动保存验证')
        app.composer.value('body', '关闭前保存')
        identity = app.composer.identity
        app.composer.on_delete()
        assert store.job(identity)['draft']['body'] == '关闭前保存'
        self.checks.append('native-close-autosaves-draft')
        self.step = 'Attachment preview'
        mail = store.list_messages(view='all', search='has:attachment')['items'][0]
        app.read(mail['id'])
        while app.pending_read_identity or app.selected != mail['id']:
            yield
        attachment = app.current['parsed']['attachments'][0]
        app.preview_attachment(app.selected, attachment)
        while app.document and not g.gtk_widget_get_mapped(app.document.root):
            yield
        assert app.document and '项目笔记' in app.document.panel.text_source
        text = app.document.engine
        assert g.text(text.widget, view=True) == app.document.panel.text_source
        g.gtk_button_clicked(app.document.panel.zoom_in_button)
        assert text.zoom > 1 and g.text(text.widget, view=True) == app.document.panel.text_source
        app.document.close_tab(app.document.active_key)
        assert app.document is None
        self.checks.append('native-attachment-preview')

    # ==========================================
    # Function: Drive a genuine modal GTK form using its actual response button path.
    # Method: Schedule a separate GLib callback before entering the nested native dialog loop.
    # ==========================================
    def dialog(self,button,values,response=1,prepare=None):
        app=self.app
        self.dialog_error=None
        # ==========================================
        # Function: Fill the newly created form and emit an actual native response.
        # Method: Wait for the public test-only form reference, then let the normal handler persist it.
        # ==========================================
        def fill(unused):
            self.dialog_fired=True
            form=getattr(app,"settings_form",None) or app.testing_form
            try:
                for key,value in values.items():form.value(key,value)
                if prepare:prepare(form)
                app.g.gtk_dialog_response(form.window,response)
            except Exception as error:
                self.dialog_error=error;app.g.gtk_dialog_response(form.window,-6)
            return 0
        self.dialog_callback=C.CFUNCTYPE(C.c_int,C.c_void_p)(fill)
        self.dialog_fired=False
        timer=app.g.g_timeout_add(80,C.cast(self.dialog_callback,C.c_void_p),None)
        if callable(button):button()
        else:app.g.gtk_button_clicked(app.widget(button))
        if not self.dialog_fired:
            app.g.g_source_remove(timer)
            raise RuntimeError(f"No dialog appeared for {button}")
        if self.dialog_error:raise self.dialog_error

    # ==========================================
    # Function: Save structured evidence and close only the test application.
    # Method: Return explicit success/failure through JSON and process exit status.
    # ==========================================
    def finish(self, ok, error=''):
        self.done = True
        report = {'ok':ok,'platform':sys.platform,'ui':'GTK 3 native widgets','checks':self.checks,'error':error}
        if self.app.options.report:
            path = Path(self.app.options.report)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False), flush=True)
        self.app.exit_code = 0 if ok else 1
        self.app.on_delete()
