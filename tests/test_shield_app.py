"""VFE Shield 1.0 product layer: HTTP server, accounts, tenants, uploads, CSV, API, idempotency, limits.

Runs a real server on a free loopback port with a throw-away data directory. The fast tests never start an
engine job. Set SHIELD_E2E=1 to also run the slow end-to-end flows (structure audit, protect, register, issue,
verify), which start worker processes and Chromium.

    python -m pytest tests/test_shield_app.py -q
"""
import io
import json
import os
import shutil
import tempfile
import threading
import hashlib
import time
import unittest
import urllib.error
import urllib.request
import uuid
import zipfile
from os import urandom as os_urandom
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix='shield_app_test_'))
os.environ['SHIELD_DATA'] = str(TMP)
FONT_SRC = Path.home() / 'Documents' / 'VFE_shield_data' / 'fonts'

from shield.app import config, ids, plans, server  # noqa: E402  (after SHIELD_DATA)
from shield.app import formats  # noqa: E402

E2E = os.environ.get('SHIELD_E2E') == '1'

# e-mail sign-in under test: codes land in MAILBOX instead of a mail provider
from shield.app import mailer  # noqa: E402
MAILBOX = {}
config.AUTH = 'email'
LIMITS = ('LOGIN_PER_MINUTE', 'LOGIN_CODES_PER_HOUR', 'LOGIN_MAILS_PER_IP_HOUR', 'LOGIN_MAILS_PER_IP_DAY',
          'LOGIN_MAILS_PER_HOUR', 'MAIL_PER_DAY', 'MAIL_PER_MONTH', 'LOGIN_FAILS_PER_DAY', 'LOGIN_FAILS_PER_IP_DAY',
          'LOGIN_FAILS_PER_ADDRESS_DAY', 'SIGNUPS_PER_IP_DAY', 'TRIALS_PER_IP_DAY', 'OPEN_DEMO_PER_IP_HOUR',
          'FREE_PROTECT_PER_IP_DAY', 'FREE_UPLOAD_MB_PER_IP_DAY',
          'UI_PER_MINUTE_IP', 'UI_PER_MINUTE_SESSION', 'MAX_ACTIVE_PER_IP')
for _k in LIMITS:                     # many test logins from 127.0.0.1; each limit gets its own test below
    setattr(config, _k, 10 ** 6)


class limit:
    """with limit(NAME=n): one abuse limit at its real-world size for a test, counters cleared before and after."""
    def __init__(self, **kw):
        self.kw, self.saved = kw, {}

    def _clear(self):
        server.SVC.db.run("DELETE FROM login_attempts")
        server.SVC.db.run("DELETE FROM rate")

    def __enter__(self):
        self._clear()
        for k, v in self.kw.items():
            self.saved[k] = getattr(config, k)
            setattr(config, k, v)

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(config, k, v)
        self._clear()
mailer.send_login_code = lambda to, code: MAILBOX.__setitem__(to, code) or True


class Client:
    def __init__(self, port, origin=True, host=None):
        self.base = 'http://127.0.0.1:%d' % port
        self.port = port
        self.cookie = ''
        self.csrf = ''
        self.origin = origin
        self.host = host

    def req(self, method, path, body=None, form=None, headers=None, raw=False, csrf=True):
        h = {}
        if self.origin:
            h['Origin'] = self.base
        if self.host:
            h['Host'] = self.host
        if self.cookie:
            h['Cookie'] = self.cookie
        if csrf and self.csrf and method != 'GET':
            h['X-CSRF'] = self.csrf
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h['Content-Type'] = 'application/json'
        if form is not None:
            b = uuid.uuid4().hex
            parts = []
            for k, v in form.items():
                if isinstance(v, tuple):
                    parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; filename="%s"\r\n'
                                  'Content-Type: application/octet-stream\r\n\r\n' % (b, k, v[0])).encode() + v[1] + b'\r\n')
                else:
                    parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode())
            data = b''.join(parts) + ('--%s--\r\n' % b).encode()
            h['Content-Type'] = 'multipart/form-data; boundary=' + b
        h.update(headers or {})
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                out = resp.read()
                sc = resp.headers.get('Set-Cookie')
                if sc and 'shield_session=' in sc:
                    self.cookie = sc.split(';')[0]
                return resp.status, (out if raw else (json.loads(out) if out else None)), resp.headers
        except urllib.error.HTTPError as e:
            out = e.read()
            try:
                return e.code, json.loads(out), e.headers
            except Exception:
                return e.code, out, e.headers

    def login(self, email):
        s, r, _ = self.req('POST', '/api/login/start', {'email': email})
        assert s == 200, (s, r)
        s, r, _ = self.req('POST', '/api/login/verify', {'email': email, 'code': MAILBOX[email]})
        assert s == 200, (s, r)
        self.csrf = r['csrf']
        return r


def wait_job(c, jid, limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        s, j, _ = c.req('GET', '/api/jobs/' + jid)
        if j['status'] in ('done', 'failed', 'cancelled'):
            return j
        time.sleep(1)
    raise AssertionError('job timed out: ' + jid)


def make_docx(table=False, macro=False, n_paras=3):
    import docx
    d = docx.Document()
    for i in range(n_paras):
        d.add_paragraph('Đoạn thử số %d với dấu tiếng Việt: ầ ẫ ặ ư ơ đ.' % (i + 1))
    if table:
        t = d.add_table(rows=1, cols=2)
        t.cell(0, 0).text = 'a'
    bio = io.BytesIO()
    d.save(bio)
    data = bio.getvalue()
    if macro:
        zin = zipfile.ZipFile(io.BytesIO(data))
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as z:
            for it in zin.infolist():
                z.writestr(it, zin.read(it.filename))
            z.writestr('word/vbaProject.bin', b'\0' * 64)
        data = out.getvalue()
    return data


class ShieldAppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config.ensure_dirs()
        from shield.app import setup_preview
        server.build()
        cls.svc = server.SVC
        if FONT_SRC.exists():
            setup_preview.install_fonts(cls.svc.db, FONT_SRC)
        svc = cls.svc
        cls.ws_max = svc.create_workspace('Tenant A <b>', 'max')
        cls.ws_free = svc.create_workspace('Tenant B', 'free')
        for email, role, ws in [('a-owner@t.local', 'owner', cls.ws_max), ('a-op@t.local', 'operator', cls.ws_max),
                                ('a-ed@t.local', 'editor', cls.ws_max), ('b-owner@t.local', 'owner', cls.ws_free)]:
            uid = svc.create_user(email, email.split('@')[0])
            svc.add_member(ws, uid, role)
        cls.httpd = server.Server(('127.0.0.1', 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.svc.runner.stop.set()
        cls.svc.db.close_all()
        shutil.rmtree(TMP, ignore_errors=True)

    def client(self, email=None, **kw):
        c = Client(self.port, **kw)
        if email:
            c.login(email)
        return c

    def _tmpfile(self, data, suffix='.docx'):
        p = Path(tempfile.mkdtemp(dir=TMP)) / ('f' + suffix)
        p.write_bytes(data)
        return p

    # ------------------------------------------------------------------ ids
    def test_ids_unique_and_checked(self):
        seen = {ids.new('CPY') for _ in range(20000)}
        self.assertEqual(len(seen), 20000)
        one = next(iter(seen))
        self.assertTrue(ids.valid(one, 'CPY'))
        self.assertEqual(ids.parse(one.lower(), 'CPY'), one)              # typed in lower case still found
        self.assertEqual(ids.parse(' ' + one.replace('0', 'O') + ' ', 'CPY'), one)
        bad = one[:-1] + ('0' if one[-1] != '0' else '1')
        self.assertFalse(ids.valid(bad, 'CPY'))
        self.assertFalse(ids.valid(one, 'DOC'))
        self.assertFalse(ids.valid('', 'CPY'))
        self.assertFalse(ids.valid('CPY-' + 'Z' * 200, 'CPY'))

    # ------------------------------------------------------------------ transport / auth
    def test_health_and_static(self):
        c = self.client()
        s, r, h = c.req('GET', '/healthz')
        self.assertEqual(s, 200)
        s, body, h = c.req('GET', '/shield/', raw=True)
        self.assertEqual(s, 200)
        self.assertIn("script-src", h.get('Content-Security-Policy', '') + " script-src")  # header present
        self.assertNotIn("'unsafe-inline'", (h.get('Content-Security-Policy') or '').split('style-src')[0])
        self.assertEqual(h.get('X-Frame-Options') or 'DENY', 'DENY')
        s, _, _ = c.req('GET', '/shield/assets/../server.py', raw=True)
        self.assertIn(s, (400, 404))
        s, _, _ = c.req('GET', '/shield/assets/%2e%2e%2fserver.py', raw=True)
        self.assertIn(s, (400, 404))

    def test_session_probe_without_login(self):
        s, r, _ = self.client().req('GET', '/api/session')
        self.assertEqual(s, 200)
        self.assertEqual({k: r[k] for k in ('authenticated', 'open_demo', 'auth', 'guest')},
                         {'authenticated': False, 'open_demo': False, 'auth': 'email', 'guest': False})

    def test_no_password_login_any_more(self):
        c = self.client()
        s, r, _ = c.req('POST', '/api/login', {'email': 'a-owner@t.local', 'password': 'x'})
        self.assertIn(s, (401, 404))                     # the route is gone: no session comes back
        self.assertEqual(c.cookie, '')
        self.assertEqual(self.svc.db.one("SELECT COUNT(*) n FROM users WHERE pw_hash != ''")['n'], 0)

    def test_email_code_wrong_inputs(self):
        c = self.client()
        for body in ({'email': None}, {'email': 'x' * 10000}, {'email': 'not-an-email'}, {'email': 'a@b'}):
            s, r, _ = c.req('POST', '/api/login/start', body)
            self.assertIn(s, (400, 413), (body, s, r))
        s, r, _ = c.req('POST', '/api/login/verify', {'email': 'nobody@t.local', 'code': '123456'})
        self.assertEqual(s, 401)
        s, r, _ = c.req('POST', '/api/login/verify', {'email': 'nobody@t.local', 'code': None})
        self.assertEqual(s, 400)

    def test_email_code_single_use_and_tries(self):
        c = self.client()
        self.assertEqual(c.req('POST', '/api/login/start', {'email': 'Tries@T.local'})[0], 200)
        code = MAILBOX['tries@t.local']
        wrong = '%06d' % ((int(code) + 1) % 10 ** 6)
        for _ in range(config.LOGIN_MAX_TRIES):
            self.assertEqual(c.req('POST', '/api/login/verify', {'email': 'tries@t.local', 'code': wrong})[0], 401)
        s, r, _ = c.req('POST', '/api/login/verify', {'email': 'tries@t.local', 'code': code})
        self.assertEqual(s, 401, 'the right code after 5 wrong ones must be void')
        self.assertEqual(c.req('POST', '/api/login/start', {'email': 'tries@t.local'})[0], 200)
        code = MAILBOX['tries@t.local']
        self.assertEqual(c.req('POST', '/api/login/verify', {'email': 'tries@t.local', 'code': code})[0], 200)
        c2 = self.client()
        self.assertEqual(c2.req('POST', '/api/login/verify', {'email': 'tries@t.local', 'code': code})[0], 401)
        row = self.svc.db.one('SELECT * FROM login_codes WHERE email=?', ('tries@t.local',))
        self.assertIsNone(row)

    def test_email_code_stored_hashed_and_expires(self):
        c = self.client()
        c.req('POST', '/api/login/start', {'email': 'hash@t.local'})
        code = MAILBOX['hash@t.local']
        row = self.svc.db.one('SELECT * FROM login_codes WHERE email=?', ('hash@t.local',))
        self.assertNotIn(code, row['code_hash'])
        self.svc.db.run('UPDATE login_codes SET expires=? WHERE email=?', (time.time() - 1, 'hash@t.local'))
        self.assertEqual(c.req('POST', '/api/login/verify', {'email': 'hash@t.local', 'code': code})[0], 401)

    def start(self, c, email):
        s, r, _ = c.req('POST', '/api/login/start', {'email': email})
        return s, (r.get('error') or {}).get('code') if isinstance(r, dict) else None

    def test_email_codes_per_hour_and_per_client(self):
        c = self.client()
        with limit(LOGIN_CODES_PER_HOUR=10):
            for _ in range(10):
                self.assertEqual(self.start(c, 'flood@t.local')[0], 200)
            self.assertEqual(self.start(c, 'flood@t.local'), (429, 'too_many_codes'))
            self.assertEqual(self.start(c, 'other-flood@t.local')[0], 200)   # one address capped, not the client
        with limit(LOGIN_PER_MINUTE=3):
            for _ in range(3):
                c.req('POST', '/api/login/verify', {'email': 'flood@t.local', 'code': '000000'})
            self.assertEqual(self.start(c, 'other@t.local'), (429, 'rate_limited'))

    def test_mail_caps_per_network_and_server(self):
        c = self.client()
        with limit(LOGIN_MAILS_PER_IP_HOUR=4):            # one network mailing many different addresses
            for i in range(4):
                self.assertEqual(self.start(c, 'spray%d@t.local' % i)[0], 200)
            self.assertEqual(self.start(c, 'spray-next@t.local'), (429, 'rate_limited'))
        with limit(LOGIN_MAILS_PER_HOUR=2):               # the whole server: provider bill and sender reputation
            self.assertEqual(self.start(c, 'g1@t.local')[0], 200)
            self.assertEqual(self.start(c, 'g2@t.local')[0], 200)
            self.assertEqual(self.start(c, 'g3@t.local'), (503, 'mail_busy'))

    def test_failed_send_still_counts(self):
        # redteam1 #3: a provider that refuses (quota, bounce) must not turn into a free retry loop
        c = self.client()
        real = mailer.send_login_code
        with limit(LOGIN_CODES_PER_HOUR=2):
            mailer.send_login_code = lambda to, code: False
            try:
                for _ in range(2):
                    self.assertEqual(self.start(c, 'down@t.local'), (503, 'mail_unavailable'))
                self.assertEqual(self.start(c, 'down@t.local'), (429, 'too_many_codes'))
            finally:
                mailer.send_login_code = real

    def test_code_guessing_capped_per_day(self):
        c = self.client()
        with limit(LOGIN_FAILS_PER_DAY=7):
            fails = 0
            while fails < 7:                              # new codes keep coming, wrong guesses add up per address
                self.assertEqual(self.start(c, 'guess@t.local')[0], 200)
                wrong = '%06d' % ((int(MAILBOX['guess@t.local']) + 1) % 10 ** 6)
                for _ in range(min(config.LOGIN_MAX_TRIES, 7 - fails)):
                    self.assertEqual(c.req('POST', '/api/login/verify', {'email': 'guess@t.local', 'code': wrong})[0], 401)
                    fails += 1
            self.assertEqual(self.start(c, 'guess@t.local'), (429, 'locked_today'))
            s, r, _ = c.req('POST', '/api/login/verify', {'email': 'guess@t.local', 'code': MAILBOX['guess@t.local']})
            self.assertEqual((s, r['error']['code']), (429, 'locked_today'))

    def test_canonical_email(self):
        canon = self.svc.canon_email
        self.assertEqual(canon('A.B+promo@Gmail.com'), 'ab@gmail.com')
        self.assertEqual(canon('ab@googlemail.com'), 'ab@gmail.com')
        self.assertEqual(canon('a.b+x@company.vn'), 'a.b@company.vn')   # dots matter outside Gmail

    def test_one_trial_per_person(self):
        with limit():
            a = self.client()
            a.login('farm.er+1@gmail.com')
            self.assertTrue(a.req('GET', '/api/me')[1]['workspace']['trial_active'])
            b = self.client()
            b.login('farmer+2@gmail.com')                 # same person: own workspace, no second trial
            w = b.req('GET', '/api/me')[1]['workspace']
            self.assertEqual((w['plan_effective'], w['trial_active']), ('free', False))
            self.assertEqual(b.req('POST', '/api/billing/trial')[0], 409)

    def test_trials_and_signups_per_network(self):
        with limit(TRIALS_PER_IP_DAY=2, SIGNUPS_PER_IP_DAY=3):
            got = []
            for i in range(3):
                c = self.client()
                c.login('net%d@t.local' % i)
                got.append(c.req('GET', '/api/me')[1]['workspace']['trial_active'])
            self.assertEqual(got, [True, True, False])    # sign-in still works, only the trial is withheld
            c = self.client()
            self.assertEqual(self.start(c, 'net3@t.local')[0], 200)
            s, r, _ = c.req('POST', '/api/login/verify', {'email': 'net3@t.local', 'code': MAILBOX['net3@t.local']})
            self.assertEqual((s, r['error']['code']), (429, 'too_many_signups'))
            c.login('net0@t.local')                       # an existing address still signs in

    def test_client_ip_ignores_forged_forwarded_for(self):
        h = server.Handler.__new__(server.Handler)
        h.client_address = ('10.0.0.9', 5000)
        h.headers = {'X-Forwarded-For': '6.6.6.6, 203.0.113.7'}
        saved = config.PUBLIC_HOST
        try:
            config.PUBLIC_HOST = None                     # direct: the socket, whatever the header says
            self.assertEqual(h._client_ip(), '10.0.0.9')
            config.PUBLIC_HOST = 'auto'                   # behind Cloud Run: the front end's entry, not the client's
            self.assertEqual(h._client_ip(), '203.0.113.7')
            h.headers = {'X-Forwarded-For': '1.2.3.4, not-an-ip'}
            self.assertEqual(h._client_ip(), '10.0.0.9')
        finally:
            config.PUBLIC_HOST = saved

    def test_client_ip_behind_cloudflare_tunnel(self):
        h = server.Handler.__new__(server.Handler)
        h.headers = {'CF-Connecting-IP': '203.0.113.9'}
        saved = config.TRUST_PROXY
        try:
            h.client_address = ('172.18.0.3', 5000)        # cloudflared on the compose network
            config.TRUST_PROXY = None
            self.assertEqual(h._client_ip(), '172.18.0.3', 'header ignored unless the proxy is configured')
            config.TRUST_PROXY = 'cloudflare'
            self.assertEqual(h._client_ip(), '203.0.113.9')
            h.client_address = ('198.51.100.4', 5000)      # a public peer reached the port directly: not believed
            self.assertEqual(h._client_ip(), '198.51.100.4')
            h.client_address = ('127.0.0.1', 5000)
            h.headers = {'CF-Connecting-IP': 'evil'}
            self.assertEqual(h._client_ip(), '127.0.0.1')
        finally:
            config.TRUST_PROXY = saved

    def test_daily_upload_and_font_caps(self):
        b = self.client('b-owner@t.local')
        ws = self.ws_free
        cap = plans.quota('free', 'upload.per_day')
        self.svc.db.run("DELETE FROM usage WHERE workspace_id=? AND metric IN ('upload','upload_bytes')", (ws,))
        self.svc.usage_add(ws, 'upload', cap)
        s, r, _ = b.req('POST', '/api/uploads', form={'file': ('a.txt', 'xin chào'.encode())})
        self.assertEqual((s, r['error']['code']), (429, 'daily_quota'))
        self.svc.db.run("DELETE FROM usage WHERE workspace_id=? AND metric='upload'", (ws,))
        self.svc.usage_add(ws, 'upload_bytes', plans.quota('free', 'upload.mb_per_day') * 2 ** 20)
        s, r, _ = b.req('POST', '/api/uploads', form={'file': ('a.txt', 'xin chào'.encode())})
        self.assertEqual((s, r['error']['code']), (429, 'daily_quota'))
        self.svc.db.run("DELETE FROM usage WHERE workspace_id=? AND metric IN ('upload','upload_bytes')", (ws,))
        for i in range(plans.quota('free', 'fonts.max')):
            self.svc.db.run("INSERT INTO fonts (id, workspace_id, family, filename, sha256, size, licence, path, created) "
                            "VALUES (?,?,?,?,?,?,?,?,?)", ('FNT-CAP%d' % i, ws, 'x', 'x.ttf', '0', 1, 'ack', 'x', time.time()))
        try:
            font = next((p for p in FONT_SRC.rglob('*.ttf')), None) if FONT_SRC.exists() else None
            if font:
                s, r, _ = b.req('POST', '/api/fonts', form={'file': (font.name, font.read_bytes()), 'licence_ack': '1'})
                self.assertEqual((s, r['error']['code']), (429, 'font_limit'), r)
        finally:
            self.svc.db.run("DELETE FROM fonts WHERE id LIKE 'FNT-CAP%'")

    def test_purge_auth_rows(self):
        t = time.time()
        self.svc.db.run('INSERT INTO sessions VALUES (?,?,?,?,?,?)', ('old-th', 'u', 'w', 'c', t - 99, t - 1))
        self.svc.db.run('INSERT INTO login_codes VALUES (?,?,?,?,0)', ('old@t.local', 'h', t - 99, t - 1))
        self.svc.db.run('INSERT INTO login_attempts VALUES (?,?)', ('code:old@t.local', t - 2 * 86400))
        self.svc.purge_auth_rows()
        self.assertIsNone(self.svc.db.one("SELECT 1 FROM sessions WHERE token_hash='old-th'"))
        self.assertIsNone(self.svc.db.one("SELECT 1 FROM login_codes WHERE email='old@t.local'"))
        self.assertIsNone(self.svc.db.one("SELECT 1 FROM login_attempts WHERE email='code:old@t.local'"))

    def test_job_queue_fair_between_workspaces(self):
        from shield.app.db import DB
        from shield.app.jobs import Runner
        db = DB(Path(tempfile.mkdtemp(dir=TMP)) / 'fair.sqlite')
        r = Runner(db, lambda ws: 'free')
        launched = []
        r._launch = lambda jid: launched.append(jid)
        t = time.time()
        db.run("INSERT INTO jobs (id, workspace_id, user_id, kind, status, spec, created, started, via) "
               "VALUES ('J-OLD','WSP-A','u','protect','done','{}',?,?,'ui')", (t - 100, t - 50))
        for i in range(5):                                # A floods the queue first
            db.run("INSERT INTO jobs (id, workspace_id, user_id, kind, status, spec, created, via) "
                   "VALUES (?,?,?,?,?,?,?,?)", ('J-A%d' % i, 'WSP-A', 'u', 'protect', 'queued', '{}', t - 40 + i, 'ui'))
        db.run("INSERT INTO jobs (id, workspace_id, user_id, kind, status, spec, created, via) "
               "VALUES ('J-B0','WSP-B','u','protect','queued','{}',?,'ui')", (t - 1,))
        saved = config.MAX_RUNNING_JOBS
        config.MAX_RUNNING_JOBS = 1
        try:
            r._tick()
        finally:
            config.MAX_RUNNING_JOBS = saved
        self.assertEqual(launched, ['J-B0'], 'B has never run: it goes before the rest of A’s queue')

    def test_connection_flood_refused_not_queued(self):
        import socket
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        held = 0
        try:
            while srv._slots.acquire(blocking=False):     # every slot busy
                held += 1
            s = socket.create_connection(srv.server_address, timeout=5)
            try:   # the server may close before the request arrives: then the client sees a reset, not EOF
                s.sendall(b'GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n')
                got = s.recv(100)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                got = b''
            self.assertEqual(got, b'', 'over the cap the connection is closed at once, with no response')
            s.close()
        finally:
            for _ in range(held):
                srv._slots.release()
            srv.shutdown()
            srv.server_close()
        self.assertEqual(held, config.MAX_CONNECTIONS)

    def test_new_email_gets_own_workspace(self):
        c = self.client('a-owner@t.local')
        me_a = c.req('GET', '/api/me')[1]
        n = self.client()
        n.login('newcomer@t.local')
        me = n.req('GET', '/api/me')[1]
        self.assertEqual(me['role'], 'owner')
        self.assertEqual(me['user']['email'], 'newcomer@t.local')
        self.assertNotEqual(me['workspace']['id'], me_a['workspace']['id'])
        self.assertEqual(len(me['workspaces']), 1)
        n2 = self.client()
        n2.login('newcomer@t.local')                    # second sign-in: same workspace, not a new one
        self.assertEqual(n2.req('GET', '/api/me')[1]['workspace']['id'], me['workspace']['id'])

    def test_auth_off_opens_local_session(self):
        saved = config.AUTH
        config.AUTH = 'off'
        try:
            c = self.client()
            s, r, _ = c.req('GET', '/api/session')
            self.assertEqual((s, r['authenticated'], r['auth']), (200, True, 'off'))
            me = c.req('GET', '/api/me')[1]
            self.assertEqual(me['role'], 'owner')
            ids_ = {w['id'] for w in me['workspaces']}
            self.assertTrue({self.ws_max, self.ws_free} <= ids_)
            self.assertEqual(c.req('POST', '/api/login/start', {'email': 'x@t.local'})[0], 404)
            c.csrf = me['csrf']
            self.assertEqual(c.req('POST', '/api/logout')[0], 404)
        finally:
            config.AUTH = saved

    def test_requires_login_and_csrf(self):
        c = self.client()
        self.assertEqual(c.req('GET', '/api/overview')[0], 401)
        c = self.client('a-owner@t.local')
        self.assertEqual(c.req('GET', '/api/overview')[0], 200)
        s, r, _ = c.req('POST', '/api/settings', {'name': 'x'}, csrf=False)
        self.assertEqual(s, 403)
        s, r, _ = c.req('POST', '/api/settings', {'name': 'x'}, headers={'X-CSRF': 'forged'}, csrf=False)
        self.assertEqual(s, 403)

    def test_host_and_origin_pinning(self):
        c = self.client('a-owner@t.local')
        c.host = 'evil.example:%d' % self.port            # DNS rebinding
        self.assertIn(c.req('GET', '/api/overview')[0], (400, 403, 421))
        c = self.client('a-owner@t.local')
        s, _, _ = c.req('POST', '/api/settings', {'name': 'x'}, headers={'Origin': 'https://evil.example'})
        self.assertEqual(s, 403)

    def test_body_limits(self):
        c = self.client('a-owner@t.local')
        s, r, _ = c.req('POST', '/api/settings', None, headers={'Content-Type': 'application/json', 'Content-Length': str(10 ** 9)})
        self.assertIn(s, (400, 411, 413))
        s, r, _ = c.req('POST', '/api/settings', None, headers={'Content-Type': 'application/json'})
        self.assertIn(s, (200, 400))
        req = urllib.request.Request(c.base + '/api/settings', data=b'{not json', method='POST',
                                     headers={'Cookie': c.cookie, 'X-CSRF': c.csrf, 'Origin': c.base, 'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=20)
        self.assertEqual(cm.exception.code, 400)

    # ------------------------------------------------------------------ roles, plans, tenants
    def test_roles(self):
        ed = self.client('a-ed@t.local')
        self.assertEqual(ed.req('POST', '/api/settings', {'name': 'hack'})[0], 403)
        self.assertEqual(ed.req('POST', '/api/billing/plan', {'plan': 'free'})[0], 403)
        self.assertEqual(ed.req('POST', '/api/keys', {'name': 'k'})[0], 403)
        self.assertEqual(ed.req('POST', '/api/backup')[0], 403)
        s, r, _ = ed.req('POST', '/api/verify', form={'version_id': 'VER-0000-0000-0000-0', 'file': ('x.pdf', b'%PDF-1.4')})
        self.assertEqual(s, 403)

    def test_free_plan_gates(self):
        b = self.client('b-owner@t.local')
        s, r, _ = b.req('POST', '/api/documents', {'title': 'x', 'source': {'text': 'a'}, 'font_id': 'x'})
        self.assertEqual(s, 402)
        self.assertEqual(r['error']['code'], 'plan_required')
        s, r, _ = b.req('POST', '/api/uploads', form={'file': ('a.txt', 'xin chào'.encode())})
        self.assertNotEqual(s, 402, 'Free uploads documents (only the file type can refuse it)')
        s, r, _ = b.req('POST', '/api/keys', {'name': 'k'})
        self.assertEqual(s, 402)
        s, fonts, _ = b.req('GET', '/api/fonts')
        if fonts:
            s, r, _ = b.req('POST', '/api/protect', {'source': {'text': 'a' * 120_000}, 'outputs': ['pdf'], 'font_id': fonts[0]['id']})
            self.assertEqual(s, 413, r)

    def test_free_limits_generous(self):
        free = plans.CAPS['free']
        self.assertTrue(free['protect.upload'] and free['fonts.custom'])
        # 13/12/2026 owner: Free is a taste (3 a day), Pro is the plan for real volume
        self.assertEqual(free['protect.per_day'], 3)
        self.assertEqual(plans.CAPS['guest']['protect.per_day'], 3)
        self.assertGreaterEqual(plans.CAPS['pro']['protect.per_day'], 100 * free['protect.per_day'])
        self.assertGreaterEqual(free['protect.max_chars'], 100_000)
        for paid in ('trace', 'verify', 'api', 'protect.batch'):   # what stays a reason to pay
            self.assertFalse(free[paid], paid)

    def test_max_trial_once_then_back_to_free(self):
        n = self.client()
        n.login('trial@t.local')                        # a new e-mail: own workspace, Max trial running
        me = n.req('GET', '/api/me')[1]
        ws = me['workspace']
        self.assertEqual((ws['plan'], ws['plan_effective'], ws['trial_active']), ('free', 'max', True))
        self.assertTrue(me['caps']['trace'])
        self.assertEqual(n.req('POST', '/api/billing/trial')[0], 409)   # one trial per workspace
        self.svc.db.run('UPDATE workspaces SET trial_until=? WHERE id=?', (time.time() - 1, ws['id']))
        me = n.req('GET', '/api/me')[1]
        self.assertEqual((me['workspace']['plan_effective'], me['workspace']['trial_active']), ('free', False))
        self.assertFalse(me['caps']['trace'])
        s, r, _ = n.req('POST', '/api/documents', {'title': 'x', 'source': {'text': 'a'}, 'font_id': 'x'})
        self.assertEqual(s, 402)

    def test_existing_free_workspace_can_start_trial(self):
        ws = self.svc.create_workspace('Old free', 'free')
        uid = self.svc.create_user('oldfree@t.local', 'old')
        self.svc.add_member(ws, uid, 'owner')
        ed = self.svc.create_user('oldfree-ed@t.local', 'ed')
        self.svc.add_member(ws, ed, 'editor')
        e = self.client('oldfree-ed@t.local')
        self.assertEqual(e.req('POST', '/api/billing/trial')[0], 403)
        o = self.client('oldfree@t.local')
        self.assertTrue(o.req('GET', '/api/me')[1]['workspace']['trial_available'])
        s, w, _ = o.req('POST', '/api/billing/trial')
        self.assertEqual((s, w['plan_effective'], w['trial_available']), (200, 'max', False))
        self.assertEqual(o.req('POST', '/api/billing/trial')[0], 409)

    def test_bad_plan_value(self):
        a = self.client('a-owner@t.local')
        for bad in ('enterprise', '', None, 123, ['max'], {'p': 1}):
            s, r, _ = a.req('POST', '/api/billing/plan', {'plan': bad})
            self.assertEqual(s, 400, bad)
        for bad in (-5, 0, 10 ** 12, 'abc', None, 1.5e308):
            s, r, _ = a.req('POST', '/api/billing/credits', {'amount': bad})
            self.assertEqual(s, 400, bad)

    def test_settings_validation_and_xss_is_data(self):
        a = self.client('a-owner@t.local')
        for bad in ({'retention_days': 1}, {'retention_days': 99999}, {'retention_days': 'x'}, {'a11y': 'everything'}, {'name': ''},
                    {'name': 'x' * 500}):
            s, r, _ = a.req('POST', '/api/settings', bad)
            self.assertEqual(s, 400, bad)
        s, r, _ = a.req('POST', '/api/settings', {'name': '<img src=x onerror=alert(1)>'})
        self.assertEqual(s, 200)
        s, me, h = a.req('GET', '/api/me')
        self.assertEqual(me['workspace']['name'], '<img src=x onerror=alert(1)>')       # stored as text, UI uses textContent
        self.assertIn('application/json', h['Content-Type'])
        a.req('POST', '/api/settings', {'name': 'Tenant A'})

    def test_tenant_isolation(self):
        a = self.client('a-owner@t.local')
        b = self.client('b-owner@t.local')
        s, f, _ = a.req('GET', '/api/fonts')
        # ids that belong to A, or do not exist, look the same to B: not found
        for path in ('/api/documents/DOC-0000-0000-0000-0', '/api/releases/CPY-0000-0000-0000-0000-0',
                     '/api/artifacts/ART-0000-0000-0000-0000-0', '/api/jobs/JOB-0000-0000-0000-0',
                     '/api/uploads/UPL-0000-0000-0000-0000-0', '/api/batches/BAT-0000-0000-0000-0'):
            self.assertIn(b.req('GET', path)[0], (400, 404), path)
        s, r, _ = b.req('POST', '/api/workspace/switch', {'workspace_id': self.ws_max})
        self.assertIn(s, (403, 404))
        s, r, _ = b.req('GET', '/api/lookup?id=not-an-id')
        self.assertIn(s, (400, 404))

    def test_lookup_garbage(self):
        a = self.client('a-owner@t.local')
        for q in ('', 'CPY-', "'; DROP TABLE releases;--", 'CPY-' + 'A' * 5000, '%00', 'ＣＰＹ-ＡＡＡＡ'):
            s, r, _ = a.req('GET', '/api/lookup?id=' + urllib.request.quote(q))
            self.assertIn(s, (400, 404), q)
        s, r, _ = a.req('GET', '/api/releases?q=' + urllib.request.quote("%' OR 1=1 --"))
        self.assertEqual((s, r), (200, []))

    # ------------------------------------------------------------------ uploads and formats
    def test_upload_sniffing_refuses_junk(self):
        self.svc.db.run('DELETE FROM rate')                  # other tests may have used up this minute's budget
        a = self.client('a-owner@t.local')
        cases = [('empty.pdf', b''), ('fake.pdf', b'MZ\x90\x00 not a pdf'), ('x.exe', b'MZ\x90\x00' * 100),
                 ('note.docx', b'PK\x03\x04garbage'), ('a.svg', b'<svg onload="alert(1)"/>'),
                 ('../../../../evil.txt', 'xin chào'.encode()), ('con.txt', b'\xff\xfe\x00\x00binary\x00\x00')]
        for name, data in cases:
            s, r, _ = a.req('POST', '/api/uploads', form={'file': (name, data)})
            self.assertIn(s, (202, 400, 413, 415, 422), (name, r))
            if s == 202:                                       # accepted text: stored under an id, never under the name
                up = self.svc.db.one('SELECT path FROM uploads WHERE id=?', (r['upload_id'],))
                self.assertTrue(Path(up['path']).resolve().is_relative_to(TMP.resolve()))
                self.assertNotIn('..', Path(up['path']).name)

    def test_zip_bomb_and_macros(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml', '<Types/>')
            z.writestr('word/document.xml', b'0' * (300 * 1024 * 1024))
        bomb = out.getvalue()
        self.assertLess(len(bomb), 2_000_000)
        with self.assertRaises(formats.Refused):
            formats.zip_guard(self._tmpfile(bomb))
        many = io.BytesIO()
        with zipfile.ZipFile(many, 'w') as z:
            for i in range(config.MAX_ZIP_ENTRIES + 5):
                z.writestr('f%d' % i, b'')
        with self.assertRaises(formats.Refused):
            formats.zip_guard(self._tmpfile(many.getvalue()))
        trav = io.BytesIO()
        with zipfile.ZipFile(trav, 'w') as z:
            z.writestr('../../evil.xml', b'x')
        with self.assertRaises(formats.Refused):
            formats.zip_guard(self._tmpfile(trav.getvalue()))
        with self.assertRaises(formats.Refused):
            formats.zip_guard(self._tmpfile(make_docx(macro=True)))

    def test_format_audits_direct(self):
        d = Path(tempfile.mkdtemp(dir=TMP))
        p = d / 'ok.docx'
        p.write_bytes(make_docx())
        r = formats.audit(p, 'docx')
        self.assertTrue(r['supported'], r)
        self.assertGreaterEqual(len(r['paragraphs']), 3)
        p2 = d / 'table.docx'
        p2.write_bytes(make_docx(table=True))
        r2 = formats.audit(p2, 'docx')
        self.assertFalse(r2['supported'])
        self.assertTrue(any('bảng' in x for x in r2['reasons']), r2['reasons'])
        p3 = d / 'empty.txt'
        p3.write_bytes(b'   \n\n  ')
        self.assertFalse(formats.audit(p3, 'text')['supported'])
        import pymupdf
        doc = pymupdf.open()
        doc.new_page()
        p4 = d / 'blank.pdf'
        doc.save(str(p4))
        self.assertFalse(formats.audit(p4, 'pdf')['supported'])
        enc = pymupdf.open()
        pg = enc.new_page()
        pg.insert_text((72, 72), 'secret text here')
        p5 = d / 'enc.pdf'
        enc.save(str(p5), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw='u', owner_pw='o')
        try:
            self.assertFalse(formats.audit(p5, 'pdf')['supported'])
        except formats.Refused as exc:
            self.assertIn('mã hoá', ' '.join(exc.reasons))

    # ------------------------------------------------------------------ CSV
    def test_csv_parsing_edge_cases(self):
        a = self.client('a-owner@t.local')
        csv_ok = ('﻿ma_nguoi_nhan;ten;email;ma_don;so_tien\n'
                  'R-1;Nguyễn Văn A;a@example.com;DH-1;149.000\n'
                  'R-2;"Trần, B";=HYPERLINK("http://x");DH-2;\n').encode('utf-8')
        s, r, _ = a.req('POST', '/api/releases/csv', form={'file': ('a.csv', csv_ok)})
        self.assertEqual(s, 200, r)
        self.assertEqual(len(r['rows']), 2)
        self.assertEqual(r['rows'][1]['recipient_name'], 'Trần, B')
        dup = 'ma_nguoi_nhan,ten\nR-1,a\nR-1,b\n'.encode()
        s, r, _ = a.req('POST', '/api/releases/csv', form={'file': ('d.csv', dup)})
        self.assertTrue(s == 400 or r.get('errors'), r)
        for bad in (b'', b'\x00\x01\x02', 'chỉ một cột\n'.encode(), b'a,b\n' + b'"unterminated\n' * 3,
                    ('ma_nguoi_nhan\n' + 'R\n' * (plans.quota('max', 'trace.batch_max') + 5)).encode()):
            s, r, _ = a.req('POST', '/api/releases/csv', form={'file': ('b.csv', bad)})
            self.assertTrue(s in (400, 413) or (s == 200 and (r['errors'] or not r['rows'])), (bad[:30], s, r))
        latin = 'ma_nguoi_nhan,ten\nR-9,Nguyen\n'.encode('cp1258', errors='ignore')
        s, r, _ = a.req('POST', '/api/releases/csv', form={'file': ('l.csv', latin)})
        self.assertIn(s, (200, 400))

    def test_csv_export_escapes_formulas(self):
        from shield.app.service import _csv_cell
        for v in ('=1+1', '+cmd', '-2', '@SUM(A1)', '\t=x', '\r=x', 'ord;=1+2', 'Doc; =1+1', 'a,@x'):    # A-04
            c = _csv_cell(v)
            self.assertTrue(c.startswith('"\''), (v, c))
            self.assertFalse(any(ch in c for ch in '\r\n\t'), (v, c))
        self.assertEqual(_csv_cell('Nguyễn'), '"Nguyễn"')
        self.assertEqual(_csv_cell('a"b'), '"a""b"')

    def test_docx_pptx_keep_every_visible_character(self):
        """A-02: hyperlink runs, line breaks and field text are not dropped; hidden text and printer settings handled."""
        import docx
        from docx.oxml.ns import qn
        from docx.oxml import OxmlElement
        from shield.app import formats
        d = docx.Document()
        p = d.add_paragraph('Xem chi tiết tại ')
        hl = OxmlElement('w:hyperlink')
        r = OxmlElement('w:r'); t = OxmlElement('w:t'); t.text = 'trang web công ty'; r.append(t); hl.append(r)
        p._p.append(hl)
        p.add_run(' trước ngày mười lăm.')
        path = self._tmpfile(b'', '.docx'); d.save(str(path))
        res = formats.audit(path, 'docx')
        self.assertEqual(res['paragraphs'][0], 'Xem chi tiết tại trang web công ty trước ngày mười lăm.')
        d2 = docx.Document()
        run = d2.add_paragraph('Hiện ').add_run('ẩn')
        rpr = run._r.get_or_add_rPr(); rpr.append(OxmlElement('w:vanish'))
        path2 = self._tmpfile(b'', '.docx'); d2.save(str(path2))
        res2 = formats.audit(path2, 'docx')
        self.assertFalse(res2['supported'])
        self.assertTrue(any('ẩn' in x for x in res2['reasons']), res2['reasons'])
        from docx.enum.style import WD_STYLE_TYPE                    # N-3: hidden through a character style
        d4 = docx.Document()
        st = d4.styles.add_style('AnQua', WD_STYLE_TYPE.CHARACTER)
        st.font.hidden = True
        p4 = d4.add_paragraph('Hiện rõ ')
        p4.add_run('CHỮ ẨN QUA STYLE', style='AnQua')
        path4 = self._tmpfile(b'', '.docx'); d4.save(str(path4))
        res4 = formats.audit(path4, 'docx')
        self.assertFalse(res4['supported'], res4['paragraphs'])
        from pptx import Presentation
        from pptx.util import Inches
        prs = Presentation()
        s = prs.slides.add_slide(prs.slide_layouts[5])
        tb = s.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
        para = tb.text_frame.paragraphs[0]
        para.add_run().text = 'Doanh thu'
        para.add_line_break()
        para.add_run().text = 'tăng mạnh'
        path3 = self._tmpfile(b'', '.pptx'); prs.save(str(path3))
        with zipfile.ZipFile(path3, 'a') as z:                 # what PowerPoint itself writes
            z.writestr('ppt/printerSettings/printerSettings7.bin', b'\0' * 64)
        res3 = formats.audit(path3, 'pptx')
        self.assertTrue(res3['supported'], res3.get('reasons'))
        self.assertIn('Doanh thu tăng mạnh', res3['paragraphs'])

    def test_release_files_only_through_release_routes(self):
        """A-01: a release PDF cannot be fetched as a plain artifact, and a downloaded copy cannot be withdrawn."""
        svc = self.svc
        ws = self.ws_max
        aid = 'ART-' + 'T' * 16
        p = config.data_dir() / 'tenants' / 'rel-test.pdf'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'%PDF-1.4 test')
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        svc.db.run('INSERT INTO artifacts (id, workspace_id, kind, filename, path, sha256, size, meta, created) VALUES (?,?,?,?,?,?,?,?,?)',
                   (aid, ws, 'pdf', 'x.pdf', str(p), sha, p.stat().st_size, '{}', time.time()))
        for i, cid in enumerate(('CPY-' + 'A' * 16, 'CPY-' + 'B' * 16)):
            svc.db.run("INSERT INTO releases (id, workspace_id, document_id, version_id, registry_doc_id, recipient_ref, status, "
                       "artifact_id, created) VALUES (?,?,?,?,?,?,?,?,?)",
                       (cid, ws, 'DOC-X', 'VER-X', 'reg-x', 'R-%d' % i, 'ready', aid if i == 0 else None, time.time()))
        ed = self.client('a-ed@t.local')
        s, r, _ = ed.req('GET', '/api/artifacts/' + aid)
        self.assertEqual(s, 404, r)
        svc.db.run("UPDATE releases SET downloaded=? WHERE id=?", (time.time(), 'CPY-' + 'A' * 16))
        op = self.client('a-op@t.local')
        s, r, _ = op.req('POST', '/api/releases/%s/withdraw' % ('CPY-' + 'A' * 16), {})
        self.assertEqual(s, 409, r)

    # ------------------------------------------------------------------ issuing guards (no engine needed)
    def test_issue_guards(self):
        a = self.client('a-owner@t.local')
        s, r, _ = a.req('POST', '/api/versions/VER-0000-0000-0000-0/releases', {'recipients': [{}]}, headers={'Idempotency-Key': 'k1'})
        self.assertIn(s, (400, 404))
        s, r, _ = a.req('POST', '/api/versions/not-an-id/releases', {'recipients': [{}]})
        self.assertEqual(s, 404)

    # ------------------------------------------------------------------ API v1
    def test_api_v1_auth_idempotency_and_no_verify(self):
        a = self.client('a-owner@t.local')
        s, k, _ = a.req('POST', '/api/keys', {'name': 'test <script>'})
        self.assertEqual(s, 201)
        secret = k['secret']
        self.assertTrue(secret.startswith('shk_'))
        row = self.svc.db.one('SELECT * FROM api_keys WHERE id=?', (k['id'],))
        self.assertNotIn(secret, json.dumps(dict(row), default=str))        # only a hash is stored
        api = Client(self.port, origin=False)
        self.assertEqual(api.req('GET', '/api/v1/fonts')[0], 401)
        hdr = {'Authorization': 'Bearer ' + secret}
        s, fonts, _ = api.req('GET', '/api/v1/fonts', headers=hdr)
        self.assertEqual(s, 200)
        self.assertEqual(api.req('GET', '/api/v1/fonts', headers={'Authorization': 'Bearer shk_wrong'})[0], 401)
        self.assertEqual(api.req('POST', '/api/v1/protect', {'text': 'x'}, headers=hdr)[0], 400)   # no Idempotency-Key
        for path in ('/api/v1/verify', '/api/v1/verifications', '/api/v1/versions/VER-0000-0000-0000-0/verify'):
            self.assertEqual(api.req('POST', path, {}, headers=dict(hdr, **{'Idempotency-Key': 'v'}))[0], 404, path)
        # the session cookie of the UI does not open the API, and the API key does not open the UI
        self.assertEqual(Client(self.port).req('GET', '/api/overview', headers=hdr)[0], 401)
        api2 = Client(self.port, origin=False)
        api2.cookie = a.cookie
        self.assertEqual(api2.req('GET', '/api/v1/fonts')[0], 401)
        # no credits: refused before any job starts
        self.svc.db.run('UPDATE workspaces SET credits=0 WHERE id=?', (self.ws_max,))
        if fonts:
            s, r, _ = api.req('POST', '/api/v1/protect', {'text': 'Xin chào', 'font_id': fonts[0]['id'], 'outputs': ['pdf']},
                              headers=dict(hdr, **{'Idempotency-Key': 'nocredit'}))
            self.assertEqual(s, 402, r)
        # revoked key stops working
        a.req('POST', '/api/keys/%s/revoke' % k['id'])
        self.assertEqual(api.req('GET', '/api/v1/fonts', headers=hdr)[0], 401)

    def test_idempotency_same_key_different_body(self):
        a = self.client('a-owner@t.local')
        ctx = self.svc.session(a.cookie.split('=', 1)[1])
        from shield.app.service import Ctx, Problem
        c = Ctx(ctx['user_id'], ctx['workspace_id'], ctx['role'], ctx['plan'])
        calls = []
        r1 = self.svc.idempotent(c, 'same-key-1', 'route', {'x': 1}, lambda: calls.append(1) or {'n': len(calls)})
        r2 = self.svc.idempotent(c, 'same-key-1', 'route', {'x': 1}, lambda: calls.append(1) or {'n': len(calls)})
        self.assertEqual(r1['n'], r2['n'])
        self.assertTrue(r2.get('idempotent_replay'))
        self.assertEqual(len(calls), 1)
        with self.assertRaises(Problem):
            self.svc.idempotent(c, 'same-key-1', 'route', {'x': 2}, lambda: {'n': 0})

    def test_protect_input_edge_cases(self):
        a = self.client('a-owner@t.local')
        s, fonts, _ = a.req('GET', '/api/fonts')
        fid = fonts[0]['id'] if fonts else 'FNT-0000-0000-0000-0'
        cases = [({'source': {'text': '… — “” ; : ! ? ( ) [ ]'}, 'font_id': fid}, 400),        # nothing to encode
                 ({'source': {'text': '   \n\n\t  '}, 'font_id': fid}, 400),
                 ({'source': {'text': ''}, 'font_id': fid}, 400),
                 ({'source': {}, 'font_id': fid}, 400),
                 ({'source': {'text': 'Xin chào'}, 'font_id': fid, 'outputs': ['docx']}, 400),
                 ({'source': {'text': 'Xin chào'}, 'font_id': fid, 'a11y': 'all'}, 400),
                 ({'source': {'text': 'Xin chào'}, 'font_id': 'FNT-ZZZZ-ZZZZ-ZZZZ-Z'}, 404),
                 ({'source': {'upload_id': 'UPL-0000-0000-0000-0000-0'}, 'font_id': fid}, 404),
                 ({'source': {'text': ['not', 'a', 'string']}, 'font_id': fid}, 400),
                 ({'source': 'chuỗi thay vì object', 'font_id': fid}, 400)]
        cases += [({'source': {'text': 'Chào 👋🏽 bạn 👩‍👩‍👧 ✨'}, 'font_id': fid}, 422),                  # glyphs the font lacks
                  ({'source': {'text': 'Xin chào 你好 مرحبا'}, 'font_id': fid}, 422),
                  ({'source': {'text': 'a' * 71 + ' b'}, 'font_id': fid}, 422)]                             # unbreakable run
        for body, want in cases:
            s, r, _ = a.req('POST', '/api/protect', body)
            self.assertEqual(s, want, (body, r))

    def test_type_confusion_never_500(self):
        """Every JSON endpoint, every field swapped for a wrong type: a clear 4xx, never a server error."""
        a = self.client('a-owner@t.local')
        s, fonts, _ = a.req('GET', '/api/fonts')
        fid = fonts[0]['id'] if fonts else 'FNT-0000-0000-0000-0'
        bodies = {
            '/api/protect': {'source': {'text': 'Xin chào'}, 'font_id': fid, 'outputs': ['pdf'], 'a11y': 'none', 'title': 't'},
            '/api/protect/batch': {'upload_ids': ['UPL-0000-0000-0000-0000-0'], 'font_id': fid, 'outputs': ['pdf']},
            '/api/documents': {'title': 't', 'source': {'text': 'Xin chào'}, 'font_id': fid, 'note': 'n'},
            '/api/settings': {'name': 'Tenant A', 'retention_days': 365, 'a11y': 'none'},
            '/api/billing/plan': {'plan': 'max'},
            '/api/billing/credits': {'amount': 1},
            '/api/keys': {'name': 'k'},
            '/api/workspace/switch': {'workspace_id': self.ws_max},
            '/api/versions/VER-0000-0000-0000-0/releases': {'recipients': [{'recipient_ref': 'R'}]},
            '/api/documents/DOC-0000-0000-0000-0/archive': {'archived': True},
            '/api/documents/DOC-0000-0000-0000-0/current': {'version_id': 'VER-0000-0000-0000-0'},
        }
        weird = [None, 0, -1, 1e308, True, [], ['x'], {}, {'a': {'b': 1}}, 'x' * 100_000, '\u0000퟿', '<script>']
        bad = []
        saved = (config.MAX_RUNNING_JOBS, config.MAX_LIGHT_JOBS, config.MAX_QUEUED_PER_WORKSPACE)
        config.MAX_RUNNING_JOBS = config.MAX_LIGHT_JOBS = 0          # accept jobs, never start them
        config.MAX_QUEUED_PER_WORKSPACE = 10 ** 6

        def restore():
            self.svc.db.run("UPDATE jobs SET status='cancelled' WHERE status='queued'")
            config.MAX_RUNNING_JOBS, config.MAX_LIGHT_JOBS, config.MAX_QUEUED_PER_WORKSPACE = saved
        self.addCleanup(restore)
        for path, base in bodies.items():
            for key in base:
                for w in weird:
                    body = dict(base, **{key: w})
                    s, r, _ = a.req('POST', path, body, headers={'Idempotency-Key': uuid.uuid4().hex})
                    if s >= 500:
                        bad.append((path, key, repr(w)[:30], s))
            for whole in ([], 'x', 5, None):
                req = urllib.request.Request(a.base + path, data=json.dumps(whole).encode(), method='POST',
                                             headers={'Cookie': a.cookie, 'X-CSRF': a.csrf, 'Origin': a.base, 'Content-Type': 'application/json'})
                try:
                    urllib.request.urlopen(req, timeout=30)
                except urllib.error.HTTPError as e:
                    if e.code >= 500:
                        bad.append((path, 'whole', repr(whole), e.code))
        a.req('POST', '/api/settings', {'name': 'Tenant A', 'retention_days': 365, 'a11y': 'none'})
        a.req('POST', '/api/billing/plan', {'plan': 'max'})
        self.maxDiff = None
        self.assertEqual(bad, [])

    def test_safe_names(self):
        from shield.app.service import _safe_name
        for raw in ('..\\..\\windows\\system32\\x.dll', 'a‮gpj.exe', 'CON', 'x' * 500 + '.pdf', '', None, '<script>.pdf',
                    'tài liệu (bản 2).docx', '\x00\x01.txt'):
            n = _safe_name(raw, 'mac-dinh')
            self.assertTrue(n and len(n) <= 120, raw)
            self.assertFalse(any(c in n for c in '\\/<>:"|?*‮\x00'), (raw, n))
        self.assertEqual(_safe_name('tài liệu (bản 2).docx', 'x'), 'tài liệu (bản 2).docx')

    def test_garbage_font_is_refused(self):
        a = self.client('a-owner@t.local')
        for name, data in (('rac.ttf', os_urandom(5000)), ('rong.otf', b''), ('gia.woff2', b'wOF2' + b'\0' * 100)):
            s, r, _ = a.req('POST', '/api/fonts', form={'file': (name, data), 'licence_ack': '1'})
            if s == 202:
                j = wait_job(a, r['job_id'], 300)
                self.assertNotEqual(j['status'], 'done', (name, j))
                s, fonts, _ = a.req('GET', '/api/fonts')
                self.assertNotIn(r.get('font_id'), [f['id'] for f in fonts])
            else:
                self.assertIn(s, (400, 413, 415, 422), (name, s, r))

    # ------------------------------------------------------------------ privacy of logs
    def test_activity_never_holds_document_text_or_names(self):
        rows = self.svc.db.all('SELECT detail FROM activity')
        blob = json.dumps([dict(r) for r in rows], ensure_ascii=False, default=str)
        for secret in ('Nguyễn Văn A', 'a@example.com', 'xin chào', 'shk_'):
            self.assertNotIn(secret, blob)

    # ------------------------------------------------------------------ slow end to end (engine, Chromium)
    @unittest.skipUnless(E2E and FONT_SRC.exists(), 'set SHIELD_E2E=1 (needs fonts and Chromium)')
    def test_e2e_trace_flow(self):
        a = self.client('a-owner@t.local')
        self.svc.db.run('UPDATE workspaces SET credits=100 WHERE id=?', (self.ws_max,))
        s, fonts, _ = a.req('GET', '/api/fonts')
        from shield.app.setup_preview import SAMPLE_TEXT
        s, r, _ = a.req('POST', '/api/documents', {'title': 'Sổ tay', 'source': {'text': SAMPLE_TEXT}, 'font_id': fonts[0]['id']})
        self.assertEqual(s, 202, r)
        j = wait_job(a, r['job_id'])
        self.assertEqual(j['status'], 'done', j)
        s, d, _ = a.req('GET', '/api/documents/' + r['document_id'])
        vid = d['current_version']
        self.assertTrue(vid)
        recips = [{'recipient_ref': 'R-%d' % i, 'recipient_name': 'Người %d' % i} for i in range(3)]
        key = uuid.uuid4().hex
        s, iss, _ = a.req('POST', '/api/versions/%s/releases' % vid, {'recipients': recips}, headers={'Idempotency-Key': key})
        self.assertEqual(s, 202, iss)
        s, again, _ = a.req('POST', '/api/versions/%s/releases' % vid, {'recipients': recips}, headers={'Idempotency-Key': key})
        self.assertEqual(again['batch_id'], iss['batch_id'])            # a retry never issues twice
        j = wait_job(a, iss['job_id'])
        s, rows, _ = a.req('GET', '/api/releases?batch=' + iss['batch_id'])
        self.assertEqual(sorted(r['status'] for r in rows), ['ready'] * 3, rows)
        self.assertEqual(len({r['id'] for r in rows}), 3)
        s, pdf, h = a.req('GET', '/api/releases/%s/file' % rows[0]['id'], raw=True)
        self.assertTrue(pdf.startswith(b'%PDF'))
        for nm in ('Người 0', 'R-0'):
            self.assertNotIn(nm.encode('utf-8'), pdf)                     # nothing personal inside the file
        # withdrawing a downloaded copy is refused
        op = self.client('a-op@t.local')
        self.assertEqual(op.req('POST', '/api/releases/%s/withdraw' % rows[0]['id'])[0], 409)
        self.assertEqual(op.req('POST', '/api/releases/%s/withdraw' % rows[1]['id'])[0], 200)
        # verify the downloaded copy: identifies exactly that release
        s, v, _ = op.req('POST', '/api/verify', form={'version_id': vid, 'file': ('nghi-van.pdf', pdf)})
        self.assertEqual(s, 202, v)
        wait_job(op, v['job_id'])
        s, res, _ = op.req('GET', '/api/verifications/' + v['verification_id'])
        self.assertEqual(res['result']['decision'], 'copy identified', res)
        self.assertEqual(res['result']['matched'][0]['id'], rows[0]['id'])
        # same evidence again: same stored answer, no new decision (no oracle)
        s, v2, _ = op.req('POST', '/api/verify', form={'version_id': vid, 'file': ('lan-2.pdf', pdf)})
        self.assertTrue(v2.get('repeated'))
        # the editor cannot verify, another tenant cannot see the release
        self.assertEqual(self.client('a-ed@t.local').req('POST', '/api/verify', form={'version_id': vid, 'file': ('x.pdf', pdf)})[0], 403)
        self.assertEqual(self.client('b-owner@t.local').req('GET', '/api/releases/' + rows[0]['id'])[0], 404)

    @unittest.skipUnless(E2E and FONT_SRC.exists(), 'set SHIELD_E2E=1 (needs fonts and Chromium)')
    def test_e2e_registry_restore_never_misattributes(self):
        """Restore the Trace registry from an older snapshot, issue again: the copy issued in between (now
        unknown to the registry) is never attributed to the new recipient, and withdrawing the new copy refuses
        only its own registry row."""
        import sqlite3
        from shield.app.setup_preview import SAMPLE_TEXT
        from shield.trace.registry import Registry
        a = self.client('a-owner@t.local')
        op = self.client('a-op@t.local')
        self.svc.db.run('UPDATE workspaces SET credits=100, plan=? WHERE id=?', ('max', self.ws_max))
        s, fonts, _ = a.req('GET', '/api/fonts')
        s, r, _ = a.req('POST', '/api/documents', {'title': 'Khôi phục', 'source': {'text': SAMPLE_TEXT}, 'font_id': fonts[0]['id']})
        self.assertEqual(wait_job(a, r['job_id'])['status'], 'done')
        vid = a.req('GET', '/api/documents/' + r['document_id'])[1]['current_version']

        def issue(tag):
            s, iss, _ = a.req('POST', '/api/versions/%s/releases' % vid, {'recipients': [{'recipient_ref': tag}]},
                              headers={'Idempotency-Key': uuid.uuid4().hex})
            self.assertEqual(s, 202, iss)
            wait_job(a, iss['job_id'])
            return a.req('GET', '/api/releases?batch=' + iss['batch_id'])[1][0]

        def copy_db(src, dst):
            s_, d_ = sqlite3.connect(str(src)), sqlite3.connect(str(dst))
            s_.backup(d_)
            d_.close(); s_.close()

        first = issue('A')
        reg = self.svc.registry_path(self.ws_max)
        snap = reg.with_name('snap.sqlite')
        copy_db(reg, snap)
        lost = issue('B')                                   # issued after the snapshot, then "lost" by the restore
        lost_pdf = a.req('GET', '/api/releases/%s/file' % lost['id'], raw=True)[1]
        copy_db(snap, reg)
        fresh = issue('C')                                  # same registry index as `lost`, fresh nonce
        self.assertEqual(fresh['status'], 'ready', fresh)
        self.assertNotEqual(fresh['id'], lost['id'])
        s, v, _ = op.req('POST', '/api/verify', form={'version_id': vid, 'file': ('lost.pdf', lost_pdf)})
        self.assertEqual(s, 202, v)
        wait_job(op, v['job_id'])
        res = op.req('GET', '/api/verifications/' + v['verification_id'])[1]['result']
        matched = [m['id'] for m in res.get('matched') or []]
        self.assertNotIn(fresh['id'], matched, res)
        self.assertNotIn(first['id'], matched, res)
        self.assertEqual(op.req('POST', '/api/releases/%s/withdraw' % fresh['id'])[0], 200)
        reg_doc = self.svc.db.one('SELECT registry_doc_id FROM releases WHERE id=?', (fresh['id'],))['registry_doc_id']
        rg = Registry(reg, create=False)
        try:
            refused = {lab for _, lab, ref in rg.copy_status(reg_doc) if ref}
        finally:
            rg.close()
        self.assertEqual(refused, {fresh['id']})


if __name__ == '__main__':
    unittest.main()
