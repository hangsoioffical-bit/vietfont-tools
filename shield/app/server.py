"""Shield 1.0 local server: loopback only, Python stdlib HTTP (like the Studio's server.py).

    python -m shield.app            (or Mo-Shield.bat)

UI: /shield/  (single page; design tokens from the Studio: /theme.css, /style.css)
API for the UI: /api/...   (session cookie HttpOnly SameSite=Strict + X-CSRF header on every write)
Public API:     /api/v1/... (Authorization: Bearer shk_..., Idempotency-Key, per-key rate limit; no verify)

Defences: Host header pinned to loopback names (DNS rebinding), Origin checked on writes, strict CSP without inline
script, nosniff, frame-ancestors none, protected HTML previews served under a sandbox CSP that runs no script and
loads nothing remote.

Load and abuse (redteam1): the request line and headers must arrive within HEADER_SECONDS and a body within a
deadline set by its size and BODY_MIN_RATE (not a per-read timeout, so a trickling client cannot hold a slot);
connections per socket address and requests in progress per client address are capped; every body is checked
against its route's cap on Content-Length before a byte is read; multipart bodies stream to temporary files (no
email.parser copy of the whole body), and only MAX_LARGE_BODIES uploads sit in memory at once; UI API requests are
rate limited per address and per session; downloads stream from disk.
"""
from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import tempfile
import threading
import time
import traceback
from html import escape as html_escape
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import VERSION, config, handlers, plans, telemetry
from .db import DB, BadParam
from .jobs import Runner
from .service import Ctx, Problem, Service, as_int, need

# connect-src also names vietfont.vn when plan sync is on: the page asks it for a signed plan token (vfe.py), and the
# telemetry origin when telemetry is on (telemetry.py: /beacon, /report)
# Cloudflare Turnstile (sign-in by e-mail, optional): its script and frame are allowed only when it is configured
_TS = ' https://challenges.cloudflare.com' if config.TURNSTILE_SECRET and config.TURNSTILE_SITEKEY else ''
APP_CSP = ("default-src 'self'; script-src 'self'%s; img-src 'self' data: blob:; style-src 'self'; font-src 'self' data:; "
           "frame-src 'self'%s; connect-src 'self'%s; object-src 'none'; base-uri 'none'; form-action 'self'; "
           "frame-ancestors 'none'") % (_TS, _TS, ''.join(' ' + o for o in dict.fromkeys(
               ([config.VFE_ORIGIN] if config.VFE_PUBLIC_KEY else []) + ([config.TELEMETRY_ORIGIN] if config.TELEMETRY_ORIGIN else []))))
PREVIEW_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:"
WEB_FILES = {'/theme.css', '/style.css'}

SVC: Service = None


def _log_crash(exc):
    """Exception type and code locations only: the message can carry user input, so it is never written. The log
    rotates at 1 MB (one old file kept), so a flood of errors cannot fill the disk."""
    try:
        frames = traceback.extract_tb(exc.__traceback__)[-6:]
        line = '%s %s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), type(exc).__name__,
                                ' <- '.join('%s:%d' % (Path(f.filename).name, f.lineno) for f in reversed(frames)))
        log = config.data_dir() / 'logs' / 'errors.log'
        with _LOG_LOCK:
            try:
                if log.stat().st_size > 1024 * 1024:
                    os.replace(log, log.with_name('errors.log.1'))
            except OSError:
                pass
            with open(log, 'a', encoding='utf-8') as fh:
                fh.write(line)
    except Exception:
        pass
    try:
        telemetry.report_exception('server_error', 'request', exc)    # the same line, to the VFE error inbox
    except Exception:
        pass


_LOG_LOCK = threading.Lock()
_DISCONNECTS = (ConnectionError, TimeoutError)      # a client that went away is not a server error


class _DeadlineIO(io.RawIOBase):
    """The socket read side with one deadline for a whole phase (headers, then the body) instead of a timeout per
    read: a client that sends one byte every few seconds still runs out of time."""

    def __init__(self, sock, owner):
        self.sock, self.owner = sock, owner

    def readable(self):
        return True

    def readinto(self, b):
        left = self.owner._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError('request deadline')
        self.sock.settimeout(min(left, config.REQUEST_TIMEOUT))
        return self.sock.recv_into(b)


class _Window:
    """Requests per key per minute, in memory (no database write per request)."""

    def __init__(self):
        self.lock, self.hits = threading.Lock(), {}

    def hit(self, key, limit) -> bool:
        w = int(time.time() // 60)
        with self.lock:
            if len(self.hits) > 50000:
                self.hits = {k: v for k, v in self.hits.items() if v[0] == w}
            ow, n = self.hits.get(key, (w, 0))
            n = n + 1 if ow == w else 1
            self.hits[key] = (w, n)
        return n <= limit


_UI_RATE = _Window()
_ACTIVE = {}                                   # client address -> requests in progress
_ACTIVE_LOCK = threading.Lock()
_LARGE = threading.BoundedSemaphore(config.MAX_LARGE_BODIES)


def _tunnel_peer(addr) -> bool:
    """A socket peer that relays many clients (cloudflared on this host or a private network): not capped per peer."""
    if config.TRUST_PROXY != 'cloudflare' and config.PUBLIC_HOST != 'auto':
        return False
    import ipaddress
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _surrogate_free(raw: str) -> bool:
    """False when a JSON text decodes to a lone surrogate (an escaped \\ud800): such text cannot be stored."""
    if not re.search(r'\\u[dD][89a-fA-F]', raw):
        return True
    try:
        json.dumps(json.loads(raw), ensure_ascii=False).encode('utf-8')
        return True
    except (UnicodeEncodeError, ValueError):
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = 'VFEShield/' + VERSION
    sys_version = ''
    protocol_version = 'HTTP/1.1'
    timeout = config.REQUEST_TIMEOUT                 # writes; reads run on the phase deadlines of _DeadlineIO

    def log_message(self, fmt, *args):          # no request lines with query strings in the console
        pass

    def setup(self):
        super().setup()
        self._deadline = time.monotonic() + config.HEADER_SECONDS
        self.rfile = io.BufferedReader(_DeadlineIO(self.connection, self), 65536)

    def handle_one_request(self):
        # request line + headers (and any idle keep-alive wait before them) within HEADER_SECONDS
        self._deadline = time.monotonic() + config.HEADER_SECONDS
        self._active_ip = None
        self._large_held = False
        self._tmp = []
        try:
            super().handle_one_request()
        except _DISCONNECTS:
            self.close_connection = True
        finally:
            if self._large_held:
                self._large_held = False
                _LARGE.release()
            if self._active_ip is not None:
                with _ACTIVE_LOCK:
                    n = _ACTIVE.get(self._active_ip, 1) - 1
                    if n > 0:
                        _ACTIVE[self._active_ip] = n
                    else:
                        _ACTIVE.pop(self._active_ip, None)
                self._active_ip = None
            for f in self._tmp:
                try:
                    f.close()
                except Exception:
                    pass
            self._tmp = []

    def _enter_ip(self, ip):
        with _ACTIVE_LOCK:
            n = _ACTIVE.get(ip, 0)
            if n >= config.MAX_ACTIVE_PER_IP:
                return False
            _ACTIVE[ip] = n + 1
        self._active_ip = ip
        return True

    # ---------------------------------------------------------------------------------------------- plumbing
    def _send(self, status, body=b'', ctype='application/json; charset=utf-8', headers=None, csp=APP_CSP):
        # 'replace': a lone surrogate echoed back in a message must not turn the answer into an empty reply
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, default=str).encode('utf-8', 'replace')
        elif isinstance(body, str):
            body = body.encode('utf-8', 'replace')
        self._headers_out(status, len(body), ctype, headers, csp)
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _headers_out(self, status, length, ctype, headers=None, csp=APP_CSP):
        self.connection.settimeout(config.REQUEST_TIMEOUT)   # writes: per-send timeout (reads used the deadline)
        self.send_response(status)
        if status >= 400:
            # an error may be sent before the request body was read: never reuse this connection, or the unread body
            # would be parsed as the next request
            self.send_header('Connection', 'close')
            self.close_connection = True
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(length))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Cross-Origin-Opener-Policy', 'same-origin')
        if csp:
            self.send_header('Content-Security-Policy', csp)
        if csp == APP_CSP:
            self.send_header('X-Frame-Options', 'DENY')
        for k, v in (headers.items() if isinstance(headers, dict) else headers or ()):   # a list allows two Set-Cookie
            self.send_header(k, v)
        self.end_headers()

    def _stream(self, fh, length, ctype, headers=None, csp=APP_CSP):
        """Send an open binary file from its current position in 64 KB pieces (never the whole file in memory)."""
        self._headers_out(200, length, ctype, headers, csp)
        if self.command == 'HEAD':
            return
        left = length
        while left > 0:
            chunk = fh.read(min(65536, left))
            if not chunk:
                break
            self.wfile.write(chunk)
            left -= len(chunk)

    def _error(self, p: Problem):
        self._send(p.status, {'error': p.to_dict()})

    def _public(self):
        if config.PUBLIC_HOST == 'auto':              # behind Cloud Run's front end, which says how the browser came in
            return (self.headers.get('X-Forwarded-Proto') or '').lower() == 'https'
        return bool(config.PUBLIC_HOST) and (self.headers.get('Host') or '').lower() == config.PUBLIC_HOST

    def _client_ip(self):
        """The address limits are counted against. Behind Cloud Run every request comes from the front end, so the
        socket address would make all users one client: there the front end's own (rightmost) X-Forwarded-For entry
        is used. Entries to its left are written by the client and are never trusted."""
        if config.PUBLIC_HOST == 'auto':
            xff = [x.strip() for x in (self.headers.get('X-Forwarded-For') or '').split(',') if x.strip()]
            if xff and re.fullmatch(r'[0-9a-fA-F:.]{2,45}', xff[-1]):
                return xff[-1]
        if config.TRUST_PROXY == 'cloudflare':
            # behind a Cloudflare Tunnel: Cloudflare's edge sets CF-Connecting-IP (a client value is overwritten);
            # only a peer on a private network (cloudflared) is believed, so a direct request cannot claim an address
            import ipaddress
            try:
                peer = ipaddress.ip_address(self.client_address[0])
                cf = (self.headers.get('CF-Connecting-IP') or '').strip()
                tunnel = peer.is_loopback or any(peer in ipaddress.ip_network(n) for n in (
                    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7') if peer.version == ipaddress.ip_network(n).version)
                if tunnel and cf:
                    return str(ipaddress.ip_address(cf))
            except ValueError:
                pass
        return self.client_address[0]

    def _loopback_host(self):
        host = (self.headers.get('Host') or '').lower()
        return host in ('127.0.0.1:%d' % self.server.server_port, 'localhost:%d' % self.server.server_port)

    def _host_ok(self):
        host = (self.headers.get('Host') or '').lower()
        pub = config.PUBLIC_HOST
        if pub == 'auto':                                # behind a managed https front end (Cloud Run): any host it routes
            return bool(re.fullmatch(r'[a-z0-9.-]+(:\d+)?', host))
        return host in ('127.0.0.1:%d' % self.server.server_port, 'localhost:%d' % self.server.server_port) or bool(pub and host == pub)

    def _origin_ok(self):
        o = self.headers.get('Origin')
        if not o:
            return True
        pub = config.PUBLIC_HOST
        if pub == 'auto':
            # same origin as the page: the scheme the front end reports, the host it routed
            return o.lower() == ('https://' if self._public() else 'http://') + (self.headers.get('Host') or '').lower()
        return o.lower() in ('http://127.0.0.1:%d' % self.server.server_port, 'http://localhost:%d' % self.server.server_port) or \
            bool(pub and o.lower() == 'https://' + pub)

    def _length(self, cap):
        """The body length, refused on Content-Length alone when over this route's cap (nothing read yet), and the
        body's deadline: its size at BODY_MIN_RATE plus a grace period. Chunked bodies are refused."""
        te = (self.headers.get('Transfer-Encoding') or '').lower()
        need(not te, 411, 'length_required', 'Cần Content-Length (không nhận kiểu gửi chunked)')
        raw = (self.headers.get('Content-Length') or '0').strip()
        need(raw.isdigit() and len(raw) < 16, 400, 'bad_length', 'Content-Length không hợp lệ')
        n = int(raw)
        cap = min(cap, config.MAX_UPLOAD)
        need(n <= cap, 413, 'too_large', 'Yêu cầu quá lớn (tối đa %s)' % _size_text(cap))
        self._deadline = time.monotonic() + config.BODY_GRACE_SECONDS + n / config.BODY_MIN_RATE
        return n

    def _body(self, cap=None):
        n = self._length(config.JSON_MAX if cap is None else cap)
        if not n:
            return b''
        data = self.rfile.read(n)
        need(len(data) == n, 400, 'short_body', 'Dữ liệu gửi không đủ')
        return data

    def _json(self, cap=None):
        raw = self._body(cap)
        if not raw:
            return {}
        try:
            text = raw.decode('utf-8')
            v = json.loads(text)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise Problem(400, 'bad_json', 'Dữ liệu JSON không hợp lệ')
        need(isinstance(v, dict), 400, 'bad_json', 'Cần một đối tượng JSON')
        need(_surrogate_free(text), 400, 'bad_text', 'Dữ liệu có ký tự không hợp lệ (nửa cặp surrogate UTF-16)')
        return v

    def _form(self, cap):
        """multipart/form-data, parsed while it streams: each file goes to a temporary file (memory if small), fields
        are capped, nothing holds the raw body. The file bytes are loaded only once the whole body has arrived, and
        only MAX_LARGE_BODIES requests hold a large file in memory at once."""
        ctype = self.headers.get('Content-Type') or ''
        need(ctype.startswith('multipart/form-data'), 415, 'bad_content_type', 'Cần multipart/form-data')
        m = re.search(r'boundary="?([^";]{1,70})"?', ctype)
        need(m, 400, 'bad_form', 'Biểu mẫu không hợp lệ (thiếu boundary)')
        n = self._length(cap + config.MULTIPART_OVERHEAD)
        fields, spooled = _parse_multipart(self.rfile, n, m.group(1).encode('latin-1'), cap, self._tmp)
        files = {}
        if sum(size for _, _, size in spooled.values()) > config.LARGE_BODY:
            need(_LARGE.acquire(timeout=config.LARGE_BODY_WAIT), 503, 'busy',
                 'Máy chủ đang nhận nhiều tệp lớn. Thử lại sau ít phút.')
            self._large_held = True
        for name, (fn, fh, size) in spooled.items():
            fh.seek(0)
            files[name] = (fn, fh.read())
        return fields, files

    def _cookie(self, name):
        c = SimpleCookie(self.headers.get('Cookie') or '')
        return c[name].value if name in c else None

    def _ctx(self, write=False):
        s = SVC.session(self._cookie('shield_session'))
        need(s, 401, 'unauthenticated', 'Cần đăng nhập')
        if write:
            need(self.headers.get('X-CSRF') == s['csrf'], 403, 'csrf', 'Phiên làm việc không hợp lệ, tải lại trang')
        ctx = Ctx(s['user_id'], s['workspace_id'], s['role'], s['plan'], guest=s.get('guest'), ip=self._client_ip())
        ctx.session = s
        return ctx

    def _api_ctx(self):
        auth = self.headers.get('Authorization') or ''
        ctx = SVC.api_ctx(auth[7:].strip() if auth.lower().startswith('bearer ') else '')
        need(ctx, 401, 'unauthenticated', 'Cần khoá API hợp lệ (Authorization: Bearer shk_...)')
        need(plans.has(ctx.plan, 'api'), 402, 'plan_required', 'API cần gói Pro hoặc Max')
        SVC.rate_limit('api:' + ctx.user_id, plans.quota(ctx.plan, 'api.rate_per_min') or 1)
        return ctx

    def _file(self, path: Path, filename, inline=False, ctype=None, csp=APP_CSP, fh=None, length=None):
        ctype = ctype or mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        ascii_name = re.sub(r'[^A-Za-z0-9._-]', '_', filename) or 'file'
        disp = '%s; filename="%s"; filename*=UTF-8\'\'%s' % ('inline' if inline else 'attachment', ascii_name, quote(filename))
        if fh is not None:
            return self._stream(fh, length, ctype, {'Content-Disposition': disp}, csp=csp)
        with open(path, 'rb') as f:
            self._stream(f, os.fstat(f.fileno()).st_size, ctype, {'Content-Disposition': disp}, csp=csp)

    # ---------------------------------------------------------------------------------------------- verbs
    def do_HEAD(self):
        self.do_GET()

    def finish(self):
        try:
            super().finish()
        finally:
            if SVC is not None:
                SVC.db.release()                    # one connection per request thread, closed with it

    def do_GET(self):
        self._dispatch('GET')

    def do_POST(self):
        self._dispatch('POST')

    def do_DELETE(self):
        self._dispatch('DELETE')

    def _dispatch(self, method):
        try:
            if urlparse(self.path).path != '/healthz' and not self._enter_ip(self._client_ip()):
                return self._send(429, {'error': {'code': 'too_many_requests',
                                                  'message': 'Mạng của bạn đang mở quá nhiều yêu cầu cùng lúc'}})
            if not self._host_ok():
                return self._send(421, {'error': {'code': 'bad_host', 'message': 'Host không hợp lệ'}})
            if method != 'GET' and not self._origin_ok():
                return self._send(403, {'error': {'code': 'bad_origin', 'message': 'Nguồn yêu cầu không hợp lệ'}})
            u = urlparse(self.path)
            self.q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            if path.startswith('/api/v1/'):
                return self._v1(method, path[7:])
            if path.startswith('/api/'):
                return self._api(method, path[4:])
            if method != 'GET':
                return self._send(405, {'error': {'code': 'method', 'message': 'Không hỗ trợ'}})
            return self._static(path)
        except Problem as p:
            try:
                self._error(p)
            except _DISCONNECTS:
                self.close_connection = True
        except BadParam:
            try:
                self._error(Problem(400, 'bad_value', 'Giá trị gửi lên không đúng kiểu'))
            except _DISCONNECTS:
                self.close_connection = True
        except _DISCONNECTS:                       # client went away / stalled: nothing to answer, nothing to log
            self.close_connection = True
        except Exception as exc:
            if __import__('os').environ.get('SHIELD_DEBUG') == '1':
                traceback.print_exc()
            _log_crash(exc)
            try:
                self._send(500, {'error': {'code': 'internal_error', 'message': 'Lỗi máy chủ'}})
            except Exception:
                pass

    # ---------------------------------------------------------------------------------------------- static
    def _static(self, path):
        if path in ('/', '/shield'):
            return self._send(302, b'', headers={'Location': '/shield/'})
        if path in WEB_FILES:
            return self._file(config.WEB_DIR / path.lstrip('/'), path.lstrip('/'), inline=True, ctype='text/css; charset=utf-8')
        if path.startswith('/fonts/') and re.fullmatch(r'/fonts/[a-z0-9-]+\.woff2', path):
            p = config.WEB_DIR / 'fonts' / path.rsplit('/', 1)[1]
            if p.is_file():
                return self._send(200, p.read_bytes(), 'font/woff2', {'Cache-Control': 'max-age=86400'})
        if path == '/shield/' or path == '/shield/index.html':
            page = (config.STATIC_DIR / 'index.html').read_bytes()
            # telemetry.js reads where to send from these (empty: nothing is sent)
            page = page.replace(b'<meta name="shield-telemetry" content="">',
                                b'<meta name="shield-telemetry" content="%s"><meta name="shield-version" content="%s">'
                                % (html_escape(config.TELEMETRY_ORIGIN).encode(), html_escape(VERSION).encode()), 1)
            return self._send(200, page, 'text/html; charset=utf-8')
        m = re.fullmatch(r'/shield/assets/([a-z0-9-]+\.(css|js|svg))', path)
        if m:
            p = config.STATIC_DIR / m.group(1)
            if p.is_file():
                ct = {'css': 'text/css; charset=utf-8', 'js': 'text/javascript; charset=utf-8', 'svg': 'image/svg+xml'}[m.group(2)]
                return self._send(200, p.read_bytes(), ct)
        if path == '/healthz':
            return self._send(200, {'ok': True, 'version': VERSION})
        self._send(404, {'error': {'code': 'not_found', 'message': 'Không tìm thấy'}})

    # ---------------------------------------------------------------------------------------------- UI API
    def _rate(self, key, limit):
        need(_UI_RATE.hit(key, limit), 429, 'rate_limited', 'Quá nhiều yêu cầu, thử lại sau một phút')

    def _text_cap(self, ctx):
        """JSON body cap for routes that carry a document text: the plan's characters, \\u-escaped, plus room."""
        return plans.quota(ctx.plan, 'protect.max_chars') * 6 + config.JSON_MAX

    def _api(self, method, p):
        self._rate('ip:' + self._client_ip(), config.UI_PER_MINUTE_IP)
        L = config.JSON_LOGIN_MAX
        cookie = lambda token: {'Set-Cookie': 'shield_session=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d%s'
                                % (token, config.SESSION_SECONDS, '; Secure' if self._public() else '')}
        secure = '; Secure' if self._public() else ''
        no_nonce = ('Set-Cookie', 'shield_vfe_nonce=; HttpOnly; SameSite=Strict; Path=/api/; Max-Age=0' + secure)
        if method == 'POST' and p == '/login/start':      # e-mail sign-in, step 1: mail a 6-digit code
            ip = self._client_ip()
            SVC.rate_limit('login:' + ip, config.LOGIN_PER_MINUTE)
            b = self._json(L)
            return self._send(200, SVC.start_email_login(b.get('email'), ip=ip, turnstile=b.get('turnstile')))
        if method == 'POST' and p == '/login/verify':     # step 2: the code opens a session
            ip = self._client_ip()
            SVC.rate_limit('login:' + ip, config.LOGIN_PER_MINUTE)
            b = self._json(L)
            token, csrf = SVC.verify_email_login(b.get('email'), b.get('code'), ip=ip, guest_token=self._cookie('shield_session'))
            return self._send(200, {'ok': True, 'csrf': csrf}, headers=cookie(token))
        if method == 'POST' and p == '/session/guest':   # no e-mail: start as a guest (plans 'guest')
            s = SVC.session(self._cookie('shield_session'))
            if s:
                return self._send(200, {'ok': True, 'csrf': s['csrf'], 'guest': bool(s.get('guest'))})
            token, csrf = SVC.guest_session(ip=self._client_ip())
            return self._send(200, {'ok': True, 'csrf': csrf, 'guest': True}, headers=cookie(token))
        if method == 'GET' and p == '/vfe/nonce':        # plan sync, step 1: a nonce the VFE token must carry back
            need(config.VFE_PUBLIC_KEY and config.AUTH == 'email', 404, 'not_found', 'Chưa bật đồng bộ với tài khoản VFE')
            SVC.rate_limit('vfe:' + self._client_ip(), config.LOGIN_PER_MINUTE)
            import secrets as _secrets
            n = _secrets.token_urlsafe(24)
            return self._send(200, {'nonce': n, 'endpoint': config.VFE_ORIGIN + '/api/pro/shield/token'},
                              headers={'Set-Cookie': 'shield_vfe_nonce=%s; HttpOnly; SameSite=Strict; Path=/api/; Max-Age=%d%s'
                                       % (n, config.VFE_NONCE_SECONDS, secure)})
        if method == 'POST' and p == '/login/vfe':       # step 3: the signed token opens a session (no code)
            ip = self._client_ip()
            SVC.rate_limit('login:' + ip, config.LOGIN_PER_MINUTE)
            token, csrf, plan = SVC.vfe_login(self._json(L).get('token'), self._cookie('shield_vfe_nonce'), ip=ip,
                                              guest_token=self._cookie('shield_session'))
            return self._send(200, {'ok': True, 'csrf': csrf, 'plan': plan}, headers=[('Set-Cookie', cookie(token)['Set-Cookie']), no_nonce])
        if method == 'GET' and p == '/session':          # lets the page decide login vs app without a 401 in the console
            if not SVC.session(self._cookie('shield_session')):
                if config.OPEN_DEMO:
                    token = SVC.open_demo_session(ip=self._client_ip())   # no accounts: a sandbox workspace per browser
                    return self._send(200, {'authenticated': True, 'open_demo': True, 'auth': 'open'}, headers=cookie(token))
                if config.AUTH == 'off':
                    token = SVC.local_session()           # sign-in off on this machine: open as the local user
                    return self._send(200, {'authenticated': True, 'auth': 'off'}, headers=cookie(token))
            s = SVC.session(self._cookie('shield_session'))
            return self._send(200, {'authenticated': bool(s), 'open_demo': config.OPEN_DEMO, 'auth': config.AUTH,
                                    'guest': bool(s and s.get('guest')),
                                    'guest_access': config.AUTH == 'email' and config.GUEST_ACCESS,
                                    'vfe': {'enabled': bool(config.VFE_PUBLIC_KEY) and config.AUTH == 'email',
                                            'origin': config.VFE_ORIGIN, 'lookup': SVC.vfe_lookup_on()},
                                    'vfe_sync_due': config.AUTH == 'email' and SVC.vfe_sync_due(s),
                                    'turnstile': config.TURNSTILE_SITEKEY if config.TURNSTILE_SECRET else ''})
        if (config.OPEN_DEMO or config.AUTH == 'off') and p == '/logout':
            raise Problem(404, 'not_found', 'Máy chủ này không dùng đăng nhập')
        write = method != 'GET'
        ctx = self._ctx(write=write)
        self._rate('s:' + ctx.session['token_hash'], config.UI_PER_MINUTE_SESSION)
        R = self._route
        T = self._text_cap(ctx)
        if method == 'GET':
            if p == '/me':
                return self._send(200, dict(SVC.me(ctx), csrf=ctx.session['csrf']))
            if p == '/overview':
                return self._send(200, SVC.overview(ctx))
            if p == '/fonts':
                return self._send(200, SVC.fonts(ctx))
            if p == '/jobs':
                return self._send(200, SVC.jobs(ctx, as_int(self.q.get('limit'), 1, 200, 'limit 1-200', 30)))
            if p == '/documents':
                return self._send(200, SVC.documents(ctx, self.q.get('q', ''), self.q.get('archived') == '1'))
            if p == '/releases':
                return self._send(200, SVC.releases(ctx, self.q.get('document'), self.q.get('batch'), self.q.get('status'),
                                                    self.q.get('q', ''), self.q.get('limit'), self.q.get('offset')))
            if p == '/releases/export.csv':
                return self._send(200, SVC.export_releases_csv(ctx, self.q.get('document')), 'text/csv; charset=utf-8',
                                  {'Content-Disposition': 'attachment; filename="ban-phat-hanh.csv"'})
            if p == '/batches':
                return self._send(200, SVC.batches(ctx))
            if p == '/lookup':
                return self._send(200, SVC.lookup(ctx, self.q.get('id', '')))
            if p == '/verifications':
                return self._send(200, SVC.verifications(ctx))
            if p == '/activity':
                return self._send(200, SVC.activity(ctx, self.q.get('limit'), as_int(self.q.get('before'), 0, 2 ** 62, 'before', 0) or None))
            if p == '/keys':
                return self._send(200, SVC.list_api_keys(ctx))
            if p == '/billing/ledger':
                return self._send(200, SVC.ledger(ctx))
            m = R(p, r'/uploads/(UPL-[\w-]+)')
            if m:
                return self._send(200, SVC.upload(ctx, m[0]))
            m = R(p, r'/jobs/(JOB-[\w-]+)')
            if m:
                return self._send(200, SVC.job(ctx, m[0]))
            m = R(p, r'/documents/(DOC-[\w-]+)')
            if m:
                return self._send(200, SVC.document(ctx, m[0]))
            m = R(p, r'/versions/(VER-[\w-]+)/text')
            if m:
                return self._send(200, SVC.version_text(ctx, m[0]))
            m = R(p, r'/releases/(CPY-[\w-]+)')
            if m:
                return self._send(200, SVC.release(ctx, m[0]))
            m = R(p, r'/releases/(CPY-[\w-]+)/file')
            if m:
                path, name = SVC.release_file(ctx, m[0])
                return self._file(path, name, ctype='application/pdf')
            m = R(p, r'/batches/(BAT-[\w-]+)')
            if m:
                return self._send(200, SVC.batch(ctx, m[0]))
            m = R(p, r'/batches/(BAT-[\w-]+)/zip')
            if m:
                fh, size, name = SVC.batch_zip(ctx, m[0])
                self._tmp.append(fh)
                return self._file(None, name, ctype='application/zip', fh=fh, length=size)
            m = R(p, r'/verifications/(VFY-[\w-]+)')
            if m:
                return self._send(200, SVC.verification(ctx, m[0]))
            m = R(p, r'/artifacts/(ART-[\w-]+)')
            if m:
                return self._artifact(ctx, m[0])
            m = R(p, r'/fonts/(FNT-[\w-]+)/preview')
            if m:
                path = SVC.font_preview(ctx, m[0])
                with open(path, 'rb') as f:
                    return self._stream(f, os.fstat(f.fileno()).st_size, 'font/ttf', {'Cache-Control': 'private, max-age=86400'})
        elif method == 'POST':
            if p == '/logout':
                SVC.logout(ctx.session['token_hash'])
                return self._send(200, {'ok': True}, headers={'Set-Cookie': 'shield_session=; Path=/; Max-Age=0; SameSite=Strict'})
            if p == '/workspace/switch':
                SVC.switch_workspace(ctx.session['token_hash'], ctx.user_id, self._json(L).get('workspace_id'))
                return self._send(200, {'ok': True})
            if p == '/fonts':
                SVC.precheck_upload(ctx, 'font', self._content_length())
                f, files = self._form(config.MAX_FONT_BYTES)
                need('file' in files, 400, 'no_file', 'Chọn tệp font')
                return self._send(202, SVC.add_font(ctx, files['file'][0], files['file'][1], f.get('licence_ack') == '1'))
            if p == '/uploads':
                SVC.precheck_upload(ctx, 'document', self._content_length())
                f, files = self._form(config.MAX_DOC_BYTES)
                need('file' in files, 400, 'no_file', 'Chọn tệp')
                return self._send(202, SVC.upload_document(ctx, files['file'][0], files['file'][1]))
            if p == '/protect':
                return self._send(202, SVC.protect(ctx, self._json(T)))
            if p == '/protect/batch':
                return self._send(202, SVC.protect_batch(ctx, self._json()))
            if p == '/documents':
                return self._send(202, SVC.create_document(ctx, self._json(T)))
            if p == '/releases/csv':
                f, files = self._form(config.MAX_CSV_BYTES)
                need('file' in files, 400, 'no_file', 'Chọn tệp CSV')
                return self._send(200, SVC.parse_csv(ctx, files['file'][1]))
            if p == '/verify':
                SVC.precheck_upload(ctx, 'evidence', self._content_length())
                f, files = self._form(config.MAX_DOC_BYTES)
                need('file' in files, 400, 'no_file', 'Chọn tệp nghi vấn')
                pages = [min(int(x[:6]), config.MAX_PDF_PAGES) - 1 for x in re.findall(r'\d+', f.get('pages', '1'))][:8] or [0]
                return self._send(202, SVC.verify(ctx, f.get('version_id', ''), files['file'][0], files['file'][1], pages))
            if p == '/settings':
                return self._send(200, SVC.update_settings(ctx, self._json()))
            if p == '/billing/plan':
                return self._send(200, SVC.sandbox_plan(ctx, self._json().get('plan')))
            if p == '/vfe/sync':                       # step 3 for someone already signed in: refresh the tier
                SVC.rate_limit('login:' + self._client_ip(), config.LOGIN_PER_MINUTE)
                SVC.rate_limit('vfe_sync:' + ctx.user_id, 6)   # a server lookup costs a call to vietfont.vn
                out = SVC.vfe_sync(ctx, self._json(L).get('token'), self._cookie('shield_vfe_nonce'))
                return self._send(200, out, headers=[no_nonce])
            if p == '/billing/trial':
                return self._send(200, SVC.start_trial(ctx, ip=self._client_ip()))
            if p == '/billing/credits':
                return self._send(200, SVC.sandbox_credits(ctx, self._json().get('amount', 0)))
            if p == '/keys':
                return self._send(201, SVC.create_api_key(ctx, self._json().get('name')))
            if p == '/backup':
                return self._send(200, SVC.backup(ctx))
            m = R(p, r'/keys/(KEY-[\w-]+)/revoke')
            if m:
                SVC.revoke_api_key(ctx, m[0])
                return self._send(200, {'ok': True})
            m = R(p, r'/jobs/(JOB-[\w-]+)/cancel')
            if m:
                SVC.cancel_job(ctx, m[0])
                return self._send(200, {'ok': True})
            m = R(p, r'/documents/(DOC-[\w-]+)/versions')
            if m:
                return self._send(202, SVC.new_version(ctx, m[0], self._json(T)))
            m = R(p, r'/documents/(DOC-[\w-]+)/archive')
            if m:
                SVC.archive_document(ctx, m[0], self._json().get('archived', True))
                return self._send(200, {'ok': True})
            m = R(p, r'/documents/(DOC-[\w-]+)/current')
            if m:
                SVC.set_current_version(ctx, m[0], self._json().get('version_id'))
                return self._send(200, {'ok': True})
            m = R(p, r'/versions/(VER-[\w-]+)/releases')
            if m:
                b = self._json(config.JSON_RECIPIENTS_MAX)
                key = self.headers.get('Idempotency-Key') or b.get('idempotency_key')
                return self._send(202, SVC.idempotent(ctx, key, 'issue:' + m[0], b.get('recipients'),
                                                      lambda: SVC.issue(ctx, m[0], b.get('recipients') or [], b.get('source', 'ui'))))
            m = R(p, r'/releases/(CPY-[\w-]+)/delivered')
            if m:
                SVC.mark_delivered(ctx, m[0])
                return self._send(200, {'ok': True})
            m = R(p, r'/releases/(CPY-[\w-]+)/withdraw')
            if m:
                SVC.withdraw(ctx, m[0])
                return self._send(200, {'ok': True})
        elif method == 'DELETE':
            m = R(p, r'/fonts/(FNT-[\w-]+)')
            if m:
                SVC.delete_font(ctx, m[0])
                return self._send(200, {'ok': True})
        raise Problem(404, 'not_found', 'Không tìm thấy')

    @staticmethod
    def _route(p, rx):
        m = re.fullmatch(rx, p)
        return m.groups() if m else None

    def _content_length(self):
        raw = (self.headers.get('Content-Length') or '0').strip()
        return int(raw) if raw.isdigit() and len(raw) < 16 else 0

    def _artifact(self, ctx, aid):
        a, path = SVC.artifact(ctx, aid)
        inline = self.q.get('inline') == '1'
        if a['kind'] == 'html':
            # preview in a sandboxed frame: no script runs, nothing remote loads
            return self._file(path, a['filename'], inline=inline, ctype='text/html; charset=utf-8', csp=PREVIEW_CSP)
        ct = {'pdf': 'application/pdf', 'png': 'image/png'}.get(a['kind'], 'application/octet-stream')
        SVC.log(ctx, 'artifact.download' if not inline else 'artifact.view', 'artifact', aid)
        return self._file(path, a['filename'], inline=inline and a['kind'] in ('png', 'pdf'), ctype=ct)

    # ---------------------------------------------------------------------------------------------- public API v1
    def _v1(self, method, p):
        ctx = self._api_ctx()
        R = self._route
        T = self._text_cap(ctx)
        key = self.headers.get('Idempotency-Key')
        if method == 'GET':
            if p == '/fonts':
                return self._send(200, [{k: f[k] for k in ('id', 'family', 'style', 'bundled', 'vn_ok')} for f in SVC.fonts(ctx)])
            m = R(p, r'/jobs/(JOB-[\w-]+)')
            if m:
                j = SVC.job(ctx, m[0])
                return self._send(200, {k: j[k] for k in ('id', 'kind', 'status', 'progress', 'stage', 'result', 'error', 'created', 'finished')})
            m = R(p, r'/artifacts/(ART-[\w-]+)')
            if m:
                a, path = SVC.artifact(ctx, m[0])
                SVC.log(ctx, 'artifact.download', 'artifact', m[0])
                return self._file(path, a['filename'], ctype={'pdf': 'application/pdf', 'html': 'text/html; charset=utf-8',
                                                             'png': 'image/png'}.get(a['kind']), csp=PREVIEW_CSP)
            m = R(p, r'/releases/(CPY-[\w-]+)/file')
            if m:
                path, name = SVC.release_file(ctx, m[0])
                return self._file(path, name, ctype='application/pdf')
            m = R(p, r'/releases/(CPY-[\w-]+)')
            if m:
                r = SVC.release(ctx, m[0])
                return self._send(200, {k: r[k] for k in ('id', 'document_id', 'version_id', 'recipient_ref', 'order_ref', 'amount',
                                                          'status', 'artifact_id', 'issued')})
        elif method == 'POST':
            need(key, 400, 'idempotency_key_required', 'Cần header Idempotency-Key cho mọi yêu cầu tạo mới')
            b = self._json(config.JSON_RECIPIENTS_MAX if p.endswith('/releases') else T)
            if p == '/protect':
                body = {'source': {'text': b.get('text')}, 'font_id': b.get('font_id'), 'outputs': b.get('outputs') or ['pdf'],
                        'title': b.get('title')}
                return self._send(202, SVC.idempotent(ctx, key, 'v1:protect', body, lambda: SVC.protect(ctx, body)))
            if p == '/documents':
                body = {'title': b.get('title'), 'source': {'text': b.get('text')}, 'font_id': b.get('font_id')}
                return self._send(202, SVC.idempotent(ctx, key, 'v1:documents', body, lambda: SVC.create_document(ctx, body)))
            m = R(p, r'/documents/(DOC-[\w-]+)/releases')
            if m:
                d = SVC.document(ctx, m[0])
                vid = b.get('version_id') or d['current_version']
                need(vid, 409, 'version_not_ready', 'Tài liệu chưa có phiên bản sẵn sàng')
                need(isinstance(vid, str) and any(x['id'] == vid for x in d.get('versions') or []), 404, 'not_found',
                     'Phiên bản này không thuộc tài liệu %s' % m[0])
                return self._send(202, SVC.idempotent(ctx, key, 'v1:issue:' + vid, b.get('recipients'),
                                                      lambda: SVC.issue(ctx, vid, b.get('recipients') or [], 'api')))
        raise Problem(404, 'not_found', 'Không có trong API v1 (đối chiếu không mở qua API)')


def _size_text(n):
    return '%d MB' % (n // 2 ** 20) if n >= 2 ** 20 else '%d KB' % max(1, n // 1024)


def _parse_multipart(rfile, length, boundary, file_cap, keep):
    """Stream-parse a multipart body of `length` bytes. Returns ({field: str}, {name: (filename, file, size)}).
    Files go to SpooledTemporaryFile (memory up to 256 KB, then disk); a file over `file_cap`, a field over
    MULTIPART_FIELD_MAX, more than 8 parts or part headers over 8 KB end the request with 413 / 400."""
    delim = b'\r\n--' + boundary
    buf = b'\r\n'                     # so the first boundary matches like the others
    left = length
    fields, files = {}, {}

    def more():
        nonlocal buf, left
        need(left > 0, 400, 'bad_form', 'Biểu mẫu không hợp lệ (thiếu phần kết)')
        chunk = rfile.read(min(65536, left))
        need(chunk, 400, 'short_body', 'Dữ liệu gửi không đủ')
        left -= len(chunk)
        buf += chunk

    while True:                            # preamble up to the first boundary
        i = buf.find(delim)
        if i >= 0:
            buf = buf[i + len(delim):]
            break
        need(len(buf) <= 8192, 400, 'bad_form', 'Biểu mẫu không hợp lệ')
        more()
    parts = 0
    while True:
        while len(buf) < 2:
            more()
        if buf[:2] == b'--':               # closing boundary: drain the epilogue
            while left > 0:
                chunk = rfile.read(min(65536, left))
                need(chunk, 400, 'short_body', 'Dữ liệu gửi không đủ')
                left -= len(chunk)
            return fields, files
        parts += 1
        need(parts <= 8, 400, 'bad_form', 'Biểu mẫu có quá nhiều phần')
        while b'\r\n\r\n' not in buf:
            need(len(buf) <= 8192, 400, 'bad_form', 'Phần đầu của biểu mẫu quá dài')
            more()
        head, buf = buf.split(b'\r\n\r\n', 1)
        name = filename = None
        for line in head.split(b'\r\n'):
            if line.lower().startswith(b'content-disposition:'):
                txt = line.decode('utf-8', 'replace')
                m = re.search(r';\s*name="([^"]*)"', txt)
                name = m.group(1) if m else None
                m = re.search(r';\s*filename="([^"]*)"', txt)
                filename = m.group(1) if m else None
        if filename is not None:
            sink = tempfile.SpooledTemporaryFile(max_size=256 * 1024)
            keep.append(sink)
            cap = file_cap
        else:
            sink = io.BytesIO()
            cap = config.MULTIPART_FIELD_MAX
        size = 0
        while True:
            i = buf.find(delim)
            if i >= 0:
                piece, buf = buf[:i], buf[i + len(delim):]
            else:
                cut = max(0, len(buf) - len(delim))
                piece, buf = buf[:cut], buf[cut:]
            size += len(piece)
            need(size <= cap, 413, 'too_large', 'Tệp quá lớn (tối đa %s)' % _size_text(cap))
            sink.write(piece)
            if i >= 0:
                break
            more()
        if not name:
            continue
        if filename is not None:
            files[name] = (filename, sink, size)
        else:
            fields[name] = sink.getvalue().decode('utf-8', 'replace')


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, *a, **k):
        self._slots = threading.BoundedSemaphore(config.MAX_CONNECTIONS)
        self._peers, self._peers_lock = {}, threading.Lock()
        super().__init__(*a, **k)

    def _peer_enter(self, addr):
        if _tunnel_peer(addr):
            return True
        with self._peers_lock:
            n = self._peers.get(addr, 0)
            if n >= config.MAX_CONNECTIONS_PER_PEER:
                return False
            self._peers[addr] = n + 1
        return True

    def _peer_leave(self, addr):
        if _tunnel_peer(addr):
            return
        with self._peers_lock:
            n = self._peers.get(addr, 1) - 1
            if n > 0:
                self._peers[addr] = n
            else:
                self._peers.pop(addr, None)

    def process_request(self, request, client_address):
        # one thread per connection, at most MAX_CONNECTIONS (and MAX_CONNECTIONS_PER_PEER per socket address): a
        # flood of open connections is refused at once instead of growing threads without bound
        if not self._peer_enter(client_address[0]):
            self.shutdown_request(request)
            return
        if not self._slots.acquire(blocking=False):
            self._peer_leave(client_address[0])
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            self._peer_leave(client_address[0])
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()
            self._peer_leave(client_address[0])

    def handle_error(self, request, client_address):
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, _DISCONNECTS):        # aborted / reset / stalled clients: not worth a log line each
            return
        if exc is not None:
            _log_crash(exc)

    def server_bind(self):
        import os
        import socket
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def build():
    global SVC
    config.ensure_dirs()
    db = DB(config.data_dir() / 'db' / 'shield.sqlite')
    def plan_of(ws):                                  # the tier in force now, trial included
        return plans.effective_row(db.one('SELECT plan, trial_until, vfe_plan, vfe_until, guest FROM workspaces WHERE id=?', (ws,)))
    runner = Runner(db, plan_of)
    SVC = Service(db, runner)
    handlers.install(SVC)
    runner.start()

    def maintenance():
        while True:
            for task in (SVC.purge_auth_rows, SVC.purge_expired_contacts, SVC.cleanup_uploads, SVC.purge_old_rows,
                         SVC.expire_files):
                try:                                  # one failing task must not skip the others
                    task()
                except Exception:
                    pass
            time.sleep(3600)
    threading.Thread(target=maintenance, name='shield-maint', daemon=True).start()
    return SVC


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog='python -m shield.app')
    ap.add_argument('--port', type=int, default=config.PORT)
    a = ap.parse_args(argv)
    if config.AUTH not in ('off', 'email'):
        raise SystemExit('SHIELD_AUTH phải là off hoặc email')
    if config.AUTH == 'off' and not config.LOOPBACK:
        raise SystemExit('SHIELD_AUTH=off chỉ dùng được khi máy chủ nghe trên 127.0.0.1')
    if config.AUTH == 'email' and not config.MAIL_READY and not config.OPEN_DEMO:
        raise SystemExit('Đăng nhập bằng email cần SHIELD_MAIL_FROM và RESEND_API_KEY hoặc BREVO_API_KEY '
                         '(hoặc SHIELD_MAIL_CONSOLE=1 khi thử trên máy)')
    if config.MAIL_CONSOLE and not config.LOOPBACK:
        raise SystemExit('SHIELD_MAIL_CONSOLE=1 chỉ dùng được khi máy chủ nghe trên 127.0.0.1')
    build()
    srv = Server((config.HOST, a.port), Handler)
    mode = 'xem thử mở' if config.OPEN_DEMO else ('không đăng nhập (máy này)' if config.AUTH == 'off' else 'đăng nhập bằng email')
    print('VFE Shield %s: http://127.0.0.1:%d/shield/  (dữ liệu: %s, %s)' % (VERSION, a.port, config.data_dir(), mode), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
