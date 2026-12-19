"""Blind A/B visibility study kit (human readability / visibility). STATUS: NOT RUN - no human data exists.

    python -m shield.lab.study_kit build [--out DIR]       # pages + answer sheet + sealed key
    python -m shield.lab.study_kit score ANSWERS.csv KEY.json

Each trial shows two renderings of the same passage side by side (A and B, order randomised): one with the
original font and real text, one Shield output (remap, unit, fragment, a Trace copy, or a Vision jitter
probe). The participant answers which one looks different ("A", "B" or "same") and rates readability 1-5.
Scoring: per condition, the share of trials where the Shield side was identified, with a one-sided exact
binomial test against chance 1/2 (answers "same" count as not identified). No data is generated here.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import secrets
from pathlib import Path

from shield.core import html as shtml
from shield.core.keys import derive, drbg
from shield.core.protect import ProtectOptions, protect
from shield.lab import corpus
from shield.lab.fonts import DATA, cached_source
from shield.lab.manifest import load as load_manifest
from shield.trace.variants import VariantSet

CONDITIONS = {
    'remap': ProtectOptions(mode='remap'),
    'unit': ProtectOptions(mode='unit'),
    'fragment': ProtectOptions(mode='fragment'),
    'trace-weight-0.001': ProtectOptions(mode='unit', variants=VariantSet('weight', 0.001)),
    'trace-weight-0.003': ProtectOptions(mode='unit', variants=VariantSet('weight', 0.003)),
    'vision-jitter-0.016': ProtectOptions(mode='unit', variants=VariantSet('jitter', 0.016, count=1)),
}


def build(out: Path, nfonts=4, seed=None):
    seed = seed or secrets.token_bytes(32)
    out.mkdir(parents=True, exist_ok=True)
    fonts = load_manifest(split='heldout')[:nfonts]
    passages = [corpus.sets()['news'][:2], corpus.sets()['dialogue']]
    rng = drbg(seed, 'study-order')
    key, sheet = [], []
    t = 0
    for r in fonts:
        src = cached_source(r['path'])
        for pi, pars in enumerate(passages):
            for cond, opts in CONDITIONS.items():
                k = derive(seed, r['slug'], cond, pi)
                doc = protect(src, pars, opts, key=k)
                bits = drbg(k, 'bits')
                vof = (lambda a, b, c: bits.bit()) if cond.startswith('trace') else None
                shielded = shtml.page(doc, doc.encode(variant_of=vof, homophone_rng=drbg(k, 'h')), title='Passage')
                plain = shtml.reference_page('Orig', src.data, pars, size_px=18, width_px=720)
                shield_side = 'A' if rng.bit() else 'B'
                left, right = (shielded, plain) if shield_side == 'A' else (plain, shielded)
                t += 1
                trial = 'T%03d' % t
                (out / ('%s_A.html' % trial)).write_text(left, encoding='utf-8')
                (out / ('%s_B.html' % trial)).write_text(right, encoding='utf-8')
                key.append({'trial': trial, 'font': r['slug'], 'condition': cond, 'passage': pi,
                            'shield_side': shield_side})
                sheet.append({'trial': trial, 'which_looks_different(A/B/same)': '', 'readability_A(1-5)': '',
                              'readability_B(1-5)': ''})
    order = list(range(len(sheet)))
    rng.shuffle(order)
    with open(out / 'ANSWER-SHEET.csv', 'w', newline='', encoding='utf-8') as fh:
        w = csv.DictWriter(fh, fieldnames=list(sheet[0]))
        w.writeheader()
        for i in order:
            w.writerow(sheet[i])
    (out / 'KEY-do-not-show-participants.json').write_text(json.dumps(key, indent=1), encoding='utf-8')
    (out / 'README.txt').write_text(
        'Blind A/B study. Open Txxx_A.html and Txxx_B.html side by side at 100% zoom on the same screen.\n'
        'For each trial fill ANSWER-SHEET.csv: which side looks different (A, B or same), readability 1-5.\n'
        'Do not open KEY-do-not-show-participants.json before scoring.\n'
        'Score: python -m shield.lab.study_kit score ANSWER-SHEET.csv KEY-do-not-show-participants.json\n',
        encoding='utf-8')
    return out


def _binom_tail(k, n, p=0.5):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k, n + 1))


def score(answers_csv, key_json):
    key = {x['trial']: x for x in json.loads(Path(key_json).read_text(encoding='utf-8'))}
    per = {}
    with open(answers_csv, encoding='utf-8') as fh:
        for row in csv.DictReader(fh):
            k = key.get(row['trial'])
            ans = (row.get('which_looks_different(A/B/same)') or '').strip().upper()
            if not k or not ans:
                continue
            d = per.setdefault(k['condition'], {'n': 0, 'identified': 0})
            d['n'] += 1
            d['identified'] += int(ans == k['shield_side'])
    for c, d in per.items():
        d['rate'] = d['identified'] / d['n'] if d['n'] else None
        d['p_value_vs_chance'] = _binom_tail(d['identified'], d['n']) if d['n'] else None
    return per


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    b.add_argument('--out', default=str(DATA / 'study_kit'))
    s = sub.add_parser('score')
    s.add_argument('answers')
    s.add_argument('key')
    a = ap.parse_args()
    if a.cmd == 'build':
        print('kit written to', build(Path(a.out)))
    else:
        print(json.dumps(score(a.answers, a.key), indent=1))
