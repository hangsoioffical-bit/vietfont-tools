"""Glyph variants carrying one Trace bit per unit occurrence.

Variant v of a symbol is the symbol's outline after a small, symmetric (antipodal) perturbation of
amplitude a (em): v=0 -> -a, v=1 -> +a. Both variants differ from the original by the same amount, and
from each other by 2a. The vector channel does not depend on the amplitude (the glyph id is the bit); the
raster channel does.

Families
  weight  every outline point moved along its outward normal by a*upem (stroke weight +-a, advance and
          position unchanged) - insensitive to sub-pixel registration error.
  yshift  outline moved vertically by a*upem.
  xshift  outline moved horizontally by a*upem inside the unchanged advance.

`count = 2`. A VariantSet with amplitude 0 is valid (vector-only marking, no raster cost).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from shield.core.outlines import translate_ops


def _contours(ops):
    """Split recording-pen ops into contours of (kind, points) segments."""
    cur, out = [], []
    for op, pts in ops:
        cur.append((op, pts))
        if op in ('closePath', 'endPath'):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _embolden_contour(contour, d):
    """Move every point (on- and off-curve) of a closed contour along the bisector normal by d units."""
    pts = []          # flat list of points, with an index map back into segments
    idx = []
    for si, (op, ps) in enumerate(contour):
        for pi, p in enumerate(ps or ()):
            if p is not None:
                pts.append(p)
                idx.append((si, pi))
    n = len(pts)
    if n < 3:
        return contour
    # orientation: with y up, a counter-clockwise contour has positive signed area and its outward normal
    # is the right-hand normal (dy, -dx) of the travel direction; for clockwise contours the left-hand one.
    area = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    sgn = 1.0 if area > 0 else -1.0
    oncurve = set()
    for si, (op, ps) in enumerate(contour):
        if ps:
            oncurve.add((si, len(ps) - 1))      # the last point of every segment is on-curve
    new = []
    for i in range(n):
        px, py = pts[i - 1]
        cx, cy = pts[i]
        nx_, ny_ = pts[(i + 1) % n]
        e1 = (cx - px, cy - py)
        e2 = (nx_ - cx, ny_ - cy)
        l1 = math.hypot(*e1) or 1.0
        l2 = math.hypot(*e2) or 1.0
        n1 = (e1[1] / l1, -e1[0] / l1)
        n2 = (e2[1] / l2, -e2[0] / l2)
        bx, by = n1[0] + n2[0], n1[1] + n2[1]
        bl = math.hypot(bx, by)
        if bl < 1e-9:
            new.append((cx, cy))
            continue
        ux, uy = bx / bl, by / bl
        # on-curve corners keep the offset distance d to both edges (miter, limited); off-curve points
        # move by d only (moving them by the miter length overshoots the offset curve near extrema)
        k = d / max(0.5, bl / 2.0) if idx[i] in oncurve else d
        new.append((cx + sgn * ux * k, cy + sgn * uy * k))
    segs = [[op, list(ps) if ps else ps] for op, ps in contour]
    for (si, pi), p in zip(idx, new):
        segs[si][1][pi] = p
    return [(op, tuple(ps) if ps is not None else ps) for op, ps in segs]


def embolden(ops, d):
    if not d:
        return list(ops)
    out = []
    for c in _contours(ops):
        out += _embolden_contour(c, d)
    return out


@dataclass
class VariantSet:
    family: str = 'weight'
    amplitude_em: float = 0.006
    count: int = 2
    # keyed per-document secret (set by protect() from the document key; empty = the public, unkeyed layout).
    # With a secret, each symbol gets a keyed direction (which variant is the thicker/higher one) and a keyed
    # base offset of up to half the amplitude, so neither variant is the public outline and the shape of a
    # variant does not tell which bit it carries. The decoders read the variants from the registered font, so
    # they need nothing else.
    secret: bytes = b''

    def _keyed(self, sid):
        if not self.secret or sid is None:
            return 1.0, 0.0
        import hashlib
        import hmac
        h = hmac.new(self.secret, b'variant|%d' % sid, hashlib.sha256).digest()
        sign = -1.0 if h[0] & 1 else 1.0
        base = (int.from_bytes(h[1:3], 'big') / 65535.0 - 0.5)       # [-0.5, 0.5] of the amplitude
        return sign, base

    def offset(self, v, upm, sid=None):
        sign, base = self._keyed(sid)
        return (base + sign * (-1.0 if v == 0 else 1.0)) * self.amplitude_em * upm

    def apply(self, v, ops, sid=None, source=None):
        upm = source.upm if source is not None else 1000
        d = self.offset(v, upm, sid)
        if self.family == 'weight':
            return embolden(ops, d)
        if self.family == 'yshift':
            return translate_ops(ops, 0, d)
        if self.family == 'xshift':
            return translate_ops(ops, d, 0)
        if self.family == 'jitter':
            # Shield Vision probe (not a Trace carrier): every outline point moves by up to +-amplitude in x
            # and y, deterministically per (symbol, variant). Used to measure OCR error vs. visible change.
            import hashlib
            import numpy as np
            seed = int.from_bytes(hashlib.sha256(b'jitter|%d|%d' % (sid or 0, v)).digest()[:8], 'little')
            rng = np.random.default_rng(seed)
            a = self.amplitude_em * upm
            return [(op, tuple((x + float(rng.uniform(-a, a)), y + float(rng.uniform(-a, a))) for x, y in pts))
                    for op, pts in ops]
        raise ValueError('unknown variant family %r' % self.family)

    def describe(self):
        return {'family': self.family, 'amplitude_em': self.amplitude_em, 'count': self.count,
                'keyed': bool(self.secret)}
