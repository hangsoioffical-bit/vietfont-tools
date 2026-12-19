"""Shield Trace: codes and bounds, variants, registry, issuing, vector extraction, verification, PDF copies."""
import os
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# These suites also exercise the research mechanisms (fragment mode, decoy codes, homophones > 1), which are
# experimental since REMEDIATION-LOG S-01; tests of the production defaults unset this with monkeypatch.
os.environ.setdefault('SHIELD_EXPERIMENTAL', '1')

from shield.trace import codes, tracer                       # noqa: E402
from shield.trace.registry import IssuerKey, Registry         # noqa: E402
from shield.trace.variants import VariantSet, embolden        # noqa: E402

DATA = Path(os.environ.get('SHIELD_DATA', r'C:/Users/Admin/Documents/VFE_shield_data'))
LORA = DATA / 'fonts' / 'lora' / 'lora' / 'lora-regular.ttf'
needs_lora = pytest.mark.skipif(not LORA.exists(), reason='needs VFE_shield_data/fonts/lora')
TEXT = ['Hôm nay trời Hà Nội se lạnh, những hàng cây trên phố đã bắt đầu thay lá.',
        'Người dân phải dắt xe qua những đoạn đường trũng, trong khi lực lượng chức năng điều tiết giao thông.',
        'Trung tâm dự báo khí tượng cho biết đợt mưa này do ảnh hưởng của không khí lạnh kết hợp với gió đông.']


def test_payload_roundtrip_with_noise():
    k = b'I' * 32
    rng = np.random.default_rng(1)
    for payload in (0, 1, 0x0123456789ABCDEF, (1 << 64) - 1):
        bits = codes.payload_bits(k, 'doc', payload, 1500)
        flip = rng.random(1500) < 0.1
        llr = np.where((bits ^ flip) == 1, 1.0, -1.0) * 2.2
        got, _ = codes.payload_decode(k, 'doc', llr)
        assert got == payload
    got, _ = codes.payload_decode(k, 'doc', rng.normal(0, 1, 1500))
    assert got is None                                   # pure noise does not decode (CRC-32)


def test_bernstein_threshold_and_null_calibration():
    rng = np.random.default_rng(2)
    n = 1200
    p = codes.biases(b'K' * 32, 'd', n, 0.01)
    assert p.min() >= 0.01 - 1e-12 and p.max() <= 0.99 + 1e-12
    y = np.tanh(rng.normal(0, 2, n) / 2)                # arbitrary observation
    V, M = codes.null_parameters(y, p)
    thr = codes.threshold(V, M, 1e-3)
    assert abs(codes.bernstein_bound(thr, V, M) - 1e-3) < 1e-6
    X = (rng.random((20000, n)) < p).astype(np.int8)    # innocent codewords, independent of y
    S = codes.scores(y, X, p)
    assert np.mean(S >= thr) <= 2e-3                     # empirical rate below the bound (with slack)


def test_embolden_direction():
    sq = [('moveTo', ((0, 0),)), ('lineTo', ((0, 100),)), ('lineTo', ((100, 100),)), ('lineTo', ((100, 0),)),
          ('closePath', ())]                             # clockwise (TrueType outer)
    from shield.core.outlines import to_path
    a0 = abs(to_path(sq).area)
    assert abs(to_path(embolden(sq, 2)).area) > a0 > abs(to_path(embolden(sq, -2)).area)
    vs = VariantSet('weight', 0.002)
    assert vs.offset(0, 1000) == -2 and vs.offset(1, 1000) == 2


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    if not LORA.exists():
        pytest.skip('needs Lora')
    from shield.core.intake import load_font
    d = tmp_path_factory.mktemp('trace')
    key = IssuerKey.load_or_create(d / 'issuer.json')
    reg = Registry(d / 'reg.sqlite')
    src = load_font(LORA.read_bytes())
    return key, reg, src


@needs_lora
@pytest.mark.parametrize('core_mode,code_mode', [('unit', 'tardos'), ('fragment', 'tardos'), ('unit', 'payload')])
def test_issue_extract_verify(env, core_mode, code_mode):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 3, tracer.TraceParams(core_mode=core_mode, code_mode=code_mode))
    cps = [tracer.issue_copy(reg, key, td, 'r%d' % i) for i in range(8)]
    leak = cps[5]
    llr, info = tracer.extract_vector(leak['html'], td)
    assert info['positions_matched'] == td.n
    assert np.all(np.isfinite(llr)) and np.array_equal((llr > 0).astype(np.int8), leak['bits'])
    rep = tracer.verify(reg, key, td, llr, manifest=tracer.read_manifest(leak['html']))
    if code_mode == 'payload':       # identification only, never an accusation (REMEDIATION-LOG F-004)
        assert rep['decision'] == tracer.PAYLOAD_DECISION and rep['accused'] == []
        assert rep['indicated'][0]['copy_index'] == leak['copy_index']
    else:
        assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == leak['copy_index']
    assert rep['manifest']['valid'] and rep['manifest']['copy_index'] == leak['copy_index']
    assert 'identifies a registered copy, not a person' in tracer.report_text(rep)


@needs_lora
def test_null_observations_are_not_accused(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 3, tracer.TraceParams(core_mode='unit'))
    for i in range(8):
        tracer.issue_copy(reg, key, td, 'r%d' % i)
    rng = np.random.default_rng(3)
    for trial in range(20):
        rep = tracer.verify(reg, key, td, rng.normal(0, 3, td.n))
        assert rep['decision'] == 'insufficient evidence'
    rep = tracer.verify(reg, key, td, np.full(td.n, np.nan))
    assert rep['decision'] == 'insufficient evidence'
    # a copy of ANOTHER document (same text) is not attributed to this one
    td2 = tracer.register_document(reg, key, src, TEXT * 3, tracer.TraceParams(core_mode='unit'))
    other = tracer.issue_copy(reg, key, td2, 'x')
    llr, _ = tracer.extract_vector(other['html'], td)
    assert tracer.verify(reg, key, td, llr)['decision'] == 'insufficient evidence'


@needs_lora
def test_tampered_manifest_is_invalid(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    c = tracer.issue_copy(reg, key, td, 'r')
    m = tracer.read_manifest(c['html'])
    m['copy_tag'] = '0' * 24
    assert not tracer.check_manifest(reg, key, m)['valid']


@needs_lora
def test_swapped_manifest_is_flagged(env):
    """Manifest of copy A pasted onto copy B: the marks still identify B and the report flags the mismatch."""
    import re
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    a, b = tracer.issue_copy(reg, key, td, 'a'), tracer.issue_copy(reg, key, td, 'b')
    meta_a = re.search(r'<meta name="shield-trace" content="[^"]+">', a['html']).group(0)
    forged = re.sub(r'<meta name="shield-trace" content="[^"]+">', lambda _: meta_a, b['html'])
    llr, _ = tracer.extract_vector(forged, td)
    rep = tracer.verify(reg, key, td, llr, manifest=tracer.read_manifest(forged))
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == b['copy_index']
    assert rep['manifest']['valid'] and rep['manifest']['copy_index'] == a['copy_index']
    assert rep['manifest']['agrees_with_marks'] is False
    assert 'WARNING' in tracer.report_text(rep)


@needs_lora
def test_pdf_copy_vector_and_no_text(env):
    import pymupdf
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy_pdf(reg, key, td, 'p%d' % i) for i in range(5)]
    leak = cps[2]
    d = pymupdf.open(stream=leak['pdf'], filetype='pdf')
    text = ''.join(p.get_text() for p in d)
    for w in ('Hôm', 'trời', 'Người', 'đường'):
        assert w not in text
    resaved = d.tobytes(garbage=4, deflate=True, clean=True)
    llr, info = tracer.extract_vector_pdf(resaved, td)
    rep = tracer.verify(reg, key, td, llr)
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == leak['copy_index']


@pytest.mark.slow
@needs_lora
def test_raster_screenshot_decoding(env):
    from shield.lab.browser import Browser
    from shield.trace import raster
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 6, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy(reg, key, td, 's%d' % i) for i in range(6)]
    with Browser() as br:
        shot, _ = br.render(cps[4]['html'], width=td.params.width_px + 32, scale=1.25)
        llr, info = raster.extract_raster(shot, td, br)
    rep = tracer.verify(reg, key, td, llr, channel='raster')
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == cps[4]['copy_index']


@needs_lora
def test_layout_only_build_mode(env, monkeypatch):
    from shield import buildmode
    from shield.trace import layout
    key, reg, src = env
    monkeypatch.setenv('SHIELD_BUILD_MODE', 'no-variants')
    with pytest.raises(buildmode.BuildModeRestriction):
        tracer.register_document(reg, key, src, TEXT * 6, tracer.TraceParams(core_mode='unit'))
    td = tracer.register_document(reg, key, src, TEXT * 6,
                                  tracer.TraceParams(core_mode='unit', family='none', layout_pt=0.25,
                                                     code_mode='balanced'))
    assert not td.glyph_marks and len(layout.slots(td)) > 20
    cps = [tracer.issue_copy_pdf(reg, key, td, 'l%d' % i) for i in range(5)]
    leak = cps[3]
    lay, info = layout.extract_vector_pdf(leak['pdf'], td)
    assert np.array_equal((lay > 0).astype(np.int8), leak['layout_bits'])
    rep = tracer.verify(reg, key, td, None, layout_llr=lay)
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == leak['copy_index']
    # equalised spacing (informed attacker) -> no layout evidence, no accusation
    rng = np.random.default_rng(5)
    rep = tracer.verify(reg, key, td, None, layout_llr=rng.normal(0, 1, len(lay)))
    assert rep['decision'] == 'insufficient evidence'


def test_build_mode_checks(monkeypatch):
    from shield import buildmode
    from shield.core.protect import ProtectOptions
    buildmode.check_protect(ProtectOptions(mode='fragment'), 'standard')
    with pytest.raises(buildmode.BuildModeRestriction):
        buildmode.check_protect(ProtectOptions(mode='unit', homophones=2), 'no-variants')
    buildmode.check_protect(ProtectOptions(mode='unit', homophones=1), 'no-variants')
    with pytest.raises(buildmode.BuildModeRestriction):
        buildmode.check_protect(ProtectOptions(mode='unit', homophones=1, variants=VariantSet()), 'no-variants')
    with pytest.raises(buildmode.BuildModeRestriction):
        buildmode.check_protect(ProtectOptions(mode='unit', homophones=1), 'strict')
    buildmode.check_protect(ProtectOptions(mode='remap', homophones=1), 'strict')
    monkeypatch.setenv('SHIELD_BUILD_MODE', 'bogus')
    with pytest.raises(buildmode.BuildModeRestriction):
        buildmode.current()


@needs_lora
def test_cli_protect_register_issue_detect_roundtrip(tmp_path):
    """The public interface end to end: protect (gate on), register, issue 3 checked PDF copies (the production
    Trace output: yshift marks pass the PDF check; HTML copies are refused by the release check, see
    test_trace_cli_issue_needs_the_original_font), detect + verify one."""
    from shield import cli
    txt = tmp_path / 'doc.txt'
    txt.write_text('\n\n'.join(TEXT * 2), encoding='utf-8')
    page = tmp_path / 'page.html'
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(page), '--mode', 'unit']) == 0
    html = page.read_text(encoding='utf-8')
    for w in ('trời', 'Người', 'đường'):
        assert w not in html
    reg, key = tmp_path / 'r.sqlite', tmp_path / 'issuer.json'
    import contextlib
    import io
    import json as _json
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert cli.main(['register', '--registry', str(reg), '--key', str(key), '--font', str(LORA),
                         '--input', str(txt), '--family', 'yshift']) == 0
    doc_id = _json.loads(buf.getvalue().strip().splitlines()[-1])['doc_id']
    for i in range(3):
        assert cli.main(['issue', '--registry', str(reg), '--key', str(key), '--doc', doc_id,
                         '--label', 'r%d' % i, '--out', str(tmp_path / ('c%d.pdf' % i)), '--font', str(LORA)]) == 0
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert cli.main(['detect', '--registry', str(reg), '--key', str(key), '--doc', doc_id,
                         '--input', str(tmp_path / 'c1.pdf'), '--out', str(tmp_path / 'ev.json'), '--verify',
                         '--report', str(tmp_path / 'rep.txt')]) == 0
    rep = _json.loads((tmp_path / 'rep.json').read_text(encoding='utf-8'))
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == 1
    # an unrelated font file is refused with exit code 2, not a traceback
    bad = tmp_path / 'bad.ttf'
    bad.write_bytes(b'\x00\x01\x00\x00' + b'\x00' * 200)
    assert cli.main(['protect', '--font', str(bad), '--input', str(txt), '--out', str(tmp_path / 'x.html')]) == 2


@needs_lora
def test_adaptive_router_passes_or_fails_closed(env):
    from shield import adaptive
    from shield.errors import FidelityFailure
    _, _, src = env
    plan = adaptive.choose(src, TEXT, key=b'A' * 32, with_profile=False)
    assert plan.strategy in ('fragment-3', 'fragment-2', 'unit', 'remap')
    assert plan.attempts[-1]['passed'] and all(not a['passed'] for a in plan.attempts[:-1])
    for t, c in zip(plan.document.texts, plan.document.encode()):
        assert t not in c
    # an unsatisfiable profile: every attempt fails -> FidelityFailure with the attempts, no document
    with pytest.raises(FidelityFailure) as ei:
        adaptive.choose(src, TEXT, key=b'A' * 32, with_profile=False, profile={'blur_max': -1.0},
                        candidates=['unit'])
    assert len(ei.value.details['attempts']) == 1 and not ei.value.details['attempts'][0]['passed']
