"""Core HTML benchmark: extraction attacks L0-L2, fidelity (FreeType + Chromium), size and time, per font.

    python -m shield.lab.bench_core [--limit N] [--split dev|heldout] [--no-chromium] [--out FILE]

Writes shield/results/core_bench.json (config, environment, per-font rows, summaries).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import traceback
from pathlib import Path

import numpy as np

from shield.core import fidelity, html as shtml
from shield.core.builder import strip_hinting
from shield.core.fragment import FragmentConfig
from shield.core.keys import derive, drbg
from shield.core.protect import ProtectOptions, protect
from shield.lab import attacks, baselines, corpus, freq, metrics
from shield.lab.fonts import PROBE_FONTS, cached_source
from shield.lab.manifest import load as load_manifest

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'shield' / 'results'
SEED = b'vfe-shield-bench-core-2026-12-10'
SCHEMES = ['B0-plain', 'B1-sansai', 'B2-shuffle', 'S-remap', 'S-unit', 'S-fragment']
# extra scheme (not in the default run): the Adaptive fallback 'fragment-2' (2 pieces, larger clearance)
EXTRA_SCHEMES = {'S-fragment2': lambda: ProtectOptions(mode='fragment',
                                                       fragment=FragmentConfig(pieces=2, clearance_em=0.035))}
GLYPH_OUTLINE_SCHEMES = {'B1-sansai', 'S-unit', 'S-fragment', 'S-fragment2'}     # compared with the unhinted original


def _code_state():
    """Git commit, dirty flag and a sha256 over every shield/**/*.py file, taken when the benchmark process
    starts (this module is imported first by every benchmark), so a result can be tied to the exact code."""
    import hashlib
    try:
        commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
        dirty = bool(subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no', 'shield'], cwd=ROOT, capture_output=True,
                                    text=True).stdout.strip())
    except Exception:
        commit, dirty = None, None
    h = hashlib.sha256()
    files = {}
    for f in sorted((ROOT / 'shield').rglob('*.py')):
        rel = str(f.relative_to(ROOT)).replace(os.sep, '/')
        data = f.read_bytes()
        h.update(rel.encode() + b'\0' + data)
        files[rel] = hashlib.sha256(data).hexdigest()[:16]
    return {'git_commit': commit, 'shield_tree_dirty': dirty, 'shield_py_sha256': h.hexdigest(),
            'shield_py_files': files, 'started': time.strftime('%Y-%m-%dT%H:%M:%S')}


_START = _code_state()


def environment():
    def ver(m):
        try:
            mod = __import__(m)
            return str(getattr(mod, '__version__', '?'))
        except Exception:
            return None
    return dict(_START, python=sys.version.split()[0], platform=platform.platform(), fontTools=ver('fontTools'),
                uharfbuzz=ver('uharfbuzz'), numpy=ver('numpy'), time=time.strftime('%Y-%m-%dT%H:%M:%S'),
                note='git_commit / shield_tree_dirty / shield_py_sha256 / shield_py_files are taken at process '
                     'start; time = written; check with python -m shield.lab.provenance')


def make(scheme, src, pars, key):
    if scheme in baselines.BASELINES:
        t = time.perf_counter()
        doc = baselines.BASELINES[scheme](src, pars, key=key)
        doc.stats['total_s'] = round(time.perf_counter() - t, 4)
        return doc, doc.encode()
    opts = EXTRA_SCHEMES[scheme]() if scheme in EXTRA_SCHEMES else ProtectOptions(mode=scheme.split('-', 1)[1])
    t = time.perf_counter()
    doc = protect(src, pars, opts, key=key)
    doc.stats['total_s'] = round(time.perf_counter() - t, 4)
    return doc, doc.encode(homophone_rng=drbg(key, 'homophones'))


def texts():
    s = corpus.sets()
    attack = s['page'] + s['tech'] + s['mixed']
    gate = s['news'] + s['tech'][:1] + s['mixed'][:1]
    # training text for the frequency attack: Tat den after the attacked page (the page's last paragraph may
    # be a truncated chapter paragraph, so that whole paragraph is skipped), Kieu, self-written texts
    train = s['chapter'][len(s['page']):] + corpus.kieu() + s['news'] + s['dialogue'] + s['short']
    return attack, gate, train, s['article1000']


def run(limit=None, split=None, chromium=True, out=None, freq_fonts=3, schemes=SCHEMES, slugs=None):
    attack_txt, gate_txt, train_txt, article = texts()
    fonts = load_manifest(split=split)
    if slugs:
        fonts = [r for r in fonts if r['slug'] in slugs]
    if limit:
        fonts = fonts[:limit]
    dev_all = load_manifest(split='dev')
    config = {'seed': SEED.decode(), 'schemes': schemes, 'font_selection': sorted(slugs) if slugs else 'all',
              'attack_words': corpus.words(attack_txt),
              'gate_words': corpus.words(gate_txt), 'article_words': corpus.words(article),
              'gate_sizes_ft': [14, 18, 32], 'chromium_size_px': 18, 'template_px': 24, 'bank_px': 32,
              'gate_profiles': fidelity.PROFILES, 'freq_attack_fonts_per_split': freq_fonts,
              'bank': 'all dev-split fonts except the attacked family (leave-one-out for dev fonts)',
              'freq_training': 'Tat den after the attacked page, Truyen Kieu, self-written news/dialogue/short'}
    t_all = time.perf_counter()
    print('bank features ...', flush=True)
    bank_data = {}
    for r in dev_all:
        try:
            bank_data[r['slug']] = cached_source(r['path']).data
        except Exception as exc:
            print('bank skip', r['slug'], exc)
    model = freq.TrigramModel(train_txt)
    rows = []
    freq_done = {'dev': 0, 'heldout': 0}
    for fi, r in enumerate(fonts):
        row = {'slug': r['slug'], 'family': r['family'], 'category': r['category'], 'split': r['split'],
               'format': r['format'], 'variable': r['variable'], 'probe_font': r['slug'] in PROBE_FONTS,
               'schemes': {}}
        t_font = time.perf_counter()
        try:
            src = cached_source(r['path'])
            base = attacks.BaseTemplates(src.data, 24)
            bank = attacks.BankTemplates([d for s, d in bank_data.items() if s != r['slug']], 32)
            stripped = strip_hinting(src.data)
            do_freq = freq_done[r['split']] < freq_fonts
            if do_freq:
                freq_done[r['split']] += 1
            for scheme in schemes:
                key = derive(SEED, 'doc', r['slug'], scheme)
                res = {}
                try:
                    doc, codes = make(scheme, src, attack_txt, key)
                    page = shtml.page(doc, codes)
                    served = doc.font_bytes('sfnt')
                    ref = doc.texts
                    res['woff2_bytes'] = len(doc.font_bytes('woff2'))
                    res['time_s'] = doc.stats.get('total_s')
                    res['L0_dom'] = metrics.recovery(attacks.l0_dom(page, aria=False), ref)
                    res['L1_glyph'] = metrics.recovery(attacks.l1_glyph(page, served, base), ref)
                    pred, info = attacks.l2_compose(page, served, base)
                    res['L2_compose'] = metrics.recovery(pred, ref)
                    res['L2_compose']['distinct_units'] = info['distinct_units']
                    pred, _ = attacks.l2_bank(page, served, bank)
                    res['L2_bank'] = metrics.recovery(pred, ref)
                    if do_freq:
                        t = time.perf_counter()
                        seqs, ncls = attacks.unit_stream(page, served)
                        mp = freq.solve(seqs, ncls, model, rng=drbg(key, 'freq'))
                        res['L2_freq'] = metrics.recovery(freq.decode(seqs, mp), ref)
                        res['L2_freq'].update(classes=ncls, seconds=round(time.perf_counter() - t, 2))
                    # fidelity (FreeType engine) on the gate texts
                    gdoc, gcodes = make(scheme, src, gate_txt, derive(SEED, 'gate', r['slug'], scheme))
                    gref = stripped if scheme in GLYPH_OUTLINE_SCHEMES else src.data
                    # explicit bidi overrides / zero-width characters (B1) are resolved first: HarfBuzz does
                    # not reorder; the bidi effect on kerning is measured by the Chromium gate only
                    gcodes = [attacks.resolve_controls(c) for c in gcodes]
                    g = fidelity.gate_ft(gref, gdoc.font_bytes('sfnt'), gdoc.texts, gcodes, sizes=(14, 18, 32),
                                         limits='default')
                    res['ft_gate'] = {'stats': g.stats, 'default_pass': fidelity.passes(g, 'default'),
                                      'strict_pass': fidelity.passes(g, 'strict'), 'failures': g.failures}
                    # size / time on the 1,000-word article (Shield modes only)
                    if scheme.startswith('S-'):
                        t = time.perf_counter()
                        adoc, _ = make(scheme, src, article, derive(SEED, 'article', r['slug'], scheme))
                        res['article_1000w'] = {'seconds': round(time.perf_counter() - t, 3),
                                                'woff2_bytes': len(adoc.font_bytes('woff2')),
                                                'glyphs': adoc.glyph_count(), 'stats': adoc.stats}
                except Exception as exc:
                    res['error'] = '%s: %s' % (type(exc).__name__, exc)
                    res['traceback'] = traceback.format_exc()[-1500:]
                row['schemes'][scheme] = res
        except Exception as exc:
            row['error'] = '%s: %s' % (type(exc).__name__, exc)
        row['seconds'] = round(time.perf_counter() - t_font, 1)
        rows.append(row)
        brief = {s: (v.get('L2_compose', {}).get('char_recovery'), v.get('ft_gate', {}).get('default_pass'))
                 for s, v in row['schemes'].items()}
        print('[%d/%d] %s %s %.0fs %s' % (fi + 1, len(fonts), r['split'], r['slug'], row['seconds'], brief), flush=True)
    if chromium:
        chromium_pass(rows, fonts, gate_txt)
    result = {'config': config, 'environment': environment(), 'seconds': round(time.perf_counter() - t_all, 1),
              'rows': rows, 'summary': summarise(rows, schemes)}
    out = Path(out or RESULTS / 'core_bench.json')
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print('wrote', out)
    return result


def chromium_pass(rows, fonts, gate_txt):
    from shield.lab.browser import Browser
    with Browser() as br:
        for row, r in zip(rows, fonts):
            if row.get('error'):
                continue
            try:
                src = cached_source(r['path'])
                stripped = strip_hinting(src.data)
                ref_h = shtml.reference_page('Ref', src.data, [gate_txt[0]], size_px=18)
                ref_u = shtml.reference_page('Ref', stripped, [gate_txt[0]], size_px=18)
                d = fidelity.gate_chromium(ref_h, ref_u, browser=br)
                row['chromium_renderer_delta'] = d.stats
                for scheme in row['schemes']:
                    doc, codes = make(scheme, src, [gate_txt[0]], derive(SEED, 'chromium', r['slug'], scheme))
                    sh = shtml.page(doc, codes, size_px=18)
                    ref = ref_u if scheme in GLYPH_OUTLINE_SCHEMES else ref_h
                    g = fidelity.gate_chromium(ref, sh, browser=br, limits='default')
                    gt = fidelity.gate_chromium(ref_h, sh, browser=br, limits='default')
                    row['schemes'][scheme]['chromium_gate'] = {
                        'stats': g.stats, 'default_pass': fidelity.passes(g, 'default'),
                        'strict_pass': fidelity.passes(g, 'strict'), 'failures': g.failures,
                        'vs_hinted_original': gt.stats}
                print('chromium', r['slug'], {s: v.get('chromium_gate', {}).get('default_pass') for s, v in row['schemes'].items()}, flush=True)
            except Exception as exc:
                row['chromium_error'] = '%s: %s' % (type(exc).__name__, exc)


def _agg(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    a = np.asarray(vals, float)
    return {'n': len(a), 'mean': round(float(a.mean()), 4), 'median': round(float(np.median(a)), 4),
            'min': round(float(a.min()), 4), 'max': round(float(a.max()), 4)}


def summarise(rows, schemes=SCHEMES):
    groups = {'dev': lambda r: r['split'] == 'dev', 'heldout': lambda r: r['split'] == 'heldout',
              'heldout_clean': lambda r: r['split'] == 'heldout' and not r['probe_font']}
    out = {}
    for gname, pred in groups.items():
        rs = [r for r in rows if pred(r) and not r.get('error')]
        g = {}
        for scheme in schemes:
            vs = [r['schemes'].get(scheme, {}) for r in rs]
            vs = [v for v in vs if v and not v.get('error')]
            if not vs:
                continue
            s = {'fonts_ok': len(vs), 'errors': sum(1 for r in rs if r['schemes'].get(scheme, {}).get('error'))}
            for att in ('L0_dom', 'L1_glyph', 'L2_compose', 'L2_bank', 'L2_freq'):
                s[att] = _agg([v.get(att, {}).get('char_recovery') for v in vs if att in v])
                s[att + '_base'] = _agg([v.get(att, {}).get('base_letter_recovery') for v in vs if att in v])
            s['woff2_bytes'] = _agg([v.get('woff2_bytes') for v in vs])
            s['ft_default_pass'] = _agg([float(v['ft_gate']['default_pass']) for v in vs if 'ft_gate' in v])
            s['ft_strict_pass'] = _agg([float(v['ft_gate']['strict_pass']) for v in vs if 'ft_gate' in v])
            s['ft_blur_max'] = _agg([v['ft_gate']['stats']['worst']['blur_max'] for v in vs if 'ft_gate' in v])
            s['chromium_default_pass'] = _agg([float(v['chromium_gate']['default_pass']) for v in vs if 'chromium_gate' in v])
            s['chromium_strict_pass'] = _agg([float(v['chromium_gate']['strict_pass']) for v in vs if 'chromium_gate' in v])
            s['chromium_blur_max'] = _agg([v['chromium_gate']['stats']['worst']['blur_max'] for v in vs if 'chromium_gate' in v])
            s['chromium_mean'] = _agg([v['chromium_gate']['stats']['worst']['mean'] for v in vs if 'chromium_gate' in v])
            s['article_seconds'] = _agg([v['article_1000w']['seconds'] for v in vs if 'article_1000w' in v])
            s['article_woff2'] = _agg([v['article_1000w']['woff2_bytes'] for v in vs if 'article_1000w' in v])
            g[scheme] = s
        g['renderer_delta_blur'] = _agg([(r.get('chromium_renderer_delta') or {}).get('worst', {}).get('blur_max') for r in rs])
        out[gname] = g
    return out


def regate(src_json=None, out=None):
    """Re-run only the FreeType gate of an existing core_bench.json with the current gate code, using the same
    keys and texts (EXPERIMENT-LOG B3: the gate measured the shielded line without its paragraph context).
    Writes core_regate.json with the old and the new verdict per font and scheme."""
    _, gate_txt, _, _ = texts()
    src_json = Path(src_json or RESULTS / 'core_bench.json')
    old = json.loads(src_json.read_text(encoding='utf-8'))
    by_slug = {r['slug']: r for r in load_manifest()}
    rows = []
    t_all = time.perf_counter()
    for row in old['rows']:
        if row.get('error'):
            continue
        r = by_slug[row['slug']]
        src = cached_source(r['path'])
        stripped = strip_hinting(src.data)
        out_row = {'slug': row['slug'], 'split': row['split'], 'schemes': {}}
        for scheme, res in row['schemes'].items():
            if 'ft_gate' not in res:
                continue
            gdoc, gcodes = make(scheme, src, gate_txt, derive(SEED, 'gate', row['slug'], scheme))
            gref = stripped if scheme in GLYPH_OUTLINE_SCHEMES else src.data
            gcodes = [attacks.resolve_controls(c) for c in gcodes]
            g = fidelity.gate_ft(gref, gdoc.font_bytes('sfnt'), gdoc.texts, gcodes, sizes=(14, 18, 32),
                                 limits='default')
            out_row['schemes'][scheme] = {
                'old': {'default_pass': res['ft_gate']['default_pass'], 'strict_pass': res['ft_gate']['strict_pass'],
                        'failures': res['ft_gate']['failures'],
                        'advance_err_units': res['ft_gate']['stats'].get('advance_err_units')},
                'new': {'stats': g.stats, 'default_pass': fidelity.passes(g, 'default'),
                        'strict_pass': fidelity.passes(g, 'strict'), 'failures': g.failures}}
        rows.append(out_row)
        changed = {s: (v['old']['default_pass'], v['new']['default_pass']) for s, v in out_row['schemes'].items()
                   if v['old']['default_pass'] != v['new']['default_pass']
                   or v['old']['strict_pass'] != v['new']['strict_pass']}
        print(row['slug'], 'changed:', changed, flush=True)
    result = {'config': {'source': src_json.name, 'note': 'FT gate re-run after fix B3 (symmetric line measurement)',
                         'gate_sizes_ft': [14, 18, 32], 'gate_profiles': fidelity.PROFILES},
              'environment': environment(), 'seconds': round(time.perf_counter() - t_all, 1), 'rows': rows}
    out = Path(out or RESULTS / 'core_regate.json')
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print('wrote', out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--regate', action='store_true', help='re-run the FT gate of core_bench.json (fix B3)')
    ap.add_argument('--limit', type=int)
    ap.add_argument('--split')
    ap.add_argument('--no-chromium', action='store_true')
    ap.add_argument('--out')
    ap.add_argument('--freq-fonts', type=int, default=3)
    ap.add_argument('--schemes', help='comma-separated schemes (default: the six of the main run; extra: %s)'
                    % ', '.join(EXTRA_SCHEMES))
    ap.add_argument('--fonts', help='comma-separated font slugs (default: the whole manifest)')
    a = ap.parse_args()
    if a.regate:
        regate(out=a.out)
    else:
        run(limit=a.limit, split=a.split, chromium=not a.no_chromium, out=a.out, freq_fonts=a.freq_fonts,
            schemes=a.schemes.split(',') if a.schemes else SCHEMES, slugs=a.fonts.split(',') if a.fonts else None)
