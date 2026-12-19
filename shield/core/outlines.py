"""Glyph outlines in their native curve type, composition of unit appearances, and glyph construction.

TrueType sources stay quadratic and CFF sources stay cubic: no cu2qu/qu2cu conversion of unmodified
outlines (Phase I E1 showed conversion + rounding seams). Composite glyphs are flattened (their component
glyphs would otherwise expose letter shapes inside the shielded font).
"""
from __future__ import annotations

import math

import pathops
from fontTools.pens.basePen import BasePen
from fontTools.pens.boundsPen import ControlBoundsPen
from fontTools.pens.recordingPen import DecomposingRecordingPen, RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.pens.cu2quPen import Cu2QuPen
from shapely.geometry import Polygon
from shapely.ops import unary_union


def _fix_implied(ops):
    """TrueType contours with no on-curve point arrive as qCurveTo(..., None) without moveTo: give them an
    explicit start at the implied on-curve point (same handling as font_profiler._ops)."""
    out = []
    for op, pts in ops:
        if op == 'qCurveTo' and pts and pts[-1] is None:
            off = [p for p in pts[:-1] if p is not None]
            if not off:
                continue
            start = ((off[-1][0] + off[0][0]) / 2, (off[-1][1] + off[0][1]) / 2)
            out.append(('moveTo', (start,)))
            out.append(('qCurveTo', tuple(off) + (start,)))
            out.append(('closePath', ()))
            continue
        out.append((op, pts))
    return out


class GlyphLibrary:
    """Decomposed drawing ops per source glyph id, cached."""

    def __init__(self, font):
        self.font = font
        self.order = font.getGlyphOrder()
        self.gs = font.getGlyphSet()
        self.is_cff = 'CFF ' in font
        self._ops = {}

    def name(self, gid: int) -> str:
        return self.order[gid]

    def ops(self, gid: int):
        got = self._ops.get(gid)
        if got is None:
            pen = DecomposingRecordingPen(self.gs)
            self.gs[self.order[gid]].draw(pen)
            got = _fix_implied(pen.value)
            self._ops[gid] = got
        return got

    def appearance_ops(self, glyphs):
        """Drawing ops of a unit appearance ((gid, dx, dy), ...), translated into the unit frame."""
        rec = RecordingPen()
        for gid, dx, dy in glyphs:
            pen = TransformPen(rec, (1, 0, 0, 1, dx, dy)) if (dx or dy) else rec
            for op, pts in self.ops(gid):
                getattr(pen, op)(*pts)
        return rec.value


def jitter_ops(ops, rng, amp: int):
    """Every point (on- and off-curve) moved by an integer offset in [-amp, amp] on each axis, from `rng`
    (a keyed DRBG): the served outlines are no longer bit-identical to the public font's, so an exact outline
    hash no longer finds the letter (red team R2, 2026-12-13). Nearest-outline matching still can; this raises
    the cost of that attack, it does not stop it. amp <= 0 returns the ops unchanged."""
    if amp <= 0:
        return list(ops)
    out = []
    for op, pts in ops:
        if not pts or op not in ('qCurveTo', 'curveTo') or len(pts) < 2:
            out.append((op, pts))
            continue
        # off-curve control points only (every point but the segment's last): on-curve points (stems, extrema)
        # stay, which kept moving them from failing the FreeType/MuPDF gates at 14-32 px (probe 2026-12-13)
        last = len(pts) - 1
        out.append((op, tuple(p if (p is None or i == last) else
                              (p[0] + rng.randint(-amp, amp), p[1] + rng.randint(-amp, amp))
                              for i, p in enumerate(pts))))
    return out


def noise_units(noise_em: float, upm: int) -> int:
    """Jitter amplitude in font units for `noise_em` (0 = off); at least one unit when enabled."""
    if not noise_em or noise_em <= 0:
        return 0
    return max(1, int(noise_em * upm))


def replay(ops, pen):
    for op, pts in ops:
        getattr(pen, op)(*pts)


def translate_ops(ops, dx, dy=0):
    if not dx and not dy:
        return list(ops)
    out = []
    for op, pts in ops:
        out.append((op, tuple((p[0] + dx, p[1] + dy) if p is not None else None for p in pts)))
    return out


def bounds(ops):
    pen = ControlBoundsPen(None)
    replay(ops, pen)
    return pen.bounds   # None if empty


def to_path(ops) -> pathops.Path:
    p = pathops.Path()
    replay(ops, p.getPen())
    return p


def path_ops(path: pathops.Path):
    rec = RecordingPen()
    path.draw(rec)
    return rec.value


def has_cubic(ops) -> bool:
    return any(op == 'curveTo' for op, _ in ops)


def round_ops(ops):
    """Integer coordinates; empty contours (a closePath/endPath with nothing drawn since the previous
    contour end, which some fonts contain) are dropped because glyph pens reject them."""
    out = []
    drawn = False
    for op, pts in ops:
        if op in ('closePath', 'endPath'):
            if drawn:
                out.append((op, ()))
            drawn = False
            continue
        drawn = True
        out.append((op, tuple((round(p[0]), round(p[1])) if p is not None else None for p in pts)))
    return out


def tt_glyph(ops):
    """glyf Glyph from drawing ops (quadratic kept, any cubic converted with 0.5-unit tolerance)."""
    pen = TTGlyphPen(None)
    target = Cu2QuPen(pen, 0.5, reverse_direction=False) if has_cubic(ops) else pen
    replay(round_ops(ops), target)
    return pen.glyph()


def cff_charstring(ops, width: int):
    pen = T2CharStringPen(width, None)
    replay(ops, pen)
    return pen.getCharString()


class _Flatten(BasePen):
    def __init__(self, steps=12):
        super().__init__(None)
        self.steps = steps
        self.rings = []
        self.cur = []

    def _moveTo(self, p):
        self.cur = [p]

    def _lineTo(self, p):
        self.cur.append(p)

    def _curveToOne(self, a, b, c):
        p0 = self.cur[-1]
        for i in range(1, self.steps + 1):
            t = i / self.steps
            mt = 1 - t
            self.cur.append((mt ** 3 * p0[0] + 3 * mt * mt * t * a[0] + 3 * mt * t * t * b[0] + t ** 3 * c[0],
                             mt ** 3 * p0[1] + 3 * mt * mt * t * a[1] + 3 * mt * t * t * b[1] + t ** 3 * c[1]))

    def _qCurveToOne(self, a, c):
        p0 = self.cur[-1]
        for i in range(1, self.steps + 1):
            t = i / self.steps
            mt = 1 - t
            self.cur.append((mt * mt * p0[0] + 2 * mt * t * a[0] + t * t * c[0],
                             mt * mt * p0[1] + 2 * mt * t * a[1] + t * t * c[1]))

    def _closePath(self):
        if len(self.cur) > 2:
            self.rings.append(self.cur)
        self.cur = []

    _endPath = _closePath


def rings(ops, steps=12):
    pen = _Flatten(steps)
    replay(ops, pen)
    return pen.rings


def signed_area(ring) -> float:
    a = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        a += x0 * y1 - x1 * y0
    return a / 2


def nonzero_geometry(ops, steps=12):
    """Shapely geometry of the filled outline under the nonzero rule (union of positive-wound regions).

    Contours are paired into islands by containment; orientation conventions differ (TrueType clockwise,
    CFF counter-clockwise), so we use pathops to normalise winding first."""
    path = to_path(ops)
    try:
        path.simplify(fix_winding=True)
    except Exception:
        pass
    rs = rings(path_ops(path), steps)
    if not rs:
        return Polygon()
    polys = []
    for r in rs:
        try:
            p = Polygon(r).buffer(0)
        except Exception:
            continue
        if not p.is_empty:
            polys.append((signed_area(r), p))
    if not polys:
        return Polygon()
    # after fix_winding, outer contours share one sign and holes the other
    outer_sign = 1 if max(polys, key=lambda t: abs(t[0]))[0] > 0 else -1
    geom = unary_union([p for a, p in polys if a * outer_sign > 0])
    holes = [p for a, p in polys if a * outer_sign < 0]
    if holes:
        geom = geom.difference(unary_union(holes))
    return geom


def islands(path: pathops.Path):
    """Split a simplified path into islands (an outer contour plus the holes it contains), as Paths.

    Returns list of (pathops.Path, area). Uses pathops contour iteration and point-in-polygon tests on the
    flattened rings."""
    p = pathops.Path(path)
    try:
        p.simplify(fix_winding=True)
    except Exception:
        return [(p, abs(p.area))]
    contours = list(p.contours)
    if len(contours) <= 1:
        return [(p, abs(p.area))]
    info = []
    for c in contours:
        rs = rings(path_ops(c))
        ring = rs[0] if rs else []
        info.append((c, ring, signed_area(ring) if ring else 0.0))
    if not info:
        return []
    outer_sign = 1 if max(info, key=lambda t: abs(t[2]))[2] > 0 else -1
    outers = [t for t in info if t[2] * outer_sign > 0]
    holes = [t for t in info if t[2] * outer_sign < 0]
    groups = [[o] for o in outers]
    opolys = [Polygon(o[1]).buffer(0) if len(o[1]) > 2 else Polygon() for o in outers]
    for h in holes:
        if len(h[1]) < 3:
            continue
        hp = Polygon(h[1]).buffer(0)
        rep = hp.representative_point() if not hp.is_empty else None
        best = None
        for k, op in enumerate(opolys):
            if rep is not None and op.contains(rep):
                if best is None or op.area < opolys[best].area:
                    best = k
        if best is not None:
            groups[best].append(h)
    out = []
    for g in groups:
        q = pathops.Path()
        pen = q.getPen()
        for c, _r, _a in g:
            c.draw(pen)
        out.append((q, abs(q.area)))
    return out


def fill_geometry_of_path(path: pathops.Path, steps=12):
    return nonzero_geometry(path_ops(path), steps)


def ink_bounds_close(a, b, tol=1e-6):
    if a is None or b is None:
        return a is b
    return all(math.isclose(x, y, abs_tol=tol) for x, y in zip(a, b))
