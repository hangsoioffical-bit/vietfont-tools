"""Fidelity gate: render the original and the shielded text and fail closed on visible differences.

Engine 'ft'       HarfBuzz shaping + FreeType grayscale rasterisation, unhinted, glyphs placed at exact
                  sub-pixel positions (FT_Set_Transform delta) and composited with SrcOver in linear
                  coverage - the model of what a browser does with overlapping glyphs.
Engine 'chromium' the two pages (reference font + real text, shielded font + codes) rendered by headless
                  Chromium with the same CSS, full-page screenshots compared per RGB channel (LCD AA).

Metrics: max/mean absolute difference (0..255), counts above 16/32/64, SSIM, max of the difference after a
Gaussian blur of 1 px (isolated single-pixel differences are invisible; low-frequency ones are not), and
layout: line-advance equality in font units (ft) / page height and paragraph boxes (chromium).
"""
from __future__ import annotations

import io
import time as _time
from dataclasses import dataclass, field

import cv2
import freetype
import numpy as np
import uharfbuzz as hb

# Gate profiles, pre-registered 2026-12-10 before the 51-font benchmark (EXPERIMENT-LOG.md, entry G1).
# 'strict' : near pixel identity (remap mode passes it exactly).
# 'default': differences no larger than those between two legitimate renderings of the same font: on the
#            Lora probe, hinted vs unhinted Chromium rendering of the *original* font differed by blur
#            22-39/255 and 85-234 pixels > 64/255; the default limits sit at the low end of that range.
# Layout is exact in both profiles (advances in font units; page height and paragraph boxes in Chromium).
PROFILES = {
    'strict': {'blur_max': 10.0, 'n64_per_10k': 0.0, 'mean': 0.6, 'advance_units': 0},
    'default': {'blur_max': 32.0, 'n64_per_10k': 5.0, 'mean': 4.0, 'advance_units': 0},
}
DEFAULT_LIMITS = PROFILES['default']


def limits_for(profile_or_limits=None):
    if profile_or_limits is None:
        return dict(DEFAULT_LIMITS)
    if isinstance(profile_or_limits, str):
        return dict(PROFILES[profile_or_limits])
    return dict(DEFAULT_LIMITS, **profile_or_limits)


@dataclass
class DiffStats:
    max: float
    mean: float
    n16: int
    n32: int
    n64: int
    ssim: float
    blur_max: float
    pixels: int

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class GateResult:
    engine: str
    passed: bool
    stats: dict
    failures: list = field(default_factory=list)
    detail: dict = field(default_factory=dict)

    def to_dict(self):
        return {'engine': self.engine, 'passed': self.passed, 'stats': self.stats, 'failures': self.failures,
                'detail': self.detail}


BAND_PIXELS = 1_000_000     # pixels per band when a large 8-bit image is compared band by band
BAND_MARGIN = 16            # rows of context each side of a band: > blur radius (4) and SSIM window radius (3)
BANDED_FROM = 2_000_000     # 8-bit images with more pixels than this are compared in bands


def diff_stats(a: np.ndarray, b: np.ndarray) -> DiffStats:
    """a, b: images in [0,255] (H,W) or (H,W,C); background must be identical (white or 0 ink).

    Large 8-bit images (full-page screenshots, PDF pages at high dpi) go through _diff_stats_banded, which gives
    the same statistics in bounded memory (the whole-image path made float32 and float64 copies of the page:
    gigabytes for a long document)."""
    if a.dtype == np.uint8 and b.dtype == np.uint8 and \
            max(a.shape[0], b.shape[0]) * max(a.shape[1], b.shape[1]) > BANDED_FROM:
        return _diff_stats_banded(a, b)
    if a.shape != b.shape:
        h = max(a.shape[0], b.shape[0])
        w = max(a.shape[1], b.shape[1])

        def pad(x):
            out = np.full((h, w) + x.shape[2:], x.flat[0] if x.size else 0, np.float32)
            out[:x.shape[0], :x.shape[1]] = x
            return out
        a, b = pad(a), pad(b)
    d = np.abs(a.astype(np.float32) - b.astype(np.float32))
    if d.ndim == 3:
        d = d.max(axis=2)
        ga = a.astype(np.float32).mean(axis=2)
        gb = b.astype(np.float32).mean(axis=2)
    else:
        ga, gb = a.astype(np.float32), b.astype(np.float32)
    ink = (np.abs(ga - np.median(ga)) > 1) | (np.abs(gb - np.median(gb)) > 1)
    npx = int(ink.sum())
    try:
        from skimage.metrics import structural_similarity
        ssim = float(structural_similarity(ga, gb, data_range=255.0)) if min(ga.shape) >= 7 else 1.0
    except Exception:
        ssim = float('nan')
    blur = cv2.GaussianBlur(ga - gb, (0, 0), 1.0)
    return DiffStats(max=float(d.max()), mean=float(d[ink].mean()) if npx else 0.0, n16=int((d > 16).sum()),
                     n32=int((d > 32).sum()), n64=int((d > 64).sum()), ssim=ssim, blur_max=float(np.abs(blur).max()),
                     pixels=npx)


def _rows(x: np.ndarray, r0: int, r1: int, h: int, w: int) -> np.ndarray:
    """Rows [r0, r1) of x as diff_stats sees it after padding to (h, w) with x.flat[0] (float32)."""
    out = np.full((r1 - r0, w) + x.shape[2:], x.flat[0] if x.size else 0, np.float32)
    top = min(r1, x.shape[0])
    if top > r0:
        out[:top - r0, :x.shape[1]] = x[r0:top]
    return out


def _gray_median(x: np.ndarray, h: int, w: int) -> np.float32:
    """np.median of diff_stats' gray image (channel mean, float32) of x padded to (h, w), from an exact histogram
    of channel sums: no full-size float copy."""
    ch = x.shape[2] if x.ndim == 3 else 1
    hist = np.zeros(255 * ch + 1, np.int64)
    step = max(1, BAND_PIXELS // max(1, w))
    for r0 in range(0, x.shape[0], step):
        part = x[r0:r0 + step]
        s = part.sum(axis=2, dtype=np.int64) if ch > 1 else part.astype(np.int64)
        hist += np.bincount(s.ravel(), minlength=hist.size)
    pad = h * w - x.shape[0] * x.shape[1]
    if pad:                                            # diff_stats pads every channel with x.flat[0]
        hist[ch * int(x.flat[0] if x.size else 0)] += pad
    n = h * w
    cum = np.cumsum(hist)
    mid = [int(np.searchsorted(cum, k, side='right')) for k in ((n - 1) // 2, n // 2)]
    vals = np.array(mid, np.float32) / np.float32(ch) if ch > 1 else np.array(mid, np.float32)
    return vals[0] if n % 2 else vals.mean(dtype=np.float32)


def _diff_stats_banded(a: np.ndarray, b: np.ndarray) -> DiffStats:
    """diff_stats of two 8-bit images, one band of rows at a time (each band read with BAND_MARGIN rows of
    context, statistics taken on its own rows only). Max, counts, ink pixels and the blurred maximum are the
    whole-image values exactly (the blur and the ink threshold see the same neighbourhood and the same global
    median); the mean and SSIM differ only by floating-point summation order."""
    h, w = max(a.shape[0], b.shape[0]), max(a.shape[1], b.shape[1])
    med_a, med_b = _gray_median(a, h, w), _gray_median(b, h, w)
    step = max(64, BAND_PIXELS // w)
    dmax, n16, n32, n64, npx, ink_sum, blur_max = 0.0, 0, 0, 0, 0, 0.0, 0.0
    ssim_sum, ssim_n, pad = 0.0, 0, 3                  # skimage crops (win_size - 1) // 2 from every edge
    try:
        from skimage.metrics import structural_similarity
    except Exception:
        structural_similarity = None
    for r0 in range(0, h, step):
        r1 = min(h, r0 + step)
        lo, hi = max(0, r0 - BAND_MARGIN), min(h, r1 + BAND_MARGIN)
        A, B = _rows(a, lo, hi, h, w), _rows(b, lo, hi, h, w)
        c0, c1 = r0 - lo, r1 - lo
        d = np.abs(A - B)
        if d.ndim == 3:
            d = d.max(axis=2)
            ga, gb = A.mean(axis=2), B.mean(axis=2)
        else:
            ga, gb = A, B
        del A, B
        blur = cv2.GaussianBlur(ga - gb, (0, 0), 1.0)
        blur_max = max(blur_max, float(np.abs(blur[c0:c1]).max()))
        del blur
        if structural_similarity is not None and min(h, w) >= 7:
            _, smap = structural_similarity(ga, gb, data_range=255.0, full=True)
            g0, g1 = max(c0, pad - lo), min(c1, h - pad - lo)
            if g1 > g0:
                part = smap[g0:g1, pad:w - pad]
                ssim_sum += float(part.sum())
                ssim_n += part.size
            del smap
        dc = d[c0:c1]
        ink = (np.abs(ga[c0:c1] - med_a) > 1) | (np.abs(gb[c0:c1] - med_b) > 1)
        dmax = max(dmax, float(dc.max()))
        n16 += int((dc > 16).sum())
        n32 += int((dc > 32).sum())
        n64 += int((dc > 64).sum())
        k = int(ink.sum())
        npx += k
        if k:
            ink_sum += float(dc[ink].sum(dtype=np.float64))
    if structural_similarity is None:
        ssim = float('nan')
    else:
        ssim = ssim_sum / ssim_n if ssim_n else 1.0
    return DiffStats(max=dmax, mean=ink_sum / npx if npx else 0.0, n16=n16, n32=n32, n64=n64, ssim=ssim,
                     blur_max=blur_max, pixels=npx)


def check_sizes(per_size: dict, limits=None, extra=None):
    """Failures over several rendered sizes: every size must pass every criterion.

    Before REMEDIATION-LOG C-02 the FT gate checked all criteria only on the size with the largest blurred
    difference, so a size with a higher mean difference or more >64/255 pixels but a lower blur was never
    checked. One message per criterion (the worst failing size, plus the list of failing sizes), so failure
    reasons stay countable per gate."""
    limits = limits_for(limits)
    by_reason = {}
    for px, st in per_size.items():
        s = st if isinstance(st, DiffStats) else DiffStats(**st)
        for f in check(s, limits):
            reason = ' '.join(f.split(' ')[:2]) if not f[0].isdigit() else 'pixels >64'
            by_reason.setdefault(reason, []).append((px, f, s))
    fails = []
    for reason, items in by_reason.items():
        worst_px, msg, _s = items[0]
        if reason.startswith('blurred'):
            worst_px, msg, _s = max(items, key=lambda t: t[2].blur_max)
        elif reason.startswith('mean'):
            worst_px, msg, _s = max(items, key=lambda t: t[2].mean)
        else:
            worst_px, msg, _s = max(items, key=lambda t: t[2].n64 / max(1, t[2].pixels))
        sizes = ', '.join(_fmt_px(p) for p, _m, _x in items)
        fails.append('%s (worst at %s px; failing sizes: %s)' % (msg, _fmt_px(worst_px), sizes))
    return fails + list(extra or [])


def check(stats: DiffStats, limits=None, extra=None):
    limits = limits_for(limits)
    fails = []
    if stats.blur_max > limits['blur_max']:
        fails.append('blurred difference %.1f/255 > %.1f' % (stats.blur_max, limits['blur_max']))
    per10k = 1e4 * stats.n64 / max(1, stats.pixels)
    if per10k > limits['n64_per_10k']:
        fails.append('%d pixels (%.1f per 10k ink px) differ by more than 64/255' % (stats.n64, per10k))
    if stats.mean > limits['mean']:
        fails.append('mean difference %.2f/255 > %.2f' % (stats.mean, limits['mean']))
    if extra:
        fails += extra
    return fails


# --- FreeType/HarfBuzz engine --------------------------------------------------------------------------
class FTRenderer:
    def __init__(self, data: bytes, features=None, lang='vi'):
        self.data = data
        self.face = freetype.Face(io.BytesIO(data))
        self.hbfont = hb.Font(hb.Face(hb.Blob(data)))
        self.upm = self.face.units_per_EM
        self.hbfont.scale = (self.upm, self.upm)
        self.features = features
        self.lang = lang
        self._px = None

    def shape(self, text):
        buf = hb.Buffer()
        buf.add_codepoints([ord(c) for c in text])
        buf.guess_segment_properties()      # as a browser does: PUA text gets script Unknown, not Latin
        if self.lang:
            buf.language = self.lang
        hb.shape(self.hbfont, buf, self.features or {})
        return buf.glyph_infos, buf.glyph_positions

    def layout_clusters(self, text):
        """[(gid, pen, x_offset, y_offset, cluster)] in font units for the whole text, and the total advance."""
        infos, pos = self.shape(text)
        pen = 0
        out = []
        for i, p in zip(infos, pos):
            out.append((i.codepoint, pen, p.x_offset, p.y_offset, i.cluster))
            pen += p.x_advance
        return out, pen

    def layout(self, text):
        """[(gid, x, y)] in font units and the total advance."""
        infos, pos = self.shape(text)
        pen = 0
        out = []
        for i, p in zip(infos, pos):
            out.append((i.codepoint, pen + p.x_offset, p.y_offset))
            pen += p.x_advance
        return out, pen

    MAX_GLYPH_EM = 16          # a glyph larger than this (in em) is refused, see intake.MAX_EXTENT_EM (F-009)

    def render(self, placements, px: float, width: int, height: int, origin=(4.0, None)):
        """Composite glyphs (gid, x_units, y_units) onto a canvas; returns ink coverage 0..255 (float32).
        Cost is bounded: a glyph whose outline exceeds MAX_GLYPH_EM em is refused before it is rasterised, and
        bitmaps are read through numpy, not a Python list (REMEDIATION-LOG F-009)."""
        face = self.face
        if self._px != px:
            face.set_char_size(0, int(round(px * 64)), 72, 72)
            self._px = px
        k = px / self.upm
        ox = origin[0]
        oy = origin[1] if origin[1] is not None else height * 0.75
        canvas = np.zeros((height, width), np.float32)
        flags = freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_NO_BITMAP
        cap = self.MAX_GLYPH_EM * px * 64            # 26.6 fixed point
        for gid, xu, yu in placements:
            x = ox + xu * k
            y = oy - yu * k
            ix, iy = int(np.floor(x)), int(np.floor(y))
            fx, fy = x - ix, y - iy
            m = freetype.Matrix(0x10000, 0, 0, 0x10000)
            face.set_transform(m, freetype.Vector(int(round(fx * 64)), int(round(-fy * 64))))
            face.load_glyph(gid, flags)
            g = face.glyph
            mt = g.metrics
            if mt.width > cap or mt.height > cap or abs(mt.horiBearingX) > cap or abs(mt.horiBearingY) > cap:
                from ..errors import FidelityFailure
                raise FidelityFailure('glyph %d is larger than %d em at %g px: implausible metrics, refused'
                                      % (gid, self.MAX_GLYPH_EM, px), glyph=int(gid))
            g.render(freetype.FT_RENDER_MODE_NORMAL)
            bm = g.bitmap
            if bm.rows == 0 or bm.width == 0:
                continue
            raw = np.ctypeslib.as_array(bm._FT_Bitmap.buffer, shape=(bm.rows * abs(bm.pitch),))
            a = raw.reshape(bm.rows, abs(bm.pitch))[:, :bm.width].astype(np.float32) / 255.0
            x0 = ix + g.bitmap_left
            y0 = iy - g.bitmap_top
            ys, xs = max(0, y0), max(0, x0)
            ye, xe = min(height, y0 + a.shape[0]), min(width, x0 + a.shape[1])
            if ye <= ys or xe <= xs:
                continue
            sub = a[ys - y0:ye - y0, xs - x0:xe - x0]
            canvas[ys:ye, xs:xe] = 1.0 - (1.0 - canvas[ys:ye, xs:xe]) * (1.0 - sub)
        face.set_transform(freetype.Matrix(0x10000, 0, 0, 0x10000), freetype.Vector(0, 0))
        return canvas * 255.0


def split_lines(text: str, codes: str, advance_of_line, max_units: int):
    """Greedy line breaking at spaces, identical for text and codes (both have spaces at the same places)."""
    tw = text.split(' ')
    cw = codes.split(' ')
    if len(tw) != len(cw):
        raise ValueError('text and codes have different word counts (%d vs %d)' % (len(tw), len(cw)))
    lines = []
    cur_t, cur_c = [], []
    for t, c in zip(tw, cw):
        cand = ' '.join(cur_t + [t])
        if cur_t and advance_of_line(cand) > max_units:
            lines.append((' '.join(cur_t), ' '.join(cur_c)))
            cur_t, cur_c = [t], [c]
        else:
            cur_t.append(t)
            cur_c.append(c)
    if cur_t:
        lines.append((' '.join(cur_t), ' '.join(cur_c)))
    return lines


def _cut_line(full, total, text, a, b):
    """Glyph placements of clusters [a, b) of a paragraph shaped once, relative to the line start, and the
    line advance up to the breaking space (the space itself excluded, as it hangs at a browser line end)."""
    sel = [g for g in full if a <= g[4] < b]
    nxt = [g for g in full if g[4] >= b]
    p0 = sel[0][1] if sel else 0
    p1 = nxt[0][1] if nxt else total
    if nxt and text[b:b + 1] == ' ':
        sp = [g for g in full if g[4] == b]
        p1 = sp[0][1] if sp else p1
    return [(g[0], g[1] - p0 + g[2], g[3]) for g in sel], p1 - p0


_BIDI_CONTROLS = frozenset('⁦⁧⁨⁩‪‫‬‭‮')
_SHAPERS = {}


def _needs_logical(text: str) -> bool:
    from . import bidi
    if bidi.has_rtl(text):
        return True
    return len(bidi.runs(text, [0] * len(text))) > 1


def _logical_layout(reference_data: bytes, lang, text: str):
    """[(gid, unit pen, dx, dy, unit start)] of the original shaped run by run (textplan.Shaper), in reading
    order, and the total advance."""
    from .textplan import Shaper
    key = (hash(reference_data), len(reference_data), lang)
    sh = _SHAPERS.get(key)
    if sh is None:
        if len(_SHAPERS) > 8:
            _SHAPERS.clear()
        sh = _SHAPERS[key] = Shaper(reference_data, lang=lang)
    out, pen = [], 0
    for u in sh.plan(text).units:
        for gid, dx, dy in u.glyphs:
            out.append((gid, pen, dx, dy, u.start))
        pen += u.advance
    return out, pen


def gate_ft(reference_data: bytes, shield_data: bytes, texts, copy_codes, *, sizes=(14, 18, 32), line_em=40,
            limits=None, lang='vi', max_lines=None, keep_images=False, deadline=None) -> GateResult:
    """Compare original text in the reference font with the codes in the shielded font, line by line.
    `deadline` (time.perf_counter() value): raise LimitExceeded when it passes (fail closed)."""
    ref = FTRenderer(reference_data, lang=lang)
    sh = FTRenderer(shield_data, lang=lang)
    upm = ref.upm
    worst = None
    adv_err = 0
    per_size = {}
    images = []
    lines_total = 0
    for px in sizes:
        acc = []
        for text, codes in zip(texts, copy_codes):
            if not text:
                continue
            logical = _needs_logical(text)
            if logical:
                codes = ''.join(c for c in codes if c not in _BIDI_CONTROLS)
            lines = split_lines(text, codes, lambda s: ref.layout(s)[1], line_em * upm)
            # The reference paragraph is shaped once (contextual substitutions see the whole paragraph, as
            # in a browser line that is not broken there); lines are cut from it by cluster.
            # The shielded codes are measured the same way (paragraph shaped once, cut at the same words), so
            # kerning between a line's last letter and the breaking space counts on both sides (EXPERIMENT-LOG B3).
            if logical:
                # right-to-left or multi-script paragraph: both sides are compared unit by unit in reading order
                # (each unit shaped as the browser shapes its run); the display order is what the Chromium check
                # compares with the original page
                full, total = _logical_layout(reference_data, lang, text)
            else:
                full, total = ref.layout_clusters(text)
            full_b, total_b = sh.layout_clusters(codes)
            off = off_b = 0
            for lt, lc in lines:
                if max_lines and lines_total >= max_lines * len(sizes):
                    break
                if deadline is not None and _time.perf_counter() > deadline:
                    from ..errors import LimitExceeded
                    raise LimitExceeded('fidelity gate exceeded its time budget after %d lines' % lines_total)
                lines_total += 1
                a, b = off, off + len(lt)
                off = b + 1
                pa, wa = _cut_line(full, total, text, a, b)
                a2, b2 = off_b, off_b + len(lc)
                off_b = b2 + 1
                pb, wb = _cut_line(full_b, total_b, codes, a2, b2)
                adv_err = max(adv_err, abs(wa - wb))
                width = int(wa * px / upm) + 12
                height = int(px * 2.2)
                A = ref.render(pa, px, width, height, origin=(4.25, px * 1.5))
                B = sh.render(pb, px, width, height, origin=(4.25, px * 1.5))
                acc.append(diff_stats(A, B))
                if keep_images and len(images) < 6:
                    images.append((A, B))
        if acc:
            agg = DiffStats(max=max(s.max for s in acc), mean=float(np.average([s.mean for s in acc], weights=[max(1, s.pixels) for s in acc])),
                            n16=sum(s.n16 for s in acc), n32=sum(s.n32 for s in acc), n64=sum(s.n64 for s in acc),
                            ssim=min(s.ssim for s in acc), blur_max=max(s.blur_max for s in acc), pixels=sum(s.pixels for s in acc))
            per_size[px] = agg.to_dict()
            worst = agg if worst is None or agg.blur_max > worst.blur_max else worst
    lim = limits_for(limits)
    extra = []
    if adv_err > lim['advance_units']:
        extra.append('line advance differs by %d font units' % adv_err)
    fails = check_sizes(per_size, lim, extra) if worst else ['nothing rendered']
    stats = {'per_size': per_size, 'advance_err_units': adv_err, 'lines': lines_total,
             'worst': worst.to_dict() if worst else None, 'layout_ok': not extra}
    res = GateResult('ft', not fails, stats, fails)
    if keep_images:
        res.detail['images'] = images
    return res


# --- Chromium engine ------------------------------------------------------------------------------------
def _downsample(img, ss):
    a = np.asarray(img)
    if ss <= 1:
        return a
    h, w = a.shape[0] // ss * ss, a.shape[1] // ss * ss
    a = a[:h, :w].astype(np.float32)
    shape = (h // ss, ss, w // ss, ss) + a.shape[2:]
    return np.rint(a.reshape(shape).mean(axis=(1, 3))).astype(np.uint8)


def _complex_text(doc) -> bool:
    """Text of a script whose units are drawn by several original glyphs (joined letters, marks): see
    _render_page on why those pages are compared supersampled."""
    from fontTools import unicodedata as fud
    from .protect import COMPLEX_SCRIPTS
    seen = set()
    for t in doc.texts:
        for c in t:
            if c not in seen:
                seen.add(c)
                if fud.script(c) in COMPLEX_SCRIPTS:
                    return True
    return False


def gate_chromium(reference_html: str, shield_html: str, *, width=900, limits=None, browser=None, ss=1) -> GateResult:
    """ss > 1: screenshots at device scale ss averaged back to 1 x (Chromium snaps glyph origins to a sub-pixel
    grid; see _render_page)."""
    from ..lab.browser import screenshot_pages
    shots, boxes = screenshot_pages([reference_html, shield_html], width=width, browser=browser, as_uint8=True,
                                    scale=float(ss))
    A, B = (_downsample(x, ss) for x in shots)
    st = diff_stats(A, B)
    extra = []
    if A.shape[0] != B.shape[0]:
        extra.append('page height differs: %d vs %d px' % (A.shape[0], B.shape[0]))
    if boxes[0] != boxes[1]:
        extra.append('paragraph boxes differ')
    fails = check(st, limits, extra)
    return GateResult('chromium', not fails, {'worst': st.to_dict(), 'height': [A.shape[0], B.shape[0]],
                                              'boxes_equal': boxes[0] == boxes[1], 'layout_ok': not extra}, fails)


RELEASE_WIDTHS = (720, 320)          # desktop column and phone width (CSS px) for the Chromium release check
RELEASE_OPT_OUT = 'ft-only (explicit opt-out): browser line breaking and rendering were not checked'


def open_browser():
    """A Chromium instance for the release check; FidelityFailure when none can be started (fail closed)."""
    from ..errors import FidelityFailure
    from ..lab.browser import Browser
    try:
        return Browser().__enter__()
    except Exception as exc:
        raise FidelityFailure('Chromium is not available (%s: %s), so the HTML artifact cannot be release-checked; '
                              'install Chromium for playwright, or opt out explicitly with chromium_widths=() (CLI '
                              '--release-gate ft) to accept a FreeType-only check' % (type(exc).__name__, str(exc)[:160]),
                              chromium='unavailable') from None


def served_sfnt(data: bytes) -> bytes:
    """The sfnt a browser decodes from served font bytes (WOFF / WOFF2 decompressed, sfnt unchanged)."""
    if data[:4] in (b'wOF2', b'wOFF'):
        from fontTools.ttLib import TTFont
        f = TTFont(io.BytesIO(data), recalcBBoxes=False, recalcTimestamp=False)
        f.flavor = None
        buf = io.BytesIO()
        f.save(buf)
        return buf.getvalue()
    return data


def _sha256(b: bytes) -> str:
    import hashlib
    return hashlib.sha256(b).hexdigest()


def release_check(doc, copy_codes, *, fmt='woff2', profile='default', sizes=(14, 18, 32), reference=None,
                  chromium_widths=None, browser=None, size_px=18, line_height=1.5, sample_chars=None,
                  max_seconds=None) -> GateResult:
    """Gate exactly what is shipped: the font bytes `doc.font_bytes(fmt)` (the bytes the HTML page embeds,
    decompressed as a browser would) with the codes of this copy.

    * FreeType gate at every size (gate_ft),
    * Chromium (default, `chromium_widths=None` = RELEASE_WIDTHS): line breaking measured in the browser
      (linebreak_check: line starts of every paragraph at LINEBREAK_WIDTHS, 0 px = every break opportunity,
      REMEDIATION-LOG R-001) and, at each of `chromium_widths` CSS px, page height, paragraph boxes and pixels
      against the original page. Without Chromium the check raises FidelityFailure: an HTML artifact is not
      release-checked without a browser (fail closed).
    * `chromium_widths=()` is the explicit opt-out: FreeType plus the static line-break check
      (ProtectedDocument.line_break_risks, REMEDIATION-LOG F-005, fail closed on every reported position);
      the result says so (stats['release_gate']). The static check is a model of UAX #14 and misses contexts
      Chromium treats differently (REMEDIATION-LOG R-001); with Chromium it is reported but does not decide.
    `sample_chars` gates only the first paragraphs up to that many characters (faster; a sample can pass where
    the whole text fails). The result records the SHA-256 of the gated font bytes and codes."""
    chromium_widths = RELEASE_WIDTHS if chromium_widths is None else tuple(chromium_widths)
    from . import html as shtml
    from .builder import strip_hinting
    texts, codes = list(doc.texts), list(copy_codes)
    if sample_chars:
        n, k = 0, 0
        while k < len(texts) and n < sample_chars:
            n += len(texts[k])
            k += 1
        texts, codes = texts[:max(1, k)], codes[:max(1, k)]
    served = doc.font_bytes(fmt)
    remap = doc.options.mode == 'remap'
    if reference is None:
        reference = doc.source.data if remap else strip_hinting(doc.source.data)
    deadline = None if max_seconds is None else _time.perf_counter() + max_seconds
    g = gate_ft(reference, served_sfnt(served), texts, codes, sizes=sizes, limits=profile, deadline=deadline)
    fails = list(g.failures)
    risks = [r for r in _line_break_risks(doc) if r[0] < len(texts)]
    if risks and not chromium_widths:
        from .linebreak import summarise
        fails.append('browser line breaking may differ from the original at %d position(s): %s'
                     % (len(risks), summarise([r[1:] for r in risks], 6)))
    stats = {'ft': g.stats, 'line_break_risks': len(risks), 'font_sha256': _sha256(served), 'font_format': fmt,
             'codes_sha256': _sha256('\n'.join(codes).encode('utf-8')), 'paragraphs_gated': len(texts),
             'paragraphs_total': len(doc.texts), 'profile': profile if isinstance(profile, str) else 'custom',
             'chromium': {}, 'release_gate': 'chromium' if chromium_widths else RELEASE_OPT_OUT}
    lb = None
    if chromium_widths:
        own = browser is None
        br = open_browser() if own else browser
        try:
            lb = linebreak_check(doc, codes, reference=reference if not remap else doc.source.data, browser=br,
                                 size_px=size_px, line_height=line_height, fmt=fmt, deadline=deadline)
            stats['linebreak'] = lb.stats
            fails += lb.failures
            ss = 4 if not remap and _complex_text(doc) else 1
            stats['chromium_supersample'] = ss
            for w in chromium_widths:
                if deadline is not None and _time.perf_counter() > deadline:
                    from ..errors import LimitExceeded
                    raise LimitExceeded('release check exceeded its time budget before Chromium %d px' % w)
                ref_html = shtml.reference_page('ShieldReference', reference if not remap else doc.source.data,
                                                texts, size_px=size_px, width_px=w, line_height=line_height,
                                                lang=doc.options.lang or 'vi')
                sh_html = shtml.page(doc, codes, size_px=size_px, width_px=w, line_height=line_height, fmt=fmt,
                                     lang=doc.options.lang or 'vi')
                c = gate_chromium(ref_html, sh_html, width=w + 32, limits=profile, browser=br, ss=ss)
                stats['chromium'][str(w)] = c.stats
                fails += ['chromium %d px: %s' % (w, f) for f in c.failures]
        finally:
            if own:
                br.__exit__(None, None, None)
    stats['layout_ok'] = g.stats.get('layout_ok', False) and (lb.passed if lb is not None else not risks) and all(
        c.get('layout_ok') for c in stats['chromium'].values())
    stats['worst'] = g.stats.get('worst')
    return GateResult('release' if chromium_widths else 'ft+linebreak', not fails, stats, fails)


def _fmt_px(px):
    return ('%g' % px) if isinstance(px, (int, float)) else str(px)


def passes(result: GateResult, profile) -> bool:
    """Would this gate result pass under another profile (layout must be exact in every profile; for the FT
    engine every rendered size must pass)?"""
    if not result.stats.get('layout_ok') or not result.stats.get('worst'):
        return False
    per = result.stats.get('per_size') or {'worst': result.stats['worst']}
    return all(not check(DiffStats(**st), profile) for st in per.values())


# --- PDF release check -----------------------------------------------------------------------------------
PDF_DPIS = (96, 144, 192)          # 11 pt text = 14.7 / 22 / 29 px per em, the range of the FreeType sizes


def _line_break_risks(doc):
    r = doc.line_break_risks
    return r() if callable(r) else doc.line_break_risk_positions()


def _render_page(page, dpi: int, ss: int = 1) -> np.ndarray:
    """Ink coverage of one PDF page (uint8, white page = 0). diff_stats reads it as the float values it was.

    ss > 1 renders at ss x dpi and averages ss x ss blocks: MuPDF snaps every glyph origin to a sub-pixel grid, so
    a unit drawn as one glyph and the same unit drawn as its original glyphs (base, marks, joined letters of
    Arabic or Indic text) land a fraction of a pixel apart at the check's resolution although their outlines are
    at the same place (probe 2026-12-13: 178 pixels over 64/255 at 192 dpi, 3 when supersampled 4 x; over the
    whole Arabic UDHR 7.6 per 10k ink pixels at 4 x, 0 at 8 x). The page is rendered in horizontal strips of
    STRIP_PX output rows, so memory stays that of a strip at ss x dpi."""
    import pymupdf
    if ss <= 1:
        pm = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        return 255 - np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.stride)[:, :pm.width]
    k = dpi / 72.0
    r = page.rect
    W, H = int(r.width * k), int(r.height * k)                 # output size (pixels at dpi)
    out = np.empty((H, W), np.uint8)
    m = pymupdf.Matrix(k * ss, k * ss)
    for y in range(0, H, STRIP_PX):
        h = min(STRIP_PX, H - y)
        clip = pymupdf.Rect(r.x0, r.y0 + y / k, r.x0 + W / k, r.y0 + (y + h) / k)
        pm = page.get_pixmap(matrix=m, clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
        a = np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.stride)[:, :pm.width]
        a = np.pad(a, ((0, max(0, h * ss - a.shape[0])), (0, max(0, W * ss - a.shape[1]))), constant_values=255)
        a = a[:h * ss, :W * ss].reshape(h, ss, W, ss).mean(axis=(1, 3))
        out[y:y + h] = np.rint(a).astype(np.uint8)
        del pm
    return 255 - out


STRIP_PX = 64


def _render_pdf(data: bytes, dpi: int):
    """Every page at once (kept for callers outside the release check; the check itself streams pages)."""
    import pymupdf
    with pymupdf.open(stream=data, filetype='pdf') as d:
        return [_render_page(p, dpi).astype(np.float32) for p in d]


def _text_layer_leaks(data: bytes, texts, *, tounicode=None, font_words=frozenset()):
    """Original words a PDF reader or a byte scan finds: text extraction (words of >= 3 letters, >= 5 with a
    decoy ToUnicode, whose random letters can form short words by chance), and every stream and object
    decompressed (words whose UTF-8 form has >= 5 bytes, in UTF-8 and UTF-16BE; shorter byte strings occur by
    chance in font programs). `font_words`: words of the base font's own name table (copyright, URLs), which
    the embedded font program keeps (KNOWN-LIMITATIONS: the base font is identifiable) and which say nothing
    about the document; they are not counted in the byte scan."""
    import re
    import unicodedata
    import pymupdf
    nfc = lambda s: unicodedata.normalize('NFC', s).lower()
    words = {w for t in texts for w in re.findall(r'\w{3,}', nfc(t)) if not w.isdigit()}
    min_extract = 5 if tounicode == 'decoy' else 3
    leaks = {}
    with pymupdf.open(stream=data, filetype='pdf') as d:
        got = set(re.findall(r'\w{3,}', nfc(' '.join(p.get_text() for p in d))))
        hit = sorted(w for w in words & got if len(w) >= min_extract)
        if hit:
            leaks['text_extraction'] = hit[:10]
        blobs = [data]
        for x in range(1, d.xref_length()):
            try:
                blobs.append(d.xref_object(x, compressed=False).encode('latin-1', 'replace'))
                if d.xref_is_stream(x):
                    blobs.append(d.xref_stream(x) or b'')
            except Exception:
                continue
    # a word inside a name-table word is not a leak either ('right' in the 'Copyright' notice; found by the
    # multilingual bench, 2026-12-13)
    long_words = [w for w in words if len(w.encode('utf-8')) >= 5 and w not in font_words
                  and not any(w in fw for fw in font_words)]
    raw = sorted(w for w in long_words if any(w.encode('utf-8') in b or w.encode('utf-16-be') in b for b in blobs))
    if raw:
        leaks['raw_bytes'] = raw[:10]
    if tounicode is None and b'/ToUnicode' in data:
        leaks['tounicode'] = True
    return leaks


def pdf_check(doc, pdf, *, reference: bytes, options=None, layout_bits=None, profile='default', dpis=PDF_DPIS,
              deadline=None) -> GateResult:
    """Release check of a written PDF (the PdfResult `pdf` of write_pdf for `doc`), independent of the HTML
    artifact: browser line breaking does not apply, the PDF's lines are fixed by the writer.

    * Reference layout: the document text shaped with the original font `reference` and laid out by the same
      writer (same page, size, line breaking, Trace word shifts) - the original glyphs where the protected
      glyphs should be. The shaping must reproduce the document's units (kinds and advances), otherwise the
      reference font or text is not the document's.
    * Rendering: both PDFs rendered by MuPDF at `dpis`; every page at every resolution must pass the profile
      limits (same criteria as the FreeType gate); same number of pages.
    * Text layer: no original word in text extraction or in any decompressed object, no ToUnicode map unless
      the options ask for a decoy one.
    The result records the SHA-256 of the PDF bytes."""
    from dataclasses import replace
    from .pdf import PdfLayoutOptions, write_pdf
    from .textplan import Paragraph, Shaper
    o = options or PdfLayoutOptions()
    fails, stats = [], {'pdf_sha256': _sha256(pdf.data), 'pages': pdf.pages, 'dpis': list(dpis),
                        'profile': profile if isinstance(profile, str) else 'custom', 'renderer': 'MuPDF'}
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        from ..errors import FidelityFailure
        raise FidelityFailure('the PDF release check needs PyMuPDF (pip package pymupdf)') from None
    lang = getattr(doc.options, 'lang', 'vi') or 'vi'
    sh = Shaper(reference, lang=lang)
    plans = [sh.plan(t) if t else Paragraph(text='', units=[]) for t in doc.texts]
    mismatch, ref_paras, absent = [], [], 0
    for pi, (units, plan) in enumerate(zip(doc.paragraphs, plans)):
        mine = [(u[0], u[3]) if isinstance(u, (list, tuple)) else (u.kind, u.advance) for u in units]
        row = []
        for (dk, da), pu in zip(mine, plan.units):
            # --missing notdef draws the .notdef glyph as an ink unit; the reference draws the font's .notdef
            if da != pu.advance or not (dk == pu.kind or (dk == 'ink' and pu.kind == 'missing')):
                mismatch.append(pi)
                break
            absent += dk == 'missing'
            row.append((dk, pu.text, -1, pu.advance, pu.level))
        if len(mine) != len(plan.units):
            mismatch.append(pi)
        ref_paras.append(row)
    if mismatch or len(plans) != len(doc.paragraphs):
        fails.append('the reference font does not reproduce the document layout (paragraphs %s): wrong font '
                     'or text' % sorted(set(mismatch))[:5])
        return GateResult('pdf', False, stats, fails)
    if absent:
        fails.append('%d unit(s) the font cannot draw are absent from the PDF (--missing keep has no PDF form)'
                     % absent)

    from types import SimpleNamespace
    # same paragraph directions and break opportunities as the document (multilingual layout in the writer)
    _Ref = SimpleNamespace(paragraphs=ref_paras, bases=list(getattr(doc, 'bases', None) or []),
                           break_before=getattr(doc, 'break_before', None))
    from fontTools.ttLib import TTFont
    f = TTFont(io.BytesIO(reference), lazy=True)
    sp = (f.getBestCmap() or {}).get(0x20)
    space_adv = f['hmtx'][sp][0] if sp else f['head'].unitsPerEm // 4
    # a CID-keyed CFF font (CJK OpenType fonts) is addressed by CID, not glyph index, in the PDF (Identity-H)
    cid_of = None
    if 'CFF ' in f and hasattr(f['CFF '].cff.topDictIndex[0], 'ROS'):
        cid_of = [int(n[3:]) if n.startswith('cid') and n[3:].isdigit() else i for i, n in enumerate(f.getGlyphOrder())]

    def _runs(pi, ui):
        gl = plans[pi].units[ui].glyphs
        return gl if cid_of is None else tuple((cid_of[g], dx, dy) for g, dx, dy in gl)
    ref = write_pdf(_Ref, None, font_bytes=reference, options=replace(o, tounicode=None), layout_bits=layout_bits,
                    glyph_runs=_runs, space_advance=space_adv)
    if ref.pages != pdf.pages:
        fails.append('page count %d differs from the reference layout (%d)' % (pdf.pages, ref.pages))
    per = {}
    # units drawn by several original glyphs: compare supersampled renders (see _render_page)
    ss = 8 if any(len(u.glyphs) > 1 for p in plans for u in p.units if u.kind == 'ink') else 1
    stats['supersample'] = ss
    import pymupdf as _pm
    # one page pair in memory at a time (all pages of both PDFs at 192 dpi were ~1 GB for 30 pages)
    with _pm.open(stream=ref.data, filetype='pdf') as dref, _pm.open(stream=pdf.data, filetype='pdf') as dpdf:
        for dpi in dpis:
            if deadline is not None and _time.perf_counter() > deadline:
                from ..errors import LimitExceeded
                raise LimitExceeded('PDF check exceeded its time budget before %d dpi' % dpi)
            for k in range(min(dref.page_count, dpdf.page_count)):
                per['p%d@%ddpi' % (k + 1, dpi)] = diff_stats(_render_page(dref[k], dpi, ss), _render_page(dpdf[k], dpi, ss))
    stats['per_render'] = {k: v.to_dict() for k, v in per.items()}
    stats['worst'] = max((v.to_dict() for v in per.values()), key=lambda s: s['blur_max'], default=None)
    fails = check_sizes(per, profile) + fails
    names = ' '.join(str(n.toUnicode()) for n in f['name'].names if n.platformID in (0, 3))
    import re as _re
    import unicodedata as _ud
    font_words = frozenset(_re.findall(r'\w{3,}', _ud.normalize('NFC', names).lower()))
    leaks = _text_layer_leaks(pdf.data, doc.texts, tounicode=o.tounicode, font_words=font_words)
    stats['text_layer'] = leaks or 'none found'
    if leaks:
        fails.append('text layer: original text recoverable from the PDF (%s)' % leaks)
    stats['layout_ok'] = not fails
    return GateResult('pdf', not fails, stats, fails)


# --- Chromium line-break comparison (REMEDIATION-LOG R-001) ------------------------------------------------
LINEBREAK_WIDTHS = (0, 320, 480, 720)   # CSS px; at 0 px every break opportunity is taken, so the line starts are
                                        # the complete set of opportunities; the others are realistic columns
_MARKS = frozenset('⁠​') | frozenset('⁦⁧⁨⁩‪‫‬‭‮')
# controls the encoder inserts: WJ / ZWSP at boundaries (linebreak.boundary_mark, measured breaks) and the bidi
# isolates / overrides of right-to-left text (core/bidi.py)


def measure_breaks(font_data: bytes, texts, *, lang='vi', browser=None, size_px=18) -> list:
    """Break opportunities of the original texts in Chromium: the reference page laid out at 0 px takes every
    opportunity, so its line starts are the complete set (character offsets per paragraph)."""
    from . import html as shtml
    texts = list(texts)
    page = shtml.reference_page('ShieldReference', font_data, texts, size_px=size_px, width_px=720, lang=lang)
    own = browser is None
    br = open_browser() if own else browser
    try:
        pg = br.page(width=800, height=600)
        try:
            pg.set_content(page, wait_until='load')
            pg.evaluate('document.fonts.ready.then(() => true)')
            starts = pg.evaluate(_LINE_STARTS_JS, [[0], size_px * 1.5 / 2])
        finally:
            pg.close()
    finally:
        if own:
            br.__exit__(None, None, None)
    return [frozenset(s) for s in starts[0]]

_LINE_STARTS_JS = r"""([widths, gap]) => {
  const doc = document.querySelector('.doc');
  const res = [];
  for (const w of widths) {
    doc.style.width = w + 'px';
    void doc.offsetHeight;
    const per = [];
    for (const p of doc.children) {
      const starts = [];
      const r = document.createRange();
      const walker = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
      let node, ci = 0, line = null;
      while ((node = walker.nextNode())) {
        const s = node.data;
        for (let k = 0; k < s.length; ) {
          const n = s.codePointAt(k) > 0xffff ? 2 : 1;
          r.setStart(node, k); r.setEnd(node, k + n);
          const rs = r.getClientRects();
          if (rs.length) {
            const t = rs[0].top;
            if (line === null) line = t;
            else if (t > line + gap) { starts.push(ci); line = t; }
          }
          ci += 1; k += n;
        }
      }
      per.push(starts);
    }
    res.push(per);
  }
  return res;
}"""


def _paragraph_coding(doc, pi):
    """(text, coded mask) of paragraph `pi` (ProtectedDocument or trace TracedDocument)."""
    units = doc.paragraphs[pi]
    if hasattr(doc, 'coded_mask'):
        return ''.join(u.text for u in units), doc.coded_mask(pi)
    return ''.join(u[1] for u in units), [u[0] in ('ink', 'missing') for u in units for _c in u[1]]


def _unit_starts(doc, pi):
    """Start offsets of the coded units of paragraph pi (glyph modes: one or more codes per unit)."""
    out, off = [], 0
    for u in doc.paragraphs[pi]:
        kind, t = (u[0], u[1]) if isinstance(u, (list, tuple)) else (u.kind, u.text)
        if kind in ('ink', 'missing'):
            out.append(off)
        off += len(t)
    return out


def _align(text, mask, codes, code_chars, unit_starts=None):
    """Original character index of each code point of a protected string: an int, None for an inserted
    control, i + 0.5 for the 2nd.. code of a coded run that starts at i and has more codes than characters
    (glyph modes); None when the strings do not align."""
    out, i, j, n, m = [], 0, 0, len(text), len(codes)
    while i < n:
        if not mask[i]:
            while j < m and codes[j] != text[i] and codes[j] in _MARKS:
                out.append(None)
                j += 1
            if j >= m or codes[j] != text[i]:
                return None
            out.append(i)
            i += 1
            j += 1
            continue
        i2 = i
        while i2 < n and mask[i2]:
            i2 += 1
        while j < m and codes[j] in _MARKS and codes[j] not in code_chars:
            out.append(None)
            j += 1
        j2 = j
        seq = []                    # per code point of the run: True = a code, False = an inserted control
        while j2 < m and (codes[j2] in code_chars or codes[j2] in _MARKS):
            seq.append(codes[j2] in code_chars)
            j2 += 1
        while seq and not seq[-1]:  # trailing controls belong to what follows
            seq.pop()
            j2 -= 1
        c = sum(seq)
        if c == 0:
            return None
        units_here = [s for s in unit_starts if i <= s < i2] if unit_starts is not None else None
        if units_here is not None and c == len(units_here) and c != i2 - i:
            k = iter(units_here)                 # one code per unit of several characters (Thai, Indic ...)
            out += [next(k) if f else None for f in seq]
        elif c == i2 - i:
            k = iter(range(i, i2))
            out += [next(k) if f else None for f in seq]
        else:
            first = True
            for f in seq:
                out.append((i if first else i + 0.5) if f else None)
                first = first and not f
        i, j = i2, j2
    while j < m and codes[j] in _MARKS:
        out.append(None)
        j += 1
    return out if j == m else None


def _mapped_starts(starts, idx):
    out = []
    for s in starts:
        k = s
        while k < len(idx) and idx[k] is None:
            k += 1
        out.append(idx[k] if k < len(idx) else len(idx))
    return out


def _at(text, s):
    s = int(s)
    return '%r|%r' % (text[max(0, s - 10):s], text[s:s + 10])


def linebreak_check(doc, copy_codes, *, reference=None, browser=None, widths=LINEBREAK_WIDTHS, size_px=18,
                    line_height=1.5, fmt='woff2', deadline=None) -> GateResult:
    """Line breaking measured in Chromium, the ground truth (REMEDIATION-LOG R-001): the original page (original
    font, real text) and the protected page (served font, codes) are laid out at each width, and the line
    starts of every paragraph are compared in original character positions. At 0 px every break opportunity
    is taken, so equal line starts there mean equal break opportunities. Any difference fails."""
    from . import html as shtml
    from .builder import strip_hinting
    t0 = _time.perf_counter()
    codes = list(copy_codes)
    texts = list(doc.texts[:len(codes)])
    if reference is None:
        reference = doc.source.data if doc.options.mode == 'remap' else strip_hinting(doc.source.data)
    code_chars = frozenset(chr(c) for cs in doc.codes.values() for c in cs)
    maps, fails = [], []
    for pi, cs in enumerate(codes):
        text, mask = _paragraph_coding(doc, pi)
        starts_u = _unit_starts(doc, pi) if doc.options.mode != 'remap' else None
        idx = _align(text, mask, cs, code_chars, starts_u) if text == texts[pi] else None
        if idx is None:
            fails.append('paragraph %d: the protected text does not align with the original' % pi)
        maps.append(idx)
    stats = {'widths': list(widths), 'paragraphs': len(codes), 'differing': {}, 'examples': []}
    if fails:
        return GateResult('linebreak', False, stats, fails)
    lang = getattr(doc.options, 'lang', None) or 'vi'
    pages = [shtml.reference_page('ShieldReference', reference, texts, size_px=size_px, width_px=720,
                                  line_height=line_height, lang=lang),
             shtml.page(doc, codes, size_px=size_px, width_px=720, line_height=line_height, fmt=fmt, lang=lang)]
    own = browser is None
    br = open_browser() if own else browser
    starts = []
    try:
        for h in pages:
            if deadline is not None and _time.perf_counter() > deadline:
                from ..errors import LimitExceeded
                raise LimitExceeded('release check exceeded its time budget in the line-break check')
            pg = br.page(width=max(widths) + 64, height=600)
            try:
                pg.set_content(h, wait_until='load')
                pg.evaluate('document.fonts.ready.then(() => true)')
                starts.append(pg.evaluate(_LINE_STARTS_JS, [list(widths), size_px * line_height / 2]))
            finally:
                pg.close()
        stats['chromium'] = br.version
    finally:
        if own:
            br.__exit__(None, None, None)
    for wi, w in enumerate(widths):
        bad = []
        for pi in range(len(codes)):
            a, b = starts[0][wi][pi], _mapped_starts(starts[1][wi][pi], maps[pi])
            if a != b:
                lost, added = sorted(set(a) - set(b)), sorted(set(b) - set(a))
                bad.append(pi)
                if len(stats['examples']) < 20:
                    stats['examples'].append({'width': w, 'paragraph': pi, 'lost': [_at(texts[pi], s) for s in lost[:3]],
                                              'added': [_at(texts[pi], s) for s in added[:3]]})
                if len(bad) <= 3:
                    fails.append('Chromium line breaking at %d px differs from the original in paragraph %d: %s%s'
                                 % (w, pi, ('break lost at %s ' % ', '.join(_at(texts[pi], s) for s in lost[:2]))
                                    if lost else '', ('break added at %s' % ', '.join(_at(texts[pi], s) for s in added[:2]))
                                    if added else ''))
        stats['differing'][str(w)] = len(bad)
        if len(bad) > 3:
            fails.append('Chromium line breaking at %d px differs in %d paragraph(s) in all' % (w, len(bad)))
    stats['seconds'] = round(_time.perf_counter() - t0, 3)
    return GateResult('linebreak', not fails, stats, fails)


# --- partial protection: the real page (REMEDIATION-LOG R-002) ----------------------------------------------
REWRITE_VIEWPORTS = (1280, 390)          # CSS px: desktop and phone viewports for the page comparison

# computed-style values the protected text reproduces; anything else in a protected element is refused
# (UnsupportedStyle) before pixels are compared. font-weight / font-style are checked against the face given.
_STYLE_OK = {
    'fontStretch': ('100%', 'normal'), 'letterSpacing': ('normal', '0px'), 'textTransform': ('none',),
    'wordBreak': ('normal', 'keep-all', 'break-word'), 'hyphens': ('manual', 'none'),
    'fontVariantCaps': ('normal',), 'fontVariantNumeric': ('normal',), 'fontVariantPosition': ('normal',),
    'fontVariantEastAsian': ('normal',), 'fontFeatureSettings': ('normal',), 'fontVariationSettings': ('normal',),
}
_CSS_NAME = {'fontWeight': 'font-weight', 'fontStyle': 'font-style', 'fontStretch': 'font-stretch',
             'letterSpacing': 'letter-spacing', 'textTransform': 'text-transform', 'wordBreak': 'word-break',
             'hyphens': 'hyphens', 'fontVariantCaps': 'font-variant-caps', 'fontVariantNumeric': 'font-variant-numeric',
             'fontVariantPosition': 'font-variant-position', 'fontVariantEastAsian': 'font-variant-east-asian',
             'fontFeatureSettings': 'font-feature-settings', 'fontVariationSettings': 'font-variation-settings'}

_ELEMENTS_JS = r"""(props) => {
  const els = Array.from(document.querySelectorAll('[data-shield]'));
  const desc = (root, e) => {
    const parts = [];
    for (let n = e; n && n !== root; n = n.parentElement) parts.unshift(n.tagName.toLowerCase());
    return parts;
  };
  return els.map((el, i) => {
    const b = el.getBoundingClientRect();
    const cs0 = getComputedStyle(el);
    const fs = parseFloat(cs0.fontSize) || 16;
    const tops = [];
    const styles = [];
    const seen = new Set();
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const r = document.createRange();
    let node;
    while ((node = walker.nextNode())) {
      if (!node.data.trim()) continue;
      const host = node.parentElement;
      if (host.closest('style,script,template,noscript')) continue;
      r.selectNodeContents(node);
      for (const q of r.getClientRects()) if (q.width > 0 && q.height > 0) tops.push(q.top);
      const owner = host;
      if (seen.has(owner)) continue;
      seen.add(owner);
      const cs = getComputedStyle(owner);
      const v = {};
      for (const p of props) v[p] = cs[p];
      styles.push({path: desc(el, owner), style: v});
    }
    tops.sort((x, y) => x - y);
    let lines = 0, last = null;
    for (const t of tops) { if (last === null || t > last + 0.4 * fs) { lines += 1; last = t; } }
    return {tag: el.tagName.toLowerCase(), box: [b.x + scrollX, b.y + scrollY, b.width, b.height],
            lines: lines, styles: styles};
  });
}"""


def _face(data: bytes):
    """(weight class, italic) of the font the publisher gave Shield."""
    from fontTools.ttLib import TTFont
    f = TTFont(io.BytesIO(data), lazy=True)
    os2 = f['OS/2'] if 'OS/2' in f else None
    weight = int(getattr(os2, 'usWeightClass', 400) or 400)
    italic = bool(os2 is not None and os2.fsSelection & 1) or bool(f['head'].macStyle & 2)
    return weight, italic


def _inject(page_html: str, css: str) -> str:
    import re
    m = re.search(r'</head\s*>', page_html, re.I)
    tag = '<style>%s</style>' % css
    return page_html[:m.start()] + tag + page_html[m.start():] if m else tag + page_html


def unsupported_styles(styles, weight, italic):
    """[(element path, css property, value)] of the computed styles Shield cannot reproduce."""
    out = []
    for el in styles:
        st = el['style']
        try:
            w = int(float(st.get('fontWeight', '400')))
        except ValueError:
            w = 400
        if (w >= 600) != (weight >= 600):
            out.append((el['path'], 'font-weight', st.get('fontWeight')))
        if st.get('fontStyle', 'normal').startswith(('italic', 'oblique')) != italic:
            out.append((el['path'], 'font-style', st.get('fontStyle')))
        for p, ok in _STYLE_OK.items():
            if p in st and st[p] not in ok:
                out.append((el['path'], _CSS_NAME[p], st[p]))
    return out


def rewrite_check(doc, original_html: str, rewritten_html: str, *, viewports=REWRITE_VIEWPORTS, profile='default',
                  browser=None, deadline=None) -> GateResult:
    """Partial protection (html.rewrite): render the publisher's page and the rewritten page in Chromium and
    compare every [data-shield] element - box, number of lines, pixels - at each viewport width (REMEDIATION-LOG
    R-002). Before that, the computed style of every element that holds protected text is read from the
    original page; a style the protected text cannot reproduce (another weight or style than the face given,
    letter-spacing, text-transform, word-break: break-all, hyphens: auto, font-variant / feature settings)
    raises UnsupportedStyle naming the element and the property.

    Both pages are rendered with scripts disabled and without network access; inside [data-shield] elements the
    font Shield was given stands for the publisher's font (it is the premise of partial protection), outside
    them the page renders with whatever it can load offline - identically in both pages."""
    import base64
    from ..errors import FidelityFailure, LimitExceeded, UnsupportedStyle
    t0 = _time.perf_counter()
    weight, italic = _face(doc.source.data)
    cls = 'sh' + doc.doc_id[:10]
    css = ("@font-face{font-family:'ShieldPageRef';src:url(data:font/ttf;base64,%s) format('truetype');"
           "font-weight:%d;font-style:%s;font-display:block}"
           "[data-shield],[data-shield] *:not(.%s){font-family:'ShieldPageRef' !important}"
           % (base64.b64encode(doc.source.data).decode('ascii'), weight, 'italic' if italic else 'normal', cls))
    pages = [_inject(original_html, css), _inject(rewritten_html, css)]
    props = ['fontWeight', 'fontStyle'] + list(_STYLE_OK)
    own = browser is None
    br = open_browser() if own else browser
    fails, stats = [], {'viewports': list(viewports), 'elements': None, 'per_viewport': {}}
    try:
        for vw in viewports:
            if deadline is not None and _time.perf_counter() > deadline:
                raise LimitExceeded('page comparison exceeded its time budget at %d px' % vw)
            res = []
            for k, h in enumerate(pages):
                ctx = br.browser.new_context(viewport={'width': vw, 'height': 900}, device_scale_factor=1,
                                             java_script_enabled=False)
                try:
                    ctx.route('**/*', lambda route: route.abort())
                    pg = ctx.new_page()
                    pg.set_content(h, wait_until='load')
                    pg.evaluate('document.fonts.ready.then(() => true)')
                    pg.wait_for_timeout(100)
                    info = pg.evaluate(_ELEMENTS_JS, props)
                    height = pg.evaluate('document.documentElement.scrollHeight')
                    from ..lab.browser import capture_full_page
                    img = capture_full_page(pg)          # uint8, tiled for tall pages
                finally:
                    ctx.close()
                res.append((info, height, img))
            (ia, ha, A), (ib, hb_, B) = res
            stats['elements'] = len(ia)
            for e_i, e in enumerate(ia):
                for s in e['styles']:
                    s['path'] = ['%s[data-shield] #%d' % (e['tag'], e_i)] + s['path']
            bad = unsupported_styles([s for e in ia for s in e['styles']], weight, italic)
            if bad:
                path, prop, val = bad[0]
                raise UnsupportedStyle('protected element %s has %s: %s, which the protected text cannot reproduce '
                                       '(one face, no case mapping, letter spacing or hyphenation); remove data-shield '
                                       'from it or remove the style%s'
                                       % (' > '.join(path), prop, val, ' (%d more)' % (len(bad) - 1) if len(bad) > 1 else ''),
                                       element=' > '.join(path), property=prop, value=val, viewport=vw,
                                       refused=[{'element': ' > '.join(p), 'property': q, 'value': v} for p, q, v in bad[:20]])
            pv = {'height': [ha, hb_], 'differing_elements': 0}
            if len(ia) != len(ib):
                fails.append('%d px: %d protected elements in the original, %d in the protected page' % (vw, len(ia), len(ib)))
            if ha != hb_:
                fails.append('%d px: page height differs: %d vs %d px' % (vw, ha, hb_))
            worst = None
            for e_i, (ea, eb) in enumerate(zip(ia, ib)):
                why = []
                if any(abs(x - y) > 0.5 for x, y in zip(ea['box'], eb['box'])):
                    why.append('box %s vs %s' % ([round(v) for v in ea['box']], [round(v) for v in eb['box']]))
                if ea['lines'] != eb['lines']:
                    why.append('%d vs %d lines' % (ea['lines'], eb['lines']))
                x, y, w, h = [int(round(v)) for v in ea['box']]
                ca = A[max(0, y):y + max(1, h), max(0, x):x + max(1, w)]
                cb = B[max(0, y):y + max(1, h), max(0, x):x + max(1, w)]
                if ca.size and ca.shape == cb.shape:
                    st = diff_stats(ca, cb)
                    worst = st if worst is None or st.blur_max > worst.blur_max else worst
                    why += check(st, profile)
                elif not why:
                    why.append('element not rendered comparably')
                if why:
                    pv['differing_elements'] += 1
                    if pv['differing_elements'] <= 3:
                        fails.append('%d px: protected element #%d (%s) differs from the original: %s'
                                     % (vw, e_i, ea['tag'], '; '.join(why)))
            if pv['differing_elements'] > 3:
                fails.append('%d px: %d protected elements differ in all' % (vw, pv['differing_elements']))
            pv['worst'] = worst.to_dict() if worst is not None else None
            stats['per_viewport'][str(vw)] = pv
        stats['chromium'] = br.version
    except (UnsupportedStyle, LimitExceeded, FidelityFailure):
        raise
    finally:
        if own:
            br.__exit__(None, None, None)
    stats['seconds'] = round(_time.perf_counter() - t0, 3)
    return GateResult('page', not fails, stats, fails)
