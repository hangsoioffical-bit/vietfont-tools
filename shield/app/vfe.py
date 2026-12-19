"""Plan tokens from vietfont.vn: who a visitor is on VFE and which VFE tier they hold, proven without a second login.

Flow (docs: shield/docs/VFE-PLAN-SYNC.md):
  1. the Shield page asks this server for a nonce (GET /api/vfe/nonce); the nonce also goes into an HttpOnly cookie
  2. the page POSTs {nonce} to https://vietfont.vn/api/pro/shield/token with credentials: the VFE session cookie
     (__Host-vfe_pro_s, SameSite=Strict) travels because shield.vietfont.vn and vietfont.vn are the same site
  3. vietfont.vn reads its own session and licences in D1 and answers a token signed with the VFE Pro Ed25519 key
  4. the page hands the token to this server, which checks everything below before it believes one word of it

Token:  base64url(JSON claims) "." base64url(Ed25519 signature over SIGN_PREFIX + first part)
The prefix keeps a plan token and a VFE Pro device ticket (same key, signed over the bare first part) from ever
being taken for one another.

Claims: v=1, typ='vfe-shield', aud='shield', email, tier (VFE tier id), until (end of the tier incl. grace, 0 = no
end), iat, exp (a couple of minutes after iat), jti (single use, enforced by the caller), nonce.
The browser never states a plan: only the signed tier counts, mapped by plans.from_vfe.
"""
from __future__ import annotations

import base64
import hmac
import json
import re
import time

from . import ed25519

SIGN_PREFIX = b'vfe-shield-bridge.v1.'
MAX_TTL = 300          # a token never claims to live longer than this
SKEW = 60              # seconds of clock difference allowed between Cloudflare and this server
_TOKEN = re.compile(r'[A-Za-z0-9_-]{20,1600}\.[A-Za-z0-9_-]{86}')
_NONCE = re.compile(r'[A-Za-z0-9_-]{22,64}')


class BridgeError(Exception):
    """A token that must not be believed. reason is a short machine word for tests and logs (never the token)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def b64u_encode(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode('ascii')


def public_key(raw: str):
    """The VFE Pro public key as /api/pro/config publishes it (32 raw bytes, base64url), or None."""
    if not raw:
        return None
    try:
        k = b64u_decode(raw.strip().replace('+', '-').replace('/', '_').rstrip('='))
    except (ValueError, TypeError):
        return None
    return k if len(k) == 32 else None


def valid_nonce(n) -> bool:
    return isinstance(n, str) and bool(_NONCE.fullmatch(n))


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def verify(token, key: bytes, nonce, now=None) -> dict:
    """Claims of a genuine, fresh token bound to `nonce`, or BridgeError. Does NOT consume the jti (caller does)."""
    if not key:
        raise BridgeError('off')
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise BridgeError('format')
    body, sig = token.split('.')
    try:
        sigb = b64u_decode(sig)
    except ValueError:
        raise BridgeError('format')
    if not ed25519.verify(key, SIGN_PREFIX + body.encode('ascii'), sigb):
        raise BridgeError('signature')
    try:
        c = json.loads(b64u_decode(body).decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        raise BridgeError('format')
    if not isinstance(c, dict) or c.get('v') != 1 or c.get('typ') != 'vfe-shield' or c.get('aud') != 'shield':
        raise BridgeError('claims')
    t = time.time() if now is None else now
    iat, exp, until = _int(c.get('iat')), _int(c.get('exp')), _int(c.get('until'))
    if iat is None or exp is None or until is None or until < 0:
        raise BridgeError('claims')
    if exp <= t:
        raise BridgeError('expired')
    if iat > t + SKEW or exp - iat > MAX_TTL or exp <= iat:
        raise BridgeError('claims')
    if not isinstance(c.get('email'), str) or not isinstance(c.get('tier'), str) or len(c['tier']) > 16:
        raise BridgeError('claims')
    if not isinstance(c.get('jti'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', c['jti']):
        raise BridgeError('claims')
    if not valid_nonce(nonce) or not isinstance(c.get('nonce'), str) or not hmac.compare_digest(c['nonce'], nonce):
        raise BridgeError('nonce')
    return c


LOOKUP_PREFIX = b'vfe-shield-lookup.v1.'


def lookup_seed(raw: str):
    """This server's own Ed25519 seed (SHIELD_VFE_LOOKUP_KEY, 32 bytes base64url), or None."""
    k = public_key(raw)          # same shape: 32 raw bytes, base64url
    return k


def lookup_request(seed: bytes, email: str, nonce: str, now=None):
    """(body bytes, signature) for POST /api/pro/shield/lookup: vietfont.vn checks the signature with our public key."""
    body = json.dumps({'email': email, 'nonce': nonce, 'iat': int(time.time() if now is None else now)},
                      separators=(',', ':')).encode('utf-8')
    return body, b64u_encode(ed25519.sign(seed, LOOKUP_PREFIX + body))


def lookup_token(seed: bytes, origin: str, email: str, nonce: str, user_agent='vfe-shield', timeout=8) -> str:
    """Ask vietfont.vn (server to server) for a plan token for `email`; the token is then checked like any other."""
    import urllib.error
    import urllib.request
    body, sig = lookup_request(seed, email, nonce)
    req = urllib.request.Request(origin.rstrip('/') + '/api/pro/shield/lookup', data=body, method='POST', headers={
        'Content-Type': 'application/json', 'X-Shield-Signature': sig, 'User-Agent': user_agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            out = json.loads(r.read(16384).decode('utf-8'))
    except urllib.error.HTTPError as e:
        raise BridgeError('lookup_%d' % e.code)
    except (OSError, ValueError):
        raise BridgeError('lookup_net')
    tok = out.get('token') if isinstance(out, dict) else None
    if not isinstance(tok, str):
        raise BridgeError('lookup_format')
    return tok


def mint(secret: bytes, claims: dict) -> str:
    """Tests and local demos only: what vietfont.vn does in functions/api/pro/[[path]].js (shieldToken)."""
    body = b64u_encode(json.dumps(claims, separators=(',', ':')).encode('utf-8'))
    return body + '.' + b64u_encode(ed25519.sign(secret, SIGN_PREFIX + body.encode('ascii')))
