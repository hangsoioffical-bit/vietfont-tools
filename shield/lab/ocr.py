"""OCR harness (L3 attacker): two local engines.

tesseract  Tesseract 5 via tesseract.js (WASM, node) with the Vietnamese model `vie` (tessdata, Apache-2.0),
           installed in VFE_shield_data/node_ocr, model cached in VFE_shield_data/models/tessdata.
rapidocr   RapidOCR (onnxruntime, PP-OCR Chinese/English models). It has no Vietnamese model and drops most
           diacritics, so its base-letter recovery is the meaningful number.

Images are written to VFE_shield_data/cache/ocr_tmp and never leave the machine.
"""
from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

import cv2
import numpy as np

from shield.lab.fonts import DATA

ROOT = Path(__file__).resolve().parents[2]
NODE_DIR = DATA / 'node_ocr'
TESSDATA = DATA / 'models' / 'tessdata'
TMP = DATA / 'cache' / 'ocr_tmp'


def _png(img):
    TMP.mkdir(parents=True, exist_ok=True)
    p = TMP / ('%s.png' % uuid.uuid4().hex)
    cv2.imwrite(str(p), np.clip(np.asarray(img), 0, 255).astype(np.uint8))
    return p


def tesseract(images, lang='vie'):
    paths = [_png(im) for im in images]
    out = TMP / ('%s.json' % uuid.uuid4().hex)
    r = subprocess.run(['node', str(ROOT / 'shield' / 'lab' / 'ocr_tesseract.js'), str(NODE_DIR), str(TESSDATA), lang,
                        str(out)] + [str(p) for p in paths], capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError('tesseract.js failed: %s' % r.stderr[-600:])
    res = json.loads(out.read_text(encoding='utf-8'))
    for p in paths + [out]:
        p.unlink(missing_ok=True)
    return [x['text'] for x in res], [x['ms'] / 1000 for x in res]


_rapid = None


def rapidocr(images):
    import time
    global _rapid
    if _rapid is None:
        from rapidocr_onnxruntime import RapidOCR
        _rapid = RapidOCR()
    texts, secs = [], []
    for im in images:
        t = time.time()
        img = np.clip(np.asarray(im), 0, 255).astype(np.uint8)
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        res, _ = _rapid(img)
        lines = sorted(res or [], key=lambda r: (round(min(p[1] for p in r[0]) / 8), min(p[0] for p in r[0])))
        texts.append('\n'.join(r[1] for r in lines))
        secs.append(time.time() - t)
    return texts, secs


ENGINES = {'tesseract-vie': tesseract, 'rapidocr-ppocr': rapidocr}


def as_paragraphs(text):
    """OCR output -> one string (paragraph structure is not compared; metrics are on the joined text)."""
    return [' '.join(text.split())]
