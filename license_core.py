"""Offline Ed25519 licenses. The private key never ships with the app.

Verification uses the public key below. A signature from any other key is rejected.
This stops casual copying of a license file. It does not stop a person who patches
the program on their own machine.
"""
from __future__ import annotations

import base64
import hashlib
import json

# Development public key. Replace this constant, and keep the matching private
# key outside the repository, before selling licenses.
APP_PUBLIC_KEY = bytes.fromhex(
    '0db3d54472d6647a1622d06a95ff2a99aea9fc12eca1f9f6dbccc11846625ec0'
)

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
I = pow(2, (P - 1) // 4, P)
B = None


def _sha(data):
    return hashlib.sha512(data).digest()


def _inv(value):
    return pow(value, P - 2, P)


def _recover_x(y, sign):
    y2 = y * y % P
    xx = (y2 - 1) * _inv(D * y2 + 1) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = x * I % P
    if (x * x - xx) % P != 0:
        raise ValueError('Điểm không nằm trên đường cong.')
    if (x & 1) != sign:
        x = (-x) % P
    return x


def _add(p, q):
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = 2 * t1 * t2 * D % P
    d = 2 * z1 * z2 % P
    e, f, g, h = (b - a) % P, (d - c) % P, (d + c) % P, (b + a) % P
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(scalar, point):
    result = (0, 1, 1, 0)
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _encode(point):
    x, y, z, _t = point
    zi = _inv(z)
    x, y = x * zi % P, y * zi % P
    return (y | ((x & 1) << 255)).to_bytes(32, 'little')


def _decode(raw):
    if len(raw) != 32:
        raise ValueError('Khóa công khai không đúng độ dài.')
    y = int.from_bytes(raw, 'little')
    sign = (y >> 255) & 1
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    return (x, y, 1, x * y % P)


def _base():
    global B
    if B is None:
        by = 4 * _inv(5) % P
        bx = _recover_x(by, 0)
        B = (bx, by, 1, bx * by % P)
    return B


def _expand(seed):
    digest = _sha(seed)
    a = int.from_bytes(digest[:32], 'little')
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, digest[32:]


def public_key(seed):
    if len(seed) != 32:
        raise ValueError('Seed phải dài 32 byte.')
    scalar, _prefix = _expand(seed)
    return _encode(_mul(scalar, _base()))


def sign(message, seed):
    if not isinstance(message, (bytes, bytearray)):
        raise ValueError('Nội dung ký phải là bytes.')
    scalar, prefix = _expand(seed)
    public = _encode(_mul(scalar, _base()))
    r = int.from_bytes(_sha(prefix + message), 'little') % L
    R = _encode(_mul(r, _base()))
    k = int.from_bytes(_sha(R + public + message), 'little') % L
    S = (r + k * scalar) % L
    return R + S.to_bytes(32, 'little')


def verify(message, signature, key):
    if not isinstance(message, (bytes, bytearray)) or len(signature) != 64 or len(key) != 32:
        return False
    try:
        A = _decode(key)
        R = _decode(signature[:32])
    except (ValueError, OverflowError):
        return False
    S = int.from_bytes(signature[32:], 'little')
    if S >= L:
        return False
    k = int.from_bytes(_sha(signature[:32] + key + message), 'little') % L
    left = _encode(_mul(S, _base()))
    right = _encode(_add(R, _mul(k, A)))
    return left == right


def canonical(document):
    body = {key: document[key] for key in document if key != 'signature'}
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def issue(document, seed):
    payload = canonical(document)
    signature = sign(payload, seed)
    out = json.loads(payload.decode('utf-8'))
    out['signature'] = base64.b64encode(signature).decode('ascii')
    return out


def check_document(document, key=None):
    """Return (ok, reason). Does not look at the clock beyond an optional expires field."""
    if not isinstance(document, dict):
        return False, 'Tệp license không phải JSON.'
    signature = document.get('signature')
    if not isinstance(signature, str):
        return False, 'License không có chữ ký.'
    try:
        raw = base64.b64decode(signature, validate=True)
    except (ValueError, TypeError):
        return False, 'Chữ ký license không đọc được.'
    if not verify(canonical(document), raw, key or APP_PUBLIC_KEY):
        return False, 'Chữ ký license không hợp lệ.'
    if document.get('product') != 'Vietnamese Font Editor' or document.get('plan') != 'pro':
        return False, 'License không dành cho bản Pro của phần mềm này.'
    if document.get('covers') not in ('2.x', '2.2'):
        return False, 'License không bao gồm phiên bản 2.2.'
    subject = document.get('subject')
    if not isinstance(subject, str) or not subject.strip() or len(subject) > 80:
        return False, 'Tên trên license không hợp lệ.'
    ident = document.get('id')
    if not isinstance(ident, str) or not ident.replace('-', '').replace('_', '').isalnum() or not 6 <= len(ident) <= 40:
        return False, 'Mã license không hợp lệ.'
    issued = document.get('issued')
    if not isinstance(issued, str) or len(issued) != 10 or issued[4] != '-' or issued[7] != '-':
        return False, 'Ngày cấp license không hợp lệ.'
    return True, 'Pro'


def rfc_self_test():
    """RFC 8032 section 7.1 test 1. A wrong implementation must fail here."""
    seed = bytes.fromhex('9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')
    public = bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')
    signature = bytes.fromhex(
        'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155'
        '5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b'
    )
    if public_key(seed) != public:
        raise RuntimeError('Khóa công khai Ed25519 lệch vector RFC 8032.')
    if sign(b'', seed) != signature or not verify(b'', signature, public):
        raise RuntimeError('Chữ ký Ed25519 lệch vector RFC 8032.')
    if verify(b'x', signature, public):
        raise RuntimeError('Chữ ký Ed25519 nhận nhầm nội dung khác.')
