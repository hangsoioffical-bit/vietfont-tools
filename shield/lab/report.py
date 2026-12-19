"""Markdown tables for BENCHMARK-REPORT.md, computed only from shield/results/*.json.

    python -m shield.lab.report > shield/results/report_tables.md
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

R = Path(__file__).resolve().parents[1] / 'results'


def _load(name):
    p = R / name
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None


def _f(v, nd=3):
    if v is None:
        return '-'
    if isinstance(v, float):
        return ('%.' + str(nd) + 'f') % v
    return str(v)


def _pct(v):
    return '-' if v is None else '%.1f%%' % (100 * v)


def _m(agg, key='mean'):
    return None if not agg else agg.get(key)


def table(head, rows):
    out = ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)]
    out += ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows]
    return '\n'.join(out)


def core():
    d = _load('core_bench.json')
    if not d:
        return '(core_bench.json missing)'
    S = d['summary']
    out = []
    schemes = ['B0-plain', 'B1-sansai', 'B2-shuffle', 'S-remap', 'S-unit', 'S-fragment']
    for att, label in (('L0_dom', 'L0 DOM text'), ('L1_glyph', 'L1 per-glyph, base font known'),
                       ('L2_compose', 'L2 compose, base font known'), ('L2_bank', 'L2 font bank, base font unknown'),
                       ('L2_freq', 'L2 frequency analysis, no rendering')):
        rows = []
        for sc in schemes:
            cells = [sc]
            for g in ('dev', 'heldout', 'heldout_clean'):
                a = S.get(g, {}).get(sc, {}).get(att)
                cells.append('-' if not a else '%s (n=%d, min %s, max %s)' % (_pct(a['mean']), a['n'], _pct(a['min']), _pct(a['max'])))
            rows.append(cells)
        out.append('**%s** - mean character recovery over fonts\n\n' % label +
                   table(['scheme', 'dev', 'held-out', 'held-out w/o probe fonts'], rows))
    rows = []
    for sc in schemes:
        cells = [sc]
        for g in ('dev', 'heldout'):
            s = S.get(g, {}).get(sc, {})
            cells += [_pct(_m(s.get('ft_default_pass'))), _pct(_m(s.get('ft_strict_pass'))),
                      _pct(_m(s.get('chromium_default_pass'))), _f(_m(s.get('chromium_blur_max', {}), 'median'), 1)]
        rows.append(cells)
    out.append('**Fidelity** (pass rate over fonts; FT = FreeType/HarfBuzz at 14/18/32 px on the gate text; Chromium '
               '= headless Chromium at 18 px, first gate paragraph; glyph modes vs. unhinted original)\n\n' +
               table(['scheme', 'dev FT default', 'dev FT strict', 'dev Chromium default', 'dev Chromium median worst blur',
                      'held FT default', 'held FT strict', 'held Chromium default', 'held Chromium median worst blur'], rows))
    rd = [S.get(g, {}).get('renderer_delta_blur') for g in ('dev', 'heldout')]
    out.append('Renderer delta (Chromium, hinted vs. unhinted ORIGINAL font, worst blur, median over fonts): dev %s, '
               'held-out %s' % (_f(_m(rd[0], 'median'), 1), _f(_m(rd[1], 'median'), 1)))
    rows = []
    for sc in schemes:
        cells = [sc]
        for g in ('dev', 'heldout'):
            s = S.get(g, {}).get(sc, {})
            cells += [_f(_m(s.get('woff2_bytes'), 'median'), 0), _f(_m(s.get('article_woff2'), 'median'), 0),
                      _f(_m(s.get('article_seconds'), 'median'), 2), _f(_m(s.get('article_seconds'), 'max'), 2)]
        rows.append(cells)
    out.append('**Size / time** (median over fonts; "page" = 450-word attack page; article = 1,000 words; times '
               'measured while other benchmarks ran - see scale.json for idle timings)\n\n' +
               table(['scheme', 'dev page WOFF2 B', 'dev article WOFF2 B', 'dev article s (median)', 'dev article s (max)',
                      'held page WOFF2 B', 'held article WOFF2 B', 'held article s (median)', 'held article s (max)'], rows))
    # FT default-profile failure reasons and advance errors per scheme / split
    rows = []
    for sc in schemes:
        for g in ('dev', 'heldout'):
            vs = [r['schemes'].get(sc, {}) for r in d['rows'] if r['split'] == g and not r.get('error')]
            vs = [v for v in vs if 'ft_gate' in v]
            if not vs:
                continue
            reasons = defaultdict(int)
            for v in vs:
                for f in v['ft_gate']['failures']:
                    reasons[f.split(' ')[0] + ' ' + f.split(' ')[1]] += 1
            adv = [v['ft_gate']['stats'].get('advance_err_units', 0) for v in vs]
            rows.append([sc, g, len(vs), sum(a > 0 for a in adv), sum(a > 1 for a in adv), max(adv),
                         '; '.join('%s: %d' % kv for kv in sorted(reasons.items()))])
    out.append('**FT gate details** (fonts with a non-zero line-advance error, and failure reasons under the profile '
               'the gate ran with)\n\n' + table(['scheme', 'split', 'fonts', 'adv err > 0', 'adv err > 1 unit',
                                                 'max adv err (units)', 'failure reasons (count)'], rows))
    rg = _load('core_regate.json')
    if rg:
        rows, changed = [], []
        for sc in schemes:
            for g in ('dev', 'heldout'):
                vs = [(r['slug'], r['schemes'][sc]) for r in rg['rows'] if r['split'] == g and sc in r['schemes']]
                if not vs:
                    continue
                n = len(vs)
                rows.append([sc, g, n, '%d/%d' % (sum(v['old']['default_pass'] for _, v in vs), n),
                             '%d/%d' % (sum(v['new']['default_pass'] for _, v in vs), n),
                             '%d/%d' % (sum(v['old']['strict_pass'] for _, v in vs), n),
                             '%d/%d' % (sum(v['new']['strict_pass'] for _, v in vs), n)])
                changed += ['%s/%s %s->%s' % (s, sc, v['old']['default_pass'], v['new']['default_pass'])
                            for s, v in vs if v['old']['default_pass'] != v['new']['default_pass']]
        out.append('**FT gate after fix B3** (`core_regate.json`: same documents and keys, gate measures the shielded '
                   'line in paragraph context like the reference)\n\n' +
                   table(['scheme', 'split', 'fonts', 'FT default (as run)', 'FT default (fixed gate)',
                          'FT strict (as run)', 'FT strict (fixed gate)'], rows) +
                   '\n\nVerdicts that changed: %s' % (', '.join(changed) or 'none'))
    errs = [(r['slug'], s, v['error'][:80]) for r in d['rows'] for s, v in r['schemes'].items() if v.get('error')]
    errs += [(r['slug'], '*', r['error'][:80]) for r in d['rows'] if r.get('error')]
    out.append('Errors: %d %s' % (len(errs), '; '.join('%s/%s: %s' % e for e in errs[:12])))
    return '\n\n'.join(out)


def l0():
    d = _load('l0_extraction.json')
    if not d:
        return '(l0_extraction.json missing)'
    keys = ['html_dom', 'chromium_innerText', 'pdf_pdftotext', 'pdf_pymupdf', 'pdf_decoy_tounicode_pdftotext',
            'pdf_decoy_tounicode_pymupdf']
    agg = defaultdict(lambda: defaultdict(list))
    for r in d['rows']:
        for k in keys:
            if k in r:
                agg[(r['scheme'], r['split'])][k].append(r[k])
    rows = []
    for (sc, sp), dd in sorted(agg.items()):
        cells = [sc, sp]
        for k in keys:
            v = dd.get(k)
            if not v:
                cells.append('-')
                continue
            cells.append('%s / %s / %s' % (_pct(np.mean([x['char_recovery'] for x in v])),
                                          '%+.1f' % (100 * np.mean([x['excess_char_over_chance'] for x in v])),
                                          _pct(np.mean([x['word_recovery'] for x in v]))))
        rows.append(cells)
    return ('Cells: raw char recovery / excess over the shuffled-prediction chance level (points) / word recovery; '
            'mean over fonts.\n\n' + table(['scheme', 'split'] + keys, rows))


def vision():
    out = []
    for name in ('vision_ocr.json', 'vision_sweep.json'):
        d = _load(name)
        if not d:
            out.append('(%s missing)' % name)
            continue
        agg = defaultdict(list)
        gates = defaultdict(list)
        for r in d['rows']:
            if 'error' in r:
                continue
            agg[(r['scheme'], r['engine'], r['dpr'], r['split'])].append(r)
            if r.get('fidelity_gate'):
                gates[(r['scheme'], r['split'])].append((r['font'], json.dumps(r['fidelity_gate'], sort_keys=True)))
        rows = []
        for (sc, eng, dpr, sp), v in sorted(agg.items(), key=lambda x: (x[0][1], x[0][2], x[0][3], x[0][0])):
            g = [json.loads(v) for v in {f: v for f, v in gates.get((sc, sp), [])}.values()]
            rows.append([eng, dpr, sp, sc, _pct(np.mean([x['cer'] for x in v])),
                         _pct(np.mean([x['base_letter_recovery'] for x in v])), _pct(np.mean([x['wer'] for x in v])),
                         '-' if not g else '%d/%d' % (sum(x['default_pass'] for x in g), len(g)),
                         '-' if not g else _f(float(np.median([x['mean'] for x in g])), 2),
                         '-' if not g else _f(float(np.median([x['blur_max'] for x in g])), 1)])
        out.append('`%s`\n\n' % name + table(['engine', 'DPR', 'split', 'scheme', 'CER', 'base-letter recovery', 'WER',
                                                'FT default pass', 'FT mean (median)', 'FT blur (median)'], rows))
    return '\n\n'.join(out)


def vector():
    d = _load('trace_vector.json')
    if not d:
        return '(trace_vector.json missing)'
    agg = defaultdict(lambda: [0, 0, 0])
    for r in d['rows']:
        if 'error' in r:
            continue
        k = (r['format'], r['core_mode'], r['transform'], r['split'])
        agg[k][0] += r['correct']
        agg[k][1] += 1
        agg[k][2] += int(bool(r['accused']) and not r['correct'])
    rows = [[f, cm, t, sp, '%d/%d' % (a, n), w] for (f, cm, t, sp), (a, n, w) in sorted(agg.items())]
    out = table(['format', 'core mode', 'transform', 'split', 'copy identified', 'wrong accusations'], rows)
    d2 = _load('trace_vector_pages.json')
    if d2:
        agg = defaultdict(lambda: [0, 0, 0, [], [], []])
        for r in d2['rows']:
            if 'error' in r:
                continue
            k = (r['transform'], r['channels'], r['split'])
            agg[k][0] += r['correct']
            agg[k][1] += 1
            agg[k][2] += int(r['decision'] != 'insufficient evidence' and not r['correct'])
            agg[k][3].append(r['glyph_observed'] / max(1, r['glyph_total']))
            agg[k][4].append(r['layout_observed'] / max(1, r['layout_total']))
            agg[k][5].append(r['top_z'] or 0)
        rows = [[t, c, sp, '%d/%d' % (a, n), w, _pct(float(np.mean(f))) if 'glyph' in c else '-',
                 _pct(float(np.mean(g))) if 'layout' in c else '-', _f(float(np.median(z)), 1)]
                for (t, c, sp), (a, n, w, f, g, z) in sorted(agg.items())]
        out += '\n\nMulti-page PDF (`trace_vector_pages.json`, ~1,000 words, 2 pages, glyph + layout channels):\n\n' + \
            table(['transform', 'channels used', 'split', 'copy identified', 'wrong', 'glyph positions observed',
                   'layout slots observed', 'median z'], rows)
    return out


def raster():
    d = _load('trace_raster.json')
    if not d:
        return '(trace_raster.json missing)'
    rep = _load('trace_raster_repair.json')
    repaired = []
    if rep:
        failed = {r['font'] for r in d['rows'] if 'error' in r}
        redo = {r['font'] for r in rep['rows'] if 'error' not in r} & failed
        repaired = sorted(redo)
        d = {'rows': [r for r in d['rows'] if r['font'] not in redo] + [r for r in rep['rows'] if r['font'] in redo]}
    agg = defaultdict(list)
    nulls = defaultdict(list)
    inn_trials = inn_exceed = 0
    for r in d['rows']:
        if 'error' in r:
            continue
        if r['condition'].startswith('NULL'):
            nulls[(r['condition'], r['split'])].append(r)
        else:
            agg[(r['condition'], r['dpr'], r['split'])].append(r)
        if r.get('null'):
            inn_trials += r['null']['innocent_trials']
            inn_exceed += r['null']['innocent_exceed_threshold']
    rows = []
    for (c, dpr, sp), v in sorted(agg.items(), key=lambda x: (x[0][0], x[0][1], x[0][2])):
        rows.append([c, dpr, sp, '%d/%d' % (sum(x['correct'] for x in v), len(v)),
                     sum(1 for x in v if x['accused'] and not x['correct']),
                     _pct(float(np.median([x['ber'] for x in v if x['ber'] is not None]))) if any(x['ber'] is not None for x in v) else '-',
                     _f(float(np.median([x['top_z'] for x in v if x['top_z'] is not None])), 1) if any(x['top_z'] is not None for x in v) else '-',
                     _f(float(np.median([x['observed'] / x['n_positions'] for x in v])), 2),
                     _f(float(np.median([x['seconds'] for x in v])), 1)])
    out = table(['condition', 'DPR', 'split', 'copy identified', 'wrong accusations', 'median BER', 'median z',
                 'share of positions observed', 'median s'], rows)
    nr = [[c, sp, len(v), sum(1 for x in v if x['accused'])] for (c, sp), v in sorted(nulls.items())]
    out += '\n\nNull observations (a copy must never be accused):\n\n' + table(['null', 'split', 'trials', 'accusations'], nr)
    out += '\n\nInnocent-codeword check: %d innocent codewords scored against the real observations, %d at or above ' \
           'the accusation threshold (per-copy threshold eps = alpha / copies).' % (inn_trials, inn_exceed)
    errs = sorted({r['font'] for r in d['rows'] if 'error' in r})
    out += '\n\nFonts with a run error (rows missing): %s. Re-run after a capture error and merged: %s.' % (
        ', '.join(errs) or 'none', ', '.join(repaired) or 'none')
    return out


def printscan():
    out = []
    for name in sorted(p.name for p in R.glob('trace_print_amp*.json')):
        d = _load(name)
        agg = defaultdict(list)
        errs = 0
        for r in d['rows']:
            if 'error' in r:
                errs += 1
                continue
            agg[(r.get('config', 'glyph'), r['condition'], r['pages_used'], r['split'])].append(r)
        rows = []
        for (cfg, c, pg, sp), v in sorted(agg.items()):
            gb = [x.get('glyph_ber', x.get('ber')) for x in v if x.get('glyph_ber', x.get('ber')) is not None]
            lb = [x['layout_ber'] for x in v if x.get('layout_ber') is not None]
            rows.append([cfg, c, pg, sp, '%d/%d' % (sum(x['correct'] for x in v), len(v)),
                         sum(1 for x in v if x['accused'] and not x['correct']),
                         _pct(float(np.median(gb))) if gb else '-', _pct(float(np.median(lb))) if lb else '-',
                         _f(float(np.median([x['top_z'] for x in v if x['top_z'] is not None])), 1)])
        nulls = [r['null'] for r in d['rows'] if r.get('null')]
        null_line = ('Innocent codewords scored against the real observations: %d, at or above the per-copy '
                     'threshold: %d, largest innocent z %.2f.' % (
                         sum(x['innocent_trials'] for x in nulls), sum(x['innocent_exceed_threshold'] for x in nulls),
                         max(x['innocent_max_z'] for x in nulls))) if nulls else 'No innocent-codeword check recorded.'
        out.append('`%s` (SIMULATED print-scan; errors: %d)\n\n' % (name, errs) +
                   table(['channels', 'condition', 'pages used', 'split', 'copy identified', 'wrong', 'glyph BER',
                          'layout BER', 'median z'], rows) + '\n\n' + null_line)
    return '\n\n'.join(out) if out else '(no print results)'


def tardos():
    out = []
    for name in ('trace_tardos_real_capacity.json', 'trace_tardos_average.json', 'trace_tardos.json'):
        d = _load(name)
        if not d:
            out.append('(%s missing)' % name)
            continue
        rows = []
        fa = sum(r['false_accusations'] for r in d['rows'])
        tests = sum(r['innocent_tests'] for r in d['rows'])
        mz = max(r['max_innocent_z'] for r in d['rows'])
        by = defaultdict(dict)
        for r in d['rows']:
            by[(r['n'], r['channel_flip'])][(r['colluders'], r['strategy'])] = r['catch_rate']
        strategies = [x for x in ['majority', 'minority', 'random', 'interleave', 'all0', 'average']
                      if any(r['strategy'] == x for r in d['rows'])]
        cs = sorted({r['colluders'] for r in d['rows']})
        for (n, fl), m in sorted(by.items()):
            for c in cs:
                cells = [n, fl, c] + ['-' if m.get((c, s)) is None else _pct(m.get((c, s))) for s in strategies]
                if any(x != '-' for x in cells[3:]):
                    rows.append(cells)
        out.append('`%s`: catch rate = share of trials with at least one colluder accused (1,000 users, 200 trials '
                   'per cell; c = 1 is a single leaker). False accusations over all cells: %d in %d innocent tests; '
                   'largest innocent z: %.2f.\n\n' % (name, fa, tests, mz) +
                   table(['code length n', 'channel flip', 'colluders c'] + strategies, rows))
    return '\n\n'.join(out)


def interaction():
    d = _load('trace_interaction.json')
    if not d:
        return '(trace_interaction.json missing)'
    agg = defaultdict(list)
    for r in d['rows']:
        agg[(r['mode'], r['amplitude_em'], r['split'])].append(r)
    rows = []
    for (m, a, sp), v in sorted(agg.items(), key=lambda x: (x[0][0], x[0][1] or 0, x[0][2])):
        rows.append([m, a or 'none', sp, _pct(float(np.mean([x['L1'] for x in v]))),
                     _pct(float(np.mean([x['L2_compose'] for x in v]))),
                     '%d/%d' % (sum(x['ft_default'] for x in v), len(v)), '%d/%d' % (sum(x['ft_strict'] for x in v), len(v)),
                     _f(float(np.median([x['ft_worst']['mean'] for x in v])), 2),
                     _f(float(np.median([x['ft_worst']['blur_max'] for x in v])), 1),
                     _f(float(np.median([x['woff2'] for x in v])), 0)])
    return table(['core mode', 'Trace amplitude (em)', 'split', 'L1 recovery', 'L2 compose recovery', 'FT default pass',
                  'FT strict pass', 'FT mean (median)', 'FT blur (median)', 'WOFF2 B (median)'], rows)


def interaction_raster():
    d = _load('trace_raster_fragment.json')
    if not d:
        return '(trace_raster_fragment.json missing)'
    agg = defaultdict(list)
    errs = sorted({r['font'] for r in d['rows'] if 'error' in r})
    for r in d['rows']:
        if 'error' not in r:
            agg[(r['condition'], r['dpr'], r['split'])].append(r)
    rows = [[c, dpr, sp, '%d/%d' % (sum(x['correct'] for x in v), len(v)),
             sum(1 for x in v if x['accused'] and not x['correct']),
             _pct(float(np.median([x['ber'] for x in v]))), _f(float(np.median([x['top_z'] for x in v])), 1)]
            for (c, dpr, sp), v in sorted(agg.items())]
    return ('Raster decoding with Core in FRAGMENT mode (Trace variants applied to every fragment piece):\n\n' +
            table(['condition', 'DPR', 'split', 'copy identified', 'wrong accusations', 'median BER', 'median z'], rows) +
            '\n\nFonts with a run error: %s' % (', '.join(errs) or 'none'))


def crossmedia():
    d = _load('trace_crossmedia.json')
    if not d:
        return '(trace_crossmedia.json missing)'
    rows = []
    for r in d['rows']:
        if 'error' in r:
            rows.append([r['font'], r['split'], 'ERROR', r['error'][:60], '', '', '', ''])
            continue
        if r['channel'] == 'L0_pymupdf_text':
            rows.append([r['font'], r['split'], 'L0 text layer (PyMuPDF)', '-', _pct(r['char_recovery']),
                         _pct(r['word_recovery']), '-', '-'])
        else:
            rows.append([r['font'], r['split'], r['channel'] + (' %d dpi' % r['dpi'] if r.get('dpi') else ''),
                         r['decision'] + ('' if r['correct'] else ' (WRONG)'), '-', '-', _pct(r['ber']), r['top_z']])
    return ('HTML copy -> browser print-to-PDF (%s) -> L0 / vector / MuPDF page renders:\n\n' % d['config']['print'] +
            table(['font', 'split', 'channel', 'decision', 'char recovery', 'word recovery', 'BER', 'z'], rows))


def confirm():
    """Confirmation subsets re-run on the final code vs. the main runs (whose processes started before start-time
    provenance existed). Codewords differ between runs (EXPERIMENT-LOG P1): decisions are compared, BER shown."""
    out = []
    for main, conf, keys in (('trace_raster.json', 'trace_raster_confirm.json', ('font', 'condition', 'dpr')),
                             ('trace_print_amp0.001.json', 'trace_print_confirm.json',
                              ('font', 'config', 'condition', 'seed', 'pages_used'))):
        a, b = _load(main), _load(conf)
        if not a or not b:
            out.append('(%s or %s missing)' % (main, conf))
            continue
        am = {tuple(r.get(k) for k in keys): r for r in a['rows'] if 'error' not in r}
        same = diff = 0
        lines = []
        for r in b['rows']:
            if 'error' in r:
                lines.append(['ERROR', r.get('font'), r.get('error', '')[:60], '', ''])
                continue
            o = am.get(tuple(r.get(k) for k in keys))
            if o is None:
                continue
            if (o['decision'], o.get('correct')) == (r['decision'], r.get('correct')):
                same += 1
            else:
                diff += 1
                ber = 'ber' if 'ber' in r else 'glyph_ber'
                lines.append([' / '.join(str(r.get(k)) for k in keys), o['decision'], r['decision'],
                              o.get(ber), r.get(ber)])
        out.append('`%s` vs. `%s`: %d rows with the same decision, %d different%s' % (
            conf, main, same, diff, (':\n\n' + table(['row', 'main run', 'confirmation', 'BER main', 'BER confirm'], lines))
            if lines else '.'))
    a, b = _load('trace_tardos_real_capacity.json'), _load('trace_tardos_real_capacity_rerun.json')
    if a and b:
        same = sum(1 for x, y in zip(a['rows'], b['rows']) if x == y)
        out.append('`trace_tardos_real_capacity_rerun.json` (final code, same fixed seed) vs. the original: %d of %d '
                   'rows identical (the Monte Carlo is deterministic).' % (same, max(len(a['rows']), len(b['rows']))))
    else:
        out.append('(trace_tardos_real_capacity_rerun.json missing)')
    return '\n\n'.join(out)


def ablation():
    d = _load('trace_raster_ablation.json')
    if not d:
        return '(trace_raster_ablation.json missing)'
    agg = defaultdict(list)
    for r in d['rows']:
        if 'error' not in r:
            agg[(r['ablation'], r['condition'], r['dpr'])].append(r)
    order = list(d['config']['ablations'])
    rows = [[ab, c, dpr, '%d/%d' % (sum(x['correct'] for x in v), len(v)),
             _pct(float(np.median([x['ber'] for x in v if x['ber'] is not None]))) if any(x['ber'] is not None for x in v) else '-',
             _f(float(np.median([x['top_z'] or 0 for x in v])), 1)]
            for (ab, c, dpr), v in sorted(agg.items(), key=lambda kv: (order.index(kv[0][0]), kv[0][1], kv[0][2]))]
    errs = sum(1 for r in d['rows'] if 'error' in r)
    return ('Raster decoder ablation (dev fonts only, unit mode, amplitude %s em; same captures for every variant; '
            'errors: %d)\n\n' % (d['config']['amplitude_em'], errs) +
            table(['decoder variant', 'condition', 'DPR', 'copy identified', 'median BER', 'median z'], rows))


def adaptive_():
    d = _load('adaptive_default.json')
    if not d:
        return '(adaptive_default.json missing)'
    none = [r['font'] for r in d['rows'] if r.get('strategy') is None]
    out = ['`adaptive_default.json` (objective = protection, profile default): chosen strategy per split: %s; '
           'no strategy passed (fail closed): %s' % (json.dumps(d['summary']), ', '.join(none) or 'none')]
    rows = []
    for r in d['rows']:
        if r.get('strategy') in ('fragment-3', None):
            continue
        fails = ['%s: %s' % (a['strategy'], ', '.join(a['failures'])) for a in (r.get('attempts') or [])
                 if not a.get('passed')]
        rows.append([r['font'], r['split'], r['category'], str(r.get('strategy')), '; '.join(fails)])
    if rows:
        out.append('Fonts where the first candidate (fragment-3) failed the gate:\n\n' +
                   table(['font', 'split', 'category', 'chosen', 'failed candidates (reasons)'], rows))
    return '\n\n'.join(out)


def scale():
    d = _load('scale.json')
    if not d:
        return '(scale.json missing)'
    def g(r, k, n=2):
        return _f(r[k], n) if r.get(k) is not None else '-'
    rows = [[r['font'], r['mode'], r['words'], g(r, 'seconds'), g(r, 'cpu_seconds'), g(r, 'woff2_seconds'),
             g(r, 'woff2_cpu_seconds'), r['woff2_bytes'], r['glyphs'], r.get('process_peak_rss_mb', '-')]
            for r in d['rows'] if r['kind'] == 'protect']
    t = table(['font', 'mode', 'words', 'protect s (wall)', 'protect s (CPU)', 'WOFF2 s (wall)', 'WOFF2 s (CPU)',
               'WOFF2 B', 'glyphs', 'process peak RSS MB (cumulative)'], rows)
    rows = [[r['copies'], r['positions'], r.get('issued_in_increment', '-'), g(r, 'issue_seconds_increment', 1),
             g(r, 'issue_cpu_seconds_increment', 1), g(r, 'verify_seconds'), g(r, 'verify_cpu_seconds'), r['decision'],
             r.get('process_peak_rss_mb', '-')]
            for r in d['rows'] if r['kind'] == 'trace']
    load = d.get('machine_load', {})
    return ('Machine load: start %s, end %s\n\n' % (load.get('start'), load.get('end')) + t + '\n\n' +
            table(['registered copies', 'positions', 'copies issued in step', 'issue s (step, wall)',
                   'issue s (step, CPU)', 'verify s (wall)', 'verify s (CPU)', 'decision', 'process peak RSS MB'], rows))


if __name__ == '__main__':
    for title, fn in (('Core attacks / fidelity / size (core_bench.json)', core), ('H1 extraction (l0_extraction.json)', l0),
                      ('H5 OCR (vision_*.json)', vision), ('H6 vector Trace', vector), ('H7 raster Trace', raster),
                      ('H8 print-scan (simulated)', printscan), ('H9 Tardos Monte Carlo', tardos),
                      ('H10 Core + Trace', interaction), ('H10 raster decode with fragment mode', interaction_raster),
                      ('Cross-media: print-to-PDF', crossmedia), ('Confirmation reruns on the final code', confirm),
                      ('Raster decoder ablation', ablation), ('Adaptive', adaptive_), ('H11 scale', scale)):
        print('## %s\n' % title)
        try:
            print(fn())
        except Exception as exc:
            print('(failed: %r)' % exc)
        print()
