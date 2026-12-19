"""Trace benchmarks (H6-H10).

    python -m shield.lab.bench_trace raster   [--fonts K] [--amp A]   screenshots (Chromium) -> H7
    python -m shield.lab.bench_trace print    [--fonts K] [--amp A]   PDF + simulated print-scan -> H8
    python -m shield.lab.bench_trace vector   [--fonts K]             vector channel survival -> H6
    python -m shield.lab.bench_trace tardos                           collusion Monte Carlo -> H9
    python -m shield.lab.bench_trace interaction [--fonts K]          Core + Trace together -> H10

Fonts: the first K dev and first K held-out fonts of the manifest (manifest order, fixed). Every run writes
shield/results/trace_<part>.json with config, environment and per-trial rows.
"""
from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

import numpy as np

from shield.core.keys import derive, drbg
from shield.lab import corpus, distort
from shield.lab.bench_core import environment
from shield.lab.fonts import DATA, cached_source
from shield.lab.manifest import load as load_manifest
from shield.trace import codes, raster, tracer
from shield.trace.registry import IssuerKey, Registry

RESULTS = Path(__file__).resolve().parents[1] / 'results'
SEED = 20261210
N_INNOCENT = 10000
ALPHA = 1e-6


def _fonts(k):
    dev = load_manifest(split='dev')[:k]
    held = load_manifest(split='heldout')[:k]
    return dev + held


def _setup(tag):
    run = DATA / 'runs' / ('trace_%s_%s' % (tag, time.strftime('%Y%m%d_%H%M%S')))
    run.mkdir(parents=True, exist_ok=True)
    key = IssuerKey.load_or_create(DATA / 'keys' / 'bench_issuer.json')
    reg = Registry(run / 'registry.sqlite')
    return run, key, reg


def _innocent(key, tdoc, k=N_INNOCENT):
    """Codewords of copies that were never issued (independent of every observation)."""
    p = codes.biases(key.master, tdoc.doc_id, tdoc.n, tdoc.params.tardos_t,
                     'balanced' if tdoc.code_mode == 'balanced' else 'tardos')
    X = np.stack([codes.codeword(key.master, tdoc.doc_id, 10_000_000 + i, p) for i in range(k)])
    W = (X.astype(np.float32) - p[None, :].astype(np.float32)) / np.sqrt(p * (1 - p))[None, :].astype(np.float32)
    return W, p


def _null_stats(W, p, llr, n_registered):
    y = codes.soft_bits(llr).astype(np.float32)
    S = W @ y
    V, M = codes.null_parameters(y.astype(float), p)
    thr = codes.threshold(V, M, ALPHA / n_registered)
    return {'innocent_trials': int(len(S)), 'innocent_exceed_threshold': int(np.sum(S >= thr)),
            'innocent_max_z': round(float(S.max() / max(1e-9, V ** 0.5)), 3), 'V': round(V, 2)}


def _row(rep, bits, llr, leak_idx):
    m = ~np.isnan(llr)
    c = rep.get('candidates') or [{}]
    acc = [a['copy_index'] for a in (rep.get('accused') or rep.get('indicated') or [])]
    return {'decision': rep['decision'], 'correct': acc == [leak_idx], 'accused': acc,
            'observed': int(m.sum()), 'ber': round(float(np.mean((llr[m] > 0) != (bits[m] == 1))), 4) if m.any() else None,
            'top_copy': c[0].get('copy_index'), 'top_z': c[0].get('z'), 'top_bound': c[0].get('bound_per_copy')}


# ---------------------------------------------------------------------------------------------- H7 raster
def part_raster(k, amp, conditions=None, dprs=(1.0, 1.25, 1.5), copies=10, leak=3, only=None, tag='raster',
                core_mode='unit', nulls=True):
    from shield.core import html as shtml
    from shield.lab.browser import Browser
    run, key, reg = _setup('raster')
    conditions = conditions or distort.SCREEN
    pars = corpus.sets()['page']
    rows = []
    fonts = [r for r in _fonts(k) if not only or r['slug'] in only]
    with Browser() as br:
        for r in fonts:
            t0 = time.time()
            try:
                src = cached_source(r['path'])
                td = tracer.register_document(reg, key, src, pars, tracer.TraceParams(core_mode=core_mode, amplitude_em=amp))
                cps = [tracer.issue_copy(reg, key, td, 'recipient-%02d' % i) for i in range(copies)]
                W, p = _innocent(key, td)
                width = td.params.width_px + 32
                for dpr in dprs:
                    shot, _ = br.render(cps[leak]['html'], width=width, scale=dpr)
                    for cond in conditions:
                        obs = distort.apply(shot, cond, seed=SEED + int(dpr * 100))
                        t = time.time()
                        llr, info = raster.extract_raster(obs, td, br)
                        rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='raster')
                        row = dict(font=r['slug'], split=r['split'], dpr=dpr, dpi=round(96 * dpr), condition=cond,
                                   n_positions=td.n, seconds=round(time.time() - t, 2),
                                   info={kk: v for kk, v in info.items() if not kk.startswith('_')},
                                   **_row(rep, cps[leak]['bits'], llr, cps[leak]['copy_index']))
                        row['null'] = _null_stats(W, p, llr, copies)
                        rows.append(row)
                        print(r['slug'], dpr, cond, row['decision'], row['correct'], 'ber', row['ber'], 'z', row['top_z'],
                              'obs', row['observed'], 'null>', row['null']['innocent_exceed_threshold'], flush=True)
                if not nulls:
                    continue
                # null observations: unmarked original page, and a copy of another document (same text/font)
                plain = shtml.reference_page('Orig', src.data, td.texts, size_px=td.params.size_px,
                                             width_px=td.params.width_px, line_height=td.params.line_height)
                shot, _ = br.render(plain, width=width, scale=1.0)
                llr, info = raster.extract_raster(shot, td, br)
                rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='raster')
                rows.append(dict(font=r['slug'], split=r['split'], dpr=1.0, condition='NULL-unmarked-original',
                                 decision=rep['decision'], accused=[a['copy_index'] for a in rep.get('accused', [])],
                                 observed=int(np.sum(~np.isnan(llr))), null=_null_stats(W, p, llr, copies)))
                td2 = tracer.register_document(reg, key, src, pars, tracer.TraceParams(core_mode=core_mode, amplitude_em=amp))
                other = tracer.issue_copy(reg, key, td2, 'other-doc')
                shot, _ = br.render(other['html'], width=width, scale=1.0)
                llr, info = raster.extract_raster(shot, td, br)
                rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='raster')
                rows.append(dict(font=r['slug'], split=r['split'], dpr=1.0, condition='NULL-foreign-marked',
                                 decision=rep['decision'], accused=[a['copy_index'] for a in rep.get('accused', [])],
                                 observed=int(np.sum(~np.isnan(llr))), null=_null_stats(W, p, llr, copies)))
                print(r['slug'], 'nulls', rows[-2]['decision'], rows[-1]['decision'], '%.0fs' % (time.time() - t0), flush=True)
            except Exception as exc:
                rows.append({'font': r['slug'], 'split': r['split'], 'error': repr(exc), 'tb': traceback.format_exc()[-1200:]})
                print('ERROR', r['slug'], exc, flush=True)
    _write(tag, {'fonts': k, 'only': only, 'amplitude_em': amp, 'conditions': conditions, 'dprs': dprs, 'copies': copies,
                      'leaked_copy': leak, 'alpha_familywise': ALPHA, 'innocent_per_observation': N_INNOCENT,
                      'text': 'Tat den page (~450 words)', 'core_mode': core_mode, 'variant_family': 'weight'}, rows)


# ------------------------------------------------------------------------------------- raster ablation
ABLATIONS = {'full': {}, 'no_line_refine': {'refine_lines': False}, 'no_blur_fit': {'blur_fit': False},
             'no_ecc': {'ecc': False}, 'no_refine_no_blur_no_ecc': {'refine_lines': False, 'blur_fit': False,
                                                                     'ecc': False}}


def part_ablation(k=3, amp=0.001, conditions=('png', 'jpeg75', 'resize0.8', 'phone'), dprs=(1.0, 1.25),
                  copies=10, leak=3):
    """Raster decoder parts switched off one at a time, dev fonts only (same screenshots for every variant)."""
    from shield.lab.browser import Browser
    run, key, reg = _setup('ablation')
    pars = corpus.sets()['page']
    rows = []
    fonts = [r for r in _fonts(k) if r['split'] == 'dev']
    with Browser() as br:
        for r in fonts:
            src = cached_source(r['path'])
            td = tracer.register_document(reg, key, src, pars, tracer.TraceParams(core_mode='unit', amplitude_em=amp))
            cps = [tracer.issue_copy(reg, key, td, 'recipient-%02d' % i) for i in range(copies)]
            for dpr in dprs:
                shot, _ = br.render(cps[leak]['html'], width=td.params.width_px + 32, scale=dpr)
                for cond in conditions:
                    obs = distort.apply(shot, cond, seed=SEED + int(dpr * 100))
                    for name, kw in ABLATIONS.items():
                        try:
                            llr, info = raster.extract_raster(obs, td, br, **kw)
                            rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='raster')
                            row = dict(font=r['slug'], split=r['split'], dpr=dpr, condition=cond, ablation=name,
                                       **_row(rep, cps[leak]['bits'], llr, cps[leak]['copy_index']))
                        except Exception as exc:
                            row = dict(font=r['slug'], split=r['split'], dpr=dpr, condition=cond, ablation=name,
                                       error=repr(exc))
                        rows.append(row)
                        print(r['slug'], dpr, cond, name, row.get('decision'), row.get('ber'), row.get('top_z'), flush=True)
    _write('raster_ablation', {'fonts': k, 'split': 'dev', 'amplitude_em': amp, 'conditions': list(conditions),
                               'dprs': list(dprs), 'ablations': ABLATIONS, 'copies': copies, 'leaked_copy': leak,
                               'alpha_familywise': ALPHA}, rows)


# ------------------------------------------------------------------------------- cross-media: print to PDF
def part_crossmedia(k=3, amp=0.001, copies=10, leak=3, dpis=(96, 150)):
    """An HTML copy saved with the browser's print-to-PDF (Chromium page.pdf, Letter, scale 1): L0 text
    extraction of that PDF, vector decoding of its text layer (Chromium writes ToUnicode = the copy's code
    points), and raster decoding of its pages rendered by MuPDF (each page decoded against the screen
    references, page evidence combined by summing LLRs)."""
    import pymupdf
    import cv2
    from shield.lab import metrics
    from shield.lab.browser import Browser
    run, key, reg = _setup('crossmedia')
    pars = corpus.sets()['page']
    rows = []
    with Browser() as br:
        for r in _fonts(k):
            t0 = time.time()
            try:
                src = cached_source(r['path'])
                td = tracer.register_document(reg, key, src, pars, tracer.TraceParams(core_mode='unit', amplitude_em=amp))
                cps = [tracer.issue_copy(reg, key, td, 'recipient-%02d' % i) for i in range(copies)]
                c = cps[leak]
                pg = br.page(width=td.params.width_px + 32)
                pg.set_content(c['html'], wait_until='load')
                pg.evaluate('document.fonts.ready.then(() => true)')
                pdf = pg.pdf(width='816px', height='1056px', print_background=False,
                             margin={'top': '40px', 'bottom': '40px', 'left': '24px', 'right': '24px'})
                pg.close()
                (run / ('%s.pdf' % r['slug'])).write_bytes(pdf)
                d = pymupdf.open(stream=pdf, filetype='pdf')
                text = '\n'.join(p.get_text() for p in d)
                base = dict(font=r['slug'], split=r['split'], pages=d.page_count, pdf_bytes=len(pdf))
                # L0 on the printed PDF: text layer against the real text
                rec = metrics.recovery([text], ['\n'.join(td.texts)])
                rows.append(dict(base, channel='L0_pymupdf_text', char_recovery=rec.get('char_recovery'),
                                 word_recovery=rec.get('word_recovery')))
                # vector: the PDF text layer read as code points
                wrapped = '<html><body><p><span aria-hidden="true">%s</span></p></body></html>' % text.replace('<', ' ')
                llr, info = tracer.extract_vector(wrapped, td)
                rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='vector')
                rows.append(dict(base, channel='vector_text_layer', info=info, **_row(rep, c['bits'], llr, c['copy_index'])))
                print(r['slug'], 'vector', rows[-1]['decision'], rows[-1]['correct'], info, flush=True)
                # raster: MuPDF renders of every page, decoded against the screen references
                for dpi in dpis:
                    tot = np.zeros(td.n)
                    seen = np.zeros(td.n, bool)
                    per_page = []
                    for pno in range(d.page_count):
                        pix = d[pno].get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
                        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)[:, :, ::-1].astype(np.float32)
                        llr_p, info_p = raster.extract_raster(img, td, br)
                        m = ~np.isnan(llr_p)
                        tot[m] += llr_p[m]
                        seen |= m
                        per_page.append({kk: v for kk, v in info_p.items() if not str(kk).startswith('_') and kk != 'ecc'})
                    llr = np.where(seen, tot, np.nan)
                    rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, channel='raster')
                    rows.append(dict(base, channel='raster_pages', dpi=dpi, per_page=per_page,
                                     **_row(rep, c['bits'], llr, c['copy_index'])))
                    print(r['slug'], 'raster', dpi, rows[-1]['decision'], rows[-1]['correct'], 'ber', rows[-1]['ber'],
                          'z', rows[-1]['top_z'], 'obs', rows[-1]['observed'], flush=True)
            except Exception as exc:
                rows.append({'font': r['slug'], 'split': r['split'], 'error': repr(exc), 'tb': traceback.format_exc()[-1200:]})
                print('ERROR', r['slug'], exc, flush=True)
            print(r['slug'], '%.0fs' % (time.time() - t0), flush=True)
    _write('crossmedia', {'fonts': k, 'amplitude_em': amp, 'copies': copies, 'leaked_copy': leak, 'dpis': list(dpis),
                          'print': "Chromium page.pdf, 816x1056 px (Letter), margins 40/24 px, scale 1",
                          'alpha_familywise': ALPHA, 'text': 'Tat den page (~450 words)'}, rows)


# ---------------------------------------------------------------------------------------------- H8 print
def _innocent_layout(key, td, m, k=N_INNOCENT):
    from shield.trace import layout
    p = layout.biases(key, td, m)
    X = np.stack([layout.copy_bits(key, td, 10_000_000 + i, m) for i in range(k)])
    return (X.astype(np.float32) - 0.5) / 0.5, p


def part_print(k, amp, copies=10, leak=3, seeds=(1, 2), configs=None, tag=None):
    """PDF copies -> 300 dpi render -> SIMULATED print-scan (300 dpi, and 200 dpi rescan) -> decode.

    configs: 'glyph' (weight variants), 'layout<pt>' (word shifts only = conservative build, balanced code),
    'glyph+layout<pt>' (both; two-stage decode: layout slots first, then glyphs against references laid
    out with the decoded slot bits)."""
    import pymupdf
    from shield.trace import layout
    run, key, reg = _setup('print')
    pars = corpus.sets()['article1000']
    configs = configs or ['glyph', 'layout0.25', 'layout0.1', 'glyph+layout0.25']
    rows = []
    for r in _fonts(k):
        src = cached_source(r['path'])
        for cfg in configs:
            try:
                glyph = cfg.startswith('glyph')
                lpt = float(cfg.split('layout')[1]) if 'layout' in cfg else 0.0
                params = tracer.TraceParams(core_mode='unit', family='weight' if glyph else 'none',
                                            amplitude_em=amp if glyph else 0.0, layout_pt=lpt,
                                            code_mode='tardos' if glyph else 'balanced')
                td = tracer.register_document(reg, key, src, pars, params)
                cps = [tracer.issue_copy_pdf(reg, key, td, 'recipient-%02d' % i) for i in range(copies)]
                m = len(layout.slots(td)) if lpt else 0
                Wg, pg_ = _innocent(key, td) if glyph else (None, None)
                Wl, pl = _innocent_layout(key, td, m) if lpt else (None, None)
                d = pymupdf.open(stream=cps[leak]['pdf'], filetype='pdf')
                pages = []
                for pg in d:
                    pix = pg.get_pixmap(dpi=300, colorspace=pymupdf.csGRAY)
                    pages.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).astype(np.float32))
                for cond in ('printscan', 'printscan200'):
                    for seed in seeds:
                        imgs = [distort.apply(pg, cond, seed=SEED + 17 * seed + i) for i, pg in enumerate(pages)]
                        for npages in sorted({1, len(imgs)}):
                            t = time.time()
                            pn = list(range(npages))
                            lay, linfo, gllr, ginfo = None, None, None, None
                            if lpt:
                                lay, linfo = layout.extract_raster_pdf(imgs[:npages], td, page_numbers=pn)
                            if glyph:
                                lb = None if lay is None else (np.nan_to_num(lay) > 0).astype(np.int8)
                                gllr, ginfo = raster.extract_raster_pdf(imgs[:npages], td, page_numbers=pn,
                                                                        layout_bits=lb)
                            rep = tracer.verify(reg, key, td, gllr, alpha=ALPHA, channel='raster-print',
                                                layout_llr=lay)
                            c = rep.get('candidates') or [{}]
                            acc = [a['copy_index'] for a in (rep.get('accused') or rep.get('indicated') or [])]
                            row = dict(font=r['slug'], split=r['split'], config=cfg, condition=cond, seed=seed,
                                       pages_used=npages, pages_total=len(imgs), n_glyph_positions=td.n if glyph else 0,
                                       n_layout_slots=m, seconds=round(time.time() - t, 1),
                                       decision=rep['decision'], correct=acc == [cps[leak]['copy_index']],
                                       accused=acc, top_copy=c[0].get('copy_index'), top_z=c[0].get('z'),
                                       top_bound=c[0].get('bound_per_copy'))
                            ys, Ws, ps = [], [], []
                            if glyph:
                                mm = ~np.isnan(gllr)
                                row['glyph_observed'] = int(mm.sum())
                                row['glyph_ber'] = round(float(np.mean((gllr[mm] > 0) != (cps[leak]['bits'][mm] == 1))), 4) if mm.any() else None
                                ys.append(gllr); Ws.append(Wg); ps.append(pg_)
                            if lpt:
                                mm = ~np.isnan(lay)
                                row['layout_observed'] = int(mm.sum())
                                row['layout_ber'] = round(float(np.mean((lay[mm] > 0) != (cps[leak]['layout_bits'][mm] == 1))), 4) if mm.any() else None
                                ys.append(lay); Ws.append(Wl); ps.append(pl)
                            row['null'] = _null_stats(np.concatenate(Ws, axis=1), np.concatenate(ps), np.concatenate(ys), copies)
                            rows.append(row)
                            print(r['slug'], cfg, cond, seed, npages, row['decision'], row['correct'],
                                  'gber', row.get('glyph_ber'), 'lber', row.get('layout_ber'), 'z', row['top_z'],
                                  'null>', row['null']['innocent_exceed_threshold'], flush=True)
            except Exception as exc:
                rows.append({'font': r['slug'], 'split': r['split'], 'config': cfg, 'error': repr(exc),
                             'tb': traceback.format_exc()[-1500:]})
                print('ERROR', r['slug'], cfg, exc, flush=True)
    _write(tag or 'print_amp%s' % amp, {'fonts': k, 'amplitude_em': amp, 'copies': copies, 'leaked_copy': leak,
                                 'configs': configs, 'text': 'Tat den first ~1000 words (2 A4 pages, 11 pt)',
                                 'scan_dpi': [300, 200], 'simulated': True, 'alpha_familywise': ALPHA}, rows)


# ---------------------------------------------------------------------------------------------- H6 vector
def _canonicalise(page_html, served_font):
    """Informed attacker: render every display unit, merge units that look alike (variants of one symbol
    differ by ~1 font unit) and rewrite every occurrence with one representative code sequence."""
    from shield.lab import attacks
    fv = attacks.FontView(served_font)
    rr = attacks.Raster(served_font, 32)
    runs = attacks.protected_runs(page_html)
    reps, feats = [], []
    out_runs = []
    for run in runs:
        s = attacks.resolve_controls(run)
        units, cur, parts = [], '', []
        for ch in s:
            if ch in attacks.SPACES:
                parts.append(('sp', ch))
                continue
            g = fv.gid_of(ch)
            cur += ch
            if g is not None and fv.adv[g] > 0:
                parts.append(('u', cur))
                cur = ''
        new = []
        for kind, val in parts:
            if kind == 'sp':
                new.append(val)
                continue
            pls, x = [], 0
            for ch in val:
                g = fv.gid_of(ch)
                pls.append((g, x))
                x += fv.adv[g]
            f = rr.run(pls).ravel()
            best = None
            for j, (rf, rcodes, radv) in enumerate(reps):
                if radv == x and np.abs(rf - f).sum() < 0.10 * max(1.0, f.sum()):
                    best = j
                    break
            if best is None:
                reps.append((f, val, x))
                best = len(reps) - 1
            new.append(reps[best][1])
        out_runs.append(''.join(new))
    html = page_html
    for a, b in zip(runs, out_runs):
        html = html.replace(a, b, 1)
    return html


def part_vector(k):
    import re
    import pymupdf
    from lxml import html as lhtml
    run, key, reg = _setup('vector')
    pars = corpus.sets()['page']
    rows = []
    for r in _fonts(k):
        try:
            src = cached_source(r['path'])
            for core_mode in ('unit', 'fragment'):
                td = tracer.register_document(reg, key, src, pars, tracer.TraceParams(core_mode=core_mode, amplitude_em=0.001))
                cps = [tracer.issue_copy(reg, key, td, 'r%02d' % i) for i in range(10)]
                leak = cps[3]
                h = leak['html']
                variants = {
                    'identity': h,
                    'reserialised_lxml': lhtml.tostring(lhtml.fromstring(h), encoding='unicode'),
                    'manifest_stripped': re.sub(r'<meta name="shield-trace"[^>]*>', '', h),
                    'excerpt_2_paragraphs': '<p>'.join(h.split('<p>')[:1] + h.split('<p>')[4:6]),
                    'text_only_copy_paste': '<html><body><p><span aria-hidden="true">%s</span></p></body></html>'
                                            % ' '.join(leak['codes']),
                    'canonicalised_informed_attacker': _canonicalise(h, td.font),
                }
                for name, page in variants.items():
                    llr, info = tracer.extract_vector(page, td)
                    man = tracer.read_manifest(page)
                    rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, manifest=man)
                    rows.append(dict(font=r['slug'], split=r['split'], format='html', core_mode=core_mode,
                                     transform=name, manifest=rep.get('manifest'),
                                     **_row(rep, leak['bits'], llr, leak['copy_index'])))
                    print(r['slug'], core_mode, 'html', name, rows[-1]['decision'], rows[-1]['correct'], flush=True)
                pc = tracer.issue_copy_pdf(reg, key, td, 'pdf-r')
                pdf = pc['pdf']
                d = pymupdf.open(stream=pdf, filetype='pdf')
                resaved = d.tobytes(garbage=4, deflate=True, clean=True)
                d2 = pymupdf.open(stream=pdf, filetype='pdf')
                d2.set_metadata({})
                stripped = d2.tobytes(garbage=4, deflate=True)
                d3 = pymupdf.open(stream=pdf, filetype='pdf')
                d3.select([0])
                page1 = d3.tobytes(garbage=4, deflate=True)
                for name, data in (('identity', pdf), ('resaved_pymupdf_garbage4_clean', resaved),
                                   ('metadata_stripped', stripped), ('first_page_only', page1)):
                    llr, info = tracer.extract_vector_pdf(data, td)
                    man = tracer.read_manifest_pdf(data)
                    rep = tracer.verify(reg, key, td, llr, alpha=ALPHA, manifest=man)
                    rows.append(dict(font=r['slug'], split=r['split'], format='pdf', core_mode=core_mode,
                                     transform=name, manifest=rep.get('manifest'),
                                     **_row(rep, pc['bits'], llr, pc['copy_index'])))
                    print(r['slug'], core_mode, 'pdf', name, rows[-1]['decision'], rows[-1]['correct'], flush=True)
        except Exception as exc:
            rows.append({'font': r['slug'], 'split': r['split'], 'error': repr(exc), 'tb': traceback.format_exc()[-1500:]})
            print('ERROR', r['slug'], exc, flush=True)
    _write('vector', {'fonts': k, 'amplitude_em': 0.001, 'text': 'Tat den page', 'alpha_familywise': ALPHA}, rows)


def part_vector_pages(k):
    """H6 page extraction on a multi-page PDF (the 450-word page of part_vector fits on one PDF page)."""
    import pymupdf
    run, key, reg = _setup('vector_pages')
    pars = corpus.sets()['article1000']
    rows = []
    for r in _fonts(k):
        try:
            src = cached_source(r['path'])
            td = tracer.register_document(reg, key, src, pars,
                                          tracer.TraceParams(core_mode='unit', amplitude_em=0.001, layout_pt=0.25))
            cps = [tracer.issue_copy_pdf(reg, key, td, 'r%02d' % i) for i in range(10)]
            leak = cps[6]
            variants = {}
            for pno in (0, 1):
                d = pymupdf.open(stream=leak['pdf'], filetype='pdf')
                d.select([pno])
                variants['page_%d_only' % (pno + 1)] = d.tobytes(garbage=4, deflate=True)
            d = pymupdf.open(stream=leak['pdf'], filetype='pdf')
            variants['resaved_garbage4_clean'] = d.tobytes(garbage=4, deflate=True, clean=True)
            from shield.trace import layout
            for name, data in variants.items():
                llr, info = tracer.extract_vector_pdf(data, td)
                lay, linfo = layout.extract_vector_pdf(data, td)
                for chans in ('glyph', 'layout', 'glyph+layout'):
                    rep = tracer.verify(reg, key, td, llr if 'glyph' in chans else None, alpha=ALPHA,
                                        layout_llr=lay if 'layout' in chans else None)
                    acc = [a['copy_index'] for a in (rep.get('accused') or rep.get('indicated') or [])]
                    c = rep.get('candidates') or [{}]
                    rows.append({'font': r['slug'], 'split': r['split'], 'transform': name, 'channels': chans,
                                 'decision': rep['decision'], 'correct': acc == [leak['copy_index']],
                                 'glyph_observed': info['positions_matched'], 'glyph_total': td.n,
                                 'layout_observed': linfo.get('slots_read'), 'layout_total': linfo.get('slots'),
                                 'top_z': c[0].get('z')})
                    print(r['slug'], name, chans, rows[-1]['decision'], rows[-1]['correct'], rows[-1]['top_z'], flush=True)
        except Exception as exc:
            rows.append({'font': r['slug'], 'split': r['split'], 'error': repr(exc), 'tb': traceback.format_exc()[-1500:]})
            print('ERROR', r['slug'], exc, flush=True)
    _write('vector_pages', {'fonts': k, 'amplitude_em': 0.001, 'layout_pt': 0.25,
                            'text': 'Tat den first ~1000 words (2 A4 pages)', 'alpha_familywise': ALPHA}, rows)


# ---------------------------------------------------------------------------------------------- H9 Tardos
def part_tardos(trials=200, users=1000, t=0.01, ns=(500, 1000, 2000, 4000, 8000), cs=(1, 2, 3, 4, 6, 8), tag='tardos',
                strategies=('majority', 'minority', 'random', 'interleave', 'all0')):
    rng = np.random.default_rng(SEED)
    key = b'tardos-monte-carlo-key-000000000'
    rows = []
    for n in ns:
        p = codes.biases(key, 'mc-doc-%d' % n, n, t)
        sd = np.sqrt(p * (1 - p))
        for c in cs:
            for strat in strategies:
                if c == 1 and strat != 'majority':
                    continue
                for noise in (0.0, 0.05, 0.2):
                    caught = falsely = 0
                    max_inn_z = -1e9
                    inn_tests = 0
                    for tr in range(trials):
                        X = (rng.random((users, n)) < p[None, :]).astype(np.int8)
                        col = rng.choice(users, c, replace=False)
                        Xc = X[col]
                        s = Xc.sum(0)
                        undet = (s == 0) | (s == c)         # marking assumption: colluders keep these bits
                        if strat == 'majority':
                            y = (2 * s > c).astype(np.int8)
                            tie = 2 * s == c
                            y[tie] = rng.integers(0, 2, int(tie.sum()))
                        elif strat == 'minority':
                            y = (2 * s < c).astype(np.int8)
                        elif strat == 'random':
                            y = Xc[rng.integers(0, c, n), np.arange(n)]
                        elif strat == 'interleave':
                            seg = np.arange(n) * c // n
                            y = Xc[seg, np.arange(n)]
                        else:                                # all0: output 0 wherever any colluder has 0
                            y = (s == c).astype(np.int8)
                        y = np.where(undet, Xc[0], y)
                        if noise:
                            flip = rng.random(n) < noise
                            yo = y ^ flip
                            llr = np.where(yo == 1, 1.0, -1.0) * np.log((1 - noise) / noise)
                        else:
                            llr = np.where(y == 1, 12.0, -12.0)
                        yh = np.tanh(llr / 2)
                        if strat == 'average':
                            # signal averaging of the colluders' renderings (ideal linear decoder): where they
                            # differ, the decoder sees the fraction of colluders holding variant 1, shrunk by
                            # the channel; where they agree, the bit as above
                            soft = (2.0 * s / c - 1.0) * (1 - 2 * noise if noise else 1.0)
                            yh = np.where(undet, yh, soft)
                        S = ((X - p[None, :]) / sd[None, :]) @ yh
                        V, M = codes.null_parameters(yh, p)
                        thr = codes.threshold(V, M, ALPHA / users)
                        acc = np.nonzero(S >= thr)[0]
                        caught += bool(np.isin(acc, col).any())
                        inn = np.setdiff1d(np.arange(users), col)
                        falsely += int(np.sum(S[inn] >= thr))
                        inn_tests += len(inn)
                        max_inn_z = max(max_inn_z, float(S[inn].max() / np.sqrt(V)))
                    rows.append({'n': n, 'colluders': c, 'strategy': strat, 'channel_flip': noise, 'trials': trials,
                                 'users': users, 'catch_rate': caught / trials, 'false_accusations': falsely,
                                 'innocent_tests': inn_tests, 'max_innocent_z': round(max_inn_z, 3)})
                    print(rows[-1], flush=True)
    _write(tag, {'t_cutoff': t, 'alpha_familywise': ALPHA, 'per_copy_eps': ALPHA / users, 'ns': list(ns),
                      'score': 'soft symmetric (Skoric) with Bernstein threshold', 'seed': SEED}, rows)


# ---------------------------------------------------------------------------------------------- H10
def part_interaction(k):
    from shield.core import fidelity, html as shtml
    from shield.core.builder import strip_hinting
    from shield.core.protect import ProtectOptions, protect
    from shield.lab import attacks, metrics
    from shield.trace.variants import VariantSet
    pars = corpus.sets()['page'][:6]
    gate_txt = corpus.sets()['news'][:2]
    rows = []
    for r in _fonts(k):
        src = cached_source(r['path'])
        base = attacks.BaseTemplates(src.data, 24)
        for mode in ('unit', 'fragment'):
            for amp in (None, 0.001, 0.003):
                key = derive(b'vfe-shield-bench-interaction-2026-12-10', r['slug'], mode, str(amp))
                vs = VariantSet('weight', amp) if amp else None
                doc = protect(src, pars, ProtectOptions(mode=mode, variants=vs), key=key)
                rng = drbg(key, 'bits')
                vof = (lambda pi, ui, sid: rng.bit()) if vs else None
                cds = doc.encode(variant_of=vof, homophone_rng=drbg(key, 'h'))
                page = shtml.page(doc, cds)
                served = doc.font_bytes('sfnt')
                row = {'font': r['slug'], 'split': r['split'], 'mode': mode, 'amplitude_em': amp,
                       'woff2': len(doc.font_bytes('woff2')), 'glyphs': doc.glyph_count()}
                row['L1'] = metrics.recovery(attacks.l1_glyph(page, served, base), doc.texts)['char_recovery']
                row['L2_compose'] = metrics.recovery(attacks.l2_compose(page, served, base)[0], doc.texts)['char_recovery']
                gdoc = protect(src, gate_txt, ProtectOptions(mode=mode, variants=vs), key=key)
                rng2 = drbg(key, 'bits2')
                g = fidelity.gate_ft(strip_hinting(src.data), gdoc.font_bytes('sfnt'), gdoc.texts,
                                     gdoc.encode(variant_of=(lambda pi, ui, sid: rng2.bit()) if vs else None),
                                     sizes=(14, 18, 32))
                row['ft_default'] = fidelity.passes(g, 'default')
                row['ft_strict'] = fidelity.passes(g, 'strict')
                row['ft_worst'] = g.stats['worst']
                rows.append(row)
                print(row['font'], mode, amp, row['L1'], row['L2_compose'], row['ft_default'],
                      round(row['ft_worst']['blur_max'], 1), round(row['ft_worst']['mean'], 2), flush=True)
    _write('interaction', {'fonts': k, 'text': 'Tat den page[:6]', 'gate_text': 'news[:2]',
                           'amplitudes': [None, 0.001, 0.003]}, rows)


def _write(name, config, rows):
    out = RESULTS / ('trace_%s.json' % name)
    out.write_text(json.dumps({'config': config, 'environment': environment(), 'rows': rows}, ensure_ascii=False,
                              indent=1, default=str), encoding='utf-8')
    print('wrote', out, flush=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('part', choices=['raster', 'print', 'vector', 'vector_pages', 'tardos', 'interaction', 'ablation', 'crossmedia'])
    ap.add_argument('--fonts', type=int, default=5)
    ap.add_argument('--amp', type=float, default=0.001)
    ap.add_argument('--configs', help='print part: comma-separated channel configs')
    ap.add_argument('--only', help='raster part: re-run only these fonts (written to trace_raster_repair.json)')
    ap.add_argument('--real-capacity', action='store_true', help='tardos part: n = 1600 and 3500 only')
    ap.add_argument('--averaging', action='store_true', help='tardos part: signal-averaging coalition, n = 1600/3500')
    ap.add_argument('--core', default='unit', choices=['unit', 'fragment'], help='raster part: core mode (H10 check)')
    ap.add_argument('--tag', help='raster/print part: write trace_<tag>.json instead (e.g. a confirmation rerun)')
    a = ap.parse_args()
    if a.part == 'crossmedia':
        part_crossmedia(a.fonts, a.amp)
    elif a.part == 'ablation':
        part_ablation(a.fonts, a.amp)
    elif a.part == 'raster':
        if a.core == 'fragment':
            part_raster(a.fonts, a.amp, conditions=['png', 'jpeg75'], dprs=(1.0, 1.5), tag='raster_fragment',
                        core_mode='fragment', nulls=False)
        elif a.only:
            part_raster(a.fonts, a.amp, only=a.only.split(','), tag=a.tag or 'raster_repair')
        else:
            part_raster(a.fonts, a.amp, tag=a.tag or 'raster')
    elif a.part == 'print':
        part_print(a.fonts, a.amp, configs=a.configs.split(',') if a.configs else None, tag=a.tag)
    elif a.part == 'vector':
        part_vector(a.fonts)
    elif a.part == 'vector_pages':
        part_vector_pages(a.fonts)
    elif a.part == 'tardos':
        if a.averaging:
            part_tardos(ns=(1600, 3500), cs=(2, 3, 4, 5), tag='tardos_average', strategies=('average',))
        elif a.real_capacity:
            # code lengths of the benchmark documents: ~1,600 positions (450-word page), ~3,500 (1,000 words)
            part_tardos(ns=(1600, 3500), cs=(1, 2, 3, 4, 5), tag='tardos_real_capacity')
        else:
            part_tardos()
    else:
        part_interaction(a.fonts)
