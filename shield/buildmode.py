"""Build modes for the mechanisms that touch US 9,442,898 and US 10,755,375 (engineering switch, NOT legal advice).

standard     everything enabled: homophones (several codes per glyph), glyph modes (unit/fragment), Trace glyph
             variants (one character drawn by visually equivalent but different glyphs in different copies and
             positions, decoded by a distance / matched-filter rule).
no-variants  no homophones (exactly one code per glyph) and no Trace glyph variants (TraceParams.family must be
             'none'; Trace = PDF layout channel + signed manifest). Glyph modes stay available. Caveat for
             counsel: unit/fragment modes fold kerning into per-unit advances, so one letter can be drawn by
             several glyphs that differ only in advance (identical outline) at different positions.
strict       no-variants + Core remap mode only (original glyph data copied unmodified under one code per
             character; kerning stays in GPOS). Anti-extraction is then cmap-shuffle class: it stops DOM / text
             layer extraction (L0) but not per-glyph template matching (L1).

Select with the environment variable SHIELD_BUILD_MODE or `--build-mode` on the CLI. Which claim elements a
mode touches is summarised in docs/ARCHITECTURE.md; the owner must consult a patent attorney before any US
commercial use.

Experimental features (owner decision at the end of the R&D phase, REMEDIATION-LOG S-01): fragment mode (and
its pen schemes), the decoy code space and more than one code per glyph (homophones > 1) are research
mechanisms with no measured benefit against the attacks that matter (F-001) and extra fidelity and
maintenance cost. Partial protection of an existing page (`html.rewrite`, CLI `--input page.html`) is
experimental too (REMEDIATION-LOG R-006): the publisher's CSS (media queries, :hover, ::first-line, print
styles ...) can restyle the protected text in ways the page comparison at two viewports does not see. They
are off by default and need an explicit opt-in: ProtectOptions(experimental=True), the environment variable
SHIELD_EXPERIMENTAL=1 or `--experimental` on the CLI. Production default: remap mode, one code per character,
whole-page / whole-block generation (Shield writes the CSS of the protected text); unit mode stays supported.
"""
from __future__ import annotations

import os

from shield.errors import ShieldError

MODES = ('standard', 'no-variants', 'strict')


class BuildModeRestriction(ShieldError):
    code = 'build_mode_restriction'


class ExperimentalFeature(ShieldError):
    """A research mechanism was requested without the explicit experimental opt-in."""
    code = 'experimental_feature'


EXPERIMENTAL_ENV = 'SHIELD_EXPERIMENTAL'


def experimental_enabled(options=None) -> bool:
    if options is not None and getattr(options, 'experimental', False):
        return True
    return os.environ.get(EXPERIMENTAL_ENV, '').strip().lower() in ('1', 'true', 'yes', 'on')


def experimental_features(options) -> list:
    out = []
    if options.mode == 'fragment':
        out.append('mode=fragment')
    if options.codes == 'decoy':
        out.append('codes=decoy')
    if options.homophones > 1:
        out.append('homophones=%d' % options.homophones)
    return out


PARTIAL_PROTECTION = 'partial protection of an existing page (html.rewrite / --input page.html)'


def check_partial_protection(options=None, experimental=None):
    """Partial protection rewrites a page whose CSS Shield does not control (R-006): experimental opt-in."""
    if experimental or experimental_enabled(options):
        return
    raise ExperimentalFeature('%s is experimental: the publisher\'s CSS (media queries, state and pseudo-element '
                              'styles) can change the protected text where the check does not look; opt in with '
                              'experimental=True, SHIELD_EXPERIMENTAL=1 or --experimental, or generate the page / '
                              'block with html.page (production path)' % PARTIAL_PROTECTION,
                              features=['partial_protection'])


def current() -> str:
    m = os.environ.get('SHIELD_BUILD_MODE', 'standard').strip().lower()
    if m not in MODES:
        raise BuildModeRestriction('unknown SHIELD_BUILD_MODE %r (use one of %s)' % (m, ', '.join(MODES)))
    return m


def check_protect(options, mode=None):
    feats = experimental_features(options)
    if feats and not experimental_enabled(options):
        raise ExperimentalFeature('experimental feature(s) %s need an explicit opt-in (ProtectOptions(experimental='
                                  'True), SHIELD_EXPERIMENTAL=1 or --experimental); production default: remap mode, '
                                  'one code per character' % ', '.join(feats), features=feats)
    mode = mode or current()
    if mode == 'standard':
        return
    if options.homophones != 1:
        raise BuildModeRestriction('build mode %s: homophones must be 1 (got %d)' % (mode, options.homophones))
    if options.variants is not None and getattr(options.variants, 'family', None) not in ('jitter',):
        raise BuildModeRestriction('build mode %s: glyph variants are disabled' % mode)
    if mode == 'strict' and options.mode != 'remap':
        raise BuildModeRestriction('build mode strict: only remap mode is available (got %s)' % options.mode)


def check_trace(params, mode=None):
    mode = mode or current()
    if mode == 'standard':
        return
    if params.family != 'none':
        raise BuildModeRestriction('build mode %s: Trace glyph variants are disabled; use family="none" with '
                                   'layout_pt > 0 (PDF layout channel)' % mode)
    if mode == 'strict':
        raise BuildModeRestriction('build mode strict: Trace needs a glyph mode for its PDF output; use '
                                   'no-variants for layout-only Trace')
