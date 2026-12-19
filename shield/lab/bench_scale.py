"""Scalability (H11): protect time / font size vs. text length, and Trace issue/verify cost vs. copies.

    python -m shield.lab.bench_scale [--font-split dev] [--fonts 2]

Timings: wall-clock (perf_counter) and CPU time of this process (process_time; less sensitive to other
load on a shared machine). The machine load is recorded at start and end. Output: shield/results/scale.json.
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

import numpy as np

from shield.core.keys import derive
from shield.core.protect import ProtectOptions, protect
from shield.lab import corpus
from shield.lab.bench_core import environment
from shield.lab.fonts import DATA, cached_source
from shield.lab.manifest import load as load_manifest
from shield.trace import tracer
from shield.trace.registry import IssuerKey, Registry

RESULTS = Path(__file__).resolve().parents[1] / 'results'
SEED = b'vfe-shield-bench-scale-2026-12-10'


def peak_rss_mb():
    """Peak working set of this process so far (Windows GetProcessMemoryInfo; None elsewhere)."""
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                        ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                        ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32, psapi = ctypes.WinDLL('kernel32'), ctypes.WinDLL('psapi')
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.PeakWorkingSetSize / 2 ** 20, 1)
    except Exception:
        pass
    return None


def machine_load():
    """CPU load (%) and the number of other python processes, to qualify wall-clock timings."""
    import subprocess
    out = {}
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-Command',
                            '(Get-CimInstance Win32_Processor | Measure-Object LoadPercentage -Average).Average'],
                           capture_output=True, text=True, timeout=60)
        out['cpu_load_percent'] = float(r.stdout.strip() or 'nan')
        r = subprocess.run(['powershell', '-NoProfile', '-Command', '(Get-Process python -ErrorAction SilentlyContinue).Count'],
                           capture_output=True, text=True, timeout=60)
        out['python_processes'] = int(r.stdout.strip() or 0)
    except Exception as exc:
        out['error'] = repr(exc)
    return out


def _words(n):
    txt = corpus.sets()['chapter'] + corpus.kieu()
    out, k = [], 0
    for p in txt:
        w = p.split()
        if k + len(w) > n:
            out.append(' '.join(w[:n - k]))
            break
        out.append(p)
        k += len(w)
    return out


def run(split='dev', nfonts=2, lengths=(250, 1000, 4000, 16000, 30000), copies=(10, 100, 1000, 5000)):
    fonts = load_manifest(split=split)[:nfonts]
    rows = []
    load_start = machine_load()
    print('machine load at start', load_start, flush=True)
    for r in fonts:
        src = cached_source(r['path'])
        for n in lengths:
            pars = _words(n)
            words = sum(len(p.split()) for p in pars)
            for mode in ('remap', 'unit', 'fragment'):
                t, c = time.perf_counter(), time.process_time()
                doc = protect(src, pars, ProtectOptions(mode=mode), key=derive(SEED, r['slug'], mode, n))
                el, cel = time.perf_counter() - t, time.process_time() - c
                t, c = time.perf_counter(), time.process_time()
                w2 = len(doc.font_bytes('woff2'))
                tw, ctw = time.perf_counter() - t, time.process_time() - c
                rows.append({'kind': 'protect', 'font': r['slug'], 'split': r['split'], 'mode': mode, 'words': words,
                             'chars': sum(len(p) for p in pars), 'seconds': round(el, 3), 'woff2_seconds': round(tw, 3),
                             'cpu_seconds': round(cel, 3), 'woff2_cpu_seconds': round(ctw, 3),
                             'woff2_bytes': w2, 'glyphs': doc.glyph_count(), 'stats': doc.stats,
                             'process_peak_rss_mb': peak_rss_mb()})
                print(r['slug'], mode, words, '%.2fs' % el, w2, flush=True)
    # Trace: issue N copies, verify against N copies (registry in a scratch dir)
    tmp = Path(tempfile.mkdtemp(dir=DATA / 'scratch'))
    key = IssuerKey.load_or_create(tmp / 'issuer.json')
    reg = Registry(tmp / 'reg.sqlite')
    src = cached_source(fonts[0]['path'])
    td = tracer.register_document(reg, key, src, _words(1000), tracer.TraceParams(core_mode='unit'))
    issued = 0
    for N in copies:
        t, c = time.perf_counter(), time.process_time()
        before = issued
        while issued < N:
            tracer.issue_copy(reg, key, td, 'c%d' % issued, manifest_meta=False)
            issued += 1
        t_issue, c_issue = time.perf_counter() - t, time.process_time() - c
        llr = np.where(tracer.copy_bits(key, td, 3, reg.copy_nonce(td.doc_id, 3)) == 1, 3.0, -3.0)
        t, c = time.perf_counter(), time.process_time()
        rep = tracer.verify(reg, key, td, llr)
        t_ver, c_ver = time.perf_counter() - t, time.process_time() - c
        rows.append({'kind': 'trace', 'copies': N, 'positions': td.n, 'issue_seconds_increment': round(t_issue, 2),
                     'issued_in_increment': issued - before, 'issue_cpu_seconds_increment': round(c_issue, 2),
                     'verify_cpu_seconds': round(c_ver, 2),
                     'verify_seconds': round(t_ver, 2), 'decision': rep['decision'], 'process_peak_rss_mb': peak_rss_mb(),
                     'accused': [a['copy_index'] for a in rep.get('accused', [])]})
        print('trace', N, 'verify %.2fs' % t_ver, rep['decision'], flush=True)
    out = RESULTS / 'scale.json'
    load_end = machine_load()
    out.write_text(json.dumps({'config': {'fonts': [f['slug'] for f in fonts], 'lengths_words': list(lengths),
                                          'copies': list(copies)}, 'environment': environment(),
                               'machine_load': {'start': load_start, 'end': load_end}, 'rows': rows},
                              ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print('wrote', out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--split', default='dev')
    ap.add_argument('--fonts', type=int, default=2)
    a = ap.parse_args()
    run(a.split, a.fonts)
