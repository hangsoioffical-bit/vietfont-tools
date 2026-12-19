"""Line breaking of protected text in browsers (REMEDIATION-LOG F-005).

Browsers find line-break opportunities from the Unicode Line_Break class of each code point (UAX #14).
Private-use codes have class XX, which UAX #14 resolves to AL (an ordinary letter): a string of private codes
breaks only at real spaces, so a protected hyphen, slash, dash, bracket, '!' or '?' loses the break
opportunities of the original and the page reflows.

remap mode (production default) therefore codes only letters, combining marks and decimal digits; every other
character (punctuation, symbols, separators) is served as itself, with its own glyph and its own class.
Chromium does not apply UAX #14 alone (Blink has its own table for pairs of ASCII characters and ICU for the
rest), so serving punctuation is not enough by itself: where the measured behaviour of the original and of
the remap form differ, remap inserts an explicit invisible control between the served character and the
following code: WORD JOINER (U+2060, no break) or ZERO WIDTH SPACE (U+200B, break). The rule
(`boundary_mark`) was measured for every ASCII punctuation mark and 55 other punctuation marks and symbols, with
ASCII and Vietnamese letters, ASCII digits and four outer contexts, on both sides of the served character
(3,440 boundaries, 54 differed, all of them covered here; remediation/probe_blink_pairs.py,
f005/blink_pairs.json, Chromium 153.0.8010.12). Other browsers and other Chromium versions may break some of
these boundaries differently (for the original as well); fidelity.release_check with Chromium widths is the
check that measures the real behaviour. Cost: punctuation and symbols are readable in the DOM text (letters
and digits are not); stated in KNOWN-LIMITATIONS.

Glyph modes (unit, fragment) code every character. `risks()` lists the positions whose break opportunities
may differ from the original; the release check fails closed on them (fidelity.release_check).

Python ships no Line_Break table. The classification in `risks()` uses the general category and the script; it
is deliberately conservative: it may report a risk where Chromium would break identically (tests in
tests/test_shield_remediation.py).
"""
from __future__ import annotations

import unicodedata

# letters of these scripts are not Line_Break AL (ID, CJ, SA, HL, H2/H3/JL/JV/JT ...): coding them as AL changes
# where lines break, so they are reported as risks in every mode
NON_AL_SCRIPTS = frozenset({'Hani', 'Hira', 'Kana', 'Bopo', 'Yiii', 'Hang', 'Thai', 'Laoo', 'Khmr', 'Mymr',
                            'Tale', 'Talu', 'Lana', 'Hebr', 'Tibt'})
NUMBER_JOINERS = frozenset('-/')            # HY, SY: UAX #14 LB25 forbids a break between them and a digit
WJ = '\u2060'                               # WORD JOINER: no break here
ZWSP = '\u200b'                             # ZERO WIDTH SPACE: break opportunity here
IS_CHARS = frozenset(',.:;\u037e\u0589\u060c\u060d\u07f8\u2044\ufe10\ufe13\ufe14')
# Measured Chromium rule (see module doc): served character -> marks for (kind before it, kind after it), kinds
# 'a' ASCII letter, 'd' ASCII digit, 'v' other letter, 's' space or paragraph start.
_NO_BREAK_BEFORE_ASCII = frozenset('!/|}')        # original: no break before an ASCII letter or digit
_BREAK_AFTER_SPACE_BEFORE_DIGIT = frozenset('\u2010\u2012\u2013')


def _kind(ch: str) -> str:
    if not ch or ch.isspace():
        return 's'
    if ch.isascii():
        return 'a' if ch.isalpha() else 'd' if ch.isdigit() else 'p'
    return 'v' if unicodedata.category(ch)[0] == 'L' else 'p'


def boundary_mark(before: str, served: str, nxt: str) -> str:
    """remap: control to emit between the served character `served` and the code of `nxt` ('' = none), given
    the character `before` the served one (' ' at paragraph start)."""
    pk, nk = _kind(before), _kind(nxt)
    if served in _NO_BREAK_BEFORE_ASCII and nk in ('a', 'd'):
        return WJ
    if served == '-':
        if pk == 'v' and nk == 'd':
            return WJ
        if pk == 's' and nk == 'a':
            return ZWSP
    if served in _BREAK_AFTER_SPACE_BEFORE_DIGIT and pk == 's' and nk == 'd':
        return ZWSP
    return ''


def _script(ch: str) -> str:
    from fontTools import unicodedata as fud
    return fud.script(ch)


def is_letter_or_digit(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat == 'Nd' or cat[0] in 'LM' or cat == 'Co'


def remap_coded(text: str) -> list:
    """Per character of `text`: True if remap mode serves it as a private code, False if as itself."""
    return [(is_letter_or_digit(ch) or _script_bound(ch)) and not ch.isspace() for ch in text]


def _script_bound(ch) -> bool:
    """Punctuation with Script_Extensions (U+3001 IDEOGRAPHIC COMMA: Hani Hira Kana ..., U+0964 DEVANAGARI DANDA ...).
    Chromium resolves its script from its neighbours only when they share one; between private codes it starts a
    run of its own, whose start is rounded to the pixel (1 px shifts of the rest of the line, found on Japanese,
    2026-12-13). Such characters are coded like letters."""
    from fontTools import unicodedata as fud
    return not fud.script_extension(ch) <= {'Zyyy', 'Zinh'}


# Approximate Line_Break classes of punctuation, enough to decide whether a break is possible between two
# characters (UAX #14 LB13-LB30). Unlisted punctuation and symbols count as "may break", i.e. as a risk.
_CLOSE_PUNCT = frozenset(')]')                                 # CP: CP x (AL|NU) (LB30)
_QUOTES = frozenset('"\'«»‘’‚‛“”„‟‹›')
_NO_BREAK_BEFORE = (frozenset(')]}!?,.:;/-–|…­⁠﻿‍')
                    | _QUOTES | IS_CHARS)                       # CL CP EX IS SY HY BA IN WJ ZWJ QU
# symbols of class AL (ASCII and Latin-1): letter-like for line breaking
_AL_SYMBOLS = frozenset('#&*=@^_`~<>§©¬®¯µ¶·×÷')
_NO_BREAK_TO_LETTER = frozenset('%‰‱′″°¢℃℉'  # PO x AL (LB24)
                                '$+\\£¥€₫−№')          # PR x AL (LB24)


def _is_open(ch):
    return unicodedata.category(ch) == 'Ps' or ch in _QUOTES


def _emoji_or_ideographic(ch):
    o = ord(ch)
    return (0x2E80 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF or 0x2600 <= o <= 0x27BF or 0x1F000 <= o <= 0x1FAFF)


def _break_after_possible(ch, nxt):
    """Could a browser break between the original characters `ch` (punctuation / symbol) and `nxt`?"""
    if nxt.isspace() or nxt in _NO_BREAK_BEFORE or unicodedata.category(nxt) in ('Pe', 'Pf', 'Mn', 'Me'):
        return False
    if _is_open(ch) or ch in _QUOTES:
        return False                                            # OP SP* x, QU x (LB14, LB19)
    letter = is_letter_or_digit(nxt) and _script(nxt) not in NON_AL_SCRIPTS if nxt.strip() else False
    if letter:
        if ch in _AL_SYMBOLS or ch in IS_CHARS or ch in _CLOSE_PUNCT or ch in _NO_BREAK_TO_LETTER:
            return False                                        # AL x AL, IS x AL, CP x AL, PR/PO x AL
        if ch in NUMBER_JOINERS and unicodedata.category(nxt) == 'Nd':
            return False                                        # HY x NU, SY x NU (LB25)
        return True                                             # HY, SY, EX, BA, IN, CL ... before a letter
    if ch in _AL_SYMBOLS and _is_open(nxt):
        return False                                            # AL x OP (LB30)
    return True


def risks(text: str, coded) -> list:
    """(index, char, reason) of the coded characters of `text` whose browser line breaking may differ from
    the original. `coded` is a list of booleans per character (True = served as a private code, which a browser
    treats as a letter: no break opportunity between two codes)."""
    out = []
    n = len(text)
    for i, ch in enumerate(text):
        if not coded[i] or ch.isspace():
            continue
        prev = text[i - 1] if i else ' '
        nxt = text[i + 1] if i + 1 < n else ' '
        cat = unicodedata.category(ch)
        if cat[0] in 'LM' or cat == 'Co':
            sc = _script(ch) if cat != 'Co' else 'Zyyy'
            if sc in NON_AL_SCRIPTS:
                out.append((i, ch, 'letters of script %s have their own line-break rules' % sc))
            elif cat[0] == 'M' and i and not coded[i - 1] and not prev.isspace():
                out.append((i, ch, 'combining mark attached to a served character'))
            continue
        if cat == 'Nd':
            continue
        # a coded punctuation mark or symbol (glyph modes), or a hyphen / solidus coded with a number (remap)
        if ch == '—' and i and not prev.isspace():
            out.append((i, ch, 'break opportunity before an em dash'))
            continue
        if _emoji_or_ideographic(ch) and i and not prev.isspace():
            out.append((i, ch, 'break opportunity before an ideographic or emoji character'))
            continue
        if i and not coded[i - 1] and not prev.isspace() and (
                _break_after_possible(prev, ch) != _break_after_possible(prev, 'a')):
            out.append((i, ch, 'line breaking between a served %r and a coded %r differs' % (prev, ch)))
            continue
        if i + 1 < n and coded[i + 1] and _break_after_possible(ch, nxt):
            out.append((i, ch, 'break opportunity after %r' % ch))
    return out


_CJK_NO_BREAK_BEFORE = frozenset('、。，．・：；？！゛゜ヽヾゝゞ々〻ー‐゠–〜～）〕］｝〉》」』】〙〗〟’”｠»'
                                 'ぁぃぅぇぉっゃゅょゎゕゖァィゥェォッャュョヮヵヶㇰㇱㇲㇳㇴㇵㇶㇷㇸㇹㇺㇻㇼㇽㇾㇿ'
                                 '…‥%％‰℃°′″,.:;!?)]}')
_CJK_NO_BREAK_AFTER = frozenset('（〔［｛〈《「『【〘〖〝‘“｟«([{$＄￥£€')


def _ideographic(ch: str) -> bool:
    o = ord(ch)
    return (0x2E80 <= o <= 0x9FFF or 0xA960 <= o <= 0xA97F or 0xAC00 <= o <= 0xD7FF or 0xF900 <= o <= 0xFAFF
            or 0xFE30 <= o <= 0xFE4F or 0xFF00 <= o <= 0xFFEF or 0x20000 <= o <= 0x3FFFF or 0x1100 <= o <= 0x11FF)


def cjk_break_between(a: str, b: str) -> bool:
    """Approximate UAX #14 between two characters when one of them is ideographic (Han, kana, Hangul, full
    width forms): a break is allowed except before closing punctuation / small kana and after opening
    punctuation. Used by the PDF writer when no measured opportunities exist."""
    if not (_ideographic(a) or _ideographic(b)):
        return False
    if b in _CJK_NO_BREAK_BEFORE or unicodedata.category(b) in ('Pe', 'Pf', 'Mn', 'Mc', 'Me'):
        return False
    if a in _CJK_NO_BREAK_AFTER or unicodedata.category(a) in ('Ps', 'Pi'):
        return False
    return True


def is_script_risk(reason: str) -> bool:
    """A risk that comes from the letters' own script (no spaces between words), not from punctuation: covered
    when the document's break opportunities were measured (ProtectedDocument.break_before)."""
    return reason.startswith('letters of script') or reason.startswith('break opportunity before an ideographic')


def summarise(found, limit=8) -> str:
    return ', '.join('%r at %d (%s)' % (c, i, why) for i, c, why in found[:limit]) + (
        ' and %d more' % (len(found) - limit) if len(found) > limit else '')
