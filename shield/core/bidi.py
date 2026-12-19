"""Bidirectional text and script runs (multilingual support, 2026-12-13).

A browser lays out Arabic and Hebrew right to left, numbers inside them left to right, and shapes every script
run with its own script rules. Shield serves private-use codes (Unicode bidi class L, script Unknown), so the
protected text carries the original's layout explicitly:

* `levels()`  : embedding level per character (Unicode Bidirectional Algorithm, UAX #9, rules P2-P3, W1-W7,
                N1-N2, I1-I2, for text without explicit embedding controls).
* `runs()`    : maximal ranges of one level and one script (Common / Inherited characters join their
                neighbours), each shaped by HarfBuzz with its own direction and script.
* `visual()`  : rule L2, the left-to-right display order of the items of one line.
* `controls()`: the isolate + override controls (U+2066-2069, U+202D/202E/202C) that make a browser lay out a
                string of private codes at the original levels; text without right-to-left characters gets none,
                so Latin documents are encoded exactly as before.

Explicit embedding controls in the input (U+202A-202E, U+2066-2069) are not interpreted: they are treated as
boundary-neutral, and the release check (Chromium against the original) is what measures the real layout.
"""
from __future__ import annotations

import unicodedata

LRI, RLI, FSI, PDI = '⁦', '⁧', '⁨', '⁩'
LRO, RLO, PDF = '‭', '‮', '‬'
CONTROLS = frozenset((LRI, RLI, FSI, PDI, LRO, RLO, PDF, '‪', '‫', '‎', '‏', '؜'))

_STRONG_R = ('R', 'AL')
_NI = ('B', 'S', 'WS', 'ON', 'BN', 'LRE', 'RLE', 'LRO', 'RLO', 'PDF', 'LRI', 'RLI', 'FSI', 'PDI')


def bidi_class(ch: str) -> str:
    return unicodedata.bidirectional(ch) or 'L'


def has_rtl(text: str) -> bool:
    return any(bidi_class(c) in ('R', 'AL', 'AN') for c in text)


def base_level(text: str) -> int:
    """Paragraph level from the first strong character (P2-P3); 0 when there is none."""
    for c in text:
        t = bidi_class(c)
        if t == 'L':
            return 0
        if t in _STRONG_R:
            return 1
    return 0


def levels(text: str, base: int | None = None) -> list:
    """Embedding level of every character of `text` (one paragraph, no explicit embeddings)."""
    n = len(text)
    if base is None:
        base = base_level(text)
    if not n:
        return []
    e_dir = 'R' if base & 1 else 'L'
    t = [bidi_class(c) for c in text]
    # W1: NSM takes the type of the previous character (sos at the start)
    prev = e_dir
    for i in range(n):
        if t[i] == 'NSM':
            t[i] = 'ON' if prev in _NI else prev
        prev = t[i]
    # W2: EN after AL (last strong) -> AN; W3: AL -> R
    last = e_dir
    for i in range(n):
        if t[i] in ('L', 'R', 'AL'):
            last = t[i]
        elif t[i] == 'EN' and last == 'AL':
            t[i] = 'AN'
    t = ['R' if x == 'AL' else x for x in t]
    # W4: single ES between EN EN -> EN; single CS between two numbers of one type -> that type
    for i in range(1, n - 1):
        if t[i] == 'ES' and t[i - 1] == 'EN' and t[i + 1] == 'EN':
            t[i] = 'EN'
        elif t[i] == 'CS' and t[i - 1] == t[i + 1] and t[i - 1] in ('EN', 'AN'):
            t[i] = t[i - 1]
    # W5: ET sequences next to EN -> EN
    i = 0
    while i < n:
        if t[i] == 'ET':
            j = i
            while j < n and t[j] == 'ET':
                j += 1
            if (i and t[i - 1] == 'EN') or (j < n and t[j] == 'EN'):
                for k in range(i, j):
                    t[k] = 'EN'
            i = j
        else:
            i += 1
    # W6: remaining separators and terminators -> ON
    t = ['ON' if x in ('ES', 'ET', 'CS') else x for x in t]
    # W7: EN -> L when the last strong type (sos included) is L
    last = e_dir
    for i in range(n):
        if t[i] in ('L', 'R'):
            last = t[i]
        elif t[i] == 'EN' and last == 'L':
            t[i] = 'L'
    # N1/N2: neutral sequences take the direction of matching neighbours (EN/AN count as R), else e
    def strong(x):
        return 'L' if x == 'L' else 'R' if x in ('R', 'EN', 'AN') else None
    i = 0
    while i < n:
        if t[i] in _NI:
            j = i
            while j < n and t[j] in _NI:
                j += 1
            before = strong(t[i - 1]) if i else e_dir
            after = strong(t[j]) if j < n else e_dir
            d = before if before == after else e_dir
            for k in range(i, j):
                t[k] = d
            i = j
        else:
            i += 1
    # I1/I2
    out = []
    for x in t:
        if base & 1 == 0:
            out.append(base + (1 if x == 'R' else 2 if x in ('AN', 'EN') else 0))
        else:
            out.append(base + (1 if x in ('L', 'EN', 'AN') else 0))
    # L1: trailing whitespace goes to the paragraph level
    k = n - 1
    while k >= 0 and t and bidi_class(text[k]) in ('WS', 'S', 'B', 'BN'):
        out[k] = base
        k -= 1
    return out


def _script(ch: str) -> str:
    from fontTools import unicodedata as fud
    return fud.script(ch)


def runs(text: str, lev: list):
    """[(start, end, level, script)]: maximal ranges of one level and one script; Common (Zyyy) and Inherited
    (Zinh) characters take the script of the run they are in (preceding script first, else the next one)."""
    n = len(text)
    if not n:
        return []
    sc = [_script(c) for c in text]
    resolved = list(sc)
    cur = None
    for i in range(n):
        if resolved[i] in ('Zyyy', 'Zinh', 'Zzzz'):
            resolved[i] = cur
        else:
            cur = resolved[i]
    nxt = None
    for i in range(n - 1, -1, -1):
        if resolved[i] is None:
            resolved[i] = nxt
        else:
            nxt = resolved[i]
    resolved = [r or 'Zyyy' for r in resolved]
    out = []
    s = 0
    for i in range(1, n + 1):
        if i == n or lev[i] != lev[s] or resolved[i] != resolved[s]:
            out.append((s, i, lev[s], resolved[s]))
            s = i
    return out


def visual(items_levels: list) -> list:
    """Rule L2: indices of items in display order (left to right) given each item's level."""
    order = list(range(len(items_levels)))
    if not order:
        return order
    hi = max(items_levels)
    low_odd = min((lv for lv in items_levels if lv & 1), default=None)
    if low_odd is None:
        return order
    for lv in range(hi, low_odd - 1, -1):
        i = 0
        n = len(order)
        while i < n:
            if items_levels[order[i]] >= lv:
                j = i
                while j < n and items_levels[order[j]] >= lv:
                    j += 1
                order[i:j] = order[i:j][::-1]
                i = j
            else:
                i += 1
    return order


def open_controls(level: int) -> str:
    """Isolate + override for content at `level`: the content is laid out in that direction as one block."""
    return (RLI + RLO) if level & 1 else (LRI + LRO)


CLOSE = PDF + PDI


def wrap(pieces, base: int) -> str:
    """Join `pieces` [(string, level)] with isolates so a browser shows each piece at its level, in a block whose
    paragraph level is `base` (the page sets dir="rtl" on blocks of level 1)."""
    out = [open_controls(base)]
    stack = [base]
    for s, lv in pieces:
        while stack[-1] > lv and len(stack) > 1:
            out.append(CLOSE)
            stack.pop()
        while stack[-1] < lv:
            stack.append(stack[-1] + 1)
            out.append(open_controls(stack[-1]))
        out.append(s)
    while stack:
        out.append(CLOSE)
        stack.pop()
    return ''.join(out)
