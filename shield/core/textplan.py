"""Text plan: Unicode normalisation, shaping with the *source* font, and the stream of output units.

The source font is shaped with HarfBuzz exactly as a browser would shape it (same OpenType features,
same language), so every contextual effect (kerning, ligatures, contextual alternates, mark positioning)
is captured. Each HarfBuzz cluster becomes one output *unit*: a fixed ink appearance (source glyph ids
with offsets) and an advance that already includes kerning. The shielded font then reproduces each unit
with plain advances and no OpenType layout tables, so every renderer lays it out identically.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

import uharfbuzz as hb

DEFAULT_FEATURES = None      # None = HarfBuzz/browser defaults (kern, liga, clig, calt, ccmp, locl, mark, mkmk...)
SPACES = {' ': 0x20, ' ': 0xA0}
WS_RE = re.compile(r'[ \t\r\n\f\v]+')


def is_default_ignorable(ch: str) -> bool:
    cp = ord(ch)
    return (cp in (0x00AD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0)
            or 0x180B <= cp <= 0x180F or 0x200B <= cp <= 0x200F or 0x202A <= cp <= 0x202E
            or 0x2060 <= cp <= 0x206F or 0xFE00 <= cp <= 0xFE0F or cp == 0xFEFF or 0xFFF0 <= cp <= 0xFFF8
            or 0xE0000 <= cp <= 0xE0FFF)


@dataclass(frozen=True)
class Unit:
    kind: str                  # 'ink' | 'space' | 'control' | 'missing'
    text: str                  # source characters (NFC) covered by this unit
    start: int                 # character offset in the paragraph
    glyphs: tuple = ()         # ((gid, dx, dy), ...) in font units, relative to the unit origin
    advance: int = 0           # font units, kerning included
    level: int = 0             # bidi embedding level (odd = right to left), see core/bidi.py

    @property
    def appearance(self):
        return self.glyphs


@dataclass
class Paragraph:
    text: str                  # normalised text
    units: list                # in logical (reading) order
    base: int = 0              # paragraph bidi level (1 = right-to-left paragraph)

    @property
    def advance(self) -> int:
        return sum(u.advance for u in self.units)


def normalise(text: str, *, collapse_whitespace: bool = True) -> str:
    """NFC; optionally collapse whitespace runs to one space like CSS `white-space: normal`."""
    text = unicodedata.normalize('NFC', text)
    if collapse_whitespace:
        text = WS_RE.sub(' ', text).strip(' ')
    return text


class Shaper:
    """HarfBuzz shaper for one source font at unitsPerEm scale (positions in font units)."""

    def __init__(self, data: bytes, *, lang: str | None = 'vi', features: dict | None = DEFAULT_FEATURES):
        self.blob = hb.Blob(data)
        self.face = hb.Face(self.blob)
        self.font = hb.Font(self.face)
        self.upm = self.face.upem
        self.font.scale = (self.upm, self.upm)
        self.lang = lang
        self.features = features

    def shape(self, text: str, *, direction: str = 'ltr', script: str = 'Latn'):
        buf = hb.Buffer()
        buf.add_codepoints([ord(c) for c in text])
        buf.direction = direction
        buf.script = script if script not in ('Zyyy', 'Zinh', 'Zzzz') else 'Latn'
        if self.lang:
            buf.language = self.lang
        buf.cluster_level = hb.BufferClusterLevel.MONOTONE_GRAPHEMES
        hb.shape(self.font, buf, self.features or {})
        return buf.glyph_infos, buf.glyph_positions

    def plan(self, text: str) -> Paragraph:
        """Shape one paragraph (no newlines) into units, in logical order.

        The paragraph is split into runs of one bidi level and one script (core/bidi.py), each shaped with its
        own direction and script as a browser does. A paragraph that is one left-to-right run (any Latin text)
        is shaped exactly as before: one buffer, direction ltr."""
        from . import bidi
        rtl = bidi.has_rtl(text)
        base = bidi.base_level(text) if rtl else 0
        lev = bidi.levels(text, base) if rtl else [0] * len(text)
        rs = bidi.runs(text, lev) if text else []
        if len(rs) <= 1:
            script = rs[0][3] if rs else 'Latn'
            units = self._plan_run(text, 0, len(text), lev[0] if lev else 0, script)
            return Paragraph(text=text, units=units, base=base)
        units = []
        for s, e, lv, script in rs:
            units += self._plan_run(text, s, e, lv, script)
        return Paragraph(text=text, units=units, base=base)

    def _plan_run(self, text: str, s: int, e: int, level: int, script: str) -> list:
        """Units of text[s:e] (one level, one script), in logical order, starts relative to the paragraph."""
        run = text[s:e]
        rtl = bool(level & 1)
        infos, pos = self.shape(run, direction='rtl' if rtl else 'ltr', script=script)
        starts = sorted({i.cluster for i in infos})
        end_of = {a: b for a, b in zip(starts, starts[1:] + [len(run)])}
        units = []
        n = len(infos)
        i = 0
        while i < n:
            cl = infos[i].cluster
            j = i
            while j < n and infos[j].cluster == cl:
                j += 1
            chunk = run[cl:end_of[cl]]
            pen = 0
            glyphs = []
            missing = False
            for k in range(i, j):
                gid = infos[k].codepoint
                p = pos[k]
                if gid == 0:
                    missing = True
                glyphs.append((gid, pen + p.x_offset, p.y_offset))
                pen += p.x_advance
            if chunk and all(c in SPACES for c in chunk):
                kind = 'space'
            elif chunk and all(is_default_ignorable(c) for c in chunk):
                kind = 'control'
            elif missing:
                kind = 'missing'
            else:
                kind = 'ink'
            adv = int(pen)
            if kind == 'space' and len(glyphs) == 1:
                # Kerning HarfBuzz put on a space moves to the previous ink unit: same pen positions after it,
                # and every space can then use one fixed space glyph with its nominal advance.
                nominal = int(self.font.get_glyph_h_advance(glyphs[0][0]))
                delta = adv - nominal
                if delta and units and units[-1].kind == 'ink':
                    prev = units[-1]
                    units[-1] = Unit(prev.kind, prev.text, prev.start, prev.glyphs, prev.advance + delta, prev.level)
                    adv = nominal
            units.append(Unit(kind=kind, text=chunk, start=s + cl, glyphs=tuple(glyphs), advance=adv, level=level))
            i = j
        if rtl:
            units.reverse()                 # HarfBuzz returns right-to-left runs in visual order
        return units
