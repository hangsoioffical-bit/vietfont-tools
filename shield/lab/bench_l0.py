"""H1: text-layer extraction (T0) from Shield HTML and PDF output, with a chance level.

    python -m shield.lab.bench_l0 [--fonts K]

Extractors: HTML text nodes (parser, ARIA ignored), Chromium `innerText` of the rendered page (what
select-all + copy returns, bidi/zero-width resolved by the browser), pdftotext (poppler), PyMuPDF get_text.
Metrics: character recovery (1 - CER, edit distance), word recovery, and the chance level = recovery of the
same extracted characters shuffled within each paragraph (keeps length and letter distribution, destroys
information). Excess over chance is what an extractor really learned. Output: shield/results/l0_extraction.json
"""
from __future__ import annotations

import argparse
import json
import random
import subprocess
import tempfile
import time
from pathlib import Path

from shield.core import html as shtml
from shield.core.keys import derive, drbg
from shield.core.pdf import PdfLayoutOptions, write_pdf
from shield.core.protect import ProtectOptions, protect
from shield.lab import attacks, baselines, metrics
from shield.lab.bench_core import environment, texts
from shield.lab.browser import Browser
from shield.lab.fonts import DATA, cached_source
from shield.lab.manifest import load as load_manifest

RESULTS = Path(__file__).resolve().parents[1] / 'results'
SEED = b'vfe-shield-bench-l0-2026-12-10'


def _chance(pred, ref, seed):
    rnd = random.Random(seed)
    out = []
    for p in pred:
        chars = [c for c in p if not c.isspace()]
        rnd.shuffle(chars)
        it = iter(chars)
        out.append(''.join(c if c.isspace() else next(it) for c in p))
    return metrics.recovery(out, ref)


def _score(pred, ref, seed):
    m = metrics.recovery(pred, ref)
    c = _chance(pred, ref, seed)
    return {'char_recovery': m['char_recovery'], 'word_recovery': m['word_recovery'],
            'chance_char_recovery': c['char_recovery'], 'chance_word_recovery': c['word_recovery'],
            'excess_char_over_chance': round(m['char_recovery'] - c['char_recovery'], 4)}


def _pdf_texts(data):
    import pymupdf
    with tempfile.TemporaryDirectory(dir=DATA / 'scratch') as d:
        p = Path(d) / 'x.pdf'
        p.write_bytes(data)
        r = subprocess.run(['pdftotext', '-enc', 'UTF-8', str(p), '-'], capture_output=True, timeout=120)
        ptt = r.stdout.decode('utf-8', 'replace') if r.returncode == 0 else ''
    doc = pymupdf.open(stream=data, filetype='pdf')
    mu = '\n'.join(pg.get_text() for pg in doc)
    return ptt, mu


def run(k=3):
    fonts = load_manifest(split='dev')[:k] + load_manifest(split='heldout')[:k]
    attack_txt = texts()[0]
    ref_joined = [' '.join(attack_txt)]
    rows = []
    schemes = [('B0-plain', 'base', None), ('B1-sansai', 'base', None), ('B2-shuffle', 'base', None),
               ('S-remap', 'opt', ProtectOptions(mode='remap')), ('S-unit', 'opt', ProtectOptions(mode='unit')),
               ('S-fragment', 'opt', ProtectOptions(mode='fragment')),
               ('S-unit-decoy', 'opt', ProtectOptions(mode='unit', codes='decoy')),
               ('S-fragment-decoy', 'opt', ProtectOptions(mode='fragment', codes='decoy'))]
    with Browser() as br:
        for r in fonts:
            src = cached_source(r['path'])
            for name, kind, opts in schemes:
                t = time.time()
                key = derive(SEED, r['slug'], name)
                if kind == 'base':
                    doc = baselines.BASELINES[name](src, attack_txt, key=key)
                    codes = doc.encode()
                else:
                    doc = protect(src, attack_txt, opts, key=key)
                    codes = doc.encode(homophone_rng=drbg(key, 'h'))
                page = shtml.page(doc, codes)
                row = {'font': r['slug'], 'split': r['split'], 'scheme': name}
                row['html_dom'] = _score(attacks.l0_dom(page, aria=False), attack_txt, 1)
                _, inner = br.render(page, width=752, scale=1.0, js='document.body.innerText')
                row['chromium_innerText'] = _score([' '.join((inner or '').split())], ref_joined, 2)
                if name.startswith('S-') and opts.mode != 'remap':
                    for tu in (None, 'decoy'):
                        pdf = write_pdf(doc, options=PdfLayoutOptions(tounicode=tu), decoy_rng=drbg(key, 'decoy'))
                        ptt, mu = _pdf_texts(pdf.data)
                        tag = 'pdf' if tu is None else 'pdf_decoy_tounicode'
                        row[tag + '_pdftotext'] = _score([' '.join(ptt.split())], ref_joined, 3)
                        row[tag + '_pymupdf'] = _score([' '.join(mu.split())], ref_joined, 4)
                row['seconds'] = round(time.time() - t, 2)
                rows.append(row)
                print(r['slug'], name, {kk: v['char_recovery'] for kk, v in row.items() if isinstance(v, dict)},
                      flush=True)
    out = RESULTS / 'l0_extraction.json'
    out.write_text(json.dumps({'config': {'fonts': [f['slug'] for f in fonts], 'text': 'core attack text'},
                               'environment': environment(), 'rows': rows}, ensure_ascii=False, indent=1,
                              default=str), encoding='utf-8')
    print('wrote', out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--fonts', type=int, default=3)
    a = ap.parse_args()
    run(a.fonts)
