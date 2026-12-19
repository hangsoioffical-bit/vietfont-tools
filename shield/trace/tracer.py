"""Shield Trace: register a document, issue per-copy marked copies, extract evidence, verify.

Channels
  vector    the glyph variant chosen at every ink unit, read exactly from the code points of an HTML copy
            (or glyph ids of a PDF copy). Survives re-saving, copying of the page, metadata stripping.
            Removed by an informed attacker who re-encodes the codes or replaces the font.
  raster    the same variants measured in pixels (screenshots, photos, print-scan): trace/raster.py.
  manifest  signed metadata (Ed25519) naming the document and a pseudonymous copy tag. Trivially strippable;
            reported as a hint, never as the evidence of record.

A verification identifies a registered COPY with a bounded false-accusation probability. It never says who
leaked it: copies can be lost, shared or stolen.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import asdict, dataclass, field

import numpy as np

import license_core
from shield.core import html as shtml
from shield.core.keys import derive, drbg
from shield.core.protect import ProtectOptions, protect
from shield.errors import (FidelityFailure, InputRejected, InvalidParameter, KeyMismatch, MalformedEvidence,
                           RegistryConflict, ShieldError, TraceError)
from shield.trace import codes
from shield.trace.registry import IssuerKey, Registry
from shield.trace.variants import VariantSet
from shield.core.linebreak import WJ, ZWSP
from shield.core.protect import chain_text, join_levels

LLR_VECTOR = 12.0          # exact reading: tanh(6) = 0.99998


@dataclass
class TraceParams:
    core_mode: str = 'unit'                   # 'unit' | 'fragment' (glyph modes; remap cannot carry variants)
    family: str = 'yshift'                    # glyph variant family; 'none' = no glyph marks (conservative build).
                                              # yshift is the default: weight marks at 0.001 em fail the default
                                              # PDF/HTML gate on most fonts (REMEDIATION-LOG section 4, yshift)
    amplitude_em: float = 0.001
    code_mode: str = 'tardos'                 # 'tardos' | 'balanced' | 'payload'
    tardos_t: float = 0.01
    size_px: float = 18
    width_px: int = 720
    line_height: float = 1.5
    layout_pt: float = 0.0                    # PDF word-shift amplitude in points (0 = layout channel off)

    def variants(self):
        if self.family == 'none':
            return None
        return VariantSet(self.family, self.amplitude_em)


class TracedDocument:
    """Registry view of one traced document (everything needed to encode and decode copies)."""

    def __init__(self, row):
        self.doc_id = row['doc_id']
        self.issuer_id = row['issuer_id']
        self.code_mode = row['code_mode']
        self.params = TraceParams(**row['params'])
        self.manifest = row['manifest']
        self.font = row['font']
        m = row['model']
        self.family = m['family']
        self.texts = m['texts']
        self.paragraphs = m['paragraphs']          # [[kind, text, sid, advance(, level)], ...]
        self.bases = list(m.get('bases') or [])     # multilingual (2026-12-13); [] for older rows = all LTR
        bb = m.get('break_before')
        self.break_before = None if bb is None else [frozenset(b) for b in bb]
        self.chains = {tuple(json.loads(k)): v for k, v in m['chains'].items()}
        self.codes = {int(k): v for k, v in m['codes'].items()}
        self.positions = [tuple(p) for p in m['positions']]
        self.pos_sid = [self.paragraphs[pi][ui][2] for pi, ui in self.positions]
        self.pos_index = {p: i for i, p in enumerate(self.positions)}
        self.code_to_glyph = {c: g for g, cs in self.codes.items() for c in cs}
        self.glyph_adv = {int(k): v for k, v in m['glyph_adv'].items()}
        self.chain_of = {tuple(v): k for k, v in self.chains.items()}
        self.n = len(self.positions)
        self.glyph_marks = self.params.family != 'none'
        self.line_break_risks = int(m.get('line_break_risks', 0))   # registered after F-005; 0 for older rows
        self.source_sha256 = m.get('source_sha256')                 # original font (after intake); None for older rows

    def line_break_risk_positions(self):
        """(paragraph, index, char, reason) where browser line breaking of an HTML copy may differ from the
        original; glyph modes code every ink character (same rule as ProtectedDocument.line_break_risks)."""
        from shield.core import linebreak
        out = []
        for pi, units in enumerate(self.paragraphs):
            text = ''.join(u[1] for u in units)
            mask = [u[0] in ('ink', 'missing') for u in units for _c in u[1]]
            found = linebreak.risks(text, mask)
            if self.break_before is not None:
                found = []                           # every position measured (glyph modes code every character)
            out += [(pi, i, c, why) for i, c, why in found]
        return out

    # duck-typing for shield.core.html.page
    @property
    def options(self):
        return ProtectOptions(mode=self.params.core_mode)

    def font_bytes(self, fmt='woff2'):
        if fmt == 'sfnt':
            return self.font
        cache = self.__dict__.setdefault('_fmt_cache', {})
        if fmt not in cache:
            from fontTools.ttLib import TTFont
            import io
            from shield.core.builder import to_bytes
            cache[fmt] = to_bytes(TTFont(io.BytesIO(self.font)), fmt)
        return cache[fmt]

    def encode(self, bits, rng=None):
        """Code strings (one per paragraph) of the copy carrying `bits` (variant per position)."""
        out = []
        for pi, units in enumerate(self.paragraphs):
            parts = []
            brk = self.break_before[pi] if self.break_before is not None and pi < len(self.break_before) else None
            off = 0
            prev_ink = prev_space = False
            for ui, (kind, text, sid, adv, *rest) in enumerate(units):
                level = rest[0] if rest else 0
                at, off = off, off + len(text)
                if kind != 'ink':
                    parts.append((text, level))
                    prev_ink, prev_space = False, kind == 'space'
                    continue
                v = int(bits[self.pos_index[(pi, ui)]])
                cs_ = []
                for g in self.chains[(sid, v, adv)]:
                    cs = self.codes[g]
                    cs_.append(chr(cs[rng.below(len(cs))] if (rng is not None and len(cs) > 1) else cs[0]))
                s = chain_text(cs_, level)
                if brk is not None and at in brk and prev_ink:
                    s = ZWSP + s                     # measured break opportunity of the original
                elif brk is not None and prev_space and at not in brk:
                    s = WJ + s                       # the original does not break after this space
                prev_ink, prev_space = True, False
                parts.append((s, level))
            out.append(join_levels(parts, self.bases[pi] if pi < len(self.bases) else 0))
        return out


# ------------------------------------------------------------------------------------------- registration
DOC_ID_BYTES = 16
GATE_STATUS = 'NOT GATED: no original font given (source=, CLI issue --font); the copy was not checked'
ALPHA_MAX = 1e-3        # largest family-wise false-accusation bound verify accepts (REMEDIATION-LOG F-008)
ALPHA_MIN = 1e-30       # smallest: below it the per-copy, per-test bound underflows (R-005b: 5e-324 crashed)


def check_alpha(alpha) -> float:
    """alpha must be a finite number with ALPHA_MIN <= alpha <= ALPHA_MAX. A larger value is not a forensic
    bound (alpha = number of copies makes the threshold 0 and accuses every copy with a positive score); a smaller
    one underflows once divided by the copies and tests (R-005b)."""
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float, np.integer, np.floating)):
        raise InvalidParameter('alpha must be a number, got %r' % (alpha,))
    a = float(alpha)
    if not (ALPHA_MIN <= a <= ALPHA_MAX):                               # NaN and inf fail this test
        raise InvalidParameter('alpha must satisfy %g <= alpha <= %g, got %r' % (ALPHA_MIN, ALPHA_MAX, alpha),
                               alpha=str(alpha))
    return a


def require_issuer(reg: Registry, key: IssuerKey, issuer_id: str):
    """The key must be the one the registry recorded for this issuer (public key fingerprint), otherwise
    issuing or verifying would silently use other codewords."""
    pub = reg.issuer_public_key(issuer_id)
    if key.issuer_id != issuer_id or pub is None or bytes(pub) != bytes(key.public_key):
        raise KeyMismatch('the issuer key (issuer %s, fingerprint %s) is not the key of issuer %s in this registry'
                          % (key.issuer_id, key.fingerprint, issuer_id), key_issuer=key.issuer_id,
                          document_issuer=issuer_id)


def new_doc_id() -> str:
    """128 random bits from the OS (REMEDIATION-LOG F-006). Never derived from a clock or a counter: two
    registrations, in one registry or in different ones, get the same id with probability ~2^-128 per pair.
    Per-copy marks do not rely on this alone: every issuance also carries its own random nonce (F-003)."""
    return secrets.token_hex(DOC_ID_BYTES)


def _sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode('utf-8')).hexdigest()


def register_document(reg: Registry, key: IssuerKey, source, paragraphs, params: TraceParams | None = None):
    from shield import buildmode
    params = params or TraceParams()
    buildmode.check_trace(params)
    if params.core_mode not in ('unit', 'fragment'):
        raise TraceError('Trace needs a glyph mode (unit or fragment); remap mode cannot carry variants')
    if params.family == 'none' and not params.layout_pt:
        raise TraceError('family="none" carries no marks; set layout_pt > 0 (PDF layout channel)')
    reg.add_issuer(key)
    require_issuer(reg, key, key.issuer_id)  # another key under the same issuer id is refused
    doc_id = new_doc_id()
    if reg.has_document(doc_id):          # detected before the build, never assumed away
        raise RegistryConflict('document id %s is already registered' % doc_id, doc_id=doc_id)
    doc_key = derive(key.master, 'doc-core-key', doc_id)
    homophones = 1                      # homophones > 1 is experimental (owner scope decision S-01)
    doc = protect(source, paragraphs, ProtectOptions(mode=params.core_mode, variants=params.variants(),
                                                     homophones=homophones), key=doc_key, doc_id=doc_id)
    positions = [(pi, ui) for pi, units in enumerate(doc.paragraphs) for ui, u in enumerate(units) if u.kind == 'ink']
    font = doc.font_bytes('sfnt')
    order = doc.font.getGlyphOrder()
    hm = doc.font['hmtx']
    glyph_adv = {g: hm[order[g + 2]][0] for g in doc.codes}         # glyph index g -> font glyph g+2
    model = {'family': doc.family, 'texts': doc.texts,
             'paragraphs': [[[u.kind, u.text, u.symbol, u.advance] + ([u.level] if u.level else []) for u in units]
                            for units in doc.paragraphs],
             'bases': list(doc.bases), 'break_before': (None if doc.break_before is None else
                                                        [sorted(b) for b in doc.break_before]),
             'chains': {json.dumps(list(k)): v for k, v in doc.chains.items()},
             'codes': {str(g): cs for g, cs in doc.codes.items()}, 'positions': positions,
             'line_break_risks': len(doc.line_break_risks()), 'source_sha256': _sha(source.data),
             'glyph_adv': {str(g): a for g, a in glyph_adv.items()}}
    body = {'v': 1, 'kind': 'shield-trace-document', 'doc_id': doc_id, 'issuer_id': key.issuer_id,
            'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'font_sha256': _sha(font),
            'text_sha256': _sha('\n'.join(doc.texts)), 'n_positions': len(positions),
            'code_mode': params.code_mode, 'params': asdict(params)}
    manifest = dict(body, signature=base64.b64encode(key.sign(license_core.canonical(body))).decode())
    reg.add_document(doc_id, key.issuer_id, params.code_mode, len(positions), asdict(params), manifest, font, model)
    return TracedDocument(reg.document(doc_id))


def _payload_of(key: IssuerKey, doc_id: str, copy_index: int, nonce: bytes = b'') -> int:
    """64-bit payload. With a nonce: 40 nonce bits | 24-bit copy index, so a decoded payload names one issuance,
    not just an index (issuer and document are already bound by the per-document MAC key and whitening).
    Legacy rows (no nonce): issuer16 | doc24 | index."""
    if nonce:
        return (int.from_bytes(bytes(nonce)[:5], 'big') << 24) | (copy_index & 0xFFFFFF)
    issuer16 = int(hashlib.sha256(key.issuer_id.encode()).hexdigest()[:4], 16)
    doc24 = int(hashlib.sha256(doc_id.encode()).hexdigest()[:6], 16)
    return (issuer16 << 48) | (doc24 << 24) | (copy_index & 0xFFFFFF)


def copy_bits(key: IssuerKey, tdoc: TracedDocument, copy_index: int, nonce: bytes = b'') -> np.ndarray:
    """Glyph codeword of one issuance; pass the registry's nonce (Registry.copy_nonce) for copies issued after
    REMEDIATION-LOG F-003."""
    if not tdoc.glyph_marks:
        return np.zeros(tdoc.n, np.int8)
    if tdoc.code_mode == 'payload':
        return codes.payload_bits(key.master, tdoc.doc_id, _payload_of(key, tdoc.doc_id, copy_index, nonce), tdoc.n)
    p = codes.biases(key.master, tdoc.doc_id, tdoc.n, tdoc.params.tardos_t,
                     'balanced' if tdoc.code_mode == 'balanced' else 'tardos')
    return codes.codeword(key.master, tdoc.doc_id, copy_index, p, nonce)


def copy_tag(key: IssuerKey, doc_id: str, copy_index: int, nonce: bytes = b'') -> str:
    msg = b'copy-tag|%s|%d' % (doc_id.encode(), copy_index) + ((b'|' + bytes(nonce).hex().encode()) if nonce else b'')
    return hmac.new(key.master, msg, hashlib.sha256).hexdigest()[:24]


def _check_source(tdoc, source):
    if tdoc.source_sha256 and _sha(source.data) != tdoc.source_sha256:
        raise InputRejected('the font given is not the font document %s was registered with' % tdoc.doc_id)


def _refused(reg, tdoc, idx, what, failures):
    reg.refuse_copy(tdoc.doc_id, idx)
    raise FidelityFailure('%s copy %d of document %s failed its release check and was not delivered (its '
                          'registry row is marked refused): %s' % (what, idx, tdoc.doc_id, '; '.join(failures[:6])),
                          copy_index=idx, failures=failures)


def issue_copy(reg: Registry, key: IssuerKey, tdoc: TracedDocument, label: str, *, manifest_meta=True,
               a11y='none', bits=None, source=None, release_gate='auto', profile='default', browser=None):
    """Issue one HTML copy. With `source` (the original FontSource) the copy is checked before it is returned
    (fidelity.release_check against the original font; `release_gate` auto = Chromium: line breaking and
    pixels; 'ft' = explicit FreeType-only opt-out with the static line-break check) and refused with
    FidelityFailure when it fails: the line-break check runs first on the document, so a document whose
    lines Chromium breaks differently never registers a copy. Without `source` the copy is
    returned unchecked and labelled NOT GATED (lab use)."""
    require_issuer(reg, key, tdoc.issuer_id)
    if source is not None and release_gate != 'ft':
        _check_source(tdoc, source)
        from shield.core import fidelity
        from shield.core.builder import strip_hinting
        own = browser is None
        br = fidelity.open_browser() if own else browser
        try:
            lb = fidelity.linebreak_check(tdoc, tdoc.encode(np.zeros(tdoc.n, int)), reference=strip_hinting(source.data),
                                          browser=br, size_px=tdoc.params.size_px, line_height=tdoc.params.line_height)
            if not lb.passed:
                raise FidelityFailure('HTML copies of document %s are refused: Chromium breaks the protected lines '
                                      'differently from the original (REMEDIATION-LOG F-005/R-001): %s; PDF copies are '
                                      'not affected' % (tdoc.doc_id, '; '.join(lb.failures[:2])),
                                      line_break=lb.stats.get('differing'))
            browser = br if not own else None
        finally:
            if own:
                br.__exit__(None, None, None)
    elif source is not None:
        _check_source(tdoc, source)
        risks = tdoc.line_break_risk_positions()
        if risks:
            from shield.core.linebreak import summarise
            raise FidelityFailure('HTML copies of document %s are refused: browser line breaking may differ from '
                                  'the original at %d position(s): %s (REMEDIATION-LOG F-005); PDF copies are not '
                                  'affected' % (tdoc.doc_id, len(risks), summarise([r[1:] for r in risks], 6)),
                                  line_break_risks=len(risks))
    idx, nonce = reg.new_copy(tdoc.doc_id, label)
    bits = copy_bits(key, tdoc, idx, nonce) if bits is None else bits
    texts = tdoc.encode(bits, rng=drbg(key.master, 'copy-homophones', tdoc.doc_id, idx, nonce))
    page = shtml.page(tdoc, texts, size_px=tdoc.params.size_px, width_px=tdoc.params.width_px,
                      line_height=tdoc.params.line_height, a11y=a11y)
    if manifest_meta:
        body = {'v': 1, 'kind': 'shield-trace-copy', 'doc_id': tdoc.doc_id, 'issuer_id': tdoc.issuer_id,
                'copy_tag': copy_tag(key, tdoc.doc_id, idx, nonce)}
        sig = base64.b64encode(key.sign(license_core.canonical(body))).decode()
        meta = base64.b64encode(json.dumps(dict(body, signature=sig)).encode()).decode()
        page = page.replace('<head>', '<head><meta name="shield-trace" content="%s">' % meta, 1)
    gate = GATE_STATUS
    if source is not None:
        from shield.core import fidelity
        from shield.core.builder import strip_hinting
        widths = () if release_gate == 'ft' else fidelity.RELEASE_WIDTHS
        try:
            g = fidelity.release_check(tdoc, texts, reference=strip_hinting(source.data), profile=profile,
                                       chromium_widths=widths, browser=browser)
        except ShieldError:
            reg.refuse_copy(tdoc.doc_id, idx)
            raise
        except Exception as exc:
            reg.refuse_copy(tdoc.doc_id, idx)
            raise FidelityFailure('the Chromium release check could not run (%s: %s); install Chromium for '
                                  'playwright, or pass release_gate="ft" (CLI --release-gate ft)'
                                  % (type(exc).__name__, str(exc)[:200])) from None
        if not g.passed:
            _refused(reg, tdoc, idx, 'HTML', g.failures)
        gate = {'status': 'passed', 'engines': 'FreeType + line breaking' + (' + Chromium %s px' % '/'.join(
            map(str, widths)) if widths else ''), 'profile': profile, 'font_sha256': g.stats['font_sha256'],
            'codes_sha256': g.stats['codes_sha256']}
    return {'copy_index': idx, 'label': label, 'html': page, 'bits': bits, 'codes': texts, 'gate': gate}


# ------------------------------------------------------------------------------------------- extraction
def read_manifest(page_html: str):
    import re
    m = re.search(r'<meta name="shield-trace" content="([^"]+)"', page_html)
    if not m:
        return None
    try:
        return json.loads(base64.b64decode(m.group(1)))
    except Exception:
        return {'error': 'unreadable manifest'}


def extract_vector(page_html: str, tdoc: TracedDocument):
    """Exact per-position evidence from the code points of an HTML copy (NaN = position not observed)."""
    from shield.lab.attacks import protected_runs, resolve_controls
    obs = []                                   # (sid, v) per observed unit
    for run in protected_runs(page_html):
        cur = []
        for ch in resolve_controls(run):
            g = tdoc.code_to_glyph.get(ord(ch))
            if g is None:
                cur = []
                continue
            cur.append(g)
            if tdoc.glyph_adv.get(g, 0) > 0:
                k = tdoc.chain_of.get(tuple(cur))
                if k is not None:
                    obs.append((k[0], k[1]))
                cur = []
    return _aligned_llr(obs, tdoc)


def _aligned_llr(obs, tdoc):
    """Exact LLRs for the observed (symbol, variant) units aligned to document positions by symbol id."""
    from shield.trace.align import matching_blocks
    llr = np.full(tdoc.n, np.nan)
    matched = 0
    for a, b, size in matching_blocks([s for s, _ in obs], tdoc.pos_sid):
        v = np.fromiter((obs[a + k][1] for k in range(size)), np.int8, size)
        llr[b:b + size] = np.where(v == 1, LLR_VECTOR, -LLR_VECTOR)
        matched += size
    return llr, {'units_read': len(obs), 'positions_matched': matched}


# ------------------------------------------------------------------------------------------- verification
CAVEATS = [
    'A positive result identifies a registered copy, not a person: copies can be forwarded, lost or stolen.',
    'False-accusation bounds assume the codeword of an innocent copy is independent of the evidence, which '
    'holds when the issuer master key is secret.',
    'Vector marks are removed by anyone who re-encodes the text or replaces the font, and one recipient can '
    'strip the glyph marks from their own copy automatically in seconds (REMEDIATION-LOG F-002); their '
    'absence proves nothing.',
]

PAYLOAD_DECISION = 'copy indicated (payload mode, identification only - not accusation-grade)'
INTEGRITY_EPS = 1e-9       # bound on flagging an unaltered, exactly read copy as altered (Bernstein)


def verify(reg: Registry, key: IssuerKey, tdoc: TracedDocument, llr, *, alpha=1e-6, top=5,
           manifest=None, channel='vector', layout_llr=None):
    """Score every registered copy. `llr`: glyph-channel evidence (or None), `layout_llr`: PDF layout slots."""
    from shield.trace import layout
    alpha = check_alpha(alpha)
    require_issuer(reg, key, tdoc.issuer_id)
    try:
        llr = np.full(tdoc.n, np.nan) if llr is None or not tdoc.glyph_marks else np.asarray(llr, float).ravel()
        lay = None if layout_llr is None else np.asarray(layout_llr, float).ravel()
    except (TypeError, ValueError) as exc:
        raise MalformedEvidence('evidence is not a list of numbers (%s)' % exc) from None
    if llr.shape != (tdoc.n,):
        raise MalformedEvidence('glyph evidence has %d positions, the document has %d' % (llr.size, tdoc.n))
    if lay is not None:
        n_slots = len(layout.slots(tdoc))
        if lay.size != n_slots:
            raise MalformedEvidence('layout evidence has %d slots, the document has %d' % (lay.size, n_slots))
    observed = int(np.sum(~np.isnan(llr))) + (0 if lay is None else int(np.sum(~np.isnan(lay))))
    records = reg.copy_records(tdoc.doc_id, include_refused=False)   # refused at issue: never delivered
    copies = [(i, lab) for i, lab, _n in records]
    nonce_of = {i: n for i, _lab, n in records}
    rep = {'doc_id': tdoc.doc_id, 'issuer_id': tdoc.issuer_id, 'channel': channel, 'code_mode': tdoc.code_mode,
           'positions_total': tdoc.n if tdoc.glyph_marks else 0,
           'positions_observed': int(np.sum(~np.isnan(llr))), 'evidence_items_observed': observed,
           'registered_copies': len(copies),
           'refused_copies_excluded': len(reg.copy_records(tdoc.doc_id)) - len(copies),
           'alpha_familywise': alpha, 'caveats': CAVEATS, 'time': time.strftime('%Y-%m-%dT%H:%M:%S')}
    if manifest is not None:
        rep['manifest'] = check_manifest(reg, key, manifest, doc_id=tdoc.doc_id)
    if lay is not None:
        rep['layout_slots_total'] = int(len(lay))
        rep['layout_slots_observed'] = int(np.sum(~np.isnan(lay)))
    if not copies or observed == 0:
        rep['decision'] = 'insufficient evidence'
        rep['reason'] = 'no registered copies' if not copies else 'no mark positions observed'
        return rep
    yhat = codes.soft_bits(llr)
    if tdoc.code_mode == 'payload' and tdoc.glyph_marks:
        # Payload codewords of one document are strongly correlated (they differ only through the copy
        # index bits), so the per-copy Bernstein bound does not apply. The decision rests on the decoded
        # payload: a 32-bit keyed MAC + registry consistency (a payload that was never issued verifies with
        # probability ~2^-32 per decode without the key; CRC-32 was affine and let three colluders forge an
        # innocent copy, REMEDIATION-LOG C-01).
        got, strength = codes.payload_decode(key.master, tdoc.doc_id, llr)
        rep['payload'] = {'decoded': got is not None, 'mean_abs_soft_metric': round(strength, 3)}
        idx = None
        if got is not None:
            idx = got & 0xFFFFFF
            ok = idx in nonce_of and got == _payload_of(key, tdoc.doc_id, idx, nonce_of[idx])
            rep['payload'].update(copy_index=idx if ok else None, consistent=ok,
                                  forgery_bound_per_decode=2.0 ** -32)
            if not ok:
                # A MAC-valid payload of this document that this registry does not hold: the index was issued
                # by another registry state (restored backup, second instance) or the record was lost.
                rep['payload']['registry_mismatch'] = True
                rep['reason'] = ('the file carries a valid payload of this document for copy %d, but this registry '
                                 'holds no matching issuance (restored from an older backup, issued by another '
                                 'registry instance, or the record was deleted); no identification' % idx)
                idx = None
        # Identification only: payload mode is never accusation-grade (no statistical bound, no collusion
        # resistance); the copy is reported under 'indicated', 'accused' stays empty (REMEDIATION-LOG F-004).
        rep['accused'] = []
        if idx is None:
            rep['decision'] = 'insufficient evidence'
            rep['indicated'] = []
        else:
            rep['decision'] = PAYLOAD_DECISION
            rep['indicated'] = [{'copy_index': idx, 'label': dict(copies)[idx], 'basis': 'payload MAC-32 (keyed)',
                                 'forgery_probability_per_decode': 2.0 ** -32,
                                 'assumption': 'issuer key secret (HMAC-SHA-256 as a PRF); no collusion resistance: '
                                               'a coalition can erase the payload but not forge another copy; not '
                                               'accusation-grade'}]
        _manifest_agreement(rep, tdoc, rep['indicated'])
        return rep
    # One test per channel that carries evidence, plus the pooled test when there are several. Each test runs
    # at eps / k (union bound: an innocent copy is accused by any test with probability <= eps). Pooling alone
    # let a channel that carries no information (e.g. glyph marks normalised by the holder) drown an intact
    # second channel (REMEDIATION-LOG F-002: layout z 15.6 alone, 4.8-6.3 pooled, below threshold).
    chans = []
    if tdoc.glyph_marks:
        chans.append(('glyph', yhat, codes.biases(key.master, tdoc.doc_id, tdoc.n, tdoc.params.tardos_t,
                                                  'balanced' if tdoc.code_mode == 'balanced' else 'tardos'),
                      np.stack([copy_bits(key, tdoc, i, nonce_of[i]) for i, _ in copies]).astype(float)))
    if lay is not None and len(lay):
        chans.append(('layout', codes.soft_bits(lay), layout.biases(key, tdoc, len(lay)),
                      np.stack([layout.copy_bits(key, tdoc, i, len(lay), nonce_of[i])
                                for i, _ in copies]).astype(float)))
    if not chans:
        rep['decision'] = 'insufficient evidence'
        rep['reason'] = 'no channel carries marks'
        return rep
    live = [c for c in chans if float(np.dot(c[1], c[1])) > 0]
    tests = list(live)
    if len(live) > 1:
        tests.append(('pooled', np.concatenate([c[1] for c in live]), np.concatenate([c[2] for c in live]),
                      np.concatenate([c[3] for c in live], axis=1)))
    if not tests:                                   # every observed item is uninformative (yhat = 0)
        tests = [('pooled', np.concatenate([c[1] for c in chans]), np.concatenate([c[2] for c in chans]),
                  np.concatenate([c[3] for c in chans], axis=1))]
    eps = alpha / len(copies)
    eps_t = eps / len(tests)
    res = []
    for name, y, p, X in tests:
        S = codes.scores(y, X, p)
        V, M = codes.null_parameters(y, p)
        res.append({'name': name, 'S': S, 'V': V, 'M': M, 'thr': codes.threshold(V, M, eps_t), 'y': y, 'p': p})
    acc_mask = np.zeros(len(copies), bool)
    for t in res:
        acc_mask |= t['S'] >= t['thr']
    k = len(res)
    main = res[-1]                                  # the pooled test (or the only test)
    # Bonferroni-adjusted per-copy bound: k x the smallest per-test Bernstein bound.
    bounds = np.array([min(1.0, k * min(codes.bernstein_bound(float(t['S'][j]), t['V'], t['M']) for t in res))
                       for j in range(len(copies))])
    order = np.lexsort((-main['S'], bounds))
    labels = dict(copies)
    cands = []
    for j in order[:top]:
        idx = copies[j][0]
        b = float(bounds[j])
        c = {'copy_index': idx, 'label': labels[idx], 'score': round(float(main['S'][j]), 2),
             'z': round(float(main['S'][j]) / max(1e-9, main['V'] ** 0.5), 2), 'bound_per_copy': b,
             'bound_familywise': min(1.0, b * len(copies)),
             'gaussian_p': codes.gaussian_p(float(main['S'][j]), main['V']), 'accused': bool(acc_mask[j])}
        if k > 1:
            c['z_by_test'] = {t['name']: round(float(t['S'][j]) / max(1e-9, t['V'] ** 0.5), 2) for t in res}
        cands.append(c)
    rep['evidence'] = {'V': round(main['V'], 2), 'M': round(main['M'], 3), 'threshold': round(main['thr'], 2),
                       'per_copy_eps': eps, 'mean_abs_yhat': round(float(np.abs(main['y']).sum() / observed), 4)}
    if k > 1:
        rep['evidence']['tests'] = [{'test': t['name'], 'V': round(t['V'], 2), 'M': round(t['M'], 3),
                                     'threshold': round(t['thr'], 2), 'per_copy_eps': eps_t} for t in res]
    rep['candidates'] = cands
    accused = [c for c in cands if c['accused']]
    accused += [{'copy_index': copies[j][0], 'label': labels[copies[j][0]], 'score': round(float(main['S'][j]), 2)}
                for j in order[top:] if acc_mask[j]]
    rep['accused'] = accused
    rep['integrity'] = _integrity(res, channel, lay)
    if not accused:
        rep['decision'] = 'insufficient evidence'
    elif len(accused) == 1:
        rep['decision'] = 'copy identified'
    else:
        rep['decision'] = 'several copies identified (collusion or mixed evidence)'
    _manifest_agreement(rep, tdoc, accused)
    return rep


def _integrity(res, channel, lay):
    """Were the marks of a channel altered? Assessed for exact (vector) evidence only.

    An unaltered issued copy read exactly (yhat_i = r_i (2 X_i - 1)) has an own score with mean
    E = sum 2 r_i sigma_i and a Bernstein lower tail with variance sum r_i^2 (1 - 4 sigma_i^2) and the same range
    M as the null. If even E minus that tail (bound INTEGRITY_EPS) clears the accusation threshold and no copy
    reaches it, the evidence cannot be an unaltered issued copy: the marks were altered (normalised or
    randomised by the holder, mixed from many copies, edited) or the file was not issued from this registry.
    The flag accuses no one and never changes the decision. Raster evidence is not assessed (its soft bits are
    not exact reads)."""
    out = []
    for t in res:
        if t['name'] == 'pooled' and len(res) > 1:
            continue
        item = {'channel': t['name'], 'assessed': channel == 'vector'}
        if channel != 'vector':
            out.append(item)
            continue
        r = np.abs(t['y'])
        sig = np.sqrt(t['p'] * (1 - t['p']))
        E = float(np.sum(2 * r * sig))
        var_own = float(np.sum(r * r * (1 - 4 * sig * sig)))
        dev = codes.threshold(var_own, t['M'], INTEGRITY_EPS) if var_own > 0 else 0.0
        lower = E - dev
        best = float(np.max(t['S'])) if len(t['S']) else 0.0
        item.update({'expected_own_score_if_unaltered': round(E, 2), 'lower_bound_own_score': round(lower, 2),
                     'threshold': round(t['thr'], 2), 'best_score': round(best, 2),
                     'marks_altered': bool(lower >= t['thr'] and best < t['thr'])})
        if t['name'] in ('layout', 'pooled') and lay is not None and len(lay):
            obs = ~np.isnan(lay)
            item['slots_matching_neither_spacing'] = int(np.sum(obs & (np.nan_to_num(lay) == 0)))
            item['slots_observed'] = int(np.sum(obs))
        out.append(item)
    return out


def _manifest_agreement(rep, tdoc, accused):
    """A manifest is a hint; one copied from another copy (or another document of the same issuer, whose copy
    indices are numbered independently) must not be mistaken for agreement with the marks."""
    m = rep.get('manifest')
    if not m or not m.get('valid'):
        return
    if m.get('doc_id') != tdoc.doc_id:
        m['other_document'] = True
        m['agrees_with_marks'] = False
        return
    if 'copy_index' in m:
        m['agrees_with_marks'] = (None if not accused else
                                  bool(len(accused) == 1 and accused[0]['copy_index'] == m['copy_index']))


def check_manifest(reg: Registry, key: IssuerKey, manifest: dict, doc_id: str | None = None):
    """Signature and copy record of an embedded manifest. With `doc_id` (the document being verified), a
    manifest of another document is reported as not applicable (`applies` False, `other_document` True)."""
    if not isinstance(manifest, dict) or 'signature' not in manifest:
        return {'present': bool(manifest), 'valid': False, 'applies': False}
    body = {k: v for k, v in manifest.items() if k != 'signature'}
    pub = reg.issuer_public_key(body.get('issuer_id'))
    try:
        ok = bool(pub) and license_core.verify(license_core.canonical(body), base64.b64decode(manifest['signature']), pub)
    except Exception:
        ok = False
    out = {'present': True, 'valid': ok, 'doc_id': body.get('doc_id')}
    if ok and body.get('doc_id'):
        for idx, _lab, nonce in reg.copy_records(body['doc_id']):
            if hmac.compare_digest(copy_tag(key, body['doc_id'], idx, nonce), str(body.get('copy_tag', ''))):
                out['copy_index'] = idx
        if 'copy_index' not in out and body.get('copy_tag'):
            out['copy_unknown'] = True      # signed by this issuer, but no record here (restore / other instance)
    if doc_id is not None:
        out['applies'] = bool(ok and body.get('doc_id') == doc_id)
        if ok and body.get('doc_id') != doc_id:
            out['other_document'] = True
            out['agrees_with_marks'] = False
    return out


SENSITIVE_NOTE = ('DETAILED DIAGNOSTICS - SENSITIVE, issuer/operator only: candidate scores, thresholds and integrity '
                  'diagnostics let whoever reads them steer fabricated evidence towards any copy (REMEDIATION-LOG R-003). '
                  'Never return them to evidence submitters or other untrusted parties.')


def summary(rep: dict) -> dict:
    """The coarse verification result: decision, the copy accused or indicated, the family-wise bound, the
    observation counts, manifest warnings and the caveats. No score, z, threshold, per-copy bound, candidate list
    or integrity diagnostic: repeated queries that return those reconstruct codewords (REMEDIATION-LOG R-003)."""
    out = {k: rep[k] for k in ('doc_id', 'issuer_id', 'channel', 'code_mode', 'decision', 'alpha_familywise',
                               'registered_copies', 'positions_observed', 'positions_total', 'time') if k in rep}
    out['accused'] = [{'copy_index': a['copy_index'], 'label': a['label']} for a in rep.get('accused', [])]
    if 'indicated' in rep:
        out['indicated'] = [{'copy_index': a['copy_index'], 'label': a['label'], 'basis': a.get('basis'),
                             'forgery_probability_per_decode': a.get('forgery_probability_per_decode')}
                            for a in rep['indicated']]
    if 'manifest' in rep:
        m = rep['manifest']
        out['manifest'] = {k: m[k] for k in ('present', 'valid', 'applies', 'doc_id', 'copy_index', 'other_document', 'copy_unknown', 'agrees_with_marks')
                           if k in m}
    out['marks_altered'] = any(i.get('marks_altered') for i in rep.get('integrity', []))
    out['caveats'] = rep.get('caveats', [])
    out['detail'] = 'withheld (operator flag: report_text(detail=True), CLI --detail)'
    return out


def report_text(rep: dict, detail: bool = False) -> str:
    """Human-readable report. Default: the coarse result (summary). `detail=True` adds candidate scores,
    thresholds and integrity diagnostics: operator-only, see SENSITIVE_NOTE."""
    if not detail:
        s = summary(rep)
        lines = ['VFE Shield Trace - verification result', '=' * 39,
                 'Document: %s (issuer %s)' % (s['doc_id'], s['issuer_id']),
                 'Channel: %s, code mode: %s' % (s.get('channel'), s.get('code_mode')),
                 'Registered copies: %d; mark positions observed: %d of %d'
                 % (s.get('registered_copies', 0), s.get('positions_observed', 0), s.get('positions_total', 0)),
                 'Decision: %s' % s['decision'].upper(),
                 'Family-wise false-accusation bound: %.0e' % s['alpha_familywise']]
        for a in s['accused']:
            lines.append('  ACCUSED: copy %d %s' % (a['copy_index'], a['label']))
        for a in s.get('indicated', []):
            lines.append('  copy %d %s indicated (basis: %s; forgery probability %.1e per decode; NOT an accusation)'
                         % (a['copy_index'], a['label'], a['basis'], a['forgery_probability_per_decode'] or 0))
        m = s.get('manifest') or {}
        if m.get('other_document'):
            lines.append('WARNING: the embedded manifest belongs to another document; the decision rests on the marks.')
        elif m.get('copy_unknown'):
            lines.append('WARNING: the embedded manifest names a copy that this registry does not hold.')
        elif m.get('agrees_with_marks') is False:
            lines.append('WARNING: the embedded manifest names a different copy than the marks; the decision rests on '
                         'the marks only.')
        if s['marks_altered']:
            lines.append('INTEGRITY: the marks in this file were altered or removed, or the file was not issued from '
                         'this registry. This identifies no one.')
        lines.append('Scores, candidates and diagnostics: withheld (operator flag --detail).')
        lines.append('')
        lines += ['Note: ' + c for c in s['caveats']]
        return '\n'.join(lines)
    lines = ['VFE Shield Trace - forensic verification report', SENSITIVE_NOTE, '=' * 48,
             'Document: %s (issuer %s)' % (rep['doc_id'], rep['issuer_id']),
             'Channel: %s, code mode: %s' % (rep['channel'], rep['code_mode']),
             'Glyph mark positions observed: %d of %d' % (rep['positions_observed'], rep['positions_total'])
             + ('; layout slots observed: %d of %d' % (rep['layout_slots_observed'], rep['layout_slots_total'])
                if 'layout_slots_total' in rep else ''),
             'Registered copies scored: %d' % rep['registered_copies'],
             'Decision: %s' % rep['decision'].upper()]
    if 'evidence' in rep:
        e = rep['evidence']
        lines.append('Accusation threshold (family-wise false-accusation bound %.0e): score >= %.1f'
                     % (rep['alpha_familywise'], e['threshold']))
        lines.append('Top candidates:')
        for c in rep['candidates']:
            lines.append('  copy %-5d %-24s score %9.1f  z %6.1f  bound(per copy) %.2e  %s'
                         % (c['copy_index'], c['label'][:24], c['score'], c['z'], c['bound_per_copy'],
                            'ACCUSED' if c['accused'] else ''))
    for it in rep.get('integrity', []):
        if it.get('marks_altered'):
            lines.append('INTEGRITY (%s channel): an unaltered issued copy read this completely would score >= %.1f '
                         '(bound %.0e), but no copy reaches %.1f. The %s marks in this file were altered or removed '
                         '(normalised or randomised by the holder, mixed from several copies, edited) or the file '
                         'was not issued from this registry. This identifies no one.'
                         % (it['channel'], it['lower_bound_own_score'], INTEGRITY_EPS, it['threshold'], it['channel']))
        if it.get('slots_matching_neither_spacing'):
            lines.append('Layout: %d of %d observed slots match neither the bit-0 nor the bit-1 spacing (0 expected '
                         'for an unaltered vector copy).' % (it['slots_matching_neither_spacing'], it['slots_observed']))
    if 'payload' in rep:
        lines.append('Payload: %s' % rep['payload'])
        for a in rep.get('indicated', []):
            lines.append('  copy %d %s indicated (basis: %s; forgery probability %.1e per decode; NOT an accusation)'
                         % (a['copy_index'], a['label'], a['basis'], a['forgery_probability_per_decode']))
        if rep['payload'].get('registry_mismatch'):
            lines.append('WARNING: ' + rep.get('reason', 'payload does not match this registry'))
        lines.append('Payload mode has no collusion resistance: a coalition can erase the payload, and the decision '
                     'rests on the secrecy of the issuer key (forgery probability 2^-32 per decode).')
        for a in rep.get('accused', []):
            lines.append('  copy %d %s (basis: %s)' % (a['copy_index'], a['label'], a.get('basis')))
    if 'manifest' in rep:
        lines.append('Embedded manifest: %s (hint only; strippable and copyable)' % rep['manifest'])
        if rep['manifest'].get('other_document'):
            lines.append('WARNING: the embedded manifest belongs to another document (%s); the decision above '
                         'rests on the marks only.' % rep['manifest'].get('doc_id'))
        elif rep['manifest'].get('copy_unknown'):
            lines.append('WARNING: the embedded manifest is validly signed by this issuer but names a copy that this '
                         'registry does not hold (registry restored from an older backup, or the copy was issued by '
                         'another registry instance).')
        elif rep['manifest'].get('agrees_with_marks') is False:
            lines.append('WARNING: the embedded manifest names a different copy than the marks; the decision '
                         'above rests on the marks only.')
    lines.append('')
    lines += ['Note: ' + c for c in rep['caveats']]
    return '\n'.join(lines)


# ------------------------------------------------------------------------------------------- PDF copies
def pdf_options(tdoc):
    from shield.core.pdf import PdfLayoutOptions
    return PdfLayoutOptions()


def issue_copy_pdf(reg: Registry, key: IssuerKey, tdoc: TracedDocument, label: str, *, manifest_meta=True,
                   bits=None, options=None, source=None, profile='default'):
    """Issue one PDF copy. With `source` the written PDF is checked (fidelity.pdf_check: MuPDF rendering against
    the original font laid out by the same writer, text layer) and refused with FidelityFailure when it fails;
    browser line breaking does not apply to a PDF. Without `source` it is returned unchecked (NOT GATED)."""
    from shield.core.pdf import write_pdf
    require_issuer(reg, key, tdoc.issuer_id)
    if source is not None:
        _check_source(tdoc, source)
    idx, nonce = reg.new_copy(tdoc.doc_id, label)
    bits = copy_bits(key, tdoc, idx, nonce) if bits is None else bits
    meta = None
    if manifest_meta:
        body = {'v': 1, 'kind': 'shield-trace-copy', 'doc_id': tdoc.doc_id, 'issuer_id': tdoc.issuer_id,
                'copy_tag': copy_tag(key, tdoc.doc_id, idx, nonce)}
        sig = base64.b64encode(key.sign(license_core.canonical(body))).decode()
        meta = {'ShieldTrace': base64.b64encode(json.dumps(dict(body, signature=sig)).encode()).decode()}
    from shield.trace import layout
    o = layout.options_for(tdoc, options)
    lbits = layout.copy_bits(key, tdoc, idx, nonce=nonce) if o.word_shift_pt else None
    res = write_pdf(tdoc, bits, options=o, meta=meta, layout_bits=lbits)
    gate = GATE_STATUS
    if source is not None:
        from shield.core import fidelity
        from shield.core.builder import strip_hinting
        try:
            g = fidelity.pdf_check(tdoc, res, reference=strip_hinting(source.data), options=o, layout_bits=lbits,
                                   profile=profile)
        except BaseException:
            reg.refuse_copy(tdoc.doc_id, idx)
            raise
        if not g.passed:
            _refused(reg, tdoc, idx, 'PDF', g.failures)
        gate = {'status': 'passed', 'engines': 'MuPDF %s dpi + text layer' % '/'.join(map(str, g.stats['dpis'])),
                'profile': profile, 'pdf_sha256': g.stats['pdf_sha256']}
    return {'copy_index': idx, 'label': label, 'pdf': res.data, 'layout': res, 'bits': bits, 'layout_bits': lbits,
            'gate': gate}


def read_manifest_pdf(pdf_bytes: bytes):
    import re
    m = re.search(rb'/ShieldTrace\s*<FEFF([0-9A-Fa-f]+)>', pdf_bytes)
    if not m:
        return None
    try:
        txt = bytes.fromhex(m.group(1).decode()).decode('utf-16-be')
        return json.loads(base64.b64decode(txt))
    except Exception:
        return {'error': 'unreadable manifest'}


def extract_vector_pdf(pdf_bytes: bytes, tdoc: TracedDocument):
    """Exact per-position evidence from the glyph ids drawn in a PDF copy."""
    import pymupdf
    doc = pymupdf.open(stream=pdf_bytes, filetype='pdf')
    obs = []
    for page in doc:
        for span in page.get_texttrace():
            cur = []
            for ch in span.get('chars', ()):
                gid = ch[1]
                g = gid - 2
                if g not in tdoc.glyph_adv:
                    cur = []
                    continue
                cur.append(g)
                if tdoc.glyph_adv[g] > 0:
                    k = tdoc.chain_of.get(tuple(cur))
                    if k is not None:
                        obs.append((k[0], k[1]))
                    cur = []
    return _aligned_llr(obs, tdoc)
