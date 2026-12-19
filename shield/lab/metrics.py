"""Text metrics for the attack benchmark (no external edit-distance package needed)."""
from __future__ import annotations

import unicodedata

import numpy as np


def levenshtein(a: str, b: str) -> int:
    """Edit distance, O(len(a)*len(b)) time, O(len(b)) memory, one numpy pass per row of a."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    bb = np.frombuffer(b.encode('utf-32-le'), dtype=np.uint32)
    m = len(bb)
    ar = np.arange(m + 1, dtype=np.int64)
    prev = ar.copy()
    for i, ch in enumerate(a, 1):
        cost = (bb != ord(ch)).astype(np.int64)
        t = np.empty(m + 1, dtype=np.int64)
        t[0] = i
        t[1:] = np.minimum(prev[1:] + 1, prev[:-1] + cost)
        # cur[j] = min_k<=j (t[k] + j - k): insertion chain along the row
        cur = np.minimum.accumulate(t - ar) + ar
        prev = cur
    return int(prev[-1])


def norm(s: str, *, keep_space=True) -> str:
    s = unicodedata.normalize('NFC', s)
    out = []
    for ch in s:
        cat = unicodedata.category(ch)
        if cat in ('Cf', 'Co', 'Cc', 'Cs', 'Cn'):
            continue                      # zero-width, bidi controls, private use, unassigned
        if ch.isspace():
            if keep_space and out and out[-1] != ' ':
                out.append(' ')
            continue
        out.append(ch)
    return ''.join(out).strip()


def cer(pred: str, ref: str) -> float:
    pred, ref = norm(pred), norm(ref)
    if not ref:
        return 0.0 if not pred else 1.0
    return levenshtein(pred, ref) / len(ref)


def recovery(pred_pars, ref_pars) -> dict:
    """Character recovery = 1 - CER (floored at 0), over the concatenated document, plus base-letter
    recovery (diacritics stripped) and word recovery (exact syllables in order, via edit distance on words)."""
    pred = '\n'.join(pred_pars)
    ref = '\n'.join(ref_pars)
    c = cer(pred, ref)
    base = lambda s: ''.join(ch for ch in unicodedata.normalize('NFD', norm(s)) if unicodedata.category(ch) != 'Mn') \
        .replace('đ', 'd').replace('Đ', 'D')
    cb = cer(base(pred), base(ref))
    pw, rw = norm(pred).split(), norm(ref).split()
    # word edit distance through a code mapping (each distinct word -> one private code point)
    vocab = {}
    enc = lambda ws: ''.join(chr(0xF0000 + vocab.setdefault(w, len(vocab))) for w in ws)
    wer = levenshtein(enc(pw), enc(rw)) / max(1, len(rw))
    return {'char_recovery': round(max(0.0, 1 - c), 4), 'cer': round(c, 4),
            'base_letter_recovery': round(max(0.0, 1 - cb), 4), 'word_recovery': round(max(0.0, 1 - wer), 4),
            'wer': round(wer, 4), 'ref_chars': len(norm(ref))}
