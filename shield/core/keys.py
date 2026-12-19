"""Keys and deterministic randomness.

All randomised choices in Shield (code assignment, fragment cuts, homophone choice, Trace chips) come from
HMAC_DRBG (NIST SP 800-90A Rev.1, SHA-256, no prediction resistance) seeded from a document key with a
domain-separation label. Same key + same input => same output, which makes every artefact reproducible.

No new cryptography: HMAC-SHA-256 from hashlib/hmac only.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import struct

DOMAIN = b'vfe-shield/v1/'


def new_key() -> bytes:
    """A fresh 256-bit document or issuer key from the OS CSPRNG."""
    return os.urandom(32)


def derive(key: bytes, label: str, *parts: bytes | str | int) -> bytes:
    """Domain-separated subkey: HMAC-SHA256(key, DOMAIN || label || 0x00 || len-prefixed parts)."""
    if not isinstance(key, (bytes, bytearray)) or len(key) < 16:
        raise ValueError('key must be at least 16 bytes')
    msg = bytearray(DOMAIN + label.encode('utf-8') + b'\x00')
    for p in parts:
        if isinstance(p, int):
            p = struct.pack('>q', p)
        elif isinstance(p, str):
            p = p.encode('utf-8')
        msg += struct.pack('>I', len(p)) + p
    return hmac.new(bytes(key), bytes(msg), hashlib.sha256).digest()


class HmacDrbg:
    """HMAC_DRBG with SHA-256 (SP 800-90A section 10.1.2), plus convenience samplers.

    Reseeding is not used: each instance serves one bounded, deterministic purpose.
    """

    __slots__ = ('_k', '_v', '_buf', '_reqs')

    def __init__(self, entropy: bytes, personalization: bytes | str = b''):
        if isinstance(personalization, str):
            personalization = personalization.encode('utf-8')
        if len(entropy) < 16:
            raise ValueError('entropy must be at least 16 bytes')
        self._k = b'\x00' * 32
        self._v = b'\x01' * 32
        self._update(bytes(entropy) + bytes(personalization))
        self._buf = b''
        self._reqs = 0

    def _hmac(self, k, data):
        return hmac.new(k, data, hashlib.sha256).digest()

    def _update(self, data: bytes):
        self._k = self._hmac(self._k, self._v + b'\x00' + data)
        self._v = self._hmac(self._k, self._v)
        if data:
            self._k = self._hmac(self._k, self._v + b'\x01' + data)
            self._v = self._hmac(self._k, self._v)

    def generate(self, n: int) -> bytes:
        """n pseudo-random bytes (one SP 800-90A generate call per 64 KiB block)."""
        out = bytearray()
        while len(out) < n:
            want = min(n - len(out), 65536)
            temp = bytearray()
            while len(temp) < want:
                self._v = self._hmac(self._k, self._v)
                temp += self._v
            out += temp[:want]
            self._update(b'')
            self._reqs += 1
        return bytes(out)

    # -- samplers (buffered so small requests are cheap) --
    def _take(self, n: int) -> bytes:
        if len(self._buf) < n:
            self._buf += self.generate(max(4096, n))
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def u64(self) -> int:
        return int.from_bytes(self._take(8), 'big')

    def below(self, n: int) -> int:
        """Uniform integer in [0, n) by rejection sampling (no modulo bias)."""
        if n <= 0:
            raise ValueError('n must be positive')
        if n == 1:
            return 0
        limit = (1 << 64) - ((1 << 64) % n)
        while True:
            x = self.u64()
            if x < limit:
                return x % n

    def randint(self, a: int, b: int) -> int:
        return a + self.below(b - a + 1)

    def random(self) -> float:
        """Uniform float in [0, 1) with 53 bits of precision."""
        return (self.u64() >> 11) / float(1 << 53)

    def uniform(self, a: float, b: float) -> float:
        return a + (b - a) * self.random()

    def bit(self) -> int:
        return self._take(1)[0] & 1

    def choice(self, seq):
        return seq[self.below(len(seq))]

    def shuffle(self, items: list) -> list:
        """In-place Fisher-Yates; returns the list."""
        for i in range(len(items) - 1, 0, -1):
            j = self.below(i + 1)
            items[i], items[j] = items[j], items[i]
        return items

    def sample(self, population, k: int) -> list:
        pool = list(population)
        if k > len(pool):
            raise ValueError('sample larger than population')
        # partial Fisher-Yates
        for i in range(k):
            j = i + self.below(len(pool) - i)
            pool[i], pool[j] = pool[j], pool[i]
        return pool[:k]


def drbg(key: bytes, label: str, *parts) -> HmacDrbg:
    """A DRBG for one purpose: entropy = derive(key, label, *parts)."""
    return HmacDrbg(derive(key, label, *parts), personalization=label)


def fingerprint_bytes(data: bytes, n: int = 8) -> str:
    """Short public hex digest (SHA-256 prefix) used for ids in manifests and reports."""
    return hashlib.sha256(data).hexdigest()[:2 * n]
