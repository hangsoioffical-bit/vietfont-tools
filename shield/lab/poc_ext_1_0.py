"""Shield 1.0 extension round: one bounded proof of concept per direction (Font, Design/SVG, Office/DOCX).

Each PoC embeds a 64-bit copy code with a keyed position choice, then tries to decode it after the
transformations a leaked file typically goes through. The verdict rule is fixed in advance: a direction is
'experimental' only if identity and at least one realistic transformation keep >= 95% of bits; anything else is
'unsupported'. Nothing here is wired into the product.

    python -X utf8 -m shield.lab.poc_ext_1_0 [font_path] > result.json
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
import sys
import zipfile
from pathlib import Path

BITS = 64


def keyed_order(key: bytes, items, n):
    """Pick n positions from items in a key-dependent order (the decoder needs the same key)."""
    ranked = sorted(items, key=lambda x: hmac.new(key, str(x).encode(), hashlib.sha256).digest())
    return ranked[:n]


def bit_agreement(a, b):
    known = [(x, y) for x, y in zip(a, b) if y is not None]
    return (sum(x == y for x, y in known) / BITS) if known else 0.0, len(known)


# ------------------------------------------------------------------------------------------------ Font
def font_poc(font_path: Path):
    from fontTools.ttLib import TTFont
    from fontTools import subset
    key = secrets.token_bytes(16)
    code = [secrets.randbelow(2) for _ in range(BITS)]
    base = TTFont(str(font_path))
    hmtx = base['hmtx']
    cmap = base.getBestCmap()
    # only glyphs reached from the cmap with a non-zero advance; two glyphs per bit (+1 / -1 pair is less visible
    # than a single shift and survives a uniform rescale of advances better)
    cands = sorted({g for g in cmap.values() if hmtx[g][0] > 0})
    pos = keyed_order(key, cands, BITS * 2)
    marked = TTFont(str(font_path))
    for i, bit in enumerate(code):
        a, b = pos[2 * i], pos[2 * i + 1]
        d = 1 if bit else -1
        w, lsb = marked['hmtx'][a]; marked['hmtx'][a] = (w + d, lsb)
        w, lsb = marked['hmtx'][b]; marked['hmtx'][b] = (w - d, lsb)

    def decode(f: TTFont):
        out = []
        hm = f['hmtx'].metrics
        for i in range(BITS):
            a, b = pos[2 * i], pos[2 * i + 1]
            if a not in hm or b not in hm:
                out.append(None)
                continue
            da = hm[a][0] - hmtx[a][0]
            db = hm[b][0] - hmtx[b][0]
            s = da - db
            out.append(None if s == 0 else int(s > 0))
        return out

    def rt(f, flavor=None):
        bio = io.BytesIO()
        f.flavor = flavor
        f.save(bio)
        bio.seek(0)
        g = TTFont(bio)
        g.flavor = None
        return g

    res = {}
    res['identity'] = bit_agreement(code, decode(rt(marked)))
    try:
        res['woff2_roundtrip'] = bit_agreement(code, decode(rt(rt(marked, 'woff2'))))
    except Exception as exc:
        res['woff2_roundtrip'] = ('error', type(exc).__name__)
    m2 = rt(marked)
    for rec in m2['name'].names:
        if rec.nameID in (1, 3, 4, 6, 16):
            rec.string = 'Renamed Family'
    res['renamed_metadata'] = bit_agreement(code, decode(rt(m2)))
    s = subset.Subsetter(subset.Options(glyph_names=True, notdef_outline=True))
    s.populate(text='Tiếng Việt có dấu: ầ ẫ ặ ư ơ đ ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz 0123456789')
    m3 = rt(marked)
    s.subset(m3)
    res['subset_vietnamese_page'] = bit_agreement(code, decode(m3))
    m4 = rt(marked)
    for g in list(m4['hmtx'].metrics):                       # an editor that rounds advances to multiples of 5 units
        w, l = m4['hmtx'][g]
        m4['hmtx'][g] = (int(round(w / 5.0) * 5), l)
    res['advances_rounded_to_5'] = bit_agreement(code, decode(m4))
    upm = base['head'].unitsPerEm
    return {'direction': 'Trace Font (TTF/OTF/WOFF)', 'channel': 'advance widths +/-1 unit (%d upm), 128 glyphs' % upm,
            'results': {k: (v if isinstance(v, tuple) and v[0] == 'error' else {'bits_ok': round(v[0], 3), 'bits_read': v[1]})
                        for k, v in res.items()},
            'visible_change': '1/%d em per marked glyph: below 0.02 px at 16 px; line breaks of long text can still shift' % upm}


# ------------------------------------------------------------------------------------------------ SVG
def svg_poc(font_path: Path):
    from fontTools.ttLib import TTFont
    from fontTools.pens.svgPathPen import SVGPathPen
    key = secrets.token_bytes(16)
    code = [secrets.randbelow(2) for _ in range(BITS)]
    f = TTFont(str(font_path))
    gs = f.getGlyphSet()
    cmap = f.getBestCmap()
    paths = []
    for ch in 'Ẩn đậm Shield VFE ăâêôơư':
        g = cmap.get(ord(ch))
        if not g:
            continue
        pen = SVGPathPen(gs)
        gs[g].draw(pen)
        paths.append(pen.getCommands())
    d = ' '.join(paths)
    nums = list(re.finditer(r'-?\d+(?:\.\d+)?', d))
    pos = keyed_order(key, range(len(nums)), BITS * 3)        # 3 coordinates per bit, majority vote

    def embed():
        vals = [float(m.group()) for m in nums]
        for i, bit in enumerate(code):
            for p in pos[3 * i:3 * i + 3]:
                vals[p] += 0.04 if bit else -0.04
        return vals

    base_vals = [float(m.group()) for m in nums]

    def decode(vals):
        out = []
        for i in range(BITS):
            votes = [vals[p] - base_vals[p] for p in pos[3 * i:3 * i + 3]]
            s = sum(1 if v > 0.001 else -1 if v < -0.001 else 0 for v in votes)
            out.append(None if s == 0 else int(s > 0))
        return out

    marked = embed()
    res = {'identity_3_decimals': bit_agreement(code, decode([round(v, 3) for v in marked])),
           'optimizer_precision_2': bit_agreement(code, decode([round(v, 2) for v in marked])),
           'optimizer_precision_1': bit_agreement(code, decode([round(v, 1) for v in marked])),
           'integer_coordinates': bit_agreement(code, decode([float(round(v)) for v in marked])),
           'rasterized_png': (0.0, 0)}
    return {'direction': 'Trace Design (SVG/vector)', 'channel': '+/-0.04 unit coordinate jitter, 3 coordinates per bit',
            'results': {k: {'bits_ok': round(v[0], 3), 'bits_read': v[1]} for k, v in res.items()},
            'note': 'raster export removes the vector channel entirely; scaled/reflowed artwork changes every coordinate'}


# ------------------------------------------------------------------------------------------------ DOCX
def docx_poc():
    import docx
    from docx.shared import Pt
    key = secrets.token_bytes(16)
    code = [secrets.randbelow(2) for _ in range(BITS)]
    d = docx.Document()
    paras = []
    for i in range(BITS * 2):
        paras.append(d.add_paragraph('Đoạn %d: văn bản mẫu để thử dấu trong tệp Word gốc, có dấu tiếng Việt.' % i))
    pos = keyed_order(key, range(len(paras)), BITS * 2)
    for i, bit in enumerate(code):
        for p in pos[2 * i:2 * i + 2]:                     # space-after 6.05 pt vs 5.95 pt (1/20 pt steps)
            paras[p].paragraph_format.space_after = Pt(6.05 if bit else 5.95)
    bio = io.BytesIO()
    d.save(bio)
    data = bio.getvalue()

    def decode(blob):
        dd = docx.Document(io.BytesIO(blob))
        ps = dd.paragraphs
        out = []
        for i in range(BITS):
            vals = []
            for p in pos[2 * i:2 * i + 2]:
                if p >= len(ps) or ps[p].paragraph_format.space_after is None:
                    continue
                vals.append(ps[p].paragraph_format.space_after.pt)
            if not vals:
                out.append(None)
                continue
            m = sum(vals) / len(vals)
            out.append(None if abs(m - 6.0) < 0.01 else int(m > 6.0))
        return out

    res = {'identity': bit_agreement(code, decode(data))}
    d2 = docx.Document(io.BytesIO(data))
    b2 = io.BytesIO()
    d2.save(b2)
    res['open_and_resave'] = bit_agreement(code, decode(b2.getvalue()))
    plain = docx.Document()
    for p in docx.Document(io.BytesIO(data)).paragraphs:   # copy all text into a new document
        plain.add_paragraph(p.text)
    b3 = io.BytesIO()
    plain.save(b3)
    res['copy_text_to_new_doc'] = bit_agreement(code, decode(b3.getvalue()))
    zin = zipfile.ZipFile(io.BytesIO(data))
    xml = zin.read('word/document.xml').decode('utf-8')
    xml2 = re.sub(r'<w:spacing [^>]*/>', '', xml)            # "clear formatting"
    b4 = io.BytesIO()
    with zipfile.ZipFile(b4, 'w', zipfile.ZIP_DEFLATED) as z:
        for it in zin.infolist():
            z.writestr(it, xml2 if it.filename == 'word/document.xml' else zin.read(it.filename))
    res['clear_paragraph_formatting'] = bit_agreement(code, decode(b4.getvalue()))
    return {'direction': 'Trace Office (DOCX native)', 'channel': 'paragraph space-after 5.95/6.05 pt, 2 paragraphs per bit',
            'results': {k: {'bits_ok': round(v[0], 3), 'bits_read': v[1]} for k, v in res.items()},
            'note': 'needs >= 128 paragraphs for one 64-bit code; PDF export of the DOCX was not measured (no office suite on the test machine); a 64-bit code is far below the Tardos length Trace PDF uses, so collusion resistance is not provided'}


def verdict(entry, realistic):
    r = entry['results']
    ident = next(iter(r.values()))
    ok_ident = isinstance(ident, dict) and ident['bits_ok'] >= 0.95
    ok_real = any(isinstance(r.get(k), dict) and r[k]['bits_ok'] >= 0.95 for k in realistic)
    entry['verdict'] = 'experimental (off by default)' if ok_ident and ok_real else 'unsupported'
    return entry


def main(argv):
    font = Path(argv[1]) if len(argv) > 1 else Path.home() / 'Documents' / 'VFE_shield_preview' / 'fonts' / 'be-vietnam-pro.ttf'
    out = [verdict(font_poc(font), ['woff2_roundtrip', 'renamed_metadata']),
           verdict(svg_poc(font), ['optimizer_precision_2']),
           verdict(docx_poc(), ['open_and_resave'])]
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
