"""Extraction attacks against protected HTML (the attacker gets the page and the served font).

L0  dom         text of the DOM as a crawler / copy-paste sees it (aria-labels included when present).
L1  glyph       per-glyph template matching: every glyph of the served font rendered at its pen origin and
                matched against renders of the base font's characters (base font known), one prediction
                per glyph.
L2  compose     adaptive: the attacker parses the font (cmap, advances), strips zero-width / bidi controls
                (resolving right-to-left override runs), groups glyphs into display units (zero-advance
                glyphs belong to the next advancing glyph), renders each unit as the browser would and
                matches it against base-font character and ligature renders.
L2  bank        same units, base font unknown: matched against size/position-normalised renders of a font
                bank (other fonts), i.e. a font-agnostic glyph classifier.
L2  freq        no rendering at all: units are clustered by outline identity (homophones merged through the
                font) and the substitution is solved from Vietnamese character statistics (see freq.py).
L3  ocr         rendering + OCR: see vision.py.
"""
from __future__ import annotations

import io
import unicodedata
from html.parser import HTMLParser

import freetype
import numpy as np
import uharfbuzz as hb
from fontTools.ttLib import TTFont

ZW_CHARS = {'​', '‌', '‍', '⁠', '﻿', '‎', '‏'}
RLO, LRO, PDF, RLE, LRE = '‮', '‭', '‬', '‫', '‪'
SPACES = {' ', ' '}


# ----------------------------------------------------------------------------------------------- L0
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}
_BLOCK = {'p', 'div', 'li', 'h1', 'h2', 'h3', 'h4', 'br', 'section', 'article'}


class _Text(HTMLParser):
    """Text nodes per block; with aria=True an element carrying aria-label contributes its label instead of
    its descendants (what an accessibility-aware crawler reads)."""

    def __init__(self, aria):
        super().__init__(convert_charrefs=True)
        self.aria = aria
        self.skip = 0
        self.blocks = [[]]
        self.stack = []
        self.label_at = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('script', 'style', 'template'):
            self.skip += 1
        if tag in _BLOCK:
            self.blocks.append([])
        if tag not in _VOID:
            self.stack.append(tag)
        if self.aria and self.label_at is None and a.get('aria-label') and not self.skip:
            self.blocks[-1].append(a['aria-label'])
            self.label_at = len(self.stack)

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'template'):
            self.skip = max(0, self.skip - 1)
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass
        if self.label_at is not None and len(self.stack) < self.label_at:
            self.label_at = None

    def handle_data(self, data):
        if not self.skip and self.label_at is None:
            self.blocks[-1].append(data)

    def text(self):
        return [''.join(b) for b in self.blocks if ''.join(b).strip()]


def l0_dom(page_html: str, aria: bool = True):
    """Paragraph texts a crawler extracts (aria-label text replaces the labelled element's content)."""
    p = _Text(aria)
    p.feed(page_html)
    return p.text()


def protected_runs(page_html: str):
    """The code strings inside the shield spans (what the adaptive attacker decodes)."""
    p = _Text(False)
    p.feed(page_html)
    return p.text()


# ----------------------------------------------------------------------------------------------- helpers
def resolve_controls(s: str) -> str:
    """Strip zero-width characters and resolve explicit override runs (RLO ... PDF displayed reversed)."""
    out, stack, buf = [], [], []
    for ch in s:
        if ch in ZW_CHARS:
            continue
        if ch in (RLO, RLE, LRO, LRE):
            stack.append((ch, buf))
            buf = []
            continue
        if ch == PDF and stack:
            kind, prev = stack.pop()
            seg = buf[::-1] if kind in (RLO, RLE) else buf
            buf = prev + seg
            continue
        buf.append(ch)
    while stack:
        kind, prev = stack.pop()
        buf = prev + (buf[::-1] if kind in (RLO, RLE) else buf)
    return ''.join(buf)


class Raster:
    """FreeType renderer of one font at a fixed pixel size (unhinted, grayscale)."""

    def __init__(self, data: bytes, px: int = 24):
        self.data = data
        self.face = freetype.Face(io.BytesIO(data))
        self.face.set_pixel_sizes(0, px)
        self.px = px
        self.upem = self.face.units_per_EM
        self.cache = {}
        self.H = int(2.6 * px)
        self.base = int(1.75 * px)
        self.ox = int(0.6 * px)
        self.W = int(4.5 * px)

    def glyph(self, gid):
        g = self.cache.get(gid)
        if g is None:
            self.face.load_glyph(gid, freetype.FT_LOAD_RENDER | freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_NO_BITMAP)
            s = self.face.glyph
            bm = s.bitmap
            a = np.array(bm.buffer, dtype=np.float32).reshape(bm.rows, bm.pitch)[:, :bm.width] / 255.0 if bm.rows else \
                np.zeros((0, 0), np.float32)
            g = (a, s.bitmap_left, s.bitmap_top)
            self.cache[gid] = g
        return g

    def run(self, placements):
        """placements: [(gid, x_units)] -> canvas image (H, W) float32, max-composited (coverage)."""
        img = np.zeros((self.H, self.W), np.float32)
        sc = self.px / self.upem
        for gid, xu in placements:
            a, left, top = self.glyph(gid)
            if a.size == 0:
                continue
            x0 = self.ox + int(round(xu * sc)) + left
            y0 = self.base - top
            h, w = a.shape
            xa, ya = max(0, x0), max(0, y0)
            xb, yb = min(self.W, x0 + w), min(self.H, y0 + h)
            if xb <= xa or yb <= ya:
                continue
            sub = a[ya - y0:yb - y0, xa - x0:xb - x0]
            np.maximum(img[ya:yb, xa:xb], sub, out=img[ya:yb, xa:xb])
        return img


class FontView:
    """What an attacker learns by parsing a served font."""

    def __init__(self, data: bytes):
        self.data = data
        self.tt = TTFont(io.BytesIO(data))
        self.cmap = self.tt.getBestCmap() or {}
        self.order = self.tt.getGlyphOrder()
        self.gid = {n: i for i, n in enumerate(self.order)}
        self.adv = {self.gid[n]: self.tt['hmtx'][n][0] for n in self.order}
        self.upem = self.tt['head'].unitsPerEm
        self._outline_key = {}

    def gid_of(self, ch):
        n = self.cmap.get(ord(ch))
        return self.gid.get(n, 0) if n is not None else None

    def outline_key(self, gid):
        """Identity of a glyph's drawing (homophones share it)."""
        k = self._outline_key.get(gid)
        if k is None:
            from fontTools.pens.recordingPen import DecomposingRecordingPen
            gs = self.tt.getGlyphSet()
            rec = DecomposingRecordingPen(gs)
            gs[self.order[gid]].draw(rec)
            k = (self.adv[gid], tuple((op, tuple(tuple(round(c) for c in p) if p else None for p in pts))
                                      for op, pts in rec.value))
            self._outline_key[gid] = k
        return k


def units_of(fv: FontView, codes: str):
    """Split a code string into display units: [(kind, [(gid, x_units)], advance)] with kind 'ink'|'space'|'other'."""
    s = resolve_controls(codes)
    units, cur, pen = [], [], 0
    for ch in s:
        if ch in SPACES:
            if cur:
                units.append(('ink', cur, pen))
                cur, pen = [], 0
            units.append(('space', [], 0))
            continue
        g = fv.gid_of(ch)
        if g is None:
            if cur:
                units.append(('ink', cur, pen))
                cur, pen = [], 0
            units.append(('other', ch, 0))
            continue
        cur.append((g, pen))
        pen += fv.adv[g]
        if fv.adv[g] > 0:
            units.append(('ink', cur, pen))
            cur, pen = [], 0
    if cur:
        units.append(('ink', cur, pen))
    return units


# ----------------------------------------------------------------------------------------------- templates
ALPHABET_RANGES = ((0x21, 0x7E), (0xA1, 0x24F), (0x1E00, 0x1EFF), (0x2010, 0x2027), (0x2030, 0x205E),
                   (0x20A0, 0x20CF), (0x2100, 0x214F))
LIGATURE_PAIRS = ('fi', 'fl', 'ff', 'ffi', 'ffl', 'ft', 'st', 'ct', 'Th', 'tt', 'fj', 'fb', 'fh', 'fk')


def alphabet(cmap):
    out = []
    for a, b in ALPHABET_RANGES:
        for c in range(a, b + 1):
            if c in cmap and unicodedata.category(chr(c))[0] in 'LNPS':
                out.append(chr(c))
    return out


_HB = {}


def _hbfont(data):
    import hashlib
    k = hashlib.sha1(data).hexdigest()
    f = _HB.get(k)
    if f is None:
        if len(_HB) > 64:
            _HB.clear()
        f = _HB[k] = hb.Font(hb.Face(data))
    return f


def _shape(data, text, features=None):
    font = _hbfont(data)
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    buf.language = 'vi'
    hb.shape(font, buf, features or {})
    pls, x = [], 0
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        pls.append((info.codepoint, x + pos.x_offset))
        x += pos.x_advance
    return pls, x, [i.cluster for i in buf.glyph_infos]


class BaseTemplates:
    """Renders of the base font's characters (and ligature clusters) at the pen origin."""

    def __init__(self, base_data: bytes, px: int = 24):
        self.r = Raster(base_data, px)
        cmap = TTFont(io.BytesIO(base_data)).getBestCmap() or {}
        labels, imgs = [], []
        for ch in alphabet(cmap):
            pls, _, _ = _shape(base_data, ch, {'kern': False})
            labels.append(ch)
            imgs.append(self.r.run(pls))
        for lig in LIGATURE_PAIRS:
            if all(ord(c) in cmap for c in lig):
                pls, _, cl = _shape(base_data, lig)
                if len(pls) < len(lig):          # the font forms a ligature
                    labels.append(lig)
                    imgs.append(self.r.run(pls))
        self.labels = labels
        self.T = np.stack([i.ravel() for i in imgs]).astype(np.float32)
        self.tn = (self.T ** 2).sum(1)

    def classify(self, imgs):
        Q = np.stack([i.ravel() for i in imgs]).astype(np.float32)
        qn = (Q ** 2).sum(1)
        d = qn[:, None] + self.tn[None, :] - 2 * Q @ self.T.T
        d = d / (qn[:, None] + self.tn[None, :] + 1e-6)
        j = d.argmin(1)
        return [self.labels[k] for k in j], d[np.arange(len(j)), j]


def _crop_feature(img, px, size=20):
    ys, xs = np.nonzero(img > 0.15)
    if len(ys) == 0:
        return np.zeros(size * size + 4, np.float32)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    c = img[y0:y1, x0:x1]
    h, w = c.shape
    m = max(h, w)
    sq = np.zeros((m, m), np.float32)
    sq[(m - h) // 2:(m - h) // 2 + h, (m - w) // 2:(m - w) // 2 + w] = c
    import cv2
    z = cv2.resize(sq, (size, size), interpolation=cv2.INTER_AREA)
    base = int(1.75 * px)
    geo = np.array([h / px, w / px, (base - y0) / px, (y1 - base) / px], np.float32) * 6.0
    return np.concatenate([z.ravel(), geo])


_BANK = {}


def _bank_features(data, px):
    import hashlib
    k = (hashlib.sha1(data).hexdigest(), px)
    got = _BANK.get(k)
    if got is None:
        r = Raster(data, px)
        cmap = TTFont(io.BytesIO(data)).getBestCmap() or {}
        labels, feats = [], []
        for ch in alphabet(cmap):
            pls, _, _ = _shape(data, ch, {'kern': False})
            labels.append(ch)
            feats.append(_crop_feature(r.run(pls), px))
        got = _BANK[k] = (labels, np.stack(feats) if feats else np.zeros((0, 404), np.float32))
    return got


class BankTemplates:
    """Font-agnostic templates: size/position-normalised renders of the same alphabet in other fonts."""

    def __init__(self, bank_datas, px: int = 32):
        self.px = px
        labels, feats = [], []
        for data in bank_datas:
            lb, F = _bank_features(data, px)
            labels += lb
            feats.append(F)
        self.labels = labels
        self.F = np.vstack(feats)
        self.fn = (self.F ** 2).sum(1)

    def classify(self, imgs):
        Q = np.stack([_crop_feature(i, self.px) for i in imgs])
        qn = (Q ** 2).sum(1)
        d = qn[:, None] + self.fn[None, :] - 2 * Q @ self.F.T
        j = d.argmin(1)
        return [self.labels[k] for k in j]


# ----------------------------------------------------------------------------------------------- attacks
def l1_glyph(page_html: str, served_font: bytes, base: BaseTemplates):
    fv = FontView(served_font)
    r = Raster(served_font, base.r.px)
    runs = protected_runs(page_html)
    cache = {}
    out = []
    for run in runs:
        s = resolve_controls(run)
        parts = []
        for ch in s:
            if ch in SPACES:
                parts.append(' ')
                continue
            g = fv.gid_of(ch)
            if g is None:
                parts.append(ch)
                continue
            if g not in cache:
                img = r.run([(g, 0)])
                cache[g] = base.classify([img])[0][0] if img.any() else ''
            parts.append(cache[g])
        out.append(''.join(parts))
    return out


def _unit_images(page_html, served_font, px):
    fv = FontView(served_font)
    r = Raster(served_font, px)
    runs = protected_runs(page_html)
    per_run = [units_of(fv, run) for run in runs]
    keys, imgs = {}, []
    for units in per_run:
        for kind, pls, adv in units:
            if kind != 'ink':
                continue
            k = tuple(fv.outline_key(g) + (x,) for g, x in pls)
            if k not in keys:
                keys[k] = len(imgs)
                imgs.append(r.run(pls))
    return fv, per_run, keys, imgs


def _assemble(fv, per_run, keys, labels):
    out = []
    for units in per_run:
        parts = []
        for kind, pls, adv in units:
            if kind == 'space':
                parts.append(' ')
            elif kind == 'other':
                parts.append(pls)
            else:
                parts.append(labels[keys[tuple(fv.outline_key(g) + (x,) for g, x in pls)]])
        out.append(''.join(parts))
    return out


def l2_compose(page_html: str, served_font: bytes, base: BaseTemplates):
    fv, per_run, keys, imgs = _unit_images(page_html, served_font, base.r.px)
    labels = base.classify(imgs)[0] if imgs else []
    return _assemble(fv, per_run, keys, labels), {'distinct_units': len(imgs)}


def l2_bank(page_html: str, served_font: bytes, bank: BankTemplates):
    fv, per_run, keys, imgs = _unit_images(page_html, served_font, bank.px)
    labels = bank.classify(imgs) if imgs else []
    return _assemble(fv, per_run, keys, labels), {'distinct_units': len(imgs)}


def unit_stream(page_html: str, served_font: bytes):
    """Unit-class sequence for the frequency attack: units clustered by outline identity (homophone codes
    merged; kerning variants of a unit, which differ only in advance, merged too)."""
    fv = FontView(served_font)
    seqs, keys = [], {}
    for run in protected_runs(page_html):
        seq = []
        for kind, pls, adv in units_of(fv, run):
            if kind == 'space':
                seq.append(-1)
            elif kind == 'other':
                seq.append(-2)
            else:
                k = tuple(sorted((fv.outline_key(g)[1], x) for g, x in pls if fv.outline_key(g)[1]))
                seq.append(keys.setdefault(k, len(keys)))
        seqs.append(seq)
    return seqs, len(keys)
