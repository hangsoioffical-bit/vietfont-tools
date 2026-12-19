# VFE Shield - integration contract (engine side, 2026-12-11)

Scope: how another part of VFE (server, desktop app, batch job) calls Shield. No UI, payment or marketing.
Everything runs locally; nothing is uploaded. Python 3.12, dependencies in `shield/requirements.txt`.
Changes since 2026-12-10 (red-team remediation): production default `remap`; fragment mode, decoy codes and
homophones > 1 are experimental opt-ins; one release check gates exactly the bytes and codes that are
shipped; Trace identifiers are random; payload mode is identification-only (REMEDIATION-LOG S-01, A3,
F-003..F-009). Follow-up round (REMEDIATION-LOG section 4): every HTML release check runs Chromium (line
breaking measured, pixels) and fails closed without it; PDF output has its own check; Trace `issue` checks every
copy; partial protection is compared as a real page and refuses styles it cannot reproduce; the default
verification output is coarse; composite glyphs are bounded by their expanded size. Final round (REMEDIATION-LOG
section 5, R-006..R-008): partial protection of an existing page is experimental; protected spans pin their glyph
and line-break styles; CFF charstrings are bounded by their expanded size; one paragraph is capped at 100,000
characters; a refused Trace copy is a registry status, not a label.

## 1. Python API

```python
from shield.core.intake import load_font                 # untrusted bytes -> FontSource (fail closed)
from shield.core.protect import ProtectOptions, protect  # -> ProtectedDocument
from shield.core import html, pdf, fidelity
from shield import adaptive, errors

src = load_font(font_bytes, licence_ack=False, variable='default')   # InputRejected / LicenceRefused / ...
doc = protect(src, paragraphs, ProtectOptions(max_seconds=60))       # mode='remap' (default) or 'unit'
codes = doc.encode()                                                 # one code string per paragraph
gate = fidelity.release_check(doc, codes, fmt='woff2', profile='default', max_seconds=120)
# default: FreeType + Chromium line breaking (0/320/480/720 px) + Chromium pixels (720/320 px); FidelityFailure if
# Chromium cannot run. chromium_widths=() is the explicit FT-only opt-out (gate.stats['release_gate'] says so).
if not gate.passed: raise errors.FidelityFailure('...', failures=gate.failures)          # FAIL CLOSED
page = html.page(doc, codes, a11y='none')     # embeds doc.font_bytes('woff2'): the bytes the gate checked
# EXPERIMENTAL (R-006): partial protection of an existing page (elements with the data-shield attribute).
# rewrite() raises ExperimentalFeature without experimental=True / ProtectOptions(experimental=True) /
# SHIELD_EXPERIMENTAL=1. The production HTML path is html.page (a whole page or block whose CSS Shield writes).
tokens, texts = html.collect_protected_text(existing_html)
doc = protect(src, texts); codes = doc.encode(); out = html.rewrite(tokens, codes, doc, experimental=True)
page_gate = fidelity.rewrite_check(doc, existing_html, out)   # the real page vs the rewritten page in Chromium,
                                         # 1280 and 390 px only; UnsupportedStyle names a style it cannot reproduce
udoc = protect(src, paragraphs, ProtectOptions(mode='unit'))   # PDF: glyph modes (remap documents use a unit build)
pdf_res = pdf.write_pdf(udoc)
pgate = fidelity.pdf_check(udoc, pdf_res, reference=strip_hinting(src.data))   # MuPDF + text layer; ship if passed

plan = adaptive.choose(src, paragraphs, chromium_widths=fidelity.RELEASE_WIDTHS)   # remap -> unit, fail closed
doc, codes, gate = plan.document, plan.codes, plan.gate   # exactly the build and codes that passed
```

`release_check` gates the served WOFF2 (decompressed as a browser would) with the codes of that copy: the
FreeType comparison at 14/18/32 px, the line starts of every paragraph in headless Chromium at 0/320/480/720 px
against the original page (0 px = every break opportunity; REMEDIATION-LOG F-005, R-001) and Chromium pixels
at `chromium_widths` (default 720/320 px: page height, every paragraph box, pixels). It records `font_sha256`,
`codes_sha256` and `release_gate`. Gate the codes you publish: another `encode()` call is another copy. Without
Chromium the check raises FidelityFailure; `chromium_widths=()` (CLI `--release-gate ft`) is the explicit
opt-out: FreeType plus a static UAX #14 model, which misses contexts Chromium breaks differently (R-001) and
Chromium's rasteriser (unit mode passed FreeType but failed Chromium on 7 of 51 fonts).

Experimental mechanisms (`mode='fragment'`, `codes='decoy'`, `homophones > 1`, Adaptive's fragment
candidates) raise `buildmode.ExperimentalFeature` unless `ProtectOptions(experimental=True)`,
`SHIELD_EXPERIMENTAL=1` or CLI `--experimental`. They have no measured benefit against the font-analysis
attack (F-001) or frequency analysis; they exist for research.

Trace:

```python
from shield.trace.registry import IssuerKey, Registry
from shield.trace import tracer, raster, layout
key = IssuerKey.load_or_create(path_outside_repo)        # setup / registration only
reg = Registry('issuer-registry.sqlite')                 # issuer-controlled; pseudonymous labels only
td = tracer.register_document(reg, key, src, paragraphs, tracer.TraceParams(core_mode='unit', amplitude_em=0.001))
c = tracer.issue_copy(reg, key, td, label='recipient-0042', source=src)      # checked HTML copy or FidelityFailure
c = tracer.issue_copy_pdf(reg, key, td, label='recipient-0042', source=src)  # checked PDF copy; layout if layout_pt > 0
llr, info = tracer.extract_vector(suspect_html, td)                # or extract_vector_pdf(pdf_bytes, td)
llr, info = raster.extract_raster(screenshot, td, browser)         # Chromium screenshot of an HTML copy
llr, info = raster.extract_raster_pdf([page_img], td)              # scan/photo/screenshot of PDF pages
key = IssuerKey.load(path)                                         # verification: never creates a key
rep = tracer.verify(reg, key, td, llr, layout_llr=None, alpha=1e-6) # 1e-30 <= alpha <= 1e-3, else InvalidParameter
print(tracer.report_text(rep))       # coarse: decision, copy, bound; tracer.summary(rep) as JSON
# report_text(rep, detail=True): scores, thresholds, candidates - SENSITIVE, operator only (REMEDIATION-LOG R-003)
```

With `source=` (the original FontSource; its SHA-256 must match the registration) every copy is checked
before it is returned: HTML copies by the release check (Chromium line breaking of the document first, so a
document that fails never registers an HTML copy), PDF copies by `fidelity.pdf_check`; a failing copy raises
FidelityFailure and its registry row is marked refused (`Registry.copy_status`: a status column, the label is
unchanged; refused rows are never accusation candidates, R-008a). Without `source=` the copy is NOT GATED (lab use
only).

**Production outputs** (what may be shipped):
* Core HTML page (`page`): remap (default) or unit, when the release check with Chromium passes. Text whose line
  breaking Chromium handles differently (e.g. negative numbers in brackets) is refused, not reflowed.
* Core PDF: unit-coded, when `pdf_check` passes (also for remap documents).
* The production HTML path is whole-page / whole-block generation (`html.page`): Shield writes the CSS of the
  protected elements. A block embedded in a host page keeps its glyph and line-break styles: the protected spans
  pin them with `!important` (font-weight / style / stretch / synthesis, font-variant, font-feature-settings,
  font-variation-settings, font-size-adjust, text-transform, letter-spacing, word-break, overflow-wrap,
  line-break, hyphens, text-rendering; kerning, ligatures and optical sizing off), so inherited host CSS and host
  selectors cannot change them (R-006: computed styles and pixels identical under hostile host CSS, remap and
  unit). Not covered: a host `!important` rule aimed at the spans (wins by specificity), and the block layout the
  host owns (width, font-size, line-height, text-align, white-space). The release check measures the block at
  Shield's own widths, not inside the host page.
* Partial protection of an existing page (`html.rewrite`, CLI `--input page.html`) is EXPERIMENTAL (R-006):
  refused with `experimental_feature` unless opted in (`experimental=True`, `SHIELD_EXPERIMENTAL=1`,
  `--experimental`). For opt-in users `rewrite_check` compares the publisher's page and the rewritten page in
  Chromium at 1280 and 390 px only: styles at other widths (media queries), state styles (`:hover`, `:focus`,
  ...), print styles, scripts and network resources are not compared, and the host CSS space is not bounded.
  Elements styled bold/italic (one face), uppercase/tracked, hyphenated or `break-all` are refused.
* Trace: PDF copies when their check passes (measured: the default `yshift` marks pass on 48/51 fonts; `weight`
  marks, still selectable, on 4/51 - their copies are refused under the default profile); HTML copies only where
  the release check passes (51 fonts: punctuated text 0/51, plain prose 9/51 with `yshift`). `yshift` evidence
  from downscaled or photographed page images is often "insufficient evidence" (KNOWN-LIMITATIONS §3).

## 2. Contract

| Item | Contract |
|---|---|
| Fonts | TTF/OTF (glyf or CFF), WOFF/WOFF2 containers; <= 30 MB, <= 65,000 glyphs; WOFF2 and variable fonts <= 6,000 glyphs (their intake runs per glyph in Python; convert larger fonts to static TTF/OTF). Composite glyphs may expand to at most 4,096 component instances and 65,535 points (R-004). CFF glyphs may execute at most 200,000 operands and operators through subroutines and accent components (nesting 32, stack 513), CFF2 fonts at most 30,000,000 in total (converted whole at intake); computed without executing the charstrings, median 0.09 s, up to 20 s for the largest subroutinized fonts measured (27 MB, 7,273 glyphs), at intake, not under `max_seconds` (R-007). Declared metrics (bounding box, ascender/descender, advances) and the outlines of the glyphs a document uses must fit 16 em (`InputRejected` / `UnsupportedFont` "implausible metrics"). Variable fonts instantiated (default location or `variable={'wght': 700}`) or rejected (`variable='reject'`). Colour fonts and CFF2 rejected. |
| Licence | `OS/2.fsType` restricted -> `LicenceRefused`; non-OFL fonts need `licence_ack=True` (the caller asserts the right to modify/embed); OFL Reserved Font Names -> renamed output. The served font keeps the base font's copyright, designer, vendor and version strings (OFL condition 2): **the base font is always identifiable**. |
| Text | Python `str`, any normalisation (NFC applied). Max 1,000,000 characters by default (`ProtectOptions.max_chars`, CLI `--max-chars`; there is no memory budget) and 100,000 per paragraph (`ProtectOptions.max_paragraph_chars`; one paragraph is shaped in one HarfBuzz buffer: 500,000 characters took 22-23 s, 1,000,000 ran out of memory, R-008b); at most 30 combining marks on one base. One list item per paragraph; the CLI splits text files at blank lines (one or more); a single line break inside a paragraph is a space; whitespace runs collapse as in CSS `white-space: normal`. Missing glyphs -> `MissingGlyphs` (default), visible `.notdef` (`missing='notdef'`), or `missing='keep'`: **the character goes into the page as clear text**; `doc.stats['unprotected_chars']` counts it and the CLI warns. |
| Time | Library: `ProtectOptions.max_seconds` and `release_check(max_seconds=)` raise `LimitExceeded` (checked between stages and per gated line). CLI: `--max-seconds` (default 300 s, 0 = none) covers the whole command with a watchdog that exits 2 even inside a long library call. `--max-seconds` covers `protect` AND the release check, which starts Chromium and renders every paragraph at 4 widths plus 2 pixel widths (a 450-word Trace copy: 6-7 s; long documents: tens of seconds): leave that headroom, or documents that would pass are refused. `max_seconds` is checked between stages, per paragraph and per glyph outline, not inside one fontTools, HarfBuzz or Chromium call; `load_font` has no budget; there is no memory budget. **Services that accept untrusted fonts or documents must run intake, `protect` and the gate in a separate process that a wall-clock watchdog kills and whose memory is capped** (the CLI's watchdog ends its own process), not rely on `max_seconds` alone (R-008c). |
| Output (HTML) | Self-contained page or rewritten fragment; one WOFF2 per document (data: URL by default); protected spans carry a CSS class that pins glyph and line-break styles with `!important` (R-006; unit spans also turn kerning and ligatures off). Remap serves letters, marks and digits as private-use codes and **punctuation, symbols and spaces as themselves** (plus U+2060 / U+200B where Chromium's pair rules require them, F-005): punctuation is readable in the DOM. |
| Output (PDF) | Type0/Identity-H, embedded subset; glyph modes only (remap documents: unit build); no ToUnicode by default (`tounicode='decoy'` for plausible gibberish). `write_pdf` does not check (`PdfResult.gate` = "NOT GATED"); `fidelity.pdf_check` does: MuPDF 96/144/192 dpi against the original font laid out by the same writer, plus the text layer. Other PDF viewers were not tested. |
| Determinism | Output is a pure function of (font, text, options, key); font bytes carry no build time (`head.modified` is not updated on save), so identical inputs give identical bytes. `protect(..., key=None)` draws a fresh key per document. Trace document ids and per-copy nonces are random (OS randomness), so Trace output is not reproducible, by design. |
| Errors | Error conditions Shield detects raise `shield.errors.ShieldError` subclasses with a stable `code` and `to_dict()` (fuzzed intake raised only ShieldErrors). An unexpected exception is a defect: the CLI reports it as `internal_error` (exit 1; traceback with `SHIELD_DEBUG=1`); library callers see the raw exception. |
| Fidelity | `protect` does not run the gate; the caller MUST run `release_check` on what it ships (the CLI `protect`, `adaptive.choose` and Trace `issue` with `source=` do), `rewrite_check` on a rewritten page and `pdf_check` on a PDF. The HTML release check needs Chromium and fails closed without it; `chromium_widths=()` is an explicit FreeType-only opt-out that must be recorded. Gate failure = do not publish. Unit mode fails closed on text with break-relevant punctuation (`-`, `/`, `!`, `?`, dashes, brackets ...), on scripts with their own line-break rules (CJK, Thai, Hebrew ...) and on fonts that kern the space with the next letter; `adaptive.choose` then falls back to remap. A gate pass covers the tested renderers only (FreeType; Chromium 153 on Windows when requested). |
| Accessibility | `a11y='none'` hides protected text from assistive technology; `'label'` gives it back via ARIA (and to ARIA-reading crawlers; control characters are removed); `'deferred'` needs a publisher key provider `window.shieldKeyProvider(ref)` and a secure context (HTTPS or localhost: WebCrypto is unavailable on plain http); its ciphertext length reveals each paragraph's UTF-8 length. The choice is the publisher's and must be shown to them. |
| Trace evidence | **`verify` is an operator-side tool: never expose it, or its reports, to untrusted callers** (repeated queries steer fabricated evidence towards any copy, R-003). Evidence fabricated by someone with oracle or registry access is outside the statistical bound. Show others only `tracer.summary(rep)` / the default report; `detail=True` / `--detail` is sensitive. `verify` returns a decision and bounds; integrators must show the caveats (`rep['caveats']`) with any result and must not present a copy identification as identification of a person. Only Tardos (and balanced, without a coalition guarantee) accuse; payload mode only *indicates* a copy, with a forgery probability of 2^-32 per decoded file. One decision per evidence file: re-running with other crops / decoders / alphas and keeping the best multiplies the false-accusation probability (divide alpha by the number of attempts; this does not cover evidence adjusted between attempts using earlier results, R-003). A manifest that names another copy or another document than the marks is flagged (`agrees_with_marks = False`, `other_document = True`); the marks decide. |
| Registry | SQLite file controlled by the issuer; created only by `register` (read paths: `Registry(path, create=False)`, a missing file is refused); binds each issuer id to its public-key fingerprint (another key -> `KeyMismatch`, exit 2). Copy records (copy index -> label, refusal status) are not signed in v1: protect the file against writes by others. A refused copy is a status column, not part of the label; labels beginning `[REFUSED` are refused (R-008a). It stores each document's unit plan and font, i.e. its text. **Back it up after every issuing batch**: a copy whose record is lost can no longer be identified (never misidentified, F-003). One writer per document; registries cannot be merged. Labels should be pseudonymous; the mapping to people lives outside Shield. |
| Keys | Issuer master key: outside the repo and outside web roots; losing it makes all registered copies unverifiable; leaking it allows framing. |
| Build mode | `SHIELD_BUILD_MODE=standard|no-variants|strict` (see ARCHITECTURE §3). `no-variants`: homophones = 1, no glyph variants, Trace = PDF layout channel + manifest. |

## 3. CLI (same contract)

```
python -m shield [--build-mode M] [--experimental] protect --font F --input doc.txt|doc.html [--out page.html]
        [--mode remap|unit|fragment] [--pdf out.pdf] [--a11y none|label|deferred --a11y-key-file K]
        [--missing error|notdef|keep] [--codes pua|spua|decoy] [--homophones N] [--gate default|strict]
        [--release-gate auto|ft|chromium] [--no-gate] [--max-seconds 300] [--licence-ack]
python -m shield register --registry R --key K --font F --input doc.txt [--core unit|fragment]
        [--code tardos|balanced|payload] [--amplitude 0.001] [--family yshift|weight|xshift|none] [--layout-pt 0.25]
python -m shield issue  --registry R --key K --doc DOC --label L --out copy.html|copy.pdf --font F
        [--gate default|strict] [--release-gate auto|ft|chromium] [--no-gate]
python -m shield detect --registry R --key K --doc DOC --input suspect.(html|pdf|png|jpg)
        [--kind html|pdf|screenshot|scan] [--page N] --out evidence.json [--verify] [--report r.txt] [--detail]
python -m shield verify --registry R --key K --evidence evidence.json [--alpha 1e-6] [--report r.txt] [--detail]
python -m shield bench core [--limit N] | bench trace raster|print|vector|tardos|interaction [--fonts K]
```
Exit codes: 0 ok, 2 refused (input, licence, limits, time budget, invalid parameter, wrong or missing key,
malformed evidence, unsupported style, experimental feature without the opt-in: exit 1 with code
`experimental_feature`), 3 fidelity gate failed (or Chromium unavailable for an HTML release
check), 1 other error. `protect` prints each artifact's gate (`artifacts[]` in the JSON: kind, path, written,
gate with `release_gate`, `page_comparison` for HTML input); `--out` or `--pdf` (or both) is required.
`--input page.html` is partial protection: experimental, needs `--experimental` (R-006).
`issue` checks the copy against `--font` (required unless `--no-gate`, which prints "NOT GATED"). `--detail`
adds scores and diagnostics to verification reports: operator only.

## 4. Operational numbers (see BENCHMARK-REPORT for the measured values and conditions)

Measured on one shared, heavily loaded Windows machine (CPU time of the process; wall clock was 1.3-2x higher):
* 1,000-word article, `protect`: unit 0.27-0.33 s, remap 1.9-2.1 s, fragment 1.3-2.1 s; WOFF2 encoding adds
  0.2-0.5 s. Only unit mode meets the < 1 s target. 30,000 words: 2.7-5.4 s; time grows about linearly.
  Remap after the font-serialisation fix (REMEDIATION-LOG O-10; 2 fonts, 1,000 words, profiler on, WOFF2
  included): 1.6-3.6 s CPU, against 4.4-4.7 s before in the same profile.
* WOFF2: 1,000 words 5-18 KB (unit smallest, fragment largest); 30,000 words 7-23 KB (the glyph set saturates).
* Trace: issuing a copy ~0.06 s CPU (HTML, unit mode, 1,000 words); `verify` costs ~20 ms CPU per registered
  copy (1,000 copies 22 s, 5,000 copies 102 s; 0.46 GB peak memory); raster decode median 10 s wall per
  screenshot (max 28 s; 16-95 s on the loaded host in REMEDIATION-LOG 0.2); vector decode < 1 s for an
  article and a few seconds at book length (the alignment used to be quadratic: 14,000 positions took 17 s
  before REMEDIATION-LOG C-03).
* CLI `issue` costs ~1-1.7 s per copy (registry load and WOFF2 compression per process); issue many copies
  in-process with `tracer.issue_copy`, which caches the WOFF2.

## 5. What integrators must not claim

"Uncopyable", "AI-proof", "OCR-proof", "invisible watermark", "identifies the leaker", "stops scrapers that
analyse the font", "raises the cost for adaptive scrapers" (F-001: a ~200-line font-file script decodes every
mode to 100% of words in seconds), "tamper-proof marks" (F-002: one recipient removes all glyph marks of their
own copy in seconds), "a passed gate means the page looks identical everywhere" (only FreeType and Chromium
153 on Windows were tested). Allowed, with the numbers: "stops text-layer extraction (DOM, copy-paste, PDF
text tools) of letters and digits; punctuation stays readable"; "an issued copy can be identified from the
file or from screenshots of it, with a stated false-identification bound, unless the leaker removes the
marks (KNOWN-LIMITATIONS)". Fragment mode is experimental: no production claim is made for it. Do not offer
verification as a service to evidence submitters, and do not present its bound as covering evidence that was
built with access to verification reports or the registry (R-003).
