"""Glyph fragmentation with lens junctions.

A symbol (the ink of one output unit) is split into pieces that are drawn by separate glyphs and composite
back to the original on screen. Two sources of pieces:

1. islands: disjoint outer contours with their holes (tone marks, dots, separate strokes) - free, no seam;
2. lens cuts: a straight cut line through an island. The two pieces overlap in a lens-shaped band whose
   half-width is w(s) = min(Wmax, slope * d(s)), where d(s) is the distance from the cut-line point s to
   the visible outline. The lens closes exactly where the cut meets the outline, so edge pixels are never
   covered twice, while inside the stroke the overlap is wide enough that no anti-aliasing seam appears.

Cut acceptance (each found necessary by measurement, see EXPERIMENT-LOG.md):
* every crossing with the outline must be steep (>= min_cross_deg): at shallow crossings the lens edge
  hugs the outline and doubles its anti-aliased edge (seen on diagonal cuts through vertical stems);
* away from crossings the cut must keep `clearance_em` from any edge it does not cross: a cut running
  parallel and close to an edge (A crossbar, T stem) leaves a thin lens along that edge;
* the union of the pieces must reproduce the island exactly (pathops XOR area ~ 0).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pathops

from .outlines import path_ops, rings, signed_area, to_path


@dataclass
class FragmentConfig:
    pieces: int = 3                    # slabs per letter body (small islands such as tone marks stay whole)
    wmax_em: float = 0.08              # maximum lens half-width (em)
    slope: float = 1.0                 # lens half-width growth per unit of distance to the outline
    min_piece_frac: float = 0.08       # reject cuts producing a piece smaller than this share of the island
    margin_frac: float = 0.2           # cut positions stay inside [margin, 1 - margin] of the island extent
    directions: tuple = ('v', 'h', 'd1', 'd2')
    split_islands: bool = True
    min_cross_deg: float = 55.0        # cut lines must cross the outline at least this steeply
    clearance_em: float = 0.025        # away from crossings the cut keeps this distance from any edge
    candidates: int = 16               # candidate offsets scanned per direction
    flatten_steps: int = 8

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class Piece:
    ops: list
    area: float
    bounds: tuple
    island: int
    origin: str            # 'island' | 'cut'


@dataclass
class FragmentResult:
    pieces: list
    cuts: list = field(default_factory=list)       # [(island, direction, offsets)]
    notes: list = field(default_factory=list)


_DIRS = {'v': (1.0, 0.0), 'h': (0.0, 1.0), 'd1': (math.cos(math.radians(60)), math.sin(math.radians(60))),
         'd2': (math.cos(math.radians(120)), math.sin(math.radians(120)))}


class _Geom:
    """Flattened rings of one island (outer + holes) for vectorised crossing/distance/inside queries."""

    def __init__(self, ring_list):
        A, B = [], []
        for r in ring_list:
            c = np.asarray(r, float)
            if len(c) >= 3:
                A.append(c)
                B.append(np.roll(c, -1, axis=0))
        self.a = np.vstack(A)
        self.b = np.vstack(B)
        self.d = self.b - self.a
        self.len2 = np.maximum((self.d * self.d).sum(1), 1e-12)

    def crossings(self, n, u, c):
        """(s positions, |sin| crossing angles, signed offsets fa, fb) of the line n.p = c,
        or None if an edge lies on it."""
        fa = self.a @ n - c
        fb = self.b @ n - c
        if np.any((np.abs(fa) < 1e-6) & (np.abs(fb) < 1e-6)):
            return None
        m = (fa < 0) != (fb < 0)
        t = fa[m] / (fa[m] - fb[m])
        pts = self.a[m] + t[:, None] * self.d[m]
        dm = self.d[m]
        sin = np.abs(dm[:, 0] * u[1] - dm[:, 1] * u[0]) / np.sqrt(self.len2[m])
        return pts @ u, sin, fa, fb

    def distance(self, P, mask=None, cap=np.inf):
        """Distance from points P to the outline, using only segments in `mask`, capped at `cap`."""
        a, d, l2 = (self.a, self.d, self.len2) if mask is None else (self.a[mask], self.d[mask], self.len2[mask])
        if len(a) == 0:
            return np.full(len(P), cap)
        ap = P[:, None, :] - a[None, :, :]
        t = np.clip((ap * d[None]).sum(-1) / l2[None], 0.0, 1.0)
        q = a[None] + t[..., None] * d[None]
        return np.minimum(np.sqrt(((P[:, None, :] - q) ** 2).sum(-1)).min(1), cap)

    def inside(self, P):
        """Even-odd ray casting (contours are non-overlapping after pathops simplify)."""
        x, y = P[:, 0][:, None], P[:, 1][:, None]
        ax, ay, bx, by = self.a[:, 0][None], self.a[:, 1][None], self.b[:, 0][None], self.b[:, 1][None]
        cond = (ay > y) != (by > y)
        with np.errstate(divide='ignore', invalid='ignore'):
            xint = ax + (y - ay) * (bx - ax) / (by - ay)
        hit = cond & (x < xint)
        return (hit.sum(1) % 2) == 1


def _region(n, u, s_vals, lo_off, hi_off, far):
    """Polygon {p : lo(s) <= n.p <= hi(s)} sampled at s_vals; lo/hi arrays or None for unbounded."""
    nx, ny = n
    ux, uy = u
    s0, s1 = float(s_vals[0]), float(s_vals[-1])
    if hi_off is None:
        hi_pts = [(nx * far + ux * s1, ny * far + uy * s1), (nx * far + ux * s0, ny * far + uy * s0)]
    else:
        hi_pts = list(zip((nx * hi_off + ux * s_vals)[::-1].tolist(), (ny * hi_off + uy * s_vals)[::-1].tolist()))
    if lo_off is None:
        lo_pts = [(-nx * far + ux * s0, -ny * far + uy * s0), (-nx * far + ux * s1, -ny * far + uy * s1)]
    else:
        lo_pts = list(zip((nx * lo_off + ux * s_vals).tolist(), (ny * lo_off + uy * s_vals).tolist()))
    pts = lo_pts + hi_pts
    p = pathops.Path()
    pen = p.getPen()
    pen.moveTo(pts[0])
    for q in pts[1:]:
        pen.lineTo(q)
    pen.closePath()
    return p


def _lens_for(g: _Geom, n, u, c, s0, s1, wmax, cfg, clearance):
    """Lens (s_vals, half-widths) for the cut n.p = c, or None if the cut is not acceptable."""
    got = g.crossings(n, u, c)
    min_sin = math.sin(math.radians(cfg.min_cross_deg))
    if got is None or len(got[0]) == 0 or np.any(got[1] < min_sin):
        return None
    cross, _sin, fa, fb = got
    step = max(wmax / 3.0, 1.0)
    s_vals = np.unique(np.concatenate([np.arange(s0, s1 + step, step), cross]))
    pts = np.column_stack([n[0] * c + u[0] * s_vals, n[1] * c + u[1] * s_vals])
    reach = max(wmax, clearance)
    near_seg = ~(((fa > reach) & (fb > reach)) | ((fa < -reach) & (fb < -reach)))
    d = g.distance(pts, near_seg, cap=reach)
    near = np.min(np.abs(s_vals[:, None] - cross[None, :]), axis=1)
    if np.any(g.inside(pts) & (d < np.minimum(clearance, 0.5 * near) - 1e-6)):
        return None
    w = np.minimum(wmax, cfg.slope * d)
    w[np.isin(s_vals, cross)] = 0.0
    return s_vals, w


def _cut_island(path, g, allpts, k, direction, rng, cfg, upm):
    """Cut one island into k slabs along `direction`. Returns (pieces, (direction, offsets)) or None."""
    if k < 2:
        return None
    u = np.asarray(_DIRS[direction])
    n = np.asarray((-u[1], u[0]))
    proj_n = allpts @ n
    proj_u = allpts @ u
    lo, hi = float(proj_n.min()), float(proj_n.max())
    ext = hi - lo
    wmax = cfg.wmax_em * upm
    if ext < (k - 1) * 2.5 * wmax + 2 * cfg.margin_frac * ext:
        return None
    s0, s1 = float(proj_u.min()) - wmax - 20, float(proj_u.max()) + wmax + 20
    clearance = cfg.clearance_em * upm
    a, b = lo + cfg.margin_frac * ext, hi - cfg.margin_frac * ext
    nc = cfg.candidates
    base = np.linspace(a, b, nc)
    jit = (b - a) / max(1, nc - 1) * 0.45
    lens_cache = {}
    valid = []
    order = list(range(nc))
    rng.shuffle(order)
    want = max(3, 2 * (k - 1))
    for i in order:
        c = float(min(b, max(a, base[i] + rng.uniform(-jit, jit))))
        lz = _lens_for(g, n, u, c, s0, s1, wmax, cfg, clearance)
        if lz is not None:
            lens_cache[c] = lz
            valid.append(c)
            if len(valid) >= want:
                break
    if len(valid) < k - 1:
        return None
    area = abs(path.area)
    far = 4 * (abs(lo) + abs(hi) + ext + upm)
    for _ in range(8):
        pick = sorted(rng.sample(valid, k - 1))
        if any(o2 - o1 < 2.5 * wmax for o1, o2 in zip(pick, pick[1:])):
            continue
        pieces = []
        for j in range(k):
            lo_off = hi_off = s_lo = s_hi = None
            if j > 0:
                s_lo, w = lens_cache[pick[j - 1]]
                lo_off = pick[j - 1] - w
            if j < k - 1:
                s_hi, w = lens_cache[pick[j]]
                hi_off = pick[j] + w
            if lo_off is not None and hi_off is not None:
                s_all = np.unique(np.concatenate([s_lo, s_hi]))
                lo_off = np.interp(s_all, s_lo, lo_off)
                hi_off = np.interp(s_all, s_hi, hi_off)
                s_use = s_all
            else:
                s_use = s_lo if s_lo is not None else s_hi
            region = _region(n, u, s_use, lo_off, hi_off, far)
            pieces.append(pathops.op(path, region, pathops.PathOp.INTERSECTION, fix_winding=True))
        if min(abs(p.area) for p in pieces) < cfg.min_piece_frac * area:
            continue
        u_path = pathops.Path()
        for p in pieces:
            u_path = pathops.op(u_path, p, pathops.PathOp.UNION, fix_winding=True)
        xor = pathops.op(u_path, path, pathops.PathOp.XOR, fix_winding=True)
        if abs(xor.area) > max(1.0, 1e-4 * area):
            continue
        return pieces, (direction, pick)
    return None


def _islands(path: pathops.Path, steps):
    """[(Path, area, rings)] of a simplified path: each outer contour with the holes inside it."""
    info = []
    for c in path.contours:
        rs = rings(path_ops(c), steps)
        if rs:
            info.append((c, rs[0], signed_area(rs[0])))
    if not info:
        return []
    outer_sign = 1 if max(info, key=lambda t: abs(t[2]))[2] > 0 else -1
    outers = [t for t in info if t[2] * outer_sign > 0]
    holes = [t for t in info if t[2] * outer_sign < 0]
    groups = [[o] for o in outers]
    geoms = [_Geom([o[1]]) for o in outers]
    for h in holes:
        probe = np.asarray([h[1][0]], float)
        best = None
        for k, (o, g) in enumerate(zip(outers, geoms)):
            if g.inside(probe)[0] and (best is None or abs(o[2]) < abs(outers[best][2])):
                best = k
        if best is not None:
            groups[best].append(h)
    out = []
    for grp in groups:
        q = pathops.Path()
        pen = q.getPen()
        for c, _r, _a in grp:
            c.draw(pen)
        out.append((q, abs(grp[0][2]) - sum(abs(t[2]) for t in grp[1:]), [t[1] for t in grp]))
    return out


def fragment(ops, upm: int, rng, cfg: FragmentConfig) -> FragmentResult:
    """Split appearance ops into pieces. Deterministic given rng state."""
    path = to_path(ops)
    try:
        path.simplify(fix_winding=True)
    except Exception:
        pass
    if abs(path.area) < 1.0:
        return FragmentResult(pieces=[Piece(ops=list(ops), area=0.0, bounds=None, island=0, origin='island')] if ops else [])
    if cfg.split_islands:
        isl = _islands(path, cfg.flatten_steps)
    else:
        isl = [(path, abs(path.area), rings(path_ops(path), cfg.flatten_steps))]
    isl = [t for t in isl if t[1] > 0.5]
    # Letter bodies are cut into cfg.pieces slabs; small islands (tone marks, dots) stay whole: they are
    # separate pieces already and carry no letter identity on their own.
    biggest = max(t[1] for t in isl) if isl else 0.0
    res = FragmentResult(pieces=[])
    for idx, (ipath, iarea, irings) in enumerate(isl):
        k = cfg.pieces if iarea >= 0.25 * biggest else 1
        done = None
        if k >= 2:
            dirs = list(cfg.directions)
            rng.shuffle(dirs)
            g = _Geom(irings)
            allpts = np.vstack([np.asarray(r, float) for r in irings])
            for kk in range(k, 1, -1):
                for d in dirs:
                    done = _cut_island(ipath, g, allpts, kk, d, rng, cfg, upm)
                    if done:
                        break
                if done:
                    break
        if done:
            pieces, cut = done
            res.cuts.append((idx,) + tuple(cut))
            for p in pieces:
                res.pieces.append(Piece(ops=path_ops(p), area=abs(p.area), bounds=p.bounds, island=idx, origin='cut'))
        else:
            res.pieces.append(Piece(ops=path_ops(ipath), area=iarea, bounds=ipath.bounds, island=idx, origin='island'))
            if k >= 2:
                res.notes.append('island %d not cut' % idx)
    return res
