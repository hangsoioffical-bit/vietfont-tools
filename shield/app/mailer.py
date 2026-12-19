"""Sign-in mail: the same providers as VFE Pro (Resend first, Brevo as fallback), plain stdlib HTTP.

Keys come from the environment only (config.py) and are never logged. `SHIELD_MAIL_CONSOLE=1` prints the code to
the server console instead (development on this machine; never on a public bind).
"""
from __future__ import annotations

import json
import re
import urllib.request

from . import VERSION, config

SUBJECT = 'Mã đăng nhập VFE Shield'
_FROM_RX = re.compile(r'^\s*(?:"?([^"<]*?)"?\s*<\s*([^<>\s@]+@[^<>\s@]+)\s*>|([^<>\s@]+@[^<>\s@]+))\s*$')


def _sender():
    m = _FROM_RX.match(config.MAIL_FROM or '')
    if not m:
        return None
    email = m.group(2) or m.group(3)
    name = (m.group(1) or 'VFE Shield').strip() or 'VFE Shield'
    return name, email


def build_code_mail(code: str):
    code = re.sub(r'\D+', '', str(code))[:6]
    text = ('Mã đăng nhập VFE Shield của bạn: %s\n\nMã có hiệu lực 10 phút và chỉ dùng được một lần.\n'
            'Nếu bạn không yêu cầu mã này, hãy bỏ qua thư.' % code)
    html = ('<p>Mã đăng nhập VFE Shield của bạn:</p><p style="font-size:28px;font-weight:700;letter-spacing:4px">%s</p>'
            '<p>Mã có hiệu lực 10 phút và chỉ dùng được một lần.<br>Nếu bạn không yêu cầu mã này, hãy bỏ qua thư.</p>' % code)
    return text, html


# Our own User-Agent on every provider call. Resend's API sits behind Cloudflare, which answers urllib's default
# "Python-urllib/3.x" with 403 Error 1010 (browser signature blocked): no sign-in mail went out on 14/12/2026.
USER_AGENT = 'vfe-shield/' + VERSION


def _post(url, headers, body, timeout=15):
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), method='POST',
                                 headers=dict(headers, **{'Content-Type': 'application/json', 'Accept': 'application/json',
                                                          'User-Agent': USER_AGENT}))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= r.status < 300


def _why(provider, exc):
    """A refusal, said without the key, the address or the code: the provider's HTTP status and its error name only
    (Resend: {"name": "validation_error", ...}; Cloudflare in front of it: {"error_code": 1010, ...} -> cf1010).
    A sign-in mail that silently failed was the 13/12/2026 report."""
    status, name = getattr(exc, 'code', None), type(exc).__name__
    try:
        if status:
            j = json.loads(exc.read(4096).decode('utf-8', 'replace'))
            cf = j.get('error_code')
            name = j.get('name') or ('cf%s' % cf if isinstance(cf, int) else '') or name
    except Exception:
        pass
    reason = re.sub(r'[^a-z0-9_]+', '_', ('%s_%s' % (status or 'net', name)).lower())[:40]
    print('[shield] %s refused the sign-in mail: %s' % (provider, reason), flush=True)
    try:
        from . import telemetry
        telemetry.report('mail_' + provider, 'mail', reason)
    except Exception:
        pass


def send_login_code(to: str, code: str) -> bool:
    """True when a provider accepted the mail (or the console printed it)."""
    text, html = build_code_mail(code)
    if config.MAIL_CONSOLE:
        print('[shield] mã đăng nhập cho %s: %s' % (to, re.sub(r'\D+', '', code)), flush=True)
        return True
    snd = _sender()
    if not snd:
        print('[shield] SHIELD_MAIL_FROM is missing or not an address: sign-in by code cannot send', flush=True)
        return False
    name, email = snd
    if config.RESEND_API_KEY:
        try:
            if _post('https://api.resend.com/emails', {'Authorization': 'Bearer ' + config.RESEND_API_KEY},
                     {'from': '%s <%s>' % (name, email), 'to': [to], 'subject': SUBJECT, 'html': html, 'text': text}):
                return True
        except Exception as exc:
            _why('resend', exc)                    # any refusal falls through to Brevo
    if config.BREVO_API_KEY:
        try:
            return _post('https://api.brevo.com/v3/smtp/email', {'api-key': config.BREVO_API_KEY},
                         {'sender': {'name': name, 'email': email}, 'to': [{'email': to}], 'subject': SUBJECT,
                          'htmlContent': html, 'textContent': text})
        except Exception as exc:
            _why('brevo', exc)
            return False
    if not config.RESEND_API_KEY:
        print('[shield] no mail provider key: sign-in by code cannot send', flush=True)
    return False
