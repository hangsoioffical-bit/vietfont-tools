"""Shield multilingual support (2026-12-13): bidi, RTL documents in unit mode, CJK breaks and punctuation, keyed
glyph order and variants. Self-contained: a synthetic font with Latin, Hebrew and CJK boxes."""
import io
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fontTools.fontBuilder import FontBuilder            # noqa: E402
from fontTools.pens.ttGlyphPen import TTGlyphPen         # noqa: E402
from fontTools.ttLib import TTFont                       # noqa: E402

from shield import errors                                # noqa: E402
from shield.core import bidi, builder, fidelity, intake, keys, linebreak  # noqa: E402
from shield.core.pdf import write_pdf                    # noqa: E402
from shield.core.protect import ProtectOptions, protect   # noqa: E402
from shield.trace.variants import VariantSet             # noqa: E402

os.environ.setdefault('SHIELD_EXPERIMENTAL', '1')

# character -> (advance, boxes); every glyph a different shape
_GLYPHS = {
    'a': (500, [(50, 0, 450, 500)]),
    'b': (500, [(50, 0, 150, 700), (150, 0, 450, 300)]),
    'o': (500, [(50, 0, 450, 120), (50, 380, 450, 500), (50, 120, 150, 380), (350, 120, 450, 380)]),
    '1': (500, [(200, 0, 300, 700)]),
    '2': (500, [(50, 0, 450, 100), (50, 300, 450, 400), (350, 400, 450, 700)]),
    ',': (250, [(80, -100, 170, 100)]),
    '.': (250, [(80, 0, 170, 100)]),
    'א': (600, [(50, 0, 550, 80), (250, 80, 350, 600)]),            # alef
    'ב': (600, [(50, 0, 550, 80), (450, 80, 550, 600)]),            # bet
    'ג': (500, [(300, 0, 400, 600), (50, 0, 200, 80)]),             # gimel
    'ד': (600, [(50, 520, 550, 600), (450, 0, 550, 520)]),          # dalet
    '一': (1000, [(50, 350, 950, 450)]),                             # one
    '二': (1000, [(150, 600, 850, 700), (50, 100, 950, 200)]),       # two
    '三': (1000, [(150, 650, 850, 730), (200, 380, 800, 460), (50, 80, 950, 160)]),  # three
    '人': (1000, [(450, 300, 550, 850), (150, 50, 450, 300), (550, 50, 850, 300)]),  # person
    '、': (1000, [(100, 0, 250, 150)]),                              # ideographic comma
}


def _box(pen, x0, y0, x1, y1):
    pen.moveTo((x0, y0)); pen.lineTo((x0, y1)); pen.lineTo((x1, y1)); pen.lineTo((x1, y0)); pen.closePath()


def ml_font() -> bytes:
    names = ['.notdef', 'space'] + ['g%04x' % ord(c) for c in _GLYPHS]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(names)
    cmap = {0x20: 'space'}
    cmap.update({ord(c): 'g%04x' % ord(c) for c in _GLYPHS})
    fb.setupCharacterMap(cmap)
    glyphs, metrics = {}, {}
    for n in names:
        pen = TTGlyphPen(None)
        if n == '.notdef':
            _box(pen, 50, 0, 450, 700)
            metrics[n] = (500, 50)
        elif n == 'space':
            metrics[n] = (250, 0)
        else:
            adv, boxes = _GLYPHS[chr(int(n[1:], 16))]
            for b in boxes:
                _box(pen, *b)
            metrics[n] = (adv, min(b[0] for b in boxes))
        glyphs[n] = pen.glyph()
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=900, descent=-200)
    fb.setupNameTable({'familyName': 'Multi', 'styleName': 'Regular', 'version': 'Version 7.123',
                       'designer': 'Some Designer', 'manufacturer': 'Some Foundry',
                       'licenseDescription': 'This Font Software is licensed under the SIL Open Font License, '
                                             'Version 1.1.'})
    fb.setupOS2(sTypoAscender=900, sTypoDescender=-200, usWinAscent=900, usWinDescent=200, fsType=0)
    fb.setupPost()
    out = io.BytesIO()
    fb.font.save(out)
    return out.getvalue()


@pytest.fixture(scope='module')
def src():
    return intake.load_font(ml_font(), licence_ack=True)


HE = 'אבג דאב 12 ab גד'
RLI, RLO, LRI, LRO, PDF_, PDI = '⁧', '‮', '⁦', '‭', '‬', '⁩'


# ---------------------------------------------------------------- bidi
def test_bidi_levels_runs_and_visual_order():
    assert bidi.has_rtl(HE) and not bidi.has_rtl('ab 12')
    assert bidi.base_level(HE) == 1 and bidi.base_level('ab א') == 0
    lev = bidi.levels(HE)
    assert lev[0] == 1                                   # Hebrew at the paragraph level
    i12, iab = HE.index('12'), HE.index('ab')
    assert lev[i12] == 2 and lev[iab] == 2               # numbers and Latin inside RTL: level 2
    runs = bidi.runs(HE, lev)
    assert runs[0][:3] == (0, runs[0][1], 1) and runs[0][3] == 'Hebr'
    assert any(r[3] == 'Latn' and r[2] == 2 for r in runs)
    # L2: a level-1 sequence is shown reversed, a level-2 one inside it keeps its order
    assert bidi.visual([1, 1, 2, 2, 1]) == [4, 2, 3, 1, 0]
    assert bidi.visual([0, 0, 0]) == [0, 1, 2]


def test_bidi_wrap_nests_isolates():
    assert bidi.wrap([('x', 1), ('y', 2), ('z', 1)], 1) == (RLI + RLO + 'x' + LRI + LRO + 'y' + PDF_ + PDI + 'z'
                                                            + PDF_ + PDI)


# ---------------------------------------------------------------- line breaking / remap coding
def test_remap_codes_script_bound_punctuation():
    # U+3001 has Script_Extensions (Hani Hira Kana ...): Chromium starts a run of its own for it between private
    # codes, so remap codes it like a letter; ASCII punctuation is still served as itself
    assert linebreak.remap_coded('a、,. 一') == [True, True, False, False, False, True]


def test_cjk_break_rules():
    assert linebreak.cjk_break_between('一', '二')
    assert not linebreak.cjk_break_between('一', '、')       # no break before closing punctuation
    assert linebreak.is_script_risk('letters of script Hani without spaces')


# ---------------------------------------------------------------- RTL documents
def test_rtl_switches_remap_to_unit(src):
    doc = protect(src, [HE], ProtectOptions(mode='remap'), key=keys.new_key())
    assert doc.options.mode == 'unit'
    assert 'Hebr' in str(doc.stats['mode_switched'])
    assert 'Hebr' in doc.stats['scripts']
    with pytest.raises(errors.InputRejected):
        protect(src, [HE], ProtectOptions(mode='remap', auto_unit=False), key=keys.new_key())


def test_rtl_codes_carry_isolates_and_pass_ft_gate(src):
    doc = protect(src, [HE, 'ab ba'], ProtectOptions(mode='unit'), key=keys.new_key())
    rtl, ltr = doc.encode()
    assert rtl.startswith(RLI + RLO) and rtl.endswith(PDF_ + PDI)
    assert LRI + LRO in rtl                              # the level-2 run (digits, Latin) is nested
    assert not set(ltr) & bidi.CONTROLS                  # plain LTR text gets no controls
    assert doc.bases[0] == 1 and doc.bases[1] == 0
    g = fidelity.release_check(doc, doc.encode(), chromium_widths=())
    assert g.passed, g.failures


def test_rtl_pdf_matches_reference(src):
    doc = protect(src, [HE * 3, 'ab ' * 10], ProtectOptions(mode='unit'), key=keys.new_key())
    res = write_pdf(doc)
    g = fidelity.pdf_check(doc, res, reference=builder.strip_hinting(src.data))
    assert g.passed, g.failures


# ---------------------------------------------------------------- hardening: names, glyph order, variants
def _served(doc):
    return TTFont(io.BytesIO(fidelity.served_sfnt(doc.font_bytes('woff2'))))


def test_remap_drops_source_names_and_shuffles_glyphs(src):
    text = ['ab oba 12, ba.']
    k1, k2 = keys.new_key(), keys.new_key()
    f1 = _served(protect(src, text, ProtectOptions(mode='remap'), key=k1))
    f2 = _served(protect(src, text, ProtectOptions(mode='remap'), key=k2))
    ids = {r.nameID for r in f1['name'].names}
    assert not ids & {8, 9}                              # manufacturer, designer
    strings = str([r.toUnicode() for r in f1['name'].names])
    assert 'Some Designer' not in strings and 'Some Foundry' not in strings
    assert '7.123' not in strings                        # the source version (a generic one is served)
    assert f1.getGlyphOrder()[0] == '.notdef'
    # glyph ids are a keyed shuffle: the same letter has another id in another document (2 keys collide rarely)
    o1 = [f1['cmap'].getBestCmap()[c] for c in sorted(f1['cmap'].getBestCmap()) if c < 0x80]
    o2 = [f2['cmap'].getBestCmap()[c] for c in sorted(f2['cmap'].getBestCmap()) if c < 0x80]
    g1 = [f1.getGlyphID(n) for n in o1]
    g2 = [f2.getGlyphID(n) for n in o2]
    assert g1 != g2 or f1.getGlyphOrder() != f2.getGlyphOrder()


def test_keyed_variants():
    pub, k = VariantSet(), VariantSet(secret=b'k' * 32)
    assert pub.offset(0, 1000, 3) == -pub.offset(1, 1000, 3)
    assert k.describe()['keyed'] and not pub.describe()['keyed']
    for sid in range(20):
        # the two variants stay 2 x amplitude apart, around a keyed base: neither is the public outline
        assert abs(abs(k.offset(1, 1000, sid) - k.offset(0, 1000, sid)) - 12.0) < 1e-9
    assert len({round(k.offset(0, 1000, s), 6) for s in range(20)}) > 10


# ---------------------------------------------------------------- CJK (needs Chromium: breaks are measured)
def test_cjk_breaks_are_measured_and_encoded(src):
    text = '一二三人、' * 6 + '一二'
    doc = protect(src, [text], ProtectOptions(mode='remap'), key=keys.new_key())
    assert doc.options.mode == 'remap'
    assert doc.stats.get('measured_breaks', 0) > 0
    codes = doc.encode()[0]
    assert linebreak.ZWSP in codes
    assert '、' not in codes                         # coded (script-bound punctuation)
    g = fidelity.release_check(doc, doc.encode())
    assert g.passed, g.failures
