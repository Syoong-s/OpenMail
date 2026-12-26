"""Loopback-only HTTP UI with same-origin mutations and inert message rendering."""
from .i18n import text as _tr
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
from pathlib import Path
import secrets
from urllib.parse import parse_qs, quote, urlsplit

from .mime import attachment_content, attachment_parts, parse_mime

MAX_REQUEST = 44 * 1024 * 1024
STATIC = Path(__file__).parent / 'static'

# ==========================================
# Function: Own the loopback server and session boundary.
# Method: Separate read access from mutation validation and bind only IPv4 localhost.
# ==========================================
class MailServer(ThreadingHTTPServer):
    daemon_threads = True

    # ==========================================
    # Function: Bind a mailbox service to one HTTP listener.
    # Method: Pass real-mode access in a URL fragment, outside HTTP requests and cookies.
    # ==========================================
    def __init__(self, port, service):
        self.service = service
        self.session = secrets.token_urlsafe(32)
        self.csrf = secrets.token_urlsafe(32)
        super().__init__(('127.0.0.1', port), Handler)
        self.allowed_hosts = {f'127.0.0.1:{self.server_port}', f'localhost:{self.server_port}'}
        self.launch_url = f'http://127.0.0.1:{self.server_port}/'
        if not service.demo:
            self.launch_url += '#session=' + self.session

    # ==========================================
    # Function: Bound idle HTTP connections on the development listener.
    # Method: Apply a read timeout before handling the request line or body.
    # ==========================================
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(15)
        return connection, address

# ==========================================
# Function: Serve application assets and explicit mail use cases.
# Method: Validate Host, session and CSRF, then dispatch a small fixed route set.
# ==========================================
class Handler(BaseHTTPRequestHandler):
    server_version = 'TeleMail/0.1'

    # ==========================================
    # Function: Avoid logging mail addresses, searches or content.
    # Method: Suppress default HTTP access logging.
    # ==========================================
    def log_message(self, format, *args):
        pass

    # ==========================================
    # Function: Return bytes with restrictive security headers.
    # Method: Set content type/length, disable caching, and disallow active foreign content.
    # ==========================================
    def respond(self, data, content_type='application/json; charset=utf-8', status=200, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    # ==========================================
    # Function: Return UTF-8 JSON.
    # Method: Serialize domain results without ASCII escaping Chinese strings.
    # ==========================================
    def json(self, value, status=200):
        self.respond(json.dumps(value, ensure_ascii=False).encode(), status=status)

    # ==========================================
    # Function: Enforce loopback Host and authenticated same-origin mutations.
    # Method: Require tab credentials for mail, allowing cookie bootstrap only for the demo.
    # ==========================================
    def authorized(self, mutation=False, public=False):
        hosts = self.headers.get_all('Host', [])
        if len(hosts) != 1 or hosts[0] not in self.server.allowed_hosts:
            self.json({'error': 'Host 不被允许'}, 403)
            return False
        if public:
            return True
        if self.server.service.demo:
            cookie = SimpleCookie()
            try:
                cookie.load(self.headers.get('Cookie', ''))
            except Exception:
                cookie.clear()
            session = cookie['telemail_session'].value if 'telemail_session' in cookie else ''
        else:
            values = self.headers.get_all('X-TeleMail-Session', [])
            session = values[0] if len(values) == 1 else ''
        if not session.isascii() or not secrets.compare_digest(session, self.server.session):
            self.json({'error': '请使用终端中显示的完整 TeleMail 启动链接'}, 401)
            return False
        if mutation:
            tokens = self.headers.get_all('X-TeleMail-CSRF', [])
            if (self.headers.get_all('Origin') != ['http://' + hosts[0]] or len(tokens) != 1
                    or not tokens[0].isascii() or not secrets.compare_digest(tokens[0], self.server.csrf)):
                self.json({'error': '请求校验失败，请刷新页面'}, 403)
                return False
        return True

    # ==========================================
    # Function: Route read-only UI and mailbox requests.
    # Method: Serve fixed static assets or authenticated API resources.
    # ==========================================
    def do_GET(self):
        try:
            parsed_url = urlsplit(self.path)
            if parsed_url.scheme or parsed_url.netloc:
                raise ValueError()
            query = parse_qs(parsed_url.query, max_num_fields=32)
        except ValueError:
            self.json({'error': '请求地址无效'}, 400)
            return
        path = parsed_url.path
        assets = {'/': (STATIC / 'index.html', 'text/html; charset=utf-8'),
                  '/app.js': (STATIC / 'app.js', 'text/javascript; charset=utf-8'),
                  '/style.css': (STATIC / 'style.css', 'text/css; charset=utf-8'),
                  '/brand.svg': (STATIC.parent / 'desktop_assets/brand-on-dark.svg', 'image/svg+xml')}
        if not self.authorized(public=path in assets):
            return
        if path in assets:
            file, content_type = assets[path]
            headers = {}
            if path == '/' and self.server.service.demo:
                headers['Set-Cookie'] = f'telemail_session={self.server.session}; HttpOnly; SameSite=Strict; Path=/api'
            self.respond(file.read_bytes(), content_type, headers=headers)
            return
        service = self.server.service
        try:
            if path == '/api/session':
                accounts = [{'id': a.id, 'email': a.email} for a in service.accounts.values()]
                if service.demo:
                    accounts = [{'id': 'demo', 'email': 'demo@example.com'}]
                self.json({'csrf': self.server.csrf, 'accounts': accounts, 'demo': service.demo})
            elif path == '/api/status':
                self.json(service.status)
            elif path == '/api/messages':
                options = {key: query.get(key, [''])[0] for key in ('category', 'account', 'search')}
                self.json(service.store.list_messages(view=query.get('view', ['inbox'])[0], offset=int(query.get('offset', ['0'])[0]), **options))
            elif path == '/api/message':
                identity = query.get('id', [''])[0]
                message = service.store.get(identity)
                self.json({'message': message, 'thread': service.store.thread(identity, message=message)})
            elif path == '/api/job':
                self.json(service.store.job(query.get('id', [''])[0]))
            elif path == '/api/jobs':
                self.json(service.store.jobs())
            elif path == '/api/attachment':
                index = int(query.get('index', ['-1'])[0])
                if index < 0:
                    raise KeyError(_tr('附件不存在'))
                msg = parse_mime(service.store.raw_message(query.get('id', [''])[0]))
                item = next(((part, name) for found, part, name in attachment_parts(msg) if found == index), None)
                if item is None:
                    raise KeyError(_tr('附件不存在'))
                part, name = item
                self.respond(attachment_content(part), 'application/octet-stream', headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name, safe='')})
            elif path == '/api/export':
                raw = service.store.raw_message(query.get('id', [''])[0])
                self.respond(raw, 'message/rfc822', headers={'Content-Disposition': 'attachment; filename="message.eml"'})
            else:
                self.json({'error': '路径不存在'}, 404)
        except (ValueError, KeyError) as error:
            self.json({'error': str(error)}, 400)
        except Exception:
            self.json({'error': '读取失败，请检查本地数据或服务状态'}, 500)

    # ==========================================
    # Function: Route explicit user mutations.
    # Method: Bound JSON input size, require session/CSRF, then call domain services.
    # ==========================================
    def do_POST(self):
        if not self.authorized(mutation=True):
            return
        service = self.server.service
        try:
            if len(self.headers.get_all('Content-Type', [])) != 1 or self.headers.get_content_type() != 'application/json':
                raise ValueError(_tr('请求格式必须是 JSON'))
            lengths = self.headers.get_all('Content-Length', [])
            limit = MAX_REQUEST if self.path in ('/api/draft', '/api/send', '/api/import') else 65536
            if ('Transfer-Encoding' in self.headers or len(lengths) != 1 or not lengths[0].isascii()
                    or not lengths[0].isdecimal() or len(lengths[0]) > 10 or not 0 < int(lengths[0]) <= limit):
                raise ValueError(_tr('请求大小无效或超过限制'))
            size = int(lengths[0])
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError(_tr('请求大小无效或超过限制'))
            data = json.loads(raw)
            del raw
            if not isinstance(data, dict):
                raise ValueError(_tr('请求内容必须是对象'))
            if self.path == '/api/sync':
                service.request_sync()
                self.json({'ok': True})
            elif self.path == '/api/update':
                self.json(service.update(data['id'], data['changes']))
            elif self.path in ('/api/draft', '/api/send'):
                self.json(service.compose(data, send=self.path == '/api/send'))
            elif self.path == '/api/cancel':
                service.store.cancel(data['id'])
                self.json({'ok': True})
            elif self.path == '/api/reclassify':
                self.json({'updated': service.store.reclassify()})
            elif self.path == '/api/import':
                account = 'demo' if service.demo else data.get('account')
                if not service.demo and account not in service.accounts:
                    raise ValueError(_tr('请选择导入账户'))
                import hashlib
                raw = base64.b64decode(data['base64'], validate=True)
                identity = service.store.ingest(account, '@import', 'local', hashlib.sha256(raw).hexdigest(), raw)
                self.json({'id': identity})
            else:
                self.json({'error': '路径不存在'}, 404)
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError) as error:
            self.json({'error': str(error)}, 400)
        except Exception:
            self.json({'error': '操作未成功，请检查连接及服务状态'}, 500)
