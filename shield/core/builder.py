"""Building the shielded font.

Two builders:

* `build_glyph_font` - a fresh font whose glyphs are given as drawing ops with advances (fragment and
  unit modes). No GSUB/GPOS/kern: positions are baked into advances, so every renderer lays it out the same.
  Vertical metrics, OS/2 and post fields are copied from the source so line height and clipping are
  unchanged. `hmtx` left side bearing = glyph xMin (Phase I trap A36).
* `build_remap_font` - the source font subset to the used glyphs with hinting and OpenType layout kept;
  only the cmap is replaced (characters -> private codes). Bit-identical rendering, minimal protection.

Both rename the family (OFL Reserved Font Names are never reused), keep the copyright notice and licence
text in the name table (OFL condition 2), store no glyph names (post 3.0) and can emit TTF/OTF or WOFF2.
"""
from __future__ import annotations

import math

import io
from dataclasses import dataclass

from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

from .outlines import cff_charstring, replay, round_ops, tt_glyph

OS2_COPY = ('version', 'xAvgCharWidth', 'usWeightClass', 'usWidthClass', 'fsType', 'ySubscriptXSize',
            'ySubscriptYSize', 'ySubscriptXOffset', 'ySubscriptYOffset', 'ySuperscriptXSize', 'ySuperscriptYSize',
            'ySuperscriptXOffset', 'ySuperscriptYOffset', 'yStrikeoutSize', 'yStrikeoutPosition', 'sFamilyClass',
            'panose', 'ulCodePageRange1', 'ulCodePageRange2', 'achVendID', 'fsSelection', 'sTypoAscender',
            'sTypoDescender', 'sTypoLineGap', 'usWinAscent', 'usWinDescent', 'sxHeight', 'sCapHeight',
            'usDefaultChar', 'usBreakChar', 'usMaxContext', 'usLowerOpticalPointSize', 'usUpperOpticalPointSize')
SHIELD_NOTE = 'Modified by VFE Shield (glyph remapping for anti-extraction).'


@dataclass
class GlyphSpec:
    ops: list
    advance: int


def _style(src):
    name = src['name']
    sub = name.getDebugName(17) or name.getDebugName(2) or 'Regular'
    return str(sub)


def _names(fb, src, family, extra_note=''):
    name = src['name'] if 'name' in src else None

    def get(i):
        return str(name.getDebugName(i) or '') if name else ''

    style = _style(src) if name else 'Regular'
    copyright_ = get(0)
    note = SHIELD_NOTE + ((' ' + extra_note) if extra_note else '')
    # Only what the licence requires (OFL condition 2: copyright notice + licence) is kept. The source version
    # string, designer and manufacturer named the exact public font to match outlines against (red team R2,
    # 2026-12-13), so they are not copied; the style name is generic.
    rec = {
        'copyright': (copyright_ + ' ' if copyright_ else '') + note,
        'familyName': family,
        'styleName': 'Regular',
        'uniqueFontIdentifier': '%s;Regular' % family,
        'fullName': '%s Regular' % family,
        'psName': ('%s-Regular' % family).replace(' ', '')[:63],
        'version': 'Version 1.000',
    }
    lic, url = get(13), get(14)
    if lic:
        rec['licenseDescription'] = lic
    if url:
        rec['licenseInfoURL'] = url
    fb.setupNameTable(rec, mac=False)


def _copy_os2(fb, src, codes):
    s = src['OS/2']
    fb.setupOS2()
    os2 = fb.font['OS/2']
    for attr in OS2_COPY:
        if hasattr(s, attr):
            setattr(os2, attr, getattr(s, attr))
    os2.version = max(getattr(s, 'version', 4), 2) if getattr(s, 'version', 4) >= 2 else 4
    for attr in ('sxHeight', 'sCapHeight', 'usDefaultChar', 'usBreakChar', 'usMaxContext'):
        if not hasattr(os2, attr):
            setattr(os2, attr, 0)
    if codes:
        bmp = [c for c in codes if c <= 0xFFFF]
        os2.usFirstCharIndex = min(bmp) if bmp else 0xFFFF
        os2.usLastCharIndex = max(bmp) if bmp else 0xFFFF
    # Unicode ranges: Basic Latin (space) + Private Use Area (bit 60) + supplementary (bit 57) if used
    r1, r2 = 1, (1 << (60 - 32)) | ((1 << (57 - 32)) if any(c > 0xFFFF for c in codes) else 0)
    os2.ulUnicodeRange1, os2.ulUnicodeRange2, os2.ulUnicodeRange3, os2.ulUnicodeRange4 = r1, r2, 0, 0


def _copy_metrics(fb, src):
    hh = src['hhea']
    fb.setupHorizontalHeader(ascent=hh.ascent, descent=hh.descent, lineGap=hh.lineGap,
                             caretSlopeRise=hh.caretSlopeRise, caretSlopeRun=hh.caretSlopeRun,
                             caretOffset=getattr(hh, 'caretOffset', 0))
    post = src['post'] if 'post' in src else None
    fb.setupPost(keepGlyphNames=False, italicAngle=post.italicAngle if post else 0,
                 underlinePosition=post.underlinePosition if post else -100,
                 underlineThickness=post.underlineThickness if post else 50,
                 isFixedPitch=post.isFixedPitch if post else 0)
    head = fb.font['head']
    s = src['head']
    head.macStyle = s.macStyle
    head.lowestRecPPEM = s.lowestRecPPEM
    head.fontDirectionHint = 2
    head.created = head.modified = s.created


def _cmap(fb, cmap):
    fb.setupCharacterMap(cmap)


def build_glyph_font(src: TTFont, glyphs: list, cmap: dict, *, family: str, notdef_ops=None,
                     space_advance: int = 250, cff: bool = False, extra_note: str = '') -> TTFont:
    """glyphs: list of GlyphSpec; glyph i is named 'g%05d' % i. cmap: code -> glyph index or 'space'."""
    upm = src['head'].unitsPerEm
    names = ['.notdef', 'space'] + ['g%05d' % i for i in range(len(glyphs))]
    specs = {'.notdef': GlyphSpec(notdef_ops or [], max(1, upm // 2)), 'space': GlyphSpec([], space_advance)}
    for i, g in enumerate(glyphs):
        specs['g%05d' % i] = g
    fb = FontBuilder(upm, isTTF=not cff)
    fb.setupGlyphOrder(names)
    real_cmap = {}
    for code, target in cmap.items():
        real_cmap[code] = target if isinstance(target, str) else 'g%05d' % target
    _cmap(fb, real_cmap)
    metrics = {}
    if cff:
        charstrings = {}
        for n in names:
            sp = specs[n]
            ops = round_ops(sp.ops)
            charstrings[n] = cff_charstring(ops, sp.advance)
        ps = ('%s-%s' % (family, _style(src))).replace(' ', '')[:63]
        fb.setupCFF(ps, {'FullName': ps, 'FamilyName': family}, charstrings, {})
        from fontTools.pens.boundsPen import BoundsPen
        for n in names:                 # lsb = xMin of the (rounded) outline, computed from the ops
            bp = BoundsPen(None)
            replay(round_ops(specs[n].ops), bp)
            metrics[n] = (specs[n].advance, int(math.floor(bp.bounds[0])) if bp.bounds else 0)
    else:
        glyf = {n: tt_glyph(specs[n].ops) for n in names}
        fb.setupGlyf(glyf)
        gt = fb.font['glyf']
        for n in names:
            g = gt[n]
            g.recalcBounds(gt)
            metrics[n] = (specs[n].advance, g.xMin if g.numberOfContours else 0)
    fb.setupHorizontalMetrics(metrics)
    _copy_metrics(fb, src)
    _copy_os2(fb, src, list(real_cmap))
    _names(fb, src, family, extra_note)
    if 'gasp' in src:
        fb.font['gasp'] = src['gasp']
    fb.setupMaxp()
    return fb.font


def build_remap_font(src: TTFont, char_codes: dict, *, family: str, keep_hinting: bool = True,
                     extra_note: str = '', plain=(), src_data: bytes | None = None, noise: int = 0, rng=None,
                     shuffle: bool = False) -> TTFont:
    """Subset `src` to the characters in char_codes ({char codepoint: [private codes]}) and `plain` (characters
    served as themselves) keeping layout features and hinting, then replace the cmap with the private codes
    and the plain characters.

    With `rng` (a keyed DRBG): `noise` > 0 moves every outline point by a keyed integer offset of up to `noise`
    units, and `shuffle` puts the glyphs in a keyed order (the subset otherwise keeps the source font's glyph
    order, which identifies letters; red team R2, 2026-12-13). Point indices are unchanged, so hinting and
    variation deltas still apply."""
    from fontTools import subset
    # start from the intake's bytes when given (re-serialising the source first cost time and gave the same font)
    font = TTFont(io.BytesIO(src_data if src_data is not None else _save(src)))
    opts = subset.Options()
    opts.layout_features = ['*']
    opts.name_IDs = ['*']
    opts.name_languages = ['*']
    opts.notdef_outline = True
    opts.glyph_names = False
    opts.hinting = keep_hinting
    opts.legacy_kern = True
    opts.drop_tables = ['DSIG', 'vhea', 'vmtx', 'VORG']
    sub = subset.Subsetter(opts)
    sub.populate(unicodes=[c for c in char_codes if c >= 0] + list(plain) + [0x20, 0xA0])
    sub.subset(font)
    best = font.getBestCmap() or {}
    new = {}
    for cp, codes in char_codes.items():
        g = best.get(cp) if cp >= 0 else font.getGlyphOrder()[0]      # key -1 = visible .notdef
        if g is None:
            continue
        for code in codes:
            new[code] = g
    for cp in plain:
        if cp in best:
            new[cp] = best[cp]
    if 0x20 in best:
        new[0x20] = best[0x20]
    if 0xA0 in best:
        new[0xA0] = best[0xA0]
    elif 0x20 in best:
        new[0xA0] = best[0x20]
    tables = []
    for pid, eid, fmt in ((0, 3, 4), (3, 1, 4), (0, 4, 12), (3, 10, 12)):
        st = CmapSubtable.newSubtable(fmt)
        st.platformID, st.platEncID, st.language = pid, eid, 0
        st.cmap = {c: g for c, g in new.items() if fmt == 12 or c <= 0xFFFF}
        tables.append(st)
    cm = newTable('cmap')
    cm.tableVersion = 0
    cm.tables = tables
    font['cmap'] = cm
    mirror_latn_to_default(font)
    if rng is not None and noise > 0:
        _jitter_font(font, rng, noise)
    if rng is not None and shuffle:
        from fontTools.ttLib.reorderGlyphs import reorderGlyphs
        for tag in list(font.keys()):
            if tag != 'GlyphOrder':
                font[tag]          # decompile every table first
        order = font.getGlyphOrder()
        if 'glyf' in font:
            glyf = font['glyf']
            for name in order:
                glyf[name]         # expand every glyph: a compact composite resolves its component ids with the
                                   # current glyph order, so one expanded after the reorder pointed at wrong glyphs
        rest = order[1:]
        rng.shuffle(rest)
        reorderGlyphs(font, [order[0]] + rest)          # .notdef stays glyph 0
    # rename family (never reuse Reserved Font Names), keep copyright + licence
    fb_names = FontBuilder(font=font)
    _names(fb_names, src, family, extra_note)
    os2 = font['OS/2']
    os2.ulUnicodeRange1, os2.ulUnicodeRange2 = 1, (1 << (60 - 32)) | ((1 << (57 - 32)) if any(c > 0xFFFF for c in new) else 0)
    os2.ulUnicodeRange3 = os2.ulUnicodeRange4 = 0
    bmp = [c for c in new if c <= 0xFFFF]
    os2.usFirstCharIndex, os2.usLastCharIndex = min(bmp), max(bmp)
    return font


def _jitter_font(font: TTFont, rng, amp: int):
    """Keyed integer jitter of every outline point of a TrueType or CFF font, in place (see build_remap_font).
    Composite glyphs keep their component offsets: their components are jittered once."""
    if 'glyf' in font:
        from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates
        glyf, hmtx = font['glyf'], font['hmtx']
        for name in font.getGlyphOrder():
            g = glyf[name]
            if g.isComposite() or not getattr(g, 'numberOfContours', 0) or g.numberOfContours <= 0:
                continue
            # off-curve points only: hinting instructions snap on-curve points to the pixel grid, and moving
            # those changed hinted rendering beyond the release gate at 18 px (probe 2026-12-13); off-curve
            # points are interpolated (IUP), so the curve changes by a fraction of a unit
            g.coordinates = GlyphCoordinates([
                (x, y) if (f & 1) else (x + rng.randint(-amp, amp), y + rng.randint(-amp, amp))
                for (x, y), f in zip(g.coordinates, g.flags)])
        for name in font.getGlyphOrder():         # composites after their components
            g = glyf[name]
            g.recalcBounds(glyf)
            if getattr(g, 'numberOfContours', 0):
                adv, _lsb = hmtx[name]
                hmtx[name] = (adv, g.xMin)
        return
    if 'CFF ' in font:
        from fontTools.pens.recordingPen import DecomposingRecordingPen
        from fontTools.pens.t2CharStringPen import T2CharStringPen
        from .outlines import jitter_ops
        cff = font['CFF '].cff
        top = cff.topDictIndex[0]
        cs = top.CharStrings
        gs = font.getGlyphSet()
        hmtx = font['hmtx']
        for name in font.getGlyphOrder():
            rec = DecomposingRecordingPen(gs)
            gs[name].draw(rec)
            if not rec.value:
                continue
            adv = hmtx[name][0]
            pen = T2CharStringPen(adv, gs)
            for op, pts in jitter_ops(rec.value, rng, amp):
                getattr(pen, op)(*pts)
            c = pen.getCharString(private=cs[name].private, globalSubrs=cs[name].globalSubrs)
            cs[name] = c
        return
    # CFF2 / other outline formats: left unchanged (no jitter)


def mirror_latn_to_default(font: TTFont):
    """Text in Private Use codes is itemised by browsers as script Unknown, so OpenType lookups registered
    only under 'latn' would not run. Point DFLT at the same LangSys (default and language-specific)."""
    import copy
    for tag in ('GSUB', 'GPOS'):
        if tag not in font:
            continue
        sl = font[tag].table.ScriptList
        if sl is None:
            continue
        recs = {r.ScriptTag: r for r in sl.ScriptRecord}
        if 'latn' not in recs:
            continue
        new = copy.deepcopy(recs['latn'])
        new.ScriptTag = 'DFLT'
        if 'DFLT' in recs:
            sl.ScriptRecord[sl.ScriptRecord.index(recs['DFLT'])] = new
        else:
            sl.ScriptRecord.append(new)
            sl.ScriptRecord.sort(key=lambda r: r.ScriptTag)
        sl.ScriptCount = len(sl.ScriptRecord)


def strip_hinting(data: bytes) -> bytes:
    """Same font without TrueType instructions/hdmx/LTSH/VDMX (CFF hints are kept)."""
    from fontTools.ttLib.tables import ttProgram
    font = TTFont(io.BytesIO(data))
    if 'glyf' in font:
        for t in ('fpgm', 'prep', 'cvt ', 'hdmx', 'LTSH', 'VDMX', 'cvar'):
            if t in font:
                del font[t]
        glyf = font['glyf']
        for name in font.getGlyphOrder():
            g = glyf[name]
            if hasattr(g, 'program'):
                g.program = ttProgram.Program()
                g.program.fromBytecode(b'')
            if g.isComposite():
                for comp in g.components:
                    comp.flags &= ~0x0004          # ROUND_XY_TO_GRID: renderers snap component offsets
        m = font['maxp']
        for attr in ('maxZones', 'maxTwilightPoints', 'maxStorage', 'maxFunctionDefs', 'maxInstructionDefs',
                     'maxStackElements', 'maxSizeOfInstructions'):
            if hasattr(m, attr):
                setattr(m, attr, 1 if attr == 'maxZones' else 0)
    return _save(font)


def _save(font: TTFont, flavor=None) -> bytes:
    """Serialise without touching head.modified: fontTools would write the current time, which leaks the build
    time and makes the bytes of identical builds differ. The head timestamps of a Shield font are the source
    font's (glyph modes copy head.created into both fields)."""
    buf = io.BytesIO()
    old, old_ts = font.flavor, font.recalcTimestamp
    font.flavor, font.recalcTimestamp = flavor, False
    try:
        font.save(buf)
    finally:
        font.flavor, font.recalcTimestamp = old, old_ts
    return buf.getvalue()


def to_bytes(font: TTFont, fmt: str = 'woff2') -> bytes:
    """fmt: 'woff2' | 'woff' | 'sfnt' (ttf/otf)."""
    return _save(font, None if fmt == 'sfnt' else fmt)
