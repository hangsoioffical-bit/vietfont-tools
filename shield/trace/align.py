"""Sequence alignment of observed display units to the registered document (vector decoders).

`difflib.SequenceMatcher` was used before: on the small, skewed alphabets of display units (symbol ids) its cost
grows roughly with len(obs) x len(doc), so a 14,000-position document took ~17 s and a book-length one hours
(REMEDIATION-LOG C-03). This module finds the same kind of answer - monotone, non-overlapping blocks of equal
symbols - in about linear time for the cases that matter:

1. containment: the observation is one contiguous run of the document (full copy, contiguous excerpt) or the
   document is contained in the observation: one block, found with a byte search;
2. anchors: k-grams that occur exactly once in the observation region and once in the document region, the
   longest chain of anchors increasing in both (patience / LIS), each anchor extended to a maximal block;
3. the gaps between blocks are aligned recursively (containment, smaller k), with SequenceMatcher only when the
   gap is small (bounded cost), and for large gaps without unique anchors (very repetitive text) by banded
   SequenceMatcher windows along the diagonal.

The alignment looks at symbol ids only, never at variants or codewords, so it cannot affect the
false-accusation bound of verify(): a different alignment only changes how much of the evidence is used.
"""
from __future__ import annotations

import bisect
import difflib

import numpy as np

SMALL = 4_000_000          # regions with len(a) * len(b) up to this go to SequenceMatcher directly
KS = (32, 16, 8)           # anchor k-gram lengths, longest first
BAND = 1000                # chunk length of the banded fallback


def _find(hay: np.ndarray, needle: np.ndarray) -> int:
    """Element index of the first occurrence of `needle` in `hay` (uint32 arrays), or -1."""
    h, nd = hay.tobytes(), needle.tobytes()
    pos = h.find(nd)
    while pos != -1 and pos % 4:
        pos = h.find(nd, pos + 1)
    return -1 if pos == -1 else pos // 4


def _kgrams(arr: np.ndarray, k: int):
    """{k-gram bytes: [start, ...]} of a uint32 array."""
    out = {}
    raw = arr.tobytes()
    w = 4 * k
    for i in range(len(arr) - k + 1):
        out.setdefault(raw[4 * i:4 * i + w], []).append(i)
    return out


def _lis(pairs):
    """Longest chain of (i, j) pairs strictly increasing in i and j (pairs sorted by i, i distinct)."""
    tails, tails_idx, prev = [], [], [None] * len(pairs)
    for n, (_i, j) in enumerate(pairs):
        p = bisect.bisect_left(tails, j)
        if p == len(tails):
            tails.append(j)
            tails_idx.append(n)
        else:
            tails[p] = j
            tails_idx[p] = n
        prev[n] = tails_idx[p - 1] if p > 0 else None
    out = []
    n = tails_idx[-1] if tails_idx else None
    while n is not None:
        out.append(pairs[n])
        n = prev[n]
    return out[::-1]


def _difflib(a, b, a0, a1, b0, b1, out):
    sm = difflib.SequenceMatcher(None, a[a0:a1].tolist(), b[b0:b1].tolist(), autojunk=False)
    for i, j, size in sm.get_matching_blocks():
        if size:
            out.append((a0 + i, b0 + j, size))


def _banded(a, b, a0, a1, b0, b1, out):
    """Large region without unique anchors: SequenceMatcher on chunks of `a` against a window of `b` around the
    diagonal; blocks that would break monotonicity are dropped."""
    na, nb = a1 - a0, b1 - b0
    last_a, last_b = a0, b0
    for c0 in range(a0, a1, BAND):
        c1 = min(a1, c0 + BAND)
        centre = b0 + int((c0 - a0) * nb / na)
        w0, w1 = max(last_b, centre - BAND), min(b1, centre + (c1 - c0) + BAND)
        if w1 <= w0:
            continue
        got = []
        _difflib(a, b, max(c0, last_a), c1, w0, w1, got)
        for i, j, size in got:
            if i >= last_a and j >= last_b:
                out.append((i, j, size))
                last_a, last_b = i + size, j + size


def _align(a, b, a0, a1, b0, b1, ks, out):
    """Append monotone matching blocks (i, j, size) of a[a0:a1] vs b[b0:b1] to out (in order)."""
    na, nb = a1 - a0, b1 - b0
    if na <= 0 or nb <= 0:
        return
    if na * nb <= SMALL:
        _difflib(a, b, a0, a1, b0, b1, out)
        return
    if na <= nb:
        p = _find(b[b0:b1], a[a0:a1])
        if p >= 0:
            out.append((a0, b0 + p, na))
            return
    else:
        p = _find(a[a0:a1], b[b0:b1])
        if p >= 0:
            out.append((a0 + p, b0, nb))
            return
    for kk, k in enumerate(ks):
        if na < k or nb < k:
            continue
        ga, gb = _kgrams(a[a0:a1], k), _kgrams(b[b0:b1], k)
        pairs = sorted((v[0] + a0, gb[g][0] + b0) for g, v in ga.items() if len(v) == 1 and len(gb.get(g, ())) == 1)
        if not pairs:
            continue
        blocks = []
        lo_a, lo_b = a0, b0
        for i, j in _lis(pairs):
            if i < lo_a or j < lo_b:                       # overlaps the previous (extended) block
                continue
            s, t = i, j                                    # extend left inside the gap
            while s > lo_a and t > lo_b and a[s - 1] == b[t - 1]:
                s -= 1
                t -= 1
            e, f = i + k, j + k                            # extend right inside the region
            while e < a1 and f < b1 and a[e] == b[f]:
                e += 1
                f += 1
            blocks.append((s, t, e - s))
            lo_a, lo_b = e, f
        rest = ks[kk + 1:]
        pa, pb = a0, b0
        for s, t, size in blocks:
            _align(a, b, pa, s, pb, t, rest, out)
            out.append((s, t, size))
            pa, pb = s + size, t + size
        _align(a, b, pa, a1, pb, b1, rest, out)
        return
    _banded(a, b, a0, a1, b0, b1, out)


def matching_blocks(obs, doc):
    """Monotone, non-overlapping blocks (i, j, size) with obs[i:i+size] == doc[j:j+size], in order."""
    a = np.asarray(list(obs), dtype=np.int64).astype(np.uint32)
    b = np.asarray(list(doc), dtype=np.int64).astype(np.uint32)
    out = []
    _align(a, b, 0, len(a), 0, len(b), KS, out)
    return out
