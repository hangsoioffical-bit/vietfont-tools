"""Regression tests for findings fixed by Agent C (remediation). Each test names its REMEDIATION-LOG entry."""
import difflib
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shield import errors                                  # noqa: E402
from shield.core import fidelity, html as shtml            # noqa: E402
from shield.trace import align, codes, tracer              # noqa: E402
from shield.trace.registry import IssuerKey, Registry      # noqa: E402

# These suites also exercise the research mechanisms (fragment mode, decoy codes, homophones > 1), which are
# experimental since REMEDIATION-LOG S-01; tests of the production defaults unset this with monkeypatch.
os.environ.setdefault('SHIELD_EXPERIMENTAL', '1')
DATA = Path(os.environ.get('SHIELD_DATA', r'C:/Users/Admin/Documents/VFE_shield_data'))
LORA = DATA / 'fonts' / 'lora' / 'lora' / 'lora-regular.ttf'
needs_lora = pytest.mark.skipif(not LORA.exists(), reason='needs VFE_shield_data/fonts/lora')
TEXT = ['Hôm nay trời Hà Nội se lạnh, những hàng cây trên phố đã bắt đầu thay lá.',
        'Người dân phải dắt xe qua những đoạn đường trũng, trong khi lực lượng chức năng điều tiết giao thông.',
        'Trung tâm dự báo khí tượng cho biết đợt mưa này do ảnh hưởng của không khí lạnh kết hợp với gió đông.']


@pytest.fixture(scope='module')
def env(tmp_path_factory):
    if not LORA.exists():
        pytest.skip('needs Lora')
    from shield.core.intake import load_font
    d = tmp_path_factory.mktemp('remed')
    return IssuerKey.load_or_create(d / 'issuer.json'), Registry(d / 'reg.sqlite'), load_font(LORA.read_bytes())


# ------------------------------------------------------------------ C-01 payload mode: XOR coalition framing
def test_c01_payload_xor_of_three_codewords_is_not_a_valid_codeword():
    """With CRC-32 framing the XOR of three copies' payload codewords was the valid codeword of copy a^b^c
    (the whole framing is affine over GF(2)). With the keyed MAC it must not decode to any payload."""
    key, doc, n = b'P' * 32, 'doc-c01', 1600
    issuer16, doc24 = 0x1234, 0xABCDEF

    def payload(i):
        return (issuer16 << 48) | (doc24 << 24) | i
    for a, b, c in ((1, 2, 4), (3, 5, 6), (0, 9, 10)):
        x = codes.payload_bits(key, doc, payload(a), n) ^ codes.payload_bits(key, doc, payload(b), n) \
            ^ codes.payload_bits(key, doc, payload(c), n)
        llr = np.where(x == 1, 12.0, -12.0)
        got, _ = codes.payload_decode(key, doc, llr)
        assert got is None, (a, b, c, got)
    # a single honest copy still decodes exactly
    bits = codes.payload_bits(key, doc, payload(7), n)
    assert codes.payload_decode(key, doc, np.where(bits == 1, 12.0, -12.0))[0] == payload(7)
    # and the affine weakness of the old CRC framing is real (documents why the MAC is needed)
    f = [codes.frame(payload(i)) for i in (1, 2, 4)]
    assert [x ^ y ^ z for x, y, z in zip(*f)] == codes.frame(payload(1 ^ 2 ^ 4))


@needs_lora
def test_c01_payload_coalition_cannot_frame_innocent_copy(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit', code_mode='payload'))
    cps = [tracer.issue_copy(reg, key, td, 'r%d' % i) for i in range(8)]
    x = cps[1]['bits'] ^ cps[2]['bits'] ^ cps[4]['bits']          # per position: the glyph seen an odd number of times
    rep = tracer.verify(reg, key, td, np.where(x == 1, tracer.LLR_VECTOR, -tracer.LLR_VECTOR))
    assert rep['decision'] == 'insufficient evidence' and not rep['accused']
    rep = tracer.verify(reg, key, td, tracer.extract_vector(cps[6]['html'], td)[0])
    assert rep['decision'] == tracer.PAYLOAD_DECISION and rep['indicated'][0]['copy_index'] == 6
    assert rep['accused'] == []                                    # payload mode never accuses (F-004)


# ------------------------------------------------------------------ C-02 fidelity gate checks every size
def test_c02_gate_fails_if_any_size_fails_any_criterion():
    ok = fidelity.DiffStats(max=40, mean=1.0, n16=0, n32=0, n64=0, ssim=0.99, blur_max=20.0, pixels=10000)
    hi_mean_low_blur = fidelity.DiffStats(max=40, mean=6.0, n16=0, n32=0, n64=0, ssim=0.9, blur_max=10.0, pixels=10000)
    hi_blur = fidelity.DiffStats(max=40, mean=1.0, n16=0, n32=0, n64=0, ssim=0.99, blur_max=30.0, pixels=10000)
    per = {14: hi_mean_low_blur.to_dict(), 32: hi_blur.to_dict()}
    fails = fidelity.check_sizes(per, 'default')
    assert len(fails) == 1 and fails[0].startswith('mean difference') and 'failing sizes: 14' in fails[0]
    assert fidelity.check_sizes({14: ok.to_dict(), 32: hi_blur.to_dict()}, 'default') == []
    res = fidelity.GateResult('ft', True, {'per_size': per, 'worst': hi_blur.to_dict(), 'layout_ok': True})
    assert not fidelity.passes(res, 'default')            # the max-blur size alone (32 px) would pass
    assert fidelity.check_sizes(per, 'default', ['line advance differs by 3 font units'])[-1].startswith('line advance')


# ------------------------------------------------------------------ C-03 alignment cost
def _check_blocks(a, b, blocks):
    la = lb = tot = 0
    for i, j, s in blocks:
        assert i >= la and j >= lb and a[i:i + s] == b[j:j + s]
        la, lb, tot = i + s, j + s, tot + s
    return tot


def test_c03_alignment_matches_difflib_on_small_inputs():
    rng = np.random.default_rng(11)
    w = 1 / np.arange(1, 121) ** 1.1
    w /= w.sum()
    for n in (50, 700, 2500):
        b = rng.choice(120, size=n, p=w).tolist()
        for a in (list(b), b[n // 4:n // 2], b[:n // 3] + b[n // 2:], [x if rng.random() > 0.02 else 999 for x in b]):
            ref = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
            assert _check_blocks(a, b, align.matching_blocks(a, b)) == ref


def test_c03_alignment_is_fast_on_book_length_documents():
    rng = np.random.default_rng(12)
    w = 1 / np.arange(1, 251) ** 1.1
    w /= w.sum()
    b = rng.choice(250, size=60000, p=w).tolist()
    t = time.perf_counter()
    for a, expect in ((list(b), 60000), (b[20000:30000], 10000), (b[:20000] + b[30000:], 50000)):
        assert _check_blocks(a, b, align.matching_blocks(a, b)) == expect
    noisy = [x if rng.random() > 0.01 else 999 for x in b]
    assert _check_blocks(noisy, b, align.matching_blocks(noisy, b)) > 0.95 * len(b)
    assert time.perf_counter() - t < 60          # difflib needed > 270 s for one 56,000-position alignment
    rep = (b[:700]) * 40                         # very repetitive document: no unique anchors at all
    assert _check_blocks(rep, rep, align.matching_blocks(rep, rep)) == len(rep)


# ------------------------------------------------------------------ C-04 partial protection keeps raw-text elements
def test_c04_rewrite_keeps_script_style_and_cdata_verbatim():
    src = ('<html><head><style>p>b{color:red}</style></head><body><p data-shield>A &amp; b</p>'
           '<svg><text><![CDATA[x<y]]></text></svg><script>if (1 < 2 && 3 > 2) { x = "&amp;"; }</script>'
           '<p>t &lt;x&gt;</p></body></html>')
    tokens, texts = shtml.collect_protected_text(src)
    assert texts == ['A & b']

    class Doc:
        doc_id, family, texts = 'abcdef0123456789', 'F', ['A & b']

        class options:
            mode = 'unit'

        @staticmethod
        def font_bytes(fmt='woff2'):
            return b'x'
    out = shtml.rewrite(tokens, ['XX'], Doc())
    assert '<script>if (1 < 2 && 3 > 2) { x = "&amp;"; }</script>' in out
    assert '<style>p>b{color:red}</style>' in out
    assert '<![CDATA[x<y]]>' in out and 't &lt;x&gt;' in out and 'A &amp; b' not in out
    with pytest.raises(errors.ShieldError):
        shtml.rewrite(tokens, ['XX'], Doc(), a11y='deferred', a11y_key=None)


# ------------------------------------------------------------------ C-05 manifest of another document
@needs_lora
def test_c05_manifest_from_another_document_is_flagged(env):
    import re
    key, reg, src = env
    td1 = tracer.register_document(reg, key, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    td2 = tracer.register_document(reg, key, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    a = tracer.issue_copy(reg, key, td1, 'a0')                      # copy index 0 of document 1
    b = tracer.issue_copy(reg, key, td2, 'b0')                      # copy index 0 of document 2
    meta_a = re.search(r'<meta name="shield-trace" content="[^"]+">', a['html']).group(0)
    forged = re.sub(r'<meta name="shield-trace" content="[^"]+">', lambda _: meta_a, b['html'])
    rep = tracer.verify(reg, key, td2, tracer.extract_vector(forged, td2)[0], manifest=tracer.read_manifest(forged))
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == 0
    assert rep['manifest']['valid'] and rep['manifest']['other_document'] is True
    assert rep['manifest']['agrees_with_marks'] is False      # same index 0, but another document's copy 0
    assert 'another document' in tracer.report_text(rep)


# ------------------------------------------------------------------ C-07 verify validates its evidence
@needs_lora
def test_c07_verify_rejects_malformed_evidence(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    tracer.issue_copy(reg, key, td, 'v0')
    for bad in (np.zeros(td.n + 3), np.zeros(td.n - 1)):
        with pytest.raises(errors.TraceError):
            tracer.verify(reg, key, td, bad)
    with pytest.raises(errors.TraceError):                 # this document has no layout channel
        tracer.verify(reg, key, td, None, layout_llr=np.zeros(5))
    for alpha in (0.0, 1.0, -1e-3):
        with pytest.raises(errors.TraceError):
            tracer.verify(reg, key, td, np.zeros(td.n), alpha=alpha)


# ------------------------------------------------------------------ O-03 optional time budget for protect()
@needs_lora
def test_o03_protect_time_budget(env):
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    with pytest.raises(errors.LimitExceeded):
        protect(src, TEXT, ProtectOptions(mode='fragment', max_seconds=0.0), key=b'T' * 32)
    doc = protect(src, TEXT[:1], ProtectOptions(mode='unit', max_seconds=600.0), key=b'T' * 32)
    assert doc.encode()


# ------------------------------------------------------------------ O-04 concurrent issuers on one registry
def test_o04_concurrent_add_copy_is_serialised(tmp_path):
    import threading

    from shield.trace.registry import Registry
    db = tmp_path / 'reg.sqlite'
    Registry(db).close()
    got, errs, lock = [], [], threading.Lock()

    def worker():
        r = Registry(db)
        try:
            for _ in range(15):
                try:
                    idx = r.add_copy('doc', 'w')
                    with lock:
                        got.append(idx)
                except Exception as exc:  # noqa: BLE001 - recorded and asserted below
                    with lock:
                        errs.append(repr(exc))
        finally:
            r.close()

    ts = [threading.Thread(target=worker) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert errs == []
    assert sorted(got) == list(range(90))


# ------------------------------------------------------------------ F-002 single-copy normalisation
@needs_lora
def test_f002_normalised_or_randomised_copy_is_flagged_altered_never_accused(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy(reg, key, td, 'n%d' % i) for i in range(6)]
    L = tracer.LLR_VECTOR
    genuine = tracer.verify(reg, key, td, tracer.extract_vector(cps[2]['html'], td)[0])
    assert genuine['decision'] == 'copy identified' and genuine['accused'][0]['copy_index'] == cps[2]['copy_index']
    assert not any(i.get('marks_altered') for i in genuine['integrity'])
    rng = np.random.default_rng(3)
    for name, bits in (('normalised', np.zeros(td.n, np.int8)), ('randomised', rng.integers(0, 2, td.n))):
        rep = tracer.verify(reg, key, td, np.where(bits == 1, L, -L))
        assert rep['decision'] == 'insufficient evidence' and not rep['accused'], name
        assert rep['integrity'][0]['marks_altered'] is True, name
        assert 'INTEGRITY' in tracer.report_text(rep)


@needs_lora
def test_f002_integrity_never_flags_unaltered_excerpts(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy(reg, key, td, 'e%d' % i) for i in range(4)]
    llr = tracer.extract_vector(cps[1]['html'], td)[0]
    for k in (20, 60, 150, 400, td.n):
        part = llr.copy()
        part[k:] = np.nan
        rep = tracer.verify(reg, key, td, part)
        assert not any(i.get('marks_altered') for i in rep.get('integrity', [])), k
        assert all(a['copy_index'] == cps[1]['copy_index'] for a in rep.get('accused', [])), k


@needs_lora
def test_f002_intact_layout_channel_is_not_drowned_by_a_normalised_glyph_channel(env):
    from shield.trace import layout
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4,
                                  tracer.TraceParams(core_mode='unit', layout_pt=0.25))
    cps = [tracer.issue_copy_pdf(reg, key, td, 'p%d' % i) for i in range(4)]
    lay, _ = layout.extract_vector_pdf(cps[3]['pdf'], td)
    normalised_glyphs = np.full(td.n, -tracer.LLR_VECTOR)
    rep = tracer.verify(reg, key, td, normalised_glyphs, layout_llr=lay)
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == cps[3]['copy_index']
    assert [t['test'] for t in rep['evidence']['tests']] == ['glyph', 'layout', 'pooled']
    glyph = [i for i in rep['integrity'] if i['channel'] == 'glyph'][0]
    assert glyph['marks_altered'] is True
    # both channels intact: still exactly one copy
    g, _ = tracer.extract_vector_pdf(cps[0]['pdf'], td)
    lay0, _ = layout.extract_vector_pdf(cps[0]['pdf'], td)
    rep = tracer.verify(reg, key, td, g, layout_llr=lay0)
    assert [a['copy_index'] for a in rep['accused']] == [cps[0]['copy_index']]


# ------------------------------------------------------------------ F-003 registry rollback / second instance
def _restore(src_file, dst_file):
    import shutil
    shutil.copyfile(src_file, dst_file)


@needs_lora
@pytest.mark.parametrize('code_mode', ['tardos', 'payload'])
def test_f003_registry_restore_never_accuses_the_new_recipient(tmp_path, code_mode):
    from shield.core.intake import load_font
    key = IssuerKey.load_or_create(tmp_path / 'k.json')
    db, backup = tmp_path / 'reg.sqlite', tmp_path / 'backup.sqlite'
    reg = Registry(db)
    td = tracer.register_document(reg, key, load_font(LORA.read_bytes()), TEXT * 4,
                                  tracer.TraceParams(core_mode='unit', code_mode=code_mode))
    for i in range(3):
        tracer.issue_copy(reg, key, td, 'early%d' % i)
    reg.close()
    _restore(db, backup)                                     # backup taken here
    reg = Registry(db)
    alice = tracer.issue_copy(reg, key, td, 'alice')
    reg.close()
    _restore(backup, db)                                     # registry restored: alice's record is gone
    reg = Registry(db)
    td = tracer.TracedDocument(reg.document(td.doc_id))
    bob = tracer.issue_copy(reg, key, td, 'bob')
    assert bob['copy_index'] == alice['copy_index']          # the index is handed out again ...
    assert (bob['bits'] != alice['bits']).any()              # ... but not the codeword
    rep = tracer.verify(reg, key, td, tracer.extract_vector(alice['html'], td)[0],
                        manifest=tracer.read_manifest(alice['html']))
    assert rep['decision'] == 'insufficient evidence' and not rep['accused']
    assert rep['manifest']['valid'] and rep['manifest'].get('copy_unknown') is True
    if code_mode == 'payload':
        assert rep['payload']['registry_mismatch'] is True and rep['indicated'] == []
    else:
        assert rep['integrity'][0]['marks_altered'] is True
    rep = tracer.verify(reg, key, td, tracer.extract_vector(bob['html'], td)[0])
    assert [a['label'] for a in (rep['accused'] or rep.get('indicated', []))] == ['bob']
    reg.close()


def test_f003_legacy_rows_keep_their_codewords(tmp_path):
    import sqlite3
    db = tmp_path / 'old.sqlite'
    con = sqlite3.connect(db)
    con.executescript('CREATE TABLE copies (doc_id TEXT NOT NULL, copy_index INTEGER NOT NULL, label TEXT NOT NULL, '
                      'created TEXT NOT NULL, PRIMARY KEY (doc_id, copy_index));')
    con.execute("INSERT INTO copies VALUES ('d', 0, 'old', '2026-12-10T00:00:00')")
    con.commit()
    con.close()
    reg = Registry(db)                                       # migrates: adds the nonce column
    assert reg.copy_records('d') == [(0, 'old', b'')]
    idx, nonce = reg.new_copy('d', 'new')
    assert idx == 1 and len(nonce) == 16 and reg.copy_nonce('d', 1) == nonce
    p = codes.biases(b'K' * 32, 'd', 500)
    assert (codes.codeword(b'K' * 32, 'd', 0, p) == codes.codeword(b'K' * 32, 'd', 0, p, b'')).all()
    assert (codes.codeword(b'K' * 32, 'd', 1, p, nonce) != codes.codeword(b'K' * 32, 'd', 1, p)).any()
    reg.close()


# ------------------------------------------------------------------ F-004 payload: XOR coalition, stated bound
@needs_lora
def test_f004_payload_identification_states_its_bound_and_assumption(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit', code_mode='payload'))
    cps = [tracer.issue_copy(reg, key, td, 'q%d' % i) for i in range(8)]
    for a, b, c in ((0, 3, 4), (1, 6, 7), (2, 5, 6)):        # t07's triples: XOR of the three variant choices
        x = cps[a]['bits'] ^ cps[b]['bits'] ^ cps[c]['bits']
        rep = tracer.verify(reg, key, td, np.where(x == 1, tracer.LLR_VECTOR, -tracer.LLR_VECTOR))
        assert not rep['accused'], (a, b, c)
    rep = tracer.verify(reg, key, td, tracer.extract_vector(cps[5]['html'], td)[0])
    assert rep['accused'] == [] and rep['decision'] == tracer.PAYLOAD_DECISION
    ind = rep['indicated'][0]
    assert ind['copy_index'] == cps[5]['copy_index'] and ind['forgery_probability_per_decode'] == 2.0 ** -32
    assert 'no collusion resistance' in ind['assumption'] and 'NOT an accusation' in tracer.report_text(rep)


# ------------------------------------------------------------------ F-006 document ids collide (clock-derived)
def test_f006_doc_ids_are_random_and_never_repeat():
    ids = {tracer.new_doc_id() for _ in range(2000)}
    assert len(ids) == 2000 and all(len(i) == 2 * tracer.DOC_ID_BYTES for i in ids)


@needs_lora
@pytest.mark.parametrize('code_mode', ['tardos', 'payload'])
def test_f006_forced_doc_id_collision_across_registries_never_accuses(tmp_path, monkeypatch, code_mode):
    """Worst case of F-006: two registries hold the same doc_id (forced here; ~2^-128 with random ids).
    A copy issued by registry A and verified on registry B must not identify B's recipient of that index."""
    from shield.core.intake import load_font
    monkeypatch.setattr(tracer, 'new_doc_id', lambda: 'c0111de0c0111de0c0111de0c0111de0')
    key = IssuerKey.load_or_create(tmp_path / 'k.json')
    src = load_font(LORA.read_bytes())
    params = tracer.TraceParams(core_mode='unit', code_mode=code_mode)
    reg_a, reg_b = Registry(tmp_path / 'a.sqlite'), Registry(tmp_path / 'b.sqlite')
    ta = tracer.register_document(reg_a, key, src, TEXT * 4, params)
    tb = tracer.register_document(reg_b, key, src, TEXT * 4, params)
    assert ta.doc_id == tb.doc_id
    alice = tracer.issue_copy(reg_a, key, ta, 'alice@a')
    bob = tracer.issue_copy(reg_b, key, tb, 'bob@b')
    for i in range(4):
        tracer.issue_copy(reg_b, key, tb, 'other%d@b' % i)
    assert alice['copy_index'] == bob['copy_index'] and (alice['bits'] != bob['bits']).any()
    rep = tracer.verify(reg_b, key, tb, tracer.extract_vector(alice['html'], tb)[0],
                        manifest=tracer.read_manifest(alice['html']))
    assert rep['decision'] == 'insufficient evidence' and not rep['accused'] and not rep.get('indicated')
    assert rep['manifest'].get('copy_unknown') is True
    rep = tracer.verify(reg_a, key, ta, tracer.extract_vector(alice['html'], ta)[0])
    assert [a['label'] for a in (rep['accused'] or rep.get('indicated', []))] == ['alice@a']


@needs_lora
def test_f006_duplicate_doc_id_in_one_registry_is_a_structured_error_before_any_work(tmp_path, monkeypatch):
    from shield.core.intake import load_font
    monkeypatch.setattr(tracer, 'new_doc_id', lambda: 'd0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0')
    key = IssuerKey.load_or_create(tmp_path / 'k.json')
    src = load_font(LORA.read_bytes())
    reg = Registry(tmp_path / 'r.sqlite')
    tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    calls = []
    monkeypatch.setattr(tracer, 'protect', lambda *a, **k: calls.append(1))
    with pytest.raises(errors.RegistryConflict):
        tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    assert calls == []                                        # rejected before the build
    with pytest.raises(errors.RegistryConflict):              # a race past the pre-check is still structured
        reg.add_document('d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0d0', key.issuer_id, 'tardos', 1, {}, {}, b'', {})
    assert len(reg.documents()) == 1
    reg.close()


# ------------------------------------------------------------------ F-008 verify parameters and issuer key
@needs_lora
def test_f008_alpha_outside_the_documented_range_is_refused(env):
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit'))
    c = tracer.issue_copy(reg, key, td, 'a0')
    llr = tracer.extract_vector(c['html'], td)[0]
    for alpha in (0.5, 1, 5, 20, float('nan'), float('inf'), -1, 0, '1e-6', None, True, tracer.ALPHA_MAX * 1.01):
        with pytest.raises(errors.InvalidParameter):
            tracer.verify(reg, key, td, llr, alpha=alpha)
    for alpha in (1e-6, tracer.ALPHA_MAX):
        assert tracer.verify(reg, key, td, llr, alpha=alpha)['accused'][0]['copy_index'] == c['copy_index']


@needs_lora
def test_f008_a_key_of_another_issuer_is_refused_never_a_quiet_miss(env, tmp_path):
    import json
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    c = tracer.issue_copy(reg, key, td, 'a0')
    llr = tracer.extract_vector(c['html'], td)[0]
    other = IssuerKey.load_or_create(tmp_path / 'other.json')
    p = tmp_path / 'same_id.json'                       # same issuer id, different master key
    p.write_text(json.dumps({'issuer_id': key.issuer_id, 'master': 'ab' * 32}), encoding='utf-8')
    for k in (other, IssuerKey.load(p)):
        with pytest.raises(errors.KeyMismatch):
            tracer.verify(reg, k, td, llr)
        with pytest.raises(errors.KeyMismatch):
            tracer.issue_copy(reg, k, td, 'x')
    with pytest.raises(errors.KeyMismatch):
        tracer.register_document(reg, IssuerKey.load(p), src, TEXT, tracer.TraceParams(core_mode='unit'))


def test_f008_loading_a_key_never_creates_one(tmp_path):
    missing = tmp_path / 'issuer.kye'
    with pytest.raises(errors.KeyNotFound):
        IssuerKey.load(missing)
    assert not missing.exists()
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json', encoding='utf-8')
    with pytest.raises(errors.KeyNotFound):
        IssuerKey.load(bad)


@needs_lora
def test_f008_cli_verify_refuses_bad_alpha_wrong_key_and_malformed_evidence(env, tmp_path):
    import json
    from shield import cli
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    c = tracer.issue_copy(reg, key, td, 'a0')
    llr = tracer.extract_vector(c['html'], td)[0]
    kf, rf = tmp_path / 'k.json', reg.path
    kf.write_text(json.dumps({'issuer_id': key.issuer_id, 'master': key.master.hex()}), encoding='utf-8')
    ev = tmp_path / 'ev.json'
    ev.write_text(json.dumps({'doc_id': td.doc_id, 'channel': 'vector', 'llr': [float(v) for v in llr]}), encoding='utf-8')
    base = ['verify', '--registry', str(rf), '--evidence', str(ev)]
    assert cli.main(base + ['--key', str(kf)]) == 0
    for alpha in ('20', '1', '0.5', 'nan', 'inf', '0', '-1'):
        assert cli.main(base + ['--key', str(kf), '--alpha', alpha]) == 2
    typo = tmp_path / 'k.jsno'
    assert cli.main(base + ['--key', str(typo)]) == 2 and not typo.exists()
    assert cli.main(base + ['--key', str(IssuerKey.load_or_create(tmp_path / 'o.json') and tmp_path / 'o.json')]) == 2
    for bad in ({'doc_id': td.doc_id, 'llr': ['x'] * td.n}, {'doc_id': td.doc_id}, {'llr': []},
                {'doc_id': td.doc_id, 'llr': [0.0] * (td.n + 1)}, ['not', 'a', 'dict']):
        ev.write_text(json.dumps(bad), encoding='utf-8')
        assert cli.main(base + ['--key', str(kf)]) == 2        # structured refusal, never a traceback
    ev.write_text('{broken', encoding='utf-8')
    assert cli.main(base + ['--key', str(kf)]) == 2


@needs_lora
def test_f008_manifest_of_another_document_does_not_apply_even_on_null_evidence(env):
    key, reg, src = env
    td1 = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    td2 = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    a = tracer.issue_copy(reg, key, td1, 'a0')
    tracer.issue_copy(reg, key, td2, 'b0')
    rep = tracer.verify(reg, key, td2, np.full(td2.n, np.nan), manifest=tracer.read_manifest(a['html']))
    assert rep['decision'] == 'insufficient evidence'
    m = rep['manifest']
    assert m['valid'] and m['applies'] is False and m['other_document'] is True and m['agrees_with_marks'] is False
    assert 'another document' in tracer.report_text(rep)
    assert tracer.check_manifest(reg, key, {'garbage': 1}, doc_id=td2.doc_id)['applies'] is False


# ------------------------------------------------------------------ S-01 production defaults, experimental opt-in
@needs_lora
def test_s01_production_defaults_and_experimental_opt_in(env, monkeypatch, tmp_path):
    from shield import adaptive, buildmode, cli
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    monkeypatch.delenv('SHIELD_EXPERIMENTAL', raising=False)
    o = ProtectOptions()
    assert (o.mode, o.homophones, o.codes, o.experimental) == ('remap', 1, 'pua', False)
    for bad in (ProtectOptions(mode='fragment'), ProtectOptions(codes='decoy'), ProtectOptions(homophones=2)):
        with pytest.raises(buildmode.ExperimentalFeature):
            protect(src, TEXT[:1], bad, key=b'k' * 32)
    protect(src, TEXT[:1], ProtectOptions(mode='fragment', experimental=True), key=b'k' * 32)
    assert adaptive.choose(src, TEXT[:1], key=b'k' * 32, with_profile=False).strategy == 'remap'
    with pytest.raises(buildmode.ExperimentalFeature):
        adaptive.choose(src, TEXT[:1], key=b'k' * 32, candidates=['fragment-3'], with_profile=False)
    txt = tmp_path / 'd.txt'
    txt.write_text(TEXT[0], encoding='utf-8')
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'f.html'),
                     '--mode', 'fragment']) != 0 and not (tmp_path / 'f.html').exists()
    monkeypatch.delenv('SHIELD_EXPERIMENTAL', raising=False)


# ------------------------------------------------------------------ A3 the returned artifact is the gated artifact
@needs_lora
def test_a3_adaptive_returns_exactly_the_build_it_gated(env):
    import hashlib
    from shield import adaptive
    _key, _reg, src = env
    for kw in ({}, {'experimental': True, 'candidates': ['fragment-3', 'fragment-2', 'unit', 'remap'],
                    'objective': 'size'}):
        plan = adaptive.choose(src, TEXT, key=b'A' * 32, with_profile=False, **kw)
        att = [a for a in plan.attempts if a['strategy'] == plan.strategy][0]
        assert att['passed'] and plan.gate.passed
        assert att['font_sha256'] == hashlib.sha256(plan.document.font_bytes('woff2')).hexdigest()
        assert plan.gate.stats['codes_sha256'] == hashlib.sha256('\n'.join(plan.codes).encode()).hexdigest()


@needs_lora
def test_a3_font_bytes_are_deterministic_and_carry_no_build_time(env):
    from fontTools.ttLib import TTFont
    from shield.core.protect import ProtectOptions, protect
    import io
    _key, _reg, src = env
    for mode in ('remap', 'unit'):
        a = protect(src, TEXT, ProtectOptions(mode=mode), key=b'D' * 32, doc_id='d' * 16)
        time.sleep(1.1)
        b = protect(src, TEXT, ProtectOptions(mode=mode), key=b'D' * 32, doc_id='d' * 16)
        for fmt in ('sfnt', 'woff2'):
            assert a.font_bytes(fmt) == b.font_bytes(fmt) and a.font_bytes(fmt) is a.font_bytes(fmt)
        head = TTFont(io.BytesIO(a.font_bytes('sfnt')))['head']
        assert head.modified in (src.font['head'].modified, src.font['head'].created)


@needs_lora
def test_a3_cli_gates_the_embedded_font_and_reports_ungated_outputs(env, tmp_path, capsys):
    import base64, hashlib, json, re
    from shield import cli
    key, reg, src = env
    txt = tmp_path / 'd.txt'
    txt.write_text('\n\n'.join(TEXT), encoding='utf-8')
    page = tmp_path / 'p.html'
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(page)]) == 0
    out = capsys.readouterr()
    info = json.loads(out.out.strip().splitlines()[-1])
    assert info['mode'] == 'remap' and info['gate']['status'] == 'passed'
    embedded = base64.b64decode(re.search(r'font/woff2;base64,([A-Za-z0-9+/=]+)', page.read_text(encoding='utf-8')).group(1))
    assert info['gate']['font_sha256'] == hashlib.sha256(embedded).hexdigest()
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(page), '--no-gate']) == 0
    out = capsys.readouterr()
    assert 'NOT GATED' in out.err and json.loads(out.out.strip().splitlines()[-1])['gate']['status'].startswith('NOT GATED')
    td = tracer.register_document(reg, key, src, TEXT, tracer.TraceParams(core_mode='unit'))
    assert tracer.issue_copy(reg, key, td, 'g')['gate'].startswith('NOT GATED')


# ------------------------------------------------------------------ F-005 browser line breaking
F005 = ['(Chương-một)[mục:hai]{ba};bốn!năm?sáu…bảy«tám» ' * 6,
        'Hà-Nội/Sài-Gòn/Đà-Nẵng—Huế–Cần-Thơ/Hải-Phòng ' * 6,
        'Theo báo cáo năm 2025–2026 (xem https://moet.gov.vn/van-ban/thong-tu-hop-nhat-so-12-2025), khoảng cách '
        'thành thị/nông thôn vẫn còn; hợp tác công-tư (PPP) trong hạ tầng số—đặc biệt là 5G—được kỳ vọng.']


def test_f005_remap_codes_letters_and_digits_and_serves_punctuation_as_itself():
    from shield.core import linebreak
    t = 'Hà-Nội/Sài-Gòn COVID-19, 1/2 (5G) “trích” 12-2025 a—b'
    m = linebreak.remap_coded(t)
    assert [c for c, k in zip(t, m) if k] == [c for c in t if c.isalnum()]   # letters and digits coded, rest served
    for text in F005:
        assert linebreak.risks(text, linebreak.remap_coded(text)) == []
    assert linebreak.risks('中文', linebreak.remap_coded('中文'))          # other break rules: flagged
    # measured Chromium rule (probe_blink_pairs.py): marks between a served character and the next code
    assert linebreak.boundary_mark('s', '/', 'm') == linebreak.WJ            # https://moet: no break after '/'
    assert linebreak.boundary_mark('o', '-', 'b') == ''                      # van-ban: same break both ways
    assert linebreak.boundary_mark('ộ', '-', '5') == linebreak.WJ
    assert linebreak.boundary_mark(' ', '-', 'm') == linebreak.ZWSP
    assert linebreak.boundary_mark(' ', '–', '5') == linebreak.ZWSP
    assert linebreak.boundary_mark('a', '!', 'ộ') == ''                 # ICU path: identical


@needs_lora
def test_f005_remap_page_serves_punctuation_and_unit_fails_closed(env):
    from shield.core import fidelity
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    doc = protect(src, F005, ProtectOptions(mode='remap'), key=b'L' * 32)
    codes = doc.encode()
    assert '-' in codes[1] and '/' in codes[1] and '(' in codes[0] and 'Nội' not in codes[1]
    assert fidelity.release_check(doc, codes).passed
    # unit mode codes punctuation too: since 2026-12-13 the original's break opportunities are measured in
    # Chromium and encoded (ZERO WIDTH SPACE / WORD JOINER), so it passes; without the measurement it fails closed
    u = protect(src, F005, ProtectOptions(mode='unit'), key=b'L' * 32)
    assert u.stats.get('measured_breaks') is not None
    assert fidelity.release_check(u, u.encode()).passed
    u = protect(src, F005, ProtectOptions(mode='unit', measure_breaks='off'), key=b'L' * 32)
    g = fidelity.release_check(u, u.encode())
    assert not g.passed and any('line breaking' in f for f in g.failures)
    plain = protect(src, TEXT, ProtectOptions(mode='unit'), key=b'L' * 32)
    assert plain.line_break_risks() == []            # ordinary prose without such punctuation still passes


def _chromium_ok():
    try:
        from shield.lab.browser import Browser
        with Browser():
            return True
    except Exception:
        return False


@needs_lora
@pytest.mark.skipif(not _chromium_ok(), reason='needs Chromium (playwright)')
def test_f005_chromium_release_check_sees_line_breaking(env, monkeypatch):
    from shield.core import fidelity, linebreak, protect as protect_mod
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    doc = protect(src, F005[:2], ProtectOptions(mode='remap'), key=b'C' * 32)
    g = fidelity.release_check(doc, doc.encode(), chromium_widths=(320,))
    assert g.passed, g.failures
    # the coding before F-005 (every character coded) reflows the page; the Chromium check must see it
    monkeypatch.setattr(protect_mod.linebreak, 'remap_coded', lambda t: [not c.isspace() for c in t])
    old = protect(src, F005[:2], ProtectOptions(mode='remap'), key=b'C' * 32)
    monkeypatch.setattr(old, 'line_break_risks', lambda: [])        # isolate the Chromium part of the check
    g = fidelity.release_check(old, old.encode(), chromium_widths=(320,))
    assert not g.passed and any(f.startswith('chromium 320 px') for f in g.failures)


# ------------------------------------------------------------------ F-009 / F-007 implausible metrics, budgets
def _upem16(lie=False):
    import io
    from fontTools.ttLib import TTFont
    f = TTFont(str(LORA))
    if 'fvar' in f:
        from fontTools.varLib import instancer
        f = instancer.instantiateVariableFont(f, {a.axisTag: a.defaultValue for a in f['fvar'].axes})
    old = f['head'].unitsPerEm
    f['head'].unitsPerEm = 16
    if lie:                                   # declared metrics scaled down, outlines left huge
        k = 16 / old
        h = f['head']
        h.xMin, h.yMin, h.xMax, h.yMax = (int(v * k) for v in (h.xMin, h.yMin, h.xMax, h.yMax))
        f['hhea'].ascent, f['hhea'].descent = int(f['hhea'].ascent * k), int(f['hhea'].descent * k)
        o = f['OS/2']
        o.usWinAscent, o.usWinDescent = int(o.usWinAscent * k), int(o.usWinDescent * k)
        o.sTypoAscender, o.sTypoDescender = int(o.sTypoAscender * k), int(o.sTypoDescender * k)
        f['hmtx'].metrics = {g: (int(a * k), int(l * k)) for g, (a, l) in f['hmtx'].metrics.items()}
        f['hhea'].advanceWidthMax = max(a for a, _l in f['hmtx'].metrics.values())
        f.recalcBBoxes = False                # keep the lie: fontTools would recompute the head bounding box
    buf = io.BytesIO()
    f.save(buf)
    return buf.getvalue()


@needs_lora
def test_f009_implausible_metrics_are_refused_before_any_heavy_work():
    from shield.core.intake import load_font
    from shield.core.protect import protect
    t = time.perf_counter()
    with pytest.raises(errors.InputRejected, match='implausible metrics'):
        load_font(_upem16())
    src = load_font(_upem16(lie=True))                    # declared metrics plausible, outlines ~100 em
    with pytest.raises(errors.UnsupportedFont, match='implausible metrics'):
        protect(src, TEXT[:1], key=b'k' * 32)
    assert time.perf_counter() - t < 30


@needs_lora
def test_f009_gate_renderer_refuses_huge_glyphs_fast():
    from shield.core import fidelity
    r = fidelity.FTRenderer(_upem16())
    t = time.perf_counter()
    gl, _w = r.layout('Hôm nay')
    with pytest.raises(errors.FidelityFailure, match='larger than'):
        r.render(gl, 32, 400, 80)
    assert time.perf_counter() - t < 5


def test_f007_composite_check_matches_font_safety_and_rejects_cycles(tmp_path):
    import io
    import font_safety
    from fontTools.ttLib import TTFont
    from shield.core.intake import check_composites
    fonts = sorted((DATA / 'fonts').rglob('*.ttf'))[:12]
    for fp in fonts:
        f = TTFont(str(fp))
        check_composites(f)
        font_safety.check_glyf_composites(f)
    if fonts:                                           # a two-glyph composite cycle
        f = TTFont(str(fonts[0]))
        glyf = f['glyf']
        order = f.getGlyphOrder()
        comp = [n for n in order if glyf[n].isComposite()]
        if comp:
            a = comp[0]
            b = glyf[a].components[0].glyphName
            from fontTools.ttLib.tables._g_l_y_f import GlyphComponent
            c = GlyphComponent()
            c.glyphName, c.x, c.y, c.flags = a, 0, 0, 0
            glyf[b].numberOfContours, glyf[b].components = -1, [c]
            buf = io.BytesIO()
            f.save(buf)
            with pytest.raises(errors.InputRejected):
                check_composites(TTFont(io.BytesIO(buf.getvalue())))


@needs_lora
def test_f007_protect_time_budget_covers_the_whole_build(env):
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    with pytest.raises(errors.LimitExceeded):
        protect(src, TEXT * 20, ProtectOptions(max_seconds=1e-9), key=b'k' * 32)


@needs_lora
def test_f007_cli_watchdog_fails_closed(tmp_path):
    import subprocess
    txt = tmp_path / 'd.txt'
    txt.write_text('\n\n'.join(TEXT * 30), encoding='utf-8')
    cp = subprocess.run([sys.executable, '-m', 'shield', 'protect', '--font', str(LORA), '--input', str(txt),
                         '--out', str(tmp_path / 'p.html'), '--max-seconds', '0.5'], cwd=str(ROOT),
                        capture_output=True, text=True, timeout=300)
    assert cp.returncode == 2 and 'time budget' in cp.stderr and not (tmp_path / 'p.html').exists()


# ------------------------------------------------------------------ red-team report Low items
@needs_lora
def test_low_missing_keep_is_reported_as_clear_text(env, tmp_path, capsys):
    import json
    from shield import cli
    txt = tmp_path / 'd.txt'
    txt.write_text('Hôm nay 中文 se lạnh', encoding='utf-8')
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'p.html'),
                     '--missing', 'keep']) == 0
    out = capsys.readouterr()
    assert 'CLEAR TEXT' in out.err and json.loads(out.out.strip().splitlines()[-1])['unprotected_chars'] == 2


def test_low_control_characters_never_reach_aria_label():
    from shield.core import html as shtml
    s = shtml.span('x', 'c', 'label', real='a\x00b\x1b[31mc\x7f"<')
    assert '\x00' not in s and '\x1b' not in s and '\x7f' not in s and 'ab[31mc&quot;&lt;' in s


def test_low_paragraph_rule_blank_line_separates_single_newline_joins(tmp_path):
    from shield import cli
    from shield.core.textplan import normalise
    p = tmp_path / 't.txt'
    p.write_text('một\nhai\r\n\r\nba\n\n\n bốn ', encoding='utf-8')
    paras = cli._paragraphs(p)
    assert [normalise(x) for x in paras] == ['một hai', 'ba', 'bốn']


# ------------------------------------------------------------------ operational null tests (red-team report)
@needs_lora
@pytest.mark.parametrize('code_mode', ['tardos', 'balanced', 'payload'])
def test_operational_null_xor_coalition_never_accuses_an_innocent(env, code_mode):
    """Benchmark nulls draw fresh independent codewords; this one forges evidence from issued copies (the
    F-004 attack on every code type): any accused or indicated copy must belong to the coalition."""
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 4, tracer.TraceParams(core_mode='unit', code_mode=code_mode))
    cps = [tracer.issue_copy(reg, key, td, '%s%d' % (code_mode, i)) for i in range(12)]
    for trio in ((0, 1, 2), (3, 7, 11), (2, 5, 9), (4, 6, 8)):
        x = cps[trio[0]]['bits'] ^ cps[trio[1]]['bits'] ^ cps[trio[2]]['bits']
        rep = tracer.verify(reg, key, td, np.where(x > 0, 4.0, -4.0))
        named = {a['copy_index'] for a in rep['accused']} | {a['copy_index'] for a in rep.get('indicated', [])}
        assert named <= {cps[i]['copy_index'] for i in trio}, (code_mode, trio, rep['decision'])


@needs_lora
def test_a3_cli_release_gate_auto_uses_chromium_for_every_mode(tmp_path, capsys):
    """The CLI default checks every HTML artifact in Chromium - line breaking and pixels - remap included
    (REMEDIATION-LOG A3/F-005/R-001); --release-gate ft is an explicit opt-out recorded in the JSON."""
    import json
    from shield import cli
    txt = tmp_path / 'd.txt'
    txt.write_text('Hôm nay trời Hà Nội se lạnh những hàng cây trên phố đã bắt đầu thay lá', encoding='utf-8')
    rc = cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'u.html'),
                   '--mode', 'unit'])
    err = capsys.readouterr().err
    assert rc in (0, 3) and 'Chromium 720/320 px' in err
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'r.html')]) == 0
    out = capsys.readouterr()
    assert 'Chromium line breaking 0/320/480/720 px' in out.err
    assert json.loads(out.out.strip().splitlines()[-1])['gate']['release_gate'] == 'chromium'
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'f.html'),
                     '--release-gate', 'ft']) == 0
    out = capsys.readouterr()
    assert 'explicit opt-out' in out.err
    assert json.loads(out.out.strip().splitlines()[-1])['gate']['release_gate'].startswith('ft-only (explicit opt-out)')


@needs_lora
def test_adaptive_profile_is_computed_when_requested_and_off_by_default(env):
    """font_profiler needs a path or file object; adaptive used to hand it bytes and recorded only a TypeError
    (reported by the external Sans AI benchmark). The profile is analysis-only and costs a full composite
    decode, so it is opt-in."""
    from shield import adaptive
    _key, _reg, src = env
    assert 'error' not in adaptive._profile(src) and adaptive._profile(src)['stem']
    plan = adaptive.choose(src, ['Hôm nay trời se lạnh'], key=b'p' * 32)
    assert plan.profile is None
    plan = adaptive.choose(src, ['Hôm nay trời se lạnh'], key=b'p' * 32, with_profile=True)
    assert plan.profile and 'error' not in plan.profile


SANSAI_01 = DATA / 'sans_ai_real_benchmark' / 'inputs' / '01_english_prose.txt'
ROBOTO = DATA / 'fonts' / 'roboto' / 'roboto' / 'roboto-regular.ttf'


@pytest.mark.skipif(not (SANSAI_01.exists() and ROBOTO.exists()), reason='external Sans AI benchmark input not present')
def test_f005_external_sansai_sample_01_breaks_like_the_original_in_chromium():
    """Extra F-005 case from the external benchmark against real Sans AI: English prose with em dashes between
    letters ("standards—even", "hurdle—or"). The old coding broke the line differently in Chromium at 720 px
    (Roboto: blur 181.5); since F-005 remap serves the dashes as themselves."""
    from shield.core import fidelity
    from shield.core.intake import load_font
    from shield.core.protect import ProtectOptions, protect
    paras = [p.strip() for p in SANSAI_01.read_text(encoding='utf-8').split('\n\n') if p.strip()]
    doc = protect(load_font(ROBOTO.read_bytes()), paras, ProtectOptions(mode='remap'), key=b'S' * 32)
    g = fidelity.release_check(doc, doc.encode(), chromium_widths=fidelity.RELEASE_WIDTHS)
    assert g.passed, g.failures
    assert g.stats['line_break_risks'] == 0
    assert all(st['boxes_equal'] and st['worst']['blur_max'] == 0 for st in g.stats['chromium'].values())


def test_cli_missing_or_directory_input_is_refused_not_an_internal_error(tmp_path):
    """a09 retest: a missing or directory --input ended as internal_error (exit 1); now refused (exit 2)."""
    import subprocess
    from shield import cli
    from shield.errors import InputRejected
    with pytest.raises(InputRejected, match='no such file'):
        cli._input_file(tmp_path / 'nope.html')
    with pytest.raises(InputRejected, match='not a regular file'):
        cli._input_file(tmp_path)
    f = tmp_path / 'a.txt'
    f.write_text('x', encoding='utf-8')
    assert cli._input_file(f) == f
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    cp = subprocess.run([sys.executable, '-m', 'shield', 'protect', '--font', str(tmp_path / 'missing.ttf'),
                         '--input', str(f), '--out', str(tmp_path / 'o.html')], cwd=str(ROOT), capture_output=True,
                        text=True, encoding='utf-8', env=env, timeout=120)
    assert cp.returncode == 2 and 'no such file' in cp.stderr and 'Traceback' not in cp.stderr


# ------------------------------------------------------------------ per-artifact gates (coordinator review of 7d62584)
PUNCT = ['Hôm nay — trời Hà Nội se lạnh, “những hàng cây” trên phố đã bắt đầu thay lá; xem '
         'https://vietfont.vn/huong-dan/cach-viet-hoa-font.',
         'Giá vé 1.250.000 đ/tháng, giảm 15% cho sinh viên - học sinh. Bạn có chắc không? Gọi trước 17:30!']


def _last_json(out):
    import json
    return json.loads(out.strip().splitlines()[-1])


@needs_lora
def test_pdf_cli_remap_html_and_pdf_are_gated_and_written_independently(tmp_path, capsys, monkeypatch):
    """Default remap: the HTML page passes its release check, the PDF (unit glyphs, Shield's own line breaking)
    passes the PDF check; each artifact reports its own gate; a PDF-only run needs no --out."""
    import pymupdf
    from shield import cli
    monkeypatch.delenv('SHIELD_EXPERIMENTAL', raising=False)
    txt = tmp_path / 'd.txt'
    txt.write_text('\n\n'.join(PUNCT), encoding='utf-8')
    rc = cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'r.html'),
                   '--pdf', str(tmp_path / 'r.pdf')])
    d = _last_json(capsys.readouterr().out)
    assert rc == 0, d
    kinds = {a['kind']: a for a in d['artifacts']}
    assert kinds['html']['mode'] == 'remap' and kinds['html']['gate']['status'] == 'passed'
    assert kinds['pdf']['mode'] == 'unit' and kinds['pdf']['gate']['status'] == 'passed'
    assert kinds['pdf']['gate']['pdf_sha256'] and (tmp_path / 'r.html').exists() and (tmp_path / 'r.pdf').exists()
    with pymupdf.open(tmp_path / 'r.pdf') as p:
        got = ' '.join(page.get_text() for page in p)
    for w in ('trời', 'những', 'tháng', 'vietfont'):
        assert w not in got
    rc = cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--pdf', str(tmp_path / 'only.pdf')])
    d = _last_json(capsys.readouterr().out)
    assert rc == 0 and [a['kind'] for a in d['artifacts']] == ['pdf'] and (tmp_path / 'only.pdf').exists()
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt)]) == 2


@needs_lora
def test_pdf_cli_unit_html_failure_does_not_block_the_pdf(tmp_path, capsys, monkeypatch):
    """--mode unit: the HTML page fails the browser line-break check and is not written; the PDF is checked on
    its own, written, and the run exits 3 with both verdicts in the JSON."""
    from shield import cli
    monkeypatch.delenv('SHIELD_EXPERIMENTAL', raising=False)
    # since 2026-12-13 break opportunities are measured in Chromium and encoded, and these pages pass; this
    # test needs the HTML to fail, so the measurement is made unavailable (it then fails closed as before)
    monkeypatch.setattr('shield.core.protect._measure_breaks', lambda *a, **k: None)
    txt = tmp_path / 'd.txt'
    txt.write_text('\n\n'.join(PUNCT), encoding='utf-8')
    rc = cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--mode', 'unit', '--release-gate', 'ft',
                   '--out', str(tmp_path / 'u.html'), '--pdf', str(tmp_path / 'u.pdf')])
    d = _last_json(capsys.readouterr().out)
    kinds = {a['kind']: a for a in d['artifacts']}
    assert rc == 3 and not kinds['html']['written'] and not (tmp_path / 'u.html').exists()
    assert any('line breaking' in f for f in kinds['html']['gate']['failures'])
    assert kinds['pdf']['written'] and kinds['pdf']['gate']['status'] == 'passed' and (tmp_path / 'u.pdf').exists()


@needs_lora
def test_pdf_check_fails_closed(env):
    """The PDF check refuses: a PDF of other glyphs (another font), a reference font that is not the
    document's, and a text layer (a ToUnicode map the options did not ask for)."""
    from shield.core.builder import strip_hinting
    from shield.core.intake import load_font
    from shield.core.pdf import PdfLayoutOptions, write_pdf
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    ref = strip_hinting(src.data)
    doc = protect(src, PUNCT, ProtectOptions(mode='unit'), key=b'p' * 32)
    good = write_pdf(doc)
    assert fidelity.pdf_check(doc, good, reference=ref).passed
    other = DATA / 'fonts' / 'roboto' / 'roboto' / 'roboto-regular.ttf'
    if other.exists():
        osrc = load_font(other.read_bytes())
        g = fidelity.pdf_check(doc, good, reference=strip_hinting(osrc.data))
        assert not g.passed and 'does not reproduce' in g.failures[0]
        odoc = protect(osrc, PUNCT, ProtectOptions(mode='unit'), key=b'p' * 32)
        assert not fidelity.pdf_check(doc, write_pdf(odoc), reference=ref).passed
    leaky = write_pdf(doc, options=PdfLayoutOptions(tounicode='decoy'))
    g = fidelity.pdf_check(doc, leaky, reference=ref, options=PdfLayoutOptions())
    assert not g.passed and any('text layer' in f for f in g.failures)


@needs_lora
def test_trace_issue_is_checked_html_refused_before_registering_pdf_on_its_own(env, monkeypatch):
    """With the original font, issue checks the copy it returns. HTML copies of a document whose browser line
    breaking may differ are refused before a copy is registered; PDF copies are checked by the PDF check
    (yshift marks pass it and stay detectable); a refused PDF copy is marked refused in the registry."""
    key, reg, src = env
    # with measured break opportunities (the default since 2026-12-13) line breaking is no longer a reason to
    # refuse the HTML copy (this short text's yshift marks may still exceed the pixel limits: refused for that)
    tm = tracer.register_document(reg, key, src, PUNCT, tracer.TraceParams(core_mode='unit', family='yshift',
                                                                            layout_pt=0.25))
    assert tm.break_before is not None
    try:
        tracer.issue_copy(reg, key, tm, 'm', source=src)
    except errors.FidelityFailure as e:
        assert 'line breaking' not in str(e), str(e)
    # since 2026-12-13 break opportunities are measured in Chromium and encoded, and these pages pass; this
    # test needs the HTML to fail, so the measurement is made unavailable (it then fails closed as before)
    monkeypatch.setattr('shield.core.protect._measure_breaks', lambda *a, **k: None)
    td = tracer.register_document(reg, key, src, PUNCT, tracer.TraceParams(core_mode='unit', family='yshift',
                                                                            layout_pt=0.25))
    with pytest.raises(errors.FidelityFailure, match='line breaking'):
        tracer.issue_copy(reg, key, td, 'h', source=src)
    assert reg.copies(td.doc_id) == []
    c = tracer.issue_copy_pdf(reg, key, td, 'alice', source=src)
    assert c['gate']['status'] == 'passed' and c['gate']['pdf_sha256']
    from shield.trace import layout
    llr, _ = tracer.extract_vector_pdf(c['pdf'], td)
    lay, _ = layout.extract_vector_pdf(c['pdf'], td)
    rep = tracer.verify(reg, key, td, llr, layout_llr=lay)
    assert rep['decision'] == 'copy identified' and rep['accused'][0]['copy_index'] == c['copy_index']
    tw = tracer.register_document(reg, key, src, PUNCT, tracer.TraceParams(core_mode='unit', family='weight'))
    with pytest.raises(errors.FidelityFailure, match='not delivered'):
        tracer.issue_copy_pdf(reg, key, tw, 'bob', source=src)
    (_i, label, refused), = reg.copy_status(tw.doc_id)
    assert label == 'bob' and refused                 # status column, label untouched (R-008a)
    with pytest.raises(errors.InputRejected, match='not the font'):
        tracer.issue_copy_pdf(reg, key, td, 'carol', source=load_font_other())


def load_font_other():
    from shield.core.intake import load_font
    other = DATA / 'fonts' / 'roboto' / 'roboto' / 'roboto-regular.ttf'
    if not other.exists():
        pytest.skip('needs Roboto')
    return load_font(other.read_bytes())


def tracer_default_family():
    from shield.trace import tracer
    return tracer.TraceParams().family


@needs_lora
def test_trace_cli_issue_needs_the_original_font(tmp_path, capsys, monkeypatch):
    from shield import cli
    # since 2026-12-13 break opportunities are measured in Chromium and encoded, and these pages pass; this
    # test needs the HTML to fail, so the measurement is made unavailable (it then fails closed as before)
    monkeypatch.setattr('shield.core.protect._measure_breaks', lambda *a, **k: None)
    txt = tmp_path / 'd.txt'
    txt.write_text('\n\n'.join(PUNCT), encoding='utf-8')
    reg, key = tmp_path / 'r.sqlite', tmp_path / 'k.json'
    assert tracer_default_family() == 'yshift'          # weight copies fail the default gate on most fonts
    assert cli.main(['register', '--registry', str(reg), '--key', str(key), '--font', str(LORA), '--input',
                     str(txt)]) == 0
    out = capsys.readouterr()
    assert 'will refuse HTML copies if it differs' in out.err
    assert _last_json(out.out)['mark_family'] == 'yshift'   # the CLI default is the library default
    doc_id = _last_json(out.out)['doc_id']
    base = ['issue', '--registry', str(reg), '--key', str(key), '--doc', doc_id, '--label']
    assert cli.main(base + ['a', '--out', str(tmp_path / 'a.pdf')]) == 2 and not (tmp_path / 'a.pdf').exists()
    assert cli.main(base + ['b', '--out', str(tmp_path / 'b.html'), '--font', str(LORA)]) == 3
    assert not (tmp_path / 'b.html').exists()
    assert cli.main(base + ['c', '--out', str(tmp_path / 'c.pdf'), '--font', str(LORA)]) == 0
    assert (tmp_path / 'c.pdf').exists()
    assert cli.main(base + ['d', '--out', str(tmp_path / 'd.html'), '--no-gate']) == 0
    assert 'NOT GATED' in capsys.readouterr().err


# ------------------------------------------------------------------ R-001 browser line breaking is measured, not modelled
FINANCE = ['Theo báo cáo quý ba, doanh thu của công ty giảm nhẹ so với cùng kỳ năm trước trong khi chi phí '
           'lợi nhuận ròng (-5,2%) và biên gộp (-1,8%) so với kế hoạch.',
           'Kết quả--theo đánh giá--chưa đạt kỳ vọng; giá €(5) và 5,€ trong bảng.']


def test_r001_alignment_of_protected_strings_to_original_positions():
    from shield.core.fidelity import _align, _mapped_starts
    cc = frozenset('\ue000\ue001\ue002\ue003')
    # remap: one code per coded character, served characters as themselves, an inserted mark before a code
    idx = _align('ab-c d', [1, 1, 0, 1, 0, 1], '\ue000\ue001-\u2060\ue002 \ue003', cc)
    assert idx == [0, 1, 2, None, 3, 4, 5]
    assert _mapped_starts([3, 5], idx) == [3, 4]
    # glyph modes: a coded run with more codes than characters maps its later codes inside the run
    assert _align('ab c', [1, 1, 0, 1], '\ue000\ue001\ue002 \ue003', cc) == [0, 0.5, 0.5, 2, 3]
    assert _align('a-b', [1, 1, 1], '\ue000\ue001\ue002\ue003', cc) == [0, 0.5, 0.5, 0.5]
    assert _align('ab', [1, 1], '\ue000x', cc) is None                    # does not align: fail closed


@needs_lora
@pytest.mark.skipif(not _chromium_ok(), reason='needs Chromium (playwright)')
def test_r001_chromium_line_break_check_sees_multi_character_contexts(env):
    """'(-5,2%)', 'a--b', '€(5)': UAX #14 numeric contexts span several characters; the static model reports
    nothing, the Chromium comparison (0 px = every opportunity) fails, so the default release check fails and
    only the explicit FreeType opt-out passes - and says it is an opt-out."""
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    doc = protect(src, FINANCE, ProtectOptions(mode='remap'), key=b'F' * 32)
    codes = doc.encode()
    assert doc.line_break_risks() == []
    lb = fidelity.linebreak_check(doc, codes)
    assert not lb.passed and lb.stats['differing']['0'] == 2
    assert any("(-'|'5,2%" in f or "(-'|'1,8%" in f for f in lb.failures)
    g = fidelity.release_check(doc, codes)
    assert not g.passed and g.stats['release_gate'] == 'chromium' and g.stats['linebreak']['differing']['0'] == 2
    ft = fidelity.release_check(doc, codes, chromium_widths=())
    assert ft.passed and ft.stats['release_gate'].startswith('ft-only (explicit opt-out)')
    ok = protect(src, TEXT, ProtectOptions(mode='remap'), key=b'F' * 32)
    assert fidelity.linebreak_check(ok, ok.encode()).passed


@needs_lora
def test_r001_release_check_fails_closed_without_chromium(env, tmp_path, monkeypatch, capsys):
    from shield import cli
    from shield.core.protect import ProtectOptions, protect
    from shield.lab import browser as lab_browser

    def no_chromium(self):
        raise RuntimeError('no browser here')
    monkeypatch.setattr(lab_browser.Browser, '__enter__', no_chromium)
    _key, _reg, src = env
    doc = protect(src, TEXT, ProtectOptions(mode='remap'), key=b'N' * 32)
    with pytest.raises(errors.FidelityFailure, match='Chromium is not available'):
        fidelity.release_check(doc, doc.encode())
    assert fidelity.release_check(doc, doc.encode(), chromium_widths=()).passed
    txt = tmp_path / 'd.txt'
    txt.write_text(TEXT[0], encoding='utf-8')
    assert cli.main(['protect', '--font', str(LORA), '--input', str(txt), '--out', str(tmp_path / 'p.html')]) == 3
    assert not (tmp_path / 'p.html').exists() and 'Chromium is not available' in capsys.readouterr().err


# ------------------------------------------------------------------ R-002 partial protection: the real page
def _publisher_page(blocks):
    import base64
    b64 = base64.b64encode(LORA.read_bytes()).decode()
    css = ("@font-face{font-family:'Pub';src:url(data:font/ttf;base64,%s) format('truetype')}"
           "body{margin:0;padding:16px;font-family:'Pub';font-size:18px;line-height:1.5}.col{width:360px}"
           "p,h2{margin:0 0 .8em 0}h2{font-size:22px;font-weight:normal}" % b64)
    return ('<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8"><style>%s</style></head><body>'
            '<div class="col"><p>Không bảo vệ.</p>%s</div></body></html>' % (css, ''.join(blocks)))


VI = 'Quyền tác giả đối với tác phẩm văn học được bảo hộ kể từ khi tác phẩm được sáng tạo.'


@needs_lora
@pytest.mark.skipif(not _chromium_ok(), reason='needs Chromium (playwright)')
@pytest.mark.parametrize('block,prop', [
    ('<p data-shield><strong>%s</strong></p>' % VI, 'font-weight'),
    ('<p data-shield>Một <em>%s</em></p>' % VI, 'font-style'),
    ('<h2 data-shield style="letter-spacing:.12em;text-transform:uppercase">Chương một</h2>', 'letter-spacing'),
    ('<p data-shield style="word-break:break-all">%s</p>' % VI, 'word-break'),
    ('<p data-shield lang="en" style="hyphens:auto">Internationalization responsibilities</p>', 'hyphens'),
    ('<p data-shield style="font-variant:small-caps">%s</p>' % VI, 'font-variant-caps'),
])
def test_r002_partial_protection_refuses_styles_it_cannot_reproduce(tmp_path, capsys, block, prop):
    """Bold/italic with one face, tracking, case mapping, break-all, hyphenation, small caps: refused with a
    structured error naming the element and the property; nothing is written."""
    import json
    from shield import cli
    inp = tmp_path / 'in.html'
    inp.write_text(_publisher_page([block]), encoding='utf-8')
    rc = cli.main(['protect', '--font', str(LORA), '--input', str(inp), '--out', str(tmp_path / 'out.html')])
    err = capsys.readouterr().err
    assert rc == 2 and not (tmp_path / 'out.html').exists()
    d = json.loads(err.strip().splitlines()[-1])
    assert ('unsupported_style' in err) and (prop in err) and ('[data-shield] #0' in err), err[-400:]
    assert d['code'] == 'unsupported_style' and d['details']['property'] == prop


@needs_lora
@pytest.mark.skipif(not _chromium_ok(), reason='needs Chromium (playwright)')
def test_r002_partial_protection_page_comparison(env, tmp_path, capsys):
    """Plain and word-spaced elements pass the page comparison (CLI JSON says so); a rewritten page whose
    protected element renders differently fails it."""
    import json
    from shield import cli
    from shield.core import html as shtml
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    page = _publisher_page(['<p data-shield>%s</p>' % VI, '<p data-shield style="word-spacing:4px">%s</p>' % VI])
    inp = tmp_path / 'in.html'
    inp.write_text(page, encoding='utf-8')
    assert cli.main(['protect', '--font', str(LORA), '--input', str(inp), '--out', str(tmp_path / 'out.html')]) == 0
    gate = json.loads(capsys.readouterr().out.strip().splitlines()[-1])['gate']
    assert gate['page_comparison'] == 'passed' and 'page comparison 1280/390 px' in gate['engines']
    tokens, texts = shtml.collect_protected_text(page)
    doc = protect(src, texts, ProtectOptions(mode='remap'), key=b'R' * 32)
    out = shtml.rewrite(tokens, doc.encode(), doc)
    assert fidelity.rewrite_check(doc, page, out).passed
    cls = 'sh' + doc.doc_id[:10]
    bad = out.replace('</head>', '<style>.%s{letter-spacing:1px!important}</style></head>' % cls, 1)
    g = fidelity.rewrite_check(doc, page, bad)
    assert not g.passed and any('protected element #0' in f for f in g.failures)


# ------------------------------------------------------------------ R-003 verification output is not a score oracle
@needs_lora
def test_r003_default_verification_output_has_no_scores(env, tmp_path, capsys):
    """The default report (text, JSON, CLI) carries the decision, the copy and the family-wise bound only; scores,
    candidates, thresholds and per-copy bounds - the signal the oracle attack climbs - need the operator flag."""
    import json
    from shield import cli
    key, reg, src = env
    td = tracer.register_document(reg, key, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy(reg, key, td, 'o%d' % i) for i in range(3)]
    rep = tracer.verify(reg, key, td, tracer.extract_vector(cps[1]['html'], td)[0])
    s = tracer.summary(rep)
    assert s['decision'] == 'copy identified' and s['accused'] == [{'copy_index': cps[1]['copy_index'], 'label': 'o1'}]
    flat = json.dumps(s)
    for k in ('"score"', '"threshold"', '"z"', '"candidates"', 'bound_per_copy', '"evidence"', '"integrity"'):
        assert k not in flat, k
    txt = tracer.report_text(rep)
    for k in ('Top candidates', 'Accusation threshold', 'bound(per copy)', 'INTEGRITY ('):
        assert k not in txt, k
    assert 'ACCUSED: copy %d' % cps[1]['copy_index'] in txt
    full = tracer.report_text(rep, detail=True)
    assert 'Top candidates' in full and 'SENSITIVE' in full
    k2, r2 = IssuerKey.load_or_create(tmp_path / 'k.json'), Registry(tmp_path / 'r.sqlite')
    t2 = tracer.register_document(r2, k2, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    c2 = [tracer.issue_copy(r2, k2, t2, 'p%d' % i) for i in range(2)]
    llr = tracer.extract_vector(c2[0]['html'], t2)[0]
    ev = tmp_path / 'ev.json'
    ev.write_text(json.dumps({'doc_id': t2.doc_id, 'channel': 'vector',
                              'llr': [None if np.isnan(v) else float(v) for v in llr]}), encoding='utf-8')
    base = ['verify', '--registry', str(tmp_path / 'r.sqlite'), '--key', str(tmp_path / 'k.json'), '--evidence', str(ev)]
    assert cli.main(base + ['--report', str(tmp_path / 'rep.txt')]) == 0
    out = capsys.readouterr().out
    assert 'COPY IDENTIFIED' in out and 'Top candidates' not in out and 'Accusation threshold' not in out
    assert '"candidates"' not in (tmp_path / 'rep.json').read_text(encoding='utf-8')
    assert cli.main(base + ['--detail']) == 0
    assert 'Top candidates' in capsys.readouterr().out


# ------------------------------------------------------------------ R-004 composite fan-out, budget inside loops
def _fanout_font(depth, fanout=2):
    """Lora plus bomb0 (a square) and bomb_k = `fanout` components of bomb_(k-1); 'a' maps to bomb_depth."""
    import io
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables import ttProgram
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent, GlyphCoordinates
    f = TTFont(str(LORA))
    if 'fvar' in f:
        from fontTools.varLib import instancer
        f = instancer.instantiateVariableFont(f, {a.axisTag: a.defaultValue for a in f['fvar'].axes})
    glyf, hmtx = f['glyf'], f['hmtx']
    order = list(f.getGlyphOrder())
    g0 = Glyph()
    g0.numberOfContours = 1
    g0.coordinates = GlyphCoordinates([(50, 0), (50, 500), (450, 500), (450, 0)])
    g0.endPtsOfContours = [3]
    g0.flags = bytearray([1, 1, 1, 1])
    g0.program = ttProgram.Program()
    g0.program.fromBytecode(b'')
    g0.xMin, g0.yMin, g0.xMax, g0.yMax = 50, 0, 450, 500
    names = ['bomb%d' % k for k in range(depth + 1)]
    glyf.glyphs[names[0]] = g0
    for k in range(1, depth + 1):
        g = Glyph()
        g.numberOfContours = -1
        g.components = []
        for _ in range(fanout):
            c = GlyphComponent()
            c.glyphName, c.x, c.y, c.flags = names[k - 1], 0, 0, 0x0004 | 0x0002 | 0x0001
            g.components.append(c)
        g.xMin, g.yMin, g.xMax, g.yMax = 50, 0, 450, 500
        glyf.glyphs[names[k]] = g
    for n in names:
        hmtx.metrics[n] = (500, 50)
    f.setGlyphOrder(order + names)
    glyf.glyphOrder = order + names
    for t in f['cmap'].tables:
        if t.isUnicode():
            t.cmap[ord('a')] = names[-1]
    f['maxp'].numGlyphs = len(order) + len(names)
    f['maxp'].maxComponentDepth = depth
    f.recalcBBoxes = False
    buf = io.BytesIO()
    f.save(buf)
    return buf.getvalue()


@needs_lora
def test_r004_composite_fanout_is_refused_at_intake_by_its_expanded_size():
    """Depth alone does not bound the work: 2^depth component instances. Intake counts the expanded instances
    and points per glyph (bottom-up, memoised) and refuses above the limits, in milliseconds."""
    from shield.core.intake import MAX_EXPANDED_COMPONENTS, load_font
    from shield.core.protect import ProtectOptions, protect
    ok = load_font(_fanout_font(8), licence_ack=True)
    protect(ok, ['a ba ca da ' * 5], ProtectOptions(mode='remap', max_seconds=20), key=b'b' * 32).font_bytes('woff2')
    for depth in (13, 20, 32):
        data = _fanout_font(depth)                # building the test font (Lora load + save) is not timed
        t = time.perf_counter()
        with pytest.raises(errors.InputRejected, match='expands to') as ei:
            load_font(data, licence_ack=True)
        assert time.perf_counter() - t < 5 and ei.value.details['components'] > MAX_EXPANDED_COMPONENTS


@needs_lora
def test_r004_budget_inside_loops_and_build_errors_are_refusals(env, monkeypatch):
    from shield.core import protect as protect_mod
    from shield.core.protect import ProtectOptions, protect
    _key, _reg, src = env
    with pytest.raises(errors.LimitExceeded, match='shaping'):
        protect(src, TEXT * 50, ProtectOptions(mode='remap', max_seconds=1e-9), key=b'b' * 32)

    def overflow(*a, **k):
        raise ValueError('Value 65536 does not fit in format H for maxCompositePoints')
    monkeypatch.setattr(protect_mod, 'build_remap_font', overflow)
    with pytest.raises(errors.UnsupportedFont, match='could not be built'):
        protect(src, TEXT, ProtectOptions(mode='remap'), key=b'b' * 32)


# ------------------------------------------------------------------ R-005 retest Low items
def test_r005b_alpha_below_the_lower_bound_is_refused():
    for alpha in (5e-324, 1e-300, tracer.ALPHA_MIN / 2):
        with pytest.raises(errors.InvalidParameter):
            tracer.check_alpha(alpha)
    assert tracer.check_alpha(tracer.ALPHA_MIN) == tracer.ALPHA_MIN


def test_r005c_read_commands_never_create_a_registry(tmp_path, capsys):
    import json
    from shield import cli
    key = tmp_path / 'k.json'
    IssuerKey.load_or_create(key)
    typo = tmp_path / 'reg_TYPO.sqlite'
    ev = tmp_path / 'ev.json'
    ev.write_text(json.dumps({'doc_id': 'x', 'llr': [1.0]}), encoding='utf-8')
    assert cli.main(['verify', '--registry', str(typo), '--key', str(key), '--evidence', str(ev)]) == 2
    assert cli.main(['issue', '--registry', str(typo), '--key', str(key), '--doc', 'x', '--label', 'a',
                     '--out', str(tmp_path / 'a.pdf'), '--no-gate']) == 2
    assert not typo.exists() and 'no registry' in capsys.readouterr().err
    with pytest.raises(errors.InputRejected):
        Registry(typo, create=False)
    assert not typo.exists()


@needs_lora
def test_r005e_stacked_combining_marks_and_text_cap_are_refused(env):
    from shield.core.protect import MAX_COMBINING_RUN, ProtectOptions, protect
    _key, _reg, src = env
    with pytest.raises(errors.InputRejected, match='combining marks'):
        protect(src, ['a' + '́' * (MAX_COMBINING_RUN + 2) + ' b'], ProtectOptions(mode='unit'), key=b'z' * 32)
    protect(src, ['ạ́ b'], ProtectOptions(mode='unit'), key=b'z' * 32)
    with pytest.raises(errors.LimitExceeded, match='characters'):
        protect(src, ['a' * 1_000_001], ProtectOptions(mode='remap'), key=b'z' * 32)
    with pytest.raises(errors.LimitExceeded, match='characters'):
        protect(src, ['ab' * 30], ProtectOptions(mode='remap', max_chars=50), key=b'z' * 32)


# ------------------------------------------------------------------ R-006 partial protection is experimental; pinned styles
def test_r006_partial_protection_needs_the_experimental_opt_in(tmp_path, capsys, monkeypatch):
    """html.rewrite and CLI HTML input are refused with experimental_feature without the opt-in; nothing is
    written and no font is read. Text input (the production path) is unaffected."""
    import json
    from shield import buildmode, cli
    monkeypatch.delenv('SHIELD_EXPERIMENTAL', raising=False)
    inp = tmp_path / 'in.html'
    inp.write_text('<html><body><p data-shield>Nội dung</p></body></html>', encoding='utf-8')
    rc = cli.main(['protect', '--font', str(tmp_path / 'no-font-read.ttf'), '--input', str(inp),
                   '--out', str(tmp_path / 'out.html')])
    err = capsys.readouterr().err
    assert rc == 1 and not (tmp_path / 'out.html').exists()
    d = json.loads(err.strip().splitlines()[-1].split('error: ', 1)[1])
    assert d['code'] == 'experimental_feature' and d['details']['features'] == ['partial_protection']
    tokens, _texts = shtml.collect_protected_text('<p data-shield>A</p>')

    class Doc:
        doc_id, family, texts = 'abcdef0123456789', 'F', ['A']

        class options:
            mode = 'remap'
            experimental = False

        @staticmethod
        def font_bytes(fmt='woff2'):
            return b'x'
    with pytest.raises(buildmode.ExperimentalFeature):
        shtml.rewrite(tokens, ['X'], Doc())
    assert 'X' in shtml.rewrite(tokens, ['X'], Doc(), experimental=True)
    Doc.options.experimental = True                     # ProtectOptions(experimental=True) of the document
    assert 'X' in shtml.rewrite(tokens, ['X'], Doc())
    monkeypatch.setenv('SHIELD_EXPERIMENTAL', '1')
    Doc.options.experimental = False
    assert 'X' in shtml.rewrite(tokens, ['X'], Doc())


@needs_lora
@pytest.mark.skipif(not _chromium_ok(), reason='needs Chromium (playwright)')
@pytest.mark.parametrize('mode', ['remap', 'unit'])
def test_r006_generated_html_pins_glyph_and_line_break_styles_against_host_css(env, mode):
    """A generated block embedded in a host page keeps the rendering the release check measured: host CSS that
    the protected text inherits (bold, italic, case, tracking, break-all, hyphenation, small caps, features,
    kerning, synthesis) or that selects the span leaves it pixel-identical. A host rule that is itself
    !important and more specific than Shield's class does restyle it (stated limit; shows the comparison sees it)."""
    from shield.core.protect import ProtectOptions, protect
    from shield.lab.browser import Browser
    _key, _reg, src = env
    texts = [VI + ' Xem https://vietfont.vn/huong-dan/cach-viet-hoa-font ngay hôm nay.', VI]
    doc = protect(src, texts, ProtectOptions(mode=mode), key=b'P' * 32)
    page = shtml.page(doc, doc.encode(), width_px=360)
    hostile = ('font-weight:700;font-style:italic;text-transform:uppercase;letter-spacing:.15em;'
               'word-break:break-all;overflow-wrap:anywhere;line-break:anywhere;hyphens:auto;'
               'font-variant:small-caps;font-feature-settings:"smcp" 1,"kern" 0,"liga" 0;font-kerning:none;'
               'text-rendering:optimizeSpeed;font-synthesis:weight style small-caps;font-stretch:condensed')
    # font-size-adjust on the block also resizes the block's strut (block sizing, like font-size): span only
    host = page.replace('</style>', '.doc,.doc p{%s}.doc span,span{%s;font-size-adjust:.9}</style>'
                        % (hostile, hostile), 1)
    forced = page.replace('</style>', '.doc p span{letter-spacing:.15em!important}</style>', 1)
    js = ("() => { const s = getComputedStyle(document.querySelector('.doc span')); return [s.fontWeight, "
          "s.fontStyle, s.textTransform, s.letterSpacing, s.wordBreak, s.overflowWrap, s.lineBreak, s.hyphens, "
          "s.fontVariantCaps, s.fontFeatureSettings, s.fontKerning, s.textRendering, s.fontSynthesis]; }")
    with Browser() as br:
        a, sa = br.render(page, width=420, js=js)
        b, sb = br.render(host, width=420, js=js)
        c, _ = br.render(forced, width=420)
    assert sa == sb, (sa, sb)
    assert a.shape == b.shape and float(np.abs(a - b).max()) == 0.0
    assert a.shape != c.shape or float(np.abs(a - c).max()) > 64


# ------------------------------------------------------------------ R-007 CFF charstring expansion bounded at intake
def _cff_font(subr_programs, glyph_programs):
    """A small CFF OTF: letters a-z are boxes unless `glyph_programs` gives a charstring program for a glyph
    name; `subr_programs` are the local subroutines (programs as fontTools token lists)."""
    import io
    from fontTools.cffLib import SubrsIndex
    from fontTools.fontBuilder import FontBuilder
    from fontTools.misc.psCharStrings import T2CharString
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    letters = [chr(c) for c in range(ord('a'), ord('z') + 1)]
    extra = [n for n in glyph_programs if n not in letters]
    order = ['.notdef', 'space'] + letters + extra
    fb = FontBuilder(1000, isTTF=False)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({32: 'space', **{ord(c): c for c in letters}})
    cs = {}
    for n in order:
        pen = T2CharStringPen(500, None)
        if n != 'space':
            pen.moveTo((50, 0)); pen.lineTo((450, 0)); pen.lineTo((450, 500)); pen.lineTo((50, 500)); pen.closePath()
        cs[n] = pen.getCharString()
    fb.setupCFF('CffTest', {'FullName': 'CffTest', 'FamilyName': 'CffTest'}, cs, {})
    fb.setupHorizontalMetrics({n: (500, 50) for n in order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'CffTest', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200, fsType=0)
    fb.setupPost()
    top = fb.font['CFF '].cff.topDictIndex[0]
    priv = top.Private
    if subr_programs:
        subrs = SubrsIndex()
        for prog in subr_programs:
            subrs.append(T2CharString(program=prog, private=priv, globalSubrs=top.GlobalSubrs))
        priv.Subrs = subrs
        priv.rawDict['Subrs'] = 0
    for n, prog in glyph_programs.items():
        top.CharStrings[n] = T2CharString(program=prog, private=priv, globalSubrs=top.GlobalSubrs)
    fb.font.recalcBBoxes = False             # recalculating would draw (execute) every glyph, bombs included
    buf = io.BytesIO()
    fb.font.save(buf)
    return buf.getvalue()


BIAS = 107                    # Type 2 subroutine bias for fewer than 1,240 subroutines
LEAF = [10, 0, -10, 0] * 12 + ['rlineto', 'return']


def _chain(levels, fanout):
    """subr k calls subr k+1 `fanout` times; the last one draws 24 zero-net segments; glyph 'a' calls subr 0."""
    subrs = [[k + 1 - BIAS, 'callsubr'] * fanout + ['return'] for k in range(levels - 1)] + [LEAF]
    return _cff_font(subrs, {'a': [50, 0, 'rmoveto', 0 - BIAS, 'callsubr', 'endchar']})


def test_r007_cff_subroutine_bombs_are_refused_at_intake_in_milliseconds():
    """The red team's construction (nested subroutines calling the next twice) and a wide fan-out inside the
    Type 2 nesting limit are refused at intake without executing anything; a normal subroutine structure passes."""
    from shield.core.intake import CFF_MAX_NESTING, MAX_EXPANDED_CHARSTRING_OPS, load_font
    t = time.perf_counter()
    for levels, fanout in ((21, 2), (6, 12)):    # 2^20 leaves in 1.2 KB of charstrings; 12^5 leaves, nesting 5
        with pytest.raises(errors.InputRejected, match='more than %d operands' % MAX_EXPANDED_CHARSTRING_OPS) as ei:
            load_font(_chain(levels, fanout), licence_ack=True)
        assert ei.value.details['glyph'] == 'a'
    with pytest.raises(errors.InputRejected, match='nested deeper than %d' % CFF_MAX_NESTING):
        load_font(_chain(CFF_MAX_NESTING + 8, 1), licence_ack=True)   # one leaf, too deep
    assert time.perf_counter() - t < 10
    load_font(_chain(4, 3), licence_ack=True)               # 27 leaves: an ordinary structure


def test_r007_accent_composition_is_counted_and_nested_compositions_refused():
    """endchar accent composition (seac) draws two other glyphs: their cost is counted, a component that is
    itself a composition (FreeType refuses it too) and a cycle are refused; codes pushed by the calling
    charstring before a subroutine call (Adobe FDK output) are resolved."""
    from shield.core.intake import load_font
    # 'Aacute' = A (code 65) + acute (194); the accent code is pushed in a subroutine, the base in the glyph
    ok = {'A': [0, 0, 'rmoveto', 10, 0, 'rlineto', 'endchar'], 'acute': [0, 0, 'rmoveto', 5, 5, 'rlineto', 'endchar'],
          'Aacute': [0, 151, 181, 65, 0 - BIAS, 'callsubr']}
    load_font(_cff_font([[194, 'endchar', 'return']], ok), licence_ack=True)
    nested = dict(ok, A=[0, 0, 0, 66, 194, 'endchar'], B=[0, 0, 'rmoveto', 10, 0, 'rlineto', 'endchar'])
    with pytest.raises(errors.InputRejected, match='itself an accent composition'):
        load_font(_cff_font([[194, 'endchar', 'return']], nested), licence_ack=True)
    cycle = dict(ok, acute=[0, 0, 0, 194, 194, 'endchar'])
    with pytest.raises(errors.InputRejected, match='cycle|itself an accent'):
        load_font(_cff_font([[194, 'endchar', 'return']], cycle), licence_ack=True)


def test_r007_real_cff_fonts_pass_intake():
    from shield.core.intake import load_font
    fonts = sorted((DATA / 'fonts_ext').glob('*/*.otf'))[:3]
    if not fonts:
        pytest.skip('needs CFF fonts under fonts_ext')
    for f in fonts:
        load_font(f.read_bytes(), licence_ack=True)


def test_r007_cff2_total_is_bounded_because_the_whole_font_is_converted(monkeypatch):
    import io
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from shield.core import intake
    letters = [chr(c) for c in range(ord('a'), ord('z') + 1)]
    order = ['.notdef', 'space'] + letters
    fb = FontBuilder(1000, isTTF=False)
    fb.setupGlyphOrder(order)
    fb.setupCharacterMap({32: 'space', **{ord(c): c for c in letters}})
    cs = {}
    for n in order:
        pen = T2CharStringPen(None, None, CFF2=True)
        if n != 'space':
            pen.moveTo((50, 0)); pen.lineTo((450, 0)); pen.lineTo((450, 500)); pen.lineTo((50, 500)); pen.closePath()
        cs[n] = pen.getCharString()
    fb.setupCFF2(cs)
    fb.setupHorizontalMetrics({n: (500, 50) for n in order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({'familyName': 'Cff2Test', 'styleName': 'Regular'})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200, fsType=0)
    fb.setupPost()
    buf = io.BytesIO()
    fb.font.save(buf)
    src = intake.load_font(buf.getvalue(), licence_ack=True)
    assert 'CFF2 converted to CFF' in src.warnings
    monkeypatch.setattr(intake, 'MAX_EXPANDED_CHARSTRING_OPS_CFF2', 100)
    with pytest.raises(errors.InputRejected, match='in total') as ei:
        intake.load_font(buf.getvalue(), licence_ack=True)
    assert ei.value.details['total'] == 177


# ------------------------------------------------------------------ R-008 refusal column, paragraph cap
@needs_lora
def test_r008a_refused_copy_is_a_status_not_a_label_and_never_a_candidate(env, tmp_path):
    """refuse_copy sets the `refused` column (label untouched); a refused copy is not an accusation candidate;
    labels that imitate the old marker are refused; registries without the column are migrated."""
    import sqlite3
    key, _reg, src = env
    reg = Registry(tmp_path / 'r.sqlite')
    td = tracer.register_document(reg, key, src, TEXT * 2, tracer.TraceParams(core_mode='unit'))
    cps = [tracer.issue_copy_pdf(reg, key, td, 'c%d' % i) for i in range(3)]
    reg.refuse_copy(td.doc_id, 1)
    assert reg.copy_status(td.doc_id)[1][1:] == ('c1', 'failed release check, not delivered')
    assert [c[1] for c in reg.copies(td.doc_id)] == ['c0', 'c1', 'c2']
    llr1, _ = tracer.extract_vector_pdf(cps[1]['pdf'], td)
    rep = tracer.verify(reg, key, td, llr1)
    assert rep['decision'] != 'copy identified' and not rep.get('accused')
    assert rep['registered_copies'] == 2 and rep['refused_copies_excluded'] == 1
    llr0, _ = tracer.extract_vector_pdf(cps[0]['pdf'], td)
    rep0 = tracer.verify(reg, key, td, llr0)
    assert rep0['decision'] == 'copy identified' and rep0['accused'][0]['copy_index'] == 0
    with pytest.raises(errors.InputRejected, match='REFUSED'):
        tracer.issue_copy_pdf(reg, key, td, '[REFUSED: failed release check, not delivered] mallory')
    old = tmp_path / 'old.sqlite'
    db = sqlite3.connect(old)
    db.executescript('CREATE TABLE copies (doc_id TEXT NOT NULL, copy_index INTEGER NOT NULL, label TEXT NOT NULL, '
                     'created TEXT NOT NULL, nonce TEXT, PRIMARY KEY (doc_id, copy_index));'
                     "INSERT INTO copies VALUES ('d', 0, 'x', 't', NULL);"
                     "INSERT INTO copies VALUES ('d', 1, '[REFUSED: failed release check, not delivered] y', 't', NULL);")
    db.commit()
    db.close()
    st = Registry(old).copy_status('d')
    assert st[0] == (0, 'x', None) and st[1][2] == 'REFUSED: failed release check, not delivered'
    assert [r[0] for r in Registry(old).copy_records('d', include_refused=False)] == [0]


@needs_lora
def test_r008b_one_paragraph_is_capped_below_the_shaping_memory_limit(env):
    from shield.core.protect import MAX_PARAGRAPH_CHARS, ProtectOptions, protect
    _key, _reg, src = env
    assert MAX_PARAGRAPH_CHARS == 100_000
    with pytest.raises(errors.LimitExceeded, match='per paragraph') as ei:
        protect(src, ['ab ' * 34_000], ProtectOptions(mode='remap'), key=b'z' * 32)
    assert ei.value.details['paragraph'] == 0
    protect(src, ['ab ' * 20, 'cd'], ProtectOptions(mode='remap', max_paragraph_chars=60), key=b'z' * 32)
    with pytest.raises(errors.LimitExceeded, match='per paragraph'):
        protect(src, ['ab ' * 21], ProtectOptions(mode='remap', max_paragraph_chars=60), key=b'z' * 32)
