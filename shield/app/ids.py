"""Trace Identity.

Every identifier is drawn from OS randomness (`secrets`), never from a clock or a counter, so:
* two issuances never share an id, also after a retry, two concurrent requests or a database restored from a
  backup (the database adds a UNIQUE constraint and the caller retries on the astronomically rare collision);
* an id reveals nothing about the recipient, the order or the time.

Formats (Crockford base32, no I/L/O/U, with a check character so a mistyped id is refused, not looked up):
    DOC-XXXX-XXXX-XXXX-C     a document (stable across versions), 60 bits
    VER-XXXX-XXXX-XXXX-C     a version of a document
    CPY-XXXX-XXXX-XXXX-XXXX-C  a released copy (80 bits)
    JOB-..., ART-..., FNT-..., KEY-... internal objects

Copy IDs are the only label the engine registry ever sees: recipient names, e-mails, phone numbers, order
amounts and payment data never enter a fingerprint or the Trace registry.
"""
from __future__ import annotations

import re
import secrets

ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
_VAL = {c: i for i, c in enumerate(ALPHABET)}
PREFIXES = {'DOC': 12, 'VER': 12, 'CPY': 16, 'JOB': 12, 'ART': 16, 'FNT': 12, 'KEY': 12, 'VFY': 12, 'UPL': 16,
            'REC': 12, 'WSP': 12, 'USR': 12, 'BAT': 12}


def _check(body: str) -> str:
    s = 0
    for i, c in enumerate(body):
        s = (s * 37 + _VAL[c] * (i + 7)) % 1_000_003
    return ALPHABET[s % 32]


def new(prefix: str) -> str:
    n = PREFIXES[prefix]
    body = ''.join(secrets.choice(ALPHABET) for _ in range(n))
    groups = '-'.join(body[i:i + 4] for i in range(0, n, 4))
    return '%s-%s-%s' % (prefix, groups, _check(body))


_RX = re.compile(r'^([A-Z]{3})-((?:[0-9A-Z]{4}-){2,3}[0-9A-Z]{4})-([0-9A-Z])$')


def normalize(value: str) -> str:
    """Upper-case, map the usual look-alikes (O->0, I/L->1) and trim; does not validate."""
    v = str(value or '').strip().upper().replace(' ', '')
    out = []
    for ch in v:
        out.append({'O': '0', 'I': '1', 'L': '1'}.get(ch, ch) if ch not in '-' else ch)
    s = ''.join(out)
    # the three-letter prefix keeps its letters
    if len(v) >= 3:
        s = v[:3] + s[3:]
    return s


def valid(value: str, prefix: str | None = None) -> bool:
    m = _RX.match(value or '')
    if not m:
        return False
    p, groups, chk = m.groups()
    if prefix and p != prefix:
        return False
    if p not in PREFIXES:
        return False
    body = groups.replace('-', '')
    if len(body) != PREFIXES[p] or any(c not in _VAL for c in body):
        return False
    return _check(body) == chk


def parse(value: str, prefix: str) -> str | None:
    v = normalize(value)
    return v if valid(v, prefix) else None
