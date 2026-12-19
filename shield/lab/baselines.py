"""Baseline protection schemes the Shield mechanisms are compared with.

B0  plain          original font, real text in the DOM (what every site does).
B1  sansai         reimplementation of the published "Sans-AI-class" idea (not their code): per-document PUA
                   remap of characters, +-2 font-unit random jitter of every outline point, zero-width
                   characters inserted between codes and right-to-left override runs holding reversed words.
B2  shuffle        per-document permutation of the letters used (the DOM holds real but wrong letters).

Every baseline returns a `BaselineDoc` with the same surface as a Shield ProtectedDocument where the lab needs
it: `font_bytes(fmt)`, `encode() -> [paragraph strings]`, `family`, `texts`, and `mode`.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

from fontTools.pens.basePen import AbstractPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.subset import Options as SubsetOptions, Subsetter
from fontTools.ttLib import TTFont

from shield.core.builder import mirror_latn_to_default, to_bytes
from shield.core.keys import drbg
from shield.core.textplan import normalise

ZW = ('​', '‌', '⁠')
RLO, PDF = '‮', '‬'


@dataclass
class BaselineDoc:
    mode: str
    font: TTFont
    texts: list
    family: str
    _codes: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def doc_id(self):
        return 'b' + self.family.split()[-1]

    @property
    def options(self):
        from types import SimpleNamespace
        return SimpleNamespace(mode='remap')          # baselines keep the font's kerning/ligatures

    def font_bytes(self, fmt='woff2'):
        return to_bytes(self.font, fmt)

    def encode(self, **_):
        return list(self._codes)


def _subset(font: TTFont, chars) -> TTFont:
    f = TTFont(io.BytesIO(_save(font)))
    o = SubsetOptions()
    o.layout_features = ['*']
    o.name_IDs = ['*']
    o.notdef_outline = True
    o.glyph_names = True
    o.hinting = True
    o.legacy_kern = True
    o.drop_tables += ['DSIG']
    s = Subsetter(o)
    s.populate(unicodes=set(chars) | {0x20, 0xA0})
    s.subset(f)
    return f


def _save(font):
    b = io.BytesIO()
    font.save(b)
    return b.getvalue()


def _set_cmap(font: TTFont, mapping: dict):
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_4, cmap_format_12
    cm = font['cmap']
    tables = []
    bmp = {c: g for c, g in mapping.items() if c <= 0xFFFF}
    for pid, eid in ((0, 3), (3, 1)):
        t = cmap_format_4(4)
        t.platformID, t.platEncID, t.language, t.cmap = pid, eid, 0, dict(bmp)
        tables.append(t)
    if any(c > 0xFFFF for c in mapping):
        for pid, eid in ((0, 4), (3, 10)):
            t = cmap_format_12(12)
            t.platformID, t.platEncID, t.language, t.format, t.reserved, t.length, t.nGroups = pid, eid, 0, 12, 0, 0, 0
            t.cmap = dict(mapping)
            tables.append(t)
    cm.tables = tables


def _rename(font, family):
    for rec in font['name'].names:
        if rec.nameID in (1, 4, 16, 21):
            rec.string = family
        elif rec.nameID in (3, 6):
            rec.string = family.replace(' ', '')


def plain(source, paragraphs, key=b'', **_):
    texts = [normalise(p) for p in paragraphs]
    return BaselineDoc('B0-plain', TTFont(io.BytesIO(source.data)), texts, 'Plain' + source.original_sha[:6],
                       _codes=texts)


class _JitterPen(AbstractPen):
    def __init__(self, out, rng, amp):
        self.out, self.rng, self.amp = out, rng, amp

    def _j(self, p):
        return (p[0] + self.rng.randint(-self.amp, self.amp), p[1] + self.rng.randint(-self.amp, self.amp))

    def moveTo(self, p): self.out.moveTo(self._j(p))
    def lineTo(self, p): self.out.lineTo(self._j(p))
    def curveTo(self, *ps): self.out.curveTo(*[self._j(p) for p in ps])
    def qCurveTo(self, *ps): self.out.qCurveTo(*[self._j(p) if p is not None else None for p in ps])
    def closePath(self): self.out.closePath()
    def endPath(self): self.out.endPath()
    def addComponent(self, g, t): raise NotImplementedError


def _jitter(font: TTFont, rng, amp=2):
    gs = font.getGlyphSet()
    order = font.getGlyphOrder()
    if 'glyf' in font:
        glyf = font['glyf']
        new = {}
        for gn in order:
            rec = DecomposingRecordingPen(gs)
            gs[gn].draw(rec)
            pen = TTGlyphPen(None)
            rec.replay(_JitterPen(pen, rng, amp))
            new[gn] = pen.glyph()
        for gn, g in new.items():
            glyf[gn] = g
            g.recalcBounds(glyf)
            adv, _ = font['hmtx'][gn]
            font['hmtx'][gn] = (adv, getattr(g, 'xMin', 0) if getattr(g, 'numberOfContours', 0) else 0)
        for tag in ('fpgm', 'prep', 'cvt ', 'hdmx', 'LTSH', 'VDMX'):
            if tag in font:
                del font[tag]
    else:
        cff = font['CFF '].cff
        top = cff.topDictIndex[0]
        cs = top.CharStrings
        for gn in order:
            rec = DecomposingRecordingPen(gs)
            gs[gn].draw(rec)
            pen = T2CharStringPen(font['hmtx'][gn][0], None)
            rec.replay(_JitterPen(pen, rng, amp))
            c = pen.getCharString(private=top.Private, globalSubrs=cff.GlobalSubrs)
            cs[gn] = c


def sansai(source, paragraphs, key=b'K' * 32, *, jitter=2, zw_rate=0.3, bidi_rate=0.5, **_):
    texts = [normalise(p) for p in paragraphs]
    chars = sorted({ord(c) for t in texts for c in t if not c.isspace()})
    font = _subset(source.font, chars)
    rng = drbg(key, 'sansai')
    pool = list(range(0xE000, 0xF900))
    rng.shuffle(pool)
    cm_src = source.font.getBestCmap()
    code_of = {c: pool[i] for i, c in enumerate(chars) if c in cm_src}
    mapping = {code_of[c]: cm_src[c] for c in code_of}
    mapping[0x20] = cm_src.get(0x20, '.notdef')
    mapping[0xA0] = cm_src.get(0xA0, mapping[0x20])
    _set_cmap(font, mapping)
    mirror_latn_to_default(font)
    _jitter(font, rng, jitter)
    fam = 'SansAI ' + source.original_sha[:6]
    _rename(font, fam)
    out = []
    for t in texts:
        words = t.split(' ')
        enc_words = []
        for w in words:
            cs = [chr(code_of.get(ord(c), ord(c))) for c in w]
            if len(cs) > 1 and rng.random() < bidi_rate:
                cs = [RLO] + cs[::-1] + [PDF]
            s = []
            for c in cs:
                s.append(c)
                if rng.random() < zw_rate:
                    s.append(ZW[rng.below(len(ZW))])
            enc_words.append(''.join(s))
        out.append(' '.join(enc_words))
    return BaselineDoc('B1-sansai', font, texts, fam, _codes=out)


def shuffle(source, paragraphs, key=b'K' * 32, **_):
    texts = [normalise(p) for p in paragraphs]
    letters = sorted({ord(c) for t in texts for c in t if c.isalpha()})
    others = sorted({ord(c) for t in texts for c in t if not c.isalpha() and not c.isspace()})
    font = _subset(source.font, letters + others)
    rng = drbg(key, 'shuffle')
    perm = letters[:]
    rng.shuffle(perm)
    code_of = dict(zip(letters, perm))          # displayed char -> DOM code (another real letter)
    cm_src = source.font.getBestCmap()
    mapping = {code_of[c]: cm_src[c] for c in letters if c in cm_src}
    for c in others + [0x20, 0xA0]:
        if c in cm_src:
            mapping[c] = cm_src[c]
    _set_cmap(font, mapping)
    fam = 'Shuffle ' + source.original_sha[:6]
    _rename(font, fam)
    out = [''.join(chr(code_of.get(ord(c), ord(c))) for c in t) for t in texts]
    return BaselineDoc('B2-shuffle', font, texts, fam, _codes=out)


BASELINES = {'B0-plain': plain, 'B1-sansai': sansai, 'B2-shuffle': shuffle}
