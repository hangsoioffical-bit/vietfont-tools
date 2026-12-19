# VFE Shield — Phase I research and plan (Mythos, 2026-12-10)

Status: plan handed to Agent A (implementation). It is a direction, not a fixed specification: change it when
an experiment shows something better, and write down why.

Worktree `C:\Users\Admin\Documents\VFE_shield`, branch `research/shield-1012`, baseline `b152881`
(production engine 3.0). Data, fonts, models, caches and bulky artifacts live outside the repo in
`C:\Users\Admin\Documents\VFE_shield_data\`.

## 1. Prior art (what exists, how it works, where it breaks)

| Work | Mechanism | Measured or admitted weakness | Take-away for Shield |
|---|---|---|---|
| **Sans AI** (RMIT + Public Letters + TBWA, released 2 Dec 2026; Chrome extension v4.5.7/8, PDF converter; no standalone font, no published licence) | Per-document random Private Use Area code for each of **76 characters**; text chunked 2–4 chars, stored reversed inside bidi overrides with zero-width characters; per-snippet TrueType font, outlines jittered ±2 units, ~35% of curve segments split; PDF mode shuffles draw order and overlays invisible decoy glyphs; monospaced (Courier metrics) | Independent test (M. Grebäck, 5 Dec 2026, 5 samples): decoded 5/5 from the scraped HTML in ~0.2 s by drawing each glyph and matching it against the template fonts shipped in the extension; screenshot + Tesseract 4/5. Audit: 78 glyphs of 395 promised, ŋ/ṉ fall through. ~32 KB overhead for one sentence. Breaks copy, search, translation, screen readers. **No Vietnamese.** RMIT itself: image-based text recognition reads it | The mapping is not the secret: the font is the codebook. Jitter does nothing against template matching. A serious product must state this openly and compete on cost-to-attack, coverage (Vietnamese), typography, size, speed and honesty |
| **ShieldFont** (S&A Studio / Playtype, AGPL code, 2026) | Word-level decoy: content words replaced in HTML by other real words; one prebuilt font per mapping variant restores them with GSUB ligatures (~12k pairs); English only | All pairs recoverable from the shipped font (README says so); fixed mapping, no rotation; OCR/headless browser read it; own filter test: ~10% of pages still pass FineWeb-Edu after shielding | Decoy text (plausible, not gibberish) is a distinct, useful goal: gibberish is trivially filtered, decoys poison. GSUB word ligatures do not scale to Vietnamese per-document use; but a *letter-level* decoy alphabet does |
| noscrape, font-obfuscator, TuringFonts, FontEnigma (open source) | Shuffle cmap / glyph order per build | Glyph-shape matching, OCR | Same class as Sans AI |
| **US 9,442,898** (Oracle, priority 2012-07-17, US-only family, shown active to 2034) | Claim 1 (read verbatim): generate a font; *modify glyph data* so the glyph looks substantially identical; map a unique character code to the modified glyph; replace a first and a second instance of the same character with a first and a second unique code mapped to a first and second modified glyph | — | **Freedom-to-operate risk in the US** for "homophonic codes + modified glyphs". Not legal advice; owner needs a patent attorney before any US commercial launch. Record every design decision that touches this |
| **US 12,574,240** (Dropbox, priority 2024-04-24) | Content-management workflow that stores an obfuscated (homoglyph / hidden character) version of content; claims not read | — | Low relevance to a font engine; flag only |
| **FontCode** (Xiao, Zhang, Zheng, TOG 2018) + **US 10,755,375** (Columbia, priority 2017-02-24, US-only, active to 2038) | Per-letter codebook of perturbed glyphs from a font manifold (~1.8 bit/letter), CNN per letter per font to recognise, CRT error correction; survives PDF→image and print-photo at large sizes | Needs a learned manifold and CNN per font (3 fonts shipped); OCR errors unrecoverable; patent claim 1 (model summary, not verbatim): codebook mapping each symbol to a set of glyphs, one per code symbol, and distance-metric decoding | Engine-first alternative: generate variants geometrically from any font, decode with matched filters. **Same US FTO flag** as above |
| **GlyphShield** (AAAI 2026, Sun, Lu, Fang, Ling et al.) | Abstract only (full text unreachable on 10 Dec): end-to-end *vector font* watermark, glyph shape changes learned through a differentiable SDF rasteriser; targets screenshot, print, photo | Needs trained encoder/decoder networks; numbers not verified by us | Confirms vector-glyph watermarking is the current research front; we do the non-neural version first |
| **TRACE** (arXiv 2603.12873) | Moves stroke endpoints with a diffusion model (1 bit/char); extraction geometric; screenshot 92–100%, print-scan 89–100%, print-camera 86–100% at 12–36 pt | Diffusion editing (GPU), raster not vector, no ECC, no collusion, no false-positive rate | Structural (endpoint/terminal) features survive print-scan better than edge pixels. No one reports false-positive rates or collusion: that is our opening |
| AutoStegaFont, Qi et al. 2019, stroke-edge PDF watermark (2023) | Font/edge-pixel watermarks | AutoStegaFont print-scan 64–88% | Edge-only features are fragile |
| Brassil et al. 1994–95 (line/word shift; US 5,629,770 expired) | Shift lines/words by fractions of a point; line shift is the most robust to photocopy; word shift needs the original | Low capacity, needs original for word shift | Layout channel is public-domain technique, robust in print, good second layer |
| **Tardos codes** (Tardos 2003; Škorić et al. 2006–08; Laarhoven–de Weger 2014) | Probabilistic binary fingerprint, symmetric score; length ≈ ½π²c²·ln(n/ε) with the CLT refinement | Length quadratic in coalition size c | Use for collusion resistance on long documents; fall back to ECC-ID mode on short ones |
| CAPE "Out of Sight" (arXiv 2607.08180) | Invisible Unicode perturbation against LLM compressors | Stripped by Unicode normalisation | Different layer; not a font defence |

Sources are listed at the end. GlyphShield details and the FontCode/Dropbox claim text are **unverified** beyond
what is stated; do not cite numbers for them.

## 2. Phase I experiments (reproducible: `shield/research/phase1/`)

### E1 — mapping recovery (`e1_mapping_recovery.py`, results `e1_results.json`)
Fonts: Crimson Pro, Dancing Script, EB Garamond, IBM Plex Mono (two more fonts hit a prototype bug in the
jitter path and are reported as errors, not hidden). Text: 62 distinct Vietnamese characters.

| Defence | Per-glyph match, font known | Per-glyph match, font unknown (5-font bank) | Adaptive cluster match, font known |
|---|---|---|---|
| V0 random PUA remap (Sans AI class) | 100% | 10–90% (script font 10%, text fonts 66–90%) | — |
| V1 V0 + outline jitter ±2 units | 98–100% | 8–90% | — |
| V2 each letter = 2–3 overlapping fragment glyphs | 10–13% | — | **95–100% in ~1.5 s** |

Findings:
1. Remapping (with or without jitter) falls to per-glyph template matching. Confirms the public Sans AI break.
2. Fragmentation defeats only the naive attacker. An attacker who shapes or composes clusters wins.
3. An unknown *display/script* font already cuts a generic template bank to ~10%: the attacker then needs OCR
   or font identification. Font choice matters more than jitter.
4. Fragment seams: with a 1.2%-em overlap the composed letter differs from the original by 7–19/255 on
   average at 48 px (worst 78), caused by cubic→quadratic conversion and integer rounding in the prototype.
   Needs native-curve preservation and a render-diff gate.
5. Engineering trap found: `hmtx.lsb` must equal `xMin` or FreeType/Chrome shift every glyph (VFE bug A36,
   `tools/fixlsb.py`). The first E1 run was wrong because of it.

**Consequence: no font-only scheme stops an attacker who renders.** Shield's honest value is a ladder of cost:

| Level | Attacker | Sans AI | Shield target |
|---|---|---|---|
| L0 | reads DOM text / PDF text layer (almost all crawlers today) | stopped | stopped |
| L1 | per-glyph template match with the document font | broken in 0.2 s | defeated (fragments, no letter-shaped glyph, homophones) |
| L2 | adaptive: composes clusters / shapes with HarfBuzz, matches with a font bank | broken | degraded: needs the exact base font or OCR; per-document diversity; measure |
| L3 | renders the page, runs OCR / a vision model | not stopped | **not stopped**; optional "Vision" geometry may raise CER at a readability cost; measure honestly |

### E2 — geometric watermark channel (`e2_watermark_channel.py`, results `e2_results_lora.json`)
Lora Regular, 11 pt text, 23 letters × 40 trials, naive reference-assisted matched filter (single glyph,
5-phase template set). Bit error rate per glyph:

| Variant | 96 dpi clean / JPEG50 | 144 dpi clean | 300 dpi clean | 300 dpi scan-like (blur+gamma+noise) |
|---|---|---|---|---|
| weight +8 units | 0.13 / 0.14 | 0.03 | 0.00 | 0.35 |
| weight +12 units | 0.06 / 0.07 | 0.005 | 0.00 | 0.18 |
| x-scale +4% | 0.15 / 0.17 | 0.11 | 0.035 | 0.10 |
| y-shift 30 units | 0.29 / 0.29 | 0.16 | 0.00 | 0.00 |
| y-shift 15 units | 0.39 | 0.35 | 0.15 | 0.16 |

Findings:
1. Sub-pixel single-glyph variants are a noisy channel at screen resolution (raw BER 6–39%). A watermark that
   needs every glyph right will fail; one built as a **coded soft-decision channel over hundreds of glyphs**
   is feasible: at BER 0.15 capacity is ~0.39 bit/glyph, so a 64-bit payload needs a few hundred glyphs
   (about one paragraph), and a page carries thousands.
2. Weight changes vanish under gamma/blur (ink spread imitates weight). Position features (y-shift) survive
   scan-like distortion but need a reference frame: decode **relative to neighbouring glyphs on the line**,
   not absolute.
3. The naive detector is the bottleneck. Line-level registration with the known text, templates rendered
   through an estimated blur/gamma model, and log-likelihood-ratio aggregation should cut BER a lot. This is
   the main algorithmic work of Trace.
4. In vector form (PDF/HTML with the font) the variant is read exactly from glyph ids/outlines: BER 0. The
   common leak (a forwarded PDF) is the easy case; screenshots are medium; print-scan is hard.

## 3. Repository audit (what to reuse)

Verified by reading the code, not by name.

| VFE Core part | Verdict | Why |
|---|---|---|
| `font_safety.py` (`check_container`, `check_font`, `check_file`, `check_glyf_composites`) | **Reuse as the intake gate** | Pre-parse guards against malformed/hostile fonts; already red-teamed (RT-06/07/21). Shield takes untrusted fonts and documents |
| `font_profiler.py` (`profile_font`, `fingerprint`) | **Reuse for Adaptive** | Gives stem widths, contrast, script/pixel/display class with confidences: inputs for choosing variant amplitudes and fragment strategy |
| `font_inspect.py` (`glyph_rings`, `raster`, `Source`, `compare`) | Reuse for measurement where convenient | Shapely-based flattening and raster; check speed before using in hot loops |
| `web_engine.validate_font`, `quality.diagnose` | Reuse as an **output sanity gate** only | They validate Vietnamese-letter fonts, not arbitrary remapped fonts; expect to adapt or wrap |
| `tools/vnfont.py` | **Do not import** | Script with module-level state (`CFG`, `IS_CFF`, `UPM`) built for one job; copy ideas (curve handling, `union`), not code paths |
| `weight_tool.py` (`stem_width`, `_grow`) | Reuse idea/code for weight variants | pathops-based offsetting with island handling |
| `tools/otf2ttf.py`, `tools/ttf2otf.py`, `tools/fixlsb.py`, `tools/winfix.py` | Reuse knowledge | CFF↔glyf conversion and the LSB/winAscent traps |
| `license_core.py` | Reuse for **signing manifests** | Pure-Python Ed25519 with RFC self-test; no new crypto. Keys stay outside the repo (`../VFE_secrets` pattern) |
| `aesthetic_critic.py`, mark/bar strategies, `strategy_router.py` | Not needed in v1 | They build marks; Shield keeps existing precomposed letters. The router *pattern* (profile → plan → fallbacks) is the model for Shield Adaptive |
| `browser_engine/` | Later | A browser (Pyodide) build of Shield Core is plausible because it only needs fontTools; pathops/HarfBuzz have JS stand-ins. Not in v1 |
| Tests (`tests/`, pytest), bench fonts (`../Bench_Font`), store fonts | Reuse | Regression: Shield must not change any existing engine file's behaviour; run the engine tests you touch |

Shield is a **new top-level package `shield/`**; it must not modify existing engine modules unless a shared fix
is clearly needed (then keep it minimal, tested, and listed in the hand-off).

## 4. Threat model

**Assets.** (a) Text published as HTML or PDF. (b) For Trace: the ability to tell which issued copy a leak came from.

**Adversaries.**
- T0 bulk crawler: reads HTML text nodes / PDF text layer, no rendering.
- T1 targeted scraper with the font file: per-glyph matching, frequency analysis, cmap/GSUB inspection.
- T2 adaptive scraper: knows Shield's design and source code (Kerckhoffs), shapes text, composes clusters, has
  a large font bank, automates per document.
- T3 rendering attacker: headless browser + OCR / vision model.
- T4 leaker (Trace): holds one legitimate copy; may re-save, convert, print-scan, screenshot, crop, retype.
- T5 coalition (Trace): c leakers compare copies and mix/average them; may try to frame an innocent recipient.
- T6 malicious input: hostile font or document meant to crash, hang, or exhaust the engine.

**Goals.** Stop T0 completely. Make T1's standard tools fail. Raise T2's per-document cost and remove any
universal decoder table. Do not claim to stop T3; measure it. For Trace: identify the copy for T4 across
digital re-saves and screenshots with a calibrated false-positive bound; survive print-scan when enough text
is available; bound the accusation error under T5 with a stated coalition size; never accuse on weak evidence.

**Non-goals / stated limits.** Content a human can read can be transcribed or OCR-ed. Retyping destroys every
glyph and layout mark. Replacing the font destroys glyph marks. A fingerprint identifies a *copy*, not the
person who leaked it. The issuer is trusted (no protection of recipients against a dishonest issuer in v1).

## 5. Architecture (proposed)

```
shield/
  core/        intake (font_safety) · text plan (NFC, clusters, per-run fonts) · keyed codebook (HMAC-DRBG)
               · font builder (subset, remap, homophones, fragments, kerning carry-over, WOFF2)
               · emitters: html (span + @font-face, a11y modes) · pdf (embedded subset, ToUnicode policy)
               · fidelity gate (render original vs shielded, pixel/metric diff, fail closed)
  adaptive/    font profile + content stats -> strategy (levels, fragment plan, homophone count, variant
               amplitudes) with multi-objective scoring (protection, fidelity, bytes, time) and fallbacks
  trace/       encoder (variant choice per glyph instance, layout channel, signed manifest)
               · codes (payload framing, ECC, Tardos) · decoder (vector / raster, blind / reference-assisted)
               · registry (SQLite: document, issue, copy id, seeds; pseudonymous ids only)
               · verifier (calibrated score, p-value, evidence, "insufficient evidence")
  lab/         attack suite (L0–L3), OCR harness, distortion simulators, benchmark runner, reports
  cli.py       python -m shield protect | issue | detect | verify | bench
  docs/        this plan, architecture, experiment log, known limitations, integration guide
tests/test_shield_*.py
```

Design ideas to test, not to assume:
- **Homophones double as the Trace carrier.** Each character gets K codes; each code's glyph is a slightly
  different, visually equivalent variant. Which homophone appears at each position is chosen by the Trace
  codeword, so anti-extraction and fingerprinting share one mechanism, and the mark survives rasterisation
  because variants differ in shape. (Note the US patent flags in section 1; keep a build option where
  homophones are identical outlines and Trace uses layout only.)
- **Fragments with shared pieces.** Cut letters so that pieces repeat across letters (stems, bowls), so a
  piece does not identify a letter; compose by advance-0 pieces or GPOS. Test whether sharing is feasible
  with a pixel-exact fidelity gate.
- **Decoy alphabet mode.** Instead of PUA gibberish (trivially filtered and flagged), encode into ordinary
  Vietnamese letters/syllables so the extracted text looks like language but says nothing true. Measure
  against quality filters where possible.
- **Kerning and spacing preserved** by rebuilding class kerning from the source font for the used pairs (all
  homophones of a letter share its class); verify with HarfBuzz that advances and pair adjustments match.
- **Vietnamese**: normalise to NFC, protect precomposed letters as units; handle decomposed input, uppercase,
  đ/Đ, punctuation, digits; fall back visibly (never silently) for characters the font lacks.
- **Accessibility modes**, chosen explicitly by the publisher: `none` (hidden from assistive tech, stated),
  `label` (real text in aria-label: leaks to T0, stated), `deferred` (real text decrypted on user gesture).
- **Trace decoding as soft-decision**: per-glyph log-likelihood ratios from matched filters, registered per
  line with the known text; aggregate through the code. Report p-values against the null (unmarked or
  foreign-marked documents).
- **Layout channel** (word-space modulation in PDF, differential between adjacent spaces) as an independent
  second layer that survives font replacement and print.

## 6. Hypotheses

| # | Hypothesis | Test | Kill criterion |
|---|---|---|---|
| H1 | Shield Core output defeats T0 on HTML and PDF | extraction CER with DOM text, `pdftotext`, PyMuPDF, copy-paste simulation | any extractor recovers > 5% of characters |
| H2 | Fidelity: shielded rendering is visually identical | render both with FreeType/HarfBuzz and Chromium; pixel diff, advance diff | visible diff or advance error > 1 unit/glyph |
| H3 | Per-glyph (L1) attack accuracy stays near chance with fragments + homophones | lab attack suite on held-out fonts | > 20% character recovery |
| H4 | Adaptive (L2) attack cost rises measurably vs Sans-AI-class baseline (time, needed knowledge, accuracy without the exact base font) | attack suite with font bank including/excluding the base font | no measurable difference → say so, drop the claim |
| H5 | OCR (L3) reads normal Shield output about as well as the plain text; Vision geometry trades CER for readability | OCR harness, at least two engines, Vietnamese | — (measurement, no claim without data) |
| H6 | Vector Trace decode is exact after re-save / metadata strip / page extraction | PyMuPDF/qpdf-style rewrites, page subsets | attribution error on any digital-only transform |
| H7 | Raster Trace decode identifies the copy from a screenshot of ≤ 1 page at 96–144 dpi with false-positive rate ≤ 1e-6 (computed, and checked empirically on ≥ 1e4 null trials) | distortion simulator + real Chromium screenshots | cannot reach it → report the length/dpi it does need |
| H8 | Print-scan-like distortion at 300 dpi is recoverable with ≥ 2 pages of text | simulator (blur, gamma, noise, skew, scale); real print-scan cannot be done here: say so | — |
| H9 | Tardos mode bounds false accusation at ≤ 1e-6 and catches ≥ 1 of c ≤ 3 colluders (interleave, majority, averaging attacks) given the code length the document affords | Monte-Carlo with the real embedding capacity | report the c the document length supports |
| H10 | Core + Trace together do not hurt each other (extraction resistance unchanged, decode unchanged) | combined runs | interaction found → document and fix or separate |
| H11 | Overhead is practical: < 1 s and < 60 KB WOFF2 for a 1,000-word Vietnamese article; linear scaling to book length and to thousands of issued copies | benchmark | report actuals |

## 7. Benchmark methodology

- **Fonts.** Build a manifest of ≥ 40 OFL families with Vietnamese (serif, sans, mono, display, script),
  from `../VFE_shield_data/fonts` (16 families unpacked from the store zips; add more from
  `../VFE_dist_seo_0912c/cua-hang/tai/*.zip`, read-only). Split by family into **dev** and **held-out** with a
  hash of the family name; tune only on dev; report held-out separately. Never tune on held-out.
- **Texts.** Vietnamese prose, poetry, technical text with digits/punctuation, mixed Vietnamese–English,
  short (1 sentence), medium (1 page), long (book chapter). Use public-domain text (e.g. Truyện Kiều) and
  self-written samples; keep sources listed.
- **Baselines.** (B0) plain text; (B1) "Sans-AI-class" reimplementation from the published audits: per-document
  PUA remap + ±2 jitter + bidi/zero-width layer — label it clearly as a reimplementation, since Sans AI ships
  no standalone font and covers 76 characters; if a real Sans AI output can be produced legitimately and
  offline for ASCII text, add it as B1-real; (B2) cmap shuffle (noscrape class); (B3) for Trace: metadata-only
  ID, visible-overlay ID, and word-shift-only.
- **Metrics.** Extraction CER/WER per extractor; mapping-recovery accuracy and attacker wall time per level;
  OCR CER/WER (≥ 2 engines; Vietnamese-capable); pixel diff (max, mean, SSIM) and advance/kerning diff;
  Vietnamese coverage (134 letters + đ, upper/lower); output bytes; latency; peak memory; scalability curves;
  Trace: bit error rate, recovery rate, false positive / false negative, attribution accuracy, minimum
  recoverable length, capacity (bits/glyph), collusion results, cross-media matrix.
- **Human readability.** Do not invent data. Provide a blind A/B study kit (pages + answer form + scoring
  script) and report "not run" until real people do it.
- **Integrity.** Fixed seeds, versions logged, every run writes JSON with config and environment; failed runs
  are reported; no per-font special cases; ablations for each mechanism (homophones, fragments, variants,
  layout, ECC, detector parts).
- **Regression.** Existing engine untouched; run `tests/test_engine.py` and the tests for anything touched.

## 8. Acceptance (evidence-based; a miss is reported, not hidden)

Core ready to integrate when H1, H2, H11 hold on held-out fonts, H3 holds or its failure is explained, and
L2/L3 numbers are published next to the claims. Trace ready when H6 holds, H7 has a measured operating point
with an empirical false-positive check, and H9 has a Monte-Carlo result at real capacity. Everything else is
labelled experimental.

## 9. Risks

| Risk | Handling |
|---|---|
| US patents 9,442,898 and 10,755,375 | Not legal advice. Keep both mechanisms switchable; document which claim elements each build mode touches; owner consults counsel before US commercial use |
| Font licences | OFL forbids Reserved Font Names on modified fonts and requires the licence to travel; proprietary fonts may forbid modification/embedding (`OS/2.fsType`). Engine must rename, carry licence text, check `fsType`, and refuse or warn |
| Accessibility, SEO, copy, search, translation | These break by design. Explicit publisher choice of a11y mode; partial protection (protect selected blocks only); warn about search-engine cloaking risk |
| Over-claiming | Every claim maps to a benchmark row; "not stopped" items are in the docs |
| Privacy | No personal data in documents; random copy ids; registry local, issuer-controlled |
| Hostile inputs | `font_safety` intake, size/time limits, fuzz tests |
| Fidelity regressions (LSB, winAscent, hinting, CFF vs glyf, variable fonts) | Render-diff gate fails closed; instantiate or reject variable fonts explicitly |
| Print-scan cannot be physically tested here | Simulate; label as simulated; give a protocol for a real test |

## 10. Working rules for all agents

- One agent per worktree. Agent A works in `VFE_shield` on `research/shield-1012`. Checkpoint commits on this
  branch are authorised by the owner for this project. **No push, no merge into any other branch, no deploy,
  no `git reset --hard`, no edits in other worktrees or build folders, no deletion of other sessions' files.**
- Do not `pip install` into the global Python. If a package is needed, create a venv under
  `../VFE_shield_data/venv` (`--system-site-packages`), and list the package in `shield/requirements.txt`.
  Free, local tools only; no paid services; no uploads of fonts or documents anywhere.
- Secrets (signing keys) are generated into `../VFE_shield_data/keys/` for tests and never committed.
- Reports for the owner go to `../reports/shield/`; engineering docs stay in `shield/docs/`.
- Code and comments in English; keep the style of the surrounding repo.

## Sources
- Sans AI: designboom.com (3 Dec 2026); theregister.com (4 Dec 2026); mansgreback.com/journal/sans-ai-font-decoded;
  fontalternatives.com/blog/sans-ai-font; bytewire.news audit report; RMIT page
  rmit.edu.au/about/schools-colleges/media-and-communication/industry/sans-ai
- ShieldFont: github.com/simonbasler/shieldfontsb, shieldfont.org (white paper v2.0)
- Patents: patents.google.com/patent/US9442898B2, US12574240, US10755375B2, US5629770
- FontCode arXiv:1707.09418; GlyphShield doi:10.1609/aaai.v40i2.37073; TRACE arXiv:2603.12873;
  CAPE arXiv:2607.08180
- Tardos/Škorić: arXiv cs/0607131, IACR ePrint 2007/041; Laarhoven–de Weger, Des. Codes Cryptogr. 2014
- Brassil et al., "Electronic marking and identification techniques to discourage document copying", INFOCOM 1994
