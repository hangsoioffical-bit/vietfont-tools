"""Shield Core orchestration: text -> units -> symbols -> glyph inventory -> font + per-copy encodings.

A `ProtectedDocument` is built once per document (all variants included); `encode()` turns it into the
character strings of one copy. Anti-extraction alone uses one copy with random homophones; Shield Trace
issues many copies of the same document that differ only in the variant/homophone chosen per instance.

Modes
  remap     source font subset, hinting and OpenType layout kept, cmap replaced (per character codes).
            Exact rendering. Letter-shaped glyphs: stops L0 only. Letters and digits are coded; punctuation
            and symbols are served as themselves so browsers break lines where the original breaks
            (linebreak.py, REMEDIATION-LOG F-005).
  unit      one glyph per (appearance, advance); positions baked; no layout tables; unhinted.
  fragment  every symbol drawn by several piece glyphs joined with lens junctions (see fragment.py).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..errors import InputRejected, LimitExceeded, MissingGlyphs, ShieldError, UnsupportedFont
from . import bidi, linebreak
from .builder import GlyphSpec, build_glyph_font, build_remap_font, to_bytes
from .fragment import FragmentConfig, fragment
from .intake import FontSource
from .keys import drbg, fingerprint_bytes, new_key
from .outlines import GlyphLibrary, bounds, jitter_ops, noise_units, round_ops, translate_ops
from .textplan import Paragraph, Shaper, normalise

PUA_BMP = (0xE000, 0xF8FF)
NOTDEF_KEY = -1                     # remap codebook key of the visible .notdef fallback
PUA_SUP = ((0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))
MAX_TEXT_CHARS = 1_000_000          # default cap (ProtectOptions.max_chars, CLI --max-chars); no memory budget
MAX_COMBINING_RUN = 30              # Unicode Stream-Safe Text Format limit of non-starters per base (UAX #15)
# One paragraph is shaped in one HarfBuzz buffer: 500,000 characters shaped (remap 22 s, unit 23 s, Lora),
# 1,000,000 ran out of memory (R-008b). Real paragraphs are a few thousand characters at most.
MAX_PARAGRAPH_CHARS = 100_000      # default (ProtectOptions.max_paragraph_chars)
MAX_SYMBOLS = 20000


@dataclass
class ProtectOptions:
    mode: str = 'remap'               # 'remap' (production default) | 'unit' | 'fragment' (experimental)
    fragment: FragmentConfig = field(default_factory=FragmentConfig)
    scheme: str = 'stack'             # fragment pen scheme: 'stack' (pieces at one pen position) | 'walk'
    homophones: int = 1               # codes per glyph; > 1 is experimental (buildmode)
    codes: str = 'pua'                # 'pua' (BMP PUA, spills to supplementary PUA) | 'spua' | 'decoy' (exp.)
    missing: str = 'error'            # 'error' | 'notdef' | 'keep'
    lang: str | None = 'vi'
    collapse_whitespace: bool = True
    variants: object = None           # trace.variants.VariantSet or None (one variant)
    keep_hinting: bool = True         # remap mode only
    max_chars: int = MAX_TEXT_CHARS
    max_paragraph_chars: int = MAX_PARAGRAPH_CHARS
    max_seconds: float | None = None  # wall-clock budget for building the glyph inventory (None = no limit)
    experimental: bool = False        # opt-in for fragment / decoy / homophones > 1 (buildmode)
    # Anti-matching (red team R2, 2026-12-13): every served outline point moves by a keyed integer offset of up
    # to noise_em (0.001 em = 1 unit at 1000 upm, ~0.02 px at 18 px; 2 units failed the strict FreeType gate at
    # 32 px), and glyph ids are a keyed shuffle, so neither an exact outline hash nor the glyph order/ids of one
    # document identify letters in another.
    noise_em: float = 0.001
    # remap keeps hinting and promises pixel-identical rendering: hinted on-curve points snap to the grid, and even
    # off-curve-only noise failed the Chromium gate on Be Vietnam Pro at 18 px (probe 2026-12-13), so it is off by
    # default there; glyph order is still shuffled and the source names are still dropped
    remap_noise_em: float = 0.0
    shuffle_glyphs: bool = True
    # Multilingual (2026-12-13). Right-to-left text and scripts whose shaping depends on context (Arabic, Indic,
    # Thai ...) cannot be reproduced by remap (a browser shapes private codes without their script), so such a
    # document is built in unit mode (stats['mode_switched']); False refuses it instead.
    auto_unit: bool = True
    # Scripts without spaces between words (CJK, Thai, Lao, Khmer, Myanmar ...) break lines inside words. 'auto':
    # Chromium lays the original out at 0 px and every break opportunity it takes becomes a ZERO WIDTH SPACE
    # between the codes; 'off' (or no Chromium) leaves those positions as line-break risks (release check fails).
    measure_breaks: str = 'auto'

    def to_dict(self):
        d = dict(self.__dict__)
        d['fragment'] = self.fragment.to_dict()
        d['variants'] = None if self.variants is None else self.variants.describe()
        return d


@dataclass
class UnitRef:
    kind: str              # 'ink' | 'space' | 'control' | 'missing'
    text: str
    symbol: int = -1       # ink: symbol id
    advance: int = 0
    level: int = 0         # bidi embedding level (core/bidi.py)


@dataclass
class ProtectedDocument:
    doc_id: str
    options: ProtectOptions
    source: FontSource
    font: object                     # TTFont
    paragraphs: list                 # list[list[UnitRef]] (ink units refer to symbols)
    texts: list                      # normalised paragraph texts
    chains: dict                     # (symbol, variant, advance) -> [glyph index ...]   (glyph modes)
    char_glyph: dict                 # remap mode: char -> glyph index used for codes
    codes: dict                      # glyph index -> [codes] (remap: char code -> [codes])
    n_variants: int
    stats: dict
    missing: list
    family: str
    space_code: int = 0x20
    plain_chars: frozenset = frozenset()     # remap: characters served as themselves (F-005)
    bases: list = field(default_factory=list)  # paragraph bidi level per paragraph (1 = right to left)
    break_before: list | None = None         # measured break opportunities per paragraph (character offsets)
    _bytes: dict = field(default_factory=dict, repr=False, compare=False)

    def font_bytes(self, fmt='woff2') -> bytes:
        """Serialised font, computed once per format: every caller (gate, HTML page, PDF) gets the same bytes,
        so the bytes that were gated are the bytes that are served (REMEDIATION-LOG A3)."""
        b = self._bytes.get(fmt)
        if b is None:
            b = self._bytes[fmt] = _built(lambda: to_bytes(self.font, fmt))
        return b

    def coded_mask(self, pi: int) -> list:
        """Per character of paragraph `pi`: True where the copy carries a private code."""
        units = self.paragraphs[pi]
        unit_coded = [u.kind in ('ink', 'missing') and not (u.kind == 'missing' and self.options.missing == 'keep')
                      for u in units for _c in u.text]
        if self.options.mode == 'remap':
            text = ''.join(u.text for u in units)
            return [a and b for a, b in zip(linebreak.remap_coded(text), unit_coded)]
        return unit_coded

    def line_break_risks(self) -> list:
        """(paragraph, index, char, reason) where browser line breaking may differ from the original."""
        out = []
        for pi, units in enumerate(self.paragraphs):
            text = ''.join(u.text for u in units)
            found = linebreak.risks(text, self.coded_mask(pi))
            if self.break_before is not None:
                # break opportunities were measured in Chromium and are encoded (ZERO WIDTH SPACE / WORD JOINER):
                # glyph modes code every character, so every position is covered; remap serves punctuation as
                # itself and only the letters' own script rules are covered. The Chromium line-break check
                # measures the result.
                found = [] if self.options.mode != 'remap' else [r for r in found if not linebreak.is_script_risk(r[2])]
            out += [(pi, i, c, why) for i, c, why in found]
        return out

    # --- encoding of one copy ---
    def encode(self, *, variant_of=None, homophone_rng=None, homophone_of=None):
        """Return the private-code strings of one copy, one per paragraph.

        variant_of(par_index, unit_index, symbol) -> variant index (default 0)
        homophone_of(par_index, unit_index, glyph_pos, glyph, n_codes) -> code index; else homophone_rng
        """
        out = []
        glyph_modes = self.options.mode != 'remap'
        for pi, units in enumerate(self.paragraphs):
            pieces = []
            mask = self.coded_mask(pi) if self.options.mode == 'remap' else None
            ptext = ''.join(u.text for u in units) if mask is not None else ''
            brk = self.break_before[pi] if self.break_before is not None and pi < len(self.break_before) else None
            off = 0
            prev_ink = False
            prev_space = False
            for ui, u in enumerate(units):
                at, off = off, off + len(u.text)
                parts = []
                ink = u.kind == 'ink' or (u.kind == 'missing' and self.options.missing != 'keep')
                if brk is not None and at in brk and ink and prev_ink and (mask is None or (mask[at] and mask[at - 1])):
                    parts.append(linebreak.ZWSP)     # measured break opportunity of the original
                elif brk is not None and glyph_modes and ink and prev_space and at not in brk:
                    parts.append(linebreak.WJ)       # the original does not break after this space ("x !")
                prev_ink = ink
                prev_space = u.kind == 'space'
                if u.kind == 'space':
                    parts.append(u.text)
                elif u.kind == 'control':
                    parts.append(u.text)
                elif u.kind == 'missing' and self.options.missing == 'keep':
                    parts.append(u.text)
                elif self.options.mode == 'remap' and u.kind == 'missing':
                    parts.append(chr(self.codes[NOTDEF_KEY][0]) * max(1, len(u.text)))   # visible .notdef boxes
                elif self.options.mode == 'remap':
                    for gpos, ch in enumerate(u.text):
                        j = at + gpos
                        if not mask[j]:
                            parts.append(ch)                 # served as itself (F-005)
                            continue
                        if j and not mask[j - 1]:            # measured Chromium rule after a served char
                            parts.append(linebreak.boundary_mark(ptext[j - 2] if j > 1 else ' ', ptext[j - 1], ch))
                        cand = self.codes[ord(ch)]
                        k = self._pick(pi, ui, gpos, ord(ch), cand, homophone_rng, homophone_of)
                        parts.append(chr(cand[k]))
                else:
                    v = variant_of(pi, ui, u.symbol) if variant_of else 0
                    chain = self.chains[(u.symbol, v, u.advance)]
                    cs = []
                    for gpos, g in enumerate(chain):
                        cand = self.codes[g]
                        k = self._pick(pi, ui, gpos, g, cand, homophone_rng, homophone_of)
                        cs.append(chr(cand[k]))
                    parts.append(chain_text(cs, u.level))
                pieces.append((''.join(parts), u.level))
            out.append(join_levels(pieces, self.bases[pi] if pi < len(self.bases) else 0))
        return out

    @staticmethod
    def _pick(pi, ui, gpos, g, cand, rng, fn):
        if len(cand) == 1:
            return 0
        if fn is not None:
            return fn(pi, ui, gpos, g, len(cand)) % len(cand)
        if rng is not None:
            return rng.below(len(cand))
        return 0

    def glyph_count(self):
        return len(self.font.getGlyphOrder())


def chain_text(codes, level: int) -> str:
    """The codes of one unit. A unit drawn by several glyphs in a right-to-left run is kept left to right inside
    (its pieces are positioned from the unit's left edge)."""
    s = ''.join(codes)
    if level & 1 and len(codes) > 1:
        return bidi.LRI + bidi.LRO + s + bidi.CLOSE
    return s


def join_levels(pieces, base: int) -> str:
    """Code strings of the units of one paragraph [(string, level)] joined; with isolates when the paragraph has
    right-to-left text (a Latin paragraph is joined as before, byte for byte)."""
    if base == 0 and all(lv == 0 for _s, lv in pieces):
        return ''.join(s for s, _lv in pieces)
    return bidi.wrap(pieces, base)


# scripts whose glyphs depend on context or reordering (HarfBuzz complex shapers) or that run right to left
COMPLEX_SCRIPTS = frozenset({'Arab', 'Syrc', 'Thaa', 'Nkoo', 'Mand', 'Mong', 'Hebr', 'Deva', 'Beng', 'Guru',
                             'Gujr', 'Orya', 'Taml', 'Telu', 'Knda', 'Mlym', 'Sinh', 'Thai', 'Laoo', 'Khmr',
                             'Mymr', 'Tibt', 'Java', 'Bali', 'Tglg', 'Adlm', 'Rohg'})


def _scripts(plans) -> set:
    from fontTools import unicodedata as fud
    out = set()
    seen = set()
    for p in plans:
        for c in p.text:
            if c not in seen:
                seen.add(c)
                out.add(fud.script(c))
    return out


class _Inventory:
    """Deduplicated glyph specs."""

    def __init__(self):
        self.specs = []
        self.index = {}

    def add(self, ops, advance):
        ops = round_ops(ops)
        key = (tuple((op, pts) for op, pts in ops), int(advance))
        got = self.index.get(key)
        if got is None:
            got = len(self.specs)
            self.specs.append(GlyphSpec(ops=ops, advance=int(advance)))
            self.index[key] = got
        return got


def _code_pool(kind, rng):
    if kind == 'pua':
        pool = list(range(PUA_BMP[0], PUA_BMP[1] + 1))
        rng.shuffle(pool)
        sup = [c for a, b in PUA_SUP for c in range(a, b + 1)]
        return pool, sup
    if kind == 'spua':
        sup = list(range(PUA_SUP[0][0], PUA_SUP[0][1] + 1))
        rng.shuffle(sup)
        return sup, list(range(PUA_SUP[1][0], PUA_SUP[1][1] + 1))
    if kind == 'decoy':
        # copy-paste yields letters instead of private-use code points; only letters without a canonical
        # decomposition, so NFC/NFD normalisation by a CMS cannot split a code into base + mark
        pool = list(DECOY_LETTERS)
        rng.shuffle(pool)
        bmp = list(range(PUA_BMP[0], PUA_BMP[1] + 1))
        rng.shuffle(bmp)
        return pool, bmp
    raise ShieldError('unknown code space %r' % kind)


def _decoy_letters():
    import unicodedata
    out = []
    for a, b in ((0x41, 0x5A), (0x61, 0x7A), (0xC0, 0x24F), (0x1E00, 0x1EFF)):
        for c in range(a, b + 1):
            ch = chr(c)
            if unicodedata.category(ch) in ('Lu', 'Ll') and not unicodedata.decomposition(ch)                     and unicodedata.normalize('NFKC', ch) == ch and ch.lower() != ch.upper():
                out.append(c)
    return tuple(out)


DECOY_LETTERS = _decoy_letters()


class _Codes:
    def __init__(self, kind, rng):
        self.primary, self.spill = _code_pool(kind, rng)
        self.rng = rng
        self.used = 0
        self.spill_used = 0

    def take(self, n):
        out = []
        for _ in range(n):
            if self.used < len(self.primary):
                out.append(self.primary[self.used])
                self.used += 1
            else:
                # supplementary PUA: random distinct picks
                if self.spill_used == 0:
                    self.rng.shuffle(self.spill)
                if self.spill_used >= len(self.spill):
                    raise LimitExceeded('private code space exhausted')
                out.append(self.spill[self.spill_used])
                self.spill_used += 1
        return out


def protect(source: FontSource, paragraphs, options: ProtectOptions | None = None, key: bytes | None = None,
            doc_id: str | None = None) -> ProtectedDocument:
    """Plan and build a ProtectedDocument for a list of paragraph strings."""
    from shield import buildmode
    options = options or ProtectOptions()
    buildmode.check_protect(options)
    key = key or new_key()
    doc_id = doc_id or fingerprint_bytes(key + b'doc', 8)
    t0 = time.perf_counter()
    total = sum(len(p) for p in paragraphs)
    if total > options.max_chars:
        raise LimitExceeded('text has %d characters (limit %d)' % (total, options.max_chars))
    shaper = Shaper(source.data, lang=options.lang)
    texts = [normalise(p, collapse_whitespace=options.collapse_whitespace) for p in paragraphs]
    for pi, t in enumerate(texts):
        if len(t) > options.max_paragraph_chars:
            raise LimitExceeded('paragraph %d has %d characters (limit %d per paragraph; split it at blank lines)'
                                % (pi, len(t), options.max_paragraph_chars), paragraph=pi, chars=len(t),
                                limit=options.max_paragraph_chars)
        _check_combining_runs(t, pi)
    plans = []
    for t in texts:
        _budget(options, t0, 'shaping %d paragraphs' % len(plans))
        try:
            plans.append(shaper.plan(t) if t else Paragraph(text='', units=[]))
        except MemoryError:
            raise LimitExceeded('shaping paragraph %d (%d characters) ran out of memory' % (len(plans), len(t)),
                                paragraph=len(plans)) from None
    t_shape = time.perf_counter()
    scripts = _scripts(plans)
    bases = [p.base for p in plans]
    complex_ = sorted(scripts & COMPLEX_SCRIPTS)
    rtl = any(b for b in bases) or any(u.level for p in plans for u in p.units)
    if options.mode == 'remap' and (complex_ or rtl):
        if not options.auto_unit:
            raise InputRejected('remap mode cannot reproduce %s text (a browser shapes private codes without their '
                                'script); use mode unit' % (', '.join(complex_) or 'right-to-left'))
        import dataclasses as _dc
        options = _dc.replace(options, mode='unit')
        mode_switched = 'remap -> unit (%s)' % (', '.join(complex_) or 'right-to-left text')
    else:
        mode_switched = None
    break_before = None
    if options.measure_breaks != 'off' and (scripts & linebreak.NON_AL_SCRIPTS or (
            options.mode != 'remap' and _glyph_mode_risks(plans))):
        break_before = _measure_breaks(source, texts, options)
    _check_used_extents(source, plans, options, t0)
    _budget(options, t0, 'shaping')
    missing = sorted({u.text for p in plans for u in p.units if u.kind == 'missing'})
    if missing and options.missing == 'error':
        raise MissingGlyphs('the font cannot draw %d character(s): %s' % (len(missing), ' '.join(missing[:40])),
                            missing=missing)
    family = 'ShieldDoc %s' % doc_id[:8]
    # characters the font cannot draw that options.missing == 'keep' leaves in the page as clear text
    unprotected = sum(len(u.text) for p in plans for u in p.units if u.kind == 'missing') if options.missing == 'keep' else 0
    rng_codes = drbg(key, 'codes')
    codes_src = _Codes(options.codes, rng_codes)
    font = source.font
    cmap_src = font.getBestCmap() or {}
    order = font.getGlyphOrder()
    hmtx = font['hmtx']
    space_name = cmap_src.get(0x20)
    space_adv = hmtx[space_name][0] if space_name else source.upm // 4
    stats = {'shape_s': round(t_shape - t0, 4), 'unprotected_chars': unprotected,
             'scripts': sorted(scripts - {'Zyyy', 'Zinh', 'Zzzz'})}
    if mode_switched:
        stats['mode_switched'] = mode_switched
    if break_before is not None:
        stats['measured_breaks'] = sum(len(b) for b in break_before)

    if options.mode == 'remap':
        coded, plain = set(), set()
        for p in plans:
            text = ''.join(u.text for u in p.units)
            mask = linebreak.remap_coded(text)
            off = 0
            for u in p.units:
                if u.kind == 'ink':
                    for k, c in enumerate(u.text):
                        (coded if mask[off + k] else plain).add(ord(c))
                off += len(u.text)
        chars = sorted(coded)
        cc = {cp: codes_src.take(max(1, options.homophones)) for cp in chars}
        if missing and options.missing == 'notdef':
            cc[NOTDEF_KEY] = codes_src.take(1)
        out_font = _built(lambda: build_remap_font(font, cc, family=family, keep_hinting=options.keep_hinting,
                                                   plain=plain, src_data=source.data,
                                                   noise=noise_units(options.remap_noise_em, source.upm),
                                                   rng=drbg(key, 'remap-harden'),
                                                   shuffle=options.shuffle_glyphs))
        _budget(options, t0, 'font build')
        para_refs = []
        for p in plans:
            para_refs.append([UnitRef(u.kind, u.text, -1, u.advance, u.level) for u in p.units])
        stats.update(build_s=round(time.perf_counter() - t_shape, 4), symbols=len(chars), served_plain=len(plain),
                     glyphs=len(out_font.getGlyphOrder()))
        return ProtectedDocument(doc_id=doc_id, options=options, source=source, font=out_font,
                                 paragraphs=para_refs, texts=texts, chains={}, char_glyph={}, codes=cc,
                                 n_variants=1, stats=stats, missing=missing, family=family,
                                 plain_chars=frozenset(plain), bases=bases, break_before=break_before)

    lib = GlyphLibrary(font)
    variants = options.variants
    if variants is not None and hasattr(variants, 'secret') and not getattr(variants, 'secret', None):
        import dataclasses as _dc
        # keyed per-symbol direction and base offset (red team R2: with a public +-a pair around the public
        # outline, the shape alone told which variant was bit 0 and where the original sat)
        variants = _dc.replace(variants, secret=drbg(key, 'variant-secret').generate(32))
    n_var = variants.count if variants is not None else 1
    rng_frag = drbg(key, 'fragment')
    rng_order = drbg(key, 'piece-order')
    rng_noise = drbg(key, 'outline-noise')
    amp = noise_units(options.noise_em, source.upm)
    inv = _Inventory()
    symbols = {}          # appearance -> symbol id
    sym_pieces = []       # symbol id -> list of piece ops per variant
    chains = {}
    para_refs = []
    for p in plans:
        refs = []
        for u in p.units:
            if u.kind != 'ink' and not (u.kind == 'missing' and options.missing == 'notdef'):
                refs.append(UnitRef(u.kind, u.text, -1, u.advance, u.level))
                continue
            app = u.glyphs if u.kind == 'ink' else ((0, 0, 0),)
            sid = symbols.get(app)
            if sid is None:
                sid = len(sym_pieces)
                if sid >= MAX_SYMBOLS:
                    raise LimitExceeded('document needs more than %d distinct symbols' % MAX_SYMBOLS)
                if options.max_seconds is not None and time.perf_counter() - t0 > options.max_seconds:
                    raise LimitExceeded('protect() exceeded its time budget of %.1f s after %d symbols'
                                        % (options.max_seconds, sid), symbols=sid)
                symbols[app] = sid
                # a unit of several original glyphs (base + marks, conjuncts) is a shape the public font does not
                # contain, so exact matching fails without noise; noise on top of the marks' sub-pixel placement
                # failed the PDF check on Arabic (8 px per 10k > 5, 2026-12-13)
                ops = jitter_ops(lib.appearance_ops(app), rng_noise, amp if len(app) == 1 else 0)
                # pieces of the original outline; every variant is applied to the same pieces
                if options.mode == 'fragment':
                    try:
                        fr = fragment(ops, source.upm, rng_frag, options.fragment)
                    except ShieldError:
                        raise
                    except Exception as exc:      # e.g. pathops on degenerate outlines (REMEDIATION-LOG F-008)
                        raise UnsupportedFont('fragment mode could not cut the glyphs of %r: %s: %s'
                                              % (u.text, type(exc).__name__, str(exc)[:160])) from exc
                    base_pieces = [pc.ops for pc in fr.pieces]
                else:
                    base_pieces = [ops]
                if variants is None:
                    per_var = [base_pieces]
                else:
                    per_var = [[variants.apply(v, pc, sid, source) for pc in base_pieces] for v in range(n_var)]
                # random drawing order of pieces (decides which piece carries the advance in 'stack')
                perm = list(range(len(per_var[0])))
                rng_order.shuffle(perm)
                sym_pieces.append([[pcs[i] for i in perm] for pcs in per_var])
            for v in range(n_var):
                ck = (sid, v, u.advance)
                if ck not in chains:
                    chains[ck] = _chain(inv, sym_pieces[sid][v], u.advance, options.scheme)
            refs.append(UnitRef('ink', u.text, sid, u.advance, u.level))
        para_refs.append(refs)
    t_plan = time.perf_counter()
    if options.shuffle_glyphs and len(inv.specs) > 1:
        # glyph ids in a keyed order instead of first appearance: the same text no longer gives the same glyph-id
        # stream in every document, and Trace variants of one symbol no longer sit at adjacent ids (whose parity
        # was the mark bit; red team R2)
        perm = list(range(len(inv.specs)))
        drbg(key, 'glyph-order').shuffle(perm)                   # perm[old] = new
        specs = [None] * len(inv.specs)
        for old, new in enumerate(perm):
            specs[new] = inv.specs[old]
        inv.specs = specs
        chains = {k: [perm[g] for g in v] for k, v in chains.items()}
    # codes
    codes = {}
    for g in range(len(inv.specs)):
        codes[g] = codes_src.take(max(1, options.homophones))
    cmap = {c: g for g, cs in codes.items() for c in cs}
    cmap[0x20] = 'space'
    cmap[0xA0] = 'space'
    notdef_ops = lib.ops(0)
    out_font = _built(lambda: build_glyph_font(font, inv.specs, cmap, family=family, notdef_ops=notdef_ops,
                                               space_advance=space_adv, cff=source.is_cff))
    _budget(options, t0, 'font build')
    t_build = time.perf_counter()
    stats.update(plan_s=round(t_plan - t_shape, 4), build_s=round(t_build - t_plan, 4), symbols=len(sym_pieces),
                 glyphs=len(inv.specs), pieces_per_symbol=round(sum(len(s[0]) for s in sym_pieces) / max(1, len(sym_pieces)), 3))
    return ProtectedDocument(doc_id=doc_id, options=options, source=source, font=out_font, paragraphs=para_refs,
                             texts=texts, chains=chains, char_glyph={}, codes=codes, n_variants=n_var,
                             stats=stats, missing=missing, family=family, bases=bases, break_before=break_before)


MAX_EXTENT_EM = 16


def _glyph_mode_risks(plans) -> bool:
    """Would a glyph-mode build (every character coded) have line-break risks (punctuation, dashes ...)?"""
    for p in plans:
        mask = [u.kind in ('ink', 'missing') for u in p.units for _c in u.text]
        if linebreak.risks(p.text, mask):
            return True
    return False


def _measure_breaks(source, texts, options):
    """Break opportunities of the original text, measured in Chromium (None when Chromium is unavailable: the
    positions then stay line-break risks and the release check fails closed)."""
    try:
        from .fidelity import measure_breaks
        return measure_breaks(source.data, texts, lang=options.lang or 'vi')
    except ShieldError:
        return None


def _built(make):
    """Run a font build; errors of the font library on hostile input (e.g. a maxp field overflowing its uint16
    format) are refusals of the font, not defects (REMEDIATION-LOG R-004)."""
    import struct
    try:
        return make()
    except ShieldError:
        raise
    except (ValueError, OverflowError, struct.error) as exc:
        raise UnsupportedFont('the protected font could not be built from this font: %s: %s'
                              % (type(exc).__name__, str(exc)[:160])) from exc


def _check_used_extents(source, plans, options=None, t0=None):
    """The outlines of the glyphs this document uses must fit MAX_EXTENT_EM em (REMEDIATION-LOG F-009); the
    declared metrics were checked at intake, but they can lie. The time budget is checked per glyph (R-004)."""
    from fontTools.pens.boundsPen import BoundsPen
    order = source.font.getGlyphOrder()
    gids = {g[0] for p in plans for u in p.units if u.kind == 'ink' for g in u.glyphs}
    gs = source.font.getGlyphSet()
    lim = MAX_EXTENT_EM * source.upm
    for k, gid in enumerate(sorted(gids)):
        if options is not None:
            _budget(options, t0, 'reading %d glyph outlines' % k)
        if not 0 <= gid < len(order):
            continue
        try:
            pen = BoundsPen(gs)
            gs[order[gid]].draw(pen)
        except Exception as exc:
            raise UnsupportedFont('glyph %s could not be read: %s' % (order[gid], type(exc).__name__)) from exc
        b = pen.bounds
        adv = source.font['hmtx'][order[gid]][0]
        if (b and max(abs(v) for v in b) > lim) or adv > lim:
            raise UnsupportedFont('implausible metrics: glyph %s extends beyond %d em (unitsPerEm %d)'
                                  % (order[gid], MAX_EXTENT_EM, source.upm), glyph=order[gid])


def _check_combining_runs(text, pi):
    """Refuse a run of more than MAX_COMBINING_RUN combining marks on one base (R-005e: thousands of stacked
    marks exhausted HarfBuzz's buffers); Vietnamese needs at most two."""
    import unicodedata
    run = 0
    for i, ch in enumerate(text):
        if unicodedata.combining(ch) or unicodedata.category(ch) in ('Mn', 'Me'):
            run += 1
            if run > MAX_COMBINING_RUN:
                raise InputRejected('paragraph %d has more than %d combining marks on one base character (at %d; '
                                    'Unicode stream-safe limit)' % (pi, MAX_COMBINING_RUN, i), paragraph=pi, index=i)
        else:
            run = 0


def _budget(options, t0, stage):
    if options.max_seconds is not None and time.perf_counter() - t0 > options.max_seconds:
        raise LimitExceeded('protect() exceeded its time budget of %.1f s after %s' % (options.max_seconds, stage))


def _chain(inv: _Inventory, pieces, advance, scheme):
    """Glyph indices drawing `pieces` (ops in the unit frame) with total advance `advance`."""
    if not pieces:
        return [inv.add([], advance)]
    if len(pieces) == 1:
        return [inv.add(pieces[0], advance)]
    if scheme == 'stack':
        out = [inv.add(pc, 0) for pc in pieces[:-1]]
        out.append(inv.add(pieces[-1], advance))
        return out
    if scheme == 'walk':
        bx = []
        for pc in pieces:
            b = bounds(pc)
            bx.append(b[0] if b else 0)
        order = sorted(range(len(pieces)), key=lambda i: bx[i])
        pens = []
        p = 0
        for j, i in enumerate(order):
            if j > 0:
                p = min(max(p, int(round(bx[i]))), advance)
            pens.append(p)
        out = []
        for j, i in enumerate(order):
            nxt = pens[j + 1] if j + 1 < len(order) else advance
            out.append(inv.add(translate_ops(pieces[i], -pens[j]), nxt - pens[j]))
        return out
    raise ShieldError('unknown pen scheme %r' % scheme)
