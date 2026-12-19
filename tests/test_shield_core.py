"""Shield Core: keys, intake, text planning, fragmentation, font building, protect + FT fidelity gate, HTML."""
import io
import os
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fontTools.fontBuilder import FontBuilder            # noqa: E402
from fontTools.pens.ttGlyphPen import TTGlyphPen         # noqa: E402
from fontTools.ttLib import TTFont                       # noqa: E402

from shield import errors                                # noqa: E402
from shield.core import keys, intake, textplan, builder, html as shtml, fidelity  # noqa: E402
from shield.core.fragment import FragmentConfig, fragment  # noqa: E402
from shield.core.outlines import GlyphLibrary, to_path    # noqa: E402
from shield.core.protect import ProtectOptions, protect   # noqa: E402

# These suites also exercise the research mechanisms (fragment mode, decoy codes, homophones > 1), which are
# experimental since REMEDIATION-LOG S-01; tests of the production defaults unset this with monkeypatch.
os.environ.setdefault('SHIELD_EXPERIMENTAL', '1')
DATA = Path(os.environ.get('SHIELD_DATA', r'C:/Users/Admin/Documents/VFE_shield_data'))
LORA = DATA / 'fonts' / 'lora' / 'lora' / 'lora-regular.ttf'
needs_lora = pytest.mark.skipif(not LORA.exists(), reason='needs VFE_shield_data/fonts/lora')
VN = 'Tiếng Việt có dấu: ă â đ ê ô ơ ư, ạ ả ã á à; Đường phố Hà Nội — 12,5%.'


def _box(pen, x0, y0, x1, y1):
    pen.moveTo((x0, y0)); pen.lineTo((x0, y1)); pen.lineTo((x1, y1)); pen.lineTo((x1, y0)); pen.closePath()


def tiny_font(fs_type=0, extra=None) -> bytes:
    """A self-contained 1000-upem TTF with .notdef, space, a, b, o (boxes / ring)."""
    fb = FontBuilder(1000, isTTF=True)
    names = ['.notdef', 'space', 'a', 'b', 'o']
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({0x20: 'space', 0x61: 'a', 0x62: 'b', 0x6F: 'o'})
    glyphs = {}
    for n in names:
        pen = TTGlyphPen(None)
        if n == 'a':
            _box(pen, 50, 0, 450, 500)
        elif n == 'b':
            _box(pen, 50, 0, 150, 700); _box(pen, 150, 0, 450, 300)
        elif n == 'o':
            _box(pen, 50, 0, 450, 500)
            pen.moveTo((150, 100)); pen.lineTo((350, 100)); pen.lineTo((350, 400)); pen.lineTo((150, 400)); pen.closePath()
        elif n == '.notdef':
            _box(pen, 50, 0, 450, 700)
        glyphs[n] = pen.glyph()
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({n: (500 if n != 'space' else 250, 50 if n != 'space' else 0) for n in names})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'Tiny', 'styleName': 'Regular', 'licenseDescription':
                       'This Font Software is licensed under the SIL Open Font License, Version 1.1.'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200, fsType=fs_type)
    fb.setupPost()
    f = fb.font
    if extra:
        extra(f)
    out = io.BytesIO()
    f.save(out)
    return out.getvalue()


# ---------------------------------------------------------------- keys
def test_derive_and_drbg_deterministic():
    k = b'k' * 32
    assert keys.derive(k, 'a', 1) == keys.derive(k, 'a', 1)
    assert keys.derive(k, 'a', 1) != keys.derive(k, 'a', 2)
    assert keys.derive(k, 'ab', b'') != keys.derive(k, 'a', b'b')        # length-prefixed parts
    r1, r2 = keys.drbg(k, 'x'), keys.drbg(k, 'x')
    assert [r1.u64() for _ in range(5)] == [r2.u64() for _ in range(5)]
    r = keys.drbg(k, 'y')
    counts = [0] * 7
    for _ in range(7000):
        counts[r.below(7)] += 1
    assert min(counts) > 850 and max(counts) < 1150
    items = list(range(50))
    assert sorted(keys.drbg(k, 'z').shuffle(items[:])) == items


# ---------------------------------------------------------------- intake
def test_intake_accepts_tiny_and_rejects_garbage():
    src = intake.load_font(tiny_font())
    assert src.upm == 1000 and src.flavor == 'glyf' and src.licence.is_ofl
    for bad in (b'', b'not a font at all' * 10, tiny_font()[:200]):
        with pytest.raises(errors.InputRejected):
            intake.load_font(bad)
    with pytest.raises(errors.LimitExceeded):
        intake.load_font(tiny_font(), max_bytes=100)


def test_intake_licence_rules():
    with pytest.raises(errors.LicenceRefused):
        intake.load_font(tiny_font(fs_type=0x0002))            # restricted licence embedding
    with pytest.raises(errors.LicenceRefused):
        intake.load_font(tiny_font(fs_type=0x0100))            # no subsetting

    def non_ofl(f):
        f['name'].removeNames(nameID=13)
    with pytest.raises(errors.LicenceRefused):
        intake.load_font(tiny_font(extra=non_ofl))             # unknown licence needs acknowledgement
    assert intake.load_font(tiny_font(extra=non_ofl), licence_ack=True)


def test_intake_fuzz_only_structured_errors():
    """Mutated fonts either load or raise a ShieldError subclass - never anything else."""
    base = bytearray(tiny_font())
    rng = random.Random(1234)
    n_ok = 0
    for i in range(60):
        b = bytearray(base)
        for _ in range(rng.randint(1, 12)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        if i % 5 == 0:
            b = b[:rng.randrange(12, len(b))]
        try:
            intake.load_font(bytes(b), licence_ack=True)
            n_ok += 1
        except errors.ShieldError:
            pass
    assert n_ok < 60


# ---------------------------------------------------------------- text planning
@needs_lora
def test_textplan_nfc_and_units():
    data = LORA.read_bytes()
    sh = textplan.Shaper(data)
    decomposed = 'e\u0301 Vie\u0302\u0323t'
    p = sh.plan(textplan.normalise(decomposed))
    assert p.text == 'é Việt'
    kinds = [u.kind for u in p.units]
    assert kinds.count('space') == 1 and 'missing' not in kinds
    p2 = sh.plan('a\u200bb')
    assert [u.kind for u in p2.units] == ['ink', 'control', 'ink']


# ---------------------------------------------------------------- fragmentation
@needs_lora
def test_fragment_union_reproduces_glyph():
    import pathops
    src = intake.load_font(LORA.read_bytes())
    lib = GlyphLibrary(src.font)
    cmap = src.font.getBestCmap()
    order = src.font.getGlyphOrder()
    cuts = 0
    for ch in 'mnoườBĐ':
        ops = lib.ops(order.index(cmap[ord(ch)]))
        res = fragment(ops, src.upm, keys.drbg(b'K' * 32, 'f', ch), FragmentConfig())
        assert len(res.pieces) >= 2
        cuts += len(res.cuts)
        u = pathops.Path()
        for pc in res.pieces:
            u = pathops.op(u, to_path(pc.ops), pathops.PathOp.UNION, fix_winding=True)
        ref = to_path(ops)
        ref.simplify(fix_winding=True)
        xor = pathops.op(u, ref, pathops.PathOp.XOR, fix_winding=True)
        assert abs(xor.area) <= max(2.0, 2e-4 * abs(ref.area)), ch
    assert cuts >= 5
    a = fragment(lib.ops(order.index(cmap[ord('m')])), src.upm, keys.drbg(b'K' * 32, 'f'), FragmentConfig())
    b = fragment(lib.ops(order.index(cmap[ord('m')])), src.upm, keys.drbg(b'K' * 32, 'f'), FragmentConfig())
    assert [p.ops for p in a.pieces] == [p.ops for p in b.pieces]


# ---------------------------------------------------------------- protect / build
@pytest.fixture(scope='module')
def lora():
    if not LORA.exists():
        pytest.skip('needs Lora')
    return intake.load_font(LORA.read_bytes())


@needs_lora
@pytest.mark.parametrize('mode', ['remap', 'unit', 'fragment'])
def test_protect_metrics_and_no_plain_text(lora, mode):
    doc = protect(lora, [VN, 'Xin chào thế giới'], ProtectOptions(mode=mode), key=b'K' * 32)
    font = doc.font
    assert font['post'].formatType == 3.0
    assert font['hhea'].ascent == lora.font['hhea'].ascent
    assert font['OS/2'].usWinAscent == lora.font['OS/2'].usWinAscent
    assert font['OS/2'].fsType == lora.font['OS/2'].fsType
    note = ' '.join(str(n) for n in font['name'].names)
    assert 'VFE Shield' in note
    if 'glyf' in font:
        for gn in font.getGlyphOrder():
            g = font['glyf'][gn]
            if getattr(g, 'numberOfContours', 0):
                g.recalcBounds(font['glyf'])
                assert font['hmtx'][gn][1] == g.xMin, gn
    codes = doc.encode(homophone_rng=keys.drbg(b'K' * 32, 'h'))
    page = shtml.page(doc, codes)
    body = page.split('<body', 1)[1]
    for word in ('Tiếng', 'Việt', 'chào', 'giới'):
        assert word not in body
    if mode == 'remap':
        # since REMEDIATION-LOG F-005 remap serves punctuation and symbols as themselves (plus WJ/ZWSP break
        # controls); letters, marks and digits are always coded
        assert not any(c.isalnum() and ord(c) < 0xE000 for c in ''.join(codes))
    else:
        assert all(ord(c) >= 0xE000 or c in ' \u00a0' for c in ''.join(codes))


@needs_lora
def test_protect_missing_policy(lora):
    with pytest.raises(errors.MissingGlyphs) as ei:
        protect(lora, ['abc \u4e2d'], ProtectOptions(mode='unit'), key=b'K' * 32)
    assert '\u4e2d' in ei.value.details['missing']
    doc = protect(lora, ['abc \u4e2d'], ProtectOptions(mode='unit', missing='notdef'), key=b'K' * 32)
    assert doc.missing == ['\u4e2d']


@needs_lora
def test_remap_mirrors_latn_to_dflt(lora):
    doc = protect(lora, ['AVATAR fi fl'], ProtectOptions(mode='remap'), key=b'K' * 32)
    for tag in ('GSUB', 'GPOS'):
        if tag in doc.font:
            scripts = [s.ScriptTag for s in doc.font[tag].table.ScriptList.ScriptRecord]
            assert 'DFLT' in scripts


@needs_lora
@pytest.mark.parametrize('mode,profile', [('remap', 'strict'), ('unit', 'strict'), ('fragment', 'default')])
def test_ft_fidelity_gate(lora, mode, profile):
    doc = protect(lora, [VN], ProtectOptions(mode=mode), key=b'K' * 32)
    ref = lora.data if mode == 'remap' else builder.strip_hinting(lora.data)
    res = fidelity.gate_ft(ref, doc.font_bytes('sfnt'), doc.texts, doc.encode(), sizes=(14, 32), limits=profile)
    assert res.passed, res.failures


def test_seal_roundtrip_and_tamper():
    k = b's' * 32
    box = shtml.seal('Văn bản bí mật', k)
    assert shtml.unseal(box, k) == 'Văn bản bí mật'
    bad = dict(box)
    bad['c'] = bad['c'][:-2] + ('AA' if bad['c'][-2:] != 'AA' else 'BB')
    with pytest.raises(Exception):
        shtml.unseal(bad, k)


@needs_lora
def test_partial_protection_rewrite(lora):
    src = ('<html><head><title>t</title></head><body><p>Công khai</p>'
           '<p data-shield>Nội dung riêng tư</p><script>var x="Nội";</script></body></html>')
    tokens, texts = shtml.collect_protected_text(src)
    assert texts == ['Nội dung riêng tư']
    doc = protect(lora, texts, ProtectOptions(mode='unit'), key=b'K' * 32)
    out = shtml.rewrite(tokens, doc.encode(), doc)
    assert 'Công khai' in out and 'riêng tư' not in out.split('<script>')[0] and 'var x="Nội";' in out


@needs_lora
def test_decoy_code_space(lora):
    import unicodedata
    from shield.core.protect import DECOY_LETTERS
    assert len(DECOY_LETTERS) > 100
    assert all(not unicodedata.decomposition(chr(c)) for c in DECOY_LETTERS)
    doc = protect(lora, [VN], ProtectOptions(mode='unit', codes='decoy', homophones=1), key=b'K' * 32)
    codes = doc.encode()
    text = ''.join(codes)
    assert all(unicodedata.normalize('NFD', c) == c for c in text)          # normalisation-proof
    assert sum(ord(c) in set(DECOY_LETTERS) for c in text) > 0.5 * len(text.replace(' ', ''))
    for word in ('Tiếng', 'Việt'):
        assert word not in text
    ref = builder.strip_hinting(lora.data)
    res = fidelity.gate_ft(ref, doc.font_bytes('sfnt'), doc.texts, codes, sizes=(14, 32), limits='strict')
    assert res.passed, res.failures


@pytest.mark.slow
@needs_lora
def test_deferred_a11y_decrypts_in_chromium(lora):
    """WebCrypto needs a secure context: the page is served from 127.0.0.1 (as HTTPS would be in production)."""
    import base64
    import http.server
    import threading
    from shield.lab.browser import Browser
    key = b'a' * 32
    doc = protect(lora, [VN, 'Xin chào thế giới'], ProtectOptions(mode='unit'), key=b'K' * 32)
    page = shtml.page(doc, doc.encode(), a11y='deferred', a11y_key=key).encode('utf-8')

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:%d/' % srv.server_address[1]
    js = ("async (k) => { window.shieldKeyProvider = async (ref) => k;"
          " const out = []; for (const x of document.querySelectorAll('button[data-shield-ref]'))"
          " out.push(await window.shieldReveal(x)); return out; }")
    try:
        with Browser() as br:
            pg = br.page(width=900)
            pg.goto(url, wait_until='load')
            assert pg.evaluate(js, base64.b64encode(key).decode()) == doc.texts
            with pytest.raises(Exception):                  # wrong key: authentication fails, no text
                pg.evaluate(js, base64.b64encode(b'b' * 32).decode())
            pg.close()
    finally:
        srv.shutdown()


def test_protect_text_fuzz_only_structured_errors():
    import random
    from shield import errors as E
    src = intake.load_font(tiny_font())
    rnd = random.Random(7)
    pool = ['a', 'b', 'c', ' ', '́', '̣', '​', '‮', ' ', '\t', '\n', 'đ', 'ệ', '﻿',
            '\U0001F600', '\x00', '\x07', 'ა', '̀́', 'x' * 50]
    for trial in range(120):
        text = ''.join(rnd.choice(pool) for _ in range(rnd.randint(0, 40)))
        for mode in ('remap', 'unit', 'fragment'):
            try:
                doc = protect(src, [text], ProtectOptions(mode=mode, missing=rnd.choice(['error', 'notdef', 'keep'])),
                              key=b'F' * 32)
                doc.encode()
                doc.font_bytes('woff2')
            except E.ShieldError:
                pass
