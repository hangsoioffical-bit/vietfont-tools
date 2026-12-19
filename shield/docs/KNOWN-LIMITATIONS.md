# VFE Shield - known limitations and unverified claims (2026-12-11)

Read this before any claim is made in public. Numbers refer to BENCHMARK-REPORT.md, `shield/results/*.json`
and, for the red-team findings F-001..F-009, REMEDIATION-LOG.md. Production scope (S-01): `remap` (default)
and `unit`; fragment mode, decoy codes and homophones > 1 are experimental opt-ins with no production claim.

## 1. What Shield Core does NOT stop

* **Anyone who renders the page.** OCR reads Shield output as well as the plain text (Tesseract `vie` CER
  within a fraction of a percent of plain on every mode; BENCHMARK-REPORT §2, H5). A human can retype it.
  Outline jitter does raise OCR error (Tesseract `vie` CER 0.4% plain -> 6.5% at 0.032 em -> 44.8% at 0.128 em
  on dev fonts; held-out 11.1% -> 16.5% -> 52.6%), but every tested amplitude (0.004-0.128 em) fails the
  fidelity gate (median mean pixel difference 7-120 vs. the 4.0 limit), and those that raise CER by more than
  one point at DPR 1 (>= 0.016 em) fail it by 7x or more: no tested geometry raised OCR error within the
  gate. (At DPR 2 on held-out fonts Tesseract CER varies by up to 2.4 points for every marked scheme, the
  0.001 em Trace copy included, so differences of that size there are noise.) Content a human can read can
  be OCR-ed; no protection is absolute.
* **An attacker with the base font (L2_compose, F-001).** Rendering each display unit and matching it
  against the original font's glyphs recovers 97.1-99.2% of characters (mean per mode and split) for remap,
  unit AND fragment mode (51 fonts; core_bench.json). The red team's ~200-line script (read the cmap, cut the
  code stream at advancing glyphs - or group PDF glyphs by origin -, rasterise the pieces, nearest neighbour
  against the base font named in the font's own copyright notice) decoded remap, unit and fragment HTML and
  unit / fragment PDF output to 100% word accuracy in 8-30 s per page; no browser, no OCR, no learning.
  Fidelity is the reason: every unit is required to look like the original letter. Most fonts on the web are
  public (OFL). Not fixable within the fidelity rule (REMEDIATION-LOG F-001).
* **The base font is always identifiable** (REMEDIATION-LOG O-01, L-05). The served font must carry the
  original copyright notice and licence (OFL condition 2), and it also keeps the designer, manufacturer,
  version string, `OS/2.achVendID` and the copied vertical/OS/2 metrics (e.g. "Copyright 2011 The Roboto
  Project Authors", "Christian Robertson", "Version 3.015"); the family name is `ShieldDoc <id>` and PDFs say
  `Producer (VFE Shield)`. Unit advances (original advance + kerning) are a further fingerprint. Claims must
  assume the attacker has the base font; "without the base font" (L2_bank) describes only a naive attacker.
* **An attacker without the base font (L2_bank).** A bank of other fonts plus nearest-neighbour matching
  recovers 69.6-69.9% (dev) and 61.7-63.6% (held-out) on average, 21-98% per font - the same as against the
  plain-text and Sans-AI-class baselines (H4: no measurable difference, so no cost claim is made).
* **Frequency analysis (L2_freq), no rendering at all.** Outline-identity classes + a trigram model solve the
  substitution: 84.9-93.0% (dev) and 89.9-93.7% (held-out) of ~3,100 characters (3 fonts per split).
  Homophones do not change this (the solver works on outlines; S-remap with 2 codes per glyph and the 1:1
  shuffle baseline B2 give the same numbers). Since F-005 remap pages also serve punctuation in clear, which
  helps such a solver further (sentence structure); not re-measured.
* So Core is an **L0 defence with a narrow L1 component**: it stops text-layer extraction of letters and
  digits (DOM, copy-paste, pdftotext/PyMuPDF). Remap and unit mode do not stop per-glyph matching (L1, ~99%);
  the experimental fragment mode stops decoders that match each served glyph on its own (the published Sans
  AI decoder class) but **not composition** (it is worth exactly as much as unit and remap against the
  L2_compose attacker, and it leaks unit boundaries: zero-advance pieces followed by one advancing piece; in
  PDF, pieces drawn at the same origin). Per-document keys remove a universal decoder *table*, not a
  universal decoder *program*.
* Why this cannot be engineered away inside the fidelity rule: every protected unit (or word) must render
  like the original, so an attacker who renders the protected text with the served font (HarfBuzz +
  FreeType, as the browser does) and decodes the image against the base font recovers the text whatever the
  glyph decomposition, piece order, advance distribution or code space. Hiding unit boundaries would defeat
  only the segmentation shortcut, and on Chromium/Windows it fails fidelity because glyph origins are
  quantised (EXPERIMENT-LOG C3). Not built.
* **Punctuation is readable** (F-005). Remap serves punctuation, symbols and spaces as themselves (plus
  U+2060 WORD JOINER / U+200B ZERO WIDTH SPACE at measured boundaries) so that browsers break lines where the
  original breaks: copy-paste of a remap page yields private-use letters with real punctuation and spaces.
  Letters, combining marks and digits stay coded. The clear share depends on the text: 4.7% of non-space
  characters on prose, 18.5% on a number-heavy news paragraph (red team, R-005a); number and URL skeletons
  (`##/#/####`, `###-###-###`, `#####://...`) stay readable. The WJ/ZWSP marks also label the class of the next
  code (after `/ ! | }` a WJ means an ASCII letter or digit follows; after `-` a WJ means a digit, a ZWSP an
  ASCII letter after a space; after `‐ ‒ –` a ZWSP means a digit), which helps a frequency solver separate
  digits and ASCII letters from Vietnamese letters.

## 2. Core engineering limits

* Fidelity is verified with FreeType/HarfBuzz and with headless Chromium 153 on Windows (DirectWrite). Firefox,
  Safari, macOS/iOS/Android rasterisers, print drivers and PDF viewers other than MuPDF were NOT tested.
* **The gate.** `fidelity.release_check` gates the served WOFF2 and the served codes (REMEDIATION-LOG A3):
  FreeType at 14/18/32 px and, by default for every mode, Chromium: line breaking measured at 0/320/480/720 px
  (REMEDIATION-LOG R-001) and pixels at 720 and 320 px. Without Chromium the HTML check fails closed; the
  explicit FreeType-only opt-out uses a conservative UAX #14 model that misses multi-character contexts. The
  FreeType part splits reference and codes at the same spaces, so only the Chromium part sees real line
  breaking and Chromium's rasteriser. The check adds ~2.3 s per document (median, 51 fonts) to FreeType. Unit-mode output
  that passes FreeType failed the Chromium default gate on 7 of 51 fonts in the core run (blur up to 75;
  playwrite-au-sa, monaspace-radon, monaspace-krypton, libra-serif-modern, hk-grotesk, cochineal, sligoil;
  boxes and heights equal, pixel differences large on monospace and serif designs); fragment on 9. Not
  diagnosed further: unit pages must be released with the Chromium check (the CLI does this by default). Remap was pixel-identical in
  Chromium on 51/51 on the benchmark paragraph; after F-005 its layout matched the original in 36/36 builds
  (6 fonts x 6 break-heavy and control texts x 720/320 px).
* **Line breaking** (F-005, R-001). The WJ/ZWSP pair rule of remap was measured on Chromium 153/Windows only
  (3,440 boundaries); it misses multi-character numeric contexts (`(-5,2%)`, `=-5`, `€(5)`, `a--b`: 1,418 of
  124,848 probe strings differ), which the Chromium line-break check now refuses: finance-style text is not
  protected in HTML (51/51 fonts refused the punctuated benchmark text, always in its finance sentence; the PDF
  path is unaffected). Firefox and WebKit were not tested; a page that passes in Chromium may still reflow there. Unit and fragment
  mode code every character and therefore fail closed on any break-relevant character (`-`, `/`, `!`, `?`,
  dashes, brackets, ellipsis ...), on scripts with their own line-break rules (CJK, Thai, Lao, Khmer,
  Myanmar, Hebrew ...) and on combining marks after a served character: such texts are remap-only. Remap
  itself fails closed on those scripts. Fonts with contextual alternates across spaces (e.g. Monaspace
  texture healing) can still differ at line ends when lines break differently.
* Glyph modes drop TrueType hinting: compared with the hinted original they differ by the "renderer delta"
  (reported separately); the pass/fail gate compares with the unhinted original.
* Fragment mode (experimental, 3 pieces) fails the default profile on 18 of 51 fonts in the core run and on 13
  of 51 in the Adaptive run, and the verdict depends on the keyed cuts (O-09: 4/6, 1/6 and 3/6 keys pass on
  three fonts; 9 fonts fail in both runs, 22 in either). A fragment build must be gated as built.
* Fonts that kern the space with the next letter (playfair-display, my-soul among the 51): unit/fragment
  modes fold that kerning into the unit before the space, so a line that ends there is 30/50 font units
  wider or narrower than the original. The gate rejects it ("line advance differs") and Adaptive falls back
  to remap. A GPOS (space, unit) pair table would fix the advance but tell an attacker which units kern with
  a space; not built (EXPERIMENT-LOG B3).
* Text is NFC-normalised; characters missing from the font are an error by default (`missing='notdef'` draws
  a visible .notdef box). **`missing='keep'` puts those characters into the page as clear text**; they are
  counted in `stats['unprotected_chars']` and the CLI prints a warning (L-01). Colour fonts and CFF2 are
  rejected; variable fonts are instantiated at the default location (or a given one) with overlap removal,
  or rejected; only one instance per document.
* Kerning in glyph modes is folded into per-unit advances (exact for the planned text). GPOS mark
  positioning is baked into the unit outline.
* PDF: glyph modes only (no remap in PDF); Shield writes new PDFs from text; it does NOT protect existing
  PDFs. The PDF has no real text layer (or a decoy ToUnicode): search, copy and screen readers do not work.
  PDF glyph ids are numbered in order of first appearance and spaces are real spaces, so the PDF is a
  word-separated simple substitution. The embedded font can be extracted, so every L1/L2 attack above
  applies to PDFs too. The PDF check (`fidelity.pdf_check`) renders with MuPDF only (other viewers untested);
  unit PDFs passed it on 48 of 51 fonts (3 Playwrite script fonts fail). A remap document's PDF is unit-coded.
* The decoy code space (experimental) uses 168 Latin letters without decomposition, spilling to PUA for
  larger documents.
* Accessibility: `none` removes the content for assistive technology; `label` leaks the text to any crawler
  that reads ARIA; `deferred` needs a key provider; if the key ships in the page it is obfuscation only.
  `deferred` uses an HMAC-SHA-256 keystream + HMAC tag (encrypt-then-MAC with a PRF; no AES library was
  available offline); it has not been reviewed by a cryptographer and was not tested with a screen reader.
  Its ciphertext length reveals each paragraph's UTF-8 length (L-04; no padding). It needs a secure context
  (HTTPS or localhost).
* SEO / search / translation / reader modes break by design for protected blocks (partial protection is the
  mitigation). Serving different content to crawlers would be cloaking; Shield does not do that.
* **Partial protection of an existing page is experimental** (R-006; `html.rewrite`, CLI `--input
  page.html`, refused without the opt-in). Its page comparison (`rewrite_check`) renders the publisher's page and
  the rewritten page in Chromium at 1280 and 390 px only: publisher styles under media queries for other widths,
  state styles (`:hover`, `:focus`, `:target`, ...), print styles and anything a script or network resource
  changes are not compared, so such a page can pass and still differ (red-team R-006). The production path is
  whole-page / whole-block generation, where Shield writes the CSS.
* Protected spans pin glyph and line-break styles with `!important` (R-006). A host page can still override them
  with its own `!important` rule aimed at the spans (higher specificity), and it owns the block layout (width,
  font-size, line-height, text-align, white-space); the release check measures the block at Shield's widths, not
  inside the host page.
* Partial protection (`html.rewrite`) protects text nodes only: attribute text (`title`, `alt`, `aria-*`) and
  `<![CDATA[...]]>` sections inside a `data-shield` element stay readable; script/style contents are passed
  through unchanged; `rewrite` does not sanitise the publisher's own markup. Protected text is drawn with one
  face and no case mapping, tracking or hyphenation: elements styled bold/italic (other than the face given),
  uppercase, letter-spaced, `break-all`, `hyphens:auto` or with font-variant/feature settings are refused
  (R-002). The page comparison renders without scripts and network; it assumes the publisher's page uses the
  font Shield was given inside `data-shield` elements.
* **Hostile fonts and documents** (F-007, F-009). Intake limits: 30 MB, 65,000 glyphs, 6,000 glyphs for
  WOFF2 and variable fonts, declared metrics and used outlines within 16 em, composite depth 32 and expansion
  4,096 instances / 65,535 points per glyph (R-004); CFF glyphs at most 200,000 operands and operators
  through subroutines and accent components, subroutine nesting 32, stack 513, CFF2 fonts 30 M in total (R-007;
  computed without executing the charstrings). The CFF analysis reads every byte of the CFF table once in Python:
  median 0.09 s on a 3,000-font sample, 10-20 s for the largest subroutinized fonts (5.9-27 MB CFF tables), at
  intake, where no time budget applies. Variable CFF2 intake (instancing with overlap removal) took 10-36 s CPU.
  The budget is checked per paragraph and per glyph outline as well as between stages. Inside these
  limits a font can still cost tens of seconds (a 64,990-glyph TTF: intake 2.4 s, was 163 s; a 1,789-glyph
  variable font: 11 s). The guarantee is the time budget, which the caller must set:
  `ProtectOptions.max_seconds`, `release_check(max_seconds=)`, CLI `--max-seconds` (default 300 s; the
  watchdog exits 2 even inside a library call). Without a budget the library has no time limit.
  There is no memory budget: the same 64,990-glyph TTF peaks at 192 MB in remap mode and 575 MB in
  (experimental) fragment mode, 74 s (red-team retest a07/a10, 2026-12-11). One paragraph is shaped in one
  HarfBuzz buffer: 500,000 characters took 22-23 s, a single 1,000,000-character paragraph ran out of memory
  (red-team R-008b; before any cap a 4.53 M-character paragraph took 67 s and 1.97 GB), so one paragraph is capped
  at 100,000 characters (`max_paragraph_chars`, R-008b) and the text at 1,000,000 (`max_chars`, CLI `--max-chars`);
  more than 30 combining marks on one base are refused; a MemoryError is reported as a refusal. The time budget
  is checked between stages, per shaped paragraph and per glyph outline, not inside every fontTools call.
  `--max-seconds` covers the release check too (Chromium start and renders): a budget without headroom for it
  refuses documents that would pass. A service that accepts untrusted fonts or documents must run Shield in a
  separate process killed by a wall-clock watchdog, with a memory cap (as the CLI's watchdog ends its own
  process); `max_seconds` alone does not bound a single long library call, intake or memory (R-008c).
* Unit mode on the red team's re-saved Roboto instance (static, overlapping contours kept from instancing)
  fails the FreeType gate (blur 44.3/255 at 14 px) and is refused; the numbers are identical at `c8168fe`,
  so this is not a remediation regression; the cause was not diagnosed. Remap passes on the same font.
* Timing: 1,000 words, unit 0.27-0.33 s CPU, remap 1.9-2.1 s (1.6-3.6 s in the O-10 profile run), fragment
  1.3-2.1 s, plus WOFF2 encoding 0.2-0.5 s; H11 (< 1 s) is met by unit mode only.

## 3. Trace limits

* **A positive result identifies a registered COPY, never a person.** Copies can be forwarded, lost or stolen.
* The false-accusation bound assumes the issuer master key is secret, the codeword of an innocent copy is
  independent of the evidence, and the registry the copy was issued from is the one verified against. A
  leaked master key lets anyone frame any copy. The issuer is trusted: a dishonest issuer can produce
  "evidence" against any recipient (no protection of recipients in v1).
* **"Never a wrong copy" holds only under these operational conditions** (red-team F-003, F-006, F-008, all
  fixed): codewords carry a random per-issuance nonce, so a registry restored from a backup or a second
  registry instance does not re-issue a codeword; document ids are 128 random bits; alpha is validated
  (1e-30 <= alpha <= 1e-3); the verifier loads the issuer key and refuses a key whose fingerprint the registry does
  not hold; one decision per evidence file. Copies issued before the nonce fix (legacy rows) keep their old
  codewords and the old risk.
* **Marks are removable by one recipient** (F-002, red team, unchanged scripts against this worktree):
  pairing the variant glyphs inside the copy's own font and rewriting the codes removed every mark in every
  copy tested - weight 5/5, yshift 3/3, xshift 3/3 (unit core), weight 3/3 (fragment core, red team's
  version); z ~30 before, <= 3.2 after, "insufficient evidence", in 1-2 s per copy (fragment 26-33 s with
  the low-memory variant), invisible (max pixel difference ~80/255 on a few hundred of ~70,000 ink pixels).
  The red team's attack leaves 0% of the copy's own evidence; the implementer's earlier attack (H6) left 40%,
  so H6 understated the risk. Replacing the font, retyping or OCR + re-typesetting removes every glyph mark.
  Absence of marks proves nothing. `verify` flags exact evidence whose marks look altered (diagnostic only).
* **PDF layout channel** (word-shift, 0.25 pt): the documented second layer, with its limit. After glyph
  cleaning alone the layout test still identifies the copy (3/3 in `probe_f002_pdf.py`; in the red team's
  pooled scoring at `c8168fe` the combined z was 3.8-6.0, not accused - fixed by per-channel tests); one PDF
  shows every shifted gap at exactly +-0.25 pt, so **cleaning the glyphs and re-typesetting the positions
  removes it too** (all "insufficient evidence"). It exists only in PDF output; in an image an attacker can
  re-space words.
* **Raster marks** were tested only with Chromium (Windows) screenshots and SIMULATED distortions (JPEG,
  rescale, crop, blur+noise, a simulated phone photo, a simulated print-scan). Red-team run (Roboto, copies
  0 and 1 x 13 captures): DPR 1 22/26 identified (misses only at x0.75 and x0.5 downscales, "insufficient
  evidence", never a wrong copy), DPR 2 26/26; 54 null images (30 in t09 x 30 registered copies, 24 in t04 x
  10 copies) gave 0 accusations, max z 2.8; screenshots of F-002-cleaned copies 4/4 insufficient. No
  physical print, scanner or camera was used. These numbers are for `weight` HTML copies, which the gate now
  refuses on most fonts; the default `yshift` PDF copies are weaker in raster (item "Default `yshift` marks").
* The raster decoder is reference-assisted (non-blind): it needs the registry entry of the document (text,
  font, layout parameters). Captures of a page laid out differently (other width, zoom with reflow, other
  font size, user stylesheet) are not decodable.
* Raster scale: when SIFT finds no consistent matches (repetitive text) the decoder assumes the capture spans
  the page width (EXPERIMENT-LOG T8); narrow rescaled crops of repetitive text can be undecodable; a
  horizontal band crop (~18% of the positions) was identified in 23 of 30 captures (never a wrong copy).
* Renderer mismatch costs evidence: pages of a browser print-to-PDF rendered by MuPDF and decoded against
  Chromium references had BER 6-29% (vs. ~1% for Chromium screenshots); still identified 6/6 at 96 and
  150 dpi. Other browsers' and OS rasterisers were not tested as capture sources.
* Weight variants change the rendering slightly: at the operating point (0.001 em) Trace copies FAIL the
  pre-registered Core default fidelity profile (0/6 fonts; median mean difference 6.9 / 5.3 for unit and
  7.4 / 4.8 for fragment mode, dev / held-out, vs. the 4.0 limit). Issued copies are therefore reported as
  "NOT GATED". No human study was run, so "invisible" is unverified. (Phase II measurement; since the
  follow-up round `issue` gates every copy and the default family is `yshift`, see the gate item below.)
* **Code types.** Tardos is the only accusation-grade code. Balanced uses the same Bernstein bound (sound:
  innocent codewords are independent of the evidence) but has no catch guarantee against coalitions (a
  3-copy XOR escapes as "insufficient evidence"). **Payload mode is identification-only** (F-004): `verify`
  lists the copy under `indicated`, never `accused`; the decision rests on a 32-bit keyed MAC, so a decoded
  payload that was never issued verifies with probability 2^-32 per decoded file; a coalition erases it.
  Payload documents registered before REMEDIATION-LOG C-01 (CRC-32) do not decode any more.
* **Collusion.** Simulation (H9, 1,000 users): one 450-word page (n = 1,600) catches >= 1 of 3 colluders in
  81-100% of trials only when the channel error is <= 5%, and 0-2% at 20%; 1,000 words (n = 3,500) catch
  >= 1 of 3 at 20% error (98%) and >= 1 of 4 at <= 5% (100%). Red-team measurement (Roboto, Tardos, unit
  core, 1,877 positions, 7 strategies x 15 trials): 2 and 3 colluders always caught (15/15), 5 colluders
  1-9 of 15 depending on the strategy, 8 colluders 0 of 15; no innocent accused in any trial. Retest on
  the remediated code (20 trials per strategy): 2 and 3 colluders 20/20, 5 colluders 0-15 of 20, 8 colluders
  0 of 20, no innocent accused. Larger coalitions are not caught.
* Every accusation threshold is per decision. Running `verify` on many crops, decoders or alphas and keeping
  the best result multiplies the false-accusation probability: divide alpha by the number of attempts. This
  covers non-adaptive retries only; evidence adjusted between attempts using the results is not covered (next item).
* **`verify` is an oracle** (R-003): with candidate scores in the reports, 437 queries rebuilt an innocent
  copy's codeword and the innocent was "identified" (bound 2e-15). The default output now carries only the
  decision, the copy and the bound; a decision-only oracle still leaks one bit per query. Verification is an
  operator-side tool and must never be offered to evidence submitters; evidence fabricated by someone with
  oracle or registry access is outside the statistical bound. No rate limiting or alpha spending is built.
* **Trace copies and the gate.** `issue` checks every copy (with the original font): with the default profile,
  PDF copies with `weight` marks are refused on 47 of 51 fonts (mean difference 4.0-11.1 > 4.0), `yshift`
  copies (the default since REMEDIATION-LOG "Trace mark family") pass on 48 of 51. HTML copies are the
  exception: punctuated text 0/51 for both families (line breaking), plain prose `yshift` 9/51, `weight` 1/51
  (the rest fail the release check, almost all on pixels). A refused copy keeps its registry row, marked refused in a status column (its label is
  unchanged); refused copies are never accusation candidates (R-008a).
* **Default `yshift` marks are weaker in raster evidence** (PDF page images, simulated, 6 fonts): DPR 1
  17/30 identified (PNG and JPEG 75 6/6, JPEG 50 5/6, x0.8 resize 0/6, phone photo 0/6), DPR 2 24/30 (phone
  0/6), print-scan 12/12; `weight` copies 72/72 under the same conditions, but they do not pass the gate.
  Every miss was "insufficient evidence", never a wrong copy; vector identification (60/60), nulls (0 of 36)
  and 2-3-copy collusion (192/192 caught, 0 innocents) were the same for both families. A downscaled or
  photographed capture of a default copy should be expected to give "insufficient evidence".
* Manifests are signed but strippable and copyable; they are hints, never evidence of record. A manifest
  that names another copy, an unknown copy or another document than the marks is flagged; the marks decide.
* **Registry.** Copy records (copy index -> label) are not signed in v1: whoever can write the registry file
  can relabel copies. It stores each document's unit plan and protected font, i.e. its readable text: a
  stolen registry discloses the documents (not the codewords). A copy whose registry record is lost (restore
  of an older backup) can no longer be identified - never misidentified: back up after every issuing batch.
  Registries cannot be merged; run one writer per document.
* `license_core` Ed25519 is pure Python and not constant-time; fine for offline signing, not for a signing
  service exposed to timing measurements.

## 4. Things this phase did not do (stated, not hidden)

* No human readability / visibility study (kit described in BENCHMARK-REPORT; status "not run").
* No physical print-scan or camera test; no real Sans AI output (B1 is a reimplementation from public
  audits; every "Sans AI" comparison in these documents is a comparison with that reimplementation).
* Adaptive is a gate-driven fallback router; it does not tune parameters per font from the font profile.
* Blind Trace decoding (without the registry model) was not built.
* Shield Vision did not find a geometry that raises OCR error at an acceptable visual cost (experimental).
* Scalability beyond book length (30,000 words) and beyond 5,000 registered copies was not measured.
* Hostile input: the red team ran 59 hostile fonts (`a07`) and hostile evidence files (`a09`); before that
  only light fuzzing (60 byte mutations, 120 random texts). No coverage-guided fuzzing.
* Only one machine (Windows 11, Chromium 153) and one shared, heavily loaded host; wall-clock timings are
  under load.
* Trace output is not bit-reproducible: document ids and per-copy nonces are random by design (F-003/F-006).
* Baseline B3 "visible overlay ID" was not built (only metadata-only and word-shift-only Trace baselines).
* Homophones (experimental) were not ablated against a dedicated code-only attacker beyond L2_freq. Shield
  does not use bidi overrides or zero-width characters for obfuscation (only WJ/ZWSP as line-break controls,
  F-005); they exist only in the B1 baseline, where every attack strips or resolves them.
