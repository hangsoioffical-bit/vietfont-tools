# VFE Shield - remediation log (Agent C)

Worktree `VFE_shield_fix`, branch `research/shield-fix-1012`, starting from implementation checkpoint `c8168fe`.
Format per item: id, source (red team `F-NNN` or own review `C-NN`), verdict, root cause, fix, evidence before /
after, residual risk, how to retest. Bulky artefacts and probe scripts live in
`VFE_shield_data/remediation/` (not in the repo).

Environment: Windows 11 Pro, Python 3.12.10, fontTools 4.68.0, uharfbuzz 0.57.0, numpy 2.5.3, OpenCV 5.0.0,
headless Chromium via playwright. The host was shared with other agents during every run: wall-clock times
below are under load and only indicative.

## 0. Baseline (Phase 0, on `c8168fe`)

### 0.1 Test suite
`python -m pytest tests/test_shield_core.py tests/test_shield_trace.py -q`: **34 passed, 0 failed, 408 s**
(log `remediation/logs/baseline_pytest.txt`). Slowest: CLI round trip 60 s, raster screenshot decode 59 s,
deferred-a11y Chromium 38 s, protect fuzz 38 s, remap strict gate 31 s.

### 0.2 CLI end to end (`remediation/e2e_baseline.py`, results `remediation/e2e_baseline/e2e_baseline.json`)
Three dev fonts: literata (TTF, variable), hk-grotesk (CFF), xanh-mono (TTF mono). Text: the self-written news
+ tech + dialogue sets (~450 words). For each font: `protect` HTML in remap/unit/fragment and PDF in unit/fragment
(gate on, default profile); `register` (unit, Tardos, weight 0.001 em, layout 0.25 pt); 4 HTML + 2 PDF copies;
`detect --verify` on an HTML copy, a PDF copy, a Chromium screenshot (DPR 1.25) and a 150 dpi MuPDF render of a
PDF page (`--kind scan`).

| font | protect remap / unit / fragment (s, incl. intake + gate) | WOFF2 bytes r / u / f | detect html / pdf / screenshot / scan |
|---|---|---|---|
| literata | 51.1 / 31.3 / 35.1 | 18,648 / 9,560 / 20,772 | identified (0.6 s) / identified (1.8 s) / identified z 26.9 (16 s) / identified z 29.6 (22 s) |
| hk-grotesk | 8.0 / 8.2 / 11.6 | 14,608 / 8,680 / 20,676 | identified / identified / identified z 23.0 (36 s) / identified z 29.4 (52 s) |
| xanh-mono | 5.7 / 8.6 / 9.4 | 13,472 / 6,452 / 15,608 | identified / identified / identified z 25.7 (95 s) / identified z 29.7 (36 s) |

Every step returned exit code 0, every gate passed, every detection named the right copy (second candidate
z <= 2.4). Observations:
* CLI `protect` time is dominated by intake (variable-font instancing with overlap removal, ~25 s for literata)
  and the FT gate (~5-8 s for 3 sizes); `protect()` itself took 0.2-3.5 s (fragment plan 2.5-3.2 s for 126
  symbols, i.e. ~20-25 ms/symbol under load, vs. ~10 ms in EXPERIMENT-LOG C4).
* Raster decode took 16-95 s per image under load (INTEGRATION.md says ~5-20 s on one core).
* `issue` via the CLI costs 1.0-1.7 s per copy (registry load + WOFF2 re-compression per process); in-process
  `issue_copy` caches the WOFF2.
* These runs overlapped with my own probes; the trace-module edits of C-01/C-03/C-05 were being written while
  the run was in progress, so the run is a functional baseline (decisions), not a code-exact one. The same
  script re-run on the final code is in section 2.

### 0.3 Own review: weaknesses found by reading the code (fixed ones have an entry in section 1)
| id | area | finding | status |
|---|---|---|---|
| C-01 | Trace payload mode | three colluders can frame an innocent copy (XOR of codewords; CRC-32 framing is affine) | **fixed** (keyed MAC) |
| C-02 | fidelity gate | FT gate checked all criteria on the max-blur size only | **fixed** (every size) |
| C-03 | Trace vector decode | `difflib` alignment is ~quadratic: 14,000 positions 17 s, 56,000 > 270 s | **fixed** (anchored alignment) |
| C-04 | HTML partial protection | `rewrite()` HTML-escaped `<script>`/`<style>` contents and dropped CDATA sections | **fixed** |
| C-05 | Trace manifest | a valid manifest of another document was compared by copy index (indices are per document) | **fixed** |
| C-06 | HTML deferred a11y | `a11y='deferred'` without a key raised a bare TypeError | **fixed** (ShieldError) |
| C-07 | Trace verify | evidence of the wrong length / alpha outside (0, 1) crashed with numpy errors | **fixed** (TraceError) |
| O-01 | claims | the served font names its base font (copyright, designer, vendor, version strings; copied OS/2/hhea metrics) | claim narrowed (KNOWN-LIMITATIONS 1) |
| O-02 | Core | glyph order: remap keeps the source glyph order (often alphabetical); unit/fragment use first-occurrence order | not fixed (no new information beyond the page itself for unit/fragment; remap is L0-only by design) |
| O-03 | Core, T6 | no time budget: up to 20,000 distinct symbols x 10-25 ms fragment time = minutes per request | mitigated: optional `ProtectOptions.max_seconds` (LimitExceeded); default stays unlimited, services must set it or run their own timeout |
| O-04 | registry | `add_copy` takes MAX(copy_index)+1 then inserts: concurrent issuers collide (sqlite IntegrityError). Probe (`remediation/probe_registry_race.py`, 8 threads x 40 issues, separate connections): 29/320 issues failed with IntegrityError (loud, no duplicate index) | fixed: `BEGIN IMMEDIATE` around read+insert and a 60 s busy timeout; after: 320/320 issued, contiguous, 0 errors (2 runs, `logs/probe_registry_race_after.txt`); test `test_o04_concurrent_add_copy_is_serialised` |
| O-05 | text plan | the whole paragraph is shaped as script Latn; mixed-script runs (Greek, Cyrillic) may shape differently from a browser's per-run itemisation | open (gate shares the assumption) |
| O-06 | maintainability | production vector decoding imports `shield.lab.attacks` (`protected_runs`, `resolve_controls`) | open |
| O-07 | Vision probe | `VariantSet('jitter')` fails on contours with implied on-curve points (`None`) | open (probe only) |
| O-08 | Trace, perf | raster detect of one 1.25x screenshot (literata, loaded host) takes 52.9 s: SIFT registration 15.7 s (`detectAndCompute` 11.2 s on 4 full-resolution images), reference rendering in Chromium 10.7 s, 26 ECC refinements 6.9 s, font re-serialisation 4.2 s (`remediation/logs/profile_raster_literata.txt`) | open: candidate fixes are SIFT on a downscaled copy + full-resolution ECC, and caching the per-document font bytes / reference renders; each changes registration and must be re-measured on the screenshot/scan matrix before merging |

## 1. Fixed items

### C-01 Payload mode: a 3-copy coalition frames an innocent recipient - CONFIRMED (own finding), Critical
* **Root cause.** Payload framing was `payload || CRC-32(payload)`, then a rate-1/2 convolutional code, a keyed
  position permutation and keyed whitening. CRC-32 (zlib, init/xor-out 0xFFFFFFFF) is affine over GF(2), the
  convolutional code is linear, whitening is an XOR: for three payloads a, b, c of the same document,
  `bits(a) ^ bits(b) ^ bits(c) = bits(a ^ b ^ c)` (the issuer/doc prefix and the whitening survive an odd XOR).
  The attack needs no key and no knowledge of which glyph is variant 0 or 1: per position, output the variant
  that occurs an odd number of times among the three copies (the unknown labelling cancels for an odd count).
  Copy indices are small sequential integers, so `a ^ b ^ c` is usually a registered copy. ARCHITECTURE's
  anti-framing table claimed "coalition: no, beyond the bound"; KNOWN-LIMITATIONS only said payload mode has
  "no adversarial bound".
* **Before.** `remediation/probe_payload_xor.py` (literata, unit, 8 copies, colluders 1, 2, 4):
  `decision: copy identified, accused: [(7, 'recipient-07')]` - an innocent copy, decided on "payload CRC-32".
  The same attack in Tardos mode accuses colluders 4 and 2 only (correct; the Bernstein bound holds).
* **Options.** (a) keyed PRP over the framed word; (b) keyed MAC instead of CRC; (c) drop payload decisions.
  (b) is the smallest change with a clear argument: a 32-bit truncated HMAC-SHA-256 under
  `derive(master, 'payload-mac', doc_id)` is not affine, so a combination of issued codewords verifies only if
  the coalition forges a MAC (probability 2^-32 per decoded candidate without the key, also the random-noise
  false-decode rate).
* **Fix.** `codes._check32`, `frame/unframe(..., mac_key)`, `payload_bits/payload_decode` always use the MAC.
  Payload documents registered before this change no longer decode (research code; no production registry).
* **After.** `tests/test_shield_remediation.py::test_c01_*`: the XOR of three payload codewords decodes to nothing
  (3 coalitions), an honest copy still decodes, the old CRC framing is shown to be affine; end to end, the XOR
  coalition's evidence gives "insufficient evidence" and an honest leak is still "copy identified".
* **Residual risk.** Payload mode stays registry-free: its decision rests on one MAC check (2^-32), not on the
  Bernstein bound, and a coalition can still erase the payload (decode failure). Tardos remains the accusation
  mode for coalitions.

### C-02 FT fidelity gate checked only the size with the largest blur - CONFIRMED (own finding), Medium
* **Root cause.** `gate_ft` kept `worst` = the size with the largest `blur_max` and ran `check()` (blur, n64 per
  10k, mean) on that size only; `passes()` did the same. A size with a lower blur but a higher mean or more
  > 64/255 pixels was never checked, so the gate could pass a visible difference.
* **Measured impact.** `remediation/probe_gate_aggregation.py` on 10 dev fonts x unit/fragment (news+tech
  text): 0 of 20 verdicts change - the defect is latent on this sample; it is a correctness fix, not a
  threshold change (profiles G1 unchanged; the gate can only become stricter).
* **Fix.** `fidelity.check_sizes()`: every size must pass every criterion; one message per criterion with the
  worst failing size and the list of failing sizes (failure strings keep their first words, so the report's
  reason counts are unchanged); `passes()` checks every stored size.
* **Test.** `test_c02_gate_fails_if_any_size_fails_any_criterion` (synthetic per-size stats: a 14 px size with
  mean 6/255 and blur 10 next to a 32 px size with blur 30 now fails; it passed before).
* **Retest.** `python -m shield.lab.bench_core --regate` on the full benchmark when the result JSONs are merged.

### C-03 Vector alignment cost grew quadratically with document length - CONFIRMED (own finding), High (H11)
* **Root cause.** `extract_vector`, `extract_vector_pdf` and `layout.extract_vector_pdf` aligned the observed
  unit sequence to the document with `difflib.SequenceMatcher(autojunk=False)`; with ~250 symbol ids and a
  skewed distribution its cost is roughly len(obs) x len(doc) / alphabet.
* **Before** (synthetic Zipf symbol sequences): 3,500 positions 1.2 s, 14,000 positions 17 s, 56,000 positions
  did not finish in 270 s. A 30,000-word book has ~100,000+ positions. INTEGRATION.md stated "< 1 s".
* **Fix.** `shield/trace/align.py`: containment check (byte search) -> unique k-gram anchors (k = 32, 16, 8) ->
  longest increasing chain (patience/LIS) -> block extension -> recursion into gaps; SequenceMatcher only for
  regions with len(a) x len(b) <= 4e6; large regions without unique anchors (very repetitive text) use banded
  SequenceMatcher windows along the diagonal. Symbol ids only, so the false-accusation bound is unaffected.
* **After.** Same matched counts as difflib on every comparable case (sizes 50-3,500: identical, excerpt,
  gap, 1-2% substitutions, swapped halves); 150,000 positions: identical 0.05 s, excerpt 0.03 s, gap 2.0 s,
  1% noise 4.0 s (148,536 of 150,000 matched); repetitive 21,000-position document: identical 0.005 s,
  2% noise 7.7 s (83% matched - evidence lost, never misplaced). Tests `test_c03_*`.
* **Residual.** Very repetitive documents with noise lose some evidence; positions inside repeated passages
  are ambiguous for any aligner (cost is power only, never a false accusation).

### C-04 Partial protection corrupted the publisher's scripts and styles - CONFIRMED (own finding), Medium
* **Root cause.** `_Collector` tokenised `<script>`/`<style>` contents as text and `rewrite()` HTML-escaped all
  unprotected text, turning `a < b && c` into `a &lt; b &amp;&amp; c`; `<![CDATA[...]]>` sections went to
  HTMLParser's default `unknown_decl` and were dropped.
* **Fix.** Raw-text element content (`cdata_elem` set by the parser) is a raw token, re-emitted verbatim;
  `unknown_decl` re-emits `<![...]]>`. The existing test only used a script without `<`/`&`.
* **Test.** `test_c04_rewrite_keeps_script_style_and_cdata_verbatim`.
* **Residual.** Text inside CDATA sections or attributes (`title`, `alt`) of protected elements is not
  protected (it is not a text node); not new, now stated in KNOWN-LIMITATIONS.

### C-05 Manifest of another document was compared by copy index - CONFIRMED (own finding), Low
* **Root cause.** `check_manifest` resolved the copy index inside the manifest's own document; `verify` compared
  that index with the accused index of the document being verified. Copy indices restart at 0 per document,
  so a valid manifest from copy 0 of document A on a copy of document B "agreed with the marks".
* **Fix.** `_manifest_agreement`: a manifest of another document sets `other_document` and
  `agrees_with_marks = False` (also in payload mode, which previously skipped the comparison); the report
  prints a warning. Test `test_c05_manifest_from_another_document_is_flagged`.

### C-06 / C-07 Input validation in the HTML emitter and in verify - CONFIRMED (own findings), Low
* `page()` / `rewrite()` with `a11y='deferred'` and no key raised `TypeError`; unknown a11y modes fell through
  silently. Now `ShieldError`.
* `verify` with evidence of the wrong length crashed in numpy (CLI traceback); layout evidence for a document
  without a layout channel was scored against codewords that were never embedded; `alpha` outside (0, 1)
  raised a math error. Now `TraceError` (exit code 1 in the CLI). Test `test_c07_verify_rejects_malformed_evidence`.

## 2. Red-team findings

### F-001 Fragment (and unit/remap) mode reversed by glyph-cluster composition - CONFIRMED; severity: Critical as a claims issue, not a new technical result; NOT FIXABLE within the fidelity rule -> claims narrowed
* **Reproduction** (`remediation/repro_f001.sh`: the red team's `a02_glyph_compose.py` / `a05_pdf_compose.py`
  copied unchanged to `remediation/rt_scripts/`, `SHIELD_ROOT` = this worktree at `af79328`, outputs in
  `remediation/rt/`; Roboto, 12 paragraphs of *Tắt đèn*, default CLI, gate passed):

  | output | char acc | word acc | attacker time (loaded host) | red team |
  |---|---|---|---|---|
  | HTML remap | 0.9954 | 1.000 | 29.3 s (incl. reference instancing) | 0.9954 / 1.000 / 25 s |
  | HTML unit | 0.9954 | 1.000 | 15.5 s | 0.9954 / 1.000 / 12.9 s |
  | HTML fragment | 0.9954 | 1.000 | 27.2 s | 0.9954 / 1.000 / 8.7 s |
  | PDF unit | 1.000 | 1.000 | 23.8 s | 1.000 / 1.000 / 7.5 s |
  | PDF fragment | 1.000 | 1.000 | 24.4 s | 1.000 / 1.000 / 11.7 s |

  The 0.46% "char errors" are paragraph breaks decoded as spaces. Same 117 distinct units in unit and
  fragment mode: composed fragment units are the unit glyphs.
* **Verdict.** Real and exactly reproduced. Technically it is the L2_compose result Agent A had already
  measured and disclosed (EXPERIMENT-LOG A2, KNOWN-LIMITATIONS §1: ~99.4% for every mode with the base font).
  What the finding adds, and why the severity stands for the claims: (1) INTEGRATION §5 allowed "defeats
  per-glyph font matching (fragment mode)" without saying that composition - the renderer's own operation - is
  not "per-glyph"; (2) the threat model's goal "raise T2's per-document cost" is not met in any meaningful
  sense (seconds, ~200 lines, no OCR); (3) the "without the base font" scenario (L2_bank) is moot because the
  font names its base font (also found independently, O-01).
* **Root cause.** The fidelity rule itself: every unit (or word) must render like the original. Whatever the
  decomposition, an attacker who composes or renders the served glyphs exactly as the browser does and
  matches the result against the (named, public) base font recovers the text. The red team's own retest note
  says the same ("a renderer-level attack ... is expected to keep working for any fix"). The renderer-level
  attack is in fact already measured with a generic model: Tesseract `vie` reads every mode within a fraction
  of a percent of plain text (KNOWN-LIMITATIONS §1, H5), and any decomposition that passes the gate keeps
  the rendering - and hence that result - unchanged. I did not build a segmentation-free font-specific
  decoder; it is not needed to show that no glyph-level fix can help.
* **Options considered and rejected** (none raises the cost of the renderer-level attack, each costs fidelity,
  size or speed):
  1. hide unit boundaries by distributing the advance over pieces ('walk' or random fractions): defeats only
     the segmentation shortcut (a word-level render + Viterbi/DP over base-font letters segments anyway), and
     fails Chromium fidelity because glyph origins are quantised (EXPERIMENT-LOG C3: mean 8-14/255);
  2. per-occurrence random decompositions / shared pieces across letters: the union per unit is still the
     letter; more glyphs, larger font, same recovery;
  3. pieces of letter i+1 carried by glyph i (cross-unit ink): boundary leak gone, but word rendering still
     reads, and cross-origin pieces hit the same quantisation seams as (1);
  4. drop the copyright/designer/vendor strings: OFL condition 2 requires the copyright notice and licence
     to travel with the font; metrics and advances fingerprint the font anyway.
  Building any of these would only break one script's shortcut - the kind of benchmark-specific patch the
  working rules forbid - so none was built.
* **Fix (claims, docs).** KNOWN-LIMITATIONS §1: measured F-001 numbers, a definition of "per-glyph template
  matching" (each glyph alone, Sans-AI decoder class) vs. composition, why it cannot be engineered away,
  "universal decoder table vs. program"; INTEGRATION §5: forbidden claims "stops scrapers that analyse the
  font", "raises the cost for adaptive scrapers"; the allowed fragment-mode claim now names its limits.
* **Recommendation to the research director (product decision, not made here).** Fragment mode costs ~2.2-2.5x
  the unit-mode WOFF2 bytes and ~7-12x its plan time (literata e2e: 20,772 vs 9,560 B, 3.16 vs 0.27 s; Roboto
  F-001: 14,688 vs 5,824 B, 3.96 vs 0.53 s), and fragment-3 alone fails the default gate on 13/51 fonts
  (KNOWN-LIMITATIONS §2, EXPERIMENT-LOG AD2), for protection against single-glyph matchers only. Consider `unit` as the default and fragment as an opt-in
  "anti Sans-AI-decoder" mode, or keep fragment first in Adaptive but state the narrow benefit.
* **Residual risk / scope.** Core = L0 (text layer) + L1 (single-glyph matching) defence. Against any
  attacker who reads the font file and composes or renders: no protection. Retest: `repro_f001.sh` with
  `SHIELD_ROOT` set; plus the red team's cross-font sweep when it lands.

### F-002 One recipient strips all Trace glyph marks from their own copy - CONFIRMED; High; NOT FIXABLE as a removal attack -> scope stated; two general verifier defects found and fixed on the way
* **Reproduction** (`remediation/repro_f002.sh`: the red team's `t03_single_copy_removal.py` unchanged, Roboto,
  12 paragraphs of *Tắt đèn*, 1,877 positions, default TraceParams, `SHIELD_ROOT` = this worktree):

  | family / core | copies | z before | decision after | z after (own) | attack time | visible change (Chromium) |
  |---|---|---|---|---|---|---|
  | weight / unit | 5 | 30.2-31.7 | insufficient evidence 5/5 | -1.9 to 1.6 | 1.1-2.2 s | max 84/255, 378 px > 64 of ~69,700 ink px |
  | yshift / unit | 3 | 29.6-31.0 | insufficient 3/3 | -1.3 to 0.3 | 1.0-1.8 s | max 80/255 |
  | xshift / unit | 3 | 29.1-32.2 | insufficient 3/3 | -0.5 to -0.3 | 1.1-2.1 s | max 80/255 |
  | weight / fragment | 3 | 30.5-32.3 | insufficient 2/3, identified 1/3 | 4.9-7.2 | 26-33 s | max 86/255 |

  Fragment needed `remediation/f002_fragment_lowmem.py` (same algorithm, chunked IoU; the red team's version
  needs 19 GB for the 376 zero-advance pieces). Its naive piece pairing leaves 2.2-2.5% of positions with copy
  bits; that is a weakness of the naive script, not a defence (pairing composed units instead of pieces is the
  obvious next step; not measured).
* **Verdict.** Real. Root cause is the design of the marks: a copy necessarily contains BOTH variants of a
  letter (a letter occurs at positions with bit 0 and with bit 1), so a single holder sees the alternatives
  and can canonicalise them - the marking assumption of fingerprinting codes does not hold for one copy. Even
  with one variant per letter per copy, the public, self-named base font (O-01) is the reference to
  normalise against, and F-001 decodes the text outright. No glyph-geometry or code-point mark survives a
  holder with tooling. Not built (no arms race, research-director decision): per-letter codes, per-copy font
  subsets, more variants - each costs capacity or size and moves the attacker one script further.
* **Scope (docs).** Trace identifies copies leaked without processing (forwarded file, screenshot, scan,
  photo of the issued copy) and coalitions that do not normalise. A recipient with tooling removes the glyph
  marks in seconds, invisibly. KNOWN-LIMITATIONS §3, INTEGRATION §5 and the verifier caveat say so with the
  numbers above.
* **Defect found while measuring (fixed): an intact second channel was drowned by a normalised one.** PDF
  copies with the layout channel (`layout_pt` 0.25, 244 slots) and glyph marks normalised (`remediation/
  probe_f002_pdf.py`): pooled scoring gave z 4.8-6.3 < threshold ("insufficient evidence" 3/3) although the
  layout channel alone gave z 15.6 (identified 3/3). `verify` now runs one test per channel that carries
  evidence plus the pooled test, each at eps/k (union bound: per-copy false-accusation probability still <=
  eps); candidates carry a Bonferroni-adjusted bound and `z_by_test`. After: glyph-normalised PDFs identified
  3/3 (via the layout test), fully normalised PDFs insufficient 3/3, issued PDFs identified 3/3
  (`f002/pdf_before.json`, `f002/pdf_after.json`). Single-channel evidence (every HTML and raster benchmark)
  runs exactly one test, i.e. the decision rule there is unchanged. The layout channel is the documented
  second layer, with its limit measured: one PDF shows every shifted gap at exactly +-0.25 pt from the
  nominal space (244 + 244 of 502 gaps), so a holder who parses positions reads and removes it too.
* **Diagnostic added: "marks altered".** For exact (vector) evidence `verify` reports per channel whether the
  evidence is complete enough that an unaltered issued copy would have cleared the threshold (Bernstein lower
  tail of the own-copy score, bound 1e-9) while no copy does; then the marks were altered (normalised,
  randomised, mixed from many copies, edited) or the file was not issued from this registry. It accuses no one
  and never changes the decision. `probe_f002_integrity.py` (30 copies): genuine 30/30 identified, 0/30 and
  0/15 excerpts flagged; normalised 5/5 and randomised 5/5 flagged; normalised 4-paragraph excerpts 5/5
  flagged, 1-2-paragraph excerpts not (too little evidence to tell); 0 wrong accusations; 3-copy majority and
  interleave mixes accused all three colluders. Raster evidence is not assessed.
* **Tests.** `test_f002_normalised_or_randomised_copy_is_flagged_altered_never_accused`,
  `test_f002_integrity_never_flags_unaltered_excerpts`,
  `test_f002_intact_layout_channel_is_not_drowned_by_a_normalised_glyph_channel`.

### F-003 Registry restore / second registry instance re-issues a codeword -> innocent recipient accused - CONFIRMED; Critical; FIXED
* **Reproduction** (red team `t06_registry_rollback.py` unchanged against this worktree before the fix,
  `logs/t06_before.txt`): backup -> issue alice (copy 3) -> restore -> issue bob (copy 3) -> alice's leak:
  `copy 3 bob ... z 15.2 bound(per copy) 1.56e-15 ACCUSED`, "COPY IDENTIFIED"; two servers from one file:
  carol and dave both copy 4, identical marks, dave accused (z 14.8, bound 6.07e-15).
* **Root cause.** The codeword was a function of (issuer key, doc id, copy index), and the index is only
  unique within one registry state. The false-accusation bound assumes an innocent codeword independent of the
  evidence; a re-issued index makes the innocent's codeword equal to the leaker's. No signature or ambiguity
  check inside one registry can see this, because the restored registry has no trace of alice.
* **Fix.** Every issuance draws a fresh 128-bit nonce (`Registry.new_copy`, stored in the new `copies.nonce`
  column; existing registries are migrated, NULL rows keep the legacy derivation) and the nonce enters the
  Tardos/balanced codeword seed, the layout codeword, the payload (40 nonce bits | 24-bit index), the copy
  tag of the signed manifest and the homophone stream. A re-used index therefore gets an independent codeword:
  the bound holds again (bob is an innocent with an independent codeword), alice's leak matches no record
  and is reported as such: the integrity diagnostic flags it ("not issued from this registry"), a valid
  manifest of hers is flagged `copy_unknown`, and in payload mode a MAC-valid payload whose nonce the registry
  does not hold is reported as `registry_mismatch` with no identification.
* **After** (`logs/t06_after.txt`, `f003_t06_after.json`; red-team script unchanged): scenario 1 alice and bob
  both get copy 3, alice's leak -> "INSUFFICIENT EVIDENCE", no one accused; scenario 2 carol and dave both copy
  4, `identical_marks: false`, carol's leak against server 2 -> nobody accused. `t05_registry_ops.py`: 8
  parallel CLI issues rc 0, indices 0-7, 0 duplicates; backup/restore `identical_glyph_choice: false`; its
  hostile-label part stops at a NUL byte in a command-line argument (Windows `CreateProcess` refuses it; a
  harness limit, not an engine result). Regression tests
  `test_f003_registry_restore_never_accuses_the_new_recipient[tardos|payload]`,
  `test_f003_legacy_rows_keep_their_codewords`. Concurrency (`t05_registry_ops.py`, O-04 probe) re-run.
* **Residual.** Copies whose registry record is lost can no longer be identified (never misidentified):
  back up the registry after every issuing batch. Two registries never share index space safely for merging
  (PRIMARY KEY (doc_id, copy_index)); run one writer per document. An insider with write access can still
  relabel records (unsigned, KNOWN-LIMITATIONS §3).

### F-004 `--code payload`: three recipients frame a fourth - CONFIRMED at `c8168fe`; Critical; already CLOSED by C-01 at `af79328`; payload relabelled identification-only
* **Retest** (red team `t07_payload_framing.py --copies 16 --code payload` unchanged against this worktree,
  `logs/t07_payload_before.txt`, run before the F-003 change): 0 of 560 XOR triples equal an innocent's
  codeword (red team at `c8168fe`: 560/560); 6/6 end-to-end forgeries -> "insufficient evidence", no one
  accused (red team: 6/6 innocent framed). The C-01 keyed MAC (HMAC-SHA-256 truncated to 32 bits, per-document
  key) is not affine, so the XOR of three framed words carries a wrong tag.
* **Remaining forgery probability.** Without the key a coalition's output decodes to a valid tag with
  probability 2^-32 = 2.3e-10 per verified file (HMAC as a PRF; computational, not a statistical bound; the
  coalition cannot test candidates offline). It cannot reach a payload it does not hold except by that chance.
  The payload still has NO collusion resistance: two copies that differ make the decode fail, so a coalition
  erases it; and a decoded payload is the only basis, there is no score.
* **Decision (research director).** Payload mode is identification-only: `verify` reports
  "copy indicated (payload mode, identification only)", lists the copy under `indicated` with its forgery
  probability and assumption, and never fills `accused`. Tardos is the only accusation-grade code; balanced
  keeps the same Bernstein bound as Tardos (innocent codewords are independent of the evidence, so the bound is
  sound), but with no catch guarantee against coalitions - documented as such. Test
  `test_f004_payload_identification_states_its_bound_and_assumption` and the C-01 tests.

### F-006 Document ids from the issuer key and the wall clock collide -> innocent recipient accused - CONFIRMED; treated as Critical (false accusation); FIXED together with F-003
* **Root cause.** `register_document` set `doc_id = HMAC_DRBG(master, 'doc-id', time.time_ns())`. On Windows
  `time.time_ns()` advances in 1-15.6 ms ticks, so two registrations of one text under one key in the same tick
  got the same doc_id. Before F-003 every per-copy mark (codeword, layout bits, copy tag) was keyed only by
  `(master, doc_id, copy_index)`, so copy 0 of registry A and copy 0 of registry B were the same copy. Inside one
  registry the duplicate was only caught by the PRIMARY KEY after the build, as an uncaught
  `sqlite3.IntegrityError`.
* **Fix (one design with F-003: identifiers and seeds unique by construction).** `tracer.new_doc_id()` = 128
  bits from `secrets` (OS randomness), no clock, no counter. `register_document` checks the registry before
  any work and raises `RegistryConflict` (a `TraceError`/`ShieldError`, code `registry_conflict`);
  `Registry.add_document` turns a duplicate that races past the pre-check into the same error. Independently
  of doc_id uniqueness, every issuance carries its own random 128-bit nonce (F-003), so even two registries
  that held the same doc_id would issue independent codewords and copy tags: the false-accusation bound no
  longer rests on doc_id uniqueness.
* **After** (red team `t10_docid_collision.py` unchanged, `--only A --tries 6 --lead 50` and `--only B
  --tries 4 --lead 50`, `logs/t10A_after.txt`, `logs/t10B_after.txt`, `f006_t10{A,B}_after.json`): in 4 of 6
  scenario-A tries and 4 of 4 scenario-B tries both workers started in the same clock tick (identical
  `t_ns`); 0 shared doc_ids in all 10 tries, so the framing check never ran; scenario B: both registrations
  succeed in one registry, no exception.
* **Tests.** `test_f006_doc_ids_are_random_and_never_repeat`,
  `test_f006_forced_doc_id_collision_across_registries_never_accuses[tardos|payload]` (doc_id forced equal in
  two registries: alice's copy from A verified on B -> insufficient evidence, nobody accused or indicated,
  manifest `copy_unknown`; on A it identifies alice), `test_f006_duplicate_doc_id_in_one_registry_is_a_structured_error_before_any_work`.
* **Residual.** Existing registries keep their 16-hex-digit clock-derived ids; copies issued after F-003 are
  protected by the nonce, copies issued before it in two registries with a colliding id remain ambiguous
  (the verifier cannot tell; verify against the registry that issued the copy).

### F-005 Fidelity gate passes pages whose browser line breaking differs - CONFIRMED; High; FIXED for remap (default), unit fails closed, fragment experimental
* **Reproduction** (red team `a04_fidelity.py`, cases `punct_break`, `hyphen_slash`, `realistic`, at
  `c8168fe`): CLI exit 0 with "gate pass" (default and strict, every mode) while Chromium at 720 px shows
  12 vs 8, 12 vs 10 and 7 vs 6 lines (protected vs original), 79-90% of ink pixels different. Reproduced on
  this worktree before the fix with `remediation/probe_f005_chromium.py --before` (old coding re-created):
  6 fonts (Roboto, Lora, Literata, Inter, EB Garamond, IBM Plex Mono) x 6 cases (the three above + three
  controls) x Chromium at 720 and 320 px: layout identical in **17 of 36** builds, release check passed 12.
* **Root cause** (confirmed with the red team's stage-2 note). Remap coded every non-space character as a
  private-use code point (UAX #14 class XX, resolved to AL), so the break opportunities after `-`, `/`, `!`,
  `?`, dashes, before `(`/`[`, inside URLs disappeared; glyph modes do the same. The FreeType gate splits
  reference and codes at the same spaces by construction, so it cannot see where a browser would break.
* **Fix, remap (the production default).** Only letters, combining marks and digits are coded
  (`linebreak.remap_coded`); every other character (punctuation, symbols, spaces) is served as itself through
  a plain cmap entry of the subset font, so it keeps its own line-break class. Where a served character
  meets a coded one, the break behaviour of the pair still changes (the browser sees AL instead of the
  letter's class). This was measured, not assumed: `remediation/probe_blink_pairs.py` rendered every served
  character between ASCII letters, non-ASCII letters, digits and spaces (86 characters x 5 neighbours x 4
  contexts, 3,440 boundaries) in Chromium 153 with the original and the remapped text; 54 boundaries
  differed, all from Blink's ASCII pair table (it does not follow ICU for `!`, `/`, `|`, `}` before an ASCII
  letter or digit, and for hyphens/dashes after a space). `linebreak.boundary_mark` re-inserts the measured
  original behaviour at exactly those boundaries: WORD JOINER where the original cannot break, ZERO WIDTH
  SPACE where it can. Design steps that did not work are kept in the measurements: class-preserving coding
  of punctuation (v1): 29/36 layout identical; v2 (WJ only): 35/36 (IBM Plex Mono at 320 px broke after
  `so-12-`); v3 (WJ + ZWSP from the measured rule): **36/36 layout identical, 36/36 release pass**
  (`f005/chromium_{before,after_v1_no_wj,after}.json`).
* **Fix, gate.** `fidelity.release_check` is the gate every output path uses now (CLI protect, adaptive):
  FreeType on the served (WOFF2-decompressed) bytes, a conservative UAX #14 line-break-risk check of the
  served codes (`linebreak.risks`: coded characters with break opportunities, scripts with their own rules
  (CJK, Thai, Hebrew ...), combining marks after a served character), and optionally Chromium at 720 and 320
  px (`--release-gate chromium`), comparing page height and every paragraph box against the original page.
  Unit/fragment code every character, so any break-relevant character makes them fail closed (exit 3, with
  the positions listed); there is no silent pass.
* **After** (red team `a04_fidelity.py` unchanged against snapshot `snap_f005c`, `logs/a04_*_after.txt`,
  `f005_a04_*_after.json`): remap exit 0 and equal line counts in all three cases (9/9, 11/11, 7/7 rects,
  ink difference 6.8-9.4% = anti-aliasing, the level of the red team's controls), default and strict; unit
  exit 3 "line-break risks" in all three; fragment refused unless `--experimental`. Controls: remap passes
  `all_letters`, `kern_lig`, `nfd`, `spaces_tabs`, `long_word`, `zwsp_shy`; `mixed_scripts` (Hebrew, CJK)
  fails closed. Tests `test_f005_remap_codes_letters_and_digits_and_serves_punctuation_as_itself`,
  `test_f005_remap_page_serves_punctuation_and_unit_fails_closed`,
  `test_f005_chromium_release_check_sees_line_breaking`.
* **Residual.** (1) Remap pages now carry punctuation, symbols and the WJ/ZWSP marks in clear in the DOM:
  word lengths and sentence structure were already visible (spaces), punctuation is new; letters and digits
  stay coded. (2) The pair rule was measured on Chromium 153/Windows only; Firefox and WebKit use ICU-like
  rules and were not tested. (3) The FreeType gate still breaks at spaces; only the Chromium release check
  observes real line breaking. (4) Unit mode cannot serve text with break-relevant punctuation at all.

### F-007 Large-but-allowed fonts cost minutes of CPU per `protect` - CONFIRMED; Medium; FIXED
* **Reproduction** (red team `a10_slow_font_probe.py` / `a07` many_glyphs, 29.9 MB, 64,990 glyphs, inside
  the intake limits): `load_font` 163 s wall / 125 s CPU, 459 MB; `protect` > 240 s. Own profile of this
  worktree before the fix: 64 s in `load_font`, of which 60 s in `font_safety.check_glyf_composites`
  (decodes the coordinates of every glyph to read its component list) and ~2 s re-serialising the font.
* **Fix.** (1) `intake.check_composites` applies the same rule (valid references, no cycles, depth <= 32,
  `font_safety.MAX_COMPOSITE_DEPTH`) from the raw glyf records: only the component records are parsed,
  iteratively (no recursion limit). `font_safety.py` itself is unchanged; the test checks that both accept
  the same real fonts and that a two-glyph cycle is rejected. (2) An unmodified sfnt is re-serialised by
  copying its tables (lazy TTFont) instead of recompiling every glyph. (3) WOFF2 and variable-font inputs
  go through per-glyph pure-Python paths in fontTools (measured 1.0-7.4 ms per glyph): they are limited to
  `MAX_SLOW_PATH_GLYPHS` = 6,000 glyphs (checked before `font_safety` reconstructs the WOFF2 glyf table);
  convert larger fonts to a static TTF/OTF first. (4) Time budget for the whole command: CLI `protect
  --max-seconds` (default 300 s; 0 = none) runs a watchdog that exits with code 2 and a structured
  `limit_exceeded` message even inside an uninterruptible library call; the library checks
  `ProtectOptions.max_seconds` after shaping and after the font build, and `release_check(max_seconds=)`
  per gated line and before each Chromium width (LimitExceeded).
* **After** (this worktree; final numbers of the red-team commands in the section 7 table of the hand-off):
  many_glyphs.ttf `load_font` 2.4 s, remap `protect` 0.9 s, gate 1.7 s (26-glyph text); many_glyphs.woff2
  refused in 0.2 s (`LimitExceeded`). Tests `test_f007_composite_check_matches_font_safety_and_rejects_cycles`,
  `test_f007_protect_time_budget_covers_the_whole_build`, `test_f007_cli_watchdog_fails_closed`.
* **Residual.** Variable fonts up to 6,000 glyphs and WOFF2 up to 6,000 glyphs can still take tens of
  seconds (Literata variable: 11 s); the budget, not the limits, is the guarantee. `font_safety.check_font`
  still runs on every input.

### F-009 A font with unitsPerEm 16 stalls the mandatory gate - CONFIRMED; High; FIXED
* **Reproduction** (red team `a12_upem_gate_dos.py`, Roboto with only `head.unitsPerEm` set to 16): CLI
  protect remap 129 words > 1,200 s (timeout) vs 10 s for the unmodified font; fragment raised a raw
  `PathOpsError`. Root cause: outlines ~128 em tall at the gate sizes render to bitmaps of millions of pixels,
  converted through freetype-py's Python list `bitmap.buffer`; intake checked only 16 <= upem <= 16384.
* **Fix.** (1) Intake refuses declared metrics larger than `MAX_EXTENT_EM` = 16 em (head bounding box,
  hhea ascender/descender, OS/2 win/typo metrics, largest advance; the widest of the 70 fonts measured
  reaches 6.9 em): `InputRejected` "implausible metrics", exit 2. (2) Declared metrics can lie, so
  `protect` measures the real outline bounds and advances of the glyphs the document uses (`BoundsPen`) and
  raises `UnsupportedFont` above 16 em. (3) The gate renderer refuses any glyph larger than 16 em at the
  render size before rasterising (`FidelityFailure`) and reads bitmaps through numpy
  (`np.ctypeslib.as_array`), not the Python list. (4) The time budgets of F-007 cover the rest. (5) Fragment
  cutting errors (PathOps) are wrapped as `UnsupportedFont`.
* **After**: upem16.ttf refused at intake in 0.1 s ("head bounding box is 147.1 em"); a variant whose
  declared metrics were scaled down to look plausible is refused by `protect` (`UnsupportedFont`) within
  seconds; the renderer refuses a 100-em glyph in < 1 s. Tests
  `test_f009_implausible_metrics_are_refused_before_any_heavy_work`,
  `test_f009_gate_renderer_refuses_huge_glyphs_fast`. Red-team retest: section 7 table of the hand-off.
* **Residual.** A font just below the limits (16 em glyphs at 32 px = 512 px bitmaps) is bounded, not fast;
  the budget is the backstop.

### F-008 `verify` accepts invalid alpha and a wrong or mistyped key - CONFIRMED; Medium (part false accusation); FIXED
* **Reproduction** (red team `t11_verify_params.py` at `c8168fe`): alpha 0.5 / 1 / 5 / 20 accused 1 / 1 / 6 /
  50 innocents on 10 null files; NaN and a wrong issuer key turned the guilty copy into "insufficient
  evidence"; a mistyped key path created a new key and reported "insufficient evidence"; malformed evidence
  ended in raw `ValueError`/`KeyError` tracebacks; a manifest of another document was `valid` and
  `agrees_with_marks: True`.
* **Fix.** `tracer.check_alpha`: a real number with 0 < alpha <= `ALPHA_MAX` = 1e-3 (finite, not a string,
  not bool), enforced in the API (`verify`, `register`), not only the CLI (`InvalidParameter`, exit 2).
  `IssuerKey.load` never creates a key (`KeyNotFound`); only `register` (`IssuerKey.load_or_create`) creates one. The registry
  binds each issuer id to its public-key fingerprint and `require_issuer` refuses another key
  (`KeyMismatch`). Malformed or wrongly sized evidence and unknown documents are `MalformedEvidence`.
  `check_manifest` takes the verified doc_id and sets `other_document`; such a manifest never agrees.
* **After** (`logs/t11_after.txt`, `f008_t11_after.json`, red-team script unchanged): every invalid alpha
  refused with exit 2 and 0 accusations; mistyped key path refused, no key file created; another issuer's key
  refused naming both fingerprints; foreign manifest `other_document: True`, `agrees_with_marks: False`.
  Tests `test_f008_*`.

### S-01 Production scope (research director's decision)
* Production default `remap`, `unit` supported. Fragment mode, decoy codes and homophones > 1 are research
  mechanisms with no measured benefit against the attacks of F-001 and L2_freq: they require
  `ProtectOptions(experimental=True)`, `SHIELD_EXPERIMENTAL=1` or CLI `--experimental`, otherwise
  `ExperimentalFeature` (a ShieldError) is raised before any work. Default Adaptive routing is
  `PRODUCTION = remap, unit`; the research routing (fragment-3, fragment-2, unit, remap) needs the opt-in.
  Homophones default to 1 everywhere (CLI, `ProtectOptions`, `TraceParams`). Test
  `test_s01_production_defaults_and_experimental_opt_in`. Benchmarks (`python -m shield bench`) set the
  opt-in, since they measure the research mechanisms too.

### A3 The artifact returned is the artifact that was validated
* **Defect** (own, Phase I; KNOWN-LIMITATIONS at `8062cf3`): `adaptive.choose` gated a build made with a
  derived key and returned a different build made with the caller's key; for fragment strategies the
  returned document was never gated (O-09: the fragment verdict depends on the key - HK Grotesk passes for 4
  of 6 keys, Xanh Mono 1 of 6, Literata 3 of 6). The CLI gated `doc.encode()` and the sfnt bytes, not the
  served WOFF2 and the served codes. Served fonts carried their build time (`head.modified`).
* **Fix.** `adaptive.choose` builds each candidate once with the caller's key and returns that build with
  its codes and its `GateResult` (font SHA-256 and codes SHA-256 recorded). CLI `protect` gates the bytes
  and codes it writes (`release_check`, fmt woff2) and prints the font hash. Trace issue paths and the PDF
  writer return an explicit status `NOT GATED: ...` (no fidelity gate exists for them yet); the CLI prints
  it. Font bytes are cached per document and saved with `recalcTimestamp=False`: identical input and key
  give identical bytes. The CLI release gate defaults to `--release-gate auto`: FreeType + line-break check
  for remap (pixel-identical in Chromium, line breaking by the measured rule), plus Chromium at 720/320 px for
  unit/fragment, because FreeType and Chromium disagree on unit output for 7 of 51 fonts (blur up to 75 on
  monospace/serif designs; not diagnosed further). A glyph-mode release without a working Chromium fails
  closed (exit 3). Tests `test_a3_adaptive_returns_exactly_the_build_it_gated`,
  `test_a3_cli_release_gate_auto_uses_chromium_for_glyph_modes`,
  `test_a3_font_bytes_are_deterministic_and_carry_no_build_time`,
  `test_a3_cli_gates_the_embedded_font_and_reports_ungated_outputs`.

### O-09 The fragment gate verdict depends on the key (measurement, no code change)
* `remediation/probe_gate_keys.py`: fragment mode, 3 fonts x 6 keys on the same text: passes 4/6 (HK
  Grotesk), 1/6 (Xanh Mono), 3/6 (Literata). The C-02 rule (every size must pass) and the old rule (worst
  size only) agreed on 18/18 verdicts. Consequence: a fragment build must be gated as built (A3); a per-font
  "fragment passes" statement is not meaningful.

### O-10 Remap speed (cheap wins only, as scoped)
* `build_remap_font` starts from the intake's bytes instead of re-serialising the source; font bytes are
  cached per document; the 1,000-word profile (`remediation/profile_remap.py`, loaded host): Literata
  7.2 s -> 3.8 s wall (CPU 4.7 -> 3.6 s), HK Grotesk 6.0 s -> 1.7 s (CPU 4.4 -> 1.6 s)
  (`logs/profile_remap_{before,after}.txt`). Most of the rest is fontTools' subsetter (layout-table
  decompile, name pruning). H11 (< 1 s per 1,000 words) is still not met by remap.

### L-01..L-07 Red-team Low items
* **L-01 `--missing keep` leaks clear text.** Kept: it is the only way to publish text the font cannot
  draw. `protect` now counts it (`stats['unprotected_chars']`), the CLI prints `WARNING: N character(s) ...
  CLEAR TEXT` and reports `unprotected_chars` in its JSON; INTEGRATION.md says so. Test
  `test_low_missing_keep_is_reported_as_clear_text`.
* **L-02 Control characters in `aria-label`.** C0/C1 controls are removed before escaping. Test
  `test_low_control_characters_never_reach_aria_label`.
* **L-03 Paragraph rule.** Defined (CLI help, INTEGRATION.md): paragraphs are separated by one or more blank
  lines; a single line break inside a paragraph is a space. Test
  `test_low_paragraph_rule_blank_line_separates_single_newline_joins`.
* **L-04 `a11y=deferred` reveals paragraph length** (ciphertext length = UTF-8 length): documented, not
  padded.
* **L-05 The base font is always identifiable** (OFL copyright/version kept, Producer string, family name):
  documented next to F-001; not fixable by stripping names for OFL fonts.
* **L-06 Foreign manifest reported valid**: fixed under F-008 (`other_document`).
* **L-07 Raw tracebacks.** Detected error conditions are ShieldErrors (fragment PathOps -> UnsupportedFont,
  empty/non-image evidence -> InputRejected, malformed evidence -> MalformedEvidence, concurrent registration
  -> RegistryConflict). The CLI reports any remaining unexpected exception as `internal_error` (exit 1, no
  traceback unless `SHIELD_DEBUG=1`). INTEGRATION.md no longer says "every error is a ShieldError".
  The a09 retest showed a missing or directory input path still ending as `internal_error` (exit 1): the CLI
  now checks every user-supplied input path (`--font`, `--input`, `--evidence`, `--a11y-key-file`) and
  refuses it (exit 2, "no such file" / "not a regular file"). Test
  `test_cli_missing_or_directory_input_is_refused_not_an_internal_error`.

### Operational null tests (red-team claims audit)
* Added to the regression suite: coalition XOR of 3 issued copies on every code type (tardos, balanced,
  payload; 4 coalitions each: nobody outside the coalition accused or indicated:
  `test_operational_null_xor_coalition_never_accuses_an_innocent`), registry rollback (F-003), duplicate
  registration (F-006), wrong key and invalid alpha (F-008).

### Benchmarks rerun after the remediation (only those whose code path changed)
* `l0_extraction.json` (H1, 6 fonts, `bench_l0`, commit c6bf733): unit and fragment unchanged (DOM 0.58%
  = chance, PDF at chance); **remap DOM 7.29% / Chromium copy 7.06% of characters raw** (was 0.58% / 0.0%):
  the punctuation and symbols served in clear since F-005; +0.81 / +1.49 points over the shuffled chance
  level; 0.15% / 0.45% of words. This is the measured price of the F-005 choice for remap; the
  alternative (code punctuation and re-insert every break opportunity as ZWSP) is listed as unfinished in
  BENCHMARK-REPORT §8.
* `adaptive_production_default.json` (new; production routing remap -> unit, `objective fidelity` so both
  candidates are gated, release check with Chromium at 720/320 px, commit c6bf733, clean tree): remap passed
  51/51 and is returned on 51/51 (each row records the SHA-256 of the returned font, equal to the gated one);
  unit failed 51/51 on the line-break check (the en dash in the gate text) and, independently, Chromium on
  exactly the 7 fonts of the core run (playwrite-au-sa, monaspace-radon, monaspace-krypton,
  libra-serif-modern, hk-grotesk, cochineal, sligoil) and FreeType on 4 (playfair-display and my-soul: space
  kerning; two Playwrite guide fonts: pixel counts).
* Stale, not rerun (marked in BENCHMARK-REPORT §0): `core_bench.json`, `adaptive_default.json` (research
  routing with defect A3), `scale.json` (remap before O-10). Trace benchmarks: not rerun (decision rule for
  single-channel evidence unchanged); the red-team regression scripts were rerun instead (hand-off table).

### E-01 `adaptive._profile` never profiled (external Sans AI benchmark) - CONFIRMED; Low; FIXED
* `font_profiler.profile_font` opens a path or a file object; `_profile` handed it the raw font bytes, which
  raised `TypeError` inside a broad `except`, so every plan carried `{'error': ...}` instead of a profile.
  Nothing consumes the profile (analysis only), and computing it re-decodes every composite glyph (the
  F-007 cost path). Fix: pass `io.BytesIO(data)`; record stem, fingerprint and format; `with_profile`
  defaults to False (opt-in). Test `test_adaptive_profile_is_computed_when_requested_and_off_by_default`.

### F-005 extra regression case from the external Sans AI benchmark
* `sans_ai_real_benchmark/inputs/01_english_prose.txt` (em dashes between letters, "standards—even",
  "hurdle—or"): `remediation/probe_f005_sansai01.py`. Old coding: the line-break check fails closed on
  Roboto, IBM Plex Mono and Be Vietnam Pro (3 positions each); our Chromium page shows the difference on
  Roboto at 720 px (blur 181.5). Remediated coding: release check with Chromium at 720/320 px passes on all
  three, blur 0, boxes equal. Test `test_f005_external_sansai_sample_01_breaks_like_the_original_in_chromium`
  (skipped when the external folder is absent).

## 3. Red-team section 7 retests against the remediated worktree (2026-12-11)

Every retest command of REDTEAM-REPORT section 7, run with the red team's unmodified scripts
(`remediation/rt_scripts`) and their environment variables. `SHIELD_ROOT` was a snapshot of `2eb044c`; the
code after it changes only the CLI release gate, the adaptive profile and the CLI input-path check, so a04,
a09, a11 and a07 were rerun on the final commit. "Before" = REDTEAM-REPORT at `c8168fe`. Logs:
`remediation/logs/s7`, `logs/final`; artefacts `remediation/rt_s7`, `rt_final`.

| finding | retest | before (`c8168fe`) | after | verdict |
|---|---|---|---|---|
| F-001 | a02 per mode, a05 | 100% of words recovered from remap/unit/fragment HTML and unit/fragment PDF | still 100% words (99.8% characters), 1.7-2.0 s per page; fragment refused without opt-in (exit 1, `experimental_feature`), with `--experimental` also 100% | not fixable; claims narrowed, fragment experimental (S-01) |
| F-002 | t03 (weight/yshift/xshift unit, weight fragment), t08, t04 | 5/5, 3/3, 3/3, 3/3 copies cleaned; PDF glyph-cleaned copies not identified (pooled z 3.8-6.0); raster cleaned 4/4 insufficient | the same: 5/5, 3/3, 3/3, 3/3 cleaned in < 1 s (fragment 15 s), 0 innocents; PDF glyph-cleaned copies now identified by the layout channel 4/4 (per-channel test); re-typeset PDF (both channels removed) 0/4; raster cleaned 4/4 insufficient | not fixable; scope stated with these numbers, PDF layout channel a second layer that re-typesetting removes |
| F-003 | t06 | innocent recipient accused (bound 1.9e-15) | insufficient evidence, nobody accused | fixed |
| F-004 | t07 `--code payload` | 560/560 XOR triples, 6/6 framed | 0/560, 6 forgeries insufficient; payload identification-only | fixed |
| F-005 | a04 (3 cases, default and strict) | exit 0 with Chromium line counts 12 vs 8, 12 vs 10, 7 vs 6 | remap exit 0 with equal line counts 9/9, 11/11, 7/7 (both profiles); unit exit 3 (refused); fragment exit 1 without opt-in | fixed for remap; unit fails closed |
| F-006 | t10 `--only A --tries 20`, `--only B --tries 6` | shared doc_id, innocent accused (5.6e-30), IntegrityError | 0 shared ids in 20 tries (19 in the same clock tick); 6 concurrent pairs, 12 distinct ids, no traceback | fixed |
| F-007 | a10, a07 many_glyphs | load 163 s / 459 MB, protect > 240 s (TTF and WOFF2 timeouts) | TTF remap: load 1.7 s, protect 0.7 s, gate 1.5 s, 192 MB; fragment 74 s / 575 MB; WOFF2 refused in 1.4 s (`limit_exceeded`) | fixed (no memory budget, stated) |
| F-008 | t11 | alpha 0.5/1/5/20 accused 1/1/6/50 innocents; alpha 0/-1/inf/100 tracebacks; typo key created a new key | every alpha outside (0, 1e-3] refused (exit 2), 0 null accusations; typo key refused, no key file created; wrong key refused (names the key's fingerprint and the registry's issuer); malformed evidence refused (exit 2) | fixed |
| F-009 | a12 `--modes remap,unit`, a07 upem_16 | upem-16 remap > 1200 s timeout; fragment PathOpsError | refused in 1.5-1.7 s (exit 2, head bbox 147-154 em > 16 em); controls remap 3.7 s (pass; was 10 s); unit refused in the same way | fixed |
| regression | t02 | nulls 200 x 40: 0 accusations (z max 3.27); collusion 2-3 copies 15/15, 5 copies 1-9/15, 8 copies 0/15 | nulls 300 x 40: 0 accusations (z max 3.98); collusion 2-3 copies 20/20, 5 copies 0-15/20, 8 copies 0/20, 0 innocents | unchanged |
| regression | t09 | 30 null images x 30 copies: 0 accusations (z max 2.8) | 38 null images x 30 copies: 0 accusations (z max 3.9) | unchanged |
| regression | a01 | 0 original words in any channel | 0 of 258 words in 12 channels for remap, unit and fragment pages | unchanged |
| regression | a11 | 0 words, no ToUnicode (unit/fragment, pua/decoy) | unit pua/decoy 0 words, no ToUnicode, Trace PDF 0; fragment (opt-in) refused by the default Chromium release gate on this sample | unchanged |
| regression | a03 | 74 runs, no execution from text; 4 executions from the publisher's own `<script>`/`onerror` in `data-shield` blocks | 111 runs, no execution from text; the same 4 publisher-markup executions (documented: `rewrite` does not sanitise); unit 27/37 refused by the line-break check | unchanged |
| regression | a07 | 59 fonts: 42 rejected, 14 accepted, 1 raw exception, 2 timeouts | 59: 44 refused with a ShieldError, 15 accepted (no markup on the page), 0 raw exceptions, 0 timeouts | fixed |
| regression | a09 | empty / non-image / missing / directory inputs: raw tracebacks | all four refused (exit 2); hostile PNG/PDF/HTML evidence exit 0 in 2-15 s | fixed |

Notes:
* a07's runner calls `protect(..., ProtectOptions(mode='fragment'))`; with fragment experimental every accepted
  font ends in `ExperimentalFeature`, so a07 was run with `SHIELD_EXPERIMENTAL=1`. Its first run crashed
  for lack of `psutil`; the red team's venv (psutil only, system site-packages) was copied to `RT_DATA`.
* The runner's own FreeType check (fragment, random key) failed on 3 accepted fonts (many_glyphs, mutant_020,
  mutant_026; 0 before): fragment verdicts depend on the key (O-09) and the gate checks every size (C-02).
  The CLI's release gate (on unless `--no-gate`) refuses such builds.

## 4. Follow-up round: coordinator review of `7d62584` and red-team retest findings R-001..R-004 (2026-12-11)

Probe scripts and logs: `remediation/probe_pdf_gate.py` (`logs/final/probe_pdf_gate_51.*`),
`probe_r001_quick.py`, `probe_r001_rates.py` (`logs/r001/rates_A.*`, `rates_B.*`), `probe_r002.py`
(`logs/r002`), `probe_r004.py` (`logs/r004`). Red-team scripts were imported read-only, never modified.
Chromium 153.0.8010.12 (headless shell), Windows, shared host.

### G-1 PDF was not obtainable in the production configuration - CONFIRMED (coordinator); FIXED
`protect --pdf` in remap mode exited "PDF output needs a glyph mode"; `--mode unit --pdf` exited 3 because the
unit HTML failed the browser line-break check, which does not apply to a PDF (Shield's writer breaks the lines).
Fix: each artifact has its own gate and is written only if it passes. The PDF check
(`fidelity.pdf_check`) renders the written PDF with MuPDF at 96/144/192 dpi and compares it with a reference PDF
written by the same writer from the original font (unhinted, the document text shaped by HarfBuzz, the same
word shifts for Trace layout copies), under the same profile limits as the HTML gate; it also requires that the
PDF draws every unit of the plan and has no text layer (no ToUnicode unless a decoy was asked for; no word of
the text in the extracted text, the raw or the decompressed objects). `--out` is optional (PDF-only runs); the
JSON lists every artifact with its own gate (`artifacts[]`, plus `gate` = HTML and `pdf`). Exit 3 if any
requested artifact failed; the others are still written.
Decision by measurement: a remap document's PDF is built from a unit-mode protection of the same text (its own
key, `sha256('shield-pdf|' + key)`): the unit PDF passed the PDF check on 48 of 51 fonts with punctuated
Vietnamese text (the 3 failures are Playwrite script fonts: 623-762 pixels > 64/255 or blur 66 > 32); a remap PDF
would need a glyph-id permutation and remapped GPOS in the PDF writer, which is not simpler. 1,017 words: write
0.07-0.08 s, check 3.2-4.2 s (Lora, Roboto). Tests: `test_pdf_cli_*`, `test_pdf_check_fails_closed`.

### G-2 Trace HTML copies failed open - CONFIRMED (coordinator); FIXED
`register` warned about line breaking and `issue` returned the copy unchecked. Now `issue` (library with
`source=`, CLI `--font`, required unless `--no-gate`) checks the copy it returns: HTML copies by the release check
(Chromium line breaking of the document is measured before a copy is registered, so a document whose lines
Chromium breaks differently never registers an HTML copy; then the copy itself); PDF copies by the PDF check;
an HTML-only risk does not block PDF copies. A copy that fails after registration is refused (FidelityFailure,
exit 3, nothing written) and its registry row is marked `[REFUSED: ...]` (rows are never deleted). The original
font is verified against the SHA-256 stored at registration.
Measured (51 fonts, punctuated text, PDF copies with layout channel 0.25 pt): `yshift` marks pass the PDF check
on 48/51 (the same 3 Playwrite fonts fail); the then-default `weight` marks pass on 4/51: their mean difference
(4.0-11.1/255, typically 4.3-5.5) exceeds the unchanged default limit of 4.0 while blur stays 7-9 (KNOWN-LIMITATIONS
section 3 already recorded that weight variants fail the default profile). Thresholds were not changed: with the
defaults, `issue` refuses weight-family copies; the default is now `yshift` (measured below, "Trace mark
family"). HTML copies of that text failed on 51/51 for both families (measured with the
FreeType + static line-break check of that moment; line breaking in 45 and 49 of them). Tests:
`test_trace_issue_is_checked_*`, `test_trace_cli_issue_needs_the_original_font`, the CLI round trip.

### R-001 Remap boundary rule misses multi-character contexts; the default remap gate passes reflowed pages - CONFIRMED; High; FIXED (fail closed)
Root cause as reported: UAX #14 numeric contexts (`(-5`, `=-5`, `€(5)`, `5,€`, `a--b`) span more than the
(before, served, next) triple of `linebreak.boundary_mark`, and the remap gate had no browser.
Fix, following the research director's decision (the browser is the ground truth): `fidelity.linebreak_check`
lays out the original page (original font, real text) and the protected page in Chromium at 0, 320, 480 and
720 px and compares the line starts of every paragraph in original character positions (protected strings are
aligned to the original: inserted WJ/ZWSP skipped, codes of a glyph-mode unit mapped to the unit). At 0 px every
break opportunity is taken, so equal line starts there mean equal opportunity sets. `release_check` runs it by
default for every mode (`chromium_widths=None` = RELEASE_WIDTHS, pixels at 720/320 px as before); without
Chromium it raises FidelityFailure (fail closed); `chromium_widths=()` / CLI `--release-gate ft` is the explicit
opt-out (FreeType + the static check, which then decides), recorded as `release_gate` in the gate stats and the
CLI JSON. With Chromium, the static check (`line_break_risks`) is reported but no longer decides. Adaptive and
Trace use the same default.
Measured (`probe_r001_rates.py`, red team's corpora imported read-only, Roboto):

| corpus | strings | remap with measured boundary marks (current) | remap without marks (simpler) | marks placed from the Chromium measurement (simulation, not built) |
|---|---|---|---|---|
| r01 tokens, 0/320/480/720 px | 109 | 14 differ (87.2% pass) | 27 differ (75.2%) | 0 differ |
| r01 pairs L+P1+P2+N, 0 px | 124,848 | 1,418 differ (98.86%; the red team's count) | 4,730 differ (96.21%) | 0 differ |
| r03 finance `(-5,2%)`, 0/320/480/720 px | 60 | 60 differ at 0 px; 21 at 720/320 px (the red team's count) | 60 | 0 |
| r03 `kết quả--theo`, same | 60 | 60 at 0 px, 0 at 320-720 px | 60 | 0 |

The boundary marks are kept: without them the pass rate falls on every corpus (and on 51/51 fonts below).
51-font manifest (remap, `release_check` default): the core gate text passes on 51/51 (line breaking equal at
every width; without marks it fails on 51/51); the punctuated text (URL, quotes, dashes, phone numbers, `/`,
and one finance sentence with `(-5,2%)` and `=-0,4`) fails on 51/51, always and only in the finance paragraph,
which the FreeType-only gate passed on 51/51. Added time per document: median 3.6 s (gate text) and 3.0 s
(punctuated) against 1.2 s and 0.7 s FreeType-only; the line-break comparison itself is 0.5 s (0.7-0.8 s for a
1,017-word article). Residual: finance-style text is now refused in HTML (fail closed) instead of shipped
reflowed; the PDF path is unaffected. Placing the marks from the Chromium measurement of the original made
every probe string pass in the simulation; it was not built into Shield because the served text would then
depend on the Chromium build and Chromium would be needed at protect time (decision left open).
Tests: `test_r001_*`, `test_a3_cli_release_gate_auto_uses_chromium_for_every_mode`.

### R-002 Partial protection drops publisher styling; the gate passes - CONFIRMED; High; FIXED (gate + refusal)
The gate rendered Shield's own pages of the protected texts, never the publisher's page. Fix:
`fidelity.rewrite_check(doc, original_html, rewritten_html)` renders the publisher's page and the rewritten page
in Chromium at 1280 and 390 px (scripts disabled, network blocked; inside `[data-shield]` elements the font
Shield was given stands for the publisher's font, in both pages) and compares every `[data-shield]` element:
box (0.5 px), number of lines, pixels (profile limits), plus page height. Before comparing, the computed style of
every element that holds protected text is read from the original page; a style the protected text cannot
reproduce raises `UnsupportedStyle` (exit 2, JSON with `element`, `property`, `value`): a weight or style other
than the face given (bold, italic with one face), font-stretch, letter-spacing, text-transform,
word-break: break-all, hyphens: auto, font-variant-caps/numeric/position/east-asian, font-feature-settings,
font-variation-settings. The CLI runs it for HTML input under the default gate (`page_comparison` in the JSON).
Red team's r02 cases (Roboto, CLI default): bold, italic, uppercase + tracking heading, break-all URL,
hyphens:auto, small-caps -> refused naming the element and property (was exit 0); word-spacing and the plain
control -> pass (page comparison included). A rewritten page whose protected span was restyled fails the
comparison (test). Supporting bold/italic (one face per weight/style) or applying text-transform before coding
was not built. Tests: `test_r002_*`.

### R-003 Repeated verification reconstructs an innocent codeword through the report - CONFIRMED; Medium; MITIGATED (output + scope)
The report listed scores, z and per-copy bounds of the top candidates: a score oracle. Fix: the default output
(`tracer.report_text(rep)`, `tracer.summary(rep)`, CLI `verify` / `detect --verify` text and `--report` JSON)
carries the decision, the accused or indicated copy, the family-wise bound, observation counts, manifest
warnings, an integrity flag and the caveats; scores, z, thresholds, per-copy bounds, candidates and integrity
details need `report_text(rep, detail=True)` / CLI `--detail`, marked SENSITIVE (operator only). The library
`verify()` still returns the full dict (operator API). Not built (as instructed): rate limiting, alpha spending.
Residual: a decision-only oracle still leaks one bit per query; verification is an operator-side tool that must
not be offered to untrusted callers, and evidence fabricated by someone with oracle or registry access is
outside the statistical bound (INTEGRATION, KNOWN-LIMITATIONS). Test: `test_r003_*`.

### R-004 Composite fan-out font bypasses the library time budget - CONFIRMED; High; FIXED
`check_composites` bounded depth, not expansion (C_k = 2 x C_(k-1): 2^depth instances); the budget was checked
after `_check_used_extents`; fontTools' maxp overflow surfaced as a raw ValueError. Fix: intake computes the
expanded size of every composite bottom-up over the DAG (memoised; points of simple glyphs from their headers)
and refuses a glyph that expands to more than 4,096 component instances or 65,535 points (the uint16 maxp
limit), naming the glyph; `protect` checks the budget per shaped paragraph and per glyph outline; ValueError /
OverflowError / struct.error from the font build or serialisation become `UnsupportedFont`.
Measured (`probe_r004.py`): 63 fonts under VFE_shield_data/fonts*: largest expansion 7 instances / 1,167
points. Red team's construction (Be Vietnam Pro): depth 4/10/12 accepted, protect 0.2-0.6 s; depth 13, 14, 20,
32 refused at intake in 0.01-0.02 s (`input_rejected`, 8,192 instances). Residual: CFF charstring subroutine
expansion is not bounded beyond fontTools' own limits. Tests: `test_r004_*`.

### R-005 Retest Low items (red team, `7d62584`) - a, d documented / covered; b, c, e FIXED
* **R-005a** boundary marks label the class of the next code (WJ after `/` `!` `|` `}` = ASCII letter or digit
  next; `-` + WJ = digit next after a non-ASCII letter; ZWSP after `-` = ASCII letter next after a space; ZWSP
  after `‐ ‒ –` = digit next) and the clear share is text dependent (4.7% of non-space characters on prose, 18.5%
  on a number-heavy paragraph; number and URL skeletons readable): stated in KNOWN-LIMITATIONS §1. No letter or
  digit is served in clear.
* **R-005b** `alpha = 5e-324` was accepted and `verify` divided by zero: `check_alpha` now requires
  `ALPHA_MIN = 1e-30 <= alpha <= 1e-3` (InvalidParameter, exit 2).
* **R-005c** a mistyped `--registry` on `issue` / `detect` / `verify` created an empty SQLite file: read paths
  open with `Registry(path, create=False)` and refuse a missing file (exit 2); only `register` creates one.
* **R-005d** composite fonts ending in `internal_error`: covered by R-004 (intake refuses > 65,535 expanded points
  or > 4,096 instances; build errors are UnsupportedFont).
* **R-005e** ~1,000,000 characters of stacked combining marks ended in a raw HarfBuzz MemoryError: `protect`
  refuses a run of more than 30 combining marks on one base (Unicode stream-safe limit; Vietnamese needs 2);
  a MemoryError while shaping is `LimitExceeded`, and the CLI reports any MemoryError as a refusal (exit 2).
* **Resources.** There is no memory budget (a plain 4.53 M-character paragraph: remap 67 s, peak 1.97 GB). The
  default text cap is now 1,000,000 characters (`ProtectOptions.max_chars`, CLI `--max-chars`), was 5,000,000.
Tests: `test_r005b_*`, `test_r005c_*`, `test_r005e_*`.

### Claims register corrections after the red team's retest (C4, C11, C16)
The red team judged C4 misleading, C16 false and the "alpha divided by the attempts" clause of C11 invalid against
adaptive retries. BENCHMARK-REPORT's register now states what the final commit supports: C4 names the Chromium
line-break comparison, the remap refusals and the partial-protection page check; C11 replaces the clause by
"one decision per evidence file, made by the operator; reports withheld from evidence submitters"; C16 is
restricted to the measured cases with the new structural limits and the remaining gaps (no memory budget, CFF
subroutines, the budget covers `protect` and the release check, not every fontTools call).

### Trace mark family: default changed from `weight` to `yshift` (coordinator decision, measured)
Probe `remediation/probe_yshift.py` (`logs/yshift/probe_yshift.*`): 6 fonts (the first 3 dev and 3 held-out of
`bench_trace._fonts`: Literata, Montserrat, Nunito / Be Vietnam Pro, Crimson Pro, Dancing Script), corpus `page`
(450 words), unit core, Tardos, amplitude 0.001 em for both families, 10 PDF copies per font and family, copy 3
leaked, glyph channel only (layout 0 pt), alpha 1e-6. Raster = MuPDF renders of the leaked copy's PDF page at 96
dpi (DPR 1) and 192 dpi (DPR 2) under the Phase II simulated screen conditions (PNG, JPEG 75, JPEG 50, x0.8
resize, simulated phone photo), and 300 dpi pages under the simulated print-scan (`printscan`, `printscan200`).

| measure | `weight` | `yshift` |
|---|---|---|
| `pdf_check`, default profile (unchanged) | 0/6 pass (mean difference 4.4-7.8/255 > 4.0) | 6/6 pass (mean 1.9-3.1, blur 3.0-5.3) |
| (a) vector identification, all copies | 60/60 | 60/60 |
| (b) raster DPR 1: PNG / JPEG 75 / JPEG 50 / x0.8 / phone | 6/6 each (30/30) | 6 / 6 / 5 / 0 / 0 (17/30) |
| (b) raster DPR 2: PNG / JPEG 75 / JPEG 50 / x0.8 / phone | 6/6 each (30/30) | 6 / 6 / 6 / 6 / 0 (24/30) |
| (b) print-scan 300 dpi / 200 dpi | 6/6, 6/6 | 6/6, 6/6 |
| (b) wrong copy identified (72 raster decisions) | 0 | 0 |
| (b) median bit error, DPR 1 PNG / JPEG 75 / x0.8 / phone | 1.1 / 2.8 / 29.9 / 18.8% | 2.0 / 19.5 / 46.1 / 46.1% |
| (c) nulls: an all-zero-codeword copy and a copy of another registered document, decoded vector, DPR 1 PNG, DPR 2 JPEG 75 (36 decisions) | 0 accusations; 0 innocent codewords above threshold; max innocent z 4.7 | 0 accusations; 0; max 4.5 |
| (d) collusion of 2 and 3 copies (per-position mixing), vector and raster DPR 1 PNG, 8 trials per cell and font | 192/192 caught, 0 innocents accused | 192/192 caught, 0 innocents accused |

(a), (c) and (d) are equal. Raster identification is materially weaker for `yshift` after resampling: x0.8
resize and the simulated phone photo at DPR 1 (0/6 each) and the phone photo at DPR 2 (0/6); all misses are
"insufficient evidence", never a wrong copy. `weight`'s raster advantage is not available in the product: its
copies are refused by the unchanged gate (PDF 0/6 here, 4/51 on the 51-font set above; HTML 1/51 below). Decision,
following the coordinator's rule ((a) and (c) hold): `yshift` is the default (`TraceParams.family`, CLI `register
--family`); `weight` remains selectable and its copies remain subject to the same gate. No threshold changed.
Documents registered earlier keep their family (stored in the registry). The Phase II raster numbers (C8, red
team DPR 1 22/26, DPR 2 26/26) were measured on Chromium screenshots of `weight` HTML copies and do not describe
the default any more.

Trace HTML copies under the Chromium pre-check (`probe_trace_html.py`, 51 fonts, `logs/yshift/probe_trace_html*.json`,
`issue_copy` with `source=` as shipped):
* core gate text (2 slashes, an en dash, brackets): 0/51 for both families, all refused by the line-break
  pre-check before a copy is registered (median 1.9-2.2 s);
* plain prose (corpus `page`, 450 words; no line-break refusal): `weight` 1/51, `yshift` 9/51 pass; the others
  fail the release check, almost all on pixels (Chromium at 720/320 px in 47 resp. 41 cases; FreeType alone in 3
  `weight` cases; one `yshift` case, Playfair Display, on line advance, 26 font units); median 6.6-6.8 s per copy.
Trace HTML copies are therefore the exception; PDF copies are the Trace output. Tests run with the new default
(every test that does not name a family now exercises `yshift`).

## 5. Final round: red-team delta findings R-006..R-008 (2026-12-11)

Scope set by the coordinator: no new mechanisms. Probe scripts and logs in `remediation/`: `r006_debug.py`,
`patches/tests_r006.py`; `scan_cff_fonts.py`, `probe_r007.py`, `r007_sums.py`, `r007_cff2_time.py`,
`r007_quick.py` (imports the red team's `r05_resources.gen_cffsubr` read-only), logs `logs/r007/*`;
`r008b_probe.py` (`logs/r007/r008b_paragraph.txt`). Red-team findings: `redteam/findings/R-006..R-008`.

### R-006 `rewrite_check` sees only two viewports and no state / media-query styles - CONFIRMED; High; SCOPE CHANGED
Decision (coordinator): the space of publisher CSS is unbounded and is not chased. Partial protection of an
existing page (`html.rewrite`, CLI `--input page.html`) is now an EXPERIMENTAL opt-in like fragment mode:
without `experimental=True`, `ProtectOptions(experimental=True)`, `SHIELD_EXPERIMENTAL=1` or `--experimental` it
raises `ExperimentalFeature` (`experimental_feature`, features `['partial_protection']`; CLI exit 1, before the
font is read). `rewrite_check` is unchanged for opt-in users; INTEGRATION, KNOWN-LIMITATIONS and claim C4 state
that it compares 1280 and 390 px only, without media-query, state or print styles, and that the production HTML
path is whole-page / whole-block generation (`html.page`), where Shield writes the CSS.
Shield's own HTML: the protected-span classes now pin, with `!important`, font-weight / font-style /
font-stretch normal, font-synthesis none, font-variant / font-feature-settings / font-variation-settings normal,
font-size-adjust none, text-transform none, letter-spacing 0, word-break / overflow-wrap normal, line-break auto,
hyphens manual, text-rendering auto (plus kerning / ligatures / optical sizing off in the unit class; remap keeps
kerning as before). Before, the classes set letter-spacing 0, font-synthesis none and text-transform none
(plus kerning, ligatures, feature settings and optical sizing off in the unit class), without `!important`:
inherited weight, style, font-variant, word-break or hyphens, and host selectors more specific than the class,
changed a protected block embedded in a host page. Test `test_r006_generated_html_pins_glyph_and_line_break_styles_against_host_css`
(remap and unit): a protected block with hostile host CSS on the container and on `span` selectors renders with
the same computed styles and identical pixels (max difference 0) as without it; a host `!important` rule aimed at
the spans still changes it (documented, not claimed). Block-level properties (width, font-size, line-height,
font-size-adjust on the block, text-align, white-space) are the host's layout and are not pinned: font-size-adjust
on the block moves the line strut (found while writing the test).

### R-007 CFF subroutine bomb overruns the library budget - CONFIRMED; Medium; FIXED (bounded at intake)
`intake.check_charstrings` computes, without executing anything, how many operands and operators each glyph
executes when drawn, through subroutine calls (memoised per subroutine and entry state: stack depth, hint-mask
length, stems while the mask is unknown, width read, CFF2 vsindex) and `endchar` accent components (seac), and
refuses the font with `InputRejected` (structured: glyph, limit) above 200,000 per glyph. Values a subroutine
needs from its caller (subroutine index, accent code, blend count: Adobe FDK puts seac codes in subroutines) are
resolved by re-analysing that subroutine with the caller's literal values (memoised). Also refused: subroutine
nesting > 32, stack > 513, > 96 stems, calls outside the subroutine index, accent components that are themselves
compositions or form a cycle, arithmetic / conditional operators (fontTools cannot draw them), and analysis work
above 8 steps per CFF byte + 200,000. Fonts without subroutines take a fast path (a glyph executes at most one
token per byte plus its accent components). CFF2 fonts are converted whole at intake, so their total is bounded
too (30 M). The check runs before instancing and CFF2 conversion.
Corpus: 14,018 CFF/CFF2 files listed under VFE_shield_data, Font_Crawl, Bench_Font and VFE_fontsafe (read-only);
a 3,000-font sample (seed 20261211; the 40 largest and every CFF2 file always included) run with the limits lifted
(`logs/r007/corpus.jsonl`). 2,996 analysed, 1 unreadable fuzz sample. Largest glyph 64,307 operands and operators
(the 200,000 limit is 3.1x that), deepest nesting 11, longest stack 49 (width included), analysis work at most
1.47 steps per byte (budget 8), accent compositions in 39 fonts, caller-pushed values in 43. With the Type 2
values first used for nesting (10) and stack (48), three sampled fonts were refused: a fuzzing sample built for
infinite recursion (correct), Anak Manja Regular (nesting 11) and Rondouillard Bold (49 values); fontTools draws
both real fonts and Shield rebuilds the served font without subroutines, so these limits only bound the analysis
and were raised to 32 and 513 (both now pass the charstring check; Rondouillard is refused anyway for a 65 em
advance). No other limit changed after measuring. CFF2: the 40 real CFF2 fonts total at most 9.4 M operands and
operators (limit 30 M), intake 10-36 s CPU (instancing included).
Analysis time: median 0.09 s; the largest subroutinized fonts 10-20 s (27 MB TT2020, 7,273 glyphs: 20 s, refused
afterwards for its licence; Harano Aji Mincho 5.9 MB: 9.6 s CPU intake in total; NotoSansCJK 15 MB: 21-30 s, but
refused first for 65,535 glyphs). This cost is at intake, outside `max_seconds` (documented, R-008c).
Red team's fonts (`r05_resources.gen_cffsubr`, imported read-only; `logs/r007/redteam_bombs_final.txt`): levels 10
with 2.0 M and 10.0 M segments (9 KB, 41 KB) and levels 21 with 25.2 M segments (1,236 bytes) refused at intake in
0.036, 0.059 and 0.015 s ("expands to more than 200000"); before: 19-129 s CPU over a 20 s budget. Tests:
`test_r007_cff_subroutine_bombs_are_refused_at_intake_in_milliseconds` (the red team's doubling chain, a 12-way
fan-out at nesting 5, nesting > 32; a normal 3-way chain accepted), `..._accent_composition_is_counted...`
(caller-pushed seac code resolved; nested composition and cycle refused), `..._real_cff_fonts_pass_intake`,
`..._cff2_total_is_bounded...`. Not done: the per-glyph limit makes each glyph outline cost at most ~0.5 s, so the
per-outline budget check in `protect` is effective again, but no new budget was added inside fontTools.

### R-008 Delta Low items - (a) FIXED, (b) FIXED, (c) DOCUMENTED
(a) A refused Trace copy was marked only by a "[REFUSED: ...]" label prefix. The registry now has a `refused`
column (added to existing registries on open); `refuse_copy` sets it and leaves the label unchanged;
`Registry.copy_status` returns (index, label, refusal); `verify` takes candidates from `copy_records(...,
include_refused=False)` and reports `refused_copies_excluded`; `issue` refuses labels beginning `[REFUSED`. Test
`test_r008a_refused_copy_is_a_status_not_a_label_and_never_a_candidate`: exact evidence of a refused copy is not
identified (2 candidates, 1 excluded), a delivered copy still is, an old registry without the column migrates.
On migration, rows whose label begins with the old marker are marked refused (the safe side of the old ambiguity:
a delivered copy labelled that way is no longer accused rather than an undelivered one being accused).
(b) A single 1,000,000-character paragraph ran out of memory in HarfBuzz shaping (red team: 71 MB, 2.7 s CPU,
reported as a refusal). Measured on Lora, one child process per size: 100,000 characters shaped in 4.5 s (remap) /
7.1 s (unit), 250,000 in 14.6 / 10.7 s, 500,000 in 22.4 / 23.4 s, 1,000,000 ran out of memory in both. New
per-paragraph cap 100,000 characters (`ProtectOptions.max_paragraph_chars`, `LimitExceeded` with the paragraph
index), checked before shaping; the 1,000,000-character text cap is unchanged. KNOWN-LIMITATIONS no longer cites the
4.53 M-character paragraph as current behaviour. Test `test_r008b_one_paragraph_is_capped_below_the_shaping_memory_limit`.
(c) Documented in INTEGRATION (Time row) and KNOWN-LIMITATIONS: `--max-seconds` covers the release check (Chromium
start and renders), so it needs headroom; `max_seconds` is not checked inside one fontTools / HarfBuzz / Chromium
call nor in `load_font`, and there is no memory budget, so services that accept untrusted fonts or documents must
run Shield in a separate process killed by a wall-clock watchdog with a memory cap (the CLI's watchdog ends its
own process). The native crash the red team mentioned was not reproduced here.

### Test note
`test_r004_composite_fanout_is_refused_at_intake_by_its_expanded_size` timed the construction of its test font
(Lora load and save, 4-5 s on the loaded host in this round) together with intake and failed its 5 s bound in the
final run; intake itself refuses the fonts in 0.02 s. The test now builds the font before starting the clock; the
5 s bound is unchanged.

### Claims register (C4, C16)
C4 no longer claims partial protection: it is experimental, and the rewrite check's scope (1280 / 390 px, no
media-query, state or print styles) is stated; the claim covers whole-page / whole-block output with the pinned
span styles. C16 now lists the CFF expansion limits with the red team's bombs refused in milliseconds, the
paragraph cap, and the remaining gaps (no budget inside one library call or in `load_font`, no memory budget).
