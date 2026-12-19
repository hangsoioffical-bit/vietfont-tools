"""Font intake: the only door through which an untrusted font enters Shield.

Order of checks (fail closed):
  1. size limit on the raw bytes;
  2. `font_safety.check_container` (SFNT/WOFF/WOFF2 directory, table bounds, decompression bombs);
  3. lazy TTFont + `font_safety.check_font` (raw table counts, cmap ranges, glyph point/contour counts);
  4. full parse inside a guarded block; parser errors become InputRejected;
  5. structural policy: glyf composites DAG and expanded size, CFF/CFF2 charstring expansion, colour fonts,
     CFF2, variable fonts (instantiate or reject);
  6. licence policy: OS/2.fsType, licence text, OFL Reserved Font Names.

The result is a `FontSource`: a static, fully parsed font plus everything later stages need to know.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from fontTools.ttLib import TTFont

import font_safety
from ..errors import InputRejected, LicenceRefused, LimitExceeded, UnsupportedFont
from .keys import fingerprint_bytes

MAX_FONT_BYTES = 30 * 1024 * 1024
MAX_GLYPHS = 65000
# Largest plausible extent of any declared metric (bounding box, ascender/descender, advance) in em. The widest
# real font measured here reaches 6.9 em (MonteCarlo swashes, 70 font files); a font that declares more is
# refused, because its glyphs would render to huge bitmaps in the fidelity gate (REMEDIATION-LOG F-009:
# Roboto with unitsPerEm set to 16 = glyphs ~100 em tall stalled the gate for hours). The glyphs a document
# really uses are checked again from their outlines in protect() (declared metrics can lie).
MAX_EXTENT_EM = 16
# Fonts whose intake costs per glyph in pure-Python fontTools paths are limited further (REMEDIATION-LOG F-007:
# measured 1-7 ms per glyph for WOFF2 glyph reconstruction and variable-font instancing, i.e. minutes for 65,000
# glyphs). Convert such a font to a static TTF/OTF first; the CLI also has a whole-command time budget.
MAX_SLOW_PATH_GLYPHS = 6000
# A composite glyph is drawn by expanding every component instance: depth alone does not bound the work (a chain
# of glyphs each using the previous one twice expands to 2^depth instances, REMEDIATION-LOG R-004). Points are
# bounded by the uint16 maxp fields every serialised font must hold; components by a few thousand instances.
MAX_EXPANDED_COMPONENTS = 4096
MAX_EXPANDED_POINTS = 65535
# A CFF glyph is drawn by executing its charstring, and every subroutine call executes the subroutine body again:
# a chain of subroutines each calling the next twice runs the leaf 2^depth times (1,236-byte font, one glyph
# 129 s CPU, REMEDIATION-LOG R-007; fontTools enforces no Type 2 limits). `check_charstrings` computes, without
# executing anything, the operands and operators each glyph executes (through subroutines and accent components)
# and refuses the font above the limit. Limits from a 3,000-font sample of 14,018 CFF/CFF2 fonts (REMEDIATION-LOG
# R-007): largest glyph 64,307 operands and operators, deepest subroutine nesting 11, longest stack 49 (width
# included). Shield rebuilds the served font without subroutines, so the nesting and stack limits bound the
# analysis, not conformance: the Type 2 values (10 and 48) refused two real fonts that fontTools draws.
MAX_EXPANDED_CHARSTRING_OPS = 200_000
CFF_MAX_NESTING = 32
CFF_MAX_ARGS = 513                       # CFF2's argument stack (CFF's is 48)
CFF_MAX_STEMS = 96
# CFF2 fonts are converted to CFF at intake, which executes every glyph: their total is bounded as well (the 40
# real CFF2 fonts in the corpus list: at most 9.4 M in total, 10-36 s CPU intake incl. instancing).
MAX_EXPANDED_CHARSTRING_OPS_CFF2 = 30_000_000
# Analysis work per byte of the CFF table (each subroutine body is read once per entry state).
CFF_ANALYSIS_STEPS_PER_BYTE = 8
CFF_ANALYSIS_BASE_STEPS = 200_000
COLOR_TABLES = ('COLR', 'CPAL', 'CBDT', 'CBLC', 'sbix', 'SVG ')
OFL_PATTERNS = (re.compile(r'SIL\s+Open\s+Font\s+License', re.I), re.compile(r'openfontlicense\.org|scripts\.sil\.org/OFL', re.I))
RFN_PATTERN = re.compile(r'Reserved\s+Font\s+Names?\s*[:"“]?\s*([^\n.;]+)', re.I)

# OS/2.fsType bits (OpenType spec)
FS_RESTRICTED = 0x0002
FS_PREVIEW_PRINT = 0x0004
FS_EDITABLE = 0x0008
FS_NO_SUBSETTING = 0x0100
FS_BITMAP_ONLY = 0x0200


@dataclass
class LicenceInfo:
    fs_type: int
    embedding: str              # 'installable' | 'restricted' | 'preview_print' | 'editable'
    no_subsetting: bool
    bitmap_only: bool
    is_ofl: bool
    reserved_names: list
    copyright: str
    licence_text: str
    licence_url: str
    family: str
    designer: str
    vendor: str

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class FontSource:
    font: TTFont                  # static, fully parsed, decompiled
    data: bytes                   # SFNT bytes of the static font (what HarfBuzz/FreeType read)
    original_sha: str             # hash of the bytes as supplied
    flavor: str                   # 'glyf' or 'CFF '
    upm: int
    licence: LicenceInfo
    hinted: bool
    variable_instance: dict | None = None
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def is_cff(self) -> bool:
        return self.flavor == 'CFF '


def _name(font, *ids):
    if 'name' not in font:
        return ''
    for i in ids:
        rec = font['name'].getDebugName(i)
        if rec:
            return str(rec)
    return ''


def licence_info(font) -> LicenceInfo:
    fs = int(getattr(font['OS/2'], 'fsType', 0)) if 'OS/2' in font else 0
    if fs & FS_RESTRICTED:
        emb = 'restricted'
    elif fs & FS_PREVIEW_PRINT:
        emb = 'preview_print'
    elif fs & FS_EDITABLE:
        emb = 'editable'
    else:
        emb = 'installable'
    copyright_ = _name(font, 0)
    lic = _name(font, 13)
    url = _name(font, 14)
    blob = '\n'.join((copyright_, lic, url))
    is_ofl = any(p.search(blob) for p in OFL_PATTERNS)
    rfn = []
    for m in RFN_PATTERN.finditer(blob):
        for part in re.split(r',|\band\b', m.group(1)):
            part = part.strip().strip('"“”\' ')
            if part and len(part) < 64:
                rfn.append(part)
    return LicenceInfo(fs_type=fs, embedding=emb, no_subsetting=bool(fs & FS_NO_SUBSETTING),
                       bitmap_only=bool(fs & FS_BITMAP_ONLY), is_ofl=is_ofl, reserved_names=sorted(set(rfn)),
                       copyright=copyright_, licence_text=lic, licence_url=url,
                       family=_name(font, 16, 1), designer=_name(font, 9), vendor=_name(font, 8))


def check_licence(info: LicenceInfo, *, purpose: str, licence_ack: bool = False) -> list:
    """Raise LicenceRefused or return warnings. purpose: 'web' (modified web font) or 'pdf' (embedded subset)."""
    warnings = []
    if info.embedding == 'restricted':
        raise LicenceRefused('OS/2.fsType marks this font "Restricted License embedding": it may not be embedded '
                             'or served in modified form.', fs_type=info.fs_type)
    if info.bitmap_only:
        raise LicenceRefused('OS/2.fsType allows bitmap embedding only; Shield embeds outlines.', fs_type=info.fs_type)
    if info.no_subsetting:
        raise LicenceRefused('OS/2.fsType forbids subsetting; Shield subsets the font to the document.',
                             fs_type=info.fs_type)
    if info.embedding == 'preview_print' and purpose == 'web':
        warnings.append('fsType is Preview & Print: embedding for viewing is allowed, but a modified web font may '
                        'still be outside the licence. Check the EULA.')
    if not info.is_ofl:
        msg = ('Font licence is not recognised as the SIL Open Font License. Shield modifies and redistributes the '
               'font; confirm that the licence allows it.')
        if not licence_ack:
            raise LicenceRefused(msg + ' Pass licence_ack=True to proceed.', licence_text=info.licence_text[:200])
        warnings.append(msg)
    return warnings


def _is_hinted(font) -> bool:
    if 'glyf' in font:
        if any(t in font for t in ('fpgm', 'prep')):
            return True
        glyf = font['glyf']
        for name in font.getGlyphOrder()[:200]:
            g = glyf[name]
            prog = getattr(g, 'program', None)
            if prog is not None and prog.getBytecode():
                return True
        return False
    if 'CFF ' in font:
        return True   # CFF charstrings normally carry stem hints
    return False


def load_font(source, *, purpose: str = 'web', licence_ack: bool = False, variable: str | dict = 'default',
              allow_color: bool = False, max_bytes: int = MAX_FONT_BYTES) -> FontSource:
    """Load an untrusted font file (path or bytes) into a static FontSource. See module docstring."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        raw = bytes(source)
    else:
        with open(source, 'rb') as fh:
            raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise LimitExceeded('font file larger than %d MB' % (max_bytes >> 20), size=len(raw))
    if len(raw) < 12:
        raise InputRejected('font file too short')
    font_safety.require_fonttools()
    try:
        notes = font_safety.check_container(raw) or []
        lazy = TTFont(io.BytesIO(raw), lazy=True)
        try:
            # glyph count first: the safety check itself reconstructs a WOFF2 glyf table glyph by glyph
            n_lazy = lazy['maxp'].numGlyphs if 'maxp' in lazy else 0
            slow = 'WOFF2' if raw[:4] == b'wOF2' else 'variable' if 'fvar' in lazy else None
            if slow and n_lazy > MAX_SLOW_PATH_GLYPHS:
                raise LimitExceeded('%s font with %d glyphs (limit %d for %s input): convert it to a static '
                                    'TTF/OTF first' % (slow, n_lazy, MAX_SLOW_PATH_GLYPHS, slow), glyphs=n_lazy)
            font_safety.check_font(lazy)
        finally:
            lazy.close()
        font = TTFont(io.BytesIO(raw), recalcBBoxes=False, recalcTimestamp=False)
        font.flavor = None
        if 'maxp' in font and font['maxp'].numGlyphs > MAX_GLYPHS:
            raise LimitExceeded('font has %d glyphs (limit %d)' % (font['maxp'].numGlyphs, MAX_GLYPHS))
        for tag in ('head', 'hhea', 'hmtx', 'cmap', 'maxp'):
            if tag not in font:
                raise InputRejected('font lacks the required %r table' % tag)
        upm = int(font['head'].unitsPerEm or 0)
        if not 16 <= upm <= 16384:
            raise InputRejected('invalid unitsPerEm %r' % upm)
        check_declared_extents(font, upm)
        if 'glyf' in font:
            check_composites(font)
        if 'CFF ' in font or 'CFF2' in font:
            check_charstrings(font)              # before anything (CFF2 conversion, instancing) executes them
        # force decompilation of what later stages read, inside the guard
        font.getGlyphOrder(); font['cmap']; font['hmtx']; font['hhea']
        for tag in ('OS/2', 'name', 'post', 'GSUB', 'GPOS', 'GDEF', 'kern'):
            if tag in font:
                font[tag]
    except font_safety.FontRejected as exc:
        raise InputRejected(str(exc)) from exc
    except (InputRejected, LimitExceeded):
        raise
    except MemoryError as exc:
        raise LimitExceeded('out of memory while parsing the font') from exc
    except Exception as exc:
        # untrusted input: every other failure while parsing is a rejection (fail closed), never a crash
        msg = str(font_safety.unreadable(exc)) if font_safety.is_parse_error(exc) else str(exc)
        raise InputRejected('font could not be parsed safely: %s' % msg[:300], cause=type(exc).__name__) from exc
    try:
        return _finish(font, raw, notes, purpose=purpose, licence_ack=licence_ack, variable=variable,
                       allow_color=allow_color)
    except (InputRejected, LimitExceeded, UnsupportedFont, LicenceRefused):
        raise
    except MemoryError as exc:
        raise LimitExceeded('out of memory while preparing the font') from exc
    except Exception as exc:
        raise InputRejected('font could not be prepared: %s' % str(exc)[:300], cause=type(exc).__name__) from exc


def check_composites(font, max_depth=None):
    """Same rule as font_safety.check_glyf_composites (valid references, no cycles, depth <= 32), read from the
    raw composite records: the font_safety version decodes the coordinates of every glyph, which took ~60 s for
    a 65,000-glyph font (REMEDIATION-LOG F-007). Glyphs a document uses are decoded later inside protect()'s
    guard (protect._check_used_extents)."""
    import struct
    max_depth = font_safety.MAX_COMPOSITE_DEPTH if max_depth is None else max_depth
    raw = font.reader['glyf'] if 'glyf' in font.reader else b''
    loca = font['loca']
    n = len(font.getGlyphOrder())
    if len(loca) < n + 1 and len(loca) < n:
        raise InputRejected('loca table shorter than the glyph count')
    comps, points = {}, {}
    for gid in range(n):
        a, b = loca[gid], (loca[gid + 1] if gid + 1 < len(loca) else len(raw))
        if b <= a:
            continue
        if b > len(raw) or b - a < 10:
            raise InputRejected('glyph %d lies outside the glyf table or is truncated' % gid)
        nc = struct.unpack_from('>h', raw, a)[0]
        if nc >= 0:
            if nc and a + 10 + 2 * nc <= b:
                points[gid] = struct.unpack_from('>H', raw, a + 10 + 2 * (nc - 1))[0] + 1
            continue
        refs, p = [], a + 10
        while True:
            if p + 4 > b:
                raise InputRejected('composite glyph %d is truncated' % gid)
            flags, ref = struct.unpack_from('>HH', raw, p)
            p += 4 + (4 if flags & 0x0001 else 2)
            p += 2 if flags & 0x0008 else 4 if flags & 0x0040 else 8 if flags & 0x0080 else 0
            if ref >= n:
                raise InputRejected('composite glyph %d refers to glyph %d (font has %d)' % (gid, ref, n))
            refs.append(ref)
            if not flags & 0x0020:
                break
        comps[gid] = refs
    height = {}
    for root_gid in comps:                         # iterative DFS: depth of the DAG below each composite
        stack = [(root_gid, iter(comps[root_gid]))]
        on_path = {root_gid}
        while stack:
            g, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                stack.pop()
                on_path.discard(g)
                height[g] = 1 + max((height.get(c, 0) for c in comps[g]), default=0)
                continue
            if nxt in on_path:
                raise InputRejected('composite glyph cycle through glyph %d' % nxt)
            if nxt in comps and nxt not in height:
                if len(stack) > max_depth:
                    raise InputRejected('composite glyphs nested deeper than %d' % max_depth)
                stack.append((nxt, iter(comps[nxt])))
                on_path.add(nxt)
        if height[root_gid] > max_depth:
            raise InputRejected('composite glyphs nested deeper than %d' % max_depth)
    # expanded size, bottom-up (children have smaller heights): instances and points a renderer draws
    n_inst, n_pts = {}, {}
    for gid in sorted(comps, key=height.get):
        c = p = 0
        for ref in comps[gid]:
            c += n_inst.get(ref, 1)
            p += n_pts.get(ref, points.get(ref, 0))
        n_inst[gid], n_pts[gid] = c, p
        if c > MAX_EXPANDED_COMPONENTS or p > MAX_EXPANDED_POINTS:
            raise InputRejected('composite glyph %d expands to %d component instances and %d points (limits %d '
                                'and %d)' % (gid, c, p, MAX_EXPANDED_COMPONENTS, MAX_EXPANDED_POINTS),
                                glyph=gid, components=c, points=p)


_CFF_ARITH = frozenset(('and', 'or', 'not', 'store', 'abs', 'add', 'sub', 'div', 'load', 'neg', 'eq', 'drop', 'put',
                        'get', 'ifelse', 'random', 'mul', 'sqrt', 'dup', 'exch', 'index', 'roll'))
_CFF_HINTS = frozenset(('hstem', 'vstem', 'hstemhm', 'vstemhm'))


def _t2_operators():
    from fontTools.misc.psCharStrings import T2CharString
    return dict(T2CharString.operators)


_T2_OPERATORS = _t2_operators()


def check_charstrings(font):
    """Refuse CFF / CFF2 fonts whose glyphs would execute more than MAX_EXPANDED_CHARSTRING_OPS operands and
    operators when drawn (R-007; CFF2 fonts also MAX_EXPANDED_CHARSTRING_OPS_CFF2 in total), or exceed the
    analysis limits (subroutine nesting CFF_MAX_NESTING, stack CFF_MAX_ARGS, CFF_MAX_STEMS stem hints). Nothing is
    executed: each charstring is tokenised like fontTools' tokeniser and the stack depth, stem count and hint-mask
    length are followed abstractly; a subroutine's cost is memoised per entry state, so the work is proportional to
    the table size. Subroutine indices, accent-composition (`endchar` seac) codes and blend counts must be literals,
    pushed in the same charstring or by its caller (the subroutine is then analysed again with the caller's
    values); operators fontTools cannot draw (arithmetic, blend in CFF) are refused."""
    for tag in ('CFF ', 'CFF2'):
        if tag in font:
            raw = len(font.reader[tag]) if tag in font.reader else 0
            _CffExpansion(font[tag].cff, tag == 'CFF2', raw).check()


class _NeedEntry(Exception):
    """A subroutine needs a value its caller pushed (subroutine index, accent code, blend count): the caller
    analyses it again with its own stack values (memoised per entry values)."""


class _CffExpansion:
    def __init__(self, cff, cff2, table_bytes):
        from fontTools.misc.psCharStrings import calcSubrBias
        self.bias = calcSubrBias
        top = self.top = cff.topDictIndex[0]
        self.charstrings = top.CharStrings
        self.cff2 = cff2
        self.max_args = CFF_MAX_ARGS
        self.gsubrs = cff.GlobalSubrs
        self.memo = {}
        self.glyphs = {}            # name -> (expanded ops, uses accent composition)
        self.bounds = {}            # name -> upper bound (fonts without subroutines)
        self.steps = 0
        self.max_steps = CFF_ANALYSIS_STEPS_PER_BYTE * table_bytes + CFF_ANALYSIS_BASE_STEPS

    def refuse(self, msg, **details):
        raise InputRejected('CFF charstrings: ' + msg, **details)

    def check(self):
        names = list(self.charstrings.keys())
        top = self.top
        privates = [fd.Private for fd in top.FDArray] if hasattr(top, 'FDArray') else [top.Private]
        if len(self.gsubrs) or any(len(getattr(pv, 'Subrs', None) or []) for pv in privates):
            for name in names:
                self.glyph(name)
            return self.check_total()
        # No subroutines: a glyph executes at most one token per byte of its own charstring, plus the accent
        # components of an `endchar` seac, which can only be glyphs named in the Standard Encoding. Those few
        # glyphs are analysed exactly; every other glyph is bounded by its size (no tokenising of large CJK
        # fonts: 14.9 MB CFF table, 29,064 glyphs, 87 s when tokenised).
        from fontTools.encodings.StandardEncoding import StandardEncoding
        se = set(StandardEncoding) - {'.notdef'}
        for name in names:
            if name in se:
                self.glyph(name)
        extra = 2 * max((self.glyphs[n][0] for n in names if n in se), default=0)
        for name in names:
            if name in self.glyphs:
                continue
            cs, _sel = self.charstrings.getItemAndSelector(name)
            size = len(cs.bytecode) if cs.bytecode is not None else len(cs.program)
            self.bounds[name] = size + extra
            if size + extra > MAX_EXPANDED_CHARSTRING_OPS:
                self.glyph(name)                   # exact count decides
        self.check_total()

    def check_total(self):
        if not self.cff2:
            return                                 # CFF: only the glyphs a document uses are ever drawn
        total = sum(c for c, _u in self.glyphs.values()) + sum(b for n, b in self.bounds.items()
                                                                if n not in self.glyphs)
        if total > MAX_EXPANDED_CHARSTRING_OPS_CFF2:
            self.refuse('the CFF2 glyphs expand to %d operands and operators in total (limit %d; the whole font '
                        'is converted at intake)' % (total, MAX_EXPANDED_CHARSTRING_OPS_CFF2), total=total,
                        limit=MAX_EXPANDED_CHARSTRING_OPS_CFF2)

    def glyph(self, name, component=False):
        hit = self.glyphs.get(name)
        if hit is None:
            self.glyphs[name] = (0, 'busy')
            cs, _sel = self.charstrings.getItemAndSelector(name)
            local = getattr(cs.private, 'Subrs', None) or []
            vs = getattr(cs.private, 'vsindex', 0) if self.cff2 else 0
            cost, _out, seac, _vals = self.run(cs, local, cs.private, (0, 0, 0, False, vs), 0, name, ())
            for comp in seac:
                cost += self.glyph(comp, component=True)
                if cost > MAX_EXPANDED_CHARSTRING_OPS:
                    break
            if cost > MAX_EXPANDED_CHARSTRING_OPS:
                self.refuse('glyph %r expands to more than %d operands and operators when drawn (subroutine calls '
                            'and accent components included)' % (name, MAX_EXPANDED_CHARSTRING_OPS),
                            glyph=name, limit=MAX_EXPANDED_CHARSTRING_OPS)
            hit = self.glyphs[name] = (cost, bool(seac))
        elif hit[1] == 'busy':
            self.refuse('accent composition cycle through glyph %r' % name, glyph=name)
        if component and hit[1]:
            self.refuse('accent component %r is itself an accent composition' % name, glyph=name)
        return hit[0]

    def literal(self, v, what, glyph):
        """An operand the analysis needs as a number: a literal int, or the caller's (-> _NeedEntry)."""
        if isinstance(v, int):
            return v
        if isinstance(v, tuple):
            raise _NeedEntry
        self.refuse('glyph %r: %s is not a literal number' % (glyph, what), glyph=glyph)

    def call(self, subrs, k, local, private, st, nesting, glyph, entry):
        """Analyse subroutine k for entry state st; memoised on the state, or on the entry values when the body
        needs one of them. Returns (cost, state, accents, stack values relative to `entry`)."""
        key = (id(local), id(subrs), k, st)
        res = self.memo.get(key)
        if res is None:
            try:
                res = self.run(subrs[k], local, private, st, nesting, glyph, None)
            except _NeedEntry:
                res = 'needs-entry'
            self.memo[key] = res
        if res != 'needs-entry':
            c, out, seac, vals = res
            ent = entry
            seac = tuple(ent[x[1]] if isinstance(x, tuple) and x[0] == 'arg' else x for x in seac)
            vals = tuple(ent[x[1]] if isinstance(x, tuple) and x[0] == 'arg' else x for x in vals)
            return c, out, seac, vals
        key = key + (entry,)
        res = self.memo.get(key)
        if res is None:
            res = self.memo[key] = self.run(subrs[k], local, private, st, nesting, glyph, entry)
        return res

    def run(self, cs, local, private, state, nesting, glyph, entry):
        """Abstract execution of one charstring body: (ops executed incl. callees, state after, accent components
        as glyph names or caller positions, stack values). state = (stack depth, hint-mask bytes, stem count
        while the mask is unknown, width read, vsindex). entry: the caller's stack values, or None to analyse the
        body for any values (they are then ('arg', i) markers; needing one raises _NeedEntry)."""
        depth, mask, stems, width, vs = state
        vals = list(entry) if entry is not None else [('arg', j) for j in range(depth)]
        cost, seac, i = 0, (), 0
        if cs.bytecode is None:                    # already decompiled by fontTools: same tokens as bytes
            cs.compile(isCFF2=self.cff2)
        data = cs.bytecode
        n_data = len(data)
        ops = _T2_OPERATORS
        while i < n_data:                          # fontTools' Type 2 tokeniser (psCharStrings), inlined
            self.steps += 1
            if self.steps > self.max_steps:
                self.refuse('subroutine structure needs more than %d analysis steps (table too complex)'
                            % self.max_steps, glyph=glyph)
            b0 = data[i]
            i += 1
            if b0 >= 32 or b0 == 28:
                if 32 <= b0 <= 246:
                    token = b0 - 139
                elif b0 == 28 or b0 == 255:
                    w = 2 if b0 == 28 else 4
                    if i + w > n_data:
                        self.refuse('glyph %r: truncated charstring' % glyph, glyph=glyph)
                    token = int.from_bytes(data[i:i + w], 'big', signed=True)
                    token = token if b0 == 28 else token / 65536.0
                    i += w
                else:
                    if i >= n_data:
                        self.refuse('glyph %r: truncated charstring' % glyph, glyph=glyph)
                    b1 = data[i]
                    i += 1
                    token = (b0 - 247) * 256 + b1 + 108 if b0 <= 250 else -(b0 - 251) * 256 - b1 - 108
                cost += 1
                vals.append(token)
                if len(vals) > self.max_args:
                    self.refuse('glyph %r: more than %d arguments on the stack' % (glyph, self.max_args),
                                glyph=glyph)
                continue
            if b0 == 12:
                if i >= n_data:
                    self.refuse('glyph %r: truncated charstring' % glyph, glyph=glyph)
                b0 = (12, data[i])
                i += 1
            token = ops.get(b0)
            if token is None:                      # fontTools stops executing at an unknown operator
                break
            cost += 1
            if token in ('callsubr', 'callgsubr'):
                if not vals:
                    self.refuse('glyph %r: subroutine call with an empty stack' % glyph, glyph=glyph)
                idx = self.literal(vals.pop(), 'a subroutine index', glyph)
                subrs = local if token == 'callsubr' else self.gsubrs
                k = idx + self.bias(subrs)
                if not 0 <= k < len(subrs):
                    self.refuse('glyph %r calls subroutine %d of %d' % (glyph, k, len(subrs)), glyph=glyph)
                if nesting >= CFF_MAX_NESTING:
                    self.refuse('glyph %r: subroutines nested deeper than %d' % (glyph, CFF_MAX_NESTING),
                                glyph=glyph)
                st = (len(vals), mask, stems if not mask else -1, width, vs)
                c, (_d2, mask, s2, width, vs), seac2, out = self.call(subrs, k, local, private, st, nesting + 1,
                                                                      glyph, tuple(vals))
                stems = s2 if not mask else stems
                cost += c
                seac += seac2
                vals = list(out)
            elif token in _CFF_HINTS:
                stems += len(vals) // 2
                width, vals = True, []
            elif token in ('hintmask', 'cntrmask'):
                if not mask:
                    stems += len(vals) // 2
                    width, vals = True, []
                    mask = (stems + 7) // 8
                i += mask
                if i > n_data:
                    self.refuse('glyph %r: truncated hint mask' % glyph, glyph=glyph)
            elif token == 'endchar':
                n = len(vals) - (1 if not width and len(vals) % 2 else 0)
                if n == 4 and not self.cff2:
                    from fontTools.encodings.StandardEncoding import StandardEncoding
                    names = []
                    for c in vals[-2:]:
                        c = self.literal(c, 'an accent-composition code', glyph)
                        nm = StandardEncoding[c] if 0 <= c < 256 else None
                        if nm in (None, '.notdef') or nm not in self.charstrings:
                            self.refuse('glyph %r: accent composition with code %r' % (glyph, c), glyph=glyph)
                        names.append(nm)
                    seac += tuple(names)
                elif n:
                    self.refuse('glyph %r: endchar with %d arguments' % (glyph, n), glyph=glyph)
                width, vals = True, []
            elif token in ('return', 'ignore'):
                pass
            elif token == 'vsindex' and self.cff2:
                if not vals:
                    self.refuse('glyph %r: vsindex with an empty stack' % glyph, glyph=glyph)
                vs = self.literal(vals.pop(), 'a vsindex', glyph)
            elif token == 'blend' and self.cff2:
                if not vals:
                    self.refuse('glyph %r: blend with an empty stack' % glyph, glyph=glyph)
                nb = self.literal(vals.pop(), 'a blend count', glyph)
                drop = nb * private.getNumRegions(vs)
                if nb < 0 or drop + nb > len(vals):
                    self.refuse('glyph %r: blend reads below the stack' % glyph, glyph=glyph)
                vals = vals[:len(vals) - drop - nb] + [None] * nb
            elif token in _CFF_ARITH or token in ('vsindex', 'blend'):
                self.refuse('glyph %r uses the %r operator, which fontTools cannot draw' % (glyph, token),
                            glyph=glyph, operator=token)
            else:                                  # path and flex operators consume the whole stack
                width, vals = True, []
            if not mask and stems > CFF_MAX_STEMS:
                self.refuse('glyph %r declares more than %d stem hints' % (glyph, CFF_MAX_STEMS), glyph=glyph)
            if cost > MAX_EXPANDED_CHARSTRING_OPS:
                self.refuse('glyph %r expands to more than %d operands and operators when drawn'
                            % (glyph, MAX_EXPANDED_CHARSTRING_OPS), glyph=glyph, limit=MAX_EXPANDED_CHARSTRING_OPS)
        return cost, (len(vals), mask, stems if not mask else -1, width, vs), seac, tuple(vals)

def check_declared_extents(font, upm):
    """Refuse fonts whose declared metrics are implausibly large relative to the em (F-009)."""
    h, hh = font['head'], font['hhea']
    vals = {'head bounding box': max(abs(h.xMin), abs(h.xMax), abs(h.yMin), abs(h.yMax)),
            'hhea ascender/descender': max(abs(hh.ascent), abs(hh.descent)),
            'largest advance': max((a for a, _l in font['hmtx'].metrics.values()), default=0)}
    if 'OS/2' in font:
        o = font['OS/2']
        vals['OS/2 ascender/descender'] = max(o.usWinAscent, o.usWinDescent, abs(o.sTypoAscender),
                                              abs(o.sTypoDescender))
    for what, v in vals.items():
        if v > MAX_EXTENT_EM * upm:
            raise InputRejected('implausible metrics: %s is %.1f em (unitsPerEm %d; limit %d em)'
                                % (what, v / upm, upm, MAX_EXTENT_EM), metric=what)


def _is_sfnt(raw: bytes) -> bool:
    return raw[:4] in (b'\x00\x01\x00\x00', b'OTTO', b'true')


def _finish(font, raw, notes, *, purpose, licence_ack, variable, allow_color):
    warnings = []
    colour = [t.strip() for t in COLOR_TABLES if t in font]
    if colour:
        if not allow_color:
            raise UnsupportedFont('colour font tables %s are not supported (outlines would change)' % colour)
        for t in COLOR_TABLES:
            if t in font:
                del font[t]
        warnings.append('colour tables %s dropped' % colour)
    instance = None
    if 'fvar' in font:
        if variable == 'reject':
            raise UnsupportedFont('variable font: pass variable="default" or an axis location to instantiate it')
        from fontTools.varLib import instancer
        axes = {a.axisTag: a.defaultValue for a in font['fvar'].axes}
        if isinstance(variable, dict):
            for tag, val in variable.items():
                if tag not in axes:
                    raise UnsupportedFont('variable font has no axis %r' % tag)
                axes[tag] = float(val)
        try:
            font = instancer.instantiateVariableFont(font, axes, inplace=False,
                                                     overlap=instancer.OverlapMode.REMOVE)
        except Exception as exc:
            raise UnsupportedFont('could not instantiate the variable font: %s' % exc) from exc
        instance = axes
        warnings.append('variable font instantiated at %s (overlaps removed)' % axes)
    if 'CFF2' in font:
        try:
            from fontTools.cffLib.CFF2ToCFF import convertCFF2ToCFF
            convertCFF2ToCFF(font)
        except Exception as exc:
            raise UnsupportedFont('CFF2 outlines could not be converted to CFF: %s' % exc) from exc
        warnings.append('CFF2 converted to CFF')
    if 'glyf' in font:
        flavor = 'glyf'
    elif 'CFF ' in font:
        flavor = 'CFF '
    else:
        raise UnsupportedFont('font has neither glyf nor CFF outlines')
    lic = licence_info(font)
    warnings += check_licence(lic, purpose=purpose, licence_ack=licence_ack)
    buf = io.BytesIO()
    try:
        if not colour and instance is None and 'CFF2 converted to CFF' not in warnings and _is_sfnt(raw):
            # Unmodified sfnt: rewrite the table directory and copy every table as read (all of it was parsed
            # and checked above). Recompiling every glyph took minutes for a 65,000-glyph font although a
            # document uses a few hundred (REMEDIATION-LOG F-007).
            lazy = TTFont(io.BytesIO(raw), lazy=True, recalcBBoxes=False, recalcTimestamp=False)
            lazy.flavor = None
            lazy.save(buf, reorderTables=False)
        else:
            font.save(buf)
    except Exception as exc:
        raise InputRejected('font could not be re-serialised: %s' % exc) from exc
    data = buf.getvalue()
    font = TTFont(io.BytesIO(data))
    return FontSource(font=font, data=data, original_sha=fingerprint_bytes(raw, 16), flavor=flavor,
                      upm=int(font['head'].unitsPerEm), licence=lic, hinted=_is_hinted(font),
                      variable_instance=instance, warnings=warnings, notes=list(notes))
