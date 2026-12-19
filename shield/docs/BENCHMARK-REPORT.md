# VFE Shield - benchmark report (Phase II, 2026-12-10; claims revised after the red team 2026-12-11)

Verdicts and key numbers. Every table here is regenerated from `shield/results/*.json` by
`python -m shield.lab.report` (full output: `shield/docs/BENCHMARK-TABLES.md`). Negative results are kept.
Engineering history, bugs and disclosures: EXPERIMENT-LOG.md. What is not stopped: KNOWN-LIMITATIONS.md.

## 0. Conditions (read first)

* **Remediation status (2026-12-11, read with REMEDIATION-LOG).** After the red-team report the production
  scope is remap (default) and unit; fragment, decoy codes and homophones > 1 are experimental (S-01). Results
  measured before the remediation and affected by it are marked **[stale]** where they are cited:
  `core_bench.json` (remap coded every character, so its L0 and fidelity numbers predate F-005; default
  homophones 2; FreeType gate only; Adaptive's gated builds were keyed differently, A3), `adaptive_default.json`
  (research routing with defect A3; superseded for production by `adaptive_production_default.json`),
  `l0_extraction.json` (rerun after F-005; the old numbers are in git history), `scale.json` (remap timings
  before O-10). Trace results were measured before the per-issuance nonce and random document ids
  (F-003/F-006); the decision rule for single-channel evidence is unchanged and codewords are still
  independent pseudo-random strings, so those rates stand as measurements of the mechanism; the red-team
  regression scripts were rerun against the remediated code (hand-off table). Attack numbers (L1/L2/OCR) are
  unaffected except where noted. **B1 "Sans-AI-class" is our reimplementation** of the published idea from
  public audits (`lab/baselines.py`), not Sans AI's code or output; every Sans AI comparison here is a
  comparison with that reimplementation.

* **Fonts.** 51 OFL families with Vietnamese (`results/font_manifest.json`: serif 14, sans 13, script 9,
  display 8, mono 7; 44 TrueType / 7 CFF; 16 variable, instantiated at the default location), split by
  sha256 of the family name: **26 dev / 25 held-out** (held-out has only 2 mono and 4 display families). Lora,
  Roboto and EB Garamond were used for probes before the split existed and fall in held-out ("probe fonts";
  core tables also show held-out without them). Trace benchmarks use the first 3-5 fonts of each split.
* **Pre-registered on dev only, before any held-out run:** fragment geometry (C2), gate profiles (G1), Trace
  amplitude 0.001 em (T5), Adaptive candidate list (AD1). Fixes made after held-out results were seen are
  bug fixes, listed with their effect: B3 (gate measurement), T8 (raster scale fallback), T9 (remap notdef).
* **Machine.** Windows 11, 12 logical CPUs, 32 GB, Python 3.12.10, headless Chromium 153.0.8010.12. The machine
  was shared with other workloads (other projects' video/3D renders, browsers) and up to 8 Shield benchmarks
  in parallel: **timings are wall-clock under load, not idle numbers** (scale.json records the CPU load).
* **Simulated, not physical:** every "print-scan", "phone photo", "JPEG/resize/crop" condition is a software
  simulator (`shield/lab/distort.py`). No printer, scanner or camera was used.
* **No human data.** The readability / visibility study kit exists (`python -m shield.lab.study_kit build`,
  48 A/B trials); status **NOT RUN**. "Invisible" and "identical to a reader" are therefore unverified.
* **Code provenance.** Each results file records `environment.git_commit`, `shield_tree_dirty` and a sha256
  over `shield/**/*.py` taken when the run started (per-file hashes from commit 180acb4 on);
  `python -m shield.lab.provenance --against HEAD` lists the state of every file. Results whose processes
  started before start-time hashes existed were re-run on committed code, except three long runs that
  record their state at write time: H7 raster and H8 print-scan (confirmation subsets re-run on the final
  code, see BENCHMARK-TABLES "Confirmation reruns") and the general Tardos table (`trace_tardos.json`; its
  code, `trace/codes.py`, is unchanged since 1692cb0). Superseded runs: EXPERIMENT-LOG R1, P1.

## 1. Verdicts

Kill criteria are the plan's (RESEARCH-PLAN §5). "Dev" = tuned on, "held-out" = never looked at while tuning.

| # | Hypothesis (short) | Kill criterion | Dev | Held-out | Verdict |
|---|---|---|---|---|---|
| H1 | Core output defeats text-layer extraction (T0), HTML and PDF | any extractor recovers > 5% of characters | worst +1.8 points over chance, <= 0.45% of words (6 extractors, 3 fonts); DOM 0.6% = chance, every mode (26 fonts) | worst +3.0 points, <= 0.3% of words; DOM 0.6% = chance (25 fonts) | **HELD** on information recovered. As literally specified it FAILS for unit-mode PDF: raw edit-distance recovery 19-26% per font (means 20-24%), which is the chance level of a text whose spaces survive (a shuffled prediction scores the same). HTML (all modes) and fragment PDF: <= 0.6% raw. **[stale for remap]** since F-005: remap DOM/copy 7.1-7.3% raw = punctuation and symbols, +0.8 / +1.5 points over chance, <= 0.45% of words (`l0_extraction.json` rerun). |
| H2 | Shielded rendering is visually identical | visible difference or advance error > 1 unit/glyph | FreeType default: remap 26/26, unit 26/26, fragment 15/26; Chromium: 26/26 (pixel-identical), 20/26, 16/26 | FreeType: 25/25, 21/25, 18/25; Chromium: 25/25 (pixel-identical), 22/25, 19/25 | **PARTLY.** Remap is pixel-identical in Chromium; unit/fragment pass the pre-registered pixel gate on most fonts, not all (FreeType and Chromium disagree on 7-9 fonts; fragment verdicts vary with the key); advance error is 0 except on fonts that kern the space (30/50 units at a line end). "Visually identical" is NOT verified: no human study was run. |
| H3 | Per-glyph attack (L1) stays near chance with fragments + homophones | > 20% character recovery | fragment 0.0% (26 fonts); remap/unit ~99% | fragment 0.0% (25 fonts); remap/unit 97-98% | **HELD for fragment mode** (now experimental: it does not stop composition, F-001); remap and unit modes do not resist L1 (by design they only stop T0). |
| H4 | Adaptive (L2) attack cost rises vs. the Sans-AI-class baseline | no measurable difference -> drop the claim | compose: Shield 99.1-99.2% vs. B0 99.2%, B1 99.1%; bank 69.6-69.9% vs. 69.9%, 69.6%; frequency 84.9-93.0% vs. 91.5%, 92.8% | compose 97.1-98.4% vs. 97.1%, 96.9%; bank 61.7-63.6% vs. 63.6%, 63.3%; frequency 89.9-93.7% vs. 91.5%, 93.3% | **FAILED - claim dropped.** Shield modes are as easy as the plain-text and Sans-AI-class baselines for every L2 attack. |
| H5 | OCR reads Shield like plain text; Vision trades CER for readability | measurement | Tesseract `vie` CER (DPR 1): plain 0.4%, Shield modes 0.4-0.6%; RapidOCR base letters 90-92% for all | plain 11.1%, Shield modes 11.1-11.4%; RapidOCR base letters 89% for all | **Measured.** OCR is unaffected by every Core mode and by Trace. Outline jitter: every tested amplitude (0.004-0.128 em) fails the fidelity gate; the smallest that raises Tesseract CER by > 1 point at DPR 1 (0.016 em) is 7-9x over the gate's mean limit (at DPR 2 on held-out fonts CER moves by up to 2.4 points for every marked scheme, the Trace copy included: noise). No usable Vision geometry. |
| H6 | Vector Trace decode exact after digital transforms | attribution error on any digital-only transform | 90/90 + 45/45, 0 wrong | 90/90 + 45/45, 0 wrong | **HELD** for digital transforms. Not robust to an informed attacker: the implementer's canonicalisation removed 12/20 (40% of the evidence left in the others); the red team's variant pairing (F-002) removed the marks of every copy tested (0% left). |
| H7 | Raster decode from <= 1 page at 96-144 dpi, FP <= 1e-6, >= 1e4 nulls | cannot reach -> report what is needed | 141/150, 0 wrong | 138/150, 0 wrong | **HELD at 96-144 dpi** for lossless / JPEG >= 50 / blur / half-page crops (180/180); not reliably for DPR-1 captures downscaled to 58-77 dpi (11/20) or 1/5-page band crops (23/30). Nulls: 20 null captures and 3.2 million innocent codewords, 0 accusations. Distortions are simulated. |
| H8 | Print-scan at 300 dpi recoverable with >= 2 pages | - | glyph, glyph+layout and layout-only (0.1 / 0.25 pt): 6/6 per cell at 300 and 200 dpi, 1 or 2 pages; BER <= 2.7%; 0 wrong | the same, 6/6 per cell; glyph BER <= 6.1%; 0 wrong; 1.92 million innocent codewords, 0 over the threshold | **SIMULATED ONLY.** In the simulator one page already suffices; no physical printer, scanner or camera was used, so nothing is claimed for real print-scan. |
| H9 | Tardos: false accusation <= 1e-6; catch >= 1 of c <= 3 at real capacity | report the c the length supports | (font-independent Monte Carlo) | | **HELD at n = 3,500** (1,000 words): c <= 3 at 20% channel error, c <= 4 at <= 5%. **Conditional at n = 1,600** (one page): c <= 3 only at <= 5% error (81-100%). False accusations 0 in 107.5 million innocent tests (bound analytic). |
| H10 | Core + Trace do not hurt each other | interaction found -> document | L1 / L2 / decoding unchanged | unchanged | **HELD for extraction and decoding. Interaction on fidelity, documented:** Trace copies fail the Core default profile on every font (mean 4.8-7.4 vs. 4.0, as recorded on dev fonts before held-out runs, T5). |
| H11 | < 1 s and < 60 KB WOFF2 per 1,000 words; linear scaling | report actuals | unit 0.27-0.33 s CPU, remap 1.9-2.1 s, fragment 1.3-2.1 s; WOFF2 5-18 KB | (scale run: dev fonts only) | **PARTLY.** Size met by every mode; the time target only by unit mode; time grows sublinearly to 30,000 words; Trace issue/verify linear to 5,000 copies (verify 102 s CPU at 5,000). |

## 2. Core (anti-extraction)

`core_bench.json`: 51 fonts (26 dev / 25 held-out), commit 2518ab7 (clean), 0 errors. Attacked page: 669
words (Tat den page + technical + mixed paragraphs). Attacks: **L0** DOM text; **L1** per-glyph template
matching of every served glyph against the base font's glyphs (24 px); **L2 compose** - render each display
unit (the pieces up to the next advancing glyph) and match it against the base font; **L2 bank** - the same
against all dev fonts except the attacked family (no base font; leave-one-out on dev); **L2 freq** - outline-
identity classes of the served font + a trigram model of Vietnamese trained on other text (3 fonts per
split). Recovery = character-level edit-distance recovery against the real text; mean over fonts.

| scheme | split | L0 DOM | L1 per-glyph | L2 compose | L2 font bank: mean (range) | L2 frequency |
|---|---|---|---|---|---|---|
| B0 plain | dev | 99.4% | 99.3% | 99.2% | 69.9% (23-98) | 91.5% |
| B0 plain | held-out | 99.4% | 97.1% | 97.1% | 63.6% (21-94) | 91.5% |
| B1 Sans-AI-class (reimpl.) | dev | 0.6% | 99.3% | 99.1% | 69.6% (24-99) | 92.8% |
| B1 Sans-AI-class (reimpl.) | held-out | 0.6% | 97.1% | 96.9% | 63.3% (21-94) | 93.3% |
| B2 shuffle | dev | 26.4% | 99.3% | 99.2% | 69.9% (23-98) | 92.9% |
| B2 shuffle | held-out | 26.6% | 97.1% | 97.1% | 63.6% (21-94) | 93.4% |
| Shield remap | dev | 0.6% | 99.3% | 99.2% | 69.9% (23-98) | 93.0% |
| Shield remap | held-out | 0.6% | 97.1% | 97.1% | 63.6% (21-94) | 93.7% |
| Shield unit | dev | 0.6% | 99.2% | 99.1% | 69.8% (23-98) | 84.9% |
| Shield unit | held-out | 0.6% | 98.4% | 98.4% | 61.7% (21-94) | 89.9% |
| Shield fragment | dev | 0.6% | **0.0%** | 99.1% | 69.6% (23-98) | 90.2% |
| Shield fragment | held-out | 0.6% | **0.0%** | 98.4% | 61.7% (21-94) | 92.2% |

(L0 0.6% = chance matches of non-letter characters; the chance-corrected L0 numbers are in H1 /
`l0_extraction.json`. Held-out without the three probe fonts, 22 fonts: L1 fragment 0.0%, remap 96.8%,
unit 98.3%; L2 compose 96.8-98.3%; L2 bank 58.0-60.2%.)

Fidelity (pre-registered gate, G1; gate text 253 words; FreeType/HarfBuzz at 14/18/32 px and headless Chromium
at 18 px) and size / build time of a 1,000-word article (wall-clock under load):

| scheme | split (dev / held-out) | FreeType default | FreeType strict | Chromium default | WOFF2 KB (median) | build s: median (max) |
|---|---|---|---|---|---|---|
| B0 plain | dev / held-out | 26/26 / 25/25 | 26/26 / 25/25 | 26/26 / 25/25 | - | - |
| B1 Sans-AI-class (reimpl.) | dev / held-out | 9/26 / 10/25 | 0/26 / 0/25 | 0/26 / 0/25 | - | - |
| B2 shuffle | dev / held-out | 26/26 / 25/25 | 26/26 / 25/25 | 26/26 / 25/25 | - | - |
| Shield remap | dev / held-out | 26/26 / 25/25 | 26/26 / 25/25 | 26/26 / 25/25 | 12.1 / 13.0 | 1.05 (8.1) / 1.10 (21.4) |
| Shield unit | dev / held-out | 26/26 / 21/25 | 25/26 / 20/25 | 20/26 / 22/25 | 6.1 / 6.9 | 0.53 (3.2) / 0.51 (2.1) |
| Shield fragment | dev / held-out | 15/26 / 18/25 | 0/26 / 0/25 | 16/26 / 19/25 | 14.8 / 15.6 | 2.55 (12.1) / 2.83 (20.6) |

* **H1 (DOM):** every Shield mode is at chance in the DOM in both splits; B2 shuffle leaks 26% (real letters).
  **[stale for remap]**: since F-005 remap serves punctuation and symbols in clear (on 6 fonts the DOM text and Chromium copy recover 7.3% / 7.1% of characters raw - the punctuation and symbols - which is +0.8 / +1.5 points over the shuffled chance level and 0.15-0.45% of words (before F-005: 0.6% / 0.0%, at chance)).
* **H3 held for fragment mode:** L1 0.0% on all 51 fonts, and 0.0% on the six fonts where Adaptive falls back
  to fragment-2 (`core_fragment2.json`). Remap and unit modes are open to L1 (97-99%), as designed.
* **H4 failed:** for every L2 attack the Shield modes recover as much as the plain text (B0) and the
  Sans-AI-class baseline (B1): compose 97-99%, bank 62-70% on average, frequency 85-94%. The claim that
  Shield raises the adaptive attacker's cost is dropped (EXPERIMENT-LOG A2). Fonts unlike the bank (script,
  display) are harder for L2 bank under every scheme alike (category means 33-48% vs. 74-86% for sans/serif).
* **H2:** remap is pixel-identical in Chromium (blur 0, mean 0 on 51/51) and passes FreeType on 51/51; unit
  passes FreeType on 47/51 (2 space-kerning fonts, 2 script fonts on pixel count / mean); fragment on 33/51,
  mostly by marginal overlap blur (32.1-38.7 vs. 32.0). Fragment verdicts depend on the keyed cuts: the
  Adaptive run with other keys failed 13 fonts instead of 18, 9 in common (EXPERIMENT-LOG R3), and Adaptive
  shipped a build it did not gate (defect A3, fixed since). FreeType and Chromium disagree: unit output
  that passes FreeType fails Chromium on 7 fonts, fragment on 9 (not diagnosed; the CLI now gates glyph modes
  in Chromium by default). These fidelity numbers are **[stale for line breaking]** (F-005). No fragment build passes the
  strict profile. B1 fails the gate on most fonts (its +-2 unit jitter shows as mean difference).
* **Superseded run 1** (gate before fix B3): FreeType default for B0 / B2 / remap was 24/26 and 23/25; those
  failures were the gate artefact. Attack numbers did not change between the runs.
* Size: every mode is far below the 60 KB target (H11, section 4).

## 3. Trace (per-copy identification)

All Trace runs: Tat den page (~450 words, ~1,600 mark positions) unless stated, 10 issued copies, copy 3
leaked, family-wise alpha = 1e-6 (per-copy threshold alpha / copies), unit mode + weight variants at
0.001 em unless stated. "Identified" = exactly the leaked copy accused; "wrong" = any other copy accused.

### H6 vector decoding after digital transforms - HELD (dev 5 fonts, held-out 5 fonts)

| transform | HTML unit | HTML fragment | PDF unit | PDF fragment |
|---|---|---|---|---|
| identity | 10/10 | 10/10 | 10/10 | 10/10 |
| lxml re-serialisation | 10/10 | 10/10 | - | - |
| manifest stripped / PDF metadata stripped | 10/10 | 10/10 | 10/10 | 10/10 |
| 2-paragraph excerpt | 10/10 | 10/10 | - | - |
| text-only copy-paste (code points only) | 10/10 | 10/10 | - | - |
| PyMuPDF garbage=4 + clean re-save | - | - | 10/10 | 10/10 |
| first page only | - | - | 10/10 | 10/10 |
| **informed canonicalisation (attack, not a digital transform)** | **4/10** | **4/10** | - | - |

Wrong accusations: 0 in every cell. Multi-page PDF (~1,000 words, 2 pages, `trace_vector_pages.json`): page 1
only, page 2 only and re-save each identified 10/10 with the glyph channel alone, the layout channel alone
and both (page 2 alone carries 35-38% of the positions; median z 12.5 with word shifts alone to 29.8 with both). The canonicalisation attack (T7: merge
look-alike display units and rewrite their codes) removed the evidence in 6/10 cases ("insufficient
evidence", never a wrong copy): vector marks do not survive an informed leaker who has the file.

### H9 collusion (Monte Carlo at the real code lengths) - HELD for c <= 3 at low channel error

1,000 registered users, 200 trials per cell, per-copy threshold 1e-9 (alpha 1e-6 / 1,000), soft symmetric
score with the Bernstein bound; marking assumption simulated; channel = binary symmetric with the given flip
rate (0.05 ~ a good screenshot, 0.2 ~ the worst raster conditions measured).
Code lengths: n = 1,600 (one 450-word page) and n = 3,500 (1,000 words).

| n | channel flip | c = 2 (worst strategy) | c = 3 (worst) | c = 4 (worst) | c = 5 (worst) |
|---|---|---|---|---|---|
| 1,600 | 0 | 100% | 99.5% | 14.5% | 0.5% |
| 1,600 | 0.05 | 100% | 81% | 1.5% | 0% |
| 1,600 | 0.2 | 75% | 0% | 0% | 0% |
| 3,500 | 0 | 100% | 100% | 100% | 99% |
| 3,500 | 0.05 | 100% | 100% | 100% | 79% |
| 3,500 | 0.2 | 100% | 98% | 14.5% | 0.5% |

"Worst" = minimum over majority / minority / random / interleave / all-0 strategies (full table, and a
signal-averaging coalition run separately: `trace_tardos_average.json`, see BENCHMARK-TABLES). A single
leaker (c = 1) is caught in 100% of trials in every cell. **False accusations: 0 in 25.1 million innocent
tests** (largest innocent z 5.36; the Bernstein threshold is z = 8.37 for n = 1,600 and 7.70 for n = 3,500
at eps = 1e-9). With the averaging coalition (`trace_tardos_average.json`, 4.8 million innocent tests) and
the general table below (77.7 million), **0 false accusations in 107.5 million innocent tests** (largest
innocent z 5.73). The bound is analytic; the empirical check only shows a per-test rate below ~2.8e-8 (95%,
rule of three), not 1e-9.

General table (`trace_tardos.json`: n = 500-8,000, c up to 8, 200 trials per cell): the largest coalition
size c caught in >= 90% of trials by every strategy -

| code length n | flip 0 | flip 0.05 | flip 0.2 |
|---|---|---|---|
| 500 | 1 | 1 | none (c = 1: 31%) |
| 1,000 | 2 | 2 | 1 |
| 2,000 | 3 | 3 | 2 |
| 4,000 | 4 | 4 | 3 |
| 8,000 | 8 | 6 | 4 |

The signal-averaging coalition was never harder to catch than the worst discrete strategy (EXPERIMENT-LOG
T11; e.g. n = 1,600, flip 0.05, c = 4: 46% vs. 1.5%); it is a model of an ideal linear decoder of averaged
images, not a measurement on real averaged screenshots.
So: one page supports c <= 3 only when decoding is nearly error-free (vector evidence, clean screenshots);
1,000 words support c <= 3 even at 20% channel error and c <= 4 at <= 5%.

### H10 Core + Trace interaction - HELD for extraction and decoding; fidelity cost as pre-registered (T5)

| core mode | Trace amplitude | L1 recovery (dev / held) | L2 compose (dev / held) | FT default pass | FT mean pixel difference, median over fonts (dev / held; limit 4.0) |
|---|---|---|---|---|---|
| unit | none | 98.4% / 98.0% | 98.4% / 98.0% | 6/6 | 0.03 |
| unit | 0.001 em | 98.4% / 98.0% | 98.4% / 98.0% | 0/6 | 6.9 / 5.3 |
| fragment | none | 0.0% / 0.0% | 98.4% / 98.0% | 5/6 | 1.2 / 1.0 |
| fragment | 0.001 em | 0.0% / 0.0% | 98.4% / 98.0% | 0/6 | 7.4 / 4.8 |

(3 dev + 3 held-out fonts, `trace_interaction.json`.) Adding variants changes neither L1 nor L2 recovery.
Raster decoding with fragment mode (`trace_raster_fragment.json`, png / JPEG 75 at DPR 1 and 1.5): 24/24
identified, 0 wrong, median BER 0.5-3.5% (unit mode, same conditions: 0.6-5.3%). The interaction that exists
is fidelity: Trace copies fail the Core default profile on the mean criterion on every font (as recorded in
T5 before any held-out run); at 0.003 em the mean difference is 15-21 (limit 4).

### Cross-media: HTML copy saved with the browser's print-to-PDF (`trace_crossmedia.json`)

Chromium `page.pdf()` of an issued HTML copy (3 dev + 3 held-out fonts): L0 text extraction of the printed
PDF recovers **0.0%** of characters and 0.0% of words (the text layer holds the copy's private code points);
vector decoding of that text layer identifies the copy **6/6** (all positions, BER 0); raster decoding of
the PDF pages rendered by MuPDF identifies the copy **6/6 at 96 dpi** (BER 6-29%, z 11.9-25.6) and **6/6 at
150 dpi** (BER 8-19%, z 18.3-23.9). The higher BER is a renderer mismatch (MuPDF vs. Chromium references).

### H7 raster decoding from one screenshot of one page - HELD at 96-144 dpi; downscaled captures need more

Chromium screenshots of an issued copy (one 450-word page, 18 px, 720 px wide) at device pixel ratio 1 / 1.25
/ 1.5 (= 96 / 120 / 144 dpi), then SIMULATED distortions; 5 dev + 5 held-out fonts (`trace_raster.json`).
Cells: copy identified, dev / held-out.

| capture | DPR 1.0 (96 dpi) | DPR 1.25 (120 dpi) | DPR 1.5 (144 dpi) |
|---|---|---|---|
| PNG (lossless) | 5/5 / 5/5 | 5/5 / 5/5 | 5/5 / 5/5 |
| JPEG 90 / 75 / 50 | 15/15 / 15/15 | 15/15 / 15/15 | 15/15 / 15/15 |
| blur 0.6 px + noise | 5/5 / 5/5 | 5/5 / 5/5 | 5/5 / 5/5 |
| top half of the page | 5/5 / 5/5 | 5/5 / 5/5 | 5/5 / 5/5 |
| band of 1/5 page height (~18% of positions) | 4/5 / 4/5 | 4/5 / 3/5 | 4/5 / 4/5 |
| downscale x0.8 + JPEG 85 (messenger-like) | 3/5 / 3/5 | 5/5 / 5/5 | 5/5 / 5/5 |
| downscale x0.6 + JPEG 85 | 2/5 / 3/5 | 5/5 / 3/5 | 5/5 / 4/5 |
| simulated phone photo of the screen | 5/5 / 5/5 | 5/5 / 4/5 | 4/5 / 5/5 |

* **279 of 300 identified, 0 wrong accusations**; every miss is "insufficient evidence". Median BER: 0.5-7.5%
  for lossless/JPEG/blur/crops, 12-42% for phone and downscaled captures (full table: BENCHMARK-TABLES).
* False positives: 20 null captures (unmarked original page; a page marked for another document) -> 0
  accusations; 3,200,000 innocent codewords scored against the real observations -> 0 at or above the
  per-copy threshold (eps = 1e-7). The empirical check supports a per-test rate below 9.4e-7 (95%, rule of
  three) - consistent with, but weaker than, the analytic 1e-7 per copy / 1e-6 family-wise bound.
* What one page does not survive reliably: DPR-1 captures downscaled to 0.6-0.8 (58-77 dpi effective: 11/20;
  the same downscales of DPR 1.25-1.5 captures: 37/40) and narrow crops (band: 23/30). Decode time: median
  10 s per capture (max 28 s), under load.
* Provenance: this run's process started at 19:15, before start-time hashes existed; `trace/raster.py` was
  edited at 19:25 (default-off ablation and presence switches, see `git diff 50136da HEAD -- shield/trace/
  raster.py`). Confirmation on the final code (commit c8168fe, clean; literata + be-vietnam-pro, all 30
  conditions, `trace_raster_confirm.json`): 55/60 identified vs. 57/60 in the main run for the same fonts,
  0 wrong in both, 4 null captures and 600,000 innocent codewords without an accusation. 58 of 64 rows got
  the same decision; the 6 that differ are all marginal captures (downscaled or phone, BER 36-41%), flipping
  both ways. Near the threshold the outcome depends on the copy's codeword, so the per-cell rates above for
  those conditions carry run-to-run variance of about +-1 in 10.

### H8 print-scan - SIMULATED ONLY

`trace_print_amp0.001.json` (3 dev + 3 held-out fonts, 2 noise seeds, 10 copies, copy 3 leaked) and
`trace_print_amp0.003.json` (glyph channels only). A traced PDF copy (~1,000 words, 2 A4 pages, 11 pt) is
rendered by MuPDF at 300 dpi and then SIMULATED: Gaussian blur sigma 1.3 px (toner + optics), gamma 1.35 (dot
gain), noise sigma 7, sparse specks, rotation +-0.5 degrees, paper/black level 0.92x + 12, JPEG 85;
`printscan200` also resamples to 200 dpi. No halftoning, dithering, toner or paper texture, moire or real
scanner pipeline is modelled. The simulator is mild compared with a real printer, so these numbers are an
upper bound on what to expect, not a measurement of paper.

| channels (variants 0.001 em; word shifts in pt) | 300 dpi, 1 page | 300 dpi, 2 pages | 200 dpi, 1 page | 200 dpi, 2 pages | glyph / layout BER (median) |
|---|---|---|---|---|---|
| glyph variants | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 0.2-4.9% / - |
| glyph + layout 0.25 pt | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 0.1-6.1% / 0.0% |
| layout 0.25 pt only (no-variants build) | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | - / 0.0% |
| layout 0.1 pt only | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | 6/6 / 6/6 | - / 0.0-3.4% |

(cells dev / held-out; median z 31-46 with glyph variants, 16-21 with word shifts alone.) Wrong accusations:
0; 1.92 million innocent codewords scored against the real observations, none at or above the threshold
(largest innocent z 5.24). At 0.003 em every cell is 6/6 as well (BER <= 0.2%). Confirmation on the final code
(`trace_print_confirm.json`, 1 font per split, all configurations): 64 of 64 rows with the same decision as
the main run. In this simulator one page is already enough, so H8's ">= 2 pages" question is not answered;
the real-device test is still needed.

### Baselines for Trace (B3)

* **Metadata-only ID** (the signed copy manifest alone; `trace_vector.json`, field `manifest`, 10 fonts x 2
  core modes): names the right copy after identity, lxml re-serialisation, a 2-paragraph excerpt that keeps
  the page head, and PDF identity / re-save / first page (20/20 each); names nothing after manifest
  stripping, a text-only copy-paste or PDF metadata stripping (0/20 each), where the glyph marks still
  identified 20/20. It carries nothing into any screenshot, scan or print. The informed canonicalisation
  attack left the manifest in place (an attacker would also strip it - one line), while it removed the
  marks in 12 of 20 cases.
* **Word-shift-only ID** (PDF layout channel alone, no glyph variants - the conservative `no-variants`
  build): vector, page 1 / page 2 / re-save of a 2-page PDF: 10/10 each (median z 12.5-21.4, vs. 25-43 for
  the glyph channel; `trace_vector_pages.json`); simulated print-scan: see H8 (`layout0.1`, `layout0.25`).
  It does not exist in HTML (the browser lays out the text), so it gives no screenshot channel for web pages.
* **Visible overlay ID** (a visible per-recipient line): not built. It is removable by cropping or
  inpainting and is outside the "looks like the original" requirement; no number is claimed.

### Raster decoder ablation (dev fonts only)

`trace_raster_ablation.json`: the same captures (3 dev fonts x PNG / JPEG 75 / downscale 0.8 / simulated
phone x DPR 1, 1.25 = 24 observations) decoded with parts of the decoder switched off.

| decoder | identified | phone DPR 1.25: median BER | downscale 0.8 DPR 1: identified |
|---|---|---|---|
| full | 24/24 | 27.2% | 3/3 |
| without per-line refinement | 23/24 | 28.1% | 2/3 |
| without blur fit | 19/24 | 38.9% | 1/3 |
| without ECC affine registration | 22/24 | 41.5% | 3/3 |
| without all three | 15/24 | 43.8% | 1/3 |

PNG and JPEG 75 decode with every variant (12/12); the three parts matter only for the degraded captures,
blur fitting most. Ablations were run on dev fonts only and fixed nothing afterwards.

## 4. Overhead and scaling (H11)

### H11 - PARTLY (dev fonts literata and montserrat; `scale.json`)

The machine was loaded during this run (CPU 97-100% at start and end, 7-8 other Python processes), so wall
times are inflated; the process CPU time is given next to them. `protect` = building the protected document
and font (no fidelity gate, no WOFF2); WOFF2 encoding is listed separately.

| mode | 1,000 words: protect CPU s | + WOFF2 CPU s | WOFF2 KB | 30,000 words: protect CPU s | WOFF2 KB |
|---|---|---|---|---|---|
| remap | 1.86 / 2.09 | 0.33 / 0.41 | 12.9 / 13.1 | 4.30 / 4.31 | 15.1 / 15.2 |
| unit | 0.33 / 0.27 | 0.42 / 0.22 | 8.2 / 5.3 | 2.67 / 3.27 | 11.3 / 7.5 |
| fragment | 2.08 / 1.30 | 0.50 / 0.28 | 17.8 / 12.4 | 5.38 / 4.34 | 22.8 / 16.4 |

(literata / montserrat; 250, 4,000 and 16,000 words in BENCHMARK-TABLES.)

* **Size: met** by every mode with a wide margin (< 60 KB target; <= 23 KB even at 30,000 words). Sizes
  saturate with the glyph set (fragment ~600 glyphs from 16,000 words on).
* **Time: met only by unit mode** (0.27-0.33 s CPU, 0.36-0.54 s wall under load; with WOFF2 encoding
  0.5-0.75 s CPU). Remap (1.9-2.1 s) and fragment (1.3-2.1 s) miss the 1 s target. Most of their cost is per
  document rather than per word (remap subsets the original font with its layout tables; fragment cuts
  outlines), so they grow sublinearly: 30x the words cost 2.1-2.6x (remap, fragment) and 8-12x (unit) the CPU
  time. Not profiled further. The fidelity gate, when enabled, adds a FreeType render of the gate text.
* **Trace:** issuing costs ~0.06 s CPU per copy (0.14 s for the first 10, setup included), linear to 5,000
  copies. `verify` costs ~20-22 ms CPU per registered copy, linear: 10 copies 0.27 s, 1,000 copies 21.8 s,
  5,000 copies 102 s CPU (152 s wall), process peak RSS 0.46 GB. About 14 of the 20 ms are re-deriving the
  per-document biases and the copy's codeword with HMAC_DRBG (EXPERIMENT-LOG S1): an unmade optimisation,
  not a property of the method.
* The scale run used two dev fonts only; the 1,000-word build time and WOFF2 size of all 51 fonts, both
  splits, are in §2 (core_bench, same load caveat).

## 5. Human readability / visibility study

Not run. The kit (`VFE_shield_data/study_kit/`: 48 trials of paired pages - original vs. remap / unit /
fragment / Trace copies - in random order, an answer sheet, a key kept apart, and a scoring script with an
exact binomial test) is ready; no result is reported and none may be claimed.

## 6. Reproduce

From `C:\Users\Admin\Documents\VFE_shield` (data root `SHIELD_DATA`, default
`C:\Users\Admin\Documents\VFE_shield_data`). No Python package was installed for this work (all were present in
the global Python 3.12, versions in `shield/requirements.txt`); the OCR engine is npm `tesseract.js@5.1.1`
installed into `VFE_shield_data/node_ocr` (`npm init -y && npm install tesseract.js@5`), plus `pdftotext` and
`node` on PATH. Every benchmark writes `shield/results/<name>.json` with its config and environment.

```
python -m shield.lab.manifest                       # font manifest (store zips read-only; copies -> VFE_shield_data/fonts_ext)
python -m pytest tests/test_shield_core.py tests/test_shield_trace.py -q          # Shield tests
python -m pytest tests/test_engine.py -q                                         # existing engine regression

python -m shield.lab.bench_core                     # H1-H4, H2 fidelity, size/time: 51 fonts, ~2.5 h under load
python -m shield.lab.bench_l0 --fonts 3             # H1: DOM / innerText / pdftotext / PyMuPDF, with chance level
python -m shield.lab.bench_vision --fonts 3 --dprs 1,2                                   # H5 OCR
python -m shield.lab.bench_vision --fonts 3 --dprs 1 --sweep --jitters 0.032,0.064,0.096,0.128   # H5 sweep
python -m shield.lab.bench_adaptive --profile default                                    # Adaptive router
python -m shield.lab.bench_trace vector --fonts 5          # H6
python -m shield.lab.bench_trace vector_pages --fonts 5    # H6 multi-page PDF, glyph + layout
python -m shield.lab.bench_trace raster --fonts 5 --amp 0.001                            # H7
python -m shield.lab.bench_trace print --fonts 3 --amp 0.001                             # H8 (simulated)
python -m shield.lab.bench_trace print --fonts 3 --amp 0.003 --configs glyph,glyph+layout0.25
python -m shield.lab.bench_trace tardos --real-capacity    # H9 at the documents' code lengths
python -m shield.lab.bench_trace tardos --averaging        # H9 signal-averaging coalition
python -m shield.lab.bench_trace tardos                    # H9 general table (n up to 8,000)
python -m shield.lab.bench_trace interaction --fonts 3     # H10
python -m shield.lab.bench_trace raster --core fragment --fonts 3                        # H10 raster
python -m shield.lab.bench_trace crossmedia --fonts 3      # print-to-PDF of an HTML copy
python -m shield.lab.bench_trace ablation --fonts 3        # raster decoder parts
python -m shield.lab.bench_trace raster --fonts 1 --amp 0.001 --tag raster_confirm     # confirmation subsets
python -m shield.lab.bench_trace print --fonts 1 --amp 0.001 --tag print_confirm       #   on the final code
python -m shield.lab.bench_scale                           # H11 (records machine load)
python -m shield.lab.report > shield/docs/BENCHMARK-TABLES.md
python -m shield.lab.provenance --against HEAD             # which code produced each results file
python -m shield.lab.study_kit build                       # human study kit (NOT run)
```

Inputs that are not in the repository: the fonts (sha256 of every file in `results/font_manifest.json`), the
corpora (`VFE_shield_data/corpora/raw_kieu.txt`, sha256
020fab450a972e1b90e0f44424639932110cabf4be92e08aa5740edc7b003d46, and `raw_tatden.txt`, sha256
378601ad0288af79072e0d15fb258579b526c62457fb29d2c67c8c001cfdce6a; Wikisource raw pages fetched 2026-12-10),
the Tesseract `vie` model (sha256 112f6fd1d04ab4cb0208cad9cada8de214ae33a1e4db3750ffcda69262aef0a8) and
the bench issuer key (`VFE_shield_data/keys/bench_issuer.json`, a test key). With another issuer key or on
another day the Trace codewords differ (document ids come from the key and the clock): decisions and rates
reproduce, individual z values do not (EXPERIMENT-LOG P1).

## 7. Claims register

What may be said publicly, with the evidence behind it. Anything not in the "claimed" rows is not claimed.
Revised 2026-12-11 after the red-team report (F-001..F-009) and the remediation (REMEDIATION-LOG); the
production scope is remap (default) and unit (S-01).

| # | Statement | Evidence | Status |
|---|---|---|---|
| C1 | Protected HTML and PDF carry no recoverable text layer for **letters and digits**: DOM text, browser copy, pdftotext and PyMuPDF recover no more than chance for unit/fragment (<= +3.0 points over a shuffled prediction, <= 0.45% of words). Remap serves punctuation, symbols and spaces as themselves since F-005: on 6 fonts the DOM text and Chromium copy recover 7.3% / 7.1% of characters raw - the punctuation and symbols - which is +0.8 / +1.5 points over the shuffled chance level and 0.15-0.45% of words (before F-005: 0.6% / 0.0%, at chance). Applies to the protected blocks with a11y `none` or `deferred` (key not in the page); `label` puts the text in the DOM by design; `--missing keep` puts unsupported characters in clear (counted, warned). | `l0_extraction.json` (rerun after F-005, 3 fonts, 6 extractors), `core_bench.json` L0 (51 fonts, before F-005) | claimed for letters and digits |
| C2 | The experimental fragment mode stops decoders that match each served glyph on its own (L1: 0.0% of characters on all 51 fonts, fragment-3, and on the 6 fonts tested with fragment-2). It does **not** stop composition: rendering the display units against the base font recovers 97-99% (L2_compose), and the red team's script 100% of words in 8-30 s per page (F-001; on the remediated code 100% of words in 1.7-2.0 s per page, remap and unit too, REMEDIATION-LOG section 3). | `core_bench.json` L1 / L2, REMEDIATION-LOG F-001 | research result only; no production claim (experimental) |
| C3 | Remap/unit modes do not resist L1; no mode resists L2 (compose / font bank / frequency analysis) or OCR any better than the plain text; the base font is always identifiable from the served font. | `core_bench.json`, `vision_*.json`, F-001, L-05 | stated limitation |
| C4 | Output that passes `fidelity.release_check` matches the original under the tested renderers: FreeType/HarfBuzz at 14/18/32 px and, by default for every mode since the follow-up round (REMEDIATION-LOG section 4, R-001), Chromium 153/Windows - line starts of every paragraph at 0/320/480/720 px and pixels at 720 and 320 px; without Chromium the check fails closed (the FreeType-only opt-out is recorded and does not support this claim). Remap pages of text with multi-character numeric contexts (`(-5,2%)`, `=-5`, `€(5)`, `a--b`) are refused, not shipped (51/51 fonts on the punctuated benchmark text; the static UAX #14 model had passed them). Partial protection of an existing page is not claimed: it is experimental since R-006 (opt-in); for opt-in users `rewrite_check` compares the publisher's page and the rewritten page in Chromium at 1280 and 390 px only, without media-query, state or print styles (R-002, R-006). The claim covers whole-page / whole-block output (`html.page`), whose protected spans pin glyph and line-break styles against inherited host CSS (R-006); host `!important` rules and the host's block layout are outside it. Earlier statements below that cite the static line-break check describe the gate before that round. The gate texts include break-relevant punctuation: the core gate text (2 slashes, an en dash, brackets) and the F-005 set (brackets, `-`, `/`, `!`, `?`, `…`, `«»`, en/em dashes, a URL; remap layout identical to the original in 36/36 builds, 6 fonts x 6 texts x 2 widths). Production Adaptive rerun with the release check incl. Chromium: remap passed on 51/51 fonts (FreeType, line-break check, Chromium at 720 and 320 px); unit was refused on 51/51 by the line-break check (one en dash in the gate text) and, independently, failed Chromium on the same 7 fonts as in the core run and FreeType on 4. Earlier FreeType-only numbers (remap 51/51, unit 47/51, fragment 33/51, `core_bench.json`) predate F-005 and do not cover line breaking. A pass is not a visual-identity claim (C5). | `adaptive_production_default.json`, `remediation/f005/chromium_after.json`, REMEDIATION-LOG F-005 | claimed as a machine check for the tested renderers only |
| C5 | "Visually identical", "invisible", "no reader can tell". | none (no human study) | NOT claimed |
| C6 | An issued copy is identified exactly from its HTML or PDF after re-serialisation, manifest/metadata stripping, excerpts, text-only copy-paste, re-save and page subsets; never a wrong copy in 270 tests (benchmarks before the nonce change; the decision rule for single-channel evidence is unchanged). | `trace_vector*.json`; red-team t02 rerun | claimed under the C11 conditions |
| C7 | File marks survive an informed attacker. | implementer's canonicalisation 6/10 removed (H6: 40% left); red team's variant pairing removed the marks of every copy (0% left; weight 5/5, yshift 3/3, xshift 3/3, fragment 3/3; F-002) | NOT claimed (refuted) |
| C8 | One screenshot of one page at 96-144 dpi identifies the issued copy (180/180 for lossless, JPEG >= 50, blur, half-page crops; 279/300 over all simulated conditions), never a wrong copy; false-identification bound 1e-6 per decision, with 0 false matches in 3.2 million innocent comparisons. Red team (Roboto, copies 0 and 1 x 13 captures): DPR 1 22/26 (misses only at x0.75 and x0.5 downscales, never wrong), DPR 2 26/26; 54 null images, 0 accusations; screenshots of F-002-cleaned copies 4/4 insufficient. Measured on `weight` HTML copies, which the gate now refuses on most fonts. Default `yshift` PDF copies (page images 96/192 dpi, 6 fonts, REMEDIATION-LOG "Trace mark family"): PNG and JPEG 75 24/24, JPEG 50 11/12, x0.8 resize 6/12, phone photo 0/12, never wrong. | `trace_raster.json`, red-team t04 / t09, `remediation/logs/yshift/probe_yshift.json` | claimed, simulated distortions, unprocessed copies only; for the default `yshift` family only for lossless and JPEG >= 75 captures |
| C9 | Paper (print-scan) and camera robustness. | simulator only | NOT claimed |
| C10 | Collusion: with 1,000 words (~3,500 marks) at least one of up to 3 colluders is identified even at 20% decoding error, up to 4 at <= 5%; one page supports up to 3 only with near error-free evidence. Red team (1,877 positions, 7 strategies x 15 trials): 2-3 colluders always caught, 5 colluders 1-9 of 15, 8 colluders 0 of 15; no innocent accused. Tardos only. | `trace_tardos_real_capacity.json`, `trace_tardos_average.json`, red-team t02 | claimed, Monte Carlo model + one measured font |
| C11 | "Never a wrong copy" holds only under these operational conditions: the issuer master key is secret; evidence is verified against the registry that issued the copy and its record exists; copies were issued after the nonce fix (F-003); alpha in (0, 1e-3] (F-008, enforced); the verifier's key matches the registry's fingerprint (F-008, enforced); one decision per evidence file, made by the operator (dividing alpha by the number of attempts covers only non-adaptive retries: with candidate scores as feedback, 437 adaptive queries framed an innocent copy at any alpha, R-003); verification reports are not returned to evidence submitters (the default report now withholds scores); Tardos for accusations, payload only indicates. A Trace result identifies a registered copy, not a person; the issuer and anyone who can write the registry can frame a recipient. Red-team retests t06, t07, t10, t11: 0 innocents accused. | ARCHITECTURE anti-framing table, REMEDIATION-LOG F-003/F-006/F-008, hand-off retest table | claimed with these conditions |
| C12 | 1,000-word article: unit mode < 1 s, all modes < 20 KB WOFF2; remap/fragment 1.3-2.1 s CPU (remap 1.6-3.6 s in the O-10 profile run). | `scale.json`, REMEDIATION-LOG O-10 | claimed with conditions (loaded machine) |
| C13 | Protects against AI training crawlers / is AI-proof / OCR-proof / uncopyable. | contradicted by H4, H5, F-001 | NOT claimed |
| C14 | Payload mode identifies (indicates) a copy without the registry's codeword table; a never-issued payload verifies with probability 2^-32 per decoded file; it does not accuse and does not resist coalitions. | REMEDIATION-LOG C-01, F-004; red-team t07 (0/560 XOR triples, 0/6 forgeries) | claimed as identification only |
| C15 | The PDF word-shift channel identifies a copy whose glyph marks were cleaned; it is removed by cleaning plus re-typesetting. | `remediation/f002/pdf_after.json`, red-team t08 | claimed with the stated limit |
| C16 | For the tested hostile fonts and evidence (red-team a07 / a09 / a10 / a12 / r05): refused with ShieldErrors - structural limits at intake (implausible metrics; composite expansion > 4,096 instances or 65,535 points, R-004; CFF charstring expansion > 200,000 operands and operators per glyph or nesting > 32, CFF2 > 30 M in total, R-007: the red team's subroutine bombs, 1.2-41 KB, refused in 0.015-0.06 s, before 129 s CPU over a 20 s budget; more than 30 combining marks per base, text over 1,000,000 characters, R-005, and one paragraph over 100,000 characters, R-008b), fontTools build errors as UnsupportedFont, MemoryError as a refusal. Time: the CLI watchdog (`--max-seconds`, default 300 s) bounds every command; the library budget is checked between stages, per shaped paragraph and per glyph outline, not inside one fontTools / HarfBuzz / Chromium call and not in `load_font` (CFF analysis of the largest fonts 10-20 s), so services run Shield in a watchdogged subprocess (R-008c). No memory budget. Before the follow-up round this claim was false for the library (R-004: 108-240+ s at a 20 s budget; R-005d/e raw exceptions). | red-team retests, REMEDIATION-LOG F-007, F-009, R-004, R-005 | claimed for the tested cases, with these gaps |

## 8. Failed hypotheses and unfinished directions

What was tried and did not work, and what was left open. Kept so nobody re-runs the same idea expecting a
different result, and so that no claim silently rests on it.

**Failed or refuted (with the measurement that decided it)**

* **H4 - Shield raises the cost of an adaptive (L2) attacker.** No measurable difference from the plain
  text or the B1 baseline for compose, font-bank and frequency attacks (§1). Claim dropped.
* **Fragment mode as a defence beyond per-glyph matching.** It stops decoders that match each served glyph
  alone (L1 0.0%) but the red team's composition script (F-001) decodes it to 100% of words in seconds, as
  fast as remap and unit. Not fixable within the fidelity rule; fragment mode is experimental (S-01).
* **Hiding unit boundaries** (advances distributed over the pieces) was rejected before building: it would
  only defeat the segmentation shortcut, and on Chromium/Windows quantised glyph origins break fidelity
  (EXPERIMENT-LOG C3).
* **Homophones against frequency analysis.** Two codes per glyph left L2_freq unchanged (the solver works
  on outline classes); default is 1, more is experimental.
* **Decoy codes** (Latin letters instead of PUA): no measured benefit against any attack; experimental.
* **Shield Vision** (outline jitter to raise OCR error within the fidelity gate): every tested amplitude
  (0.004-0.128 em) fails the gate; none raises OCR error acceptably (H5).
* **Vector Trace marks that survive an informed holder.** Refuted twice: the implementer's canonicalisation
  removed the evidence in 6/10 copies (40% left, H6), the red team's variant pairing (F-002) in every copy
  (0% left, z ~30 -> <= 3.2). One copy contains both variants of each letter; the base font names itself.
  Not built: per-letter codes, per-copy subsets, more variants (each costs capacity and moves the attacker
  one script further).
* **The PDF layout channel as a robust second layer.** It survives glyph cleaning (after the per-channel
  test fix) but every shift is exactly +-0.25 pt, so cleaning plus re-typesetting removes it (F-002, t08).
* **Payload mode as an accusation-grade code.** CRC-32 framing let three colluders frame an innocent
  (C-01, F-004); with a keyed MAC it is identification-only (forgery 2^-32 per file, no coalition resistance).
* **Clock-derived document ids and registry-unique copy indices as codeword identity.** Both collided in
  practice (F-006: same clock tick; F-003: registry restore / second instance) and accused innocents. Now
  random ids plus a random per-issuance nonce.
* **The FreeType gate as the release gate.** It cannot see browser line breaking (F-005: lines 12 vs 8 passed
  default and strict) nor Chromium's rasteriser (unit: 7/51 fonts pass FreeType and fail Chromium).
* **Gating a differently keyed build** (A3): the fragment verdict depends on the key (O-09: 4/6, 1/6, 3/6
  keys pass), so a gate on another build says nothing about the returned one.
* **F-005 designs that did not reach 36/36** (6 fonts x 6 texts x 720/320 px in Chromium): coding every
  non-space character (before) 17/36 layout-identical; coding punctuation with codes of the same line-break
  class (v1) 29/36; serving punctuation plain with WORD JOINER only (v2) 35/36. Final (v3, plain punctuation
  + WJ/ZWSP by the measured Blink pair rule) 36/36 - at the cost that remap pages show punctuation in clear
  (L0 rerun: on 6 fonts the DOM text and Chromium copy recover 7.3% / 7.1% of characters raw - the punctuation and symbols - which is +0.8 / +1.5 points over the shuffled chance level and 0.15-0.45% of words (before F-005: 0.6% / 0.0%, at chance)).
* **H11 for remap** (< 1 s per 1,000 words): not met, also after O-10 (1.6-3.6 s CPU in the profile run);
  most of the time is fontTools' subsetter.
* **Raster decoding of downscaled DPR-1 captures** (x0.75, x0.5): "insufficient evidence" (red team 22/26 at
  DPR 1; 26/26 at DPR 2). Never a wrong copy, but not an identification.

**Unfinished directions (not built or not measured; no claim rests on them)**

* Boundary marks placed from a Chromium measurement of the original page (WJ where the protected page has an
  extra break opportunity, ZWSP where it lacks one): in a simulation (`remediation/probe_r001_rates.py`) every
  probe string then broke like the original (r01 tokens 14 -> 0 differing, pairs 1,418 -> 0, r03 finance 60 -> 0
  at every width). Not built (research director's decision): the served text would depend on the Chromium build
  and Chromium would be needed at protect time; remap stays fail-closed on such text.
* Coding punctuation AND re-inserting every original break opportunity as an explicit ZERO WIDTH SPACE
  (a smaller DOM leak than plain punctuation: break positions instead of characters). Needs the browser's
  exact break opportunities per pair (measured here only for ASCII contexts on Chromium); not built.
* Diagnosis of the unit-mode FreeType/Chromium disagreement (7/51 fonts, large pixel differences on
  monospace and serif designs with equal boxes); handled by gating unit in Chromium, not explained.
* Line-break behaviour and rendering in Firefox and WebKit; other OS rasterisers; print drivers.
* Trace `weight` variants that pass the Core default profile (they fail it at 0.001 em; `yshift`, now the
  default, passes in PDF on 48/51 but is weaker in raster evidence after resampling). A PDF gate and checked
  Trace copies were added in REMEDIATION-LOG section 4.
* Signed registry copy records (anti-relabelling); an asymmetric (buyer-seller) protocol so that the issuer
  cannot frame a recipient; blind raster decoding; registry merging across instances.
* Human readability / visibility study (kit built, not run); physical print-scan and camera tests.
* Coverage-guided fuzzing of intake and of the evidence parsers; a corpus of real malicious fonts.
* Remap speed (the subsetter) for H11; a GPOS (space, unit) pair table for space-kerning fonts (B3);
  per-run script itemisation for mixed-script paragraphs (O-05); removing the production decoder's import
  of `shield.lab.attacks` (O-06).
* `a11y=deferred`: padding of ciphertext lengths, a cryptographic review, a screen-reader test.
* Constant-time Ed25519 (`license_core` is pure Python) before any signing service.
* Directions raised by the external Sans AI comparison (§9), listed, not built: protecting existing PDF and
  DOCX files (Sans AI rebuilds them; Shield only writes new PDFs from text), browser / WASM packaging of
  remap and unit (Sans AI runs as an extension), a font-less "social" mode for sites where no web font can
  be embedded (Sans AI's homoglyph + bidi mode, decoded there in < 5 ms - it would only stop naive
  scrapers), and fragment speed on Vietnamese-heavy text (5-9 s reported there; fragment is experimental).

## 9. Comparison with real Sans AI v4.5.8 (external run, not re-verified by us)

An external benchmark run on the owner's side by another tool compared the real Sans AI Chrome extension
v4.5.8 (Brave 158, clean profile) with Shield at `8062cf3` (before this remediation):
`VFE_shield_data/sans_ai_real_benchmark/` (`SANS-AI-REAL-BENCHMARK.md`, `REPRODUCE.md`, `results/*.csv|json`,
`scripts/`). Its numbers are cited here as reported; we did not re-run them, and they are kept apart from
our B1 baseline, which is our own reimplementation of the Sans-AI-class idea (§0). Headline facts as
reported there:

* Sans AI's web font covers 76 characters (a-z, A-Z, 0-9 and basic punctuation). Other characters pass
  through in clear: 100% of the Vietnamese accented letters were leaked in its HTML output (253/253 on the
  full-alphabet sample), and its PDF mode shows them as "?" (fallback to a Courier font without them).
* Its font is monospaced (600 units per glyph) with no kerning.
* Embed HTML 39-210 KB (zero-width and bidi characters around every letter) vs. Shield unit 8-53 KB.
* Per-glyph template matching recovered 100% of Sans AI web output in 34-76 ms; its PDF output 99-100% by
  ignoring the invisible (`3 Tr`) decoy text and sorting glyphs by position.
* For Shield it measured fragment-mode L1 at 0.0% and L2 compose at 92-94% - consistent with F-001; this
  report does not adopt that run's wording that Shield "blocks L1 absolutely": fragment mode stops per-glyph
  matching only, does not stop composition, and is experimental (S-01). It also reported fragment build
  times of 5-9 s on Vietnamese-heavy text and Adaptive 11-16 s (pre-remediation code).
* It independently reproduced F-005 on Shield remap (Chromium broke lines differently at an em dash between
  coded letters; blur_max 199 on Be Vietnam Pro, sample 01) and reported the `adaptive._profile` TypeError
  (REMEDIATION-LOG E-01). Sample 01 is now a regression case: with the remediated coding Roboto, IBM Plex
  Mono and Be Vietnam Pro pass the release check at 720 and 320 px with blur 0 (with the old coding the
  line-break check fails closed on all three; our Chromium page reproduced the pixel difference on Roboto
  at 720 px, blur 181.5, not on Be Vietnam Pro, whose layout parameters differ from the external harness).
