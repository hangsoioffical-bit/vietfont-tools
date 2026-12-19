"""Raster Trace decoder: soft per-unit evidence from screenshots, photos or scans of a traced copy.

Reference-assisted (the verifier holds the document: font, unit plan, layout CSS) and blind to the copy:
1. Render two references of the document in the same renderer family, every unit in variant 0 (R0) and
   every unit in variant 1 (R1); variants never change advances, so layout and unit boxes are shared.
2. Registration: SIFT keypoints + RANSAC similarity on downscaled images give scale/rotation/offset; the
   references are re-rendered at the estimated device scale (so rasterisation matches), then the observed
   image is aligned to R0 with ECC (affine), refined per text line (translation).
3. Photometry and blur: observed ~ gain * blur_sigma(R) + offset, sigma chosen by correlation.
4. Per unit i (its advance box, a 1 px margin): matched filter
       LLR_i = sum_box (O - M) * D / s^2,   M = (R0 + R1) / 2,  D = R1 - R0 (after blur and gain),
   s^2 a robust noise estimate. LLR > 0 favours variant 1. Units outside the observed area stay NaN.
The LLR scale only affects detection power, never the false-accusation bound (trace/codes.py).
"""
from __future__ import annotations

import math

import cv2
import numpy as np

from shield.core import html as shtml

UNIT_JS = r"""(spec) => {
  const spans = Array.from(document.querySelectorAll('.doc p > span[aria-hidden]'));
  const out = [];
  for (const [pi, start, end] of spec) {
    const node = spans[pi] && spans[pi].firstChild;
    if (!node) { out.push(null); continue; }
    const r = document.createRange();
    r.setStart(node, start); r.setEnd(node, end);
    const rects = Array.from(r.getClientRects()).filter(q => q.width > 0 || q.height > 0);
    if (!rects.length) { out.push(null); continue; }
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const q of rects) { x0 = Math.min(x0, q.left); y0 = Math.min(y0, q.top);
                             x1 = Math.max(x1, q.right); y1 = Math.max(y1, q.bottom); }
    out.push([x0 + window.scrollX, y0 + window.scrollY, x1 + window.scrollX, y1 + window.scrollY]);
  }
  return out;
}"""


def gray(img):
    img = np.asarray(img, np.float32)
    if img.ndim == 3:
        img = img.mean(axis=2)
    return img


def unit_spec(tdoc, codes_per_par):
    """[(paragraph, utf16 start, utf16 end)] per position, for the JS range query."""
    spec = [None] * tdoc.n
    for pi, units in enumerate(tdoc.paragraphs):
        off = 0
        codes = codes_per_par[pi]
        k = 0                       # index into code string (python chars)
        for ui, (kind, text, sid, adv) in enumerate(units):
            if kind != 'ink':
                n_chars = len(text)
                for ch in codes[k:k + n_chars]:
                    off += 2 if ord(ch) > 0xFFFF else 1
                k += n_chars
                continue
            chain = tdoc.chains[(sid, 0, adv)]
            start = off
            for ch in codes[k:k + len(chain)]:
                off += 2 if ord(ch) > 0xFFFF else 1
            k += len(chain)
            spec[tdoc.pos_index[(pi, ui)]] = (pi, start, off)
    return spec


class References:
    """R0 / R1 renders of a traced HTML document at one device scale, with unit boxes in device pixels."""

    def __init__(self, tdoc, browser, scale=1.0):
        self.scale = scale
        zeros = np.zeros(tdoc.n, np.int8)
        ones = np.ones(tdoc.n, np.int8)
        c0, c1 = tdoc.encode(zeros), tdoc.encode(ones)
        kw = dict(size_px=tdoc.params.size_px, width_px=tdoc.params.width_px, line_height=tdoc.params.line_height)
        h0, h1 = shtml.page(tdoc, c0, **kw), shtml.page(tdoc, c1, **kw)
        width = int(tdoc.params.width_px + 32)
        spec = unit_spec(tdoc, c0)
        img0, boxes = browser.render(h0, width=width, scale=scale, js=UNIT_JS, ) if False else \
            browser.render(h0, width=width, scale=scale, js='() => (%s)(%s)' % (UNIT_JS, _json(spec)))
        img1, _ = browser.render(h1, width=width, scale=scale)
        self.R0, self.R1 = gray(img0), gray(img1)
        self.boxes = [None if b is None else [v * scale for v in b] for b in boxes]
        self.css_width = width


def _json(x):
    import json
    return json.dumps(x)


# ------------------------------------------------------------------------------------------ registration
def _sift_similarity(obs, ref, max_side=1600):
    """Similarity transform mapping obs pixel coords -> ref pixel coords, or None."""
    def prep(img):
        f = max(1.0, max(img.shape) / max_side)
        small = cv2.resize(img, (int(img.shape[1] / f), int(img.shape[0] / f)), interpolation=cv2.INTER_AREA)
        return np.clip(small, 0, 255).astype(np.uint8), f
    a, fa = prep(obs)
    b, fb = prep(ref)
    sift = cv2.SIFT_create(nfeatures=6000)
    ka, da = sift.detectAndCompute(a, None)
    kb, db = sift.detectAndCompute(b, None)
    if da is None or db is None or len(ka) < 8 or len(kb) < 8:
        return None
    m = cv2.BFMatcher(cv2.NORM_L2).knnMatch(da, db, k=2)
    good = [x[0] for x in m if len(x) == 2 and x[0].distance < 0.8 * x[1].distance]
    if len(good) < 8:
        return None
    pa = np.float32([ka[g.queryIdx].pt for g in good]) * fa
    pb = np.float32([kb[g.trainIdx].pt for g in good]) * fb
    T, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC, ransacReprojThreshold=3.0 * fb,
                                         maxIters=5000, confidence=0.999)
    if T is None or inl is None or inl.sum() < 8:
        return None
    return T, int(inl.sum())


def _ecc(obs_in_ref, ref, init=None, motion=cv2.MOTION_AFFINE, iters=80):
    warp = np.eye(2, 3, dtype=np.float32) if init is None else init.astype(np.float32)
    a = cv2.GaussianBlur(ref, (0, 0), 1.0)
    b = cv2.GaussianBlur(obs_in_ref, (0, 0), 1.0)
    try:
        _, warp = cv2.findTransformECC(a, b, warp, motion,
                                       (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, iters, 1e-6), None, 1)
    except cv2.error:
        return None
    return warp


def estimate_scale(obs, tdoc, browser, return_method=False):
    """Device px per CSS px of a capture: SIFT similarity against a scale-1 reference; if SIFT finds no
    consistent matches (e.g. a document that repeats the same text, where the ratio test rejects every
    ambiguous match), fall back to the width ratio, which is right for captures spanning the page width
    (full-page screenshots, top/band crops, uniform resizes)."""
    ref = References(tdoc, browser, 1.0)
    got = _sift_similarity(255 - obs, 255 - ref.R0)
    s, method = None, 'failed'
    if got is not None:
        h = math.hypot(got[0][0, 0], got[0][1, 0])                  # ref px per obs px
        if 0.25 <= h <= 2.5:                                         # degenerate RANSAC fits are discarded
            s, method = 1.0 / h, 'sift'
    if s is None:
        guess = obs.shape[1] / float(ref.R0.shape[1])
        if 0.4 <= guess <= 4.0:
            s, method = guess, 'width'
    return (s, ref, method) if return_method else (s, ref)


def align(obs, ref_img, ecc=True):
    """Warp obs into the ref frame: SIFT similarity, then ECC affine. Returns (warped, valid mask, info).
    `ecc=False` (ablation) skips the affine ECC refinement after SIFT."""
    got = _sift_similarity(255 - obs, 255 - ref_img)
    if got is None or not 0.7 < math.hypot(got[0][0, 0], got[0][1, 0]) < 1.4:
        # fallback: ECC from the identity (works when the capture is already near the reference scale)
        T, inl = np.eye(2, 3, dtype=np.float32), 0
        H0, W0 = ref_img.shape
        tmp = np.full((H0, W0), float(np.median(obs)), np.float32)
        h, w = min(H0, obs.shape[0]), min(W0, obs.shape[1])
        tmp[:h, :w] = obs[:h, :w]
        if _ecc(255 - tmp, 255 - ref_img) is None:
            return None, None, {'error': 'registration failed (no consistent keypoints, ECC did not converge)'}
    else:
        T, inl = got
    H, W = ref_img.shape
    warped = cv2.warpAffine(obs, T, (W, H), flags=cv2.INTER_LINEAR, borderValue=float(np.median(obs)))
    valid = cv2.warpAffine(np.ones_like(obs), T, (W, H), flags=cv2.INTER_NEAREST, borderValue=0) > 0.5
    w2 = _ecc(255 - warped, 255 - ref_img) if ecc else None
    info = {'sift_inliers': inl, 'scale_obs_to_ref': round(math.hypot(T[0, 0], T[1, 0]), 5),
            'rotation_deg': round(math.degrees(math.atan2(T[1, 0], T[0, 0])), 3)}
    if w2 is not None:
        # ECC warp maps ref coords -> warped coords; resample warped into ref frame
        warped = cv2.warpAffine(warped, w2, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                borderValue=float(np.median(obs)))
        valid = cv2.warpAffine(valid.astype(np.float32), w2, (W, H), flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP,
                               borderValue=0) > 0.5
        info['ecc'] = np.round(w2, 4).tolist()
    return warped, valid, info


def _line_refine(O, M, boxes, valid):
    """Per text line, a translation (ECC) of O against M; returns refined O."""
    out = O.copy()
    lines = {}
    for i, b in enumerate(boxes):
        if b is None:
            continue
        key = int(round((b[1] + b[3]) / 2))
        lines.setdefault(key, []).append(b)
    for key, bs in lines.items():
        y0 = int(max(0, min(b[1] for b in bs) - 2))
        y1 = int(min(O.shape[0], max(b[3] for b in bs) + 2))
        x0 = int(max(0, min(b[0] for b in bs) - 4))
        x1 = int(min(O.shape[1], max(b[2] for b in bs) + 4))
        if y1 - y0 < 6 or x1 - x0 < 20 or not valid[y0:y1, x0:x1].all():
            continue
        a = 255 - M[y0:y1, x0:x1]
        b = 255 - O[y0:y1, x0:x1]
        w = _ecc(b, a, motion=cv2.MOTION_TRANSLATION, iters=50)
        if w is None or abs(w[0, 2]) > 2 or abs(w[1, 2]) > 2:
            continue
        out[y0:y1, x0:x1] = cv2.warpAffine(O[y0:y1, x0:x1], w, (x1 - x0, y1 - y0),
                                           flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    return out


# ------------------------------------------------------------------------------------------ extraction
def extract_raster(image, tdoc, browser, *, scale=None, refine_lines=True, blur_fit=True, ecc=True,
                   min_corr=0.0, return_debug=False):
    """Per-position LLRs from an image of a copy. `scale` = device px per CSS px if known.
    `refine_lines`, `blur_fit`, `ecc` switch decoder parts off for ablations (all on by default).
    `min_corr` > 0: a unit box whose observed pixels correlate with the model below this is treated as not
    observed (blank margins, page breaks, occlusion); 0 = off (the benchmarked default)."""
    if not getattr(tdoc, 'glyph_marks', True):
        return np.full(tdoc.n, np.nan), {'error': 'document carries no glyph marks (layout-only build)'}
    obs = gray(image)
    info = {}
    if scale is None:
        scale, _, method = estimate_scale(obs, tdoc, browser, return_method=True)
        if scale is None:
            return np.full(tdoc.n, np.nan), {'error': 'scale estimation failed'}
        info['estimated_scale'] = round(scale, 4)
        info['scale_method'] = method
        scale = round(scale * 8) / 8 if abs(scale * 8 - round(scale * 8)) < 0.15 else scale
    refs = References(tdoc, browser, scale)
    O, valid, ai = align(obs, refs.R0, ecc=ecc)
    info.update(ai)
    if O is None:
        return np.full(tdoc.n, np.nan), info
    R0, R1 = refs.R0, refs.R1
    best = None
    ink = (R0 < 250) | (R1 < 250)
    for sig in ((0.0, 0.5, 0.9, 1.4, 2.0, 3.0) if blur_fit else (0.0,)):
        Mb = cv2.GaussianBlur((R0 + R1) / 2, (0, 0), sig) if sig else (R0 + R1) / 2
        m = valid & cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        if m.sum() < 100:
            break
        x, y = Mb[m], O[m]
        A = np.vstack([x, np.ones_like(x)]).T
        coef, *_ = np.linalg.lstsq(A, y, rcond=None)
        r = y - A @ coef
        cc = 1 - r.var() / max(1e-9, y.var())
        if best is None or cc > best[0]:
            best = (cc, sig, coef)
    if best is None:
        return np.full(tdoc.n, np.nan), dict(info, error='nothing to compare')
    cc, sig, (g, c) = best
    blur = (lambda z: cv2.GaussianBlur(z, (0, 0), sig)) if sig else (lambda z: z)
    B0, B1 = g * blur(R0) + c, g * blur(R1) + c
    M = (B0 + B1) / 2
    D = B1 - B0
    if refine_lines:
        O = _line_refine(O, M, refs.boxes, valid)
    E = O - M
    noise = 1.4826 * np.median(np.abs(E[valid & ink])) if (valid & ink).any() else 1.0
    s2 = max(1.0, noise) ** 2
    llr = np.full(tdoc.n, np.nan)
    H, W = O.shape
    for i, b in enumerate(refs.boxes):
        if b is None:
            continue
        x0, y0 = int(math.floor(b[0])) - 1, int(math.floor(b[1]))
        x1, y1 = int(math.ceil(b[2])) + 1, int(math.ceil(b[3]))
        if x0 < 0 or y0 < 0 or x1 > W or y1 > H or not valid[y0:y1, x0:x1].all():
            continue
        if min_corr > 0:
            ob, mb = O[y0:y1, x0:x1].ravel(), M[y0:y1, x0:x1].ravel()
            so, sm = ob.std(), mb.std()
            if so < 1e-6 or sm < 1e-6 or float(np.mean((ob - ob.mean()) * (mb - mb.mean())) / (so * sm)) < min_corr:
                continue
        llr[i] = float((E[y0:y1, x0:x1] * D[y0:y1, x0:x1]).sum() / s2)
    info.update(scale=scale, blur_sigma=sig, gain=round(float(g), 4), offset=round(float(c), 2),
                fit=round(float(cc), 5), noise=round(float(noise), 3), observed=int(np.sum(~np.isnan(llr))))
    if return_debug:
        info['_debug'] = {'O': O, 'M': M, 'D': D}
    return llr, info


# ------------------------------------------------------------------------------------------ PDF pages
class PdfReferences:
    """R0 / R1 renders (MuPDF) of every page of a traced PDF at `dpi`, with unit boxes in pixels."""

    def __init__(self, tdoc, dpi, options=None, layout_bits=None):
        import pymupdf
        from shield.core.pdf import write_pdf
        from shield.trace import layout
        o = layout.options_for(tdoc, options)
        r0 = write_pdf(tdoc, np.zeros(tdoc.n, np.int8), options=o, layout_bits=layout_bits)
        ones = np.ones(tdoc.n, np.int8) if getattr(tdoc, 'glyph_marks', True) else np.zeros(tdoc.n, np.int8)
        r1 = write_pdf(tdoc, ones, options=o, layout_bits=layout_bits)
        self.dpi = dpi
        k = dpi / 72.0
        self.pages0, self.pages1 = [], []
        for data, dest in ((r0.data, self.pages0), (r1.data, self.pages1)):
            d = pymupdf.open(stream=data, filetype='pdf')
            for p in d:
                pix = p.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
                dest.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).astype(np.float32))
        self.units = [None if u is None else (u[0], u[1] * k, u[2] * k, u[3] * k, u[4] * k) for u in r0.units]
        self.layout = r0


def estimate_pdf_dpi(obs, tdoc, pno, options=None, cache=None, layout_bits=None):
    """Capture resolution of an image of page `pno`: aspect-ratio guess (full-page scans) or 150 dpi, then
    refined from the SIFT similarity scale against a reference rendered at the guess."""
    from shield.core.pdf import PdfLayoutOptions
    cache = {} if cache is None else cache
    pw, ph = (options or PdfLayoutOptions()).page
    h, w = obs.shape
    guess = w / (pw / 72.0) if abs((h / w) - (ph / pw)) < 0.04 else 150.0
    g0 = int(round(min(600, max(60, guess))))
    base = cache.get(g0) or PdfReferences(tdoc, g0, options, layout_bits)
    cache[g0] = base
    got = _sift_similarity(255 - obs, 255 - base.pages0[pno])
    s = math.hypot(got[0][0, 0], got[0][1, 0]) if got is not None else 0.0      # ref px per obs px
    d = int(round(g0 / s)) if s > 0 else 0
    return d if 50 <= d <= 1200 else g0


def extract_raster_pdf(page_images, tdoc, *, dpi=None, page_numbers=None, options=None, layout_bits=None):
    """LLRs from images of PDF pages (scans/photos/screenshots); page_numbers maps image -> page index.

    If the copy also carries the layout channel, pass the decoded layout bits (two-stage decoding: decode
    the layout slots first with trace.layout.extract_raster_pdf, then the glyph variants against references
    laid out with those bits)."""
    llr = np.full(tdoc.n, np.nan)
    info = {'pages': []}
    refs_cache = {}
    for ii, img in enumerate(page_images):
        obs = gray(img)
        pno = page_numbers[ii] if page_numbers else ii
        d = dpi or estimate_pdf_dpi(obs, tdoc, pno, options, refs_cache, layout_bits)
        refs = refs_cache.get(d) or PdfReferences(tdoc, d, options, layout_bits)
        refs_cache[d] = refs
        R0, R1 = refs.pages0[pno], refs.pages1[pno]
        O, valid, ai = align(obs, R0)
        if O is None:
            info['pages'].append(dict(ai, page=pno))
            continue
        boxes = [None if (u is None or u[0] != pno) else u[1:] for u in refs.units]
        part, pi = _decode_page(O, valid, R0, R1, boxes)
        m = ~np.isnan(part)
        llr[m] = part[m]
        info['pages'].append(dict(ai, page=pno, dpi=d, **pi))
    info['observed'] = int(np.sum(~np.isnan(llr)))
    return llr, info


def _decode_page(O, valid, R0, R1, boxes, refine_lines=True):
    ink = (R0 < 250) | (R1 < 250)
    best = None
    for sig in (0.0, 0.5, 0.9, 1.4, 2.0, 3.0):
        Mb = cv2.GaussianBlur((R0 + R1) / 2, (0, 0), sig) if sig else (R0 + R1) / 2
        m = valid & cv2.dilate(ink.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
        if m.sum() < 100:
            break
        x, y = Mb[m], O[m]
        A = np.vstack([x, np.ones_like(x)]).T
        coef, *_ = np.linalg.lstsq(A, y, rcond=None)
        r = y - A @ coef
        cc = 1 - r.var() / max(1e-9, y.var())
        if best is None or cc > best[0]:
            best = (cc, sig, coef)
    n = len(boxes)
    if best is None:
        return np.full(n, np.nan), {'error': 'nothing to compare'}
    cc, sig, (g, c) = best
    blur = (lambda z: cv2.GaussianBlur(z, (0, 0), sig)) if sig else (lambda z: z)
    B0, B1 = g * blur(R0) + c, g * blur(R1) + c
    M = (B0 + B1) / 2
    D = B1 - B0
    if refine_lines:
        O = _line_refine(O, M, boxes, valid)
    E = O - M
    noise = 1.4826 * np.median(np.abs(E[valid & ink])) if (valid & ink).any() else 1.0
    s2 = max(1.0, noise) ** 2
    out = np.full(n, np.nan)
    H, W = O.shape
    for i, b in enumerate(boxes):
        if b is None:
            continue
        x0, y0 = int(math.floor(b[0])) - 1, int(math.floor(b[1]))
        x1, y1 = int(math.ceil(b[2])) + 1, int(math.ceil(b[3]))
        if x0 < 0 or y0 < 0 or x1 > W or y1 > H or not valid[y0:y1, x0:x1].all():
            continue
        out[i] = float((E[y0:y1, x0:x1] * D[y0:y1, x0:x1]).sum() / s2)
    return out, {'blur_sigma': sig, 'fit': round(float(cc), 5), 'noise': round(float(noise), 3)}
