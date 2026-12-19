"""Layout channel for PDF copies: per-copy word shifts (no glyph is modified).

A slot is one word of a line with >= 3 words (every second word: words 1, 3, 5, ... of the line). The word
moves by +-d points while both neighbours stay, so line breaks and line ends are identical in every copy
(word-shift coding in the style of Brassil et al. 1995). Slot bits come from a balanced random code (p = 1/2)
keyed in a separate domain from the glyph channel, so the two channels can be scored together under the
same Bernstein bound (innocent codewords stay independent of the evidence).

This is the channel of the patent-conservative build (TraceParams.family = 'none'): no homophones, no glyph
variants. It exists only in PDF output; HTML copies are laid out by the browser.

Removal: an informed attacker who parses the PDF content stream can re-space every line (vector), or segment
words in an image and re-space them (raster, harder). Reported in KNOWN-LIMITATIONS.md.
"""
from __future__ import annotations

import math

import numpy as np

from shield.trace import codes

DOMAIN = '|layout'
LLR_VECTOR = 12.0


def options_for(tdoc, base=None):
    from shield.core.pdf import PdfLayoutOptions
    o = base or PdfLayoutOptions()
    o.word_shift_pt = float(getattr(tdoc.params, 'layout_pt', 0.0) or 0.0)
    return o


def slots(tdoc, options=None):
    """Slot table (page, line, j, shift, first_pos, last_pos) of the document's PDF layout (bit independent)."""
    from shield.core.pdf import write_pdf
    o = options_for(tdoc, options)
    if not o.word_shift_pt:
        return []
    key = ('_layout_slots', o.page, o.size_pt, o.leading, o.margin_pt, o.par_space_pt, o.word_shift_pt)
    cache = tdoc.__dict__.setdefault('_cache', {})
    if key not in cache:
        res = write_pdf(tdoc, np.zeros(tdoc.n, np.int8), options=o, layout_bits=np.zeros(1 << 20, np.int8))
        cache[key] = res.gaps
    return cache[key]


def biases(key, tdoc, m):
    return codes.biases(key.master, tdoc.doc_id + DOMAIN, m, 0.5, 'balanced')


def copy_bits(key, tdoc, copy_index, m=None, nonce=b''):
    m = len(slots(tdoc)) if m is None else m
    return codes.codeword(key.master, tdoc.doc_id + DOMAIN, copy_index, biases(key, tdoc, m), nonce)


# ------------------------------------------------------------------------------------------------- vector
def extract_vector_pdf(pdf_bytes, tdoc, glyph_alignment=None):
    """Slot LLRs from the drawn positions of the shifted words (first glyph origin of each slot word).

    The observed units are aligned to document positions with the same sequence alignment as the glyph
    channel, so excerpts and page extraction work; a slot is read only if its word and both neighbours'
    adjacent units are observed."""
    import pymupdf
    from shield.trace.align import matching_blocks
    S = slots(tdoc)
    if not S:
        return np.full(0, np.nan), {'slots': 0}
    d = pymupdf.open(stream=pdf_bytes, filetype='pdf')
    obs, xs = [], []                  # (sid) per observed unit, x origin (pt) of the unit's first glyph
    for page in d:
        for span in page.get_texttrace():
            cur, x0 = [], None
            for ch in span.get('chars', ()):
                g = ch[1] - 2
                if g not in tdoc.glyph_adv:
                    cur, x0 = [], None
                    continue
                if not cur:
                    x0 = ch[2][0]
                cur.append(g)
                if tdoc.glyph_adv[g] > 0:
                    k = tdoc.chain_of.get(tuple(cur))
                    if k is not None:
                        obs.append(k[0])
                        xs.append(x0)
                    cur, x0 = [], None
    pos_x = np.full(tdoc.n, np.nan)
    for a, b, size in matching_blocks(obs, tdoc.pos_sid):
        pos_x[b:b + size] = xs[a:a + size]
    # reference x of each slot's first unit for bit 0 and bit 1 (from the writer's own unit boxes)
    from shield.core.pdf import write_pdf
    o = options_for(tdoc)
    r0 = write_pdf(tdoc, np.zeros(tdoc.n, np.int8), options=o, layout_bits=np.zeros(len(S), np.int8))
    r1 = write_pdf(tdoc, np.zeros(tdoc.n, np.int8), options=o, layout_bits=np.ones(len(S), np.int8))
    llr = np.full(len(S), np.nan)
    for i, (pg, line, j, dd, first, last) in enumerate(S):
        x = pos_x[first]
        # neighbour anchor: the unit just before the shifted word (end of word j) does not move
        prev = first - 1
        if np.isnan(x) or prev < 0 or np.isnan(pos_x[prev]):
            continue
        rel = x - pos_x[prev]
        rel0 = r0.units[first][1] - r0.units[prev][1]
        rel1 = r1.units[first][1] - r1.units[prev][1]
        mid, half = (rel0 + rel1) / 2, abs(rel1 - rel0) / 2
        if half <= 0:
            continue
        t = (rel - mid) / half                   # +1 for bit 1, -1 for bit 0
        if abs(t) < 0.5 or abs(t) > 1.5:
            llr[i] = 0.0                         # observed, but the spacing matches neither reference
        else:
            llr[i] = LLR_VECTOR * math.copysign(1.0, t * (1 if rel1 > rel0 else -1))
    return llr, {'slots': len(S), 'slots_read': int(np.sum(~np.isnan(llr)))}


# ------------------------------------------------------------------------------------------------- raster
class LayoutReferences:
    def __init__(self, tdoc, dpi, glyph_bits=None):
        import pymupdf
        from shield.core.pdf import write_pdf
        self.slots = slots(tdoc)
        o = options_for(tdoc)
        gb = np.zeros(tdoc.n, np.int8) if glyph_bits is None else glyph_bits
        m = len(self.slots)
        res = [write_pdf(tdoc, gb, options=o, layout_bits=np.full(m, b, np.int8)) for b in (0, 1)]
        self.pages = []
        for r in res:
            dd = pymupdf.open(stream=r.data, filetype='pdf')
            imgs = []
            for p in dd:
                pix = p.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
                imgs.append(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).astype(np.float32))
            self.pages.append(imgs)
        k = dpi / 72.0
        self.boxes = []
        for (pg, line, j, d, first, last) in self.slots:
            u0a, u0b = res[0].units[first], res[0].units[last]
            u1a, u1b = res[1].units[first], res[1].units[last]
            x0 = min(u0a[1], u1a[1]) * k
            x1 = max(u0b[3], u1b[3]) * k
            self.boxes.append((pg, x0, u0a[2] * k, x1, u0a[4] * k))


def extract_raster_pdf(page_images, tdoc, *, dpi=None, page_numbers=None, glyph_bits=None):
    """Slot LLRs from images of PDF pages (dpi estimated per page when not given)."""
    from shield.trace import raster
    S = slots(tdoc)
    llr = np.full(len(S), np.nan)
    if not S:
        return llr, {'slots': 0}
    info = {'slots': len(S), 'pages': []}
    refs_by_dpi, dcache = {}, {}
    for ii, img in enumerate(page_images):
        pno = page_numbers[ii] if page_numbers else ii
        obs = raster.gray(img)
        d = dpi or raster.estimate_pdf_dpi(obs, tdoc, pno, cache=dcache)
        refs = refs_by_dpi.get(d) or LayoutReferences(tdoc, d, glyph_bits)
        refs_by_dpi[d] = refs
        R0, R1 = refs.pages[0][pno], refs.pages[1][pno]
        O, valid, ai = raster.align(obs, R0)
        if O is None:
            info['pages'].append(dict(ai, page=pno))
            continue
        boxes = [None if b[0] != pno else b[1:] for b in refs.boxes]
        part, pi = raster._decode_page(O, valid, R0, R1, boxes, refine_lines=False)
        m = ~np.isnan(part)
        llr[m] = part[m]
        info['pages'].append(dict(ai, page=pno, dpi=d, **pi))
    info['slots_read'] = int(np.sum(~np.isnan(llr)))
    return llr, info
