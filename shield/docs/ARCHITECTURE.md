# VFE Shield - architecture (Phase II engine, 2026-12-10; red-team remediation 2026-12-11)

Shield is a new top-level package `shield/` next to the VFE engine. It imports `font_safety` (intake),
`license_core` (Ed25519 signatures) and `font_profiler` (profile recorded in Adaptive plans, analysis only) and
nothing else from the engine; no existing engine module was modified.

```
shield/
  errors.py        ShieldError hierarchy (stable `code`, JSON `to_dict()`)
  buildmode.py     standard | no-variants | strict (switch off patent-sensitive mechanisms; not legal advice)
  cli.py           python -m shield protect | register | issue | detect | verify | bench
  core/            anti-extraction engine
    keys.py        HMAC_DRBG (SP 800-90A, SHA-256) + domain-separated derive(); every random choice is keyed
    intake.py      the only door for untrusted fonts (font_safety, limits, variable/colour/CFF2 policy, licence)
    textplan.py    NFC normalisation, HarfBuzz shaping into display units (glyph clusters), control handling
    linebreak.py   which characters remap codes, WJ/ZWSP at served/coded boundaries, line-break risks (F-005)
    outlines.py    outline ops <-> glyf/CFF, rounding, path helpers
    fragment.py    lens-junction fragmentation of glyph outlines (vectorised geometry)
    builder.py     subset font builders (remap font / glyph font), metrics, name/licence handling, WOFF2
    protect.py     protect(): plan -> codebook -> font -> ProtectedDocument (encode() = code strings per copy)
    fidelity.py    fidelity gate: FreeType/HarfBuzz renders, Chromium renders, profiles, release_check
    html.py        HTML emitter (@font-face data URL, spans, a11y modes, partial protection of marked blocks)
    pdf.py         PDF writer (Type0/Identity-H, embedded subset, no ToUnicode or decoy ToUnicode, layout slots)
  trace/           per-copy fingerprinting
    variants.py    glyph variant families (weight = signed contour offset; yshift/xshift; jitter = Vision probe)
    codes.py       Tardos / balanced codewords, soft symmetric score, Bernstein bound, payload framing + ECC
    registry.py    SQLite registry (issuers, documents, copies) + IssuerKey (master secret, Ed25519 seed)
    tracer.py      register / issue (HTML, PDF) / vector extraction / verify / forensic report / manifests
    raster.py      reference-assisted raster decoder (screenshots via Chromium references, PDF pages via MuPDF)
    layout.py      PDF word-shift channel (vector + raster decoders)
    align.py       anchored alignment of observed units to the document (vector decoders)
  adaptive/        gate-driven mode router: remap -> unit (production); fragment-3 -> fragment-2 -> unit ->
                   remap with the experimental opt-in; returns the build it gated (font profile recorded only)
  lab/             attacks (L0-L3), baselines (B0-B2), corpora, font manifest, metrics, distortions, OCR harness
                   (Tesseract vie via tesseract.js, RapidOCR), benchmarks, study kit, report generator
  docs/            this file, EXPERIMENT-LOG, BENCHMARK-REPORT, KNOWN-LIMITATIONS, INTEGRATION, RESEARCH-PLAN
  results/         benchmark JSON (config + environment + per-trial rows)
```

## 1. Core: protect()

Input: a `FontSource` from `intake.load_font(bytes)` and a list of paragraph strings.

1. **Intake** (fail closed): size limit (30 MB) -> `font_safety.check_container` -> lazy parse + `check_font`
   -> guarded full parse (every parser exception -> `InputRejected`, MemoryError -> `LimitExceeded`) ->
   policy: glyph count <= 65,000 (WOFF2 / variable <= 6,000, F-007), declared metrics <= 16 em (F-009),
   composite references / cycles / depth from the raw glyf records (F-007), colour fonts rejected unless
   allowed, CFF2 rejected, variable fonts
   instantiated at the default (or a given) location with overlap removal, or rejected (`variable='reject'`)
   -> licence: `OS/2.fsType` (restricted licence -> `LicenceRefused`; preview/print only -> refused for
   modification), non-OFL fonts need `licence_ack=True`, OFL Reserved Font Names trigger a rename.
2. **Text plan**: NFC (decomposed Vietnamese input is composed), whitespace policy, HarfBuzz shaping with the
   source font (script/language guessed like a browser, `vi` language system). Each paragraph becomes units:
   `ink` (one glyph cluster: appearance + advance including kerning), `space`, `control`. Characters the
   font cannot draw: `missing='error'` (default, `MissingGlyphs`), `'notdef'` (visible .notdef box, listed in
   `doc.missing`), `'keep'`.
3. **Codebook** (keyed by the document key): each symbol (appearance + advance) gets `homophones` codes from
   the BMP Private Use Area (spill to plane-15/16 PUA), or from the decoy alphabet (`codes='decoy'`: 168
   Latin letters without canonical decomposition, so NFC/NFD by a CMS cannot split them; spill to PUA).
4. **Modes**
   * `remap` (production default): subset of the original font, original glyphs copied under the codes for
     letters, marks and digits; punctuation, symbols and spaces keep their own code points (plain cmap
     entries) so browsers break lines as in the original, with WJ/ZWSP inserted at the served/coded
     boundaries where Chromium's pair rules differ (F-005); GSUB/GPOS kept and the `latn` script mirrored
     into `DFLT` (PUA is script Unknown in browsers). Pixel-exact in Chromium.
   * `unit`: one new simple glyph per symbol (the shaped cluster flattened into one outline, kerning folded
     into the advance), hinting dropped, `lsb = xMin`.
   * `fragment` (experimental, S-01): each unit is cut into 2-3 pieces by keyed straight cuts with lens junctions (overlap
     half-width `w(s) = min(Wmax, slope * d(s))`, crossings >= 55 deg, clearance 0.025 em from parallel edges);
     pieces are zero-advance glyphs stacked at one pen position, the last carries the advance ('stack').
5. **Build**: glyph font (glyf or CFF, matching the source), `hhea`/`OS/2` vertical metrics and fsType copied,
   `post` format 3, name table renamed with a "VFE Shield" note, licence text carried. WOFF2 for HTML.
6. **Encode** (`ProtectedDocument.encode`): code strings per paragraph for one copy (homophone choice,
   optional Trace variant per position).
7. **Fidelity gate** (`fidelity.gate_ft`, `gate_chromium`): reference paragraph shaped once with the original
   font, lines cut by cluster, rendered at several sizes with FreeType; the protected codes rendered with the
   protected font at the same pen positions; metrics: max/mean diff on ink, blur(sigma 1 px) max, counts of
   pixels > 16/32/64, SSIM, advance error; every size must pass every criterion (REMEDIATION-LOG C-02).
   Profiles (pre-registered, EXPERIMENT-LOG G1): strict and default.
   Glyph modes are compared with the unhinted original (`strip_hinting`); the hinting loss itself is the
   "renderer delta" reported separately. `protect` itself does not run the gate; the CLI does (fail closed,
   exit code 3) and integrators must (INTEGRATION.md). The gate used on every output path is
   `fidelity.release_check` (A3, F-005): the served WOFF2 decompressed as a browser would, the served codes,
   the FT gate, a UAX #14 line-break-risk check, optionally Chromium at 720 and 320 px; it records the
   SHA-256 of the gated font and codes. Glyph renders are bounded (glyphs > 16 em refused, numpy bitmap
   access, F-009); `protect` and the gate take time budgets (F-007).

Emitters: `html.page()` (whole page; protected spans pin glyph and line-break styles with `!important`, R-006)
and `html.rewrite()` (partial protection, experimental since R-006: only elements with
`data-shield`), a11y modes `none` / `label` / `deferred`; `pdf.write_pdf()` (glyph modes only).

**Adaptive** (`shield.adaptive.choose`): tries a fixed candidate list (production: remap, unit; research
routing with the experimental opt-in, EXPERIMENT-LOG AD1: fragment-3, fragment-2, unit, remap), builds each
once on the whole text with the caller's key and runs `release_check` on that build.
Objective `protection` (default) returns the first passing candidate; `size` / `fidelity` gate every candidate
and return the passing one with the smallest WOFF2 / lowest mean pixel difference. The `Plan` carries every
attempt and its gate result. If nothing passes it raises `FidelityFailure` with the attempts (fail closed).
With `with_profile=True` the font profile from `font_profiler` is recorded in the plan for analysis only
(off by default; REMEDIATION-LOG E-01).
Defect A3 (found at the end of Phase II, fixed in REMEDIATION-LOG A3): candidates used to be gated on a
build keyed with `derive(key, 'adaptive-gate', name)` while the document returned was built with `key`; the
plan now returns exactly the gated build, its codes (`plan.codes`) and its `GateResult` (`plan.gate`).

## 2. Trace

* `register_document(reg, key, font, paragraphs, TraceParams)` builds ONE protected document containing all
  variants (v0/v1 per symbol), stores the model (paragraph units, chains, codes, glyph advances, font) and a
  signed document manifest in the registry. Positions = ink-unit occurrences (one bit each).
* `register_document`: doc_id = 128 random bits (`secrets`, F-006); a duplicate id is a `RegistryConflict`
  before any work. The issuer id is bound to the key's public-key fingerprint (F-008).
* `issue_copy` / `issue_copy_pdf`: copy index from the registry plus a fresh random 128-bit nonce per issuance
  (F-003); codeword `X = codeword(master, doc_id, idx, nonce, p)` (HMAC_DRBG); the HTML/PDF draws variant
  `X_i` at position i; with the original font (`source=`) each copy is checked before it is returned (HTML:
  release check incl. Chromium line breaking; PDF: `fidelity.pdf_check`), else it reports "NOT GATED"; a signed copy manifest (doc id, issuer id,
  `copy_tag` = HMAC of the copy index, Ed25519 signature) goes into `<meta name="shield-trace">` / PDF Info.
  With `layout_pt > 0`, PDF copies also carry word shifts from an independent balanced code (domain `|layout`).
* Decoders produce per-position LLRs (NaN = not observed):
  * vector HTML: code points -> glyph chains -> (symbol, variant), aligned to the document with a sequence
    alignment (works on excerpts); vector PDF: glyph ids from MuPDF text trace; layout: word origins.
  * raster: render references R0 (all v0) and R1 (all v1) of the registered document in Chromium at the
    estimated device scale (or with MuPDF at the estimated dpi), register the capture (SIFT + RANSAC
    similarity, ECC affine refine, per-line translation refine), fit gain/offset and a Gaussian blur, then
    `LLR_i = sum_box (O - M) * (R1 - R0) / s^2` over the unit box (matched filter, noise s from MAD).
    Combined PDF copies are decoded in two stages (layout slots first, then glyphs against references laid
    out with the decoded slots).
* `verify`: soft symmetric score `S_j = sum_i tanh(LLR_i/2) (X_ji - p_i)/sqrt(p_i(1-p_i))` for every
  registered copy; Bernstein bound for an innocent (independent) codeword; per-copy threshold at
  `alpha / N_copies` (family-wise alpha = 1e-6 default). Decisions: `copy identified`, `several copies
  identified (collusion or mixed evidence)`, `insufficient evidence`. Payload mode: keyed 32-bit MAC decision
  only (payload codewords are correlated; no Bernstein bound; CRC-32 was replaced because its linearity let
  three colluders forge an innocent copy's codeword, REMEDIATION-LOG C-01). The report names a copy, never a
  person. Vector evidence is aligned to the document by symbol id with `trace/align.py` (anchored, ~linear).

### Anti-framing analysis (who can make an innocent copy look guilty)

The accusation test is a per-copy bound: for a copy whose codeword is independent of the evidence, the
probability that its score reaches the threshold is <= alpha / N_copies (Bernstein, for ANY observation). The
codeword of copy j is HMAC_DRBG(master, doc_id, j, nonce_j) with a random per-issuance nonce, so independence
holds for everyone who does not know the master secret, also across registry restores and registry copies.
Consequences, party by party:

| Party | Can they frame a specific innocent copy? | Why / what limits it |
|---|---|---|
| Outsider with any number of published copies | No (bound holds) | Codewords are pseudo-random under the secret; editing, mixing or forging marks cannot correlate with an unseen codeword. |
| Coalition of recipients (mixing their own copies) | No, beyond the bound (Tardos/balanced) | Innocent codewords are independent of the coalition's copies; the coalition can only make evidence point at its members or at nobody (H9 measures how often it escapes). Payload mode has no such bound: with the old CRC-32 framing three colluders could forge an innocent copy (C-01); with the keyed MAC a forgery verifies with probability 2^-32. |
| Anyone who copies a manifest from copy A onto copy B | Not by the marks | Manifests are signed but only hints: the decision uses the marks; a manifest that disagrees with the marks is reported as such. |
| Someone with write access to the registry | Yes, by relabelling | The `copies` table (copy index -> label) is NOT signed in v1; relabelling makes a correct copy identification name the wrong recipient. Mitigation (not built): sign each copy record and verify on report. |
| Holder of the issuer master key (the issuer, or a thief) | Yes | They know every codeword and can synthesise matching evidence. The issuer is trusted; there is no buyer-seller (asymmetric) protocol in v1. |
| A verifier who tries many decodings / crops / alphas and reports the best | Inflates the error | alpha is per verify() call; K attempts on the same evidence need alpha / K (Bonferroni). Reports must state the number of attempts; the CLI performs one decision per evidence file. alpha outside (0, 1e-3] is refused (F-008). |
| An operator who restores a registry backup or runs a second registry from one file (F-003) | No (since the nonce fix) | Before: the re-issued copy index gave the new recipient the leaker's codeword (red team: innocent accused, bound 1.9e-15). Now each issuance has its own nonce; a leak of a copy the registry no longer holds matches no record ("not issued from this registry"). Copies issued before the fix keep the old derivation. |
| Two registrations in the same clock tick (F-006) | No (since random doc ids) | Before: doc_id from the key and `time.time_ns()` collided across registries (innocent accused, bound 5.6e-30). Now 128 random bits, collisions refused, and the per-copy nonce makes codewords independent even if ids collided. |
| A verifier with the wrong or a mistyped key file (F-008) | No | Verification only loads keys and refuses a key whose fingerprint the registry does not hold; it used to create a new key and report the guilty copy as "insufficient evidence". |

Keys: one issuer master secret (32 bytes) in `VFE_shield_data/keys/*.json`; everything else is derived:
document core key `derive(master, 'doc-core-key', doc_id)`, Tardos biases and codewords, copy tags, layout
codewords, Ed25519 seed `derive(master, 'ed25519-signing-seed')`. The registry holds the issuer public key.

## 3. Build modes and the two US patents (engineering view; NOT legal advice)

| Mechanism | Where | US 9,442,898 (claim 1 elements as read in RESEARCH-PLAN) | US 10,755,375 (model summary) | standard | no-variants | strict |
|---|---|---|---|---|---|---|
| homophones: several codes per glyph | Core codebook | "first and second unique code" for two instances of one character | - | experimental opt-in only (default 1, S-01) | off (1) | off (1) |
| new glyph data that looks like the original (unit/fragment outlines) | Core unit/fragment | "modify glyph data ... substantially identical" | - | on | on | off (remap only) |
| per-unit advances (kerning folded in): one letter may be drawn by glyphs that differ only by advance | Core unit/fragment | possibly "first and second modified glyph" - question for counsel | - | on | on | off |
| Trace glyph variants (v0/v1 per position) + matched-filter decoding | Trace | all elements of claim 1 plausibly touched | codebook of perturbed glyphs per symbol, distance decoding | on | off | off |
| PDF word shifts (layout channel) | Trace | - | - | on | on | n/a (needs glyph mode PDF) |
| signed manifest | Trace | - | - | on | on | n/a |

`no-variants` keeps Core unit (and experimental fragment) and Trace = layout channel + manifest (PDF only).
`strict` leaves cmap-shuffle-class Core only. Switch: `SHIELD_BUILD_MODE` or `--build-mode`.

### Per build mode: security, compatibility, accessibility, privacy, patent risk

| | standard (default; homophones 1, fragment / decoy / partial protection off unless experimental) | no-variants | strict (remap only) |
|---|---|---|---|
| Security (what it stops) | Text-layer extraction of letters and digits (L0). Nothing against L2 compose / frequency / OCR (F-001). Trace: copy identification from unprocessed leaks; marks removable by one recipient (F-002). | Same Core. Trace only in PDF (layout channel + manifest), removed by re-typesetting. | L0 only; no Trace. |
| Compatibility | Remap: pixel-identical in Chromium 153/Windows, line breaks measured equal there (F-005); unit needs the Chromium release check (7/51 fonts differ). Other browsers untested. | Same as standard Core. | Remap only; widest font coverage (no outline rewriting). |
| Accessibility | `a11y=none` hides protected text from assistive technology; `label` gives it back (and to ARIA crawlers); `deferred` needs a key provider and reveals paragraph lengths. Same in all modes. | same | same |
| Privacy | Registry stores the document text and pseudonymous labels; manifests name the issuer and copy tag; the served font names its base font and Shield. | Same, PDF only for Trace. | No registry. |
| Patent risk (engineering reading, not legal advice) | Trace glyph variants touch every element of US 9,442,898 claim 1 as read; unit/fragment outlines and per-unit advances are questions for counsel; homophones are off by default. | Removes the glyph variants; unit outlines remain. | Lowest: no new glyph data, no variants, no homophones. |

## 4. Data and reproducibility

* Benchmark fonts: `shield/results/font_manifest.json` (51 families, sha256 of every file, dev/held-out split
  by sha256 of the family name). Files under `VFE_shield_data/fonts*`.
* Corpora: `shield/lab/corpus.py` (Truyện Kiều, Tắt đèn from vi.wikisource, self-written texts).
* Every benchmark writes `shield/results/*.json` with `config`, `environment` (versions; git commit, dirty
  flag and per-file sha256 of `shield/**/*.py` taken at process start) and rows;
  `python -m shield.lab.provenance` ties each results file to a commit.
* Seeds: fixed in each benchmark module (`SEED`), all randomness through HMAC_DRBG or numpy with fixed seeds,
  except Trace document ids and per-copy nonces, which are random as in production (F-003, F-006): Trace
  reruns reproduce decisions and rates, not individual z values (EXPERIMENT-LOG P1).
