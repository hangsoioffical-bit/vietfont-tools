"""Trace codes: per-copy binary codewords over the n mark positions of a document, scoring and bounds.

Two code modes share the position layer (one bit per ink-unit occurrence, glyph variant 0/1):

tardos   (collusion mode) Tardos biased code: per-position bias p_i ~ arcsine density restricted to
         [t, 1-t] (derived from the issuer key and doc id), copy j's bit X_ji ~ Bernoulli(p_i) from a PRF of
         (issuer key, doc id, copy index). Detection scores every registered copy with the symmetric
         (Skoric) score generalised to soft input:
             S_j = sum_i yhat_i * (X_ji - p_i) / sqrt(p_i (1 - p_i)),     yhat_i = tanh(LLR_i / 2) in [-1, 1].
         For an innocent copy X_j is independent of the observation, so each term has mean 0, variance
         <= yhat_i^2 and |term| <= |yhat_i| * sqrt((1-t)/t). Bernstein's inequality then bounds
             P(S_j >= z) <= exp(-z^2 / (2 (V + M z / 3))),   V = sum yhat_i^2, M = max |term|,
         a rigorous per-copy false-accusation bound for ANY observation (forged, foreign, degraded). With p_i
         = 1/2 for all i this is plain correlation decoding of random codewords (the single-leaker mode).
payload  (registry-free mode) 64-bit pseudonymous payload + 32-bit keyed MAC (HMAC-SHA-256 truncated;
         it replaced CRC-32, whose linearity let three colluders forge an innocent copy's codeword), K=7
         rate-1/2 convolutional code (generators 133, 171 octal) with 6 tail bits, coded bits spread over all
         positions with a keyed permutation and keyed whitening; decoding sums LLRs per coded bit and runs
         soft Viterbi.

Randomness is HMAC_DRBG (SP 800-90A) from shield.core.keys; nothing here is home-made cryptography.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import zlib

import numpy as np

from shield.core.keys import derive, drbg


# ---------------------------------------------------------------------------------------------- PRF streams
def _uniforms(key: bytes, label: str, *parts, n: int) -> np.ndarray:
    g = drbg(key, label, *parts)
    raw = np.frombuffer(g.generate(8 * n), dtype='<u8')
    return (raw >> np.uint64(11)).astype(np.float64) / float(1 << 53)


def biases(key: bytes, doc_id: str, n: int, t: float = 0.01, mode: str = 'tardos') -> np.ndarray:
    if mode == 'balanced':
        return np.full(n, 0.5)
    tp = math.asin(math.sqrt(t))
    r = tp + _uniforms(key, 'tardos-bias', doc_id, n=n) * (math.pi / 2 - 2 * tp)
    return np.sin(r) ** 2


def codeword(key: bytes, doc_id: str, copy_index: int, p: np.ndarray, nonce: bytes = b'') -> np.ndarray:
    """Codeword of one copy. `nonce` (per-issuance randomness from the registry; b'' = legacy rows) makes the
    codeword unique per issuance even if a copy index is handed out twice (REMEDIATION-LOG F-003)."""
    parts = (doc_id, copy_index) + ((bytes(nonce),) if nonce else ())
    u = _uniforms(key, 'codeword', *parts, n=len(p))
    return (u < p).astype(np.int8)


# ---------------------------------------------------------------------------------------------- scoring
def soft_bits(llr: np.ndarray) -> np.ndarray:
    """yhat = tanh(LLR/2) in [-1, 1]; NaN (position not observed) -> 0. LLR > 0 means bit 1."""
    y = np.tanh(np.nan_to_num(np.asarray(llr, float), nan=0.0) / 2.0)
    y[np.isnan(np.asarray(llr, float))] = 0.0
    return y


def score(yhat: np.ndarray, X: np.ndarray, p: np.ndarray) -> float:
    w = (X - p) / np.sqrt(p * (1 - p))
    return float(np.dot(yhat, w))


def scores(yhat, Xs, p):
    W = (np.asarray(Xs, float) - p[None, :]) / np.sqrt(p * (1 - p))[None, :]
    return W @ yhat


def null_parameters(yhat: np.ndarray, p: np.ndarray):
    """(V, M) of the innocent-copy score distribution for this observation."""
    V = float(np.dot(yhat, yhat))
    m = np.maximum(np.sqrt((1 - p) / p), np.sqrt(p / (1 - p)))
    M = float(np.max(np.abs(yhat) * m)) if len(yhat) else 0.0
    return V, M


def bernstein_bound(z: float, V: float, M: float) -> float:
    """Upper bound on P(S >= z) for an innocent copy."""
    if z <= 0:
        return 1.0
    if V <= 0:
        return 0.0 if z > 0 else 1.0
    return float(min(1.0, math.exp(-z * z / (2 * (V + M * z / 3)))))


def threshold(V: float, M: float, eps: float) -> float:
    """Smallest z with bernstein_bound(z) <= eps (closed form of the quadratic)."""
    if V <= 0:
        return math.inf
    L = math.log(1 / eps)
    # z^2 - (2 L M / 3) z - 2 L V = 0
    a = 2 * L * M / 3
    return (a + math.sqrt(a * a + 8 * L * V)) / 2


def gaussian_p(z: float, V: float) -> float:
    if V <= 0:
        return 1.0
    return 0.5 * math.erfc(z / math.sqrt(2 * V))


# ---------------------------------------------------------------------------------------------- payload mode
G1, G2, K = 0o133, 0o171, 7
NSTATE = 1 << (K - 1)
PAYLOAD_BITS = 64
CRC_BITS = 32
CODED_BITS = 2 * (PAYLOAD_BITS + CRC_BITS + K - 1)        # 204


def _parity(x):
    return bin(x).count('1') & 1


def conv_encode(bits):
    state = 0
    out = []
    for b in list(bits) + [0] * (K - 1):
        reg = (b << (K - 1)) | state
        out.append(_parity(reg & G1))
        out.append(_parity(reg & G2))
        state = reg >> 1
    return out


_TRANS = None


def _trellis():
    global _TRANS
    if _TRANS is None:
        nxt = np.zeros((NSTATE, 2), np.int64)
        outb = np.zeros((NSTATE, 2, 2), np.int64)
        for s in range(NSTATE):
            for b in (0, 1):
                reg = (b << (K - 1)) | s
                nxt[s, b] = reg >> 1
                outb[s, b] = (_parity(reg & G1), _parity(reg & G2))
        _TRANS = (nxt, outb)
    return _TRANS


def viterbi(llr_pairs):
    """Soft Viterbi; llr_pairs (T, 2) with LLR > 0 meaning coded bit 1. Returns decoded bits (T - tail)."""
    nxt, outb = _trellis()
    T = len(llr_pairs)
    metric = np.full(NSTATE, -np.inf)
    metric[0] = 0.0
    back = np.zeros((T, NSTATE), np.int64)
    bitp = np.zeros((T, NSTATE), np.int8)
    sgn = 2 * outb - 1                                  # +1 for coded 1, -1 for coded 0
    for t in range(T):
        l1, l2 = llr_pairs[t]
        gain = (sgn[:, :, 0] * l1 + sgn[:, :, 1] * l2) / 2   # (state, bit)
        cand = metric[:, None] + gain
        new = np.full(NSTATE, -np.inf)
        for b in (0, 1):
            ns = nxt[:, b]
            c = cand[:, b]
            better = c > new[ns]
            # several states feed one next state: resolve with a stable max
            order = np.argsort(c)
            for s in order:
                if c[s] > new[ns[s]]:
                    new[ns[s]] = c[s]
                    back[t, ns[s]] = s
                    bitp[t, ns[s]] = b
        metric = new
    s = 0                                               # tail bits force state 0
    bits = []
    for t in range(T - 1, -1, -1):
        bits.append(int(bitp[t, s]))
        s = back[t, s]
    bits.reverse()
    return bits[:T - (K - 1)]


def _check32(payload: int, mac_key: bytes | None) -> int:
    """32-bit check value of a payload: a keyed MAC (HMAC-SHA-256 truncated) when `mac_key` is given, else
    CRC-32. CRC-32, the convolutional code and the whitening are all affine over GF(2), so the XOR of three
    valid framed words is the valid framed word of the XOR of their payloads: three colluders could forge the
    codeword of an innocent copy a^b^c without knowing any key (REMEDIATION-LOG C-01). A keyed MAC is not
    affine; forging a valid tag for a payload that was never issued needs the key (probability 2^-32 per
    decoded candidate otherwise)."""
    data = int(payload).to_bytes(8, 'big')
    if mac_key is None:
        return zlib.crc32(data) & 0xFFFFFFFF
    return int.from_bytes(hmac.new(mac_key, data, hashlib.sha256).digest()[:4], 'big')


def frame(payload: int, mac_key: bytes | None = None) -> list:
    word = (int(payload) << 32) | _check32(payload, mac_key)
    return [(word >> (95 - i)) & 1 for i in range(96)]


def unframe(bits, mac_key: bytes | None = None) -> int | None:
    word = 0
    for b in bits[:96]:
        word = (word << 1) | int(b)
    payload, chk = word >> 32, word & 0xFFFFFFFF
    return payload if hmac.compare_digest(_check32(payload, mac_key).to_bytes(4, 'big'), chk.to_bytes(4, 'big')) else None


def payload_mac_key(key: bytes, doc_id: str) -> bytes:
    return derive(key, 'payload-mac', doc_id)


def payload_layout(key: bytes, doc_id: str, n: int):
    """(coded-bit index per position, whitening bit per position)."""
    g = drbg(key, 'payload-layout', doc_id)
    idx = np.array([i % CODED_BITS for i in range(n)], np.int64)
    g.shuffle(idx_list := idx.tolist())
    white = (_uniforms(key, 'payload-white', doc_id, n=n) < 0.5).astype(np.int8)
    return np.asarray(idx_list, np.int64), white


def payload_bits(key: bytes, doc_id: str, payload: int, n: int) -> np.ndarray:
    coded = np.asarray(conv_encode(frame(payload, payload_mac_key(key, doc_id))), np.int8)
    idx, white = payload_layout(key, doc_id, n)
    return coded[idx] ^ white


def payload_decode(key: bytes, doc_id: str, llr: np.ndarray):
    n = len(llr)
    idx, white = payload_layout(key, doc_id, n)
    l = np.nan_to_num(np.asarray(llr, float), nan=0.0) * np.where(white == 1, -1.0, 1.0)
    acc = np.zeros(CODED_BITS)
    np.add.at(acc, idx, l)
    bits = viterbi(acc.reshape(-1, 2))
    return unframe(bits, payload_mac_key(key, doc_id)), float(np.abs(acc).mean())
