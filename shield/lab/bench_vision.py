"""Shield Vision / L3 benchmark: OCR of rendered Shield output vs. plain text, and OCR vs. geometric change.

    python -m shield.lab.bench_vision [--fonts K] [--dprs 1,2]

Schemes (all rendered by the same headless Chromium, screenshots, no other distortion):
  B0-plain            the original font, real text
  S-remap / S-unit / S-fragment   Shield Core defaults
  T-weight-0.001      Trace copy (unit mode, weight variants 0.001 em, random bits)
  V-jitter-J          Vision probe: unit mode, every outline point moved by up to +-J em (J = 0.004 .. 0.032)
OCR engines: Tesseract 5 `vie` (tesseract.js) and RapidOCR (PP-OCR ch/en, no diacritics).
For the V-jitter rows the FreeType fidelity gate (vs. the unhinted original) is reported as the visible-change
proxy: there is NO human readability data (study kit only, not run).
Output: shield/results/vision_ocr.json
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

import numpy as np

from shield.core import fidelity, html as shtml
from shield.core.builder import strip_hinting
from shield.core.keys import derive, drbg
from shield.core.protect import ProtectOptions, protect
from shield.lab import corpus, metrics, ocr
from shield.lab.bench_core import environment
from shield.lab.browser import Browser
from shield.lab.fonts import cached_source
from shield.lab.manifest import load as load_manifest
from shield.trace.variants import VariantSet

RESULTS = Path(__file__).resolve().parents[1] / 'results'
SEED = b'vfe-shield-bench-vision-2026-12-10'
JITTERS = (0.004, 0.008, 0.016, 0.032)


def schemes(jitters=JITTERS, base=True):
    out = [] if not base else [('B0-plain', None), ('S-remap', ProtectOptions(mode='remap')), ('S-unit', ProtectOptions(mode='unit')),
           ('S-fragment', ProtectOptions(mode='fragment')),
           ('T-weight-0.001', ProtectOptions(mode='unit', variants=VariantSet('weight', 0.001)))]
    if not base:
        out = [('B0-plain', None)]
    out += [('V-jitter-%g' % j, ProtectOptions(mode='unit', variants=VariantSet('jitter', j, count=1))) for j in jitters]
    return out


def run(k=3, dprs=(1.0, 2.0), jitters=JITTERS, base=True, out_name='vision_ocr.json'):
    fonts = load_manifest(split='dev')[:k] + load_manifest(split='heldout')[:k]
    s = corpus.sets()
    pars = s['news']
    gate_txt = s['news'][:2]
    ref = [' '.join(pars)]
    rows = []
    with Browser() as br:
        for r in fonts:
            try:
                src = cached_source(r['path'])
                stripped = strip_hinting(src.data)
                shots, meta = [], []
                for name, opts in schemes(jitters, base):
                    key = derive(SEED, r['slug'], name)
                    gate = None
                    if opts is None:
                        page = shtml.reference_page('Orig', src.data, pars, size_px=18, width_px=720)
                    else:
                        doc = protect(src, pars, opts, key=key)
                        bits = drbg(key, 'bits')
                        vof = (lambda pi, ui, sid: bits.bit()) if name.startswith('T-') else None
                        page = shtml.page(doc, doc.encode(variant_of=vof, homophone_rng=drbg(key, 'h')))
                        if name.startswith('V-') or name.startswith('T-'):
                            gdoc = protect(src, gate_txt, opts, key=key)
                            b2 = drbg(key, 'bits2')
                            g = fidelity.gate_ft(stripped, gdoc.font_bytes('sfnt'), gdoc.texts,
                                                 gdoc.encode(variant_of=(lambda pi, ui, sid: b2.bit())
                                                             if name.startswith('T-') else None),
                                                 sizes=(14, 18, 32))
                            w = g.stats['worst']
                            gate = {'default_pass': fidelity.passes(g, 'default'), 'strict_pass': fidelity.passes(g, 'strict'),
                                    'blur_max': round(w['blur_max'], 2), 'mean': round(w['mean'], 3),
                                    'n64': w['n64'], 'pixels': w['pixels']}
                    for dpr in dprs:
                        img, _ = br.render(page, width=752, scale=dpr)
                        shots.append(img)
                        meta.append((name, dpr, gate))
                for eng, fn in ocr.ENGINES.items():
                    t = time.time()
                    texts, secs = fn(shots)
                    for (name, dpr, gate), txt, sec in zip(meta, texts, secs):
                        m = metrics.recovery(ocr.as_paragraphs(txt), ref)
                        rows.append({'font': r['slug'], 'split': r['split'], 'scheme': name, 'dpr': dpr, 'engine': eng,
                                     'seconds': round(sec, 2), 'fidelity_gate': gate, **m})
                    print(r['slug'], eng, '%.0fs' % (time.time() - t),
                          {f'{x["scheme"]}@{x["dpr"]}': (x['cer'], x['base_letter_recovery'])
                           for x in rows[-len(meta):] if x['dpr'] == dprs[0]}, flush=True)
            except Exception as exc:
                rows.append({'font': r['slug'], 'split': r['split'], 'error': repr(exc), 'tb': traceback.format_exc()[-1500:]})
                print('ERROR', r['slug'], exc, flush=True)
    out = RESULTS / out_name
    cfg = {'fonts': [f['slug'] for f in fonts], 'dprs': list(dprs), 'text': 'news set (self-written)',
           'size_px': 18, 'width_px': 720, 'jitters_em': list(jitters),
           'engines': {'tesseract-vie': 'tesseract.js 5.1.1, tessdata vie (sha256 112f6fd1...)',
                       'rapidocr-ppocr': 'rapidocr_onnxruntime default PP-OCR ch/en models'},
           'human_readability': 'not run (no human data)'}
    out.write_text(json.dumps({'config': cfg, 'environment': environment(), 'rows': rows, 'summary': summarise(rows)},
                              ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print('wrote', out)


def summarise(rows):
    out = {}
    for x in rows:
        if 'error' in x:
            continue
        k = '%s|%s|%s|dpr%s' % (x['split'], x['engine'], x['scheme'], x['dpr'])
        out.setdefault(k, []).append((x['cer'], x['base_letter_recovery'], x['wer']))
    return {k: {'n': len(v), 'cer_mean': round(float(np.mean([a for a, _, _ in v])), 4),
                'base_letter_recovery_mean': round(float(np.mean([b for _, b, _ in v])), 4),
                'wer_mean': round(float(np.mean([c for _, _, c in v])), 4)} for k, v in sorted(out.items())}


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--fonts', type=int, default=3)
    ap.add_argument('--dprs', default='1,2')
    ap.add_argument('--jitters', help='comma-separated jitter amplitudes (em); with --sweep only these + plain')
    ap.add_argument('--sweep', action='store_true', help='plain + jitter rows only, written to vision_sweep.json')
    a = ap.parse_args()
    j = tuple(float(x) for x in a.jitters.split(',')) if a.jitters else JITTERS
    run(a.fonts, tuple(float(x) for x in a.dprs.split(',')), j, base=not a.sweep,
        out_name='vision_sweep.json' if a.sweep else 'vision_ocr.json')
