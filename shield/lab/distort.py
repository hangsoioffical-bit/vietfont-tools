"""Image distortions applied to captures of protected/traced copies (all deterministic given the seed).

Everything here is SIMULATED except the Chromium screenshots themselves: 'phone' and 'printscan' are models
(blur PSF, tone curve, noise, geometry, JPEG), not real devices. Results must be labelled as such.
"""
from __future__ import annotations

import cv2
import numpy as np


def _jpeg(img, q):
    ok, enc = cv2.imencode('.jpg', np.clip(img, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, int(q)])
    return cv2.imdecode(enc, cv2.IMREAD_UNCHANGED).astype(np.float32)


def _resize(img, f):
    h, w = img.shape[:2]
    return cv2.resize(img, (max(8, int(round(w * f))), max(8, int(round(h * f)))),
                      interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC)


def _rotate(img, deg, bg=255.0):
    h, w = img.shape[:2]
    M = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1.0)
    return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=bg)


def _crop(img, y0f, y1f, x0f=0.0, x1f=1.0):
    h, w = img.shape[:2]
    return img[int(h * y0f):int(h * y1f), int(w * x0f):int(w * x1f)].copy()


def gray(img):
    img = np.asarray(img, np.float32)
    return img.mean(axis=2) if img.ndim == 3 else img


def apply(img, kind: str, seed: int = 0):
    rng = np.random.default_rng(seed)
    g = gray(img)
    if kind == 'png':
        return g
    if kind.startswith('jpeg'):
        return _jpeg(g, int(kind[4:]))
    if kind.startswith('resize'):                    # e.g. resize0.8: downscale then JPEG 85 (messenger-like)
        return _jpeg(_resize(g, float(kind[6:])), 85)
    if kind == 'crop_half':
        return _crop(g, 0.0, 0.5)
    if kind == 'crop_band':                          # a band of ~1/5 of the page height
        return _crop(g, 0.4, 0.6)
    if kind == 'blur_noise':
        x = cv2.GaussianBlur(g, (0, 0), 0.6)
        return np.clip(x + rng.normal(0, 3.0, x.shape), 0, 255).astype(np.float32)
    if kind == 'phone':                              # SIMULATED photo of a screen/page
        h, w = g.shape
        src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        j = 0.01 * min(h, w)
        dst = src + rng.uniform(-j, j, src.shape).astype(np.float32)
        P = cv2.getPerspectiveTransform(src, dst)
        x = cv2.warpPerspective(g, P, (w, h), flags=cv2.INTER_LINEAR, borderValue=230.0)
        x = cv2.GaussianBlur(x, (0, 0), 1.0)
        x = 255.0 * (np.clip(x, 0, 255) / 255.0) ** 1.15
        x = 0.85 * x + 20 + rng.normal(0, 5.0, x.shape)
        return _jpeg(x, 80)
    if kind.startswith('printscan'):                 # SIMULATED print + scan at the capture resolution
        x = cv2.GaussianBlur(g, (0, 0), 1.3)          # toner spread + scanner optics
        x = 255.0 * (np.clip(x, 0, 255) / 255.0) ** 1.35   # dot gain (darker mid-tones)
        x = x + rng.normal(0, 7.0, x.shape)
        speck = rng.random(x.shape) < 2e-4
        x[speck] = rng.uniform(0, 255, int(speck.sum()))
        x = _rotate(np.clip(x, 0, 255), float(rng.uniform(-0.5, 0.5)), bg=245.0)
        x = 0.92 * x + 12                             # paper white / black level
        q = 85
        if kind != 'printscan':                       # printscan200: rescan at 2/3 resolution
            x = _resize(x, float(kind[9:]) / 300.0)
        return _jpeg(x, q)
    raise ValueError('unknown distortion %r' % kind)


SCREEN = ['png', 'jpeg90', 'jpeg75', 'jpeg50', 'resize0.8', 'resize0.6', 'crop_half', 'crop_band', 'blur_noise',
          'phone']
PRINT = ['printscan', 'printscan200']
