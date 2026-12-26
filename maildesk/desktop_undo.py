"""Non-modal action receipts and independent delivery countdowns for the desktop."""
import math
import time

from .i18n import text as _tr
from .reversible import record, restore
from .ui_actions import icon_action


# ==========================================
# Function: Present a short-lived inverse without changing the mailbox allocation.
# Method: Keep separate reusable rows for the last mail action and outstanding sends.
# ==========================================
class UndoBar:
    # ==========================================
    # Function: Create the hidden feedback controls once for the workspace.
    # Method: Use the application's existing notice stack and timer, with no additional main loop.
    # ==========================================
    def __init__(self, app):
        self.app, self.g = app, app.g
        self.host = app.widget('undo_host')
        self.changes = ()
        self.expires = 0
        self.deliveries = {}
        self.visible = None
        self.last_seconds = None
        self.action, self.summary, self.undo = self.row(_tr('撤销'), self.revert, self.dismiss,
                                                       lambda:self.expires)
        self.queue, self.message, self.cancel = self.row(_tr('撤销发送'), self.recall, self.hide_delivery,
                                                       lambda:(self.visible,self.deliveries.get(self.visible)))
        self.next = self.g.gtk_button_new_with_label(b'')
        self.g.gtk_widget_set_tooltip_text(self.next, _tr('切换到下一封排队邮件').encode())
        self.g.gtk_box_pack_start(self.queue, self.next, 0, 0, 0)
        self.g.gtk_box_reorder_child(self.queue, self.next, 0)
        self.g.connect(self.next, 'clicked', lambda *args:self.cycle())

    # ==========================================
    # Function: Build a compact, keyboard-accessible notice with a named action.
    # Method: Ellipsize arbitrary subjects and keep buttons independent of label length.
    # ==========================================
    def row(self, title, callback, close, target):
        g = self.g
        row = g.gtk_box_new(0, 8)
        g.gtk_widget_set_halign(row, 3)
        g.gtk_style_context_add_class(g.gtk_widget_get_style_context(row), b'undo-notice')
        g.gtk_box_pack_start(self.host, row, 0, 1, 0)
        label = g.gtk_label_new(b'')
        g.gtk_label_set_single_line_mode(label, 1)
        g.gtk_label_set_ellipsize(label, 3)
        g.gtk_label_set_max_width_chars(label, 28)
        g.gtk_box_pack_start(row, label, 1, 1, 0)
        action = g.gtk_button_new_with_label(title.encode())
        captured = None

        # ==========================================
        # Function: Identify which receipt the user actually pressed.
        # Method: Latch a small token before a deadline or incoming action can replace this row.
        # ==========================================
        def pressed(*args):
            nonlocal captured
            captured = target()

        # ==========================================
        # Function: Never transfer a half-completed click to a different queued message.
        # Method: Ignore a changed receipt, while allowing direct keyboard activation of the visible one.
        # ==========================================
        def activate(*args):
            nonlocal captured
            original, captured = captured, None
            if original is None or original==target():self.app.run_action(callback)

        g.connect(action,'pressed',pressed)
        g.connect(action,'clicked',activate)
        g.gtk_box_pack_start(row, action, 0, 0, 0)
        dismiss = icon_action(g, g.gtk_button_new(), _tr('关闭提示'), 'composer-close', 15)
        g.connect(dismiss, 'clicked', lambda *args:close())
        g.gtk_box_pack_start(row, dismiss, 0, 0, 0)
        g.gtk_widget_show_all(row)
        g.gtk_widget_hide(row)
        return row, label, action

    # ==========================================
    # Function: Offer an inverse only after the local transaction succeeded.
    # Method: Keep just the latest mail action and let the user's display duration control its lifetime.
    # ==========================================
    def offer(self, action, changes):
        if not changes:
            return
        from .workspace_geometry import bounded
        self.changes = changes
        self.expires = time.monotonic() + bounded(self.app.service.store.preference('toast_duration', 7), 7, 1, 60)
        first = changes[0].after if action!='review' else {}
        label = {'seen': _tr('已标为已读') if first.get('seen') else _tr('已标为未读'),
                 'priority': _tr('已设为优先') if first.get('priority') else _tr('已取消优先'),
                 'review': _tr('已核对发件记录'),
                 'reminder': _tr('已设置跟进提醒') if first.get('reminder') else _tr('已清除跟进提醒'),
                 'snoozed_until': _tr('已更新稍后处理时间'), 'aside': _tr('已更新暂存状态'),
                 'trash': _tr('已移至废纸篓'), 'inbox': _tr('已移回收件箱'),
                 'archive': _tr('已归档'), 'done': _tr('已归档') if first.get('archived') else _tr('已移回收件箱'),
                 'pinned': _tr('已置顶') if first.get('pinned') else _tr('已取消置顶')}.get(action, _tr('已移动邮件'))
        if len(changes)>1:
            label = _tr('{0} · {1} 封').format(label, len(changes))
        self.g.label(self.summary, label)
        self.g.gtk_widget_show(self.action)
        self.g.gtk_widget_show(self.host)

    # ==========================================
    # Function: Apply batch operations to a captured selection, including whole inbox groups.
    # Method: Submit the original service command once and surface its committed inverse if possible.
    # ==========================================
    def bulk(self, identities, action, value=None):
        app = self.app
        identities = tuple(dict.fromkeys(identities))
        operation = lambda:app.service.bulk_action(identities, action, value)

        # ==========================================
        # Function: Publish batch results on the GTK thread.
        # Method: Bound immediate per-row updates and let the normal projection handle large groups.
        # ==========================================
        def completed(outcome):
            done, changes = outcome
            if len(done)>100:app.refresh()
            else:app.mail_changed(done)
            if changes:self.offer(action, changes)
            else:app.message(_tr('已处理 {0} 封邮件').format(len(done)))

        if action in ('copy','delete'):
            # Provider operations must not delay a queued send cancellation on the local writer.
            app.background(lambda:(operation(),()),completed)
        else:
            app.local_loader.action(lambda:record(app.service.store, identities, action, operation), completed, app.show_error)

    # ==========================================
    # Function: Release a completed or expired undo record.
    # Method: Keep the send countdown visible independently of ordinary operations and status updates.
    # ==========================================
    def dismiss(self):
        self.changes = ()
        self.g.gtk_widget_hide(self.action)
        if not self.deliveries:self.g.gtk_widget_hide(self.host)

    # ==========================================
    # Function: Undo one exact action, including all modified messages of a selection.
    # Method: Consume the receipt once and let the normal local action lane serialize the inverse.
    # ==========================================
    def revert(self):
        changes = self.changes
        self.dismiss()
        if changes and time.monotonic()<self.expires:
            app = self.app
            from .today import Review
            if isinstance(changes[0], Review):
                app.local_loader.action(lambda:changes[0].apply(app.service.store,undo=True),
                    lambda unused:(app.today.refresh(),app.message(_tr('操作已撤销'))),app.show_error)
                return
            app.local_loader.action(lambda:restore(app.service, changes),
                lambda ids:(app.mail_changed(ids) if len(ids)<=100 else app.refresh(),app.today.refresh(),app.message(_tr('操作已撤销'))),
                app.show_error)

    # ==========================================
    # Function: Show the remaining grace period of a freshly enqueued mail.
    # Method: Store only the delivery generation plus a bounded caption. Scheduled sends stay in Outbox.
    # ==========================================
    def queued(self, job, caption, scheduled=False):
        if scheduled:
            self.app.message(_tr('已安排发送，可在发件箱更改或取消'))
        elif job['due']<=time.time():
            self.app.message(_tr('邮件已加入发送队列'))
        else:
            self.visible = job['id']
            title = ' '.join(caption[:120].split()) or _tr('无主题')
            self.deliveries[self.visible] = (job['message_id'], job['due'], title)
            self.draw_queue()

    # ==========================================
    # Function: Cycle simultaneous sends without creating a stack of floating banners.
    # Method: Select by stable draft identity and redraw the single countdown row.
    # ==========================================
    def cycle(self):
        ids = list(self.deliveries)
        if self.visible in ids:
            self.visible = ids[(ids.index(self.visible)+1)%len(ids)]
            self.draw_queue()

    # ==========================================
    # Function: Dismiss only the currently visible shortcut without altering any job.
    # Method: Hold the exact identity before a different queued message becomes visible.
    # ==========================================
    def hide_delivery(self):
        self.forget(self.visible)

    # ==========================================
    # Function: Retire one cancelled, rescheduled or expired delivery.
    # Method: Promote the most recent remaining item or remove the row entirely.
    # ==========================================
    def forget(self, identity):
        if self.deliveries.pop(identity, None) is None:return
        if self.visible == identity:self.visible = next(reversed(self.deliveries), None)
        self.draw_queue()

    # ==========================================
    # Function: Render one action tied to a real due time, independent of the ordinary toast duration.
    # Method: Put the time before the subject so clipping never obscures the deadline.
    # ==========================================
    def draw_queue(self):
        g = self.g
        if not self.deliveries:
            g.gtk_widget_hide(self.queue)
            if not self.changes:g.gtk_widget_hide(self.host)
            return
        _, due, title = self.deliveries[self.visible]
        self.last_seconds = math.ceil(due-time.time())
        g.label(self.message, _tr('{0} 秒后发送 · {1}').format(max(1,self.last_seconds), title))
        g.gtk_widget_set_tooltip_text(self.message, title.encode())
        g.gtk_widget_set_visible(self.next, len(self.deliveries)>1)
        if len(self.deliveries)>1:
            g.label(self.next, f'{list(self.deliveries).index(self.visible)+1}/{len(self.deliveries)}', button=True)
        g.gtk_widget_show(self.queue)
        g.gtk_widget_show(self.host)

    # ==========================================
    # Function: Expire user actions and delivery countdowns without polling the database.
    # Method: Use monotonic time for display lifetime and the queue's wall clock for scheduled delivery.
    # ==========================================
    def tick(self):
        if self.changes and time.monotonic()>=self.expires:self.dismiss()
        if not self.deliveries:return
        now = time.time()
        for identity, (_, due, _) in tuple(self.deliveries.items()):
            if due<=now:self.forget(identity)
        if self.visible and self.last_seconds != math.ceil(self.deliveries[self.visible][1]-now):
            self.draw_queue()

    # ==========================================
    # Function: Cancel only the selected unclaimed delivery, then resume its full draft.
    # Method: Match job ID, message ID and due time atomically. Preserve an existing composer.
    # ==========================================
    def recall(self):
        identity = self.visible
        if not identity:return
        message_id, due, _ = self.deliveries[identity]
        self.forget(identity)
        app = self.app
        store = app.service.store

        # ==========================================
        # Function: Return editable mail data only after cancellation succeeded.
        # Method: Read attachment payloads on the worker, never retain them in countdown state.
        # ==========================================
        def cancel():
            store.cancel(identity, delivery=(message_id,due))
            return store.job(identity)

        # ==========================================
        # Function: Reopen a cancelled send without displacing unrelated edits.
        # Method: Keep a restored draft in Drafts if another active editor holds the workspace.
        # ==========================================
        def resume(job):
            app.refresh()
            if job['state']!='draft':return
            if not app.composer or app.composer.closed:
                app.open_composer({**job['draft'],'account':job['account'],'id':identity})
            if app.composer and app.composer.identity==identity:
                app.composer.set_draft_state('saved',_tr('已撤销发送，草稿已恢复'))
            else:app.message(_tr('已撤销发送，邮件保存在草稿中'))

        app.local_loader.action(cancel, resume, app.show_error)
