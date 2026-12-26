"""Regression coverage for command search, file metadata, follow-ups and reversible actions."""
from datetime import datetime, timedelta
from email.message import EmailMessage
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from maildesk.attachment_hint import missing_attachment
from maildesk.command_palette import Command, ranked
from maildesk.config import Account
from maildesk.mail_mutations import acknowledge_move, flush_moves
from maildesk.navigation_index import backfill
from maildesk.reversible import record, restore
from maildesk.search import compile_search, with_filters
from maildesk.service import MailService
from maildesk.today import PAGE, complete, snapshot


# ==========================================
# Function: Test command ranking and draft hints independently of GTK and system fonts.
# Method: Use explicit localized actions, signatures, authored text and old correspondence.
# ==========================================
class PresentationTests(unittest.TestCase):
    # ==========================================
    # Function: Prefer a specific match and keep command search free of side effects.
    # Method: Rank exact matches, prefixes, multi-token aliases and recent choices with inert callbacks.
    # ==========================================
    def test_commands(self):
        rows = [Command('search','Search mail','',self.fail,'Ctrl F','搜索'),
                Command('file','Files','',self.fail,'','Attachments 附件'),
                Command('pdf','Search PDF attachments','',self.fail,'','文件')]
        self.assertEqual(ranked(rows,'files',['pdf'])[0].key,'file')
        self.assertEqual(ranked(rows,'搜索 ctrl f')[0].key,'search')
        self.assertEqual(ranked(rows,'pdf att')[0].key,'pdf')
        self.assertEqual(ranked(rows,'fls')[0].key,'file')
        self.assertEqual(ranked(rows,'',['file'])[0].key,'file')
        self.assertEqual(ranked(rows,'无匹配'),[])

    # ==========================================
    # Function: Recognize common English and Chinese file promises without prompting on quoted history.
    # Method: Vary attachment state, generated baselines, signature delimiters and negative phrases.
    # ==========================================
    def test_attachment_hint(self):
        for text in ('附件', '数据详见附件。','请查收附件中的目录','附件：本周总结','随信附上报表。',
                     'Please find the attached presentation.', 'I am attaching the PDF.', 'See the attachment.'):
            with self.subTest(text=text):
                self.assertTrue(missing_attachment(dict(body=text)))
                self.assertFalse(missing_attachment(dict(body=text,attachments=[{'name':'plan'}])))
        for text in ('No file is attached.', 'I have not attached it.', '未附上附件。', '这里没有附件。',
                     '你好\n> 详见附件','Thanks!\nOn Monday, Maya wrote:\nSee attached.',
                     '请确认\n-- \n附件：隐私条款','已收到\n----- 原始邮件 -----\n请查收附件。'):
            self.assertFalse(missing_attachment(dict(body=text)),text)
        self.assertFalse(missing_attachment(dict(body='Hi, see attached.',editor_baseline={'body':'see attached.'})))
        self.assertTrue(missing_attachment(dict(body='请查收附件\n-- \nName',editor_baseline={'body':'\n-- \nName'})))


# ==========================================
# Function: Exercise real SQLite migrations and provider journals without network calls.
# Method: Create synthetic multipart mail and a configured, non-routable test mailbox under a temporary directory.
# ==========================================
class MailActionTests(unittest.TestCase):
    # ==========================================
    # Function: Set up a new isolated account with reversible move targets.
    # Method: Keep the transport worker stopped and use the normal special folder lookup.
    # ==========================================
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.service = MailService(temp.name,[Account('one','me@example.invalid','imap.invalid','smtp.invalid')])
        self.addCleanup(self.service.close)
        self.store = self.service.store
        self.store.save_folders('one',[dict(name=key,special=key.lower()) for key in ('INBOX','Archive','Trash','Spam')])
        self.counter = 0

    # ==========================================
    # Function: Insert an independent message at a specific timestamp with optional named attachments.
    # Method: Use the real MIME parser and transactional display projection.
    # ==========================================
    def mail(self, files=(), account='one', at=None, sender='Maya Lin <maya@example.invalid>'):
        self.counter += 1
        message = EmailMessage()
        message['Message-ID'] = '<test-'+str(self.counter)+'@example.invalid>'
        message['From'] = sender
        message['To'] = 'Test User <me@example.invalid>'
        message['Subject'] = 'Project update'
        message.set_content('A short note.')
        for name in files:
            message.add_attachment(b'example',maintype='application',subtype='octet-stream',filename=name)
        key = self.store.ingest(account,'INBOX','100',str(self.counter),message.as_bytes())
        if at is not None:
            with self.store.db() as db:db.execute('UPDATE messages SET timestamp=? WHERE id=?',(at,key))
        return key

    # ==========================================
    # Function: Run a visual or saved search in the same scope as the mail workspace.
    # Method: Assert counts and page membership agree with the filtered query.
    # ==========================================
    def search(self, query):
        result = self.store.list_messages('all',search=query)
        self.assertEqual(result['total'],len(result['items']))
        return result['items']

    # ==========================================
    # Function: Match all attachment conditions on the same part, including quoted wildcard characters.
    # Method: Cross-check the visual form, persisted grammar, negations and ordinary filename search.
    # ==========================================
    def test_files(self):
        name = "Q4 Lin's 50%_汇总.PDF"
        key = self.mail([name,'notes.png','notes.csv'])
        self.mail(['notes.pdf','Q4 local.png'])
        self.mail()
        query = with_filters('subject:Project',['type:pdf','days:7','is:unread'],
                             {'file':name,'from':'Maya Lin','to':'me@example.invalid'})
        self.store.save_smart_folder('Review',query)
        with patch.object(self.store,'raw_message',side_effect=AssertionError('unexpected MIME load')):
            one, = self.search(self.store.smart_folders()[0]['query'])
            self.assertEqual(one['id'],key)
            self.assertEqual([p['name'] for p in one['matching_files']],[name])
            self.assertEqual(self.search('type:pdf file:Q4')[0]['id'],key)
            self.assertEqual(len(self.search('type:pdf file:Q4')),1)
            self.assertEqual(len(self.search('file:50%_')),1)
            self.assertEqual(len(self.search('type:sheet -type:image')),0)
            self.assertEqual(len(self.search('-has:attachment')),1)
            self.assertEqual(len(self.search('-type:sheet')),2)
            self.assertEqual(len(self.search('has:attachment')),2)
            self.assertEqual(len(self.search('汇总')[0]['matching_files']),1)
            self.assertFalse(self.search(with_filters('',[],{'file':"x' OR 1 = 1 --"})))
        for bad in ('days:0','days:3670','days:1.5','type:unknown','file:','from:"Maya'):
            with self.assertRaises(ValueError):compile_search(bad)

    # ==========================================
    # Function: Keep newly added file predicates correct throughout a bounded upgrade of an old cache.
    # Method: Remove only the new metadata and verify the compatibility path and the durable backfill.
    # ==========================================
    def test_old_display(self):
        key = self.mail(['slide.pptx'])
        with self.store.db() as db:
            db.execute("UPDATE message_display SET attachment_info=NULL")
        self.assertEqual(self.search('type:document')[0]['id'],key)
        self.assertTrue(backfill(self.store))
        with self.store.db() as db:
            self.assertIn('slide.pptx',db.execute('SELECT attachment_info FROM message_display').fetchone()[0])
        self.assertEqual(self.search('file:slide')[0]['id'],key)

    # ==========================================
    # Function: Keep a large matching file off the UI thread and avoid reopening it after navigation.
    # Method: Run the real local loader, bound the text preview, and invalidate a pending result before delivery.
    # ==========================================
    def test_attachment_preview_worker(self):
        import queue
        import threading
        from types import SimpleNamespace
        from maildesk.desktop_loading import LocalLoader
        from maildesk.desktop_search import open_file
        from maildesk.file_previews import preview
        message=EmailMessage()
        message['From']='Maya <maya@example.invalid>'
        message['Subject']='Report'
        message.set_content('Report attached')
        payload=b'line of data\n'*165000+b'end of file'
        message.add_attachment(payload,maintype='text',subtype='plain',filename='observations.txt')
        key=self.store.ingest('one','INBOX','100','900',message.as_bytes())
        part,=self.search('file:observations')[0]['matching_files']
        threads,opened=[],[]
        app=SimpleNamespace(service=self.service,queue=queue.Queue(),closing=False,show_error=self.fail,
                            show_document=lambda *args,**kwargs:opened.append((args,kwargs)))
        app.local_loader=LocalLoader(app)
        self.addCleanup(app.local_loader.close)

        # ==========================================
        # Function: Observe the real preview thread without bypassing local decoding.
        # Method: Record each thread ID and forward the original preview arguments.
        # ==========================================
        def observed(*args,**kwargs):
            threads.append(threading.get_ident())
            return preview(*args,**kwargs)

        with patch('maildesk.file_previews.preview',side_effect=observed):
            for stale in (True,False):
                open_file(app,key,part)
                if stale:app.document_request_serial+=1
                deliver,result=app.queue.get(timeout=15)
                deliver(result)
                self.assertEqual(len(opened),0 if stale else 1)
        self.assertEqual(len(threads),2)
        self.assertNotIn(threading.get_ident(),threads)
        args,options=opened[0]
        self.assertTrue(options['from_results'])
        self.assertEqual(args[1],payload)
        self.assertEqual(args[5].kind,'text')
        self.assertLess(len(args[5].source),2_001_000)
        self.assertNotIn('end of file',args[5].source)
        self.assertFalse(self.store.state(key)['seen'])

    # ==========================================
    # Function: Bound rolling date filters by local midnight rather than subtracting elapsed hours.
    # Method: Cover month and year boundaries and exclude the following day.
    # ==========================================
    def test_local_days(self):
        now = datetime(2026,1,2,11,20)
        lower,upper = compile_search('days:7',now).values
        self.assertEqual(datetime.fromtimestamp(lower),datetime(2025,12,27))
        self.assertEqual(datetime.fromtimestamp(upper),datetime(2026,1,3))
        with patch('maildesk.search.datetime',wraps=datetime) as clock:
            clock.now.return_value=now
            matched=self.mail(at=lower)
            self.mail(at=lower-1)
            self.mail(at=upper)
            self.assertEqual([m['id'] for m in self.search('days:7')],[matched])

    # ==========================================
    # Function: Keep a newer provider callback from swallowing the inverse of a flag or a pending move.
    # Method: Exercise generation checks, destination coalescing and the no-op source rebind.
    # ==========================================
    def test_undo_remote_intent(self):
        key = self.mail()
        service, store = self.service, self.store
        done,changes = record(store,[key],'seen',lambda:service.bulk_flags([key],'seen',True))
        original = store.pending_read_flags()[0]
        self.assertEqual(done,[key])
        store.organize(key,labels=['notes'])
        self.assertEqual(restore(service,changes),[key])
        store.acknowledge_read(key,original['generation'])
        self.assertFalse(store.pending_read_flags()[0]['seen'])
        self.assertEqual(store.get(key)['labels'],['notes'])
        store.organize(key,aside=True,snoozed_until=time.time()+3600)
        service.bulk_flags([key],'pinned',True)
        old = store.state(key)
        _,changes = record(store,[key],'trash',lambda:(service.bulk_flags([key],'pinned',False),
                                                      service.move_message(key,special='trash')))
        self.assertTrue(store.state(key)['trashed'])
        self.assertNotIn('body',changes[0].before)
        restore(service,changes)
        with patch('maildesk.folders.transfer',side_effect=AssertionError('provider called')):
            flush_moves(service)
        restored = store.state(key)
        for attr in ('folder','validity','uid','pinned','aside','snoozed_until','trashed'):
            self.assertEqual(restored[attr],old[attr])
        with store.db() as db:self.assertFalse(db.execute('SELECT count(*) FROM pending_moves').fetchone()[0])

    # ==========================================
    # Function: Undo an archive even if the provider acknowledges its first move concurrently.
    # Method: Rebase the second move on the acknowledged UID without changing the UI's stable logical ID.
    # ==========================================
    def test_undo_in_flight(self):
        key = self.mail()
        _,changes = record(self.store,[key],'archive',lambda:self.service.move_message(key,special='archive'))
        with self.store.db() as db:
            db.execute("UPDATE pending_moves SET state='sending',attempted_destination='Archive'")
            pending = dict(db.execute('SELECT * FROM pending_moves').fetchone())
        restore(self.service,changes)
        acknowledge_move(self.store,pending,'Archive',dict(validity='200',uid='900'))
        with self.store.db() as db:
            item = db.execute('SELECT source_folder,source_uid,destination,state FROM pending_moves').fetchone()
            self.assertEqual(tuple(item),('Archive','900','INBOX','pending'))
        self.assertFalse(self.store.state(key)['archived'])

    # ==========================================
    # Function: Reject stale batch receipts atomically and skip irreversible operations.
    # Method: Interleave another change on the second row and check the first row is rolled back.
    # ==========================================
    def test_batch_guard(self):
        a,b = self.mail(),self.mail()
        service, store = self.service, self.store
        _,changes = record(store,[a,b,a],'pinned',lambda:service.bulk_flags([a,b],'pinned',True))
        self.assertEqual(len(changes),2)
        service.bulk_flags([b],'pinned',False)
        with self.assertRaises(ValueError):restore(service,changes)
        self.assertTrue(store.state(a)['pinned'])
        self.assertFalse(store.state(b)['pinned'])
        with self.assertRaises(ValueError):
            record(store,[a,b],'seen',lambda:service.bulk_flags([a,'missing'],'seen',True))
        self.assertFalse(store.state(a)['seen'])
        self.assertEqual(record(store,[a],'delete',lambda:'explicit'),('explicit',()))
        self.assertEqual(record(store,[a],'copy',lambda:'explicit'),('explicit',()))
        with self.assertRaises(RuntimeError):
            with store.local_action(),store.local_action():pass

    # ==========================================
    # Function: Keep local reminders and group actions independent of message and attachment size.
    # Method: Reject full body loads during a real batch, undo it, then verify normal detail callers.
    # ==========================================
    def test_compact_organization(self):
        store,service=self.store,self.service
        identities=[self.mail(['first.txt']),self.mail(['another.pdf'])]
        with patch.object(store,'get',side_effect=AssertionError('loaded full mail')):
            for field,value in [('reminder',time.time()+90),('snoozed_until',time.time()+120),('aside',True)]:
                done,changes=record(store,identities,field,lambda:service.bulk_action(identities,field,value))
                self.assertEqual(done,identities)
                self.assertTrue(all(store.state(key)[field]==value for key in identities))
                restore(service,changes)
                self.assertFalse(any(store.state(key)[field] for key in identities))
        updated=store.organize(identities[0],labels=['Later'],sender_policy='accepted')
        self.assertEqual(updated['labels'],['Later'])
        self.assertEqual(updated['sender_policy'],'accepted')
        self.assertIn('A short note.',updated['body'])
        with self.assertRaises(KeyError):store.apply_organization('missing',reminder=0)

    # ==========================================
    # Function: Cancel exactly an unclaimed generation and keep the original draft and attachments.
    # Method: Exercise requeue, reschedule and transport claim before the UI completion can win a race.
    # ==========================================
    def test_cancel_only_this_delivery(self):
        service, store = self.service, self.store
        payload = dict(account='one',id='fixed',to='friend@example.invalid',body='note',due=time.time()+15,
                       attachments=[dict(name='data.txt',base64='YWJj')])
        first = service.compose(payload,send=True)
        old = (first['message_id'],first['due'])
        store.cancel('fixed',delivery=old)
        self.assertEqual(store.job('fixed')['draft']['attachments'],payload['attachments'])
        second = service.compose(payload,send=True)
        self.assertNotEqual(first['message_id'],second['message_id'])
        with self.assertRaises(ValueError):store.cancel('fixed',delivery=old)
        store.reschedule('fixed',time.time()-1)
        with self.assertRaises(ValueError):store.cancel('fixed',delivery=(second['message_id'],second['due']))
        claimed = store.claim()
        with self.assertRaises(ValueError):store.cancel('fixed',delivery=(claimed['message_id'],claimed['due']))
        self.assertEqual(store.job('fixed')['state'],'sending')

    # ==========================================
    # Function: Collect only the active account's outstanding tasks without consuming notifications.
    # Method: Cover local midnight, priority sender policies, returned snoozes and hidden mail.
    # ==========================================
    def test_today_scope(self):
        start = datetime.now().replace(hour=0,minute=0,second=0,microsecond=0)
        now = start.replace(hour=12).timestamp()
        tomorrow = (start+timedelta(days=1)).timestamp()
        follow,returned,priority,future,hidden = [self.mail(at=now-120) for _ in range(5)]
        other = self.mail(account='two',at=now)
        store = self.store
        store.organize(follow,reminder=start.timestamp()-1)
        store.organize(returned,snoozed_until=now-30)
        store.organize(hidden,reminder=now+60,trashed=True)
        store.organize(future,snoozed_until=now+20)
        store.organize(other,reminder=tomorrow-1)
        store.set_priority_sender('one','maya@example.invalid')
        self.assertIn(priority,[item['id'] for item in self.search('is:priority')])
        with store.db() as db:db.execute('DELETE FROM notice_deadlines')
        result = snapshot(store,('one',),now=now)
        self.assertEqual(result['total'],3)
        self.assertEqual([i['id'] for i in result['items']],[follow,returned,priority])
        self.assertEqual(result['wake'],now+20)
        self.assertEqual(snapshot(store,(),now=now)['total'],0)
        self.assertEqual(snapshot(store,now=now)['total'],4)
        self.assertEqual(snapshot(store,now=now+21)['total'],5)
        store.organize(other,reminder=tomorrow)
        self.assertEqual(snapshot(store,('two',),now=now)['total'],0)
        store.organize(priority,sender_policy='blocked')
        self.assertEqual(snapshot(store,('one',),now=now)['total'],0)

    # ==========================================
    # Function: Complete a reminder without clobbering changes from another window.
    # Method: Page more than six items and repeat the operation against an intentionally outdated timestamp.
    # ==========================================
    def test_today_completion(self):
        now = time.time()
        ids = [self.mail() for _ in range(PAGE+1)]
        for i,key in enumerate(ids):self.store.organize(key,reminder=now-100+i)
        result = snapshot(self.store,offset=PAGE,now=now)
        self.assertEqual(len(result['items']),1)
        item = result['items'][0]
        action,changes = complete(self.service,item)
        self.assertEqual(action,'reminder')
        self.assertEqual(snapshot(self.store,offset=PAGE,now=now)['offset'],0)
        restore(self.service,changes)
        self.assertEqual(self.store.state(ids[-1])['reminder'],item['stamp'])
        self.store.organize(ids[-1],reminder=now+300)
        with self.assertRaises(ValueError):complete(self.service,item)
        self.assertEqual(self.store.state(ids[-1])['reminder'],now+300)

    # ==========================================
    # Function: Preserve provider outcomes while reviewing an uncertain delivery.
    # Method: Round-trip local acknowledgement and require a new review if delivery status changes.
    # ==========================================
    def test_delivery_review_is_local(self):
        store = self.store
        job = store.save_draft('one',dict(subject='Follow up',body='Draft'))
        for state in ('draft','queued','sending','sent'):
            store.finish(job,state)
            self.assertFalse(snapshot(store)['total'])
        for state in ('partial','uncertain','failed'):
            store.finish(job,state)
            item, = snapshot(store)['items']
            self.assertEqual(item['title'],'Follow up')
            action,changes = complete(self.service,item)
            self.assertEqual(action,'review')
            self.assertEqual(store.job(job)['state'],state)
            self.assertFalse(snapshot(store)['total'])
            changes[0].apply(store,undo=True)
            self.assertEqual(snapshot(store)['total'],1)
            complete(self.service,item)
        store.finish(job,'sent')
        with self.assertRaises(ValueError):complete(self.service,item)
        self.assertFalse(snapshot(store)['total'])

    # ==========================================
    # Function: Keep an older failed job visible when selected from Today.
    # Method: Limit the ordinary page to one item, exercise scope and search and expand without duplicates.
    # ==========================================
    def test_review_beyond_first_page(self):
        from types import SimpleNamespace
        from maildesk.desktop_loading import mailbox_projection
        app=SimpleNamespace(service=self.service,focus_group='')
        job=self.store.save_draft('one',dict(subject='Older delivery',body='Check me'))
        self.store.finish(job,'failed')
        newer=self.store.save_draft('one',dict(subject='Newer draft'))
        foreign=self.store.save_draft('two',dict(subject='Other account'))
        with self.store.db() as db:db.execute('UPDATE jobs SET created=1 WHERE id=?',(job,))
        request=('drafts','all','one','','',1,{'mode':'smart'})
        self.assertEqual([row['id'] for row in mailbox_projection(app,request)['items']],[newer])
        result=mailbox_projection(app,request,reveal_job=job)
        self.assertEqual([row['id'] for row in result['items']],[job,newer])
        self.assertEqual(result['total'],2)
        for selection in (newer,foreign):
            result=mailbox_projection(app,request,reveal_job=selection)
            self.assertEqual([row['id'] for row in result['items']],[newer])
        expanded=mailbox_projection(app,(*request[:5],2,request[6]),reveal_job=job)
        self.assertEqual([row['id'] for row in expanded['items']],[newer,job])
        search=mailbox_projection(app,(*request[:4],'Newer',1,request[6]),reveal_job=job)
        self.assertEqual([row['id'] for row in search['items']],[newer])
