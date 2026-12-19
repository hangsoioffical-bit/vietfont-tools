"""VFE Shield: fixes for the redteam1 findings on the app server (shield/app).

    python -m pytest tests/test_shield_hardening.py -q

One test (or a few) per finding, numbered as in the red-team report:
 #2  multipart streamed to temporary files, per-route caps on Content-Length, a large-body slot limit
 #3  mail budget (day / month) with an alert, per-network mail limits (hour / day), failed sends count
 #4  slowloris: one deadline for the headers and one for the body (minimum rate), requests per address, sockets per peer
 #5 / #13  JSON caps checked before a byte is read; chunked refused
 #6  no font subsetting in the server for uploaded fonts
 #7 / #14  light lane one job per workspace, memory budget before a launch, PDF audit stops early
 #8  font files deleted, stored-bytes quota, disk-low refusal, artifacts / evidence expire, backups limited and rotated
 #9  Trace issuing: estimated time against the plan's job time, copies per day, partial results kept
 #10 wrong codes counted per (address, network): an attacker cannot lock a victim out
 #11 UI rate limits, download / export activity at most once an hour, old rows purged
 #12 jobs(status, created) index, finished jobs purged
 #15 disposable addresses refused, Turnstile when configured, Free allowance per network
 #16 lone surrogates answered with 400 (no empty reply), control characters dropped before any quota
 #17 disconnects are not crashes, errors.log rotates
No engine job is started.
"""
import io
import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from shield.app import config, jobs, plans, server, service
from shield.app.service import Problem


class Client:
    def __init__(self, port, ip):
        self.base = 'http://127.0.0.1:%d' % port
        self.port, self.ip, self.jar, self.csrf = port, ip, {}, ''

    def headers(self, method='GET'):
        h = {'Origin': self.base, 'X-Test-IP': self.ip}
        if self.jar:
            h['Cookie'] = '; '.join('%s=%s' % kv for kv in self.jar.items())
        if self.csrf and method != 'GET':
            h['X-CSRF'] = self.csrf
        return h

    def req(self, method, path, body=None, raw=None, ctype='application/json'):
        h = self.headers(method)
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
        if data is not None:
            h['Content-Type'] = ctype
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            resp = urllib.request.urlopen(r, timeout=30)
            status = resp.status
        except urllib.error.HTTPError as e:
            resp, status = e, e.code
        for sc in resp.headers.get_all('Set-Cookie') or []:
            k, _, v = sc.split(';')[0].partition('=')
            if 'Max-Age=0' in sc:
                self.jar.pop(k, None)
            else:
                self.jar[k] = v
        out = resp.read()
        try:
            out = json.loads(out) if out else None
        except ValueError:
            pass
        if isinstance(out, dict) and out.get('csrf'):
            self.csrf = out['csrf']
        return status, out

    def guest(self):
        s, r = self.req('POST', '/api/session/guest')
        assert s == 200, (s, r)
        s, r = self.req('GET', '/api/me')
        self.csrf = r['csrf']
        return r


def raw_send(port, head: bytes, body=b'', wait=5.0):
    """Send raw bytes, return (status, seconds until the server answered or closed)."""
    s = socket.create_connection(('127.0.0.1', port), timeout=wait)
    t = time.monotonic()
    try:
        s.sendall(head + body)
        data = b''
        while True:
            try:
                c = s.recv(65536)
            except (ConnectionError, socket.timeout):
                break
            if not c:
                break
            data += c
            if b'\r\n\r\n' in data:
                break
        status = int(data.split(b' ', 2)[1]) if data.startswith(b'HTTP/') else None
        return status, time.monotonic() - t, data
    finally:
        s.close()


class cfg:
    def __init__(self, **kw):
        self.kw, self.saved = kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.saved[k] = getattr(config, k)
            setattr(config, k, v)
        server.SVC.db.run('DELETE FROM login_attempts')
        server._UI_RATE.hits.clear()

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(config, k, v)
        server.SVC.db.run('DELETE FROM login_attempts')
        server._UI_RATE.hits.clear()


class HardeningTest(unittest.TestCase):
    SAVE = ('AUTH', 'GUEST_ACCESS', 'SANDBOX_BILLING', 'GUEST_PER_IP_HOUR', 'GUEST_PER_IP_DAY', 'GUEST_PER_HOUR',
            'SIGNUPS_PER_IP_DAY', 'LOGIN_PER_MINUTE', 'TURNSTILE_SECRET', 'TURNSTILE_SITEKEY')

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix='shield_hard_test_'))
        cls.old_env = os.environ.get('SHIELD_DATA')
        os.environ['SHIELD_DATA'] = str(cls.tmp)
        cls.old_cfg = {k: getattr(config, k) for k in cls.SAVE}
        config.AUTH, config.GUEST_ACCESS, config.SANDBOX_BILLING = 'email', True, False
        for k in ('GUEST_PER_IP_HOUR', 'GUEST_PER_IP_DAY', 'GUEST_PER_HOUR', 'SIGNUPS_PER_IP_DAY', 'LOGIN_PER_MINUTE'):
            setattr(config, k, 10 ** 6)
        from shield.app import mailer
        cls.mailbox, cls.old_send = {}, mailer.send_login_code
        mailer.send_login_code = lambda to, code: cls.mailbox.__setitem__(to, code) or True
        cls.old_ip = server.Handler._client_ip
        server.Handler._client_ip = lambda self: self.headers.get('X-Test-IP') or self.client_address[0]
        config.ensure_dirs()
        server.build()
        cls.svc = server.SVC
        cls.svc.runner.stop.set()               # nothing queued here may start an engine job
        cls.httpd = server.Server(('127.0.0.1', 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.svc.db.close_all()
        from shield.app import mailer
        mailer.send_login_code = cls.old_send
        server.Handler._client_ip = cls.old_ip
        for k, v in cls.old_cfg.items():
            setattr(config, k, v)
        if cls.old_env is None:
            os.environ.pop('SHIELD_DATA', None)
        else:
            os.environ['SHIELD_DATA'] = cls.old_env
        shutil.rmtree(cls.tmp, ignore_errors=True)

    _n = 0

    def client(self):
        HardeningTest._n += 1
        return Client(self.port, '10.7.%d.%d' % (self._n // 250, self._n % 250 + 1))

    def start(self, c, email):
        s, r = c.req('POST', '/api/login/start', {'email': email})
        return s, (r.get('error') or {}).get('code') if isinstance(r, dict) else r

    def ctx(self, plan='max', ip='10.0.0.9', guest=False, ws=None):
        ws = ws or self.svc.create_workspace('T', plan)
        return service.Ctx('U-test', ws, 'owner', plan, ip=ip, guest=guest)

    # ------------------------------------------------------------------ #5 / #13 body caps before reading
    def test_json_cap_checked_before_reading(self):
        head = (b'POST /api/login/start HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n'
                b'Content-Type: application/json\r\nContent-Length: 50000000\r\n\r\n' % (self.port, self.port))
        status, took, data = raw_send(self.port, head)          # no body sent: the answer must not wait for it
        self.assertEqual(status, 413)
        self.assertLess(took, 3)

    def test_login_body_cap_is_small(self):
        c = self.client()
        s, r = c.req('POST', '/api/login/start', raw=b'{"email": "' + b'a' * (config.JSON_LOGIN_MAX + 10) + b'"}')
        self.assertEqual((s, r['error']['code']), (413, 'too_large'))

    def test_chunked_refused(self):
        head = (b'POST /api/login/start HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n'
                b'Transfer-Encoding: chunked\r\nContent-Type: application/json\r\n\r\n' % (self.port, self.port))
        status, took, _ = raw_send(self.port, head, b'2\r\n{}\r\n0\r\n\r\n')
        self.assertEqual(status, 411)

    def test_deep_json_is_400(self):
        c = self.client()
        s, r = c.req('POST', '/api/login/start', raw=b'[' * 7000 + b']' * 7000)
        self.assertEqual(s, 400)

    # ------------------------------------------------------------------ #16 lone surrogate
    def test_lone_surrogate_answered(self):
        c = self.client()
        s, r = c.req('POST', '/api/login/start', raw=b'{"email": "\\ud800@a.vn"}')
        self.assertEqual((s, r['error']['code']), (400, 'bad_text'))
        c.guest()
        s, r = c.req('POST', '/api/protect', raw=b'{"source": {"text": "Xin ch\\udc00o"}, "outputs": ["pdf"]}')
        self.assertEqual((s, r['error']['code']), (400, 'bad_text'))
        self.assertEqual(self.svc.usage_get(c.req('GET', '/api/me')[1]['workspace']['id'], 'protect'), 0)

    def test_error_reply_survives_unencodable_text(self):
        # the reply encoder replaces what UTF-8 cannot hold instead of dropping the connection
        h = server.Handler.__new__(server.Handler)
        sent = []
        h._headers_out = lambda status, n, *a, **k: sent.append((status, n))
        h.command = 'POST'
        h.wfile = io.BytesIO()
        h._send(400, {'error': {'message': 'x\ud800y'}})
        self.assertEqual(sent[0][0], 400)
        self.assertIn(b'x?y', h.wfile.getvalue())

    def test_control_characters_dropped(self):
        self.assertEqual(self.svc.paragraphs_from_text('Xin\x00 ch\x1bào\x85'), ['Xin chào'])

    # ------------------------------------------------------------------ #4 slowloris
    def test_header_deadline(self):
        with cfg(HEADER_SECONDS=1):
            s = socket.create_connection(('127.0.0.1', self.port), timeout=6)
            t = time.monotonic()
            s.sendall(b'GET /healthz HTTP/1.1\r\n')
            closed = False
            try:
                for _ in range(20):                     # one header line every 0.3 s: each read is quick, the whole is not
                    s.sendall(b'X-A: b\r\n')
                    time.sleep(0.3)
            except (ConnectionError, OSError):
                closed = True
            if not closed:
                try:
                    closed = s.recv(10) == b''
                except (ConnectionError, OSError):
                    closed = True
            s.close()
            self.assertTrue(closed)
            self.assertLess(time.monotonic() - t, 5)

    def test_body_deadline(self):
        with cfg(BODY_GRACE_SECONDS=1, BODY_MIN_RATE=10 ** 9):
            head = (b'POST /api/login/start HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n'
                    b'Content-Type: application/json\r\nContent-Length: 1000\r\n\r\n' % (self.port, self.port))
            status, took, _ = raw_send(self.port, head, b'{"email": ', wait=8)
            self.assertIsNone(status)                    # dropped, not answered
            self.assertLess(took, 4)

    def test_requests_in_progress_per_address(self):
        with cfg(MAX_ACTIVE_PER_IP=1, BODY_GRACE_SECONDS=5):
            hold = socket.create_connection(('127.0.0.1', self.port), timeout=8)
            hold.sendall(b'POST /api/login/start HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n'
                         b'X-Test-IP: 10.66.0.1\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n{' % (self.port, self.port))
            time.sleep(0.3)
            try:
                same = Client(self.port, '10.66.0.1')
                other = Client(self.port, '10.66.0.2')
                s, r = same.req('GET', '/api/session')
                self.assertEqual((s, r['error']['code']), (429, 'too_many_requests'))
                self.assertEqual(other.req('GET', '/api/session')[0], 200)
                self.assertEqual(same.req('GET', '/healthz')[0], 200)          # health checks are never refused
            finally:
                hold.close()
            time.sleep(5.5)
            self.assertEqual(same.req('GET', '/api/session')[0], 200)          # the slot came back

    def test_sockets_per_peer(self):
        with cfg(MAX_CONNECTIONS_PER_PEER=2, TRUST_PROXY='', PUBLIC_HOST=''):
            peer = '203.0.113.5'
            self.assertTrue(self.httpd._peer_enter(peer))
            self.assertTrue(self.httpd._peer_enter(peer))
            self.assertFalse(self.httpd._peer_enter(peer))
            self.httpd._peer_leave(peer)
            self.assertTrue(self.httpd._peer_enter(peer))
            self.httpd._peer_leave(peer)
            self.httpd._peer_leave(peer)
        with cfg(MAX_CONNECTIONS_PER_PEER=1, TRUST_PROXY='cloudflare'):
            for _ in range(5):                                          # the tunnel relays everyone: not capped
                self.assertTrue(self.httpd._peer_enter('127.0.0.1'))

    # ------------------------------------------------------------------ #2 multipart
    def mp(self, parts, b=b'XyZb0und'):
        out = b''
        for name, filename, data in parts:
            fn = b'; filename="%s"' % filename.encode() if filename is not None else b''
            out += b'--' + b + b'\r\nContent-Disposition: form-data; name="' + name.encode() + b'"' + fn + b'\r\n\r\n' + data + b'\r\n'
        return out + b'--' + b + b'--\r\n', b

    def test_multipart_parser(self):
        tricky = (b'\r\n--XyZb0un' * 5000) + bytes(range(256)) * 300      # boundary look-alikes across read chunks
        body, b = self.mp([('licence_ack', None, b'1'), ('file', 'a.ttf', tricky)])
        keep = []
        fields, files = server._parse_multipart(io.BufferedReader(io.BytesIO(body), 1000), len(body), b, 10 ** 7, keep)
        self.assertEqual(fields, {'licence_ack': '1'})
        fn, fh, size = files['file']
        fh.seek(0)
        self.assertEqual((fn, size, fh.read()), ('a.ttf', len(tricky), tricky))
        for f in keep:
            f.close()

    def test_multipart_caps(self):
        def parse(parts, cap=1000):
            body, b = self.mp(parts)
            return server._parse_multipart(io.BytesIO(body), len(body), b, cap, [])
        with self.assertRaises(Problem) as e:
            parse([('file', 'a.bin', b'x' * 1001)])
        self.assertEqual(e.exception.status, 413)
        with self.assertRaises(Problem) as e:
            parse([('f', None, b'x' * (config.MULTIPART_FIELD_MAX + 1))])
        self.assertEqual(e.exception.status, 413)
        with self.assertRaises(Problem) as e:
            parse([('f%d' % i, None, b'1') for i in range(9)])
        self.assertEqual(e.exception.code, 'bad_form')
        with self.assertRaises(Problem):
            body, b = self.mp([('file', 'a.bin', b'abc')])
            server._parse_multipart(io.BytesIO(body[:-12]), len(body), b, 1000, [])     # cut short

    def test_upload_refused_on_length_before_reading(self):
        c = self.client()
        c.guest()
        h = c.headers('POST')
        h['Content-Type'] = 'multipart/form-data; boundary=abc'
        h['Content-Length'] = str(config.MAX_DOC_BYTES + config.MULTIPART_OVERHEAD + 1)
        head = ('POST /api/uploads HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n' % self.port + ''.join('%s: %s\r\n' % kv for kv in h.items()) + '\r\n').encode()
        status, took, _ = raw_send(self.port, head)
        self.assertEqual(status, 413)
        self.assertLess(took, 3)

    def test_large_bodies_wait_for_a_slot(self):
        c = self.client()
        c.guest()
        body, b = self.mp([('file', 'a.txt', 'Xin chào thế giới. '.encode() * 200)])
        old = server._LARGE
        server._LARGE = threading.BoundedSemaphore(1)
        server._LARGE.acquire()                                   # every slot taken
        try:
            with cfg(LARGE_BODY=100, LARGE_BODY_WAIT=0.2):
                s, r = c.req('POST', '/api/uploads', raw=body, ctype='multipart/form-data; boundary=' + b.decode())
                self.assertEqual((s, r['error']['code']), (503, 'busy'))
            server._LARGE.release()
            with cfg(LARGE_BODY=100):
                s, r = c.req('POST', '/api/uploads', raw=body, ctype='multipart/form-data; boundary=' + b.decode())
                self.assertNotEqual(s, 503, r)
            self.assertTrue(server._LARGE.acquire(blocking=False))   # the slot was given back after the request
            server._LARGE.release()
        finally:
            server._LARGE = old

    # ------------------------------------------------------------------ #11 UI rate
    def test_ui_rate_limit(self):
        c = self.client()
        with cfg(UI_PER_MINUTE_IP=5):
            codes = [c.req('GET', '/api/session')[0] for _ in range(7)]
        self.assertEqual(codes[:5], [200] * 5)
        self.assertEqual(codes[5:], [429, 429])

    def test_activity_downloads_logged_once_an_hour(self):
        ctx = self.ctx()
        for _ in range(5):
            self.svc.log(ctx, 'artifact.download', 'artifact', 'ART-1')
            self.svc.log(ctx, 'release.export', 'release', 'REL-1')
            self.svc.log(ctx, 'font.delete', 'font', 'FNT-1')
        n = lambda a: self.svc.db.one('SELECT COUNT(*) n FROM activity WHERE workspace_id=? AND action=?', (ctx.workspace_id, a))['n']
        self.assertEqual((n('artifact.download'), n('release.export'), n('font.delete')), (1, 1, 5))

    # ------------------------------------------------------------------ #12 jobs index / purge
    def test_jobs_index_and_purge(self):
        names = [r['name'] for r in self.svc.db.all('PRAGMA index_list(jobs)')]
        self.assertIn('jobs_status', names)
        ws = self.svc.create_workspace('P', 'free')
        old = time.time() - (config.JOB_KEEP_DAYS + 1) * 86400
        for jid, st, fin in (('JOB-OLD1', 'done', old), ('JOB-OLD2', 'failed', old), ('JOB-NEW', 'done', time.time()),
                             ('JOB-Q', 'queued', None)):
            self.svc.db.run("INSERT INTO jobs (id, workspace_id, kind, status, spec, created, finished) VALUES (?,?,?,?,?,?,?)",
                            (jid, ws, 'audit', st, '{}', old, fin))
        self.svc.db.run("INSERT INTO activity (workspace_id, at, action) VALUES (?,?,?)",
                        (ws, time.time() - (config.ACTIVITY_KEEP_DAYS + 1) * 86400, 'x.old'))
        self.svc.purge_old_rows()
        left = {r['id'] for r in self.svc.db.all('SELECT id FROM jobs WHERE workspace_id=?', (ws,))}
        self.assertEqual(left, {'JOB-NEW', 'JOB-Q'})
        self.assertIsNone(self.svc.db.one("SELECT 1 FROM activity WHERE action='x.old'"))

    # ------------------------------------------------------------------ #3 mail budget
    def test_mail_budget_day_and_alert(self):
        c = self.client()
        self.svc.db.run("DELETE FROM usage WHERE workspace_id IN ('mail:*', 'alert:*')")
        with cfg(MAIL_PER_DAY=2, LOGIN_MAILS_PER_IP_HOUR=100, LOGIN_MAILS_PER_IP_DAY=100):
            self.assertEqual(self.start(c, 'b1@vi.vn')[0], 200)
            self.assertEqual(self.start(c, 'b2@vi.vn')[0], 200)
            self.assertEqual(self.start(c, 'b3@vi.vn'), (503, 'mail_budget'))
        self.assertNotIn('b3@vi.vn', self.mailbox)
        log = (config.data_dir() / 'logs' / 'alerts.log').read_text(encoding='utf-8')
        self.assertIn('mail_budget', log)
        self.svc.db.run("DELETE FROM usage WHERE workspace_id IN ('mail:*', 'alert:*')")

    def test_mail_budget_month(self):
        c = self.client()
        self.svc.db.run("DELETE FROM usage WHERE workspace_id='mail:*'")
        first = self.svc.today()[:7] + '-01'
        if first != self.svc.today():
            self.svc.db.run("INSERT INTO usage VALUES ('mail:*', ?, 'sent', 5)", (first,))
            with cfg(MAIL_PER_MONTH=5, MAIL_PER_DAY=100):
                self.assertEqual(self.start(c, 'm1@vi.vn'), (503, 'mail_budget'))
        self.svc.db.run("DELETE FROM usage WHERE workspace_id='mail:*'")

    def test_mail_per_network_day(self):
        c = self.client()
        with cfg(LOGIN_MAILS_PER_IP_HOUR=100, LOGIN_MAILS_PER_IP_DAY=3, MAIL_PER_DAY=10 ** 6):
            for i in range(3):
                self.assertEqual(self.start(c, 'd%d@vi.vn' % i)[0], 200)
            self.assertEqual(self.start(c, 'd9@vi.vn'), (429, 'rate_limited'))

    # ------------------------------------------------------------------ #15 disposable / Turnstile
    def test_disposable_refused(self):
        c = self.client()
        with cfg(MAIL_PER_DAY=10 ** 6):
            for addr in ('x@mailinator.com', 'y@mx.yopmail.com', 'z@10minutemail.com'):
                self.assertEqual(self.start(c, addr), (400, 'disposable_email'))
                self.assertNotIn(addr, self.mailbox)
            self.assertEqual(self.start(c, 'real@gmail.com')[0], 200)

    def test_turnstile_when_configured(self):
        c = self.client()
        real = service.turnstile_ok
        service.turnstile_ok = lambda token, ip: token == 'good-token-123'
        try:
            with cfg(TURNSTILE_SECRET='secret', TURNSTILE_SITEKEY='0xSITE', MAIL_PER_DAY=10 ** 6):
                self.assertEqual(c.req('GET', '/api/session')[1]['turnstile'], '0xSITE')
                self.assertEqual(self.start(c, 't@vi.vn'), (400, 'turnstile'))
                s, r = c.req('POST', '/api/login/start', {'email': 't@vi.vn', 'turnstile': 'good-token-123'})
                self.assertEqual(s, 200)
            self.assertEqual(c.req('GET', '/api/session')[1]['turnstile'], '')
        finally:
            service.turnstile_ok = real

    def test_free_allowance_per_network(self):
        a = self.ctx('free', ip='10.80.0.1')
        b = self.ctx('free', ip='10.80.0.1')
        other = self.ctx('free', ip='10.80.0.2')
        paid = self.ctx('pro', ip='10.80.0.1')
        with cfg(FREE_PROTECT_PER_IP_DAY=2):
            self.svc._free_ip_add(a, 'protect')
            self.svc._free_ip_add(b, 'protect')
            with self.assertRaises(Problem) as e:
                self.svc._free_ip_guard(b, 'protect', 1, config.FREE_PROTECT_PER_IP_DAY)
            self.assertEqual(e.exception.code, 'network_quota')
            self.svc._free_ip_guard(other, 'protect', 1, config.FREE_PROTECT_PER_IP_DAY)
            self.svc._free_ip_guard(paid, 'protect', 1, config.FREE_PROTECT_PER_IP_DAY)

    # ------------------------------------------------------------------ #10 lockout per (address, network)
    def test_attacker_cannot_lock_out_victim(self):
        attacker, victim = self.client(), self.client()
        with cfg(LOGIN_FAILS_PER_DAY=3, MAIL_PER_DAY=10 ** 6):
            self.assertEqual(self.start(victim, 'victim@vi.vn')[0], 200)
            for _ in range(3):
                s, _ = attacker.req('POST', '/api/login/verify', {'email': 'victim@vi.vn', 'code': '000001'})
                self.assertEqual(s, 401)
            s, r = attacker.req('POST', '/api/login/verify', {'email': 'victim@vi.vn', 'code': '000001'})
            self.assertEqual((s, r['error']['code']), (429, 'locked_today'))
            self.assertEqual(self.start(victim, 'victim@vi.vn')[0], 200)
            s, r = victim.req('POST', '/api/login/verify', {'email': 'victim@vi.vn', 'code': self.mailbox['victim@vi.vn']})
            self.assertEqual(s, 200, r)

    def test_network_fail_cap_spans_addresses(self):
        c = self.client()
        with cfg(LOGIN_FAILS_PER_IP_DAY=4, MAIL_PER_DAY=10 ** 6, LOGIN_MAILS_PER_IP_HOUR=100, LOGIN_MAILS_PER_IP_DAY=100):
            for i in range(4):
                self.assertEqual(self.start(Client(self.port, '10.99.0.%d' % i), 'n%d@vi.vn' % i)[0], 200)
                wrong = '%06d' % ((int(self.mailbox['n%d@vi.vn' % i]) + 1) % 10 ** 6)
                self.assertEqual(c.req('POST', '/api/login/verify', {'email': 'n%d@vi.vn' % i, 'code': wrong})[0], 401)
            s, r = c.req('POST', '/api/login/verify', {'email': 'fresh@vi.vn', 'code': '000001'})
            self.assertEqual((s, r['error']['code']), (429, 'locked_today'))

    # ------------------------------------------------------------------ #6 / #8 fonts and disk
    def font_row(self, ws, size=1000):
        fid = 'FNT-T%06d' % (int(time.time() * 1000) % 10 ** 6 + HardeningTest._n)
        HardeningTest._n += 1
        p = self.svc.ws_dir(ws, 'fonts') / (fid + '.bin')
        p.write_bytes(b'\0' * size)
        self.svc.db.run("INSERT INTO fonts (id, workspace_id, family, filename, sha256, size, licence, path, created) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (fid, ws, 'Test', 'a.ttf', 'x', size, 'ack', str(p), time.time()))
        return fid, p

    def test_font_preview_not_made_in_server(self):
        ctx = self.ctx()
        fid, _ = self.font_row(ctx.workspace_id)
        with self.assertRaises(Problem) as e:
            self.svc.font_preview(ctx, fid)
        self.assertEqual((e.exception.status, e.exception.code), (404, 'no_preview'))
        prev = self.svc.preview_path(fid)
        prev.parent.mkdir(parents=True, exist_ok=True)
        prev.write_bytes(b'ttf')                                  # made by the font job
        self.assertEqual(self.svc.font_preview(ctx, fid), prev)

    def test_delete_font_removes_files(self):
        ctx = self.ctx()
        fid, p = self.font_row(ctx.workspace_id)
        prev = self.svc.preview_path(fid)
        prev.parent.mkdir(parents=True, exist_ok=True)
        prev.write_bytes(b'ttf')
        self.svc.delete_font(ctx, fid)
        self.assertFalse(p.exists())
        self.assertFalse(prev.exists())

    def test_storage_quota(self):
        ctx = self.ctx('free')
        cap = plans.quota('free', 'storage.mb') * 2 ** 20
        self.svc.db.run("INSERT INTO artifacts (id, workspace_id, kind, filename, path, sha256, size, created) "
                        "VALUES ('ART-BIG', ?, 'pdf', 'a.pdf', 'nowhere', 'x', ?, ?)", (ctx.workspace_id, cap - 10, time.time()))
        self.svc.storage_guard(ctx, 10)
        with self.assertRaises(Problem) as e:
            self.svc.storage_guard(ctx, 11)
        self.assertEqual((e.exception.status, e.exception.code), (413, 'storage_full'))
        with self.assertRaises(Problem):
            self.svc.precheck_upload(ctx, 'document', 1000)

    def test_disk_low_refuses_jobs(self):
        ctx = self.ctx()
        with cfg(MIN_FREE_DISK_MB=10 ** 9):
            with self.assertRaises(Problem) as e:
                self.svc.queue_guard(ctx)
            self.assertEqual((e.exception.status, e.exception.code), (507, 'disk_full'))

    def test_backup_limited_and_rotated(self):
        ws = self.svc.create_workspace('B', 'max')
        uid = self.svc.create_user('backup-owner@vi.vn', 'b')
        self.svc.add_member(ws, uid, 'owner')
        ctx = service.Ctx(uid, ws, 'owner', 'max')
        with cfg(BACKUPS_PER_DAY=3, BACKUPS_KEEP=2):
            for _ in range(3):
                self.svc.backup(ctx)
                time.sleep(1.05)                         # folder names carry the second
            with self.assertRaises(Problem) as e:
                self.svc.backup(ctx)
            self.assertEqual(e.exception.status, 429)
        kept = [b for b in (config.data_dir() / 'backups').glob('*-' + ws) if b.is_dir()]
        self.assertEqual(len(kept), 2)

    def test_old_artifacts_and_evidence_expire(self):
        ctx = self.ctx('pro')
        ws = ctx.workspace_id
        d = self.svc.ws_dir(ws, 'work')
        old = time.time() - (config.ARTIFACT_KEEP_DAYS + 1) * 86400
        paths = {}
        for aid, meta, created in (('ART-OLD', '{}', old), ('ART-NEW', '{}', time.time()),
                                   ('ART-VER', '{"version_id": "VER-1"}', old)):
            p = d / (aid + '.pdf')
            p.write_bytes(b'%PDF')
            paths[aid] = p
            self.svc.db.run("INSERT INTO artifacts (id, workspace_id, kind, filename, path, sha256, size, meta, created) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", (aid, ws, 'pdf', 'a.pdf', str(p), 'x', 4, meta, created))
        ev = self.svc.ws_dir(ws, 'evidence') / 'VRF-OLD.pdf'
        ev.write_bytes(b'%PDF')
        self.svc.db.run("INSERT INTO verifications (id, workspace_id, document_id, version_id, evidence_sha256, evidence_kind, "
                        "status, created) VALUES ('VRF-OLD', ?, 'D', 'V', 'h', 'pdf', 'done', ?)",
                        (ws, time.time() - (config.EVIDENCE_KEEP_DAYS + 1) * 86400))
        self.svc.expire_files()
        self.assertFalse(paths['ART-OLD'].exists())
        self.assertTrue(paths['ART-NEW'].exists())
        self.assertTrue(paths['ART-VER'].exists())
        self.assertIsNotNone(self.svc.db.one("SELECT deleted FROM artifacts WHERE id='ART-OLD'")['deleted'])
        self.assertFalse(ev.exists())

    # ------------------------------------------------------------------ #9 Trace issuing
    def test_issue_estimated_and_capped_per_day(self):
        ctx = self.ctx('max')
        ws = ctx.workspace_id
        fid, _ = self.font_row(ws)
        self.svc.db.run("INSERT INTO versions (id, document_id, workspace_id, number, source, font_id, chars, words, paragraphs, "
                        "text_path, text_sha256, positions, status, created) VALUES ('VER-T', 'DOC-T', ?, 1, 'text', ?, 1, 1, 1, "
                        "'x', 'x', 5000, 'ready', ?)", (ws, fid, time.time()))
        wall = plans.quota('max', 'jobs.wall_seconds')
        per_batch = int((wall - config.ISSUE_OVERHEAD_SECONDS) / config.ISSUE_SECONDS_PER_COPY)
        rec = lambda n: [{'recipient_ref': 'R-%04d' % i} for i in range(n)]
        with self.assertRaises(Problem) as e:
            self.svc.issue(ctx, 'VER-T', rec(per_batch + 1))
        self.assertEqual((e.exception.status, e.exception.code), (413, 'batch_too_slow'))
        self.svc.usage_add(ws, 'issue_copies', plans.quota('max', 'trace.copies_per_day') - 5)
        with self.assertRaises(Problem) as e:
            self.svc.issue(ctx, 'VER-T', rec(6))
        self.assertEqual((e.exception.status, e.exception.code), (429, 'daily_quota'))

    def test_issue_wall_time_from_plan(self):
        self.assertEqual(self.svc.wall_seconds(self.ctx('max'), 'issue'), plans.quota('max', 'jobs.wall_seconds'))
        self.assertLessEqual(self.svc.wall_seconds(self.ctx('max'), 'protect'), config.JOB_WALL_SECONDS)

    def test_partial_copies_handed_over(self):
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        (d / 'partial.jsonl').write_text('{"copy_id": "CPY-1", "status": "ready"}\n{"copy_id": "CPY-2"}\nnot json\n',
                                         encoding='utf-8')
        self.assertEqual([c['copy_id'] for c in jobs._partials(d)], ['CPY-1', 'CPY-2'])

    # ------------------------------------------------------------------ #7 / #14 job scheduling
    def runner(self):
        r = jobs.Runner(self.svc.db, lambda ws: 'max')
        r.launched = []
        r._launch = lambda jid: r.launched.append(jid)
        return r

    def queue(self, ws, kind, n):
        out = []
        for i in range(n):
            jid = 'JOB-%s-%s-%d' % (kind, ws[-6:], i)
            self.svc.db.run("INSERT INTO jobs (id, workspace_id, kind, status, spec, created) VALUES (?,?,?,?,?,?)",
                            (jid, ws, kind, 'queued', '{}', time.time() + i / 1000))
            out.append(jid)
        return out

    def tearDown(self):
        self.svc.db.run("DELETE FROM jobs WHERE status='queued'")

    def test_light_lane_one_job_per_workspace(self):
        self.svc.db.run("DELETE FROM jobs WHERE status='queued'")
        a = self.svc.create_workspace('LA', 'max')
        b = self.svc.create_workspace('LB', 'max')
        qa = self.queue(a, 'audit', 3)
        qb = self.queue(b, 'audit', 1)
        r = self.runner()
        with cfg(MAX_LIGHT_JOBS=4, LIGHT_JOBS_PER_WORKSPACE=1, JOBS_MEMORY_BUDGET_MB=10 ** 6):
            r._tick()
        self.assertEqual(sorted(r.launched), sorted([qa[0], qb[0]]))

    def test_memory_budget_holds_jobs_back(self):
        self.svc.db.run("DELETE FROM jobs WHERE status='queued'")
        a = self.svc.create_workspace('MA', 'max')
        b = self.svc.create_workspace('MB', 'max')
        qa = self.queue(a, 'audit', 1)
        qb = self.queue(b, 'audit', 1)
        r = self.runner()
        with cfg(MAX_LIGHT_JOBS=4, JOBS_MEMORY_BUDGET_MB=config.JOB_LIGHT_TREE_MEMORY_MB + 1):
            r._tick()
        self.assertEqual(len(r.launched), 1)                       # the second would not fit: it waits
        self.assertIn(r.launched[0], qa + qb)

    def test_light_jobs_get_short_wall_clock(self):
        ws = self.svc.create_workspace('W', 'max')
        jid = self.svc.runner.submit(ws, None, 'audit', {'path': 'x'})
        spec = json.loads((self.svc.runner.job_dir(jid) / 'spec.json').read_text(encoding='utf-8'))
        self.assertEqual(spec['wall_seconds'], config.LIGHT_WALL_SECONDS)
        jid = self.svc.runner.submit(ws, None, 'issue', {'path': 'x'}, wall_seconds=1800)
        spec = json.loads((self.svc.runner.job_dir(jid) / 'spec.json').read_text(encoding='utf-8'))
        self.assertEqual(spec['wall_seconds'], 1800)

    def test_pdf_audit_stops_at_first_refusal(self):
        try:
            import pymupdf as fitz
        except ImportError:
            self.skipTest('PyMuPDF missing')
        doc = fitz.open()
        ops = ('\n'.join('%d %d m %d %d l S' % (i % 500, i % 700, i % 500 + 1, i % 700 + 1) for i in range(20000))).encode()
        first = doc.new_page()
        first.insert_text((72, 72), 'Xin chào')
        xref = doc.get_new_xref()
        doc.update_object(xref, '<<>>')
        doc.update_stream(xref, ops)
        for _ in range(150):
            p = doc.new_page()
            doc.xref_set_key(p.xref, 'Contents', '%d 0 R' % xref)
        pdf = Path(tempfile.mkdtemp(dir=self.tmp)) / 'heavy.pdf'
        doc.save(str(pdf))
        from shield.app import formats
        t = time.monotonic()
        try:
            refused = not formats.audit_pdf(pdf)['supported']
        except formats.Refused:
            refused = True
        self.assertLess(time.monotonic() - t, 20)
        self.assertTrue(refused)                       # 20k drawn lines on page 1: refused, and quickly

    # ------------------------------------------------------------------ #17 crash log
    def test_errors_log_rotates(self):
        log = config.data_dir() / 'logs' / 'errors.log'
        log.write_text('x' * (1024 * 1024 + 10), encoding='utf-8')
        try:
            raise ValueError('secret input')
        except ValueError as exc:
            server._log_crash(exc)
        self.assertTrue((log.parent / 'errors.log.1').exists())
        text = log.read_text(encoding='utf-8')
        self.assertLess(len(text), 1000)
        self.assertIn('ValueError', text)
        self.assertNotIn('secret input', text)

    def test_disconnect_not_logged(self):
        log = config.data_dir() / 'logs' / 'errors.log'
        before = log.read_text(encoding='utf-8') if log.exists() else ''
        try:
            raise ConnectionAbortedError()
        except ConnectionAbortedError:
            self.httpd.handle_error(None, ('1.2.3.4', 1))
        after = log.read_text(encoding='utf-8') if log.exists() else ''
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
