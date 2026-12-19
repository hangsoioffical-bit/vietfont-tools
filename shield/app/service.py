"""Business logic of Shield 1.0 (used by the UI routes and by /api/v1).

Rules enforced here, not in the browser:
* every object is looked up WITH its workspace id (tenant isolation); ids from another workspace are "not found";
* capabilities come from the workspace plan (plans.py); verification needs role owner/operator AND the Max tier;
* artifacts are served only if their bytes still hash to the SHA-256 recorded when the engine gate passed;
* the Trace registry only ever sees Copy IDs as labels; recipient data stays in this database;
* the activity log records who did what to which id - never document text, names, contacts or keys.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from . import VERSION, config, ids, plans
from .db import DB, jdump, jload, now


_ADMIT = threading.RLock()
_LOGIN_LOCK = threading.Lock()         # sign-in counters: count and record as one step
_WS_LOCKS = {}


def _lock_for(args):
    ctx = args[1] if len(args) > 1 else None
    ws = getattr(ctx, 'workspace_id', None)
    if not ws:
        return _ADMIT
    with _ADMIT:
        return _WS_LOCKS.setdefault(ws, threading.RLock())


def _admitted(fn):
    def wrap(*a, **k):
        with _lock_for(a):                 # count-then-insert checks are per workspace, so lock per workspace
            return fn(*a, **k)
    wrap.__name__, wrap.__doc__ = fn.__name__, fn.__doc__
    return wrap


class Problem(Exception):
    def __init__(self, status, code, message, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra

    def to_dict(self):
        return dict({'code': self.code, 'message': self.message}, **self.extra)


def need(cond, status, code, message, **extra):
    if not cond:
        raise Problem(status, code, message, **extra)


def as_int(v, lo, hi, message, default=None):
    """An integer from user input within [lo, hi], or a 400 with a plain message (never a 500)."""
    if v is None and default is not None:
        return default
    if isinstance(v, bool):
        raise Problem(400, 'bad_value', message)
    try:
        n = int(v) if isinstance(v, int) or (isinstance(v, str) and v.strip().lstrip('-').isdigit()) else None
    except (TypeError, ValueError, OverflowError):
        n = None
    if n is None or not lo <= n <= hi:
        raise Problem(400, 'bad_value', message)
    return n


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


ROLE_RANK = {'editor': 1, 'operator': 2, 'owner': 3}
ROLE_LABEL = {'owner': 'Chủ', 'operator': 'Người vận hành', 'editor': 'Biên tập'}


class Ctx:
    def __init__(self, user_id, workspace_id, role, plan, via='ui', guest=False, ip='?'):
        self.user_id, self.workspace_id, self.role, self.plan, self.via = user_id, workspace_id, role, plan, via
        self.guest, self.ip = bool(guest), ip     # guest: no e-mail yet (plans 'guest'); ip: the client address

    def at_least(self, role):
        return ROLE_RANK.get(self.role, 0) >= ROLE_RANK[role]


class Service:
    def __init__(self, db: DB, runner=None):
        self.db = db
        self.runner = runner
        self.data = config.data_dir()

    # ------------------------------------------------------------------------------------------ paths
    def ws_dir(self, ws, *sub):
        p = self.data / 'tenants' / ws
        for s in sub:
            p = p / s
        p.mkdir(parents=True, exist_ok=True)
        return p

    def registry_path(self, ws):
        return self.ws_dir(ws) / 'registry.sqlite'

    def key_path(self, ws):
        return self.data / 'keys' / ('%s.json' % ws)

    # ------------------------------------------------------------------------------------------ accounts
    # No passwords: a person is an e-mail address. Sign-in mails a 6-digit code (config.AUTH == 'email'), or, on a
    # loopback install with AUTH 'off', the page opens as the one local user. users.pw_hash stays in the schema
    # (older databases) and is always '' now.

    def _pepper(self) -> bytes:
        p = self.data / 'keys' / 'login-pepper.bin'
        if not p.is_file():
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.tmp')
            tmp.write_bytes(secrets.token_bytes(32))
            os.replace(tmp, p)
        return p.read_bytes()

    def _code_hash(self, email: str, code: str) -> str:
        return hmac.new(self._pepper(), ('%s|%s' % (email, code)).encode('utf-8'), hashlib.sha256).hexdigest()

    @staticmethod
    def norm_email(email) -> str:
        need(isinstance(email, str), 400, 'bad_value', 'Email phải là chuỗi ký tự')
        email = email.strip().lower()
        need(len(email) <= 254 and re.fullmatch(r'[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+', email), 400, 'bad_email',
             'Email không hợp lệ')
        return email

    def _new_session(self, uid, ws):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        t = now()
        self.db.run('INSERT INTO sessions VALUES (?,?,?,?,?,?)',
                    (hashlib.sha256(token.encode()).hexdigest(), uid, ws, csrf, t, t + config.SESSION_SECONDS))
        return token, csrf

    def create_workspace(self, name, plan='free'):
        wid = ids.new('WSP')
        self.db.run('INSERT INTO workspaces (id, name, plan, credits, settings, created) VALUES (?,?,?,?,?,?)',
                    (wid, name[:80], plan if plan in plans.TIERS else 'free', 0,
                     jdump({'retention_days': config.DEFAULT_RETENTION_DAYS, 'a11y': 'none'}), now()))
        return wid

    def create_user(self, email, name):
        email = self.norm_email(email)
        uid = ids.new('USR')
        self.db.run('INSERT INTO users (id, email, name, pw_hash, created) VALUES (?,?,?,?,?)',
                    (uid, email, name[:80], '', now()))
        return uid

    def add_member(self, ws, uid, role):
        self.db.run('INSERT OR REPLACE INTO members VALUES (?,?,?)', (ws, uid, role))

    # Counters for sign-in abuse live in login_attempts as (key, time) rows: code:<email>, mailip:<ip>, mail:*,
    # fail:<email>|<ip>, failip:<ip>, fail:<email>, signup:<ip>, trial:<ip>. Checks and the reservation happen under
    # one lock so parallel requests cannot all pass a count before any of them is recorded. The mail budget (a day,
    # a month: the provider's quota) is kept in `usage` under 'mail:*', which is not purged after a day.
    def _hits(self, key, since):
        return self.db.one('SELECT COUNT(*) n FROM login_attempts WHERE email=? AND at > ?', (key, since))['n']

    def _note(self, *keys, t=None):
        t = now() if t is None else t
        for k in keys:
            self.db.run('INSERT INTO login_attempts VALUES (?,?)', (k, t))
        return t

    @staticmethod
    def canon_email(email: str) -> str:
        """One person, one trial: drop +tags, and the dots Gmail ignores (a.b+x@gmail.com == ab@gmail.com)."""
        local, _, domain = email.lower().partition('@')
        local = local.split('+', 1)[0]
        if domain in ('gmail.com', 'googlemail.com'):
            local, domain = local.replace('.', ''), 'gmail.com'
        return local + '@' + domain

    def _fails_ok(self, email, ip, t):
        """Wrong codes are counted per (address, network), per network and per address. One network alone can no
        longer lock a victim's address for the day; guessing stays bounded by the per-address total."""
        return (self._hits('fail:%s|%s' % (email, ip), t - 86400) < config.LOGIN_FAILS_PER_DAY
                and self._hits('failip:' + ip, t - 86400) < config.LOGIN_FAILS_PER_IP_DAY
                and self._hits('fail:' + email, t - 86400) < config.LOGIN_FAILS_PER_ADDRESS_DAY)

    def mail_budget_left(self):
        """(left today, left this month) of the provider quota (config.MAIL_PER_DAY / MAIL_PER_MONTH)."""
        day = self.today()
        d = self.usage_get('mail:*', 'sent')
        m = self.db.one("SELECT COALESCE(SUM(amount),0) n FROM usage WHERE workspace_id='mail:*' AND metric='sent' AND day LIKE ?",
                        (day[:7] + '-%',))['n']
        return config.MAIL_PER_DAY - d, config.MAIL_PER_MONTH - m

    def alert(self, kind, message):
        """One line per kind per day in logs/alerts.log and on the console (the operator's watch list)."""
        if self.usage_get('alert:*', kind):
            return
        self.usage_add('alert:*', kind)
        line = '%s ALERT %s %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), kind, message)
        print('[shield] ' + line, flush=True)
        try:
            with open(self.data / 'logs' / 'alerts.log', 'a', encoding='utf-8') as fh:
                fh.write(line + '\n')
        except OSError:
            pass
        from . import telemetry                 # also to the VFE error inbox (the message names only counts)
        telemetry.report('alert_' + kind, 'alert', message=message)

    def start_email_login(self, email, ip='?', turnstile=None):
        """Mail a 6-digit code. Always the same answer whether or not the address is known (no enumeration).
        Every send that was attempted counts (a failed send too): per address, per network (hour, day), for the
        server per hour, and against the provider's daily / monthly quota."""
        need(config.AUTH == 'email', 404, 'not_found', 'Máy chủ này không dùng đăng nhập bằng email')
        email = self.norm_email(email)
        need(not disposable(email), 400, 'disposable_email',
             'Shield không gửi mã tới hộp thư dùng một lần. Dùng email thật của bạn, hoặc tiếp tục không cần email.')
        if config.TURNSTILE_SECRET:
            need(turnstile_ok(turnstile, ip), 400, 'turnstile', 'Chưa xác nhận bạn không phải máy. Tải lại trang và thử lại.')
        with _LOGIN_LOCK:
            t = now()
            self.db.run('DELETE FROM login_codes WHERE expires <= ? OR tries >= ?', (t, config.LOGIN_MAX_TRIES))
            self.db.run('DELETE FROM login_attempts WHERE at < ?', (t - 86400,))
            need(self._fails_ok(email, ip, t), 429, 'locked_today',
                 'Đã nhập sai mã quá nhiều lần hôm nay. Thử lại vào ngày mai.')
            need(self._hits('code:' + email, t - 3600) < config.LOGIN_CODES_PER_HOUR, 429, 'too_many_codes',
                 'Đã gửi nhiều mã cho email này. Dùng mã mới nhất trong hộp thư, hoặc thử lại sau 1 giờ.')
            need(self._hits('mailip:' + ip, t - 3600) < config.LOGIN_MAILS_PER_IP_HOUR
                 and self._hits('mailip:' + ip, t - 86400) < config.LOGIN_MAILS_PER_IP_DAY, 429, 'rate_limited',
                 'Mạng của bạn đã yêu cầu nhiều mã. Thử lại sau, hoặc tiếp tục không cần email.')
            need(self._hits('mail:*', t - 3600) < config.LOGIN_MAILS_PER_HOUR, 503, 'mail_busy',
                 'Hệ thống đang gửi nhiều thư. Thử lại sau ít phút.')
            day_left, month_left = self.mail_budget_left()
            if day_left <= 0 or month_left <= 0:
                self.alert('mail_budget', 'mail budget used up (%s): sign-in by code paused' % ('month' if month_left <= 0 else 'day'))
                raise Problem(503, 'mail_budget', 'Hôm nay Shield đã gửi hết số thư cho phép. Tiếp tục không cần email, '
                                                  'đăng nhập bằng tài khoản VFE, hoặc thử lại vào ngày mai.')
            self._note('code:' + email, 'mailip:' + ip, 'mail:*', t=t)          # counted before the slow send
            self.usage_add('mail:*', 'sent')
            if day_left == 1 or month_left == 1:
                self.alert('mail_budget', 'last mail of the %s budget sent' % ('month' if month_left == 1 else 'day'))
        code = '%06d' % secrets.randbelow(1_000_000)
        from . import mailer
        if not mailer.send_login_code(email, code):
            # not refunded: a provider that refuses (quota, bad address) must not become a free retry loop
            raise Problem(503, 'mail_unavailable', 'Chưa gửi được thư. Thử lại sau ít phút.')
        self.db.run('INSERT OR REPLACE INTO login_codes VALUES (?,?,?,?,0)',
                    (email, self._code_hash(email, code), now(), now() + config.LOGIN_CODE_TTL))
        return {'ok': True}

    def verify_email_login(self, email, code, workspace_id=None, ip='?', guest_token=None):
        """Check the code; a new address gets a workspace of its own (owner), like a first VFE Pro sign-in. A guest
        who signs in keeps what they made: their guest workspace becomes the account's (guest_token = their cookie)."""
        need(config.AUTH == 'email', 404, 'not_found', 'Máy chủ này không dùng đăng nhập bằng email')
        email = self.norm_email(email)
        need(isinstance(code, str), 400, 'bad_value', 'Mã phải là chuỗi ký tự')
        code = re.sub(r'\D+', '', code)[:6]
        with _LOGIN_LOCK:
            t = now()
            need(self._fails_ok(email, ip, t), 429, 'locked_today',
                 'Đã nhập sai mã quá nhiều lần hôm nay. Thử lại vào ngày mai.')
            row = self.db.one('SELECT * FROM login_codes WHERE email=? AND expires > ? AND tries < ?',
                              (email, t, config.LOGIN_MAX_TRIES))
            if not row or len(code) != 6 or not hmac.compare_digest(row['code_hash'], self._code_hash(email, code)):
                if row:                      # a real guess at a live code: counts per code AND per address per day
                    self.db.run('UPDATE login_codes SET tries = tries + 1 WHERE email=?', (email,))
                    self._note('fail:%s|%s' % (email, ip), 'failip:' + ip, 'fail:' + email, t=t)
                raise Problem(401, 'bad_code', 'Mã không đúng hoặc đã hết hạn')
            self.db.run('DELETE FROM login_codes WHERE email=?', (email,))   # single use, even under a race
        token, csrf, _uid, _ws = self._open_account(email, ip, guest_token, workspace_id, 'login')
        return token, csrf

    def _open_account(self, email, ip, guest_token=None, workspace_id=None, action='login'):
        """A session for a proven e-mail (6-digit code or a VFE plan token): the account, created on first sign-in
        (signup limit per network, Max trial once per person), and the guest workspace of this browser adopted."""
        guest = self._guest_of(guest_token)
        with _LOGIN_LOCK:
            t = now()
            u = self.db.one('SELECT id FROM users WHERE email=?', (email,))
            if not u:
                need(self._hits('signup:' + ip, t - 86400) < config.SIGNUPS_PER_IP_DAY, 429, 'too_many_signups',
                     'Mạng của bạn đã tạo nhiều tài khoản hôm nay. Thử lại vào ngày mai.')
                self._note('signup:' + ip, t=t)
        name = email.split('@')[0]
        if not u and guest:                       # first sign-in from a guest: the guest becomes the account
            uid = guest['user_id']
            self.db.run('UPDATE users SET email=?, name=? WHERE id=?', (email, name[:80], uid))
            self.db.run("UPDATE workspaces SET guest=0, name=? WHERE id=?", (('Không gian của %s' % name)[:80], guest['workspace_id']))
            self._grant_trial(guest['workspace_id'], email, ip)
            self.log_raw(guest['workspace_id'], uid, 'guest.claim', 'workspace', guest['workspace_id'])
        else:
            uid = u['id'] if u else self.create_user(email, name)
            if guest:                             # known account: the guest's work moves into it as one more workspace
                self.db.run('DELETE FROM members WHERE workspace_id=?', (guest['workspace_id'],))
                self.add_member(guest['workspace_id'], uid, 'owner')
                self.db.run("UPDATE workspaces SET guest=0, name='Bản làm khi chưa đăng nhập' WHERE id=?", (guest['workspace_id'],))
                self.log_raw(guest['workspace_id'], uid, 'guest.claim', 'workspace', guest['workspace_id'])
        if guest:
            self.db.run('DELETE FROM sessions WHERE token_hash=?', (guest['token_hash'],))
            workspace_id = guest['workspace_id']  # carry on where the guest was working
        mem = self.db.all('SELECT workspace_id, role FROM members WHERE user_id=? ORDER BY role DESC', (uid,))
        if not mem:
            ws = self.create_workspace('Không gian của %s' % name)
            self.add_member(ws, uid, 'owner')
            self._grant_trial(ws, email, ip)
            mem = [{'workspace_id': ws, 'role': 'owner'}]
        ws = next((m['workspace_id'] for m in mem if m['workspace_id'] == workspace_id), mem[0]['workspace_id'])
        token, csrf = self._new_session(uid, ws)
        self.log_raw(ws, uid, action, 'user', uid)
        return token, csrf, uid, ws

    def _guest_of(self, token):
        """The guest session behind a cookie (still a guest workspace), or None."""
        s = self.session(token) if token else None
        if not s or not s.get('guest'):
            return None
        return s

    # ------------------------------------------------------------------------------------------ guests
    def guest_session(self, ip='?'):
        """No e-mail: a private guest workspace for this browser (plans 'guest'). Bounded per network and overall,
        so clearing cookies opens few workspaces, and protect / upload counts are also kept per network."""
        need(config.AUTH == 'email' and config.GUEST_ACCESS, 404, 'not_found', 'Máy chủ này cần đăng nhập bằng email')
        with _LOGIN_LOCK:
            t = now()
            need(self._hits('guest:*', t - 3600) < config.GUEST_PER_HOUR, 429, 'busy',
                 'Shield đang đông khách. Nhập email để tiếp tục, hoặc thử lại sau ít phút.')
            need(self._hits('guest:' + ip, t - 3600) < config.GUEST_PER_IP_HOUR
                 and self._hits('guest:' + ip, t - 86400) < config.GUEST_PER_IP_DAY, 429, 'rate_limited',
                 'Mạng của bạn đã mở nhiều phiên khách. Nhập email để tiếp tục.')
            self._note('guest:' + ip, 'guest:*', t=t)
        ws = self.create_workspace('Không gian khách')
        self.db.run('UPDATE workspaces SET guest=1 WHERE id=?', (ws,))
        uid = self.create_user('khach-%s@khach.shield.local' % secrets.token_hex(8), 'Khách')
        self.add_member(ws, uid, 'owner')
        token, csrf = self._new_session(uid, ws)
        self.log_raw(ws, uid, 'guest.start', 'workspace', ws)
        return token, csrf

    def _ip_key(self, ip):
        """Per-network usage key for guests: an HMAC of the address, never the address itself."""
        return 'guestip:' + hmac.new(self._pepper(), ('ip|%s' % ip).encode(), hashlib.sha256).hexdigest()[:24]

    def need_email(self, ctx: Ctx, what):
        """Actions that need an identity: a guest is asked for an e-mail (6-digit code or the VFE account) first."""
        need(not ctx.guest, 403, 'email_required',
             'Cần email để %s. Nhập email (Shield gửi mã 6 số) hoặc đăng nhập tài khoản VFE; những gì bạn đã làm vẫn được giữ.' % what,
             action=what)

    def _guest_ip_guard(self, ctx: Ctx, metric, add, cap, what):
        """Guests of one network share one daily allowance (a new cookie does not reset it)."""
        if not ctx.guest:
            return
        key = self._ip_key(ctx.ip)
        need(self.usage_get(key, metric) + add <= cap, 403, 'email_required',
             'Lượt dùng không cần email hôm nay đã hết (%s). Nhập email để dùng thử Max %d ngày, hoặc nâng Pro ở '
             'vietfont.vn/pro.' % (what, plans.TRIAL_DAYS), action='quota')

    def _guest_ip_add(self, ctx: Ctx, metric, n=1):
        if ctx.guest:
            self.usage_add(self._ip_key(ctx.ip), metric, n)

    def _free_key(self, ip):
        return 'freeip:' + hmac.new(self._pepper(), ('free|%s' % ip).encode(), hashlib.sha256).hexdigest()[:24]

    def _free_ip_guard(self, ctx: Ctx, metric, add, cap):
        """Free (unpaid, signed-in) workspaces of one network share a daily allowance: five sign-ups a day from one
        address cannot each take the full Free quota. Paid plans, guests (own allowance) and the API are not counted."""
        if ctx.plan != 'free' or ctx.guest or ctx.via != 'ui':
            return
        need(self.usage_get(self._free_key(ctx.ip), metric) + add <= cap, 429, 'network_quota',
             'Mạng của bạn đã dùng hết lượt miễn phí hôm nay (mọi tài khoản Free trên mạng này). Lượt mới có lại vào '
             'ngày mai, hoặc nâng gói ở vietfont.vn.')

    def _free_ip_add(self, ctx: Ctx, metric, n=1):
        if ctx.plan == 'free' and not ctx.guest and ctx.via == 'ui':
            self.usage_add(self._free_key(ctx.ip), metric, n)

    # ------------------------------------------------------------------------------------------ VFE plan sync
    def _vfe_claims(self, token, nonce):
        from . import vfe
        key = vfe.public_key(config.VFE_PUBLIC_KEY)
        need(key, 404, 'not_found', 'Chưa bật đồng bộ với tài khoản VFE')
        try:
            c = vfe.verify(token, key, nonce)
        except vfe.BridgeError as e:
            raise Problem(401, 'vfe_token', 'Không xác nhận được tài khoản VFE. Tải lại trang hoặc đăng nhập bằng email.',
                          reason=e.reason)
        email = self.norm_email(c['email'])
        try:                                     # single use: a copied token cannot open a second session
            self.db.run('INSERT INTO vfe_tokens VALUES (?,?)', (c['jti'], float(c['exp'])))
        except Exception:
            raise Problem(401, 'vfe_token', 'Mã xác nhận VFE đã dùng rồi. Tải lại trang.', reason='replay')
        return dict(c, email=email)

    def _apply_vfe(self, uid, claims):
        """Every workspace this person owns gets the synced tier until the token's end (capped: re-synced on visits)."""
        plan = plans.from_vfe(claims['tier'])
        t = now()
        cap = t + config.VFE_PLAN_DAYS * 86400
        until = min(claims['until'], cap) if claims['until'] else cap
        self.db.run("UPDATE workspaces SET vfe_plan=?, vfe_until=?, vfe_synced=? WHERE guest=0 AND id IN "
                    "(SELECT workspace_id FROM members WHERE user_id=? AND role='owner')",
                    (plan, until if plan != 'free' else None, t, uid))
        return plan

    def vfe_login(self, token, nonce, ip='?', guest_token=None):
        """Sign in with the VFE account: no code, the e-mail and tier come signed from vietfont.vn."""
        need(config.AUTH == 'email', 404, 'not_found', 'Máy chủ này không dùng đăng nhập')
        c = self._vfe_claims(token, nonce)
        tok, csrf, uid, ws = self._open_account(c['email'], ip, guest_token, None, 'login.vfe')
        plan = self._apply_vfe(uid, c)
        self.log_raw(ws, uid, 'billing.vfe_sync', 'workspace', ws, {'plan': plan})
        return tok, csrf, plan

    def vfe_lookup_on(self) -> bool:
        from . import vfe
        return bool(config.AUTH == 'email' and vfe.public_key(config.VFE_PUBLIC_KEY) and vfe.lookup_seed(config.VFE_LOOKUP_KEY))

    def _vfe_lookup(self, email):
        """A plan token for an e-mail this server verified, fetched by this server: no VFE login in the browser."""
        from . import vfe
        nonce = secrets.token_urlsafe(24)
        try:
            tok = vfe.lookup_token(vfe.lookup_seed(config.VFE_LOOKUP_KEY), config.VFE_ORIGIN, email, nonce,
                                   user_agent='vfe-shield/' + VERSION)
        except vfe.BridgeError as e:
            raise Problem(502, 'vfe_unreachable', 'Chưa hỏi được vietfont.vn. Thử lại sau ít phút.', reason=e.reason)
        return tok, nonce

    def vfe_sync(self, ctx: Ctx, token, nonce):
        """Re-check the tier of a signed-in person (each visit, at most every VFE_RESYNC_SECONDS from the page).
        With no token from the browser, this server asks vietfont.vn itself for the verified e-mail (vfe_lookup_on)."""
        self.need_email(ctx, 'đồng bộ gói VFE')
        if not token and self.vfe_lookup_on():
            u = self.db.one('SELECT email FROM users WHERE id=?', (ctx.user_id,))
            need(u and u['email'], 400, 'no_email', 'Tài khoản này chưa có email')
            token, nonce = self._vfe_lookup(u['email'])
        c = self._vfe_claims(token, nonce)
        u = self.db.one('SELECT email FROM users WHERE id=?', (ctx.user_id,))
        need(u and u['email'] == c['email'], 409, 'vfe_other_account',
             'Bạn đang đăng nhập VFE bằng email khác (%s). Gói chỉ đồng bộ khi hai nơi dùng cùng một email.' % c['email'])
        plan = self._apply_vfe(ctx.user_id, c)
        self.log(ctx, 'billing.vfe_sync', 'workspace', ctx.workspace_id, {'plan': plan})
        return self.workspace(ctx)

    def vfe_sync_due(self, s) -> bool:
        if not config.VFE_PUBLIC_KEY or not s:
            return False
        if s.get('guest'):
            return True                           # a guest may have signed in to VFE since: offer the shortcut
        w = self.db.one('SELECT vfe_synced FROM workspaces WHERE id=?', (s['workspace_id'],))
        return not w or not w['vfe_synced'] or w['vfe_synced'] < now() - config.VFE_RESYNC_SECONDS

    def local_session(self):
        """AUTH 'off' (loopback only): the one person at this machine, owner of every workspace in this install."""
        need(config.AUTH == 'off' and config.LOOPBACK, 403, 'forbidden', 'Chỉ dùng được trên máy này')
        u = self.db.one('SELECT id FROM users WHERE email=?', (config.LOCAL_USER_EMAIL,))
        uid = u['id'] if u else self.create_user(config.LOCAL_USER_EMAIL, 'Máy này')
        for w in self.db.all('SELECT id FROM workspaces WHERE id NOT IN (SELECT workspace_id FROM members WHERE user_id=?)', (uid,)):
            self.add_member(w['id'], uid, 'owner')
        mem = self.db.all('SELECT m.workspace_id FROM members m JOIN workspaces w ON w.id=m.workspace_id '
                          'WHERE m.user_id=? ORDER BY w.created', (uid,))
        if not mem:
            ws = self.create_workspace('Không gian trên máy này', 'max')
            self.add_member(ws, uid, 'owner')
            mem = [{'workspace_id': ws}]
        token, _ = self._new_session(uid, mem[0]['workspace_id'])
        return token

    def _grant_trial(self, ws, email, ip):
        """Max trial for a workspace, at most once per person (canonical e-mail) and TRIALS_PER_IP_DAY per network.
        Returns False (workspace stays on its plan) instead of raising: refusing a trial must not refuse sign-in."""
        canon = self.canon_email(email)
        with _LOGIN_LOCK:
            t = now()
            if self.db.one('SELECT 1 FROM trial_claims WHERE canon=?', (canon,)):
                return False
            if self._hits('trial:' + ip, t - 86400) >= config.TRIALS_PER_IP_DAY:
                return False
            self.db.run('INSERT INTO trial_claims VALUES (?,?,?)', (canon, ws, t))
            self._note('trial:' + ip, t=t)
            self.db.run('UPDATE workspaces SET trial_until=? WHERE id=? AND trial_until IS NULL',
                        (t + plans.TRIAL_DAYS * 86400, ws))
        return True

    def open_demo_session(self, ip='?'):
        """Open preview: a fresh workspace (Max plan, sandbox credits) and an owner with no sign-in for this browser."""
        need(self.db.one("SELECT COUNT(*) n FROM workspaces WHERE created > ?", (now() - 3600,))['n'] < config.OPEN_DEMO_PER_HOUR,
             429, 'busy', 'Bản xem thử đang đông, thử lại sau ít phút')
        with _LOGIN_LOCK:
            need(self._hits('demo:' + ip, now() - 3600) < config.OPEN_DEMO_PER_IP_HOUR, 429, 'rate_limited',
                 'Mạng của bạn đã mở nhiều bản thử. Thử lại sau 1 giờ.')
            self._note('demo:' + ip)
        ws = self.create_workspace('Bản thử của bạn', 'max')
        self.db.run('UPDATE workspaces SET credits=? WHERE id=?', (200, ws))
        uid = self.create_user('khach-%s@xem-thu.local' % secrets.token_hex(6), 'Khách xem thử')
        self.add_member(ws, uid, 'owner')
        token, _ = self._new_session(uid, ws)
        self.log_raw(ws, uid, 'open_demo.start', 'workspace', ws)
        return token

    def session(self, token):
        if not token:
            return None
        th = hashlib.sha256(token.encode()).hexdigest()
        s = self.db.one('SELECT * FROM sessions WHERE token_hash=? AND expires > ?', (th, now()))
        if not s:
            return None
        m = self.db.one('SELECT role FROM members WHERE workspace_id=? AND user_id=?', (s['workspace_id'], s['user_id']))
        if not m:
            return None
        ws = self.db.one('SELECT plan, trial_until, vfe_plan, vfe_until, guest FROM workspaces WHERE id=?', (s['workspace_id'],))
        return dict(s, role=m['role'], plan=plans.effective_row(ws), guest=bool(ws and ws['guest']), token_hash=th)

    def switch_workspace(self, token_hash, user_id, ws):
        m = self.db.one('SELECT role FROM members WHERE workspace_id=? AND user_id=?', (ws, user_id))
        need(m, 404, 'not_found', 'Không tìm thấy không gian làm việc')
        self.db.run('UPDATE sessions SET workspace_id=? WHERE token_hash=?', (ws, token_hash))

    def logout(self, token_hash):
        self.db.run('DELETE FROM sessions WHERE token_hash=?', (token_hash,))

    def me(self, ctx: Ctx):
        u = self.db.one('SELECT id, email, name FROM users WHERE id=?', (ctx.user_id,))
        ws = self.workspace(ctx)
        spaces = self.db.all('SELECT w.id, w.name, m.role, w.plan, w.trial_until, w.vfe_plan, w.vfe_until, w.guest '
                             'FROM members m JOIN workspaces w ON w.id=m.workspace_id WHERE m.user_id=? ORDER BY w.created',
                             (ctx.user_id,))
        for sp in spaces:                         # the menu shows the plan in force (VFE tier, trial), not the stored one
            sp['plan_effective'] = plans.effective_row(sp)
            for k in ('trial_until', 'vfe_plan', 'vfe_until', 'guest'):
                sp.pop(k, None)
        return {'user': u, 'workspace': ws, 'role': ctx.role, 'role_label': ROLE_LABEL.get(ctx.role, ctx.role),
                'workspaces': spaces, 'caps': plans.caps(ws['plan_effective']), 'plans': plans.public_table(),
                'trace_min_positions': config.TRACE_MIN_POSITIONS, 'open_demo': config.OPEN_DEMO, 'auth': config.AUTH,
                'guest': ctx.guest, 'sandbox_billing': config.SANDBOX_BILLING,
                'vfe': {'enabled': bool(config.VFE_PUBLIC_KEY), 'origin': config.VFE_ORIGIN, 'lookup': self.vfe_lookup_on()}}

    # ------------------------------------------------------------------------------------------ api keys
    def create_api_key(self, ctx: Ctx, name):
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc tạo được khoá API')
        self.need_email(ctx, 'tạo khoá API')
        need(plans.has(ctx.plan, 'api'), 402, 'plan_required', 'API cần gói Pro hoặc Max', tier=plans.required_tier('api'))
        secret = 'shk_' + secrets.token_urlsafe(32)
        kid = ids.new('KEY')
        self.db.run('INSERT INTO api_keys VALUES (?,?,?,?,?,?,?,?,?)',
                    (kid, ctx.workspace_id, (name if isinstance(name, str) and name.strip() else 'Khoá API').strip()[:60], hashlib.sha256(secret.encode()).hexdigest(),
                     secret[:10], jdump(['protect', 'documents', 'releases', 'jobs']), now(), None, None))
        self.log(ctx, 'api_key.create', 'api_key', kid)
        return {'id': kid, 'secret': secret, 'note': 'Khoá chỉ hiện một lần. Lưu ở nơi an toàn.'}

    def list_api_keys(self, ctx: Ctx):
        return self.db.all('SELECT id, name, prefix, created, revoked, last_used FROM api_keys WHERE workspace_id=? '
                           'ORDER BY created DESC', (ctx.workspace_id,))

    def revoke_api_key(self, ctx: Ctx, kid):
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc thu hồi được khoá API')
        r = self.db.run('UPDATE api_keys SET revoked=? WHERE id=? AND workspace_id=? AND revoked IS NULL',
                        (now(), kid, ctx.workspace_id))
        need(r.rowcount, 404, 'not_found', 'Không tìm thấy khoá')
        self.log(ctx, 'api_key.revoke', 'api_key', kid)

    def api_ctx(self, secret):
        if not secret or not secret.startswith('shk_'):
            return None
        k = self.db.one('SELECT * FROM api_keys WHERE key_hash=? AND revoked IS NULL',
                        (hashlib.sha256(secret.encode()).hexdigest(),))
        if not k:
            return None
        ws = self.db.one('SELECT plan, trial_until, vfe_plan, vfe_until, guest FROM workspaces WHERE id=?', (k['workspace_id'],))
        self.db.run('UPDATE api_keys SET last_used=? WHERE id=?', (now(), k['id']))
        # API callers act as an editor: never operator/owner, so never verify or settings (R-003)
        return Ctx('api:' + k['id'], k['workspace_id'], 'editor', plans.effective_row(ws), via='api')

    # ------------------------------------------------------------------------------------------ workspace
    def workspace(self, ctx: Ctx):
        w = self.db.one('SELECT id, name, plan, credits, settings, created, trial_until, vfe_plan, vfe_until, vfe_synced, guest '
                        'FROM workspaces WHERE id=?', (ctx.workspace_id,))
        w['settings'] = jload(w['settings'], {})
        w['guest'] = bool(w['guest'])
        own = w['plan'] if w['plan'] in plans.TIERS else 'free'
        base = 'guest' if w['guest'] else plans.base(w['plan'], w['vfe_plan'], w['vfe_until'])
        w['plan_effective'] = plans.effective_row(w)
        w['trial_active'] = w['plan_effective'] != base
        w['vfe_active'] = not w['guest'] and base != own
        w['plan_base'] = base                   # what is left when the trial ends
        w['plan_source'] = 'guest' if w['guest'] else 'trial' if w['trial_active'] else 'vfe' if w['vfe_active'] else 'own'
        w['trial_available'] = w['trial_until'] is None and own == 'free' and base == 'free' and not w['guest']
        return w

    def start_trial(self, ctx: Ctx, ip='?'):
        """Once per workspace AND once per person: Max for plans.TRIAL_DAYS. Data made during the trial stays."""
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc bật được dùng thử')
        self.need_email(ctx, 'dùng thử Max')
        w = self.workspace(ctx)
        need(w['trial_available'], 409, 'trial_used', 'Không gian này đã dùng thử rồi hoặc đang ở gói trả phí')
        u = self.db.one('SELECT email FROM users WHERE id=?', (ctx.user_id,))
        need(u and self._grant_trial(ctx.workspace_id, u['email'], ip), 409, 'trial_used',
             'Chưa bật được dùng thử: email này đã dùng thử Max ở nơi khác (mỗi người một lần), '
             'hoặc mạng của bạn đã bật nhiều lần hôm nay')
        self.log(ctx, 'billing.trial_start', 'workspace', ctx.workspace_id, {'plan': plans.TRIAL_PLAN, 'days': plans.TRIAL_DAYS})
        return self.workspace(ctx)

    def purge_auth_rows(self):
        """Expired sessions, codes and counters: without this they pile up with every visit and sign-in."""
        t = now()
        self.db.run('DELETE FROM sessions WHERE expires <= ?', (t,))
        self.db.run('DELETE FROM login_codes WHERE expires <= ?', (t,))
        self.db.run('DELETE FROM login_attempts WHERE at < ?', (t - 86400,))
        self.db.run('DELETE FROM rate WHERE at < ?', (t - 60,))
        self.db.run('DELETE FROM vfe_tokens WHERE exp < ?', (t - 60,))

    def update_settings(self, ctx: Ctx, body):
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc đổi được thiết lập')
        w = self.workspace(ctx)
        s = w['settings']
        if 'name' in body:
            name = str(body['name']).strip()
            need(name, 400, 'bad_name', 'Tên không được trống')
            need(len(name) <= 80, 400, 'bad_name', 'Tên tối đa 80 ký tự')
            self.db.run('UPDATE workspaces SET name=? WHERE id=?', (name, ctx.workspace_id))
        if 'retention_days' in body:
            d = as_int(body['retention_days'], 30, 3650, 'Thời hạn lưu từ 30 đến 3650 ngày')
            need(30 <= d <= 3650, 400, 'bad_value', 'Thời hạn lưu từ 30 đến 3650 ngày')
            s['retention_days'] = d
        if 'a11y' in body:
            need(body['a11y'] in ('none', 'label'), 400, 'bad_value', 'Chế độ trợ năng không hợp lệ')
            s['a11y'] = body['a11y']
        self.db.run('UPDATE workspaces SET settings=? WHERE id=?', (jdump(s), ctx.workspace_id))
        self.log(ctx, 'settings.update', 'workspace', ctx.workspace_id, {'keys': sorted(k for k in body if k != 'name')})
        return self.workspace(ctx)

    def sandbox_plan(self, ctx: Ctx, plan):
        """Local preview only: switch the tier. No payment is taken or simulated as taken."""
        need(config.SANDBOX_BILLING, 404, 'not_found', 'Gói lấy từ tài khoản VFE (vietfont.vn), không đổi ở đây')
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc đổi được gói')
        need(plan in plans.TIERS, 400, 'bad_plan', 'Gói không hợp lệ')
        self.db.run('UPDATE workspaces SET plan=? WHERE id=?', (plan, ctx.workspace_id))
        self.log(ctx, 'billing.sandbox_plan', 'workspace', ctx.workspace_id, {'plan': plan})
        return self.workspace(ctx)

    def sandbox_credits(self, ctx: Ctx, amount):
        need(config.SANDBOX_BILLING, 404, 'not_found', 'Không nạp credit thử trên máy chủ này')
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc nạp được credit thử')
        amount = as_int(amount, 1, 10000, 'Số credit thử từ 1 đến 10000')
        self._credit(ctx.workspace_id, amount, 'sandbox_topup', None)
        self.log(ctx, 'billing.sandbox_credits', 'workspace', ctx.workspace_id, {'amount': amount})
        return self.workspace(ctx)

    def _credit(self, ws, delta, reason, ref):
        with self.db.tx() as c:
            bal = c.execute('SELECT credits FROM workspaces WHERE id=?', (ws,)).fetchone()[0]
            if bal + delta < 0:
                raise Problem(402, 'insufficient_credits', 'Không đủ credit (còn %d, cần %d)' % (bal, -delta),
                              balance=bal)
            c.execute('UPDATE workspaces SET credits=? WHERE id=?', (bal + delta, ws))
            c.execute('INSERT INTO ledger (workspace_id, at, delta, reason, ref, balance) VALUES (?,?,?,?,?,?)',
                      (ws, now(), delta, reason, ref, bal + delta))

    def charge_api(self, ctx: Ctx, op, units, ref):
        if ctx.via != 'api':
            return 0
        cost = plans.API_CREDITS[op] * units
        self._credit(ctx.workspace_id, -cost, 'api.' + op, ref)
        return cost

    def refund_api(self, ctx: Ctx, op, cost, ref):
        if ctx.via == 'api' and cost:
            self._credit(ctx.workspace_id, cost, 'api.refund', ref)

    def ledger(self, ctx: Ctx, limit=50):
        return self.db.all('SELECT at, delta, reason, ref, balance FROM ledger WHERE workspace_id=? ORDER BY id DESC LIMIT ?',
                           (ctx.workspace_id, limit))

    # ------------------------------------------------------------------------------------------ usage / limits
    @staticmethod
    def today():
        return time.strftime('%Y-%m-%d')

    def usage_add(self, ws, metric, n=1):
        self.db.run('INSERT INTO usage VALUES (?,?,?,?) ON CONFLICT (workspace_id, day, metric) DO UPDATE SET amount=amount+?',
                    (ws, self.today(), metric, n, n))

    def usage_get(self, ws, metric):
        r = self.db.one('SELECT amount FROM usage WHERE workspace_id=? AND day=? AND metric=?', (ws, self.today(), metric))
        return r['amount'] if r else 0

    @_admitted
    def rate_limit(self, bucket, per_minute):
        t = now()
        self.db.run('DELETE FROM rate WHERE at < ?', (t - 60,))
        n = self.db.one('SELECT COUNT(*) n FROM rate WHERE bucket=?', (bucket,))['n']
        need(n < per_minute, 429, 'rate_limited', 'Quá nhiều yêu cầu, thử lại sau một phút')
        self.db.run('INSERT INTO rate VALUES (?,?)', (bucket, t))

    def require(self, ctx: Ctx, feature):
        if ctx.guest and not plans.has(ctx.plan, feature):
            self.need_email(ctx, 'dùng ' + plans.FEATURE_TEXT.get(feature, feature).lower())
        need(plans.has(ctx.plan, feature), 402, 'plan_required',
             '%s cần gói %s' % (plans.FEATURE_TEXT.get(feature, feature), plans.LABELS[plans.required_tier(feature)]),
             tier=plans.required_tier(feature), feature=feature)

    def disk_guard(self):
        try:
            free = shutil.disk_usage(self.data).free
        except OSError:
            return
        if free < config.MIN_FREE_DISK_MB * 2 ** 20:
            self.alert('disk_low', 'free disk %d MB < %d MB: new jobs refused' % (free // 2 ** 20, config.MIN_FREE_DISK_MB))
            raise Problem(507, 'disk_full', 'Máy chủ sắp hết dung lượng đĩa. Thử lại sau.')

    def stored_bytes(self, ws):
        """What a workspace keeps on disk: artifacts, its fonts, uploads still held, evidence."""
        q = lambda sql: self.db.one(sql, (ws,))['n'] or 0
        return (q('SELECT SUM(size) n FROM artifacts WHERE workspace_id=? AND deleted IS NULL')
                + q('SELECT SUM(size) n FROM fonts WHERE workspace_id=? AND deleted IS NULL')
                + (self.db.one('SELECT SUM(size) n FROM uploads WHERE workspace_id=? AND created > ?',
                               (ws, now() - config.UPLOAD_KEEP_HOURS * 3600))['n'] or 0))

    def storage_guard(self, ctx: Ctx, add):
        self.disk_guard()
        cap = plans.quota(ctx.plan, 'storage.mb') * 2 ** 20
        used = self.stored_bytes(ctx.workspace_id)
        need(used + add <= cap, 413, 'storage_full',
             'Không gian này đang lưu %d MB (gói %s cho %d MB). Xoá bớt font hoặc chờ các tệp cũ hết hạn.'
             % (used // 2 ** 20, plans.LABELS[ctx.plan], cap // 2 ** 20), used=used, limit=cap)

    def precheck_upload(self, ctx: Ctx, kind, length):
        """Before a body is read: the cheap refusals (plan, disk, storage) so a refused upload costs no transfer."""
        if kind == 'font':
            self.require(ctx, 'fonts.custom')
        elif kind == 'evidence':
            need(ctx.at_least('operator'), 403, 'forbidden', 'Chỉ chủ hoặc người vận hành đối chiếu được bản nghi vấn')
            self.require(ctx, 'verify')
        self.storage_guard(ctx, min(length, config.MAX_UPLOAD))

    def wall_seconds(self, ctx: Ctx, kind):
        """Wall time of one job: Trace issuing gets the plan's time; guests a short one; others the server default."""
        plan_wall = plans.quota(ctx.plan, 'jobs.wall_seconds') or config.JOB_WALL_SECONDS
        if kind == 'issue':
            return plan_wall
        return min(plan_wall, config.JOB_WALL_SECONDS)

    def _ip_keys(self, ctx: Ctx):
        keys = []
        if ctx.guest:
            keys.append(self._ip_key(ctx.ip))
        if ctx.plan == 'free' and not ctx.guest and ctx.via == 'ui':
            keys.append(self._free_key(ctx.ip))
        return keys

    def refund_protect(self, ws, meta):
        """A protect refused for its input (not for time or memory) gives the day's count back."""
        self.usage_add(ws, 'protect', -1)
        for k in (meta or {}).get('ipkeys') or []:
            if isinstance(k, str) and k.startswith(('guestip:', 'freeip:')):
                self.usage_add(k, 'protect', -1)

    def queue_guard(self, ctx: Ctx):
        self.disk_guard()
        n = self.db.one("SELECT COUNT(*) n FROM jobs WHERE workspace_id=? AND status IN ('queued','running')",
                        (ctx.workspace_id,))['n']
        need(n < config.MAX_QUEUED_PER_WORKSPACE, 429, 'queue_full', 'Hàng đợi đầy (%d tác vụ). Chờ các tác vụ trước xong.' % n)

    # ------------------------------------------------------------------------------------------ idempotency
    def idempotent(self, ctx: Ctx, key, route, body, fn):
        """Run fn() once per (workspace, Idempotency-Key). A repeat with the same body returns the stored response;
        with another body it is refused; while the first is still running it is refused with 409."""
        if not key:
            return fn()
        need(re.fullmatch(r'[A-Za-z0-9_.:\-]{8,100}', key), 400, 'bad_idempotency_key',
             'Idempotency-Key gồm 8–100 ký tự chữ, số, - _ . :')
        h = hashlib.sha256(jdump([route, body]).encode()).hexdigest()
        try:
            self.db.run('INSERT INTO idempotency VALUES (?,?,?,?,?,?,?)', (ctx.workspace_id, key, route, h, 'running', None, now()))
        except Exception:
            row = self.db.one('SELECT * FROM idempotency WHERE workspace_id=? AND key=?', (ctx.workspace_id, key))
            need(row['request_hash'] == h and row['route'] == route, 422, 'idempotency_mismatch',
                 'Idempotency-Key này đã dùng cho một yêu cầu khác')
            if row['status'] != 'done' and row['created'] < now() - config.IDEMPOTENCY_STALE_SECONDS:
                cur = self.db.run("DELETE FROM idempotency WHERE workspace_id=? AND key=? AND status='running' AND created=?",
                                  (ctx.workspace_id, key, row['created']))
                if cur.rowcount == 1:                        # we released it; a parallel retry finds our new row
                    return self.idempotent(ctx, key, route, body, fn)
            need(row['status'] == 'done', 409, 'idempotency_in_progress', 'Yêu cầu với khoá này đang được xử lý')
            return dict(jload(row['response'], {}), idempotent_replay=True)
        try:
            out = fn()
        except Exception:
            self.db.run('DELETE FROM idempotency WHERE workspace_id=? AND key=?', (ctx.workspace_id, key))
            raise
        self.db.run("UPDATE idempotency SET status='done', response=? WHERE workspace_id=? AND key=?",
                    (jdump(out), ctx.workspace_id, key))
        return out

    # ------------------------------------------------------------------------------------------ activity
    def log_raw(self, ws, uid, action, otype=None, oid=None, detail=None):
        self.db.run('INSERT INTO activity (workspace_id, user_id, at, action, object_type, object_id, detail) VALUES (?,?,?,?,?,?,?)',
                    (ws, uid, now(), action, otype, oid, jdump(detail or {})))

    THROTTLED = ('artifact.download', 'artifact.view', 'release.download', 'release.export')

    def log(self, ctx: Ctx, action, otype=None, oid=None, detail=None):
        if action in self.THROTTLED and self.db.one(
                'SELECT 1 FROM activity WHERE workspace_id=? AND at > ? AND action=? AND object_id IS ?',
                (ctx.workspace_id, now() - config.ACTIVITY_THROTTLE_SECONDS, action, oid)):
            return                                   # reads must not write a row each (redteam1 #11)
        self.log_raw(ctx.workspace_id, ctx.user_id, action, otype, oid, dict(detail or {}, via=ctx.via))

    def activity(self, ctx: Ctx, limit=200, before=None):
        rows = self.db.all('SELECT a.id, a.at, a.action, a.object_type, a.object_id, a.detail, u.name user_name '
                           'FROM activity a LEFT JOIN users u ON u.id=a.user_id WHERE a.workspace_id=? AND a.id < ? '
                           'ORDER BY a.id DESC LIMIT ?', (ctx.workspace_id, before or 2 ** 62, as_int(limit, 1, 500, 'limit 1-500', 200)))
        for r in rows:
            r['detail'] = jload(r['detail'], {})
            if r['user_name'] is None and r['detail'].get('via') == 'api':
                r['user_name'] = 'API'
        return rows

    # ------------------------------------------------------------------------------------------ fonts
    def fonts(self, ctx: Ctx):
        rows = self.db.all('SELECT id, workspace_id, family, style, filename, sha256, size, licence, glyphs, vn_ok, info, created '
                           'FROM fonts WHERE (workspace_id IS NULL OR workspace_id=?) AND deleted IS NULL ORDER BY workspace_id IS NOT NULL, family',
                           (ctx.workspace_id,))
        for r in rows:
            r['bundled'] = r.pop('workspace_id') is None
            r['info'] = jload(r['info'], {})
        return rows

    def font(self, ctx: Ctx, fid):
        f = self.db.one('SELECT * FROM fonts WHERE id=? AND (workspace_id IS NULL OR workspace_id=?) AND deleted IS NULL',
                        (fid, ctx.workspace_id))
        need(f, 404, 'not_found', 'Không tìm thấy font')
        return f

    PREVIEW_TEXT = 'Ẩn đậm Aa'

    _PREVIEW_LOCK = threading.Lock()

    def preview_path(self, fid):
        return config.data_dir() / 'fonts' / 'preview' / (fid + '.ttf')

    def font_preview(self, ctx: Ctx, fid):
        """A tiny subset (the sample word only) so the picker can show each font in its own face, as a cached file.
        An uploaded font's subset is made by its font-check job (capped worker), never here: subsetting a hostile
        font in the server took 11 s of CPU and 125 MB (redteam1 T9). Only the bundled fonts (trusted, small) are
        subset in this process, one at a time."""
        f = self.font(ctx, fid)
        cache = self.preview_path(fid)
        if cache.exists():
            return cache
        need(f['workspace_id'] is None and f['size'] <= 5 * 2 ** 20, 404, 'no_preview', 'Font này chưa có bản xem trước')
        with self._PREVIEW_LOCK:
            if cache.exists():
                return cache
            try:
                from fontTools import subset
                from fontTools.ttLib import TTFont
                fnt = TTFont(f['path'], lazy=False, fontNumber=0)
                sub = subset.Subsetter(subset.Options(layout_features=['ccmp', 'mark', 'mkmk', 'kern', 'liga'], hinting=False,
                                                      name_IDs=[0, 1, 2], notdef_outline=True))
                sub.populate(text=self.PREVIEW_TEXT)
                sub.subset(fnt)
                fnt.flavor = None
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_name('%s.%s.tmp' % (fid, secrets.token_hex(4)))      # concurrent first requests
                fnt.save(str(tmp))
                os.replace(tmp, cache)
            except Exception:
                raise Problem(422, 'no_preview', 'Không tạo được bản xem trước cho font này')
        return cache

    _cmaps = {}

    def check_glyphs(self, f, pars):
        """Early answer, before a minute-long job: every visible character must be in the font (the worker re-checks)."""
        import unicodedata
        key = (f['path'], os.path.getmtime(f['path']))
        cmap = self._cmaps.get(key)
        if cmap is None:
            if len(self._cmaps) > 64:
                self._cmaps.clear()
            from fontTools.ttLib import TTFont
            cmap = self._cmaps[key] = frozenset(TTFont(f['path'], fontNumber=0, lazy=True).getBestCmap() or {})
        missing = []
        for ch in unicodedata.normalize('NFC', ''.join(pars)):
            if ch.isspace() or unicodedata.category(ch) in ('Cc', 'Cf', 'Mn') or ord(ch) in cmap or ch in missing:
                continue
            missing.append(ch)
        need(not missing, 422, 'missing_glyphs',
             'Font %s không có %d ký tự trong văn bản: %s%s. Chọn font khác hoặc bỏ các ký tự này (emoji, chữ Hán, chữ Ả Rập… '
             'thường không có trong font tiếng Việt).' % (f['family'], len(missing), ' '.join(missing[:12]), ' …' if len(missing) > 12 else ''),
             chars=missing[:50])

    def font_spec(self, f):
        return {'path': f['path'], 'licence_ack': f['licence'] in ('ack', 'ofl')}

    @_admitted
    def add_font(self, ctx: Ctx, filename, data: bytes, licence_ack: bool):
        self.require(ctx, 'fonts.custom')
        need(data and len(data) <= config.MAX_FONT_BYTES, 413, 'too_large', 'Font tối đa %d MB' % (config.MAX_FONT_BYTES // 2 ** 20))
        from .formats import sniff
        need(sniff(data) == 'font', 415, 'not_a_font', 'Tệp không phải font TTF / OTF / WOFF / WOFF2')
        need(data[:4] != b'ttcf', 415, 'collection', 'Bộ sưu tập TTC chưa hỗ trợ: tách ra từng font')
        self.queue_guard(ctx)
        # fonts are kept (documents reference them): bound how many a workspace holds and the daily volume
        cap = plans.quota(ctx.plan, 'fonts.max')
        held = self.db.one('SELECT COUNT(*) n FROM fonts WHERE workspace_id=? AND deleted IS NULL', (ctx.workspace_id,))['n']
        need(held < cap, 429, 'font_limit', 'Không gian này đã có %d font (tối đa của gói %s). Xoá bớt font không dùng.'
             % (held, plans.LABELS[ctx.plan]))
        mb_cap = plans.quota(ctx.plan, 'upload.mb_per_day')
        self._guest_ip_guard(ctx, 'upload', 1, config.GUEST_UPLOADS_PER_IP_DAY, 'lượt tải lên của mạng này')
        self._guest_ip_guard(ctx, 'upload_bytes', len(data), config.GUEST_UPLOAD_MB_PER_IP_DAY * 2 ** 20, 'dung lượng tải lên của mạng này')
        self._free_ip_guard(ctx, 'upload_bytes', len(data), config.FREE_UPLOAD_MB_PER_IP_DAY * 2 ** 20)
        self.storage_guard(ctx, len(data))
        need(self.usage_get(ctx.workspace_id, 'upload_bytes') + len(data) <= mb_cap * 2 ** 20, 429, 'daily_quota',
             'Đã tải lên %d MB hôm nay (gói %s). Lượt mới có lại vào ngày mai.' % (mb_cap, plans.LABELS[ctx.plan]))
        self.usage_add(ctx.workspace_id, 'upload_bytes', len(data))
        self._guest_ip_add(ctx, 'upload')
        self._guest_ip_add(ctx, 'upload_bytes', len(data))
        self._free_ip_add(ctx, 'upload_bytes', len(data))
        fid = ids.new('FNT')
        path = self.ws_dir(ctx.workspace_id, 'fonts') / ('%s.bin' % fid)
        path.write_bytes(data)
        jid = self.runner.submit(ctx.workspace_id, ctx.user_id, 'font', {'path': str(path), 'licence_ack': bool(licence_ack),
                                                                         'max_glyphs': config.MAX_FONT_GLYPHS,
                                                                         'preview_text': self.PREVIEW_TEXT},
                                 ctx.via, meta={'font_id': fid, 'filename': _safe_name(filename, 'font'),
                                                'licence': 'ack' if licence_ack else 'unknown',
                                                'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data),
                                                'path': str(path)})
        self.log(ctx, 'font.upload', 'font', fid)
        return {'job_id': jid, 'font_id': fid}

    def delete_font(self, ctx: Ctx, fid):
        f = self.font(ctx, fid)
        need(f['workspace_id'] == ctx.workspace_id, 403, 'forbidden', 'Không xoá được font có sẵn của Shield')
        used = self.db.one("SELECT COUNT(*) n FROM versions WHERE font_id=? AND workspace_id=?", (fid, ctx.workspace_id))['n']
        need(not used, 409, 'in_use', 'Font đang dùng cho %d phiên bản tài liệu Trace: không xoá được' % used)
        self.db.run('UPDATE fonts SET deleted=? WHERE id=?', (now(), fid))
        for path in (Path(f['path']), self.preview_path(fid)):       # the bytes go too: disk is reclaimed
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self.log(ctx, 'font.delete', 'font', fid)

    # ------------------------------------------------------------------------------------------ uploads
    @_admitted
    def upload_document(self, ctx: Ctx, filename, data: bytes):
        from .formats import sniff
        need(plans.has(ctx.plan, 'protect.upload') or plans.has(ctx.plan, 'trace'), 402, 'plan_required',
             'Tải tài liệu lên cần gói Pro trở lên', feature='protect.upload')
        need(data, 400, 'empty', 'Tệp rỗng')
        need(len(data) <= config.MAX_DOC_BYTES, 413, 'too_large', 'Tài liệu tối đa 30 MB')
        kind = sniff(data, filename)
        need(kind in ('pdf', 'docx', 'pptx', 'text'), 415, 'unsupported_format',
             'Chỉ nhận PDF, DOCX, PPTX hoặc văn bản UTF-8 (.txt)', kind=kind)
        if kind != 'text':
            self.require(ctx, 'protect.upload')
        self.queue_guard(ctx)
        # disk guard: raw uploads stay up to UPLOAD_KEEP_HOURS, so a daily count and volume per workspace bound them
        n_cap, mb_cap = plans.quota(ctx.plan, 'upload.per_day'), plans.quota(ctx.plan, 'upload.mb_per_day')
        self._guest_ip_guard(ctx, 'upload', 1, config.GUEST_UPLOADS_PER_IP_DAY, 'lượt tải lên của mạng này')
        self._guest_ip_guard(ctx, 'upload_bytes', len(data), config.GUEST_UPLOAD_MB_PER_IP_DAY * 2 ** 20, 'dung lượng tải lên của mạng này')
        need(self.usage_get(ctx.workspace_id, 'upload') < n_cap, 429, 'daily_quota',
             'Đã tải lên %d tệp hôm nay (gói %s). Lượt mới có lại vào ngày mai.' % (n_cap, plans.LABELS[ctx.plan]))
        need(self.usage_get(ctx.workspace_id, 'upload_bytes') + len(data) <= mb_cap * 2 ** 20, 429, 'daily_quota',
             'Đã tải lên %d MB hôm nay (gói %s). Lượt mới có lại vào ngày mai.' % (mb_cap, plans.LABELS[ctx.plan]))
        self._free_ip_guard(ctx, 'upload_bytes', len(data), config.FREE_UPLOAD_MB_PER_IP_DAY * 2 ** 20)
        self.storage_guard(ctx, len(data))
        self.usage_add(ctx.workspace_id, 'upload')
        self.usage_add(ctx.workspace_id, 'upload_bytes', len(data))
        self._guest_ip_add(ctx, 'upload')
        self._guest_ip_add(ctx, 'upload_bytes', len(data))
        self._free_ip_add(ctx, 'upload_bytes', len(data))
        uid = ids.new('UPL')
        ext = {'pdf': '.pdf', 'docx': '.docx', 'pptx': '.pptx', 'text': '.txt'}[kind]
        d = self.ws_dir(ctx.workspace_id, 'uploads')
        path = d / (uid + ext)
        path.write_bytes(data)
        self.db.run('INSERT INTO uploads VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (uid, ctx.workspace_id, kind, _safe_name(filename, 'tai-lieu' + ext), hashlib.sha256(data).hexdigest(),
                     len(data), str(path), 'auditing', None, now()))
        jid = self.runner.submit(ctx.workspace_id, ctx.user_id, 'audit',
                                 {'path': str(path), 'kind': kind, 'out_text': str(d / (uid + '.json'))}, ctx.via,
                                 meta={'upload_id': uid})
        self.log(ctx, 'upload.create', 'upload', uid, {'kind': kind, 'size': len(data)})
        return {'upload_id': uid, 'kind': kind, 'job_id': jid}

    def upload(self, ctx: Ctx, uid):
        u = self.db.one('SELECT * FROM uploads WHERE id=? AND workspace_id=?', (uid, ctx.workspace_id))
        need(u, 404, 'not_found', 'Không tìm thấy tệp đã tải lên')
        u['audit'] = jload(u['audit'], None)
        u.pop('path', None)
        return u

    def _upload_paragraphs(self, ctx, uid):
        u = self.db.one('SELECT * FROM uploads WHERE id=? AND workspace_id=?', (uid, ctx.workspace_id))
        need(u, 404, 'not_found', 'Không tìm thấy tệp đã tải lên')
        need(u['status'] == 'ok', 409, 'not_supported', 'Tài liệu này chưa qua kiểm cấu trúc hoặc bị từ chối')
        return json.loads(Path(self.ws_dir(ctx.workspace_id, 'uploads') / (uid + '.json')).read_text(encoding='utf-8'))

    @staticmethod
    def paragraphs_from_text(text):
        text = str(text or '').replace('\r\n', '\n').replace('\r', '\n')
        # C0/C1 control characters (NUL, ESC, BEL, NEL...) are invisible and cannot be set: dropped here, before any
        # quota is used, instead of failing the job in the worker
        text = _CONTROL_RX.sub('', text)
        need(_surrogate_free_text(text), 400, 'bad_text', 'Văn bản có ký tự không hợp lệ (nửa cặp surrogate UTF-16)')
        pars = [re.sub(r'\s+', ' ', p).strip() for p in text.split('\n\n')]
        return [p for p in pars if p]

    def _source_paragraphs(self, ctx, source, cap):
        if source.get('upload_id'):
            pars = self._upload_paragraphs(ctx, source['upload_id'])
        else:
            pars = self.paragraphs_from_text(source.get('text'))
        need(pars, 400, 'empty_text', 'Chưa có văn bản để bảo vệ')
        # only letters and digits are encoded; a text of punctuation alone would come out unprotected
        need(any(ch.isalnum() for p in pars for ch in p), 400, 'nothing_to_protect',
             'Văn bản không có chữ cái hay chữ số nào: Shield chỉ mã hoá chữ và số, dấu câu vẫn đọc được, nên không có gì để bảo vệ')
        n = sum(len(p) for p in pars)
        need(n <= cap, 413, 'too_long', 'Văn bản dài %d ký tự, gói hiện tại cho tối đa %d' % (n, cap), chars=n, limit=cap)
        longest = max((w for p in pars for w in p.split()), key=len, default='')
        need(len(longest) <= config.MAX_WORD_CHARS, 422, 'unbreakable_word',
             'Có một chuỗi %d ký tự liền nhau không có dấu cách (bắt đầu bằng “%s…”). Trang in không ngắt được chuỗi này nên '
             'sẽ tràn mất chữ ở lề; hãy thêm dấu cách hoặc rút gọn (đường link dài thì để riêng một dòng ngắn hơn %d ký tự).'
             % (len(longest), longest[:12], config.MAX_WORD_CHARS), chars=len(longest), limit=config.MAX_WORD_CHARS)
        return pars

    # ------------------------------------------------------------------------------------------ protect
    @_admitted
    def protect(self, ctx: Ctx, body):
        self.require(ctx, 'protect.text')
        src = _source_of(body)
        if src.get('upload_id'):
            self.require(ctx, 'protect.upload')
        outs = body.get('outputs') or ['pdf', 'html']
        need(isinstance(outs, list), 400, 'bad_value', 'outputs phải là danh sách, ví dụ ["pdf", "html"]')
        need(all(o in ('pdf', 'html') for o in outs), 400, 'bad_output', 'Đầu ra chỉ có "pdf" hoặc "html"')
        outputs = [o for o in ('pdf', 'html') if o in outs]
        need(outputs, 400, 'no_output', 'Chọn ít nhất một đầu ra: PDF hoặc HTML')
        if ctx.guest:                   # over the guest allowance: the next step is an e-mail, not a wait
            need(self.usage_get(ctx.workspace_id, 'protect') < plans.quota('guest', 'protect.per_day'), 403, 'email_required',
                 'Đã dùng hết %d lượt miễn phí hôm nay. Nhập email để dùng thử Max %d ngày, hoặc nâng Pro '
                 '(500 lượt mỗi ngày) ở vietfont.vn/pro.' % (plans.quota('guest', 'protect.per_day'), plans.TRIAL_DAYS),
                 action='quota')
            self._guest_ip_guard(ctx, 'protect', 1, config.GUEST_PROTECT_PER_IP_DAY, 'lượt bảo vệ của mạng này')
        need(self.usage_get(ctx.workspace_id, 'protect') < plans.quota(ctx.plan, 'protect.per_day'), 429, 'daily_quota',
             'Đã dùng hết %d lượt bảo vệ hôm nay của gói %s. Lượt mới có lại vào ngày mai%s.'
             % (plans.quota(ctx.plan, 'protect.per_day'), plans.LABELS[ctx.plan],
                ', hoặc nâng Pro (500 lượt mỗi ngày) ở vietfont.vn/pro, hoặc bật dùng thử Max %d ngày ở Thiết lập'
                % plans.TRIAL_DAYS if ctx.plan == 'free' else ''))
        self._free_ip_guard(ctx, 'protect', 1, config.FREE_PROTECT_PER_IP_DAY)
        f = self.font(ctx, body.get('font_id'))
        pars = self._source_paragraphs(ctx, src, plans.quota(ctx.plan, 'protect.max_chars'))
        self.check_glyphs(f, pars)
        a11y = body.get('a11y') or self.workspace(ctx)['settings'].get('a11y', 'none')
        need(a11y in ('none', 'label'), 400, 'bad_value', 'Chế độ trợ năng không hợp lệ')
        self.queue_guard(ctx)
        title = str(body.get('title') or 'Tài liệu được bảo vệ')[:120]
        cost = self.charge_api(ctx, 'protect', 1, None)
        try:
            jid = self._submit_protect(ctx, f, pars, outputs, a11y, title, src)
        except BaseException:
            self.refund_api(ctx, 'protect', cost, None)
            raise
        self.usage_add(ctx.workspace_id, 'protect')
        self._guest_ip_add(ctx, 'protect')
        self._free_ip_add(ctx, 'protect')
        self.log(ctx, 'protect.start', 'job', jid, {'outputs': outputs, 'chars': sum(map(len, pars))})
        return {'job_id': jid}

    def _submit_protect(self, ctx, f, pars, outputs, a11y, title, src):
        d = self.ws_dir(ctx.workspace_id, 'work')
        tp = d / ('%s.json' % secrets.token_hex(8))
        tp.write_text(json.dumps(pars, ensure_ascii=False), encoding='utf-8')
        return self.runner.submit(ctx.workspace_id, ctx.user_id, 'protect',
                                 {'font': self.font_spec(f), 'text_path': str(tp), 'outputs': outputs, 'a11y': a11y,
                                  'title': title, 'out_dir': str(d / ('out-' + tp.stem))}, ctx.via,
                                 meta={'title': title, 'font_id': f['id'], 'upload_id': src.get('upload_id'),
                                       'text_path': str(tp), 'outputs': outputs, 'chars': sum(map(len, pars)),
                                       # network allowance keys (HMACs, not addresses) so a refused input is refunded
                                       'ipkeys': self._ip_keys(ctx)},
                                 wall_seconds=self.wall_seconds(ctx, 'protect'))

    def protect_batch(self, ctx: Ctx, body):
        self.require(ctx, 'protect.batch')
        ups = body.get('upload_ids') or []
        need(isinstance(ups, list) and all(isinstance(u, str) for u in ups), 400, 'bad_value', 'upload_ids phải là danh sách mã UPL-')
        need(ups, 400, 'empty', 'Chọn tài liệu để bảo vệ')
        cap = plans.quota(ctx.plan, 'protect.batch_files')
        need(len(ups) <= cap, 413, 'batch_too_large', 'Gói hiện tại bảo vệ tối đa %d tài liệu một lượt' % cap)
        jobs = []
        for u in ups:
            jobs.append(self.protect(ctx, dict(body, source={'upload_id': u}, title=self.upload(ctx, u)['filename']))['job_id'])
        return {'job_ids': jobs}

    # ------------------------------------------------------------------------------------------ jobs / artifacts
    def job(self, ctx: Ctx, jid):
        j = self.db.one('SELECT id, kind, status, progress, stage, spec, result, error, created, started, finished, via '
                        'FROM jobs WHERE id=? AND workspace_id=?', (jid, ctx.workspace_id))
        need(j, 404, 'not_found', 'Không tìm thấy tác vụ')
        j['meta'] = {k: v for k, v in (jload(j.pop('spec'), {}) or {}).items() if k not in ('text_path', 'path')}
        j['result'] = jload(j['result'], None)
        j['error'] = jload(j['error'], None)
        return j

    def jobs(self, ctx: Ctx, limit=30):
        rows = self.db.all('SELECT id, kind, status, progress, stage, created, finished, spec FROM jobs WHERE workspace_id=? '
                           'ORDER BY created DESC LIMIT ?', (ctx.workspace_id, limit))
        for r in rows:
            m = jload(r.pop('spec'), {}) or {}
            r['title'] = m.get('title') or m.get('filename') or ''
        return rows

    def cancel_job(self, ctx: Ctx, jid):
        self.job(ctx, jid)
        self.runner.cancel(jid)
        self.log(ctx, 'job.cancel', 'job', jid)

    def add_artifact(self, ws, kind, src: Path, filename, job_id=None, meta=None, expect_sha=None):
        data_sha = sha256_file(src)
        if expect_sha and data_sha != expect_sha:
            raise RuntimeError('artifact bytes differ from the checked bytes')
        aid = ids.new('ART')
        ext = {'pdf': '.pdf', 'html': '.html', 'png': '.png', 'json': '.json'}.get(kind, '.bin')
        dest = self.ws_dir(ws, 'artifacts') / (aid + ext)
        shutil.move(str(src), str(dest))
        self.db.run('INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (aid, ws, kind, _safe_name(filename, aid + ext), str(dest), data_sha, dest.stat().st_size, job_id,
                     jdump(meta or {}), now(), None))
        return aid

    def artifact(self, ctx: Ctx, aid, check=True, release_ok=False):
        a = self.db.one('SELECT * FROM artifacts WHERE id=? AND workspace_id=? AND deleted IS NULL', (aid, ctx.workspace_id))
        need(a, 404, 'not_found', 'Không tìm thấy tệp')
        if not release_ok:
            # a release PDF leaves only through release_file/batch_zip, which record the download (withdraw depends on it)
            need(not self.db.one('SELECT 1 FROM releases WHERE artifact_id=?', (aid,)), 404, 'not_found', 'Không tìm thấy tệp')
        p = Path(a['path'])
        need(p.is_file(), 410, 'gone', 'Tệp không còn trên máy')
        if check:
            need(sha256_file(p) == a['sha256'], 500, 'integrity', 'Tệp đã bị thay đổi sau khi kiểm định: không trả về')
        return a, p

    # ------------------------------------------------------------------------------------------ Trace: documents
    def documents(self, ctx: Ctx, q='', archived=False):
        rows = self.db.all('SELECT d.id, d.title, d.created, d.updated, d.archived, d.current_version, '
                           '(SELECT COUNT(*) FROM versions v WHERE v.document_id=d.id) versions, '
                           "(SELECT COUNT(*) FROM releases r WHERE r.document_id=d.id AND r.status IN ('ready','delivered')) releases "
                           'FROM documents d WHERE d.workspace_id=? AND (d.archived IS NULL OR ?) ORDER BY d.updated DESC',
                           (ctx.workspace_id, 1 if archived else 0))
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r['title'].lower() or ql in r['id'].lower()]
        for r in rows:
            r['version'] = self._version_row(ctx, r['current_version']) if r['current_version'] else None
        return rows

    def document(self, ctx: Ctx, did):
        d = self.db.one('SELECT * FROM documents WHERE id=? AND workspace_id=?', (did, ctx.workspace_id))
        need(d, 404, 'not_found', 'Không tìm thấy tài liệu')
        d['versions'] = [self._version_row(ctx, v['id']) for v in
                         self.db.all('SELECT id FROM versions WHERE document_id=? ORDER BY number DESC', (did,))]
        d['stats'] = self.db.one("SELECT COUNT(*) total, SUM(status='ready') ready, SUM(status='delivered') delivered, "
                                 "SUM(status='withdrawn') withdrawn, SUM(status IN ('refused','interrupted')) refused "
                                 'FROM releases WHERE document_id=? AND workspace_id=?', (did, ctx.workspace_id))
        return d

    def _version_row(self, ctx, vid):
        v = self.db.one('SELECT v.*, f.family font_family FROM versions v LEFT JOIN fonts f ON f.id=v.font_id '
                        'WHERE v.id=? AND v.workspace_id=?', (vid, ctx.workspace_id))
        if not v:
            return None
        v.pop('text_path', None)
        v['capacity'] = self.capacity(v.get('positions'))
        v['preview_artifact'] = (self.db.one("SELECT id FROM artifacts WHERE workspace_id=? AND json_extract(meta,'$.version_id')=? "
                                             "AND kind='png' AND deleted IS NULL", (ctx.workspace_id, vid)) or {}).get('id')
        return v

    @staticmethod
    def capacity(positions):
        if positions is None:
            return {'level': 'unknown', 'label': 'Chưa đo'}
        if positions < config.TRACE_MIN_POSITIONS:
            return {'level': 'insufficient', 'positions': positions,
                    'label': 'Không đủ: %d vị trí dấu, cần ít nhất %d' % (positions, config.TRACE_MIN_POSITIONS),
                    'help': 'Văn bản quá ngắn để nhận diện bản phát hành. Thêm nội dung (khoảng 100 từ trở lên).'}
        if positions < config.TRACE_GOOD_POSITIONS:
            return {'level': 'tight', 'positions': positions,
                    'label': 'Sát ngưỡng: %d vị trí dấu' % positions,
                    'help': 'Nhận diện được khi cả tệp bị chia sẻ nguyên trạng; một trích đoạn ngắn có thể không đủ bằng chứng.'}
        return {'level': 'good', 'positions': positions, 'label': 'Tốt: %d vị trí dấu' % positions,
                'help': 'Đủ cho tệp chia sẻ nguyên trạng và phần lớn các trích đoạn dài.'}

    def create_document(self, ctx: Ctx, body):
        self.need_email(ctx, 'dùng Trace')
        self.require(ctx, 'trace')
        need(ctx.at_least('editor'), 403, 'forbidden', 'Không có quyền')
        title = str(body.get('title') or '').strip()[:160]
        need(title, 400, 'bad_title', 'Đặt tên cho tài liệu')
        did = ids.new('DOC')
        t = now()
        self.db.run('INSERT INTO documents VALUES (?,?,?,?,?,?,?)', (did, ctx.workspace_id, title, t, t, None, None))
        self.log(ctx, 'document.create', 'document', did)
        out = self.new_version(ctx, did, body)
        return dict(out, document_id=did)

    @_admitted
    def new_version(self, ctx: Ctx, did, body):
        self.require(ctx, 'trace')
        d = self.db.one('SELECT * FROM documents WHERE id=? AND workspace_id=?', (did, ctx.workspace_id))
        need(d, 404, 'not_found', 'Không tìm thấy tài liệu')
        need(not d['archived'], 409, 'archived', 'Tài liệu đã lưu trữ')
        f = self.font(ctx, body.get('font_id'))
        src = _source_of(body)
        if src.get('upload_id'):
            self.require(ctx, 'protect.upload')
        pars = self._source_paragraphs(ctx, src, plans.quota(ctx.plan, 'protect.max_chars'))
        self.check_glyphs(f, pars)
        self.queue_guard(ctx)
        cost = self.charge_api(ctx, 'register', 1, did)
        try:
            return self._submit_version(ctx, d, did, f, pars, src, body)
        except BaseException:
            self.refund_api(ctx, 'register', cost, did)
            raise

    def _submit_version(self, ctx, d, did, f, pars, src, body):
        vid = ids.new('VER')
        vdir = self.ws_dir(ctx.workspace_id, 'versions')
        tp = vdir / (vid + '.json')
        raw = json.dumps(pars, ensure_ascii=False)
        tp.write_text(raw, encoding='utf-8')
        with self.db.tx() as c:
            n = c.execute('SELECT COALESCE(MAX(number),0)+1 FROM versions WHERE document_id=?', (did,)).fetchone()[0]
            c.execute('INSERT INTO versions (id, document_id, workspace_id, number, source, upload_id, font_id, chars, words, '
                      'paragraphs, text_path, text_sha256, status, note, created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                      (vid, did, ctx.workspace_id, n, 'upload' if src.get('upload_id') else 'text', src.get('upload_id'),
                       f['id'], sum(map(len, pars)), sum(len(p.split()) for p in pars), len(pars), str(tp),
                       hashlib.sha256(raw.encode()).hexdigest(), 'registering', str(body.get('note') or '')[:300], now()))
            c.execute('UPDATE documents SET updated=? WHERE id=?', (now(), did))
        jid = self.runner.submit(ctx.workspace_id, ctx.user_id, 'register',
                                 {'font': self.font_spec(f), 'text_path': str(tp), 'registry': str(self.registry_path(ctx.workspace_id)),
                                  'key': str(self.key_path(ctx.workspace_id)), 'out_dir': str(vdir / ('prev-' + vid))},
                                 ctx.via, meta={'version_id': vid, 'document_id': did, 'title': d['title']})
        self.log(ctx, 'version.create', 'version', vid, {'document': did, 'number': n})
        return {'version_id': vid, 'job_id': jid, 'number': n}

    def version_text(self, ctx: Ctx, vid):
        v = self.db.one('SELECT text_path FROM versions WHERE id=? AND workspace_id=?', (vid, ctx.workspace_id))
        need(v, 404, 'not_found', 'Không tìm thấy phiên bản')
        return json.loads(Path(v['text_path']).read_text(encoding='utf-8'))

    def archive_document(self, ctx: Ctx, did, archived=True):
        need(ctx.at_least('operator'), 403, 'forbidden', 'Cần quyền người vận hành')
        r = self.db.run('UPDATE documents SET archived=? WHERE id=? AND workspace_id=?', (now() if archived else None, did, ctx.workspace_id))
        need(r.rowcount, 404, 'not_found', 'Không tìm thấy tài liệu')
        self.log(ctx, 'document.archive' if archived else 'document.unarchive', 'document', did)

    def set_current_version(self, ctx: Ctx, did, vid):
        v = self.db.one("SELECT * FROM versions WHERE id=? AND document_id=? AND workspace_id=? AND status='ready'",
                        (vid, did, ctx.workspace_id))
        need(v, 409, 'not_ready', 'Chỉ chọn được phiên bản đã sẵn sàng')
        self.db.run('UPDATE documents SET current_version=?, updated=? WHERE id=?', (vid, now(), did))
        self.log(ctx, 'document.current_version', 'document', did, {'version': vid})

    # ------------------------------------------------------------------------------------------ Trace: releases
    RECIPIENT_FIELDS = ('recipient_ref', 'recipient_name', 'recipient_contact', 'order_ref', 'amount', 'paid_at')

    def _clean_recipient(self, r, i):
        out = {}
        ref = str(r.get('recipient_ref') or '').strip()[:60]
        if not ref:
            ref = 'R-%04d' % i
        need(re.fullmatch(r'[\w .\-#/:]{1,60}', ref, re.U), 400, 'bad_recipient_ref',
             'Mã người nhận dòng %d chỉ gồm chữ, số, dấu cách và - _ . # / :' % i)
        out['recipient_ref'] = ref
        out['recipient_name'] = str(r.get('recipient_name') or '').strip()[:120]
        out['recipient_contact'] = str(r.get('recipient_contact') or '').strip()[:160]
        out['order_ref'] = str(r.get('order_ref') or '').strip()[:80]
        amt = str(r.get('amount') if r.get('amount') is not None else '').strip().replace('.', '').replace(',', '').replace(' ', '')
        if amt:
            need(re.fullmatch(r'\d{1,12}', amt), 400, 'bad_amount', 'Số tiền dòng %d phải là số nguyên (đồng)' % i)
        out['amount'] = int(amt) if amt else None
        out['paid_at'] = str(r.get('paid_at') or '').strip()[:40]
        return out

    def parse_csv(self, ctx: Ctx, data: bytes):
        self.require(ctx, 'trace.csv')
        need(len(data) <= config.MAX_CSV_BYTES, 413, 'too_large', 'CSV tối đa 2 MB')
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise Problem(400, 'bad_encoding', 'CSV phải mã hoá UTF-8')
        dialect = 'excel'
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t')
        except csv.Error:
            pass
        rd = csv.DictReader(io.StringIO(text), dialect=dialect)
        alias = {'recipient_ref': ('recipient_ref', 'ma_nguoi_nhan', 'mã người nhận', 'ref', 'ma'),
                 'recipient_name': ('recipient_name', 'ten', 'tên', 'name', 'ho_ten', 'họ tên'),
                 'recipient_contact': ('recipient_contact', 'email', 'lien_he', 'liên hệ', 'contact', 'sdt', 'phone'),
                 'order_ref': ('order_ref', 'ma_don', 'mã đơn', 'order', 'order_id', 'don_hang'),
                 'amount': ('amount', 'so_tien', 'số tiền', 'tien', 'gia'),
                 'paid_at': ('paid_at', 'thoi_gian', 'thời gian', 'ngay_thanh_toan', 'paid', 'date')}
        cols = {}
        for h in rd.fieldnames or []:
            hl = (h or '').strip().lower()
            for k, al in alias.items():
                if hl in al:
                    cols[h] = k
        need(cols, 400, 'bad_header', 'Không nhận ra cột nào. Dòng đầu cần có tên cột, ví dụ: ma_nguoi_nhan,ten,email,ma_don,so_tien')
        rows, errors = [], []
        limit = plans.quota(ctx.plan, 'trace.batch_max')
        for i, r in enumerate(rd, 1):
            if i > limit:
                errors.append('chỉ đọc %d dòng đầu (giới hạn của gói)' % limit)
                break
            try:
                rows.append(self._clean_recipient({cols[k]: v for k, v in r.items() if k in cols}, i))
            except Problem as p:
                errors.append(p.message)
        refs = [r['recipient_ref'] for r in rows]
        dup = sorted({x for x in refs if refs.count(x) > 1})
        if dup:
            errors.append('mã người nhận trùng: %s' % ', '.join(dup[:5]))
        return {'rows': rows, 'errors': errors[:20], 'columns': sorted(set(cols.values()))}

    @_admitted
    def issue(self, ctx: Ctx, vid, recipients, source='ui'):
        self.require(ctx, 'trace')
        v = self.db.one('SELECT * FROM versions WHERE id=? AND workspace_id=?', (vid, ctx.workspace_id))
        need(v, 404, 'not_found', 'Không tìm thấy phiên bản')
        need(v['status'] == 'ready', 409, 'version_not_ready', 'Phiên bản chưa sẵn sàng để phát hành')
        need((v['positions'] or 0) >= config.TRACE_MIN_POSITIONS, 409, 'insufficient_capacity',
             'Văn bản quá ngắn để truy vết (%d vị trí dấu, cần %d)' % (v['positions'] or 0, config.TRACE_MIN_POSITIONS))
        need(isinstance(recipients, list) and all(isinstance(r, dict) for r in recipients), 400, 'bad_value',
             'recipients phải là danh sách đối tượng, ví dụ [{"recipient_ref": "R-0001"}]')
        need(recipients, 400, 'empty', 'Thêm ít nhất một người nhận')
        lim = plans.quota(ctx.plan, 'trace.batch_max')
        need(len(recipients) <= lim, 413, 'batch_too_large', 'Gói hiện tại phát hành tối đa %d bản một lượt' % lim)
        rec = [self._clean_recipient(r, i) for i, r in enumerate(recipients, 1)]
        # issuing runs ~2.2 s a copy on the server's one render slot: a batch must fit the plan's job time (estimated
        # before queuing, not discovered after ten minutes), and the plan caps the copies of a day
        wall = self.wall_seconds(ctx, 'issue')
        per_batch = int((wall - config.ISSUE_OVERHEAD_SECONDS) / config.ISSUE_SECONDS_PER_COPY)
        need(len(rec) <= per_batch, 413, 'batch_too_slow',
             'Lượt %d bản cần khoảng %d phút, quá thời gian cho một tác vụ của gói %s (%d phút). Chia thành các lượt '
             'tối đa %d bản.' % (len(rec), (config.ISSUE_OVERHEAD_SECONDS + config.ISSUE_SECONDS_PER_COPY * len(rec)) // 60 + 1,
                                 plans.LABELS[ctx.plan], wall // 60, per_batch), limit=per_batch)
        day_cap = plans.quota(ctx.plan, 'trace.copies_per_day')
        used = self.usage_get(ctx.workspace_id, 'issue_copies')
        need(used + len(rec) <= day_cap, 429, 'daily_quota',
             'Hôm nay đã phát hành %d bản; gói %s cho tối đa %d bản mỗi ngày (còn %d).'
             % (used, plans.LABELS[ctx.plan], day_cap, max(0, day_cap - used)), limit=day_cap, used=used)
        self.queue_guard(ctx)
        self.storage_guard(ctx, 0)
        f = self.db.one('SELECT * FROM fonts WHERE id=?', (v['font_id'],))
        need(f and Path(f['path']).is_file(), 409, 'font_missing', 'Font của phiên bản này không còn trên máy')
        cost = self.charge_api(ctx, 'issue', len(rec), vid)
        try:
            out = self._submit_issue(ctx, v, vid, f, rec, source)
        except BaseException:
            self.refund_api(ctx, 'issue', cost, vid)
            raise
        self.usage_add(ctx.workspace_id, 'issue_copies', len(rec))
        return out

    def _submit_issue(self, ctx, v, vid, f, rec, source):
        bid = ids.new('BAT')
        copies = []
        with self.db.tx() as c:
            c.execute('INSERT INTO batches (id, workspace_id, version_id, count, status, source, created) VALUES (?,?,?,?,?,?,?)',
                      (bid, ctx.workspace_id, vid, len(rec), 'queued', source, now()))
            for r in rec:
                cid = ids.new('CPY')
                copies.append({'copy_id': cid})
                c.execute('INSERT INTO releases (id, workspace_id, document_id, version_id, registry_doc_id, batch_id, '
                          'recipient_ref, recipient_name, recipient_contact, order_ref, amount, paid_at, status, created, created_by) '
                          'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                          (cid, ctx.workspace_id, v['document_id'], vid, v['registry_doc_id'], bid, r['recipient_ref'],
                           r['recipient_name'], r['recipient_contact'], r['order_ref'], r['amount'], r['paid_at'],
                           'issuing', now(), ctx.user_id))
        jid = self.runner.submit(ctx.workspace_id, ctx.user_id, 'issue',
                                 {'font': self.font_spec(f), 'registry': str(self.registry_path(ctx.workspace_id)),
                                  'key': str(self.key_path(ctx.workspace_id)), 'doc_id': v['registry_doc_id'],
                                  'copies': copies, 'out_dir': str(self.ws_dir(ctx.workspace_id, 'work') / ('issue-' + bid))},
                                 ctx.via, meta={'batch_id': bid, 'version_id': vid, 'count': len(copies)},
                                 wall_seconds=self.wall_seconds(ctx, 'issue'))
        self.db.run('UPDATE batches SET job_id=? WHERE id=?', (jid, bid))
        self.log(ctx, 'release.issue', 'batch', bid, {'version': vid, 'count': len(copies)})
        return {'batch_id': bid, 'job_id': jid, 'copy_ids': [c['copy_id'] for c in copies]}

    def releases(self, ctx: Ctx, document_id=None, batch_id=None, status=None, q='', limit=200, offset=0):
        sql = ('SELECT r.id, r.document_id, r.version_id, r.batch_id, r.recipient_ref, r.recipient_name, r.order_ref, r.amount, '
               'r.currency, r.paid_at, r.status, r.artifact_id, r.error, r.created, r.issued, r.delivered, d.title document_title, '
               'v.number version_number FROM releases r JOIN documents d ON d.id=r.document_id JOIN versions v ON v.id=r.version_id '
               'WHERE r.workspace_id=?')
        args = [ctx.workspace_id]
        if document_id:
            sql += ' AND r.document_id=?'
            args.append(document_id)
        if batch_id:
            sql += ' AND r.batch_id=?'
            args.append(batch_id)
        if status:
            sql += ' AND r.status=?'
            args.append(status)
        if q:
            sql += ' AND (r.id LIKE ? OR r.recipient_ref LIKE ? OR r.order_ref LIKE ? OR r.recipient_name LIKE ?)'
            like = '%' + q.strip()[:60] + '%'
            args += [like, like, like, like]
        sql += ' ORDER BY r.created DESC LIMIT ? OFFSET ?'
        args += [as_int(limit, 1, 500, 'limit 1-500', 200), as_int(offset, 0, 10 ** 7, 'offset', 0)]
        return self.db.all(sql, args)

    def release(self, ctx: Ctx, cid):
        r = self.db.one('SELECT r.*, d.title document_title, v.number version_number FROM releases r JOIN documents d ON d.id=r.document_id '
                        'JOIN versions v ON v.id=r.version_id WHERE r.id=? AND r.workspace_id=?', (cid, ctx.workspace_id))
        need(r, 404, 'not_found', 'Không tìm thấy bản phát hành')
        r.pop('registry_doc_id', None)
        r.pop('copy_index', None)
        return r

    def lookup(self, ctx: Ctx, value):
        cid = ids.parse(value, 'CPY')
        need(cid, 400, 'bad_id', 'Mã bản phát hành không hợp lệ (dạng CPY-XXXX-XXXX-XXXX-XXXX-X, kiểm tra ký tự cuối)')
        return self.release(ctx, cid)

    def mark_delivered(self, ctx: Ctx, cid):
        r = self.release(ctx, cid)
        need(r['status'] == 'ready', 409, 'bad_status', 'Chỉ đánh dấu đã giao cho bản đang sẵn sàng')
        self.db.run("UPDATE releases SET status='delivered', delivered=? WHERE id=? AND workspace_id=?", (now(), cid, ctx.workspace_id))
        self.log(ctx, 'release.delivered', 'release', cid)

    def withdraw(self, ctx: Ctx, cid):
        """A copy that was never delivered can be withdrawn: the registry marks it refused, so it can never be an
        accusation candidate. A delivered copy cannot be withdrawn (its marks may already be out there)."""
        need(ctx.at_least('operator'), 403, 'forbidden', 'Cần quyền người vận hành')
        row = self.db.one('SELECT * FROM releases WHERE id=? AND workspace_id=?', (cid, ctx.workspace_id))
        need(row, 404, 'not_found', 'Không tìm thấy bản phát hành')
        need(row['status'] == 'ready', 409, 'bad_status', 'Chỉ thu hồi được bản chưa giao')
        dl = row['downloaded'] or self.db.one("SELECT 1 FROM activity WHERE workspace_id=? AND action='release.download' AND object_id=?",
                                              (ctx.workspace_id, cid))
        need(not dl, 409, 'downloaded', 'Bản này đã được tải xuống nên có thể đã ra ngoài: không thu hồi được')
        # atomic against a concurrent download: only a still-ready, never-downloaded row is withdrawn
        cur = self.db.run("UPDATE releases SET status='withdrawing' WHERE id=? AND status='ready' AND downloaded IS NULL", (cid,))
        need(cur.rowcount == 1, 409, 'downloaded', 'Bản này vừa được tải xuống: không thu hồi được')
        try:
            self.refuse_label(ctx.workspace_id, row['registry_doc_id'], cid, 'withdrawn before delivery')
        except Exception:
            self.db.run("UPDATE releases SET status='ready' WHERE id=? AND status='withdrawing'", (cid,))
            raise Problem(503, 'registry_busy', 'Sổ đăng ký đang bận, chưa thu hồi được. Thử lại sau ít phút.')
        self.db.run("UPDATE releases SET status='withdrawn' WHERE id=?", (cid,))
        if row['artifact_id']:
            a = self.db.one('SELECT path FROM artifacts WHERE id=?', (row['artifact_id'],))
            self.db.run('UPDATE artifacts SET deleted=? WHERE id=?', (time.time(), row['artifact_id']))
            if a:
                Path(a['path']).unlink(missing_ok=True)
        self.log(ctx, 'release.withdraw', 'release', cid)

    def refuse_label(self, ws, reg_doc, label, reason):
        """Mark the registry row(s) carrying this Copy ID refused. Found by label, not index: after a registry
        restore an index can be reissued to a different copy, a label (random CPY id) never is."""
        rp = self.registry_path(ws)
        if not rp.exists():
            return 0
        from shield.trace.registry import Registry
        reg = Registry(rp, create=False)
        n = 0
        try:
            for idx, lab, refused in reg.copy_status(reg_doc):
                if lab == label and refused is None:
                    reg.refuse_copy(reg_doc, idx, reason=reason)
                    n += 1
        finally:
            reg.close()
        return n

    def release_file(self, ctx: Ctx, cid):
        r = self.db.one('SELECT * FROM releases WHERE id=? AND workspace_id=?', (cid, ctx.workspace_id))
        need(r, 404, 'not_found', 'Không tìm thấy bản phát hành')
        need(r['status'] in ('ready', 'delivered') and r['artifact_id'], 409, 'not_available', 'Bản này không có tệp để tải')
        a, p = self.artifact(ctx, r['artifact_id'], release_ok=True)
        cur = self.db.run("UPDATE releases SET downloaded=COALESCE(downloaded, ?) WHERE id=? AND status IN ('ready','delivered')",
                          (time.time(), cid))
        need(cur.rowcount == 1, 409, 'not_available', 'Bản này vừa bị thu hồi')
        self.log(ctx, 'release.download', 'release', cid)
        return p, '%s.pdf' % cid

    def batch_zip(self, ctx: Ctx, bid):
        b = self.db.one('SELECT * FROM batches WHERE id=? AND workspace_id=?', (bid, ctx.workspace_id))
        need(b, 404, 'not_found', 'Không tìm thấy lượt phát hành')
        rows = self.db.all("SELECT * FROM releases WHERE batch_id=? AND workspace_id=? AND status IN ('ready','delivered')",
                           (bid, ctx.workspace_id))
        need(rows, 409, 'empty', 'Lượt này chưa có bản nào sẵn sàng')
        buf = tempfile.TemporaryFile()           # streamed to the client from disk (redteam1 T5b: no copy in memory)
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as z:
            lines = ['copy_id,recipient_ref,order_ref,sha256']
            for r in rows:
                cur = self.db.run("UPDATE releases SET downloaded=COALESCE(downloaded, ?) WHERE id=? AND status IN ('ready','delivered')",
                                  (time.time(), r['id']))
                if cur.rowcount != 1:
                    continue                                 # withdrawn meanwhile
                a, p = self.artifact(ctx, r['artifact_id'], release_ok=True)
                z.write(p, '%s.pdf' % r['id'])
                lines.append(','.join(_csv_cell(x) for x in (r['id'], r['recipient_ref'], r['order_ref'], a['sha256'])))
            z.writestr('danh-sach.csv', '﻿' + '\n'.join(lines) + '\n')
        for r in rows:
            self.log(ctx, 'release.download', 'release', r['id'], {'batch': bid})
        size = buf.tell()
        buf.seek(0)
        return buf, size, 'phat-hanh-%s.zip' % bid

    def batch(self, ctx: Ctx, bid):
        b = self.db.one('SELECT * FROM batches WHERE id=? AND workspace_id=?', (bid, ctx.workspace_id))
        need(b, 404, 'not_found', 'Không tìm thấy lượt phát hành')
        return b

    def batches(self, ctx: Ctx, limit=50):
        return self.db.all('SELECT b.*, d.title document_title, v.number version_number FROM batches b JOIN versions v ON v.id=b.version_id '
                           'JOIN documents d ON d.id=v.document_id WHERE b.workspace_id=? ORDER BY b.created DESC LIMIT ?',
                           (ctx.workspace_id, limit))

    def export_releases_csv(self, ctx: Ctx, document_id=None):
        self.need_email(ctx, 'tải danh sách bản phát hành')
        rows = self.releases(ctx, document_id=document_id, limit=500)
        lines = ['copy_id,document,version,recipient_ref,order_ref,amount,status,issued']
        for r in rows:
            lines.append(','.join(_csv_cell(x) for x in (r['id'], r['document_title'], r['version_number'], r['recipient_ref'],
                                                          r['order_ref'], r['amount'] or '', r['status'],
                                                          time.strftime('%Y-%m-%d %H:%M', time.localtime(r['issued'])) if r['issued'] else '')))
        self.log(ctx, 'release.export', 'document', document_id or '')
        return ('﻿' + '\n'.join(lines) + '\n').encode('utf-8')

    # ------------------------------------------------------------------------------------------ verify
    @_admitted
    def verify(self, ctx: Ctx, version_id, filename, data: bytes, pages=None):
        need(ctx.via == 'ui', 403, 'forbidden', 'Đối chiếu không có qua API (để tránh bị dùng làm "máy dò" dấu)')
        need(ctx.at_least('operator'), 403, 'forbidden', 'Chỉ chủ hoặc người vận hành đối chiếu được bản nghi vấn')
        self.require(ctx, 'verify')
        v = self.db.one("SELECT * FROM versions WHERE id=? AND workspace_id=?", (version_id, ctx.workspace_id))
        need(v and v['status'] == 'ready', 404, 'not_found', 'Chọn một phiên bản tài liệu đã sẵn sàng')
        need(data, 400, 'empty', 'Tệp rỗng')
        from .formats import sniff
        kind = sniff(data, filename)
        need(kind in ('pdf', 'png', 'jpeg'), 415, 'unsupported_format', 'Nhận PDF hoặc ảnh chụp PNG / JPEG')
        need(len(data) <= (config.MAX_DOC_BYTES if kind == 'pdf' else config.MAX_IMAGE_BYTES), 413, 'too_large', 'Tệp quá lớn')
        sha = hashlib.sha256(data).hexdigest()
        old = self.db.one('SELECT * FROM verifications WHERE version_id=? AND evidence_sha256=?', (version_id, sha))
        if old and old['status'] in ('done', 'running'):
            return dict(self._verification_out(old), repeated=True)
        busy = self.db.one("SELECT COUNT(*) n FROM jobs WHERE workspace_id=? AND kind='verify' AND status IN ('queued','running')",
                           (ctx.workspace_id,))['n']
        need(busy < config.MAX_VERIFY_QUEUED, 429, 'verify_busy',
             'Đang có %d lượt đối chiếu chờ xử lý. Chờ các lượt này xong rồi gửi tiếp.' % busy)
        n = self.db.one('SELECT COUNT(*) n FROM verifications WHERE workspace_id=? AND created > ?',
                        (ctx.workspace_id, now() - 86400))['n']
        need(n < config.VERIFY_PER_DAY, 429, 'verify_quota', 'Đã đối chiếu %d lần trong 24 giờ qua (giới hạn %d)' % (n, config.VERIFY_PER_DAY))
        self.queue_guard(ctx)
        self.storage_guard(ctx, len(data))
        if kind == 'pdf':
            pages = None
        else:
            pages = sorted({max(0, int(p)) for p in (pages or [0])})[:8]
        vfid = ids.new('VFY')
        ev = self.ws_dir(ctx.workspace_id, 'evidence') / ('%s.%s' % (vfid, 'pdf' if kind == 'pdf' else kind))
        ev.write_bytes(data)
        if old:
            self.db.run('DELETE FROM verifications WHERE id=?', (old['id'],))   # a failed run may be retried
        self.db.run('INSERT INTO verifications (id, workspace_id, document_id, version_id, evidence_sha256, evidence_kind, page, status, '
                    'user_id, created) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (vfid, ctx.workspace_id, v['document_id'], version_id, sha, 'pdf' if kind == 'pdf' else 'image',
                     None if pages is None else pages[0], 'running', ctx.user_id, now()))
        jid = self.runner.submit(ctx.workspace_id, ctx.user_id, 'verify',
                                 {'registry': str(self.registry_path(ctx.workspace_id)), 'key': str(self.key_path(ctx.workspace_id)),
                                  'doc_id': v['registry_doc_id'], 'evidence_path': str(ev),
                                  'kind': 'pdf' if kind == 'pdf' else 'image', 'pages': pages},
                                 ctx.via, meta={'verification_id': vfid, 'version_id': version_id})
        self.db.run('UPDATE verifications SET job_id=? WHERE id=?', (jid, vfid))
        self.log(ctx, 'verify.start', 'verification', vfid, {'version': version_id, 'kind': kind})
        return {'verification_id': vfid, 'job_id': jid}

    def _verification_out(self, row):
        r = dict(row)
        r['result'] = jload(r.get('result'), None)
        r.pop('evidence_sha256', None)
        return r

    def verification(self, ctx: Ctx, vfid):
        need(ctx.at_least('operator'), 403, 'forbidden', 'Chỉ chủ hoặc người vận hành xem được kết quả đối chiếu')
        r = self.db.one('SELECT * FROM verifications WHERE id=? AND workspace_id=?', (vfid, ctx.workspace_id))
        need(r, 404, 'not_found', 'Không tìm thấy lượt đối chiếu')
        return self._verification_out(r)

    def verifications(self, ctx: Ctx, limit=100):
        need(ctx.at_least('operator'), 403, 'forbidden', 'Chỉ chủ hoặc người vận hành xem được lịch sử đối chiếu')
        rows = self.db.all('SELECT v.id, v.document_id, v.version_id, v.evidence_kind, v.page, v.status, v.decision, v.matched_copy_id, '
                           'v.created, d.title document_title FROM verifications v JOIN documents d ON d.id=v.document_id '
                           'WHERE v.workspace_id=? ORDER BY v.created DESC LIMIT ?', (ctx.workspace_id, limit))
        return rows

    # ------------------------------------------------------------------------------------------ overview
    def overview(self, ctx: Ctx):
        ws = ctx.workspace_id
        one = lambda sql: self.db.one(sql, (ws,))
        rel = one("SELECT COUNT(*) total, SUM(status='ready') ready, SUM(status='delivered') delivered, "
                  "SUM(status IN ('refused','interrupted')) refused, SUM(status='withdrawn') withdrawn FROM releases WHERE workspace_id=?")
        return {
            'documents': one('SELECT COUNT(*) n FROM documents WHERE workspace_id=? AND archived IS NULL')['n'],
            'releases': {k: v or 0 for k, v in rel.items()},
            'verifications': one('SELECT COUNT(*) n FROM verifications WHERE workspace_id=?')['n'],
            'protected': one("SELECT COUNT(*) n FROM jobs WHERE workspace_id=? AND kind='protect' AND status='done'")['n'],
            'running': one("SELECT COUNT(*) n FROM jobs WHERE workspace_id=? AND status IN ('queued','running')")['n'],
            'usage_today': {'protect': self.usage_get(ws, 'protect'), 'protect_limit': plans.quota(ctx.plan, 'protect.per_day')},
            'recent_jobs': self.jobs(ctx, 6),
            'recent_activity': self.activity(ctx, 8),
        }

    # ------------------------------------------------------------------------------------------ backup / retention
    def backup(self, ctx: Ctx):
        need(ctx.at_least('owner'), 403, 'forbidden', 'Chỉ chủ không gian làm việc sao lưu được')
        self.need_email(ctx, 'sao lưu')
        need(self.usage_get(ctx.workspace_id, 'backup') < config.BACKUPS_PER_DAY, 429, 'daily_quota',
             'Đã sao lưu %d lần hôm nay. Bản sao lưu mới nhất vẫn ở thư mục backups.' % config.BACKUPS_PER_DAY)
        self.disk_guard()
        self.usage_add(ctx.workspace_id, 'backup')
        stamp = time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3)
        d = self.data / 'backups' / ('%s-%s' % (stamp, ctx.workspace_id))
        d.mkdir(parents=True)
        self.db.backup_to(d / 'shield.sqlite')
        _keep_only_workspace(d / 'shield.sqlite', ctx.workspace_id)
        rp = self.registry_path(ctx.workspace_id)
        if rp.exists():
            import sqlite3
            src, dst = sqlite3.connect(str(rp)), sqlite3.connect(str(d / 'registry.sqlite'))
            try:
                src.backup(dst)
            finally:
                src.close()
                dst.close()
        (d / 'README.txt').write_text('Bản sao cơ sở dữ liệu Shield và sổ đăng ký Trace (%s).\n'
                                      'Khoá phát hành (keys/) KHÔNG nằm trong bản sao này: sao lưu khoá riêng, ở nơi khác.\n'
                                      'Khôi phục sổ đăng ký cũ không làm cấp trùng mã: mỗi lần phát hành có nonce ngẫu nhiên riêng.\n'
                                      % stamp, encoding='utf-8')
        # rotation: the newest BACKUPS_KEEP of this workspace stay (names start with the time stamp)
        mine = sorted(b for b in (self.data / 'backups').glob('*-' + ctx.workspace_id) if b.is_dir())
        for old in mine[:-config.BACKUPS_KEEP]:
            shutil.rmtree(old, ignore_errors=True)
        self.log(ctx, 'backup.create', 'workspace', ctx.workspace_id, {'folder': d.name})
        return {'folder': str(d)}

    def purge_expired_contacts(self):
        n = 0
        for w in self.db.all('SELECT id, settings FROM workspaces'):
            days = (jload(w['settings'], {}) or {}).get('retention_days', config.DEFAULT_RETENTION_DAYS)
            # personal and payment data go; the recipient code and order code stay so the copy can still be looked up
            r = self.db.run("UPDATE releases SET recipient_name='', recipient_contact='', amount=NULL, paid_at='', contact_purged=? "
                            "WHERE workspace_id=? AND contact_purged IS NULL AND created < ?",
                            (now(), w['id'], now() - days * 86400))
            n += r.rowcount
        return n

    def cleanup_uploads(self):
        """Raw uploads that never became a document are removed after UPLOAD_KEEP_HOURS."""
        cut = now() - config.UPLOAD_KEEP_HOURS * 3600
        for u in self.db.all('SELECT * FROM uploads WHERE created < ?', (cut,)):
            used = self.db.one('SELECT 1 FROM versions WHERE upload_id=?', (u['id'],))
            text_json = self.ws_dir(u['workspace_id'], 'uploads') / (u['id'] + '.json')
            for p in ([] if used else [Path(u['path']), text_json]):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
            audit = jload(u['audit'], None)
            if isinstance(audit, dict) and audit.get('preview'):
                audit['preview'] = []                        # the extracted paragraphs shown at upload time
                self.db.run('UPDATE uploads SET audit=? WHERE id=?', (json.dumps(audit, ensure_ascii=False), u['id']))
        # text samples kept in finished protect jobs (shown on the result card) go after the same delay
        for j in self.db.all("SELECT id, result FROM jobs WHERE kind='protect' AND finished < ? AND result LIKE '%extract_before%'", (cut,)):
            res = jload(j['result'], None)
            if isinstance(res, dict):
                for a in res.get('artifacts') or []:
                    for k in ('extract_before', 'dom_sample', 'extract_after'):
                        a.pop(k, None)
                self.db.run('UPDATE jobs SET result=? WHERE id=?', (json.dumps(res, ensure_ascii=False), j['id']))
        # workspace backups follow the longest promise we make: the contact retention of that workspace
        for b in (self.data / 'backups').glob('*-WSP-*') if (self.data / 'backups').exists() else []:
            try:
                ws = b.name[b.name.index('WSP-'):]
                w = self.db.one('SELECT settings FROM workspaces WHERE id=?', (ws,))
                days = (jload(w['settings'], {}) or {}).get('retention_days', config.DEFAULT_RETENTION_DAYS) if w else 0
                if b.stat().st_mtime < now() - days * 86400:
                    shutil.rmtree(b)
            except (OSError, ValueError):
                pass
        for d in self.data.glob('tenants/*/work'):
            for p in d.iterdir():
                try:
                    if p.stat().st_mtime < cut:
                        shutil.rmtree(p) if p.is_dir() else p.unlink()
                except OSError:
                    pass


    def purge_old_rows(self):
        """Rows that only grow: old activity, finished jobs, usage counters, idempotency records."""
        t = now()
        self.db.run('DELETE FROM activity WHERE at < ?', (t - config.ACTIVITY_KEEP_DAYS * 86400,))
        self.db.run("DELETE FROM jobs WHERE status IN ('done','failed','cancelled','partial') AND finished < ?",
                    (t - config.JOB_KEEP_DAYS * 86400,))
        self.db.run('DELETE FROM usage WHERE day < ?', (time.strftime('%Y-%m-%d', time.localtime(t - 400 * 86400)),))
        self.db.run('DELETE FROM idempotency WHERE created < ?', (t - 7 * 86400,))

    def expire_files(self):
        """Disk is reclaimed: protect outputs after ARTIFACT_KEEP_DAYS (guests: GUEST_ARTIFACT_KEEP_DAYS), suspect files
        after EVIDENCE_KEEP_DAYS, fonts of guest workspaces nobody can open any more. Trace releases and version
        previews stay (a release is the record of what was delivered)."""
        t = now()
        for guest, days in ((1, config.GUEST_ARTIFACT_KEEP_DAYS), (0, config.ARTIFACT_KEEP_DAYS)):
            rows = self.db.all("SELECT a.id, a.path FROM artifacts a JOIN workspaces w ON w.id=a.workspace_id "
                               "WHERE a.deleted IS NULL AND w.guest=? AND a.created < ? "
                               "AND json_extract(a.meta,'$.version_id') IS NULL AND json_extract(a.meta,'$.release') IS NULL "
                               "AND a.id NOT IN (SELECT artifact_id FROM releases WHERE artifact_id IS NOT NULL) LIMIT 5000",
                               (guest, t - days * 86400))
            for a in rows:
                try:
                    Path(a['path']).unlink(missing_ok=True)
                except OSError:
                    continue
                self.db.run('UPDATE artifacts SET deleted=? WHERE id=?', (t, a['id']))
        for v in self.db.all("SELECT id, workspace_id FROM verifications WHERE status IN ('done','failed') AND created < ?",
                             (t - config.EVIDENCE_KEEP_DAYS * 86400,)):
            for p in (self.data / 'tenants' / v['workspace_id'] / 'evidence').glob(v['id'] + '.*'):
                try:
                    p.unlink()
                except OSError:
                    pass
        stale = t - 7 * 86400
        for f in self.db.all("SELECT f.id, f.path FROM fonts f JOIN workspaces w ON w.id=f.workspace_id WHERE f.deleted IS NULL "
                             "AND w.guest=1 AND w.created < ? AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.workspace_id=w.id "
                             "AND s.expires > ?)", (stale, t)):
            for path in (Path(f['path']), self.preview_path(f['id'])):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            self.db.run('UPDATE fonts SET deleted=? WHERE id=?', (t, f['id']))


_CONTROL_RX = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')
_DISPOSABLE = frozenset('''
mailinator.com guerrillamail.com guerrillamail.net guerrillamail.org guerrillamail.biz guerrillamailblock.com grr.la
sharklasers.com pokemail.net spam4.me 10minutemail.com 10minutemail.net temp-mail.org temp-mail.io tempmail.com
tempmailo.com tempmail.net tmpmail.org tmpmail.net yopmail.com yopmail.net yopmail.fr trashmail.com trashmail.de
getnada.com nada.email dispostable.com maildrop.cc throwawaymail.com fakeinbox.com mintemail.com emailondeck.com
mohmal.com tempail.com moakt.com tempr.email discard.email mailnesia.com mytemp.email burnermail.io spamgourmet.com
mail.tm 1secmail.com 1secmail.net 1secmail.org inboxkitten.com emailfake.com mailcatch.com minuteinbox.com
getairmail.com mailpoof.com tempinbox.com spambox.us trbvm.com fakemail.net dropmail.me 20minutemail.com
'''.split())
_DISPOSABLE_EXTRA = None


def disposable(email: str) -> bool:
    """A throwaway inbox domain (built-in list plus SHIELD_DISPOSABLE_FILE, one domain per line), subdomains too."""
    global _DISPOSABLE_EXTRA
    if _DISPOSABLE_EXTRA is None:
        extra = set()
        if config.DISPOSABLE_FILE:
            try:
                extra = {x.strip().lower() for x in Path(config.DISPOSABLE_FILE).read_text(encoding='utf-8').split()
                         if x.strip() and not x.startswith('#')}
            except OSError:
                pass
        _DISPOSABLE_EXTRA = frozenset(extra)
    domain = email.rpartition('@')[2].lower()
    parts = domain.split('.')
    return any('.'.join(parts[i:]) in _DISPOSABLE or '.'.join(parts[i:]) in _DISPOSABLE_EXTRA for i in range(len(parts) - 1))


def turnstile_ok(token, ip) -> bool:
    """Cloudflare Turnstile check of the widget token (only when SHIELD_TURNSTILE_SECRET is set)."""
    if not isinstance(token, str) or not 10 <= len(token) <= 4096:
        return False
    import urllib.parse
    import urllib.request
    data = urllib.parse.urlencode({'secret': config.TURNSTILE_SECRET, 'response': token, 'remoteip': ip}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                'https://challenges.cloudflare.com/turnstile/v0/siteverify', data=data, method='POST',
                headers={'User-Agent': 'vfe-shield/' + VERSION}), timeout=10) as r:
            return bool(json.loads(r.read(65536).decode('utf-8')).get('success'))
    except Exception:
        return False


def _surrogate_free_text(text: str) -> bool:
    try:
        text.encode('utf-8')
        return True
    except UnicodeEncodeError:
        return False


def _keep_only_workspace(path, ws):
    """A workspace's backup holds that workspace only: other tenants' rows, sessions, keys and login data are removed."""
    import sqlite3
    c = sqlite3.connect(str(path))
    try:
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for t in tables:
            cols = [r[1] for r in c.execute('PRAGMA table_info("%s")' % t)]
            if t == 'workspaces':
                c.execute('DELETE FROM workspaces WHERE id != ?', (ws,))
            elif 'workspace_id' in cols:
                c.execute('DELETE FROM "%s" WHERE workspace_id IS NOT NULL AND workspace_id != ?' % t, (ws,))
        for t in ('sessions', 'login_attempts', 'login_codes', 'rate', 'idempotency'):
            if t in tables:
                c.execute('DELETE FROM "%s"' % t)
        if 'users' in tables:
            c.execute('DELETE FROM users WHERE id NOT IN (SELECT user_id FROM members WHERE workspace_id=?)', (ws,))
        c.commit()
        c.execute('VACUUM')
    finally:
        c.close()


def _safe_name(name, default):
    n = re.sub(r'[^\w.\- ()À-ỹ]', '_', str(name or ''), flags=re.U).strip(' ._')[:120]
    return n or default


def _csv_cell(v):
    """One cell for a CSV that Excel/Sheets will open: never a formula, never a row break, always quoted.
    Line breaks and tabs become spaces; a ' is put in front when the cell, or any part of it after a ',' or ';'
    (list separators in vi-VN Excel), starts like a formula."""
    s = re.sub(r'[\r\n\t\v\f]+', ' ', str(v if v is not None else ''))
    if re.search(r'(^|[,;])\s*[=+\-@]', s):
        s = "'" + s
    return '"' + s.replace('"', '""') + '"'


def _source_of(body):
    """The 'source' object of a request: {'text': str} or {'upload_id': str}; anything else is a 400."""
    src = body.get('source') if isinstance(body, dict) else None
    if src is None:
        src = {}
    if not isinstance(src, dict):
        raise Problem(400, 'bad_source', 'Nguồn phải là {"text": "..."} hoặc {"upload_id": "UPL-..."}')
    for k in ('text', 'upload_id'):
        if k in src and src[k] is not None and not isinstance(src[k], str):
            raise Problem(400, 'bad_source', 'Trường %s phải là chuỗi ký tự' % k)
    return src
