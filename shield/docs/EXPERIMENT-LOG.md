# VFE Shield - experiment log (Phase II)

Format per entry: hypothesis -> implementation -> experiment -> measurement -> analysis -> refinement.
Dead ends and negative results are kept. Probe scripts live in `VFE_shield_data/scratch/` (not in the repo);
anything a number in BENCHMARK-REPORT.md depends on is in `shield/lab/` and writes JSON to `shield/results/`.

Environment for all entries unless noted: Windows 11 Pro, Python 3.12, fontTools 4.68, uharfbuzz 0.57,
FreeType via freetype-py, headless Chromium 153.0.8010.12 (playwright, launched via executable path because
the installed playwright build expected a newer headless-shell revision).

## C1  Rendering model of overlapping glyph pieces (2026-12-10)
* Hypothesis: if a letter is drawn by several glyphs whose outlines overlap, browsers composite each glyph
  separately (SrcOver of coverage), so a hard butt-join of two pieces shows an anti-aliasing seam, and an
  overlap band shows a darker band where both pieces are partially covered.
* Probe (`probe_seams.py`): two half-squares, butt-joined vs. overlapping, in Chromium and in FreeType with
  SrcOver compositing. A first version compared tiles at different sub-pixel phases and showed false seams;
  fixed by aligning x offsets to integer spacing.
* Result: butt joins show a seam of up to ~60/255 at 1 px; overlaps show doubled edge AA wherever the
  overlap band meets the visible outline. Inside the stroke an overlap is invisible (coverage already 1).
* Refinement -> lens junction: overlap half-width w(s) = min(Wmax, slope * d(s)), d = distance of the cut
  point to the outline, so the overlap closes exactly at the outline crossing (no doubled edge pixels) and is
  wide inside the stroke (no seam). Synthetic shapes: lens junction max diff < 8/255 at 13-40 px.

## C2  Fragment fidelity on real glyphs: crossing angle and clearance (2026-12-10)
* Probe font: Lora (later found to fall in the held-out split, see M1 - disclosed as probe-contaminated).
* Observation 1: diagonal cuts crossing a vertical stem at a shallow angle leave a visible lens edge hugging
  the outline (worst blur 40+/255). Fix: every crossing must be >= 55 degrees (`min_cross_deg`).
* Observation 2: cuts running parallel and close to an edge they do not cross (A crossbar, T stem, U+01AF
  horn) leave a thin lens along that edge. Fix: away from crossings, the cut keeps >= 0.025 em from any edge
  (`clearance_em`). Worst blurred spot 26 -> 16 /255.
* Both rules are geometric acceptance tests on a candidate cut; neither is tied to a font.

## C3  Browser rendering facts that shaped the design (2026-12-10)
* Private-use code points are itemised as script Unknown: GSUB/GPOS lookups registered only under 'latn'
  do not apply. Remap mode therefore mirrors the 'latn' script record into 'DFLT' -> remap mode is
  pixel-identical to the original in Chromium (0 differing pixels at 13, 18, 40 px on the probe).
* The FT gate originally forced script=Latn for the shielded text, which hid the bug above. The gate now
  guesses segment properties like a browser does.
* Chromium/DirectWrite applies TrueType hinting and snaps composite component offsets when the
  ROUND_XY_TO_GRID flag is set. Glyph modes produce unhinted simple glyphs, so the honest reference for
  those modes is the original with hinting stripped and the flag cleared (`builder.strip_hinting`); the
  hinting loss itself is reported separately as "renderer delta".
* Variable-font instances with OVERLAP_SIMPLE flags make FreeType oversample (and differ from Chromium);
  intake instantiates with overlap removal.
* Paragraph strut: a `.doc` block whose own font is not the shield font got a 54 vs 56 px line box. The
  block font-family is now the shield family.
* Pen schemes: 'walk' (each piece at its own pen position) is much worse in Chromium (mean 8-14/255) than
  'stack' (all pieces of a unit at one pen position, last one carries the advance): Chromium on Windows
  quantises glyph origins, so pieces at different origins misalign by up to a pixel. 'stack' is the default.
  Consequence (security): unit boundaries are visible in the glyph stream (zero-advance pieces followed by
  one advancing piece). See KNOWN-LIMITATIONS.md.

## C4  Fragmentation speed (2026-12-10)
* Profile of `protect()` (fragment mode, 128 distinct symbols, Lora): 2.79 s, of which fragment() 2.23 s;
  shapely distance/contains/tangent calls ~1.3 s.
* Refinement: flattened outline segments with vectorised numpy crossing / distance / ray-casting
  (`fragment._Geom`), candidate cut offsets scanned in random order with early stop, island geometry built
  once per island, distance queries restricted to segments within reach of the cut line.
* Result: 2.79 s -> 1.32-1.38 s for 128 symbols (~10 ms/symbol), per-glyph FreeType fidelity unchanged
  (max blur 2-12/255 at 14-100 px on m n o u-horn o-horn-grave). A 1,000-word article has ~150-250 distinct
  units, so fragment mode is ~2 s: H11 (<1 s) is not met by fragment mode yet; remap/unit modes are ~0.3 s.

## G1  Pre-registered fidelity gate profiles (2026-12-10, before the 51-font run)
* strict : blur(sigma 1 px) <= 10/255, 0 pixels > 64/255, mean <= 0.6/255 on ink, exact layout.
* default: blur <= 32/255, <= 5 pixels > 64/255 per 10k ink pixels, mean <= 4/255, exact layout.
* Rationale for default: on the probe, the original font rendered hinted vs. unhinted by the same Chromium
  differed by blur 22-39/255 and 85-234 pixels > 64/255; the default profile is at the low end of what two
  legitimate renderings of the same font differ by. Profiles are fixed from here on; raw metrics are
  reported alongside pass rates under both profiles.

## M1  Benchmark font manifest (2026-12-10)
* 51 families: the 16 pre-unpacked OFL families + 35 store families (native Vietnamese, OFL, zip <= 3 MB)
  chosen by sha256(slug) order with category quotas (sans 6, serif 6, mono 6, script 7, display 8) and the
  first 2 variable store families. 44 TTF / 7 CFF; 16 variable (14 of the pre-unpacked "Regular" files are
  variable fonts). All 51 pass intake (152 s total; variable instancing with overlap removal dominates).
* Split by sha256(lower(family))[0] < 128: 26 dev / 25 held-out. Lora, Roboto and EB Garamond (used in C1-C4
  before the split existed) fall in held-out; held-out results are reported with and without them.
* `shield/results/font_manifest.json` (rule + file hashes).

## T1  Intake fuzzing found an unhandled error path (2026-12-10)
* `tests/test_shield_core.py::test_intake_fuzz_only_structured_errors` (60 random mutations of a small
  synthetic font): a corrupted glyf table made `font_safety.check_glyf_composites` raise a plain ValueError
  that intake re-raised. Fixed in Shield intake (not in font_safety): every exception while parsing or
  preparing an untrusted font becomes InputRejected (MemoryError -> LimitExceeded), with the cause type in
  the error details.

## A1  Core smoke run used two held-out fonts (2026-12-10) - disclosure
* The first end-to-end run of `bench_core` (`VFE_shield_data/runs/smoke_core.json`) used be-vietnam-pro and
  crimson-pro, which are held-out. It was a pipeline check; no Shield parameter was changed because of it
  (the fragment parameters were fixed in C2 on Lora - itself held-out, see M1). Changes made afterwards were
  bug fixes (see B1, B2) and the attack implementations.
* Smoke numbers (2 held-out fonts, 450-word page): L0 ~1% for PUA schemes (title text), B2 26%, B0 99%;
  L1 per-glyph: fragment 0%, unit/remap/B1/B2 99%; L2_compose 99.4% for every scheme; L2_bank 76-88%;
  L2_freq 92-95%. Fragment failed the default gate at 14 px on both (blur 34.7 > 32).

## A2  Adaptive attacks break every Shield mode (2026-12-10) - negative result
* L2_compose (attacker has the base font): HarfBuzz-free; the attacker renders each display unit of the page
  (all zero-advance pieces stacked + the advancing piece, exactly what the browser draws) and matches it to
  templates of the base font's glyphs and ligatures. Because the fidelity requirement makes every unit look
  like the original letter, this recovers ~99.4% of characters for remap, unit and fragment alike. Fragmentation
  only defeats the per-glyph (L1) attacker.
* L2_bank (attacker does NOT have the base font; bank = other manifest fonts, bbox-normalised nearest
  neighbour): 76-88% in the smoke run; final numbers in BENCHMARK-REPORT.md.
* L2_freq (no rendering at all): units are merged into classes by outline identity, then a trigram language
  model (trained on other Vietnamese text: rest of Tắt đèn, Truyện Kiều, news/dialogue/short sets - never the
  attacked page) and simulated annealing solve the substitution: 91-95% on ~3,100 characters. Homophones (2
  codes per glyph) do not help: the solver works on outlines, not codes.
* Conclusion recorded before the full run: Core is an L0/L1 defence. Against L2 it is a cost (a base font or
  a few thousand characters of text plus a language model), not a barrier. H4 is judged on these numbers.

## B1  CFF glyph fonts could not be built (2026-12-10) - bug
* `builder.build_glyph_font` asked fontTools for a glyph set before `hmtx` existed -> KeyError for every CFF
  source in unit/fragment mode (the earlier tests only used TTF). Fix: LSB (= xMin) computed from the rounded
  outline ops. All 7 CFF manifest fonts now build; PDF output with CFF (FontFile3/OpenType) renders.

## B2  Gate artifact: contextual alternates across spaces (2026-12-10) - bug in the gate, not in Shield
* Monaspace (texture healing: `calt` reacts to neighbouring letters across spaces) failed the FT gate with
  blur 210/255. Cause: the gate shaped the reference line by line, so the reference lost context that the
  protected text (shaped once per paragraph at protect time) had. Fix: the reference paragraph is shaped once
  and cut into lines by cluster. Remaining real limitation: a browser breaking lines at different places than
  the plan can change contextual forms at line ends (KNOWN-LIMITATIONS).

## T2  Trace channel design (2026-12-10)
* Positions = ink-unit occurrences, 1 bit each (variant v0 = -a, v1 = +a of a signed contour offset,
  'weight'). Codes: Tardos (arcsine bias, cutoff t = 0.01) or balanced (p = 1/2); soft symmetric score;
  Bernstein bound with V = sum yhat^2, M = max |term|; per-copy threshold alpha / N_copies. The bound holds for
  ANY observation as long as an innocent copy's codeword is independent of it (secret master key).
* Payload mode: 64-bit pseudonymous payload + CRC-32, K = 7 rate-1/2 convolutional code, keyed permutation and
  whitening, soft Viterbi.

## T3  Payload codewords are correlated (2026-12-10) - design correction
* First verify() scored payload-mode copies with the Tardos bound and accused several copies at once: all
  copies of one document share the issuer/doc parts of the payload, so their coded bits agree on most
  positions and the independence assumption fails. Payload mode now decides on CRC-32 + registry consistency
  only (random-error false decode ~2^-32 per decode; not an adversarial bound). Tardos/balanced modes keep
  the Bernstein bound.

## T4  Weight variants: two sign/geometry bugs (2026-12-10)
* `embolden(+d)` shrank glyphs (orientation sign inverted for TrueType clockwise outer contours) and moved
  off-curve points by the corner miter factor (overshoot). Fixed: orientation from the signed area, on-curve
  points miter-limited, off-curve points moved by d. Test: area grows with d > 0 and shrinks with d < 0.
* `protect` applied variant v > 0 on top of variant 0's pieces (net ~0 for antipodal variants); now every
  variant is applied to the original pieces.

## T5  Trace amplitude vs. the Core fidelity profile (2026-12-10, dev fonts only) - negative result
* `results/trace_amplitude_scan_dev.json`: unit mode + weight variants, FT gate at 14/18/32 px against the
  unhinted original, 26 dev fonts. Default-profile pass: 0.0008 em 4/26, 0.0012 em 1/26, 0.002 em 0/26,
  0.003 em 0/26 (median worst blur 8.9 / 9.9 / 16.5 / 23.9). Failures are on the MEAN criterion (<= 4/255 on
  ink): a uniform edge offset of ~1 font unit changes every edge pixel a little. glyf coordinates are
  integers, so 0.0008-0.0012 em are both ~1 unit at UPM 1000: smaller is not representable.
* Decision recorded here BEFORE any held-out Trace result: operating point amplitude 0.001 em (about one font
  unit), chosen on dev only (this scan + Chromium screenshot decoding on dev font literata: BER 0.4-1.7%,
  z ~ 29 for a 450-word page at DPR 1/1.25/1.5 PNG and JPEG 75). Trace copies therefore do NOT pass the
  pre-registered Core default profile; this is reported as a fidelity cost, with raw metrics, and no new
  "Trace budget" pass criterion is introduced after the fact. 0.003 em is run as a second point for print.

## T6  PDF layout channel (word shifts) (2026-12-10)
* Brassil-style word shift: in lines of >= 3 words, words 1, 3, 5, ... move by +-d pt while neighbours stay
  (line breaks identical in every copy); balanced code in its own key domain; vector decoder from MuPDF glyph
  origins (relative to the preceding unit), raster decoder = matched filter with R0/R1 = all slots -d / +d.
* First check (dev font literata, ~1,000 words, 453 slots, 2 pages): vector exact; SIMULATED print-scan at
  300 and 200 dpi: slot BER 0.000 at d = 0.25 pt and 0.5 pt; z = 21.3 (= sqrt(453)) -> copy identified.
  Combined with weight variants (two-stage decode): glyph BER 0.3% (300 dpi) / 8% (200 dpi), z 36-47.
* This is the Trace channel of the `no-variants` build mode (no glyph variants, no homophones).

## T7  Informed canonicalisation removes vector marks (2026-12-10) - negative result
* Attack (`bench_trace._canonicalise`): render every display unit of the HTML copy, merge units whose
  renders are near-identical (L1 distance < 10% of ink at 32 px) and rewrite all occurrences with one code
  sequence. With a 3% threshold the v0/v1 variants were not merged (z stayed 29.3); at 10% they were and the
  evidence fell to z 5.0 -> "insufficient evidence". The benchmark uses 10%. The canonicalised page draws
  each symbol with one variant everywhere, so screenshots of it carry no per-copy evidence either: against an
  informed leaker who has the HTML (or PDF), glyph-variant Trace is a deterrent, not a guarantee.

## D1  Decoy-alphabet code space and the chance level of L0 numbers (2026-12-10)
* `codes='decoy'`: codes drawn from 168 Latin letters that have no canonical decomposition (NFC/NFD-stable),
  spilling to PUA. Copy-paste then yields letter gibberish instead of PUA boxes. A "looks like Vietnamese"
  decoy was not built: precomposed Vietnamese letters decompose under NFD, which would break rendering when a
  CMS normalises text.
* Measurement artefact found: edit-distance "char recovery" of random letters against real text is not 0
  (chance alignment): decoy unit mode on 3 news paragraphs scored 20% with zero information; B2 shuffle's 26%
  L0 number is mostly the same artefact. L0 is therefore also reported as word recovery and against a
  shuffled-prediction chance level (BENCHMARK-REPORT.md).

## AD1  Adaptive router: candidate list fixed before the 51-font run (2026-12-10)
* Order: fragment (3 pieces) -> fragment (2 pieces, clearance 0.035 em) -> unit -> remap; each built on the
  whole document text and gated (FT, default profile, 14/18/32 px); first pass wins. No per-font parameters;
  the font profile is recorded only. A first version gated on a 600-character prefix and let a fragment build
  through that fails on the full text (be-vietnam-pro): the gate now uses the whole text by default.

## V1  Vision / OCR harness (2026-12-10)
* Engines: Tesseract 5 `vie` via tesseract.js 5.1.1 (WASM, node; model vie.traineddata sha256 112f6fd1...,
  downloaded once into VFE_shield_data/models/tessdata) and RapidOCR (PP-OCR ch/en, no diacritics).
* First font (literata, news set, DPR 1): Tesseract CER plain 0.37%, remap 0.37%, unit 0.50%, fragment 0.62%,
  Trace 0.50%, jitter 0.004-0.032 em 0.50-0.75%. OCR reads Shield output as well as plain text; outline
  jitter up to 0.032 em does not raise OCR error. Full table in BENCHMARK-REPORT.md.

## T8  Raster decoder: scale estimation failed on repetitive text (2026-12-10) - bug
* `tests/test_shield_trace.py::test_raster_screenshot_decoding` (Lora, the same 3 paragraphs repeated 6 times,
  DPR 1.25) returned "scale estimation failed": with repeated text every SIFT descriptor has an equally good
  second match, the ratio test discards them all; at DPR 1.5 RANSAC returned a degenerate (zero-scale) fit.
* Fix (`raster.estimate_scale`): discard SIFT fits with a scale outside 0.25-2.5 and fall back to the width
  ratio of capture to scale-1 reference (correct for full-width captures: full pages, top/band crops, uniform
  resizes; a narrow centre crop still needs SIFT). The repetitive case now identifies the copy at DPR
  1 / 1.25 / 1.5 / 2 (z ~25, BER 0.5-1.2%). The fallback was added AFTER `trace_raster.json` was produced; it
  only engages where the old code returned "scale estimation failed" (those rows are reported as they ran).

## T9  Remap mode with missing='notdef' raised KeyError (2026-12-10) - bug found by fuzzing
* `tests/test_shield_core.py::test_protect_text_fuzz_only_structured_errors` (120 random strings with combining
  marks, controls, emoji, PUA, random missing policy; modes remap/unit/fragment): remap mode built codes only for
  ink units, so a 'missing' unit (kept as a visible .notdef box) had no code -> KeyError (U+0300).
* Fix: remap codebook gets one code for the visible .notdef (key -1), mapped to glyph 0 by `build_remap_font`.
  The fuzz test now raises only ShieldError subclasses for all 120 inputs.
* `test_deferred_a11y_decrypts_in_chromium` first failed because WebCrypto is unavailable on about:blank
  (not a secure context); served from 127.0.0.1 it decrypts every paragraph and a wrong key fails. Recorded as
  an integration requirement (HTTPS or localhost) in KNOWN-LIMITATIONS / INTEGRATION.

## B3  Gate artifact: line advance measured without paragraph context on the shielded side (2026-12-10) - bug in the gate
* Held-out font playfair-display failed the FT gate in remap mode with "line advance differs by 17 font units"
  (core gate text) while every pixel matched (max diff 0). Cause: the reference line advance was cut from the
  paragraph shaped once (so it includes the kerning between the line's last letter and the breaking space),
  the shielded line was shaped alone (no space after it, so no such kerning). In remap mode the shielded font IS
  the original font, so this was a pure measurement asymmetry. Fix: the shielded codes are shaped once per
  paragraph and cut at the same words as the reference (`fidelity._cut_line`). Glyph-mode fonts have no
  layout tables, so their numbers cannot change; remap-like schemes (S-remap, B1, B2) can.
* Found on a held-out font after the 51-font run; the fix is a measurement correction, not a threshold change.
  `bench_core --regate` re-runs only the FT gate with the same documents and keys and writes
  `core_regate.json` (old and new verdicts); BENCHMARK-REPORT.md shows both.
* Not fixed (real behaviour, fail closed): unit/fragment modes move a space's kerning with the NEXT letter
  (GPOS pair on the space glyph) into the unit before the space, because the shielded space stays U+0020 so
  that browsers can break lines there. At a line break that unit is wider/narrower than the original by that
  kerning value (playfair-display 30 units, my-soul 50 units): invisible for left-aligned text, but it changes
  the width a browser uses to decide whether the next word fits, so a rare different line break is possible.
  The gate flags it ("line advance differs") and Adaptive falls back to remap for those fonts. A GPOS pair
  table (space, unit glyph) in the shielded font would reproduce the original exactly but leaks which units
  kern with a space; not built.

## R1  Failed / superseded benchmark runs (2026-12-10) - disclosure
* `core_bench` run 1 (started 17:37, written 19:26; archived as `VFE_shield_data/runs/core_bench_run1.json`):
  S-unit crashed on 6 of 51 fonts (montserrat, nunito, playfair-display, source-serif-4, judson,
  cmu-typewriter-text-variable-width) with an IndexError in fontTools' TTGlyphPen (an empty contour). The fix
  (`outlines.round_ops` drops empty contours) was written at 17:43, after the run had imported the old code;
  the crash does not reproduce on the fixed code with the benchmark's own keys and texts. The run also used
  the gate before fix B3. Its `environment` block was computed when the file was written, so it named the
  commit of 19:26 (50136da, dirty) rather than the code that ran - a provenance bug: `environment()` now
  records git commit, dirty flag (tracked files) and a sha256 of every `shield/**/*.py` at process start.
  The core benchmark was re-run from scratch on commit 2518ab7; BENCHMARK-REPORT.md uses that run only.
* `trace_raster` run 1 (archived as `runs/trace_raster_run1_aborted.json`): 7 of 10 fonts aborted part-way,
  4 by the degenerate SIFT scale bug (T8, ZeroDivisionError) and 3 by Chromium "Unable to capture screenshot"
  under heavy machine load (the lab Browser now retries a failed capture twice; results are unaffected).
  Re-run from scratch with the fixed decoder. The fragment-mode raster check (H10) was re-run the same way.
* Runs that were already in progress when later fixes landed (print-scan, Tardos) record their code state
  at write time (older `environment()`); none of the later fixes touch their code paths except the raster
  scale fallback, which print-scan does not use (it estimates dpi separately).

## T10  Raster presence check - negative result (2026-12-10, dev font literata only)
* Idea: treat a unit box as unobserved when the observed pixels do not correlate with the model (blank
  margins, page breaks, occlusion). Implemented as `extract_raster(min_corr=...)`, default 0 (off).
* Measured on literata (dev): png / resize0.6 / phone / crop_band screenshots and a browser print-to-PDF
  rendered by MuPDF at 96 and 150 dpi, min_corr 0 / 0.3 / 0.5: identical decisions; BER changed by at most
  0.6 points (print-to-PDF 27.7% -> 28.2% at 96 dpi). No box was dropped on full captures. Kept off.

## X1  Cross-media: HTML copy saved with the browser's print-to-PDF (2026-12-10)
* `bench_trace crossmedia` (Chromium page.pdf, Letter, scale 1; MuPDF renders of the PDF pages): smoke on one
  dev + one held-out font: the PDF text layer carries the copy's code points (Chromium writes ToUnicode from
  the text), so L0 text extraction of the printed PDF recovers 0% of the real text, and vector decoding of
  that text layer identifies the copy exactly (1,602 of 1,602 positions). Raster decoding of the MuPDF page
  renders against the Chromium screen references identifies the copy with BER 27% (96 dpi) / 15-19% (150 dpi),
  z 13-20: a renderer mismatch (MuPDF vs. Chromium anti-aliasing), not lost marks. Full run in the report.

## AD2  Adaptive router on all 51 fonts after fix B3 (2026-12-10)
* `bench_adaptive --profile default` (candidate list AD1, unchanged): every font got a strategy that passed
  the default gate; none failed closed. dev 26: fragment-3 22, fragment-2 2, unit 2. held-out 25:
  fragment-3 16, fragment-2 4, unit 3, remap 2. Run 1 (before B3; archived `runs/adaptive_default_run1.json`)
  had one held-out font fail closed (my-soul) - the gate artifact, not a font problem.
* The two remap fallbacks (playfair-display, my-soul) are the space-kerning case of B3: every glyph mode
  fails "line advance differs by 30/50 font units". So for those fonts the protection that ships is remap
  (L0 only, no L1 resistance) - a real cost of the fidelity rule, reported as such.
* The other first-candidate failures are blur 32.1-38.7 vs. the 32.0 limit (fragment overlaps at 14 px) and
  one mean 4.36 vs. 4.0 (tiny5-duo-crt, a pixel display font).

## T11  Tardos: signal-averaging coalition (2026-12-10)
* Added to the Monte Carlo (H9 names averaging explicitly): where colluders' copies differ, the decoder sees
  the fraction of colluders holding variant 1, shrunk by the channel (an ideal linear decoder of an averaged
  image; agreeing positions as before). n = 1,600 / 3,500, c = 2-5, flips 0 / 0.05 / 0.2, 200 trials,
  1,000 users: catch rate is at least that of the worst discrete strategy in every cell (e.g. n = 1,600,
  flip 0.05: c = 3 100% vs. 81% worst discrete; c = 4 46% vs. 1.5%), 0 false accusations in 4.8 million
  innocent tests. This is a model, not a measurement on averaged real screenshots.

## P1  Provenance per file; reruns of pre-provenance results (2026-12-10)
* `environment()` now also records a short sha256 per `shield/**/*.py` at process start
  (`shield_py_files`); `python -m shield.lab.provenance [--against COMMIT]` recomputes the tree hash of every
  commit since the baseline and reports which code state each results file matches.
* Every results file whose process started before start-time provenance existed was archived
  (`VFE_shield_data/runs/archive_preprov/`) and re-run on commit 180acb4 or later (where the tree was dirty,
  `provenance --against` shows that only lab/report files differed), except where stated in
  BENCHMARK-REPORT §0. The L0, H10 and vision-sweep reruns were bit-identical to the archived files (48/48,
  36/36, 60/60 rows; vision OCR 216/216 rows identical except the timing field); the vector reruns reproduced every decision (290 of 290 rows)
  but not the z values (median |dz| 0.76, max 4.2): Trace document ids are drawn from the issuer key and the
  clock (production behaviour), so each run issues different codewords. Decisions and rates are the
  reproducible quantities; z values are not bit-reproducible, and a third party will also use its own issuer
  key (the bench key lives in `VFE_shield_data/keys/`, outside the repository).

## R2  Confirmation reruns of the long runs on the final code (2026-12-10)
* H7 raster (`--fonts 1 --tag raster_confirm`, commit c8168fe, clean): literata + be-vietnam-pro, 30
  conditions each: 55/60 identified vs. 57/60 for the same fonts in the main run; 0 wrong accusations in
  both; 58 of 64 rows (incl. nulls) with the same decision. The 6 differences are marginal captures
  (downscaled x0.6/x0.8 or simulated phone, BER 36-41%) and go both ways: near the threshold the decision
  depends on the copy's codeword, which differs between runs (P1). Per-cell rates of those conditions are
  therefore uncertain by about +-1 in 10; the claims use the clean conditions.
* H9 real-capacity Monte Carlo re-run on the final code with the same fixed seed: 126 of 126 rows identical
  (the simulation draws nothing from the clock); the averaging-coalition table re-run: 24 of 24 identical.
* H8 print-scan: `--fonts 1 --tag print_confirm` on the final code (literata + be-vietnam-pro, all four
  channel configurations): 64 of 64 rows with the same decision as the main run.
* Two results whose processes started from a dirty tree before per-file hashes existed (`adaptive_default`,
  `trace_tardos_average`) were archived (`VFE_shield_data/runs/archive_prehash/`) and re-run on commit 335f501
  (clean). Adaptive: the same strategy for 51/51 fonts and identical attempts for 49; for the two remap
  fallbacks (playfair-display, my-soul) the remap attempt's WOFF2 size differs by 52 / 28 bytes. Cause:
  Shield saves its fonts with fontTools' default `recalcTimestamp=True` (fontTools 4.68), so `head.modified`
  is the save time and served font bytes are not bit-reproducible (here the glyph-mode attempts happened to
  give identical sizes). No decision depends on it; it does tell anyone who downloads a protected font when
  it was built.

## S1  Scale run on a loaded machine (2026-12-10)
* `bench_scale` (2 dev fonts, 250-30,000 words, 10-5,000 copies) ran while the CPU was at 97-100% from
  other benchmarks and other projects, so CPU time of the process was added next to wall time.
* 1,000 words, `protect` CPU: unit 0.27-0.33 s, remap 1.86-2.09 s, fragment 1.30-2.08 s; WOFF2 encoding
  0.22-0.50 s more. Remap is slower than unit (it subsets and remaps the original font with its layout
  tables, unit builds one small glyph font); not profiled further. Only unit mode meets H11's < 1 s.
* WOFF2 5.3-17.8 KB at 1,000 words, 7.5-22.8 KB at 30,000 (glyph sets saturate). Trace: issuing ~0.06 s
  CPU per copy; `verify` ~20 ms CPU per registered copy (5,000 copies: 102 s CPU, 152 s wall, 0.46 GB peak).
  Measured separately (n = 3,484): deriving one copy's codeword costs 6.2 ms and the per-document biases
  7.8 ms, and `copy_bits` recomputes the biases for every copy - ~14 of the ~20 ms. Caching the biases is an
  easy optimisation; not made in this phase.

## R3  Final core benchmark (2026-12-10)
* `bench_core` re-run from scratch on commit 2518ab7 (clean tree; started 19:33, written 22:33, 51 fonts,
  0 errors). This is the run BENCHMARK-REPORT §2 uses; run 1 (R1) is superseded.
* Effect of fix B3 (gate line measurement), run 1 -> final run, FreeType default pass: B0 / B2 / remap
  24/26 -> 26/26 (dev) and 23/25 -> 25/25 (held-out) - the run-1 failures were the gate artefact; fragment
  15/26 and 18/25 in both runs; unit 26/26 and 21/25 (run 1 had crashed on 6 fonts, R1). Attack numbers are
  unchanged where both runs have data.
* Fragment-3 gate verdicts depend on the keyed cuts, not only on the font: this run (keys from the core seed)
  fails 18 of 51 fonts, the Adaptive run (other keys) failed 13; 9 fonts fail in both, 22 in either. Most
  failures are marginal blur (32.1-38.7 vs. 32.0). The fragment-2 fallback measured with the core seed
  (`core_fragment2.json`, the 6 fonts Adaptive sent to it) fails on 2 of them (gothic-a1 38.2, cochineal 39.0)
  that passed with Adaptive's keys.
* FreeType (the shipping gate) and Chromium disagree: unit-mode output passes FreeType but fails the Chromium
  default gate on 7 of 51 fonts (playwrite-au-sa, monaspace-radon, libra-serif-modern, hk-grotesk, cochineal,
  sligoil; monaspace-krypton held-out), up to blur 75; fragment on 9. Causes were not diagnosed (Monaspace is
  the contextual-alternates case of B2). Remap is pixel-identical in Chromium on all 51 fonts.

## A3  Adaptive gates a different build than it ships (2026-12-10) - defect, found at wrap-up; FIXED 2026-12-11 (REMEDIATION-LOG A3)
* `adaptive.choose` gates each candidate on `protect(..., key=derive(key, 'adaptive-gate', name))` but returns
  `protect(source, paragraphs, opts, key=key)`. Remap and unit builds draw the same outlines whatever the key
  (only the code assignment differs), but a fragment build draws its cuts from the key, and R3 shows the
  fragment verdict depends on the cuts. So for fragment strategies the returned document is not covered by
  the gate verdict reported in `plan.attempts`; it may fail the gate. Not measured how often.
* Scope: `adaptive.choose` and `bench_adaptive` (its 51/51 "passing strategy" result describes the gated
  builds). The CLI `protect` is not affected (it gates the document it writes); the core benchmark gates its
  own builds.
* Fix (not applied: found after the red-team checkpoint, and a fix would invalidate `adaptive_default.json`):
  gate the candidate built with `key` and return that build (identical when the sample is the whole text).
  Until then integrators must gate `plan.document` themselves (INTEGRATION.md).
* Fixed in the remediation branch (REMEDIATION-LOG A3): each candidate is built once with `key` and that
  build, its codes and its gate result are returned; `adaptive_default.json` is marked stale.
