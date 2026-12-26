"""HTTP integration tests for session boundaries and user mail operations."""
import base64
from http.client import HTTPConnection
from http.cookiejar import CookieJar
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

from maildesk.demo import seed
from maildesk.service import MailService
from maildesk.web import MailServer

# ==========================================
# Function: Test the complete local HTTP boundary with a synthetic inbox.
# Method: Use an ephemeral server and a cookie-aware client, without external traffic.
# ==========================================
class WebTests(unittest.TestCase):
    # ==========================================
    # Function: Start one isolated authenticated demo server.
    # Method: Seed synthetic messages and bootstrap the homepage session cookie.
    # ==========================================
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.service = MailService(self.temp.name, demo=True)
        seed(self.service.store)
        self.server = MailServer(0, self.service)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        self.client.open(self.base + '/').read()
        self.csrf = self.request('/api/session')['csrf']

    # ==========================================
    # Function: Tear down all HTTP and storage fixtures.
    # Method: Stop the listener and clean temporary mail files.
    # ==========================================
    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    # ==========================================
    # Function: Keep the local browser workspace, modal titles and vector brand available offline.
    # Method: Resolve each application stylesheet, script and image from a demo server using its actual MIME type.
    # ==========================================
    def test_local_client_assets(self):
        from maildesk.web import STATIC
        with self.client.open(self.base + '/') as response:
            page = response.read().decode('utf-8')
        for path, mime, source in (('/brand.svg','image/svg+xml',STATIC.parent/'desktop_assets/brand-on-dark.svg'),
                                   ('/style.css','text/css',STATIC/'style.css'),('/app.js','text/javascript',STATIC/'app.js')):
            self.assertIn('"'+path+'"', page)
            with self.client.open(self.base + path) as response:
                self.assertEqual(response.info().get_content_type(), mime)
                self.assertEqual(response.read(), source.read_bytes())
        for name in ('composer','help','learn'):
            self.assertIn('aria-labelledby="'+name+'-title"', page)
            self.assertIn('id="'+name+'-title"', page)

    # ==========================================
    # Function: Send authenticated fixture API requests.
    # Method: Add the app's exact Origin and CSRF header for JSON mutations.
    # ==========================================
    def request(self, path, data=None, headers=None):
        options = {} if data is None else {'data': json.dumps(data).encode(), 'headers': {'Content-Type': 'application/json', 'Origin': self.base, 'X-TeleMail-CSRF': self.csrf}}
        options.setdefault('headers', {}).update(headers or {})
        with self.client.open(Request(self.base + path, **options)) as response:
            return json.loads(response.read())

    # ==========================================
    # Function: Verify Host, cookie and CSRF checks reject forged requests.
    # Method: Alter each boundary independently and assert a non-success response.
    # ==========================================
    def test_session_and_csrf(self):
        for request in (Request(self.base + '/api/messages', headers={'Host': 'evil.example'}), Request(self.base + '/api/messages'), Request(self.base + '/api/sync', data=b'{}', headers={'Content-Type': 'application/json', 'Origin': 'http://evil.example'})):
            with self.subTest(url=request.full_url), self.assertRaises(HTTPError) as failure:
                build_opener(ProxyHandler({})).open(request)
            self.assertIn(failure.exception.code, (401, 403))
            failure.exception.close()
        with self.assertRaises(HTTPError) as failure:
            self.request('/api/sync', {}, headers={'X-TeleMail-CSRF': 'wrong'})
        self.assertEqual(failure.exception.code, 403)
        failure.exception.close()
        with self.assertRaises(HTTPError) as failure:
            self.request('/api/sync', {}, headers={'Origin':self.base.replace('127.0.0.1','localhost')})
        self.assertEqual(failure.exception.code,403)
        failure.exception.close()

    # ==========================================
    # Function: Protect a non-demo profile even from unauthenticated loopback clients.
    # Method: Exercise a second local listener without accounts, workers or provider requests.
    # ==========================================
    def test_private_launch_and_tab_session(self):
        service = MailService(Path(self.temp.name) / 'private')
        server = MailServer(0, service)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(service.close)
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        url = urlsplit(server.launch_url)
        base = 'http://' + url.netloc
        self.assertTrue(url.fragment.startswith('session='))
        key = url.fragment.removeprefix('session=')
        client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        with client.open(base + '/') as response:
            self.assertIsNone(response.headers.get('Set-Cookie'))
            self.assertNotIn(key.encode(), response.read())
        for headers in ({}, {'Cookie': 'telemail_session=' + key}, {'X-TeleMail-Session': 'wrong'}):
            with self.assertRaises(HTTPError) as failure:
                client.open(Request(base + '/api/session', headers=headers))
            self.assertEqual(failure.exception.code,401)
            failure.exception.close()
        auth = {'X-TeleMail-Session': key}
        with client.open(Request(base + '/api/session', headers=auth)) as response:
            public = json.loads(response.read())
        self.assertFalse(public['demo'])
        self.assertNotIn(key, json.dumps(public))
        headers = {**auth, 'Content-Type':'application/json', 'Origin':base, 'X-TeleMail-CSRF':public['csrf']}
        with client.open(Request(base + '/api/sync', data=b'{}', headers=headers)) as response:
            self.assertEqual(json.loads(response.read()), {'ok':True})
        self.assertTrue(service.sync_event.is_set())

    # ==========================================
    # Function: Reject invalid request framing before mutating the mailbox.
    # Method: Supply malformed lengths on independent loopback connections and observe the service.
    # ==========================================
    def test_invalid_request_framing(self):
        for extra in [('Content-Length','2'),('Transfer-Encoding','chunked')]:
            connection=HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
            try:
                connection.putrequest('POST','/api/sync')
                connection.putheader('Content-Type','application/json')
                connection.putheader('Origin',self.base)
                connection.putheader('Cookie','telemail_session='+self.server.session)
                connection.putheader('X-TeleMail-CSRF',self.csrf)
                connection.putheader('Content-Length','2')
                connection.putheader(*extra)
                connection.endheaders(b'{}')
                with connection.getresponse() as response:
                    self.assertEqual(response.status,400)
                    response.read()
            finally:
                connection.close()
        self.assertFalse(self.service.sync_event.is_set())

    # ==========================================
    # Function: Verify read/update/filter and sender learning end to end.
    # Method: Categorize a message and retrieve the updated view and thread.
    # ==========================================
    def test_mail_actions(self):
        data = self.request('/api/messages')
        self.assertEqual(data['total'], 8)
        identity = data['items'][0]['id']
        self.request('/api/update', {'id': identity, 'changes': {'category': 'newsletter', 'learn_sender': True, 'seen': True}})
        self.assertEqual(self.request('/api/messages?category=newsletter')['total'], 4)
        self.assertEqual(len(self.request('/api/message?id=' + identity)['thread']), 2)
        self.request('/api/update', {'id': identity, 'changes': {'archived': True}})
        self.assertEqual(self.request('/api/messages?view=archive')['total'], 1)

    # ==========================================
    # Function: Verify draft persistence and demo external-send rejection.
    # Method: Save through the UI API and attempt the matching send endpoint.
    # ==========================================
    def test_draft_and_demo_block(self):
        payload = {'account': 'demo', 'to': 'you@example.com', 'subject': 'draft', 'body': 'saved'}
        result = self.request('/api/draft', payload)
        self.assertEqual(self.request('/api/jobs')[0]['id'], result['id'])
        with self.assertRaises(HTTPError) as failure:
            self.request('/api/send', payload)
        self.assertEqual(failure.exception.code, 400)
        failure.exception.close()
        self.assertEqual(self.request('/api/jobs')[0]['state'], 'draft')

    # ==========================================
    # Function: Verify attachment bytes and EML import/export integrity.
    # Method: Download the demo MIME, reimport it, and compare its raw export.
    # ==========================================
    def test_attachments_and_import(self):
        messages = self.request('/api/messages')['items']
        message = next(m for m in messages if '附件' in m['subject'])
        with patch.object(self.service.store, 'get', wraps=self.service.store.get) as get:
            detail = self.request('/api/message?id=' + message['id'])['message']
            get.assert_called_once_with(message['id'])
        index = detail['parsed']['attachments'][0]['index']
        url = self.base + f'/api/attachment?id={message["id"]}&index='
        with patch.object(self.service.store, 'get', side_effect=AssertionError('decoded body loaded for download')):
            with self.client.open(url + str(index)) as response:
                self.assertIn('attachment;', response.headers['Content-Disposition'])
                self.assertIn('合成附件'.encode(), response.read())
            for invalid in (-1, 0):
                with self.assertRaises(HTTPError) as failure:
                    self.client.open(url + str(invalid))
                self.assertEqual(failure.exception.code, 400)
                failure.exception.close()
        raw = self.client.open(self.base + '/api/export?id=' + message['id']).read()
        imported = self.request('/api/import', {'base64': base64.b64encode(raw).decode()})
        self.assertEqual(self.client.open(self.base + '/api/export?id=' + imported['id']).read(), raw)

if __name__ == '__main__':
    unittest.main()
