"""Protected PDF output (own minimal writer; no third-party PDF library needed).

Supported input: the unit plan of a glyph-mode document (Shield 'unit' or 'fragment' mode; Trace copies).
Not supported: remap mode (needs GPOS positioning), and protecting an existing PDF (not implemented).

The text is laid out by Shield (greedy line breaking on unit advances, left aligned, A4 by default) and
drawn with a Type0 font (Identity-H, glyph ids as CIDs, CIDToGIDMap Identity) embedding the document's
glyph font (FontFile2 for TrueType outlines, FontFile3/OpenType for CFF). By default there is no ToUnicode
map, so text extraction yields no real text; `tounicode='decoy'` maps every glyph to a plausible but wrong
letter instead (extractors then return fluent-looking nonsense).

`layout` returned with the bytes gives, per ink unit (position), (page, x0, y0, x1, y1) in PDF points with
the origin at the top-left of the page (y down), for the raster Trace decoder, plus inter-word gap records
for the layout channel.
"""
from __future__ import annotations

import io
import zlib
from dataclasses import dataclass, field

A4 = (595.276, 841.89)


@dataclass
class PdfLayoutOptions:
    page: tuple = A4
    size_pt: float = 11.0
    leading: float = 1.45
    margin_pt: float = 72.0
    par_space_pt: float = 6.0
    tounicode: str | None = None              # None | 'decoy'
    word_shift_pt: float = 0.0                # layout channel amplitude (0 = off)


@dataclass
class PdfResult:
    data: bytes
    units: list                               # per position: (page, x0, y0, x1, y1) points, top-left origin
    gaps: list = field(default_factory=list)  # layout slots: (page, line, j, shift_pt, first_pos, last_pos)
    pages: int = 0
    gate: str = 'NOT GATED: write_pdf does not check its output; use fidelity.pdf_check'   # stated on every result


def _units(doc):
    out = []
    for units in doc.paragraphs:
        row = []
        for u in units:
            if isinstance(u, (list, tuple)):
                t = tuple(u)
                row.append(t if len(t) >= 5 else t + (0,) * (5 - len(t)))
            else:
                row.append((u.kind, u.text, u.symbol, u.advance, getattr(u, 'level', 0)))
        out.append(row)
    return out


def _font_info(font_bytes):
    from fontTools.ttLib import TTFont
    f = TTFont(io.BytesIO(font_bytes))
    upm = f['head'].unitsPerEm
    hm = f['hmtx']
    order = f.getGlyphOrder()
    widths = [hm[n][0] for n in order]
    os2 = f['OS/2']
    hhea = f['hhea']
    head = f['head']
    cff = 'CFF ' in f
    name = 'ShieldDoc'
    return {'upm': upm, 'widths': widths, 'ascent': hhea.ascent, 'descent': hhea.descent,
            'bbox': [head.xMin, head.yMin, head.xMax, head.yMax], 'cap': getattr(os2, 'sCapHeight', 700) or 700,
            'cff': cff, 'name': name, 'n': len(order), 'italic': f['post'].italicAngle}


class _Writer:
    def __init__(self):
        self.objs = []

    def add(self, body: bytes) -> int:
        self.objs.append(body)
        return len(self.objs)

    def set(self, num, body: bytes):
        self.objs[num - 1] = body

    def stream(self, data: bytes, extra=b'', compress=True) -> int:
        if compress:
            data = zlib.compress(data, 9)
            extra += b'/Filter /FlateDecode '
        return self.add(b'<< ' + extra + b'/Length %d >>\nstream\n' % len(data) + data + b'\nendstream')

    def bytes(self, root, info=None) -> bytes:
        out = io.BytesIO()
        out.write(b'%PDF-1.7\n%\xe2\xe3\xcf\xd3\n')
        offs = []
        for i, body in enumerate(self.objs, 1):
            offs.append(out.tell())
            out.write(b'%d 0 obj\n' % i + body + b'\nendobj\n')
        x = out.tell()
        out.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(self.objs) + 1))
        for o in offs:
            out.write(b'%010d 00000 n \n' % o)
        tr = b'trailer\n<< /Size %d /Root %d 0 R ' % (len(self.objs) + 1, root)
        if info:
            tr += b'/Info %d 0 R ' % info
        out.write(tr + b'>>\nstartxref\n%d\n%%%%EOF\n' % x)
        return out.getvalue()


def _pdf_str(s: str) -> bytes:
    b = s.encode('utf-16-be')
    return b'<FEFF' + b.hex().upper().encode() + b'>'


def write_pdf(doc, bits=None, *, chains=None, font_bytes=None, options: PdfLayoutOptions | None = None,
              meta: dict | None = None, layout_bits=None, decoy_rng=None, glyph_runs=None,
              space_advance=None) -> PdfResult:
    """doc: ProtectedDocument or TracedDocument (glyph modes). bits: variant per position (Trace) or None.

    `glyph_runs(pi, ui) -> ((gid, dx, dy), ...)` (font units, relative to the unit origin) draws each ink unit
    with those glyphs of `font_bytes` instead of the document's chains, and `space_advance` (font units) replaces
    the advance of glyph 1 as the word space: fidelity.pdf_check uses both to write the reference PDF (the
    original font laid out by this same writer)."""
    o = options or PdfLayoutOptions()
    chains = chains if chains is not None else (doc.chains if glyph_runs is None else {})
    font_bytes = font_bytes or doc.font_bytes('sfnt')
    fi = _font_info(font_bytes)
    sc = o.size_pt / fi['upm']
    pw, ph = o.page
    x_left, x_right = o.margin_pt, pw - o.margin_pt
    lead = o.size_pt * o.leading
    asc, desc = fi['ascent'] * sc, -fi['descent'] * sc
    units = _units(doc)
    pos_index = {}
    k = 0
    for pi, row in enumerate(units):
        for ui, u in enumerate(row):
            if u[0] == 'ink':
                pos_index[(pi, ui)] = k
                k += 1
    n_pos = k
    space_w = (fi['widths'][1] if space_advance is None else space_advance) * sc

    def glyphs_of(pi, ui, u):
        v = int(bits[pos_index[(pi, ui)]]) if bits is not None else 0
        return [g + 2 for g in chains[(u[2], v, u[3])]]

    # ---- layout: words (ink units between spaces, also split at the break opportunities of scripts without
    # spaces), greedy line breaking in reading order, then each line in display order (bidi rule L2), right
    # aligned in a right-to-left paragraph
    pages = [[]]                       # per page: list of (y_baseline, [(x, [gids], pos or None)])
    unit_boxes = [None] * n_pos
    gaps = []
    y = o.margin_pt + asc
    lb = 0
    bases = list(getattr(doc, 'bases', None) or [])
    breaks = getattr(doc, 'break_before', None)
    for pi, row in enumerate(units):
        base = bases[pi] if pi < len(bases) else 0
        brk = breaks[pi] if breaks and pi < len(breaks) else None
        words, cur = [], []             # word: (space unit before it or None, [(ui, u)])
        sp_before = None
        off = 0
        prev = None
        for ui, u in enumerate(row):
            at, off = off, off + len(u[1])
            if u[0] == 'space':
                if cur:
                    words.append((sp_before, cur))
                    cur = []
                sp_before = u
                prev = None
            elif u[0] == 'ink':
                if cur and prev is not None and _break_inside(brk, at, prev[1], u[1]):
                    words.append((sp_before, cur))
                    cur, sp_before = [], False          # False: joined without a space
                cur.append((ui, u))
                prev = u
        if cur:
            words.append((sp_before, cur))
        line, width = [], 0.0
        lines = []
        for w in words:
            ww = sum(u[3] for _, u in w[1]) * sc
            need = ww + (space_w if line and w[0] else 0)
            if line and width + need > x_right - x_left:
                lines.append(line)
                line, width = [], 0.0
                need = ww
            line.append(w)
            width += need
        if line:
            lines.append(line)
        for li, line in enumerate(lines):
            if y + desc > ph - o.margin_pt:
                pages.append([])
                y = o.margin_pt + asc
            plain = base == 0 and all(w[0] is not False and all(u[4] == 0 for _, u in w[1]) for w in line)
            gap_shift = [0.0] * max(0, len(line) - 1)
            if plain and o.word_shift_pt and layout_bits is not None and len(line) >= 3:
                for j in range(0, len(line) - 2, 2):
                    bidx = len(gaps)
                    b = int(layout_bits[bidx % len(layout_bits)])
                    d = o.word_shift_pt * (1 if b else -1)
                    gap_shift[j] += d
                    gap_shift[j + 1] -= d
                    first = pos_index[(pi, line[j + 1][1][0][0])]          # first unit of the shifted word
                    last = pos_index[(pi, line[j + 1][1][-1][0])]
                    gaps.append((len(pages) - 1, lb, j, d, first, last))
            # items in reading order: ('u', ui, u) or ('s', width, level)
            items = []
            for wi, (sp, w) in enumerate(line):
                if wi and sp:
                    items.append(('s', space_w + gap_shift[wi - 1], sp[4] if sp[4] is not None else base))
                for ui, u in w:
                    items.append(('u', ui, u))
            lv = [it[2][4] if it[0] == 'u' else it[2] for it in items]
            order = _bidi_visual(lv) if (base or any(lv)) else range(len(items))
            total = sum(it[2][3] * sc if it[0] == 'u' else it[1] for it in items)
            x = x_left if base == 0 else x_right - total
            runs = []
            for k in order:
                it = items[k]
                if it[0] == 's':
                    x += it[1]
                    continue
                _, ui, u = it
                p = pos_index[(pi, ui)]
                if glyph_runs is not None:
                    for gid, dx, dy in glyph_runs(pi, ui):
                        runs.append((x + dx * sc, [gid], dy * sc))
                else:
                    runs.append((x, glyphs_of(pi, ui, u)))
                unit_boxes[p] = (len(pages) - 1, x, y - asc, x + u[3] * sc, y + desc)
                x += u[3] * sc
            pages[-1].append((y, runs))
            y += lead
            lb += 1
        y += o.par_space_pt
    # ---- objects
    W = _Writer()
    catalog = W.add(b'')
    pages_obj = W.add(b'')
    ff = W.stream(font_bytes, extra=(b'/Subtype /OpenType ' if fi['cff'] else b'/Length1 %d ' % len(font_bytes)))
    fname = fi['name'].encode()
    fd = W.add(b'<< /Type /FontDescriptor /FontName /%s /Flags 32 /FontBBox [%s] /ItalicAngle %d '
               b'/Ascent %d /Descent %d /CapHeight %d /StemV 80 /%s %d 0 R >>'
               % (fname, ' '.join(str(int(v)) for v in fi['bbox']).encode(), int(fi['italic']),
                  fi['ascent'], fi['descent'], fi['cap'], b'FontFile3' if fi['cff'] else b'FontFile2', ff))
    wscale = 1000.0 / fi['upm']
    warr = b'[0 [' + b' '.join(b'%d' % round(w * wscale) for w in fi['widths']) + b']]'
    cid = W.add(b'<< /Type /Font /Subtype /%s /BaseFont /%s /CIDSystemInfo << /Registry (Adobe) /Ordering '
                b'(Identity) /Supplement 0 >> /FontDescriptor %d 0 R /W %s %s>>'
                % (b'CIDFontType0' if fi['cff'] else b'CIDFontType2', fname, fd, warr,
                   b'' if fi['cff'] else b'/CIDToGIDMap /Identity '))
    extra = b''
    if o.tounicode == 'decoy':
        extra = b'/ToUnicode %d 0 R ' % W.stream(_decoy_cmap(fi['n'], decoy_rng))
    font = W.add(b'<< /Type /Font /Subtype /Type0 /BaseFont /%s /Encoding /Identity-H /DescendantFonts [%d 0 R] %s>>'
                 % (fname, cid, extra))
    kids = []
    for lines in pages:
        ops = [b'BT /F1 %s Tf' % _num(o.size_pt)]
        for yb, runs in lines:
            for run in runs:
                x, gl, dy = run[0], run[1], (run[2] if len(run) > 2 else 0.0)
                ops.append(b'1 0 0 1 %s %s Tm <%s> Tj' % (_num(x), _num(ph - yb + dy),
                                                          ''.join('%04X' % g for g in gl).encode()))
        ops.append(b'ET')
        content = W.stream(b'\n'.join(ops))
        kids.append(W.add(b'<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %s %s] /Resources << /Font << /F1 %d 0 R >> >> '
                          b'/Contents %d 0 R >>' % (pages_obj, _num(pw), _num(ph), font, content)))
    W.set(pages_obj, b'<< /Type /Pages /Kids [%s] /Count %d >>' % (b' '.join(b'%d 0 R' % k for k in kids), len(kids)))
    W.set(catalog, b'<< /Type /Catalog /Pages %d 0 R >>' % pages_obj)
    info = None
    if meta:
        items = b' '.join(b'/%s %s' % (k.encode(), _pdf_str(str(v))) for k, v in meta.items())
        info = W.add(b'<< /Producer (VFE Shield) %s >>' % items)
    else:
        info = W.add(b'<< /Producer (VFE Shield) >>')
    return PdfResult(data=W.bytes(catalog, info), units=unit_boxes, gaps=gaps, pages=len(pages))


def _bidi_visual(levels):
    from .bidi import visual
    return visual(levels)


def _break_inside(measured, at, a: str, b: str) -> bool:
    """A line may break between ink units `a` and `b` (texts) inside a word: at the measured opportunities when
    the document has them, else between ideographs (CJK) except before closing and after opening punctuation."""
    if measured is not None:
        return at in measured
    from .linebreak import cjk_break_between
    return bool(a) and bool(b) and cjk_break_between(a[-1], b[0])


def _num(v):
    s = ('%.3f' % v).rstrip('0').rstrip('.')
    return s.encode()


def _decoy_cmap(n, rng):
    letters = 'aaaaeeeeiiioooouuunnnhhhttcgmdlrsvbpkqxyêôơưâăđáàảãạéèẻẽẹíìóòúùýỳ'
    pairs = []
    for g in range(2, n):
        ch = letters[rng.below(len(letters))] if rng is not None else letters[g % len(letters)]
        pairs.append('<%04X> <%04X>' % (g, ord(ch)))
    body = ['/CIDInit /ProcSet findresource begin', '12 dict begin', 'begincmap',
            '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def',
            '/CMapName /Shield-Decoy def', '/CMapType 2 def', '1 begincodespacerange', '<0000> <FFFF>',
            'endcodespacerange']
    for i in range(0, len(pairs), 100):
        chunk = pairs[i:i + 100]
        body.append('%d beginbfchar' % len(chunk))
        body += chunk
        body.append('endbfchar')
    body += ['endcmap', 'CMapName currentdict /CMap defineresource pop', 'end', 'end']
    return '\n'.join(body).encode()
