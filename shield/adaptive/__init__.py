"""Shield Adaptive: choose the protection strategy per font and document, gate-driven, with fallbacks.

    plan = adaptive.choose(source, paragraphs)
    doc, codes = plan.document, plan.codes      # exactly the build and the codes that passed the gate

Production routing (owner scope decision S-01): remap, then unit. Fragment candidates are research
(experimental opt-in, REMEDIATION-LOG S-01) and are tried first only when `experimental=True` or
SHIELD_EXPERIMENTAL=1. Each candidate is built ONCE for the whole document with the caller's key, and that
build is gated by fidelity.release_check: the FreeType gate under the chosen profile at every size and, by
default, Chromium (line breaking measured at LINEBREAK_WIDTHS, pixels at `chromium_widths` = RELEASE_WIDTHS;
REMEDIATION-LOG R-001); `chromium_widths=()` is the explicit FreeType + static line-break opt-out. The
document returned is the document that passed, and `plan.codes` the codes that were gated; the attempt records
the SHA-256 of the gated font bytes, which equals `plan.document.font_bytes(fmt)` (REMEDIATION-LOG A3: the gate
used to check a build keyed differently from the one returned). `sample_chars` gates only the first
paragraphs of that build (faster; a sample can pass where the whole text fails). Nothing is tuned per font.

If no candidate passes, `choose` raises FidelityFailure (fail closed) with every attempt in the details.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from shield.core import fidelity
from shield.core.fragment import FragmentConfig
from shield.core.keys import drbg, new_key
from shield.core.protect import ProtectOptions, protect
from shield.errors import FidelityFailure

CANDIDATES = [
    ('fragment-3', lambda h: ProtectOptions(mode='fragment', homophones=h, experimental=True)),
    ('fragment-2', lambda h: ProtectOptions(mode='fragment', homophones=h, experimental=True,
                                            fragment=FragmentConfig(pieces=2, clearance_em=0.035))),
    ('unit', lambda h: ProtectOptions(mode='unit', homophones=h, experimental=h > 1)),
    ('remap', lambda h: ProtectOptions(mode='remap', homophones=h, experimental=h > 1)),
]
PRODUCTION = ['remap', 'unit']                                   # default routing
RESEARCH = ['fragment-3', 'fragment-2', 'unit', 'remap']         # order of measured L1 resistance (experimental)


@dataclass
class Plan:
    strategy: str
    options: ProtectOptions
    document: object
    attempts: list = field(default_factory=list)
    profile: dict | None = None
    seconds: float = 0.0
    codes: list = field(default_factory=list)       # the copy codes that were gated
    gate: object = None                             # fidelity.GateResult of the returned build


def _profile(source):
    """Font profile for analysis (recorded in the plan, never used to choose). font_profiler opens a path or a
    file object; it used to receive raw bytes, raised TypeError and the profile was silently an error entry
    (external Sans AI benchmark, 2026-12-11)."""
    import io
    try:
        import font_profiler
        data = source.data if hasattr(source, 'data') else source
        p = font_profiler.profile_font(io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data)
        sig = p.get('signals') or {}
        return {'stem': sig.get('stem'), 'fingerprint': p.get('fingerprint'), 'format': p.get('format')}
    except Exception as exc:                       # informational only: recorded, never raised
        return {'error': '%s: %s' % (type(exc).__name__, str(exc)[:120])}


def choose(source, paragraphs, *, objective='protection', profile='default', key=None, homophones=1,
           sizes=(14, 18, 32), candidates=None, with_profile=False, sample_chars=None, experimental=None,
           chromium_widths=None, browser=None, fmt='woff2'):
    from shield import buildmode
    t0 = time.perf_counter()
    key = key or new_key()
    exp = buildmode.experimental_enabled() if experimental is None else bool(experimental)
    if buildmode.current() != 'standard' or not exp:
        homophones = 1
    names = list(candidates or (RESEARCH if exp else PRODUCTION))
    if not exp:
        blocked = [n for n in names if n.startswith('fragment')]
        if blocked:
            raise buildmode.ExperimentalFeature('candidates %s are experimental (opt in with experimental=True)'
                                                % blocked, features=blocked)
    if buildmode.current() == 'strict':
        names = [n for n in names if n == 'remap']
    makers = dict(CANDIDATES)
    attempts, passing = [], []
    for name in names:
        opts = makers[name](homophones)
        t = time.perf_counter()
        try:
            doc = protect(source, paragraphs, opts, key=key)
            codes = doc.encode(homophone_rng=drbg(key, 'adaptive-h', name))
            g = fidelity.release_check(doc, codes, fmt=fmt, profile=profile, sizes=sizes,
                                       chromium_widths=chromium_widths, browser=browser, sample_chars=sample_chars)
            w = g.stats['worst'] or {}
            att = {'strategy': name, 'passed': g.passed, 'failures': g.failures[:3],
                   'blur_max': round(w.get('blur_max', -1), 2), 'mean': round(w.get('mean', -1), 3),
                   'line_break_risks': g.stats['line_break_risks'], 'font_sha256': g.stats['font_sha256'],
                   'woff2_bytes': len(doc.font_bytes('woff2')), 'seconds': round(time.perf_counter() - t, 2)}
        except Exception as exc:
            doc = codes = g = None
            att = {'strategy': name, 'passed': False, 'error': '%s: %s' % (type(exc).__name__, str(exc)[:200])}
        attempts.append(att)
        if att['passed']:
            passing.append((name, opts, att, doc, codes, g))
            if objective == 'protection':
                break
    if not passing:
        raise FidelityFailure('no strategy passed the %s fidelity gate' % profile, attempts=attempts)
    if objective == 'size':
        best = min(passing, key=lambda x: x[2]['woff2_bytes'])
    elif objective == 'fidelity':
        best = min(passing, key=lambda x: (x[2]['mean'], x[2]['blur_max']))
    else:
        best = passing[0]
    name, opts, _att, doc, codes, g = best
    return Plan(strategy=name, options=opts, document=doc, attempts=attempts, codes=codes, gate=g,
                profile=_profile(source) if with_profile else None, seconds=round(time.perf_counter() - t0, 2))
