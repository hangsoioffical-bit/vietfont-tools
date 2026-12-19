"""Job worker: the only place where the product layer calls the Shield engine or parses an uploaded file.

    python -m shield.app.worker <job_dir>

`job_dir/spec.json` holds the operation; the worker appends progress events to `job_dir/progress.jsonl` and
writes `job_dir/result.json` (atomically) before it exits. The parent (jobs.py) runs it in a child process with
a wall-clock watchdog and a memory cap (Windows job object); this process also arms its own timer, so a call stuck
inside fontTools, HarfBuzz, MuPDF or Chromium still ends (fail closed, R-008c).

Operations: audit, font, protect, register, issue, verify. Every artifact is written only after its own engine
gate passed, and the result carries the SHA-256 the gate recorded; the parent re-hashes the file and refuses it
if the bytes differ.

Logs never contain document text, recipient data or key material: only ids, counts and error codes.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path




class Job:
    def __init__(self, job_dir: Path):
        self.dir = job_dir
        self.spec = json.loads((job_dir / 'spec.json').read_text(encoding='utf-8'))
        self._t0 = time.time()

    def progress(self, fraction: float, stage: str, **extra):
        ev = {'t': round(time.time() - self._t0, 2), 'p': round(max(0.0, min(1.0, fraction)), 3), 'stage': stage}
        ev.update(extra)
        with open(self.dir / 'progress.jsonl', 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(ev, ensure_ascii=False) + '\n')

    def partial(self, item: dict):
        """One finished item, appended after its file is complete (jobs.py hands these over if the job is cut)."""
        with open(self.dir / 'partial.jsonl', 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(item, ensure_ascii=False, default=str) + '\n')

    def finish(self, result: dict):
        tmp = self.dir / 'result.tmp'
        tmp.write_text(json.dumps(result, ensure_ascii=False, default=str), encoding='utf-8')
        tmp.replace(self.dir / 'result.json')


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _paragraphs(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _load_font(spec):
    from shield.core.intake import load_font
    return load_font(Path(spec['path']).read_bytes(), licence_ack=bool(spec.get('licence_ack')))


def _png(pdf_bytes: bytes, page=0, dpi=110) -> bytes:
    import pymupdf
    with pymupdf.open(stream=pdf_bytes, filetype='pdf') as d:
        if page >= d.page_count:
            page = 0
        return d[page].get_pixmap(dpi=dpi).tobytes('png')


def _pdf_text(pdf_bytes: bytes, limit=400) -> str:
    import pymupdf
    out = []
    with pymupdf.open(stream=pdf_bytes, filetype='pdf') as d:
        for p in d:
            out.append(p.get_text())
            if sum(map(len, out)) > limit:
                break
    return ''.join(out)[:limit]


def reference_pdf(doc, reference: bytes, options=None) -> bytes:
    """The document text set with the ORIGINAL font by Shield's own PDF writer (what fidelity.pdf_check compares
    against). Used only for the 'before' preview; it has a readable text layer and never leaves the operator."""
    import io
    from dataclasses import replace
    from types import SimpleNamespace
    from fontTools.ttLib import TTFont
    from shield.core.pdf import PdfLayoutOptions, write_pdf
    from shield.core.textplan import Paragraph, Shaper
    o = options or PdfLayoutOptions()
    sh = Shaper(reference, lang=getattr(doc.options, 'lang', 'vi') or 'vi')
    plans = [sh.plan(t) if t else Paragraph(text='', units=[]) for t in doc.texts]
    paras = [[(pu.kind if pu.kind != 'missing' else 'ink', pu.text, -1, pu.advance) for pu in p.units] for p in plans]
    f = TTFont(io.BytesIO(reference), lazy=True)
    sp = (f.getBestCmap() or {}).get(0x20)
    space_adv = f['hmtx'][sp][0] if sp else f['head'].unitsPerEm // 4
    res = write_pdf(SimpleNamespace(paragraphs=paras), None, font_bytes=reference,
                    options=replace(o, tounicode=None),
                    glyph_runs=lambda pi, ui: plans[pi].units[ui].glyphs, space_advance=space_adv)
    return res.data


VN_LETTERS = ('aàáảãạăằắẳẵặâầấẩẫậeèéẻẽẹêềếểễệiìíỉĩịoòóỏõọôồốổỗộơờớởỡợuùúủũụưừứửữựyỳýỷỹỵđ')


# ------------------------------------------------------------------------------------------------ operations
def op_audit(job: Job, s):
    from shield.app import formats
    job.progress(0.1, 'Đang đọc cấu trúc tài liệu')
    try:
        r = formats.audit(Path(s['path']), s['kind'])
    except formats.Refused as exc:
        return {'ok': True, 'supported': False, 'reasons': exc.reasons, 'kind': s['kind'], 'paragraphs': [],
                'notes': [], 'chars': 0, 'words': 0}
    paras = r.pop('paragraphs')
    Path(s['out_text']).write_text(json.dumps(paras, ensure_ascii=False), encoding='utf-8')
    r['preview'] = paras[:40]
    r['paragraph_count'] = len(paras)
    job.progress(1.0, 'Đã kiểm cấu trúc')
    return dict(r, ok=True)


def op_font(job: Job, s):
    from fontTools.ttLib import TTFont
    from shield.errors import InputRejected
    import io
    job.progress(0.1, 'Đang kiểm font')
    cap = int(s.get('max_glyphs') or 0)
    if cap:                                     # before the engine's intake: maxp says how many glyphs follow
        try:
            n = TTFont(s['path'], lazy=True, fontNumber=0)['maxp'].numGlyphs
        except Exception:
            n = 0
        if n > cap:
            raise InputRejected('font có %d glyph, giới hạn %d (font tiếng Việt thường dưới 5.000)' % (n, cap))
    src = _load_font(s)
    f = TTFont(io.BytesIO(src.data), lazy=True)
    cmap = f.getBestCmap() or {}
    letters = VN_LETTERS + VN_LETTERS.upper()
    missing = [c for c in letters if ord(c) not in cmap]
    name = f['name']
    fam = (name.getDebugName(16) or name.getDebugName(1) or 'Font')
    sub = (name.getDebugName(17) or name.getDebugName(2) or '')
    lic = (name.getDebugName(13) or '') + ' ' + (name.getDebugName(14) or '')
    preview = None
    if s.get('preview_text'):                   # the picker's sample, subset here (capped) and never in the server
        job.progress(0.7, 'Tạo bản xem trước')
        try:
            from fontTools import subset
            fnt = TTFont(io.BytesIO(src.data), lazy=False, fontNumber=0)
            sub_ = subset.Subsetter(subset.Options(layout_features=['ccmp', 'mark', 'mkmk', 'kern', 'liga'], hinting=False,
                                                   name_IDs=[0, 1, 2], notdef_outline=True))
            sub_.populate(text=s['preview_text'])
            sub_.subset(fnt)
            fnt.flavor = None
            preview = job.dir / 'preview.ttf'
            fnt.save(str(preview))
        except Exception:
            preview = None
    job.progress(1.0, 'Đã kiểm font')
    return {'ok': True, 'family': fam[:80], 'style': sub[:40], 'glyphs': len(f.getGlyphOrder()),
            'preview_path': str(preview) if preview else None,
            'vn_missing': ''.join(missing[:40]), 'vn_ok': not missing,
            'ofl': 'open font license' in lic.lower() or 'scripts.sil.org/ofl' in lic.lower() or 'openfontlicense' in lic.lower(),
            'warnings': list(src.warnings)[:6]}


def _gate_dict(g, engines):
    d = {'status': 'passed' if g.passed else 'failed', 'engines': engines,
         'release_gate': g.stats.get('release_gate'), 'font_sha256': g.stats.get('font_sha256'),
         'codes_sha256': g.stats.get('codes_sha256'), 'pdf_sha256': g.stats.get('pdf_sha256')}
    if not g.passed:
        d['failures'] = [str(x)[:300] for x in g.failures[:8]]
    return {k: v for k, v in d.items() if v is not None}


def op_protect(job: Job, s):
    import hashlib as _h
    from shield.core import fidelity, html as shtml
    from shield.core.builder import strip_hinting
    from shield.core.keys import new_key
    from shield.core.pdf import write_pdf
    from shield.core.protect import ProtectOptions, protect
    from shield.errors import FidelityFailure, ShieldError
    out = Path(s['out_dir'])
    out.mkdir(parents=True, exist_ok=True)
    job.progress(0.05, 'Kiểm font')
    src = _load_font(s['font'])
    texts = _paragraphs(s['text_path'])
    budget = float(s.get('max_seconds') or 300)
    t0 = time.perf_counter()

    def left():
        return max(5.0, budget - (time.perf_counter() - t0))
    artifacts, refused = [], []
    reference = strip_hinting(src.data)
    if 'html' in s['outputs']:
        job.progress(0.15, 'Dựng trang HTML (remap)')
        from shield import adaptive
        try:
            plan = adaptive.choose(src, texts, chromium_widths=fidelity.RELEASE_WIDTHS, key=new_key())
            doc, codes, gate = plan.document, plan.codes, plan.gate
            page = shtml.page(doc, codes, a11y=s.get('a11y', 'none'), title=s.get('title') or 'Tài liệu được bảo vệ',
                              responsive=True)          # phones show it at their own width
            data = page.encode('utf-8')
            p = out / 'protected.html'
            p.write_bytes(data)
            engines = 'FreeType + Chromium (ngắt dòng %s px, điểm ảnh %s px)' % (
                '/'.join(map(str, fidelity.LINEBREAK_WIDTHS)), '/'.join(map(str, fidelity.RELEASE_WIDTHS)))
            sample = ''.join(codes[0])[:120] if codes else ''
            artifacts.append({'kind': 'html', 'path': str(p), 'sha256': _sha(data), 'mode': doc.options.mode,
                              'gate': _gate_dict(gate, engines), 'dom_sample': sample,
                              'strategy': str(getattr(plan, 'strategy', ''))[:40]})
        except FidelityFailure as exc:
            refused.append({'kind': 'html', 'code': exc.code, 'message': str(exc)[:500],
                            'failures': [str(x)[:240] for x in (exc.details.get('failures') or [])][:6]})
        except ShieldError as exc:
            refused.append({'kind': 'html', 'code': exc.code, 'message': str(exc)[:500]})
    if 'pdf' in s['outputs']:
        job.progress(0.55, 'Dựng PDF (unit)')
        try:
            pdoc = protect(src, texts, ProtectOptions(mode='unit', max_seconds=left()),
                           key=_h.sha256(b'shield-pdf|' + new_key()).digest())
            res = write_pdf(pdoc)
            job.progress(0.7, 'Kiểm PDF bằng MuPDF (96/144/192 dpi) và lớp chữ')
            g = fidelity.pdf_check(pdoc, res, reference=reference, deadline=time.perf_counter() + left())
            gd = _gate_dict(g, 'MuPDF %s dpi + lớp chữ' % '/'.join(map(str, g.stats['dpis'])))
            if g.passed and gd.get('pdf_sha256') == _sha(res.data):
                p = out / 'protected.pdf'
                p.write_bytes(res.data)
                job.progress(0.85, 'Tạo ảnh xem trước')
                ref = reference_pdf(pdoc, reference)
                (out / 'before.png').write_bytes(_png(ref))
                (out / 'after.png').write_bytes(_png(res.data))
                artifacts.append({'kind': 'pdf', 'path': str(p), 'sha256': _sha(res.data), 'pages': res.pages,
                                  'mode': 'unit', 'gate': gd,
                                  'extract_before': chr(10).join(t for t in texts if t)[:240], 'extract_after': _pdf_text(res.data, 240),
                                  'before_png': str(out / 'before.png'), 'after_png': str(out / 'after.png')})
            else:
                refused.append({'kind': 'pdf', 'code': 'fidelity_failure',
                                'message': 'PDF không qua kiểm tra hiển thị nên không được xuất',
                                'failures': gd.get('failures', [])})
        except ShieldError as exc:
            refused.append({'kind': 'pdf', 'code': exc.code, 'message': str(exc)[:500]})
    job.progress(1.0, 'Xong')
    return {'ok': bool(artifacts), 'artifacts': artifacts, 'refused': refused,
            'chars': sum(len(t) for t in texts), 'paragraphs': len(texts)}


def _trace_env(s, create=False):
    from shield.trace.registry import IssuerKey, Registry
    key = IssuerKey.load_or_create(s['key']) if create else IssuerKey.load(s['key'])
    return key, Registry(s['registry'], create=create)


def op_register(job: Job, s):
    from shield.trace import tracer
    from shield.core.builder import strip_hinting
    job.progress(0.05, 'Kiểm font')
    src = _load_font(s['font'])
    texts = _paragraphs(s['text_path'])
    key, reg = _trace_env(s, create=True)
    try:
        job.progress(0.2, 'Dựng tài liệu Trace (unit, dấu yshift, mã Tardos)')
        td = tracer.register_document(reg, key, src, texts, tracer.TraceParams())
        job.progress(0.8, 'Tạo ảnh xem trước (font gốc, không mang dấu)')
        prev = Path(s['out_dir']) / 'reference.png'
        prev.parent.mkdir(parents=True, exist_ok=True)
        from types import SimpleNamespace
        opts = SimpleNamespace(lang='vi')
        prev.write_bytes(_png(reference_pdf(SimpleNamespace(texts=td.texts, options=opts), strip_hinting(src.data))))
        return {'ok': True, 'doc_id': td.doc_id, 'positions': int(td.n), 'issuer_id': key.issuer_id,
                'line_break_risks': int(td.line_break_risks or 0), 'preview_png': str(prev)}
    finally:
        reg.close()


def op_issue(job: Job, s):
    from shield.errors import FidelityFailure, ShieldError
    from shield.trace import tracer
    job.progress(0.02, 'Kiểm font')
    src = _load_font(s['font'])
    key, reg = _trace_env(s)
    out = Path(s['out_dir'])
    out.mkdir(parents=True, exist_ok=True)
    try:
        td = tracer.TracedDocument(reg.document(s['doc_id']))
        # an interrupted earlier attempt may have registered a copy under this label without delivering it:
        # mark it refused (never an accusation candidate) before issuing again
        existing = {}
        for idx, label, refused in reg.copy_status(td.doc_id):
            if refused is None:
                existing.setdefault(label, []).append(idx)
        results = []
        n = len(s['copies'])
        for i, c in enumerate(s['copies']):
            cid = c['copy_id']
            job.progress(0.05 + 0.9 * i / max(n, 1), 'Phát hành bản %d/%d' % (i + 1, n), done=i, total=n)
            for idx in existing.get(cid, []):
                reg.refuse_copy(td.doc_id, idx, reason='interrupted issuance, not delivered')
            try:
                r = tracer.issue_copy_pdf(reg, key, td, cid, source=src)
                data = r['pdf']
                gate = r['gate']
                if not isinstance(gate, dict) or gate.get('pdf_sha256') != _sha(data):
                    reg.refuse_copy(td.doc_id, r['copy_index'], reason='artifact bytes differ from the checked bytes')
                    results.append({'copy_id': cid, 'status': 'refused', 'copy_index': r['copy_index'],
                                    'error': 'byte_mismatch'})
                    continue
                p = out / ('%s.pdf' % cid)
                p.write_bytes(data)
                results.append({'copy_id': cid, 'status': 'ready', 'copy_index': r['copy_index'], 'path': str(p),
                                'sha256': gate['pdf_sha256'], 'pages': r['layout'].pages,
                                'gate': {'status': 'passed', 'engines': gate.get('engines')}})
                job.partial(results[-1])         # a cut job still delivers the copies finished so far
            except FidelityFailure as exc:
                results.append({'copy_id': cid, 'status': 'refused', 'copy_index': exc.details.get('copy_index'),
                                'error': 'fidelity_failure', 'message': str(exc)[:300]})
            except ShieldError as exc:
                results.append({'copy_id': cid, 'status': 'refused', 'error': exc.code, 'message': str(exc)[:300]})
        job.progress(1.0, 'Đã phát hành', done=n, total=n)
        return {'ok': any(r['status'] == 'ready' for r in results), 'copies': results}
    finally:
        reg.close()


def _image_gray(path: Path):
    from PIL import Image
    import cv2
    from shield.errors import InputRejected
    from shield.app import config
    Image.MAX_IMAGE_PIXELS = config.MAX_IMAGE_PIXELS
    try:
        with Image.open(path) as im:
            w, h = im.size
            if w * h > config.MAX_IMAGE_PIXELS or min(w, h) < 64:
                raise InputRejected('ảnh quá lớn hoặc quá nhỏ (%dx%d)' % (w, h))
            if im.format not in ('PNG', 'JPEG'):
                raise InputRejected('chỉ nhận ảnh PNG hoặc JPEG')
    except InputRejected:
        raise
    except Exception:
        raise InputRejected('ảnh không đọc được')
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise InputRejected('ảnh không đọc được')
    import numpy as np
    return img.astype(np.float32)


def op_verify(job: Job, s):
    from shield.app import config
    from shield.trace import raster, tracer
    key, reg = _trace_env(s)
    try:
        td = tracer.TracedDocument(reg.document(s['doc_id']))
        p = Path(s['evidence_path'])
        if s['kind'] == 'pdf':
            job.progress(0.2, 'Đọc dấu từ PDF')
            data = p.read_bytes()
            llr, info = tracer.extract_vector_pdf(data, td)
            manifest = tracer.read_manifest_pdf(data)
            job.progress(0.7, 'Đối chiếu với các bản đã phát hành')
            rep = tracer.verify(reg, key, td, llr, alpha=config.TRACE_ALPHA, manifest=manifest, channel='vector')
            reps = [(None, rep)]
        else:
            img = _image_gray(p)
            pages = [int(x) for x in s.get('pages') or [0]][:8]
            alpha = config.TRACE_ALPHA / len(pages)      # several pages tried = several decisions (Bonferroni)
            reps = []
            for k, pg in enumerate(pages):
                job.progress(0.1 + 0.8 * k / len(pages), 'Đọc dấu từ ảnh (trang %d)' % (pg + 1))
                llr, info = raster.extract_raster_pdf([img], td, page_numbers=[pg])
                reps.append((pg, tracer.verify(reg, key, td, llr, alpha=alpha, channel='raster-scan')))
        order = {'copy identified': 0, 'several copies identified (collusion or mixed evidence)': 1}
        reps.sort(key=lambda x: order.get(x[1]['decision'], 9))
        page, best = reps[0]
        summ = tracer.summary(best)
        summ['page_tested'] = page
        summ['pages_tried'] = [pg for pg, _ in reps]
        job.progress(1.0, 'Xong')
        return {'ok': True, 'summary': summ}
    finally:
        reg.close()


OPS = {'audit': op_audit, 'font': op_font, 'protect': op_protect, 'register': op_register, 'issue': op_issue,
       'verify': op_verify}


def main(argv=None):
    argv = argv or sys.argv[1:]
    job = Job(Path(argv[0]))
    limit = float(job.spec.get('wall_seconds') or 600)

    def fire():
        try:
            job.finish({'ok': False, 'error': {'code': 'limit_exceeded', 'message': 'tác vụ vượt quá %d giây' % limit}})
        finally:
            os._exit(2)
    t = threading.Timer(limit, fire)
    t.daemon = True
    t.start()
    from shield.errors import ShieldError
    try:
        res = OPS[job.spec['op']](job, job.spec)
        job.finish(res)
        return 0
    except ShieldError as exc:
        job.finish({'ok': False, 'error': {'code': exc.code, 'message': str(exc)[:600]}})
        return 2
    except MemoryError:
        job.finish({'ok': False, 'error': {'code': 'limit_exceeded', 'message': 'tác vụ vượt giới hạn bộ nhớ'}})
        return 2
    except Exception as exc:
        if os.environ.get('SHIELD_DEBUG') == '1':
            traceback.print_exc()
        else:
            # code locations and the type only (the message can carry document text): the runner reads them from
            # stderr.log for the error report (telemetry.where_from_traceback), then deletes the job folder
            traceback.print_tb(exc.__traceback__, file=sys.stderr)
            print(type(exc).__name__, file=sys.stderr, flush=True)
        job.finish({'ok': False, 'error': {'code': 'internal_error', 'message': type(exc).__name__}})
        return 1


if __name__ == '__main__':
    sys.exit(main())
