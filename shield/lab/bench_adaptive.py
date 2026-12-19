"""Adaptive strategy router over the whole font manifest.

    python -m shield.lab.bench_adaptive [--profile default|strict] [--limit N] [--routing production|research]
                                        [--chromium]
                                        [--objective protection|fidelity|size]

For every manifest font: adaptive.choose() on the core gate text (news + first tech + first mixed paragraph,
the same text the core benchmark gates on), objective 'protection'. Reports the chosen strategy and every
attempt (each attempt gates the build it returns, REMEDIATION-LOG A3); `--objective fidelity` gates every
candidate. Output:
shield/results/adaptive_<profile>.json for the research routing (fragment-3 -> fragment-2 -> unit -> remap,
experimental opt-in), shield/results/adaptive_production_<profile>.json for the production routing (remap ->
unit, S-01). `--chromium` adds the Chromium release check at fidelity.RELEASE_WIDTHS.
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from collections import Counter
from pathlib import Path

from shield import adaptive
from shield.core import fidelity
from shield.core.keys import derive
from shield.lab.bench_core import environment, texts
from shield.lab.fonts import cached_source
from shield.lab.manifest import load as load_manifest

RESULTS = Path(__file__).resolve().parents[1] / 'results'
SEED = b'vfe-shield-bench-adaptive-2026-12-10'


def run(profile='default', limit=None, routing='research', chromium=False, objective='protection'):
    fonts = load_manifest()[:limit] if limit else load_manifest()
    _, gate_txt, _, _ = texts()
    experimental = routing == 'research'
    names = adaptive.RESEARCH if experimental else adaptive.PRODUCTION
    widths = fidelity.RELEASE_WIDTHS if chromium else ()
    br = None
    if chromium:
        from shield.lab.browser import Browser
        br = Browser().__enter__()
    rows = []
    try:
        for r in fonts:
            t = time.time()
            base = {'font': r['slug'], 'split': r['split'], 'category': r['category'], 'format': r['format']}
            try:
                src = cached_source(r['path'])
                plan = adaptive.choose(src, gate_txt, profile=profile, key=derive(SEED, r['slug']), objective=objective,
                                       with_profile=False, experimental=experimental, candidates=names,
                                       chromium_widths=widths, browser=br)
                rows.append(dict(base, strategy=plan.strategy, attempts=plan.attempts,
                                 returned_font_sha256=plan.gate.stats['font_sha256'],
                                 seconds=round(time.time() - t, 1)))
            except Exception as exc:
                rows.append(dict(base, strategy=None, error='%s: %s' % (type(exc).__name__, str(exc)[:300]),
                                 attempts=getattr(exc, 'details', {}).get('attempts'),
                                 tb=traceback.format_exc()[-800:]))
            print(r['split'], r['slug'], rows[-1]['strategy'], '%.0fs' % (time.time() - t), flush=True)
    finally:
        if br is not None:
            br.__exit__(None, None, None)
    summary = {}
    for split in ('dev', 'heldout'):
        c = Counter(str(x['strategy']) for x in rows if x['split'] == split)
        summary[split] = dict(c)
    out = RESULTS / (('adaptive_%s.json' if experimental else 'adaptive_production_%s.json') % profile)
    out.write_text(json.dumps({'config': {'profile': profile, 'objective': objective, 'routing': routing,
                                          'candidates': list(names), 'sizes': [14, 18, 32],
                                          'gate': 'fidelity.release_check', 'chromium_widths': list(widths)},
                               'environment': environment(), 'summary': summary, 'rows': rows},
                              ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print('wrote', out, summary)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--profile', default='default', choices=['default', 'strict'])
    ap.add_argument('--limit', type=int)
    ap.add_argument('--routing', default='research', choices=['production', 'research'])
    ap.add_argument('--chromium', action='store_true')
    ap.add_argument('--objective', default='protection', choices=['protection', 'fidelity', 'size'],
                    help='fidelity/size gate every candidate (all attempts recorded)')
    a = ap.parse_args()
    run(a.profile, a.limit, a.routing, a.chromium, a.objective)
