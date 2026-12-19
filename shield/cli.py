"""Command line interface.

    python -m shield [--experimental] protect --font F --input doc.txt|doc.html [--out page.html] [--pdf out.pdf]
                              [--mode remap|unit|fragment] [--gate default|strict]
                              [--release-gate auto|ft|chromium] [--no-gate] [--max-seconds 300]
                              [--a11y none|label|deferred] [--a11y-key-file K] [--missing error|notdef|keep]
                              [--variable default|reject] [--licence-ack]
    python -m shield register --registry R.sqlite --key issuer.json --font F --input doc.txt
                              [--core unit|fragment] [--code tardos|balanced|payload] [--amplitude 0.001]
    python -m shield issue    --registry R --key K --doc DOC_ID --label LABEL --out copy.html|copy.pdf --font F
                              [--release-gate auto|ft|chromium] [--no-gate]
    python -m shield detect   --registry R --key K --doc DOC_ID --input suspect.(html|pdf|png|jpg)
                              [--kind html|pdf|screenshot|scan] --out evidence.json [--verify]
    python -m shield verify   --registry R --key K --evidence evidence.json [--alpha 1e-6] [--report report.txt]
                              [--detail]   (operator only: scores and diagnostics; default: decision + bound)
    python -m shield bench    core [--limit N] | trace raster|print|vector|tardos|interaction [--fonts K]

Text input: UTF-8; paragraphs are separated by one or more blank lines; a single line break inside a paragraph
is a space (whitespace runs collapse as in CSS white-space: normal). HTML input to `protect` (EXPERIMENTAL, needs
--experimental, REMEDIATION-LOG R-006): only elements carrying the `data-shield` attribute are protected (partial
protection); everything else is left as it is. Production path: text input, Shield generates the page.
Exit codes: 0 ok, 2 input rejected / refused, 3 fidelity gate failed, 1 other error.

What protect does (and does not): it removes the readable text layer (DOM, copy-paste, text tools) and nothing
more. Anyone with the page can recover the text in seconds by analysing the served font, by rendering and OCR,
or by any tool that reads glyph shapes (REMEDIATION-LOG F-001; KNOWN-LIMITATIONS). Default: remap mode, whose
layout matched the original in every tested Chromium build; punctuation and symbols stay readable in the DOM (F-005).
Experimental research mechanisms (fragment mode, --codes decoy, --homophones > 1) need --experimental.
The gate checks the exact font bytes embedded in the page. --release-gate auto (default, = chromium) checks every
HTML artifact in Chromium: line breaking at 0/320/480/720 px and pixels at 720 and 320 px, plus FreeType; if
Chromium cannot run, the page is not written (exit 3). --release-gate ft is the explicit opt-out (FreeType +
the static line-break check only), recorded in the JSON. HTML input (partial protection, experimental) is also
compared as a whole page at 1280 and 390 px only (no media-query, state or print styles): the publisher's page
against the rewritten page in Chromium, every data-shield element (box, lines, pixels); a protected element
whose style the protected text cannot reproduce (bold or italic with one face, text-transform, letter-spacing,
word-break: break-all, hyphens: auto, font-variant/feature settings) is refused (exit 2, unsupported_style).
--pdf is checked on its own (fidelity.pdf_check: MuPDF rendering of the written PDF against the original font
laid out by the same writer, and the text layer); browser line breaking does not apply to it. Each artifact is written only if its own check passes; exit 3 if any requested artifact failed
(the JSON lists each one). --no-gate output is reported as NOT GATED. --max-seconds 0 disables the time budget
(default 300 s, exit 2 when exceeded). `issue` checks every copy the same way against --font before writing it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np


def _input_file(path):
    """A user-supplied input path: missing paths and directories are refused (exit 2), not internal errors."""
    from shield.errors import InputRejected
    p = Path(path)
    if not p.exists():
        raise InputRejected('no such file: %s' % p)
    if not p.is_file():
        raise InputRejected('not a regular file: %s' % p)
    return p


def _paragraphs(path):
    text = _input_file(path).read_text(encoding='utf-8')
    pars = [p.strip() for p in text.replace('\r\n', '\n').split('\n\n')]
    return [p for p in pars if p]


def _watchdog(seconds, what):
    """Fail closed when a command exceeds its budget: the process exits with code 2 and a structured error,
    even if the time is spent inside a library call that cannot be interrupted (REMEDIATION-LOG F-007/F-009)."""
    import threading
    if not seconds:
        return None

    def fire():
        sys.stderr.write('refused: %s\n' % json.dumps({'code': 'limit_exceeded', 'message': '%s exceeded its time '
                         'budget of %g s (--max-seconds)' % (what, seconds)}))
        sys.stderr.flush()
        os._exit(2)
    t = threading.Timer(seconds, fire)
    t.daemon = True
    t.start()
    return t


def cmd_protect(a):
    wd = _watchdog(a.max_seconds, 'protect')
    try:
        return _protect(a)
    finally:
        if wd:
            wd.cancel()


def _protect(a):
    import time as _t
    t_start = _t.perf_counter()
    from shield.core import fidelity, html as shtml
    from shield.core.builder import strip_hinting
    from shield.core.intake import load_font
    from shield.core.keys import drbg, new_key
    from shield.core.protect import ProtectOptions, protect
    from shield.errors import FidelityFailure, InputRejected, ShieldError
    if not a.out and not a.pdf:
        raise InputRejected('nothing to write: give --out (HTML page) and/or --pdf (PDF)')
    from shield import buildmode
    if Path(a.input).suffix.lower() in ('.html', '.htm'):
        buildmode.check_partial_protection()          # partial protection is experimental (R-006)
    src = load_font(_input_file(a.font).read_bytes(), licence_ack=a.licence_ack, variable=a.variable)
    for w in src.warnings:
        print('warning:', w, file=sys.stderr)
    key = new_key()
    opts = ProtectOptions(mode=a.mode, missing=a.missing, codes=a.codes, homophones=a.homophones, max_chars=a.max_chars,
                          experimental=buildmode.experimental_enabled(),
                          max_seconds=a.max_seconds - (_t.perf_counter() - t_start) if a.max_seconds else None)
    a11y_key = _input_file(a.a11y_key_file).read_bytes()[:32] if a.a11y_key_file else None
    if a.a11y == 'deferred' and not a11y_key:
        raise SystemExit('--a11y deferred needs --a11y-key-file (32 bytes) shared with the key provider')
    inp = _input_file(a.input)
    html_in = inp.suffix.lower() in ('.html', '.htm')
    if html_in:
        html_text = inp.read_text(encoding='utf-8')
        tokens, texts = shtml.collect_protected_text(html_text)
    else:
        tokens, texts = None, _paragraphs(inp)

    def left():
        return a.max_seconds - (_t.perf_counter() - t_start) if a.max_seconds else None

    artifacts, doc, failed = [], None, False
    if a.out:
        doc = protect(src, texts, opts, key=key)
        codes = doc.encode(homophone_rng=drbg(key, 'h'))
        if html_in:
            out = shtml.rewrite(tokens, codes, doc, a11y=a.a11y, a11y_key=a11y_key)
        else:
            out = shtml.page(doc, codes, a11y=a.a11y, a11y_key=a11y_key)
        if doc.stats.get('unprotected_chars'):
            print('WARNING: %d character(s) the font cannot draw are in the page as CLEAR TEXT (--missing keep): %s'
                  % (doc.stats['unprotected_chars'], ' '.join(doc.missing[:20])), file=sys.stderr)
        gate = {'status': 'NOT GATED (--no-gate)'}
        if a.no_gate:
            print('html: NOT GATED (--no-gate); the page was not compared with the original', file=sys.stderr)
        else:
            # the codes in the page and the font bytes it embeds (doc.font_bytes caches them) - nothing else.
            # auto = Chromium for every mode: browser line breaking is measured, not modelled (REMEDIATION-LOG R-001)
            rg = 'chromium' if a.release_gate == 'auto' else a.release_gate
            widths = fidelity.RELEASE_WIDTHS if rg == 'chromium' else ()
            if not widths:
                print('WARNING: --release-gate ft (explicit opt-out): the page is not checked in a browser; Chromium '
                      'line breaking and rendering may differ from the original (REMEDIATION-LOG R-001)', file=sys.stderr)
            br = fidelity.open_browser() if widths else None
            try:
                try:
                    g = fidelity.release_check(doc, codes, fmt='woff2', profile=a.gate, chromium_widths=widths,
                                               browser=br, max_seconds=left())
                    pg = None
                    if html_in and g.passed:
                        if widths:
                            lim = left()
                            pg = fidelity.rewrite_check(doc, html_text, out, profile=a.gate, browser=br,
                                                        deadline=None if lim is None else _t.perf_counter() + lim)
                        else:
                            print('WARNING: the rewritten page was not compared with the original page (needs '
                                  'Chromium; --release-gate ft)', file=sys.stderr)
                except ShieldError:
                    raise
                except Exception as exc:
                    if not widths:
                        raise
                    raise FidelityFailure('the Chromium release check could not run (%s: %s); install Chromium for '
                                          'playwright, or pass --release-gate ft to accept the FreeType-only gate'
                                          % (type(exc).__name__, str(exc)[:200])) from None
            finally:
                if br is not None:
                    br.__exit__(None, None, None)
            engines = ('FreeType + Chromium line breaking %s px + Chromium %s px' % (
                '/'.join(map(str, fidelity.LINEBREAK_WIDTHS)), '/'.join(map(str, widths))) if widths
                else 'FreeType + static line-break check (no browser: explicit opt-out)')
            if pg is not None:
                engines += ' + page comparison %s px' % '/'.join(map(str, pg.stats['viewports']))
                if not pg.passed:
                    g.passed = False
                    g.failures = list(g.failures) + ['page: ' + f for f in pg.failures]
            print('html fidelity gate (%s, %s profile): %s; font sha256 %s' % (engines, a.gate, 'pass' if g.passed
                  else 'FAIL - page not written', g.stats['font_sha256'][:16]), file=sys.stderr)
            for f in g.failures:
                print('  ' + f, file=sys.stderr)
            gate = {'status': 'passed' if g.passed else 'failed', 'engines': engines, 'profile': a.gate,
                    'release_gate': g.stats['release_gate'], 'font_sha256': g.stats['font_sha256'],
                    'codes_sha256': g.stats['codes_sha256']}
            if html_in:
                gate['page_comparison'] = 'passed' if pg is not None and pg.passed else (
                    'failed' if pg is not None else 'not run')
            if not g.passed:
                gate['failures'] = g.failures
        written = gate['status'] != 'failed'
        if written:
            Path(a.out).write_text(out, encoding='utf-8')
        failed |= not written
        artifacts.append({'kind': 'html', 'path': a.out, 'mode': doc.options.mode, 'doc_id': doc.doc_id, 'written': written,
                          'gate': gate})
    if a.pdf:
        import hashlib
        from dataclasses import replace
        from shield.core.pdf import write_pdf
        # PDF lines are laid out by Shield's writer, so browser line breaking does not apply. The writer draws
        # glyph-mode units: a remap document gets its PDF from a unit-mode build of the same text (own key).
        pmode = 'unit' if a.mode == 'remap' else a.mode
        if doc is not None and doc.options.mode == pmode:
            pdoc = doc
        else:
            pdoc = protect(src, texts, replace(opts, mode=pmode, max_seconds=left()),
                           key=hashlib.sha256(b'shield-pdf|' + key).digest())
        res = write_pdf(pdoc)
        pgate = {'status': 'NOT GATED (--no-gate)'}
        if a.no_gate:
            print('pdf: NOT GATED (--no-gate); the PDF was not compared with the original', file=sys.stderr)
        else:
            lim = left()
            g = fidelity.pdf_check(pdoc, res, reference=strip_hinting(src.data), profile=a.gate,
                                   deadline=None if lim is None else _t.perf_counter() + lim)
            engines = 'MuPDF %s dpi + text layer' % '/'.join(map(str, g.stats['dpis']))
            print('pdf fidelity gate (%s, %s profile): %s; pdf sha256 %s' % (engines, a.gate, 'pass' if g.passed
                  else 'FAIL - PDF not written', g.stats['pdf_sha256'][:16]), file=sys.stderr)
            for f in g.failures:
                print('  ' + f, file=sys.stderr)
            pgate = {'status': 'passed' if g.passed else 'failed', 'engines': engines, 'profile': a.gate,
                     'pdf_sha256': g.stats['pdf_sha256']}
            if not g.passed:
                pgate['failures'] = g.failures
        written = pgate['status'] != 'failed'
        if written:
            Path(a.pdf).write_bytes(res.data)
        failed |= not written
        artifacts.append({'kind': 'pdf', 'path': a.pdf, 'mode': pmode, 'doc_id': pdoc.doc_id, 'pages': res.pages,
                          'written': written, 'gate': pgate})
    main = doc if doc is not None else pdoc
    html_a = next((x for x in artifacts if x['kind'] == 'html'), None)
    pdf_a = next((x for x in artifacts if x['kind'] == 'pdf'), None)
    print(json.dumps({'doc_id': main.doc_id, 'mode': main.options.mode, 'glyphs': main.glyph_count(),
                      'woff2_bytes': len(doc.font_bytes('woff2')) if doc is not None else None,
                      'gate': html_a['gate'] if html_a else None, 'pdf': pdf_a, 'artifacts': artifacts,
                      'unprotected_chars': main.stats.get('unprotected_chars', 0), 'stats': main.stats,
                      'missing': main.missing}))
    return 3 if failed else 0


DETAIL_HELP = ('operator only, SENSITIVE: add candidate scores, thresholds and integrity diagnostics to the report '
               '(never give them to evidence submitters; REMEDIATION-LOG R-003)')


def _trace_env(a, create_key=False):
    """Read paths (issue, detect, verify) load an existing key only; `register` may create one."""
    from shield.trace.registry import IssuerKey, Registry
    return ((IssuerKey.load_or_create(a.key) if create_key else IssuerKey.load(a.key)),
            Registry(a.registry, create=create_key))


def _image(path):
    import cv2
    from shield.errors import InputRejected
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None or img.size == 0 or min(img.shape[:2]) < 8:
        raise InputRejected('%s is not a readable image' % path)
    return img.astype(np.float32)


def _evidence_arrays(ev):
    from shield.errors import InputRejected
    try:
        llr = np.array([np.nan if v is None else float(v) for v in ev['llr']], float)
        lay = ev.get('layout_llr')
        lay = None if lay is None else np.array([np.nan if v is None else float(v) for v in lay], float)
        return llr, lay
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InputRejected('malformed evidence file (%s: %s)' % (type(exc).__name__, str(exc)[:120])) from None


def cmd_register(a):
    from shield.core.intake import load_font
    from shield.trace import tracer
    key, reg = _trace_env(a, create_key=True)
    src = load_font(_input_file(a.font).read_bytes(), licence_ack=a.licence_ack)
    td = tracer.register_document(reg, key, src, _paragraphs(a.input),
                                  tracer.TraceParams(core_mode=a.core, code_mode=a.code, amplitude_em=a.amplitude,
                                                     family=a.family, layout_pt=a.layout_pt))
    risks = td.line_break_risks
    if risks:
        print('warning: the static line-break check flags %d position(s) of this document (REMEDIATION-LOG F-005): '
              '`issue` measures line breaking in Chromium and will refuse HTML copies if it differs; PDF copies are '
              'not affected' % risks, file=sys.stderr)
    print(json.dumps({'doc_id': td.doc_id, 'positions': td.n, 'issuer_id': key.issuer_id, 'mark_family': td.params.family,
                      'line_break_risks': risks}))
    return 0


def cmd_issue(a):
    from shield.core.intake import load_font
    from shield.errors import InputRejected
    from shield.trace import tracer
    key, reg = _trace_env(a)
    td = tracer.TracedDocument(reg.document(a.doc))
    source = None
    if not a.no_gate:
        if not a.font:
            raise InputRejected('issue checks every copy against the original font: give --font (the font the '
                                'document was registered with); --no-gate issues an unchecked copy (NOT GATED)')
        source = load_font(_input_file(a.font).read_bytes(), licence_ack=a.licence_ack)
    # the copy is checked before it is written; a refused copy is never written (exit 3)
    if a.out.lower().endswith('.pdf'):
        c = tracer.issue_copy_pdf(reg, key, td, a.label, source=source, profile=a.gate)
        Path(a.out).write_bytes(c['pdf'])
    else:
        c = tracer.issue_copy(reg, key, td, a.label, source=source, release_gate=a.release_gate, profile=a.gate)
        Path(a.out).write_text(c['html'], encoding='utf-8')
    print('fidelity: %s' % (c['gate'] if isinstance(c['gate'], str) else c['gate']['status']), file=sys.stderr)
    print(json.dumps({'doc_id': td.doc_id, 'copy_index': c['copy_index'], 'label': a.label, 'out': a.out,
                      'gate': c['gate']}))
    return 0


def cmd_detect(a):
    import cv2
    from shield.trace import raster, tracer
    if a.verify:
        tracer.check_alpha(a.alpha)          # refused before the (slow) extraction
    key, reg = _trace_env(a)
    td = tracer.TracedDocument(reg.document(a.doc))
    tracer.require_issuer(reg, key, td.issuer_id)
    p = _input_file(a.input)
    kind = a.kind or {'.html': 'html', '.htm': 'html', '.pdf': 'pdf'}.get(p.suffix.lower(), 'screenshot')
    from shield.trace import layout
    manifest = None
    lay = None
    if kind == 'html':
        page = p.read_text(encoding='utf-8')
        llr, info = tracer.extract_vector(page, td)
        manifest = tracer.read_manifest(page)
        channel = 'vector'
    elif kind == 'pdf':
        data = p.read_bytes()
        llr, info = tracer.extract_vector_pdf(data, td)
        if td.params.layout_pt:
            lay, info['layout'] = layout.extract_vector_pdf(data, td)
        manifest = tracer.read_manifest_pdf(data)
        channel = 'vector'
    elif kind == 'screenshot':
        from shield.lab.browser import Browser
        img = _image(p)
        with Browser() as br:
            llr, info = raster.extract_raster(img, td, br)
        channel = 'raster'
    else:
        img = _image(p)
        lb = None
        if td.params.layout_pt:
            lay, linfo = layout.extract_raster_pdf([img], td, page_numbers=[a.page])
            lb = (np.nan_to_num(lay) > 0).astype(np.int8)
        llr, info = raster.extract_raster_pdf([img], td, page_numbers=[a.page], layout_bits=lb)
        if lay is not None:
            info['layout'] = linfo
        channel = 'raster-scan'
    ev = {'doc_id': td.doc_id, 'input': str(p), 'kind': kind, 'channel': channel,
          'llr': [None if np.isnan(v) else round(float(v), 4) for v in llr],
          'layout_llr': None if lay is None else [None if np.isnan(v) else round(float(v), 4) for v in lay],
          'extraction': {k: v for k, v in info.items() if not str(k).startswith('_')}, 'manifest': manifest}
    Path(a.out).write_text(json.dumps(ev, default=str), encoding='utf-8')
    print(json.dumps({'observed_positions': int(np.sum(~np.isnan(llr))), 'of': td.n,
                      'layout_slots_observed': None if lay is None else int(np.sum(~np.isnan(lay))), 'evidence': a.out}))
    if a.verify:
        return _verify(reg, key, td, ev, a.alpha, a.report, a.detail)
    return 0


def _verify(reg, key, td, ev, alpha, report, detail=False):
    from shield.trace import tracer
    llr, lay = _evidence_arrays(ev)
    rep = tracer.verify(reg, key, td, llr, alpha=alpha, manifest=ev.get('manifest'), channel=ev.get('channel'),
                        layout_llr=lay)
    txt = tracer.report_text(rep, detail=detail)
    print(txt)
    if report:
        Path(report).write_text(txt, encoding='utf-8')
        Path(report).with_suffix('.json').write_text(json.dumps(rep if detail else tracer.summary(rep), indent=1,
                                                                default=str), encoding='utf-8')
    return 0


def cmd_verify(a):
    from shield.trace import tracer
    from shield.errors import InputRejected
    tracer.check_alpha(a.alpha)
    key, reg = _trace_env(a)
    try:
        ev = json.loads(_input_file(a.evidence).read_text(encoding='utf-8'))
        doc_id = str(ev['doc_id'])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InputRejected('malformed evidence file (%s)' % type(exc).__name__) from None
    td = tracer.TracedDocument(reg.document(doc_id))
    return _verify(reg, key, td, ev, a.alpha, a.report, a.detail)


def cmd_bench(a):
    os.environ.setdefault('SHIELD_EXPERIMENTAL', '1')      # benchmarks measure the research mechanisms too
    if a.what == 'core':
        from shield.lab import bench_core
        bench_core.run(limit=a.limit, chromium=not a.no_chromium)
    else:
        from shield.lab import bench_trace as bt
        {'raster': lambda: bt.part_raster(a.fonts, a.amp), 'print': lambda: bt.part_print(a.fonts, a.amp),
         'vector': lambda: bt.part_vector(a.fonts), 'tardos': bt.part_tardos,
         'interaction': lambda: bt.part_interaction(a.fonts)}[a.part]()
    return 0


def main(argv=None):
    from shield.errors import FidelityFailure, InputRejected, LicenceRefused, ShieldError
    ap = argparse.ArgumentParser(prog='python -m shield', description='VFE Shield')
    ap.add_argument('--build-mode', choices=['standard', 'no-variants', 'strict'],
                    help='switch off patent-sensitive mechanisms (see shield/buildmode.py; not legal advice)')
    ap.add_argument('--experimental', action='store_true',
                    help='allow research mechanisms: fragment mode, --codes decoy, --homophones > 1 (no measured '
                         'benefit against font-analysis or OCR attacks; REMEDIATION-LOG S-01) and partial '
                         'protection of an existing page (--input page.html; R-006)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('protect')
    p.add_argument('--font', required=True)
    p.add_argument('--input', required=True)
    p.add_argument('--out', help='protected HTML page (optional when --pdf is given)')
    p.add_argument('--mode', default='remap', choices=['remap', 'unit', 'fragment'],
                   help='remap (default, pixel-identical), unit, fragment (experimental)')
    p.add_argument('--pdf', help='protected PDF, checked on its own (unit-mode glyphs; for --mode remap a unit '
                                 'build of the same text)')
    p.add_argument('--a11y', default='none', choices=['none', 'label', 'deferred'])
    p.add_argument('--a11y-key-file')
    p.add_argument('--missing', default='error', choices=['error', 'notdef', 'keep'])
    p.add_argument('--variable', default='default', choices=['default', 'reject'])
    p.add_argument('--licence-ack', action='store_true')
    p.add_argument('--codes', default='pua', choices=['pua', 'spua', 'decoy'], help='decoy is experimental')
    p.add_argument('--homophones', type=int, default=1, help='codes per glyph (default 1; > 1 is experimental)')
    p.add_argument('--gate', default='default', choices=['default', 'strict'])
    p.add_argument('--release-gate', default='auto', choices=['auto', 'ft', 'chromium'],
                   help='ft: FreeType + line-break check; chromium: also Chromium at 720 and 320 px; '
                        'auto (default): ft for remap, chromium for unit/fragment')
    p.add_argument('--no-gate', action='store_true', help='skip the gate (output is reported as NOT GATED)')
    p.add_argument('--max-chars', type=int, default=1_000_000,
                   help='refuse longer input text (default 1,000,000 characters; no memory budget exists)')
    p.add_argument('--max-seconds', type=float, default=300.0,
                   help='time budget for the whole command (font intake, build, gate); exceeded -> exit 2 (0 = none)')
    p.set_defaults(fn=cmd_protect)
    for name, fn in (('register', cmd_register), ('issue', cmd_issue), ('detect', cmd_detect), ('verify', cmd_verify)):
        q = sub.add_parser(name)
        q.add_argument('--registry', required=True)
        q.add_argument('--key', required=True)
        q.set_defaults(fn=fn)
        if name == 'register':
            q.add_argument('--font', required=True)
            q.add_argument('--input', required=True)
            q.add_argument('--core', default='unit', choices=['unit', 'fragment'], help='fragment is experimental')
            q.add_argument('--code', default='tardos', choices=['tardos', 'balanced', 'payload'])
            q.add_argument('--amplitude', type=float, default=0.001)
            q.add_argument('--family', default='yshift', choices=['yshift', 'weight', 'xshift', 'none'],
                           help='glyph mark family (default yshift; weight copies are refused by the default '
                                'gate on most fonts)')
            q.add_argument('--layout-pt', type=float, default=0.0, help='PDF word-shift amplitude (0 = off)')
            q.add_argument('--licence-ack', action='store_true')
        elif name == 'issue':
            q.add_argument('--doc', required=True)
            q.add_argument('--label', required=True)
            q.add_argument('--out', required=True)
            q.add_argument('--font', help='the original font the document was registered with (required: the '
                                          'copy is checked against it before it is written)')
            q.add_argument('--licence-ack', action='store_true')
            q.add_argument('--gate', default='default', choices=['default', 'strict'])
            q.add_argument('--release-gate', default='auto', choices=['auto', 'ft', 'chromium'],
                           help='HTML copies: auto/chromium = FreeType + line breaking + Chromium at 720 and '
                                '320 px, ft = without Chromium; PDF copies always use the PDF check')
            q.add_argument('--no-gate', action='store_true', help='issue an unchecked copy (NOT GATED)')
        elif name == 'detect':
            q.add_argument('--doc', required=True)
            q.add_argument('--input', required=True)
            q.add_argument('--kind', choices=['html', 'pdf', 'screenshot', 'scan'])
            q.add_argument('--page', type=int, default=0)
            q.add_argument('--out', required=True)
            q.add_argument('--verify', action='store_true')
            q.add_argument('--alpha', type=float, default=1e-6)
            q.add_argument('--report')
            q.add_argument('--detail', action='store_true', help=DETAIL_HELP)
        else:
            q.add_argument('--evidence', required=True)
            q.add_argument('--alpha', type=float, default=1e-6)
            q.add_argument('--report')
            q.add_argument('--detail', action='store_true', help=DETAIL_HELP)
    b = sub.add_parser('bench')
    b.add_argument('what', choices=['core', 'trace'])
    b.add_argument('part', nargs='?', default='raster')
    b.add_argument('--limit', type=int)
    b.add_argument('--fonts', type=int, default=5)
    b.add_argument('--amp', type=float, default=0.001)
    b.add_argument('--no-chromium', action='store_true')
    b.set_defaults(fn=cmd_bench)
    a = ap.parse_args(argv)
    if a.build_mode:
        os.environ['SHIELD_BUILD_MODE'] = a.build_mode
    if a.experimental:
        os.environ['SHIELD_EXPERIMENTAL'] = '1'
    try:
        return a.fn(a)
    except (InputRejected, LicenceRefused) as exc:
        print('refused: %s' % exc, file=sys.stderr)
        if exc.details:                       # structured detail (e.g. unsupported_style: element, property)
            print(json.dumps(exc.to_dict(), ensure_ascii=False, default=str), file=sys.stderr)
        return 2
    except FidelityFailure as exc:
        print('fidelity gate failed: %s' % exc, file=sys.stderr)
        return 3
    except MemoryError:                        # a resource refusal, not a defect (R-005e); no memory budget exists
        print('refused: %s' % json.dumps({'code': 'limit_exceeded', 'message': 'out of memory; reduce the input '
                                          '(--max-chars) or the font size'}), file=sys.stderr)
        return 2
    except ShieldError as exc:
        print('error: %s' % json.dumps(exc.to_dict(), ensure_ascii=False, default=str), file=sys.stderr)
        return 1
    except Exception as exc:                  # a defect, not a decision: report it without a traceback dump
        if os.environ.get('SHIELD_DEBUG'):
            raise
        print('error: %s' % json.dumps({'code': 'internal_error', 'message': '%s: %s' % (
            type(exc).__name__, str(exc)[:300]), 'hint': 'set SHIELD_DEBUG=1 for the traceback'}), file=sys.stderr)
        return 1
