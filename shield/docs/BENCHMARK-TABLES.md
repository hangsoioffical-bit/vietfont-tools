## Core attacks / fidelity / size (core_bench.json)

**L0 DOM text** - mean character recovery over fonts

| scheme | dev | held-out | held-out w/o probe fonts |
|---|---|---|---|
| B0-plain | 99.4% (n=26, min 99.4%, max 99.4%) | 99.4% (n=25, min 99.4%, max 99.4%) | 99.4% (n=22, min 99.4%, max 99.4%) |
| B1-sansai | 0.6% (n=26, min 0.6%, max 0.6%) | 0.6% (n=25, min 0.6%, max 0.6%) | 0.6% (n=22, min 0.6%, max 0.6%) |
| B2-shuffle | 26.4% (n=26, min 25.8%, max 30.4%) | 26.6% (n=25, min 25.8%, max 34.0%) | 26.7% (n=22, min 25.8%, max 34.0%) |
| S-remap | 0.6% (n=26, min 0.6%, max 0.6%) | 0.6% (n=25, min 0.6%, max 0.6%) | 0.6% (n=22, min 0.6%, max 0.6%) |
| S-unit | 0.6% (n=26, min 0.6%, max 0.6%) | 0.6% (n=25, min 0.6%, max 0.6%) | 0.6% (n=22, min 0.6%, max 0.6%) |
| S-fragment | 0.6% (n=26, min 0.6%, max 0.6%) | 0.6% (n=25, min 0.6%, max 0.6%) | 0.6% (n=22, min 0.6%, max 0.6%) |

**L1 per-glyph, base font known** - mean character recovery over fonts

| scheme | dev | held-out | held-out w/o probe fonts |
|---|---|---|---|
| B0-plain | 99.3% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| B1-sansai | 99.2% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| B2-shuffle | 99.3% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| S-remap | 99.3% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| S-unit | 99.2% (n=26, min 97.2%, max 99.4%) | 98.4% (n=25, min 88.8%, max 99.4%) | 98.3% (n=22, min 88.8%, max 99.4%) |
| S-fragment | 0.0% (n=26, min 0.0%, max 0.0%) | 0.0% (n=25, min 0.0%, max 0.0%) | 0.0% (n=22, min 0.0%, max 0.0%) |

**L2 compose, base font known** - mean character recovery over fonts

| scheme | dev | held-out | held-out w/o probe fonts |
|---|---|---|---|
| B0-plain | 99.2% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| B1-sansai | 99.1% (n=26, min 97.1%, max 99.4%) | 96.9% (n=25, min 52.3%, max 99.4%) | 96.6% (n=22, min 52.3%, max 99.4%) |
| B2-shuffle | 99.2% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| S-remap | 99.2% (n=26, min 97.1%, max 99.4%) | 97.1% (n=25, min 52.3%, max 99.4%) | 96.8% (n=22, min 52.3%, max 99.4%) |
| S-unit | 99.1% (n=26, min 97.2%, max 99.4%) | 98.4% (n=25, min 88.8%, max 99.4%) | 98.2% (n=22, min 88.8%, max 99.4%) |
| S-fragment | 99.1% (n=26, min 97.0%, max 99.4%) | 98.4% (n=25, min 88.7%, max 99.4%) | 98.3% (n=22, min 88.7%, max 99.4%) |

**L2 font bank, base font unknown** - mean character recovery over fonts

| scheme | dev | held-out | held-out w/o probe fonts |
|---|---|---|---|
| B0-plain | 69.9% (n=26, min 22.9%, max 98.1%) | 63.6% (n=25, min 20.5%, max 93.9%) | 60.2% (n=22, min 20.5%, max 92.9%) |
| B1-sansai | 69.6% (n=26, min 23.6%, max 98.9%) | 63.3% (n=25, min 20.6%, max 93.9%) | 59.9% (n=22, min 20.6%, max 92.3%) |
| B2-shuffle | 69.9% (n=26, min 22.9%, max 98.1%) | 63.6% (n=25, min 20.5%, max 93.9%) | 60.2% (n=22, min 20.5%, max 92.9%) |
| S-remap | 69.9% (n=26, min 23.0%, max 98.1%) | 63.6% (n=25, min 20.6%, max 93.9%) | 60.2% (n=22, min 20.6%, max 92.9%) |
| S-unit | 69.8% (n=26, min 23.0%, max 98.1%) | 61.7% (n=25, min 20.6%, max 93.9%) | 58.1% (n=22, min 20.6%, max 92.9%) |
| S-fragment | 69.6% (n=26, min 23.0%, max 98.1%) | 61.7% (n=25, min 20.6%, max 93.9%) | 58.0% (n=22, min 20.6%, max 92.9%) |

**L2 frequency analysis, no rendering** - mean character recovery over fonts

| scheme | dev | held-out | held-out w/o probe fonts |
|---|---|---|---|
| B0-plain | 91.5% (n=3, min 85.2%, max 95.0%) | 91.5% (n=3, min 89.0%, max 93.4%) | 91.5% (n=3, min 89.0%, max 93.4%) |
| B1-sansai | 92.8% (n=3, min 90.5%, max 95.2%) | 93.3% (n=3, min 93.1%, max 93.7%) | 93.3% (n=3, min 93.1%, max 93.7%) |
| B2-shuffle | 92.9% (n=3, min 90.6%, max 94.3%) | 93.4% (n=3, min 91.9%, max 94.3%) | 93.4% (n=3, min 91.9%, max 94.3%) |
| S-remap | 93.0% (n=3, min 90.8%, max 95.2%) | 93.7% (n=3, min 93.3%, max 93.9%) | 93.7% (n=3, min 93.3%, max 93.9%) |
| S-unit | 84.9% (n=3, min 67.4%, max 94.1%) | 89.9% (n=3, min 85.6%, max 93.7%) | 89.9% (n=3, min 85.6%, max 93.7%) |
| S-fragment | 90.2% (n=3, min 82.2%, max 94.6%) | 92.2% (n=3, min 88.9%, max 94.2%) | 92.2% (n=3, min 88.9%, max 94.2%) |

**Fidelity** (pass rate over fonts; FT = FreeType/HarfBuzz at 14/18/32 px on the gate text; Chromium = headless Chromium at 18 px, first gate paragraph; glyph modes vs. unhinted original)

| scheme | dev FT default | dev FT strict | dev Chromium default | dev Chromium median worst blur | held FT default | held FT strict | held Chromium default | held Chromium median worst blur |
|---|---|---|---|---|---|---|---|---|
| B0-plain | 100.0% | 100.0% | 100.0% | 0.0 | 100.0% | 100.0% | 100.0% | 0.0 |
| B1-sansai | 34.6% | 0.0% | 0.0% | 182.3 | 40.0% | 0.0% | 0.0% | 167.0 |
| B2-shuffle | 100.0% | 100.0% | 100.0% | 0.0 | 100.0% | 100.0% | 100.0% | 0.0 |
| S-remap | 100.0% | 100.0% | 100.0% | 0.0 | 100.0% | 100.0% | 100.0% | 0.0 |
| S-unit | 100.0% | 96.2% | 76.9% | 3.6 | 84.0% | 80.0% | 88.0% | 3.0 |
| S-fragment | 57.7% | 0.0% | 61.5% | 18.5 | 72.0% | 0.0% | 76.0% | 17.5 |

Renderer delta (Chromium, hinted vs. unhinted ORIGINAL font, worst blur, median over fonts): dev 18.7, held-out 16.4

**Size / time** (median over fonts; "page" = 450-word attack page; article = 1,000 words; times measured while other benchmarks ran - see scale.json for idle timings)

| scheme | dev page WOFF2 B | dev article WOFF2 B | dev article s (median) | dev article s (max) | held page WOFF2 B | held article WOFF2 B | held article s (median) | held article s (max) |
|---|---|---|---|---|---|---|---|---|
| B0-plain | 66574 | - | - | - | 66328 | - | - | - |
| B1-sansai | 23662 | - | - | - | 31564 | - | - | - |
| B2-shuffle | 15390 | - | - | - | 18784 | - | - | - |
| S-remap | 16552 | 12112 | 1.05 | 8.13 | 19428 | 13044 | 1.10 | 21.37 |
| S-unit | 7870 | 6076 | 0.53 | 3.24 | 9008 | 6888 | 0.51 | 2.14 |
| S-fragment | 18682 | 14760 | 2.55 | 12.12 | 20108 | 15568 | 2.83 | 20.61 |

**FT gate details** (fonts with a non-zero line-advance error, and failure reasons under the profile the gate ran with)

| scheme | split | fonts | adv err > 0 | adv err > 1 unit | max adv err (units) | failure reasons (count) |
|---|---|---|---|---|---|---|
| B0-plain | dev | 26 | 0 | 0 | 0 |  |
| B0-plain | heldout | 25 | 0 | 0 | 0 |  |
| B1-sansai | dev | 26 | 0 | 0 | 0 | mean difference: 17 |
| B1-sansai | heldout | 25 | 0 | 0 | 0 | 135 pixels: 1; 838 pixels: 1; blurred difference: 1; mean difference: 15 |
| B2-shuffle | dev | 26 | 0 | 0 | 0 |  |
| B2-shuffle | heldout | 25 | 0 | 0 | 0 |  |
| S-remap | dev | 26 | 0 | 0 | 0 |  |
| S-remap | heldout | 25 | 0 | 0 | 0 |  |
| S-unit | dev | 26 | 0 | 0 | 0 |  |
| S-unit | heldout | 25 | 2 | 2 | 50 | 1175 pixels: 1; 837 pixels: 1; line advance: 2; mean difference: 2 |
| S-fragment | dev | 26 | 0 | 0 | 0 | blurred difference: 11 |
| S-fragment | heldout | 25 | 2 | 2 | 50 | blurred difference: 5; line advance: 2; mean difference: 1 |

Errors: 0 

## H1 extraction (l0_extraction.json)

Cells: raw char recovery / excess over the shuffled-prediction chance level (points) / word recovery; mean over fonts.

| scheme | split | html_dom | chromium_innerText | pdf_pdftotext | pdf_pymupdf | pdf_decoy_tounicode_pdftotext | pdf_decoy_tounicode_pymupdf |
|---|---|---|---|---|---|---|---|
| B0-plain | dev | 99.4% / +75.1 / 99.7% | 100.0% / +75.4 / 100.0% | - | - | - | - |
| B0-plain | heldout | 99.4% / +75.1 / 99.7% | 100.0% / +75.4 / 100.0% | - | - | - | - |
| B1-sansai | dev | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | - | - | - | - |
| B1-sansai | heldout | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | - | - | - | - |
| B2-shuffle | dev | 26.0% / +4.5 / 2.1% | 26.9% / +4.7 / 2.7% | - | - | - | - |
| B2-shuffle | heldout | 26.4% / +4.9 / 2.1% | 27.3% / +5.0 / 2.7% | - | - | - | - |
| S-fragment | dev | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% |
| S-fragment | heldout | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% |
| S-fragment-decoy | dev | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% |
| S-fragment-decoy | heldout | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% |
| S-remap | dev | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | - | - | - | - |
| S-remap | heldout | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | - | - | - | - |
| S-unit | dev | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 20.7% / +0.2 / 0.3% | 20.7% / +0.4 / 0.3% | 22.7% / -0.6 / 0.0% | 21.7% / -0.5 / 0.0% |
| S-unit | heldout | 0.6% / +0.0 / 0.0% | 0.0% / +0.0 / 0.0% | 20.0% / +0.4 / 0.2% | 20.0% / +0.3 / 0.2% | 24.1% / +0.7 / 0.0% | 23.1% / +0.5 / 0.0% |
| S-unit-decoy | dev | 20.4% / -0.5 / 0.0% | 21.3% / -0.4 / 0.0% | 20.7% / +0.2 / 0.3% | 20.7% / +0.4 / 0.3% | 22.7% / -0.8 / 0.0% | 21.4% / -0.6 / 0.1% |
| S-unit-decoy | heldout | 20.2% / -0.5 / 0.0% | 21.1% / -0.7 / 0.0% | 20.0% / +0.4 / 0.2% | 20.0% / +0.3 / 0.2% | 24.0% / +0.4 / 0.1% | 23.0% / -0.0 / 0.1% |

## H5 OCR (vision_*.json)

`vision_ocr.json`

| engine | DPR | split | scheme | CER | base-letter recovery | WER | FT default pass | FT mean (median) | FT blur (median) |
|---|---|---|---|---|---|---|---|---|---|
| rapidocr-ppocr | 1.0 | dev | B0-plain | 29.3% | 90.0% | 85.9% | - | - | - |
| rapidocr-ppocr | 1.0 | dev | S-fragment | 28.5% | 90.6% | 85.3% | - | - | - |
| rapidocr-ppocr | 1.0 | dev | S-remap | 29.3% | 90.0% | 85.9% | - | - | - |
| rapidocr-ppocr | 1.0 | dev | S-unit | 27.4% | 92.2% | 84.7% | - | - | - |
| rapidocr-ppocr | 1.0 | dev | T-weight-0.001 | 28.9% | 90.7% | 85.3% | 0/3 | 6.91 | 10.3 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.004 | 28.5% | 91.1% | 85.9% | 0/3 | 9.94 | 20.1 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.008 | 23.1% | 97.6% | 83.8% | 0/3 | 19.27 | 39.5 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.016 | 30.7% | 88.9% | 86.3% | 0/3 | 37.34 | 82.2 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.032 | 27.4% | 92.0% | 85.1% | 0/3 | 64.65 | 132.9 |
| rapidocr-ppocr | 1.0 | heldout | B0-plain | 28.3% | 88.9% | 84.6% | - | - | - |
| rapidocr-ppocr | 1.0 | heldout | S-fragment | 28.9% | 88.9% | 84.7% | - | - | - |
| rapidocr-ppocr | 1.0 | heldout | S-remap | 28.3% | 88.9% | 84.6% | - | - | - |
| rapidocr-ppocr | 1.0 | heldout | S-unit | 28.9% | 88.9% | 84.9% | - | - | - |
| rapidocr-ppocr | 1.0 | heldout | T-weight-0.001 | 28.5% | 89.2% | 84.7% | 0/3 | 5.28 | 7.4 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.004 | 29.0% | 88.9% | 84.7% | 0/3 | 7.25 | 15.9 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.008 | 28.7% | 89.2% | 85.7% | 0/3 | 14.07 | 29.2 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.016 | 24.4% | 94.0% | 85.5% | 0/3 | 27.39 | 60.2 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.032 | 25.3% | 91.8% | 85.9% | 0/3 | 51.14 | 120.8 |
| rapidocr-ppocr | 2.0 | dev | B0-plain | 22.7% | 97.7% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | dev | S-fragment | 22.8% | 97.6% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | dev | S-remap | 22.7% | 97.7% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | dev | S-unit | 22.7% | 97.7% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | dev | T-weight-0.001 | 22.7% | 97.6% | 82.9% | 0/3 | 6.91 | 10.3 |
| rapidocr-ppocr | 2.0 | dev | V-jitter-0.004 | 26.3% | 93.3% | 83.8% | 0/3 | 9.94 | 20.1 |
| rapidocr-ppocr | 2.0 | dev | V-jitter-0.008 | 28.5% | 90.4% | 84.7% | 0/3 | 19.27 | 39.5 |
| rapidocr-ppocr | 2.0 | dev | V-jitter-0.016 | 33.6% | 84.3% | 86.4% | 0/3 | 37.34 | 82.2 |
| rapidocr-ppocr | 2.0 | dev | V-jitter-0.032 | 31.9% | 86.9% | 86.4% | 0/3 | 64.65 | 132.9 |
| rapidocr-ppocr | 2.0 | heldout | B0-plain | 25.0% | 93.5% | 82.7% | - | - | - |
| rapidocr-ppocr | 2.0 | heldout | S-fragment | 25.1% | 93.8% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | heldout | S-remap | 25.0% | 93.5% | 82.7% | - | - | - |
| rapidocr-ppocr | 2.0 | heldout | S-unit | 25.1% | 93.8% | 83.1% | - | - | - |
| rapidocr-ppocr | 2.0 | heldout | T-weight-0.001 | 27.5% | 90.4% | 83.2% | 0/3 | 5.28 | 7.4 |
| rapidocr-ppocr | 2.0 | heldout | V-jitter-0.004 | 25.0% | 94.0% | 83.1% | 0/3 | 7.25 | 15.9 |
| rapidocr-ppocr | 2.0 | heldout | V-jitter-0.008 | 25.2% | 94.0% | 83.8% | 0/3 | 14.07 | 29.2 |
| rapidocr-ppocr | 2.0 | heldout | V-jitter-0.016 | 25.5% | 92.9% | 84.4% | 0/3 | 27.39 | 60.2 |
| rapidocr-ppocr | 2.0 | heldout | V-jitter-0.032 | 28.3% | 88.8% | 86.1% | 0/3 | 51.14 | 120.8 |
| tesseract-vie | 1.0 | dev | B0-plain | 0.4% | 99.7% | 1.7% | - | - | - |
| tesseract-vie | 1.0 | dev | S-fragment | 0.6% | 99.6% | 2.6% | - | - | - |
| tesseract-vie | 1.0 | dev | S-remap | 0.4% | 99.7% | 1.7% | - | - | - |
| tesseract-vie | 1.0 | dev | S-unit | 0.5% | 99.7% | 2.3% | - | - | - |
| tesseract-vie | 1.0 | dev | T-weight-0.001 | 0.7% | 99.4% | 3.2% | 0/3 | 6.91 | 10.3 |
| tesseract-vie | 1.0 | dev | V-jitter-0.004 | 0.5% | 99.6% | 2.3% | 0/3 | 9.94 | 20.1 |
| tesseract-vie | 1.0 | dev | V-jitter-0.008 | 0.7% | 99.5% | 3.4% | 0/3 | 19.27 | 39.5 |
| tesseract-vie | 1.0 | dev | V-jitter-0.016 | 2.2% | 98.3% | 9.2% | 0/3 | 37.34 | 82.2 |
| tesseract-vie | 1.0 | dev | V-jitter-0.032 | 6.5% | 95.3% | 19.2% | 0/3 | 64.65 | 132.9 |
| tesseract-vie | 1.0 | heldout | B0-plain | 11.1% | 90.4% | 27.7% | - | - | - |
| tesseract-vie | 1.0 | heldout | S-fragment | 11.3% | 89.9% | 28.1% | - | - | - |
| tesseract-vie | 1.0 | heldout | S-remap | 11.1% | 90.4% | 27.7% | - | - | - |
| tesseract-vie | 1.0 | heldout | S-unit | 11.4% | 89.9% | 29.2% | - | - | - |
| tesseract-vie | 1.0 | heldout | T-weight-0.001 | 11.0% | 90.1% | 28.6% | 0/3 | 5.28 | 7.4 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.004 | 11.1% | 89.9% | 27.1% | 0/3 | 7.25 | 15.9 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.008 | 12.0% | 89.4% | 29.2% | 0/3 | 14.07 | 29.2 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.016 | 12.2% | 89.5% | 29.9% | 0/3 | 27.39 | 60.2 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.032 | 16.5% | 85.3% | 33.9% | 0/3 | 51.14 | 120.8 |
| tesseract-vie | 2.0 | dev | B0-plain | 0.5% | 99.5% | 2.1% | - | - | - |
| tesseract-vie | 2.0 | dev | S-fragment | 0.5% | 99.5% | 2.1% | - | - | - |
| tesseract-vie | 2.0 | dev | S-remap | 0.5% | 99.5% | 2.1% | - | - | - |
| tesseract-vie | 2.0 | dev | S-unit | 0.5% | 99.5% | 2.1% | - | - | - |
| tesseract-vie | 2.0 | dev | T-weight-0.001 | 0.5% | 99.6% | 2.1% | 0/3 | 6.91 | 10.3 |
| tesseract-vie | 2.0 | dev | V-jitter-0.004 | 0.6% | 99.5% | 2.6% | 0/3 | 9.94 | 20.1 |
| tesseract-vie | 2.0 | dev | V-jitter-0.008 | 1.1% | 99.0% | 4.1% | 0/3 | 19.27 | 39.5 |
| tesseract-vie | 2.0 | dev | V-jitter-0.016 | 4.8% | 95.6% | 14.5% | 0/3 | 37.34 | 82.2 |
| tesseract-vie | 2.0 | dev | V-jitter-0.032 | 14.2% | 87.0% | 31.8% | 0/3 | 64.65 | 132.9 |
| tesseract-vie | 2.0 | heldout | B0-plain | 15.6% | 85.4% | 32.4% | - | - | - |
| tesseract-vie | 2.0 | heldout | S-fragment | 15.7% | 85.1% | 33.1% | - | - | - |
| tesseract-vie | 2.0 | heldout | S-remap | 15.6% | 85.4% | 32.4% | - | - | - |
| tesseract-vie | 2.0 | heldout | S-unit | 15.8% | 85.1% | 33.0% | - | - | - |
| tesseract-vie | 2.0 | heldout | T-weight-0.001 | 18.0% | 82.8% | 32.4% | 0/3 | 5.28 | 7.4 |
| tesseract-vie | 2.0 | heldout | V-jitter-0.004 | 17.6% | 83.2% | 31.1% | 0/3 | 7.25 | 15.9 |
| tesseract-vie | 2.0 | heldout | V-jitter-0.008 | 17.5% | 83.3% | 31.1% | 0/3 | 14.07 | 29.2 |
| tesseract-vie | 2.0 | heldout | V-jitter-0.016 | 12.7% | 88.5% | 31.1% | 0/3 | 27.39 | 60.2 |
| tesseract-vie | 2.0 | heldout | V-jitter-0.032 | 19.8% | 81.4% | 34.1% | 0/3 | 51.14 | 120.8 |

`vision_sweep.json`

| engine | DPR | split | scheme | CER | base-letter recovery | WER | FT default pass | FT mean (median) | FT blur (median) |
|---|---|---|---|---|---|---|---|---|---|
| rapidocr-ppocr | 1.0 | dev | B0-plain | 29.3% | 90.0% | 85.9% | - | - | - |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.032 | 27.4% | 92.0% | 85.1% | 0/3 | 64.65 | 132.9 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.064 | 29.8% | 87.2% | 86.3% | 0/3 | 89.22 | 182.6 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.096 | 34.7% | 79.8% | 90.2% | 0/3 | 107.80 | 228.4 |
| rapidocr-ppocr | 1.0 | dev | V-jitter-0.128 | 55.6% | 54.1% | 97.9% | 0/3 | 120.24 | 244.9 |
| rapidocr-ppocr | 1.0 | heldout | B0-plain | 28.3% | 88.9% | 84.6% | - | - | - |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.032 | 25.3% | 91.8% | 85.9% | 0/3 | 51.14 | 120.8 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.064 | 36.5% | 75.9% | 90.4% | 0/3 | 85.47 | 194.4 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.096 | 55.9% | 50.8% | 97.2% | 0/3 | 105.24 | 229.5 |
| rapidocr-ppocr | 1.0 | heldout | V-jitter-0.128 | 82.3% | 20.2% | 100.0% | 0/3 | 118.25 | 243.0 |
| tesseract-vie | 1.0 | dev | B0-plain | 0.4% | 99.7% | 1.7% | - | - | - |
| tesseract-vie | 1.0 | dev | V-jitter-0.032 | 6.5% | 95.3% | 19.2% | 0/3 | 64.65 | 132.9 |
| tesseract-vie | 1.0 | dev | V-jitter-0.064 | 16.2% | 86.9% | 43.7% | 0/3 | 89.22 | 182.6 |
| tesseract-vie | 1.0 | dev | V-jitter-0.096 | 27.0% | 77.5% | 63.8% | 0/3 | 107.80 | 228.4 |
| tesseract-vie | 1.0 | dev | V-jitter-0.128 | 44.8% | 59.9% | 86.8% | 0/3 | 120.24 | 244.9 |
| tesseract-vie | 1.0 | heldout | B0-plain | 11.1% | 90.4% | 27.7% | - | - | - |
| tesseract-vie | 1.0 | heldout | V-jitter-0.032 | 16.5% | 85.3% | 33.9% | 0/3 | 51.14 | 120.8 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.064 | 34.9% | 66.9% | 49.7% | 0/3 | 85.47 | 194.4 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.096 | 43.9% | 59.9% | 77.8% | 0/3 | 105.24 | 229.5 |
| tesseract-vie | 1.0 | heldout | V-jitter-0.128 | 52.6% | 51.9% | 95.1% | 0/3 | 118.25 | 243.0 |

## H6 vector Trace

| format | core mode | transform | split | copy identified | wrong accusations |
|---|---|---|---|---|---|
| html | fragment | canonicalised_informed_attacker | dev | 3/5 | 0 |
| html | fragment | canonicalised_informed_attacker | heldout | 1/5 | 0 |
| html | fragment | excerpt_2_paragraphs | dev | 5/5 | 0 |
| html | fragment | excerpt_2_paragraphs | heldout | 5/5 | 0 |
| html | fragment | identity | dev | 5/5 | 0 |
| html | fragment | identity | heldout | 5/5 | 0 |
| html | fragment | manifest_stripped | dev | 5/5 | 0 |
| html | fragment | manifest_stripped | heldout | 5/5 | 0 |
| html | fragment | reserialised_lxml | dev | 5/5 | 0 |
| html | fragment | reserialised_lxml | heldout | 5/5 | 0 |
| html | fragment | text_only_copy_paste | dev | 5/5 | 0 |
| html | fragment | text_only_copy_paste | heldout | 5/5 | 0 |
| html | unit | canonicalised_informed_attacker | dev | 3/5 | 0 |
| html | unit | canonicalised_informed_attacker | heldout | 1/5 | 0 |
| html | unit | excerpt_2_paragraphs | dev | 5/5 | 0 |
| html | unit | excerpt_2_paragraphs | heldout | 5/5 | 0 |
| html | unit | identity | dev | 5/5 | 0 |
| html | unit | identity | heldout | 5/5 | 0 |
| html | unit | manifest_stripped | dev | 5/5 | 0 |
| html | unit | manifest_stripped | heldout | 5/5 | 0 |
| html | unit | reserialised_lxml | dev | 5/5 | 0 |
| html | unit | reserialised_lxml | heldout | 5/5 | 0 |
| html | unit | text_only_copy_paste | dev | 5/5 | 0 |
| html | unit | text_only_copy_paste | heldout | 5/5 | 0 |
| pdf | fragment | first_page_only | dev | 5/5 | 0 |
| pdf | fragment | first_page_only | heldout | 5/5 | 0 |
| pdf | fragment | identity | dev | 5/5 | 0 |
| pdf | fragment | identity | heldout | 5/5 | 0 |
| pdf | fragment | metadata_stripped | dev | 5/5 | 0 |
| pdf | fragment | metadata_stripped | heldout | 5/5 | 0 |
| pdf | fragment | resaved_pymupdf_garbage4_clean | dev | 5/5 | 0 |
| pdf | fragment | resaved_pymupdf_garbage4_clean | heldout | 5/5 | 0 |
| pdf | unit | first_page_only | dev | 5/5 | 0 |
| pdf | unit | first_page_only | heldout | 5/5 | 0 |
| pdf | unit | identity | dev | 5/5 | 0 |
| pdf | unit | identity | heldout | 5/5 | 0 |
| pdf | unit | metadata_stripped | dev | 5/5 | 0 |
| pdf | unit | metadata_stripped | heldout | 5/5 | 0 |
| pdf | unit | resaved_pymupdf_garbage4_clean | dev | 5/5 | 0 |
| pdf | unit | resaved_pymupdf_garbage4_clean | heldout | 5/5 | 0 |

Multi-page PDF (`trace_vector_pages.json`, ~1,000 words, 2 pages, glyph + layout channels):

| transform | channels used | split | copy identified | wrong | glyph positions observed | layout slots observed | median z |
|---|---|---|---|---|---|---|---|
| page_1_only | glyph | dev | 5/5 | 0 | 64.7% | - | 33.1 |
| page_1_only | glyph | heldout | 5/5 | 0 | 62.1% | - | 34.4 |
| page_1_only | glyph+layout | dev | 5/5 | 0 | 64.7% | 64.3% | 36.5 |
| page_1_only | glyph+layout | heldout | 5/5 | 0 | 62.1% | 61.5% | 38.4 |
| page_1_only | layout | dev | 5/5 | 0 | - | 64.3% | 16.4 |
| page_1_only | layout | heldout | 5/5 | 0 | - | 61.5% | 17.4 |
| page_2_only | glyph | dev | 5/5 | 0 | 35.3% | - | 26.9 |
| page_2_only | glyph | heldout | 5/5 | 0 | 37.6% | - | 25.1 |
| page_2_only | glyph+layout | dev | 5/5 | 0 | 35.3% | 35.7% | 29.8 |
| page_2_only | glyph+layout | heldout | 5/5 | 0 | 37.6% | 38.2% | 27.9 |
| page_2_only | layout | dev | 5/5 | 0 | - | 35.7% | 13.6 |
| page_2_only | layout | heldout | 5/5 | 0 | - | 38.2% | 12.5 |
| resaved_garbage4_clean | glyph | dev | 5/5 | 0 | 100.0% | - | 42.5 |
| resaved_garbage4_clean | glyph | heldout | 5/5 | 0 | 100.0% | - | 42.2 |
| resaved_garbage4_clean | glyph+layout | dev | 5/5 | 0 | 100.0% | 100.0% | 47.3 |
| resaved_garbage4_clean | glyph+layout | heldout | 5/5 | 0 | 100.0% | 100.0% | 46.9 |
| resaved_garbage4_clean | layout | dev | 5/5 | 0 | - | 100.0% | 21.3 |
| resaved_garbage4_clean | layout | heldout | 5/5 | 0 | - | 100.0% | 21.4 |

## H7 raster Trace

| condition | DPR | split | copy identified | wrong accusations | median BER | median z | share of positions observed | median s |
|---|---|---|---|---|---|---|---|---|
| blur_noise | 1.0 | dev | 5/5 | 0 | 7.5% | 24.9 | 1.00 | 8.3 |
| blur_noise | 1.0 | heldout | 5/5 | 0 | 4.8% | 25.9 | 1.00 | 7.5 |
| blur_noise | 1.25 | dev | 5/5 | 0 | 1.6% | 27.3 | 1.00 | 10.1 |
| blur_noise | 1.25 | heldout | 5/5 | 0 | 3.0% | 27.4 | 1.00 | 11.3 |
| blur_noise | 1.5 | dev | 5/5 | 0 | 0.9% | 27.9 | 1.00 | 13.4 |
| blur_noise | 1.5 | heldout | 5/5 | 0 | 1.4% | 28.4 | 1.00 | 14.8 |
| crop_band | 1.0 | dev | 4/5 | 0 | 4.4% | 11.1 | 0.18 | 7.0 |
| crop_band | 1.0 | heldout | 4/5 | 0 | 3.1% | 10.9 | 0.18 | 6.2 |
| crop_band | 1.25 | dev | 4/5 | 0 | 1.0% | 11.8 | 0.18 | 8.4 |
| crop_band | 1.25 | heldout | 3/5 | 0 | 0.5% | 11.5 | 0.15 | 10.3 |
| crop_band | 1.5 | dev | 4/5 | 0 | 0.7% | 11.8 | 0.18 | 11.0 |
| crop_band | 1.5 | heldout | 4/5 | 0 | 1.0% | 11.8 | 0.18 | 12.1 |
| crop_half | 1.0 | dev | 5/5 | 0 | 4.5% | 19.9 | 0.51 | 6.5 |
| crop_half | 1.0 | heldout | 5/5 | 0 | 3.6% | 19.8 | 0.54 | 6.7 |
| crop_half | 1.25 | dev | 5/5 | 0 | 0.6% | 20.8 | 0.51 | 9.0 |
| crop_half | 1.25 | heldout | 5/5 | 0 | 0.5% | 20.5 | 0.54 | 10.4 |
| crop_half | 1.5 | dev | 5/5 | 0 | 0.9% | 20.6 | 0.51 | 12.0 |
| crop_half | 1.5 | heldout | 5/5 | 0 | 1.1% | 20.3 | 0.54 | 13.2 |
| jpeg50 | 1.0 | dev | 5/5 | 0 | 6.6% | 25.1 | 1.00 | 8.9 |
| jpeg50 | 1.0 | heldout | 5/5 | 0 | 5.0% | 25.9 | 1.00 | 7.9 |
| jpeg50 | 1.25 | dev | 5/5 | 0 | 1.9% | 28.4 | 1.00 | 10.4 |
| jpeg50 | 1.25 | heldout | 5/5 | 0 | 2.2% | 28.0 | 1.00 | 9.3 |
| jpeg50 | 1.5 | dev | 5/5 | 0 | 1.0% | 28.0 | 1.00 | 13.4 |
| jpeg50 | 1.5 | heldout | 5/5 | 0 | 1.2% | 28.5 | 1.00 | 13.3 |
| jpeg75 | 1.0 | dev | 5/5 | 0 | 5.3% | 27.0 | 1.00 | 8.7 |
| jpeg75 | 1.0 | heldout | 5/5 | 0 | 3.9% | 26.8 | 1.00 | 7.5 |
| jpeg75 | 1.25 | dev | 5/5 | 0 | 1.2% | 28.4 | 1.00 | 10.2 |
| jpeg75 | 1.25 | heldout | 5/5 | 0 | 1.4% | 28.1 | 1.00 | 9.3 |
| jpeg75 | 1.5 | dev | 5/5 | 0 | 0.7% | 28.5 | 1.00 | 12.5 |
| jpeg75 | 1.5 | heldout | 5/5 | 0 | 0.9% | 28.5 | 1.00 | 14.2 |
| jpeg90 | 1.0 | dev | 5/5 | 0 | 4.2% | 27.1 | 1.00 | 7.8 |
| jpeg90 | 1.0 | heldout | 5/5 | 0 | 3.0% | 26.9 | 1.00 | 9.7 |
| jpeg90 | 1.25 | dev | 5/5 | 0 | 0.8% | 28.6 | 1.00 | 9.9 |
| jpeg90 | 1.25 | heldout | 5/5 | 0 | 0.5% | 28.5 | 1.00 | 10.4 |
| jpeg90 | 1.5 | dev | 5/5 | 0 | 0.6% | 28.8 | 1.00 | 11.1 |
| jpeg90 | 1.5 | heldout | 5/5 | 0 | 0.8% | 28.5 | 1.00 | 11.3 |
| phone | 1.0 | dev | 5/5 | 0 | 14.0% | 21.2 | 1.00 | 10.2 |
| phone | 1.0 | heldout | 5/5 | 0 | 11.9% | 21.8 | 1.00 | 12.7 |
| phone | 1.25 | dev | 5/5 | 0 | 28.3% | 14.3 | 1.00 | 12.3 |
| phone | 1.25 | heldout | 4/5 | 0 | 37.5% | 8.0 | 1.00 | 12.7 |
| phone | 1.5 | dev | 4/5 | 0 | 32.1% | 11.1 | 1.00 | 15.0 |
| phone | 1.5 | heldout | 5/5 | 0 | 32.9% | 10.3 | 1.00 | 16.9 |
| png | 1.0 | dev | 5/5 | 0 | 4.1% | 27.1 | 1.00 | 8.2 |
| png | 1.0 | heldout | 5/5 | 0 | 3.1% | 26.9 | 1.00 | 10.0 |
| png | 1.25 | dev | 5/5 | 0 | 0.7% | 28.6 | 1.00 | 8.9 |
| png | 1.25 | heldout | 5/5 | 0 | 0.6% | 28.5 | 1.00 | 8.0 |
| png | 1.5 | dev | 5/5 | 0 | 0.8% | 28.8 | 1.00 | 10.4 |
| png | 1.5 | heldout | 5/5 | 0 | 0.6% | 28.5 | 1.00 | 10.7 |
| resize0.6 | 1.0 | dev | 2/5 | 0 | 41.5% | 5.0 | 1.00 | 5.7 |
| resize0.6 | 1.0 | heldout | 3/5 | 0 | 36.2% | 8.2 | 1.00 | 7.0 |
| resize0.6 | 1.25 | dev | 5/5 | 0 | 28.5% | 12.8 | 1.00 | 7.8 |
| resize0.6 | 1.25 | heldout | 3/5 | 0 | 37.5% | 9.0 | 1.00 | 8.4 |
| resize0.6 | 1.5 | dev | 5/5 | 0 | 31.4% | 11.6 | 1.00 | 9.7 |
| resize0.6 | 1.5 | heldout | 4/5 | 0 | 30.6% | 12.2 | 1.00 | 9.8 |
| resize0.8 | 1.0 | dev | 3/5 | 0 | 38.0% | 8.3 | 1.00 | 7.4 |
| resize0.8 | 1.0 | heldout | 3/5 | 0 | 36.0% | 9.2 | 1.00 | 7.4 |
| resize0.8 | 1.25 | dev | 5/5 | 0 | 27.8% | 13.1 | 1.00 | 9.8 |
| resize0.8 | 1.25 | heldout | 5/5 | 0 | 31.9% | 11.4 | 1.00 | 8.0 |
| resize0.8 | 1.5 | dev | 5/5 | 0 | 20.1% | 17.7 | 1.00 | 13.4 |
| resize0.8 | 1.5 | heldout | 5/5 | 0 | 20.8% | 17.1 | 1.00 | 15.7 |

Null observations (a copy must never be accused):

| null | split | trials | accusations |
|---|---|---|---|
| NULL-foreign-marked | dev | 5 | 0 |
| NULL-foreign-marked | heldout | 5 | 0 |
| NULL-unmarked-original | dev | 5 | 0 |
| NULL-unmarked-original | heldout | 5 | 0 |

Innocent-codeword check: 3200000 innocent codewords scored against the real observations, 0 at or above the accusation threshold (per-copy threshold eps = alpha / copies).

Fonts with a run error (rows missing): none. Re-run after a capture error and merged: none.

## H8 print-scan (simulated)

`trace_print_amp0.001.json` (SIMULATED print-scan; errors: 0)

| channels | condition | pages used | split | copy identified | wrong | glyph BER | layout BER | median z |
|---|---|---|---|---|---|---|---|---|
| glyph | printscan | 1 | dev | 6/6 | 0 | 0.2% | - | 33.0 |
| glyph | printscan | 1 | heldout | 6/6 | 0 | 0.2% | - | 34.5 |
| glyph | printscan | 2 | dev | 6/6 | 0 | 0.2% | - | 42.4 |
| glyph | printscan | 2 | heldout | 6/6 | 0 | 0.3% | - | 42.2 |
| glyph | printscan200 | 1 | dev | 6/6 | 0 | 2.1% | - | 31.0 |
| glyph | printscan200 | 1 | heldout | 6/6 | 0 | 4.7% | - | 31.7 |
| glyph | printscan200 | 2 | dev | 6/6 | 0 | 2.3% | - | 40.6 |
| glyph | printscan200 | 2 | heldout | 6/6 | 0 | 4.9% | - | 38.9 |
| glyph+layout0.25 | printscan | 1 | dev | 6/6 | 0 | 0.2% | 0.0% | 36.1 |
| glyph+layout0.25 | printscan | 1 | heldout | 6/6 | 0 | 0.2% | 0.0% | 38.0 |
| glyph+layout0.25 | printscan | 2 | dev | 6/6 | 0 | 0.1% | 0.0% | 46.4 |
| glyph+layout0.25 | printscan | 2 | heldout | 6/6 | 0 | 0.3% | 0.0% | 46.0 |
| glyph+layout0.25 | printscan200 | 1 | dev | 6/6 | 0 | 2.4% | 0.0% | 34.3 |
| glyph+layout0.25 | printscan200 | 1 | heldout | 6/6 | 0 | 6.1% | 0.0% | 35.2 |
| glyph+layout0.25 | printscan200 | 2 | dev | 6/6 | 0 | 2.7% | 0.0% | 45.4 |
| glyph+layout0.25 | printscan200 | 2 | heldout | 6/6 | 0 | 6.0% | 0.0% | 42.8 |
| layout0.1 | printscan | 1 | dev | 6/6 | 0 | - | 0.0% | 16.4 |
| layout0.1 | printscan | 1 | heldout | 6/6 | 0 | - | 0.0% | 17.4 |
| layout0.1 | printscan | 2 | dev | 6/6 | 0 | - | 0.0% | 21.3 |
| layout0.1 | printscan | 2 | heldout | 6/6 | 0 | - | 0.0% | 21.4 |
| layout0.1 | printscan200 | 1 | dev | 6/6 | 0 | - | 1.5% | 15.7 |
| layout0.1 | printscan200 | 1 | heldout | 6/6 | 0 | - | 3.4% | 15.6 |
| layout0.1 | printscan200 | 2 | dev | 6/6 | 0 | - | 2.7% | 20.0 |
| layout0.1 | printscan200 | 2 | heldout | 6/6 | 0 | - | 2.6% | 20.1 |
| layout0.25 | printscan | 1 | dev | 6/6 | 0 | - | 0.0% | 16.4 |
| layout0.25 | printscan | 1 | heldout | 6/6 | 0 | - | 0.0% | 17.4 |
| layout0.25 | printscan | 2 | dev | 6/6 | 0 | - | 0.0% | 21.3 |
| layout0.25 | printscan | 2 | heldout | 6/6 | 0 | - | 0.0% | 21.4 |
| layout0.25 | printscan200 | 1 | dev | 6/6 | 0 | - | 0.0% | 16.4 |
| layout0.25 | printscan200 | 1 | heldout | 6/6 | 0 | - | 0.0% | 17.4 |
| layout0.25 | printscan200 | 2 | dev | 6/6 | 0 | - | 0.0% | 21.3 |
| layout0.25 | printscan200 | 2 | heldout | 6/6 | 0 | - | 0.0% | 21.4 |

Innocent codewords scored against the real observations: 1920000, at or above the per-copy threshold: 0, largest innocent z 5.24.

`trace_print_amp0.003.json` (SIMULATED print-scan; errors: 0)

| channels | condition | pages used | split | copy identified | wrong | glyph BER | layout BER | median z |
|---|---|---|---|---|---|---|---|---|
| glyph | printscan | 1 | dev | 6/6 | 0 | 0.0% | - | 31.4 |
| glyph | printscan | 1 | heldout | 6/6 | 0 | 0.0% | - | 34.4 |
| glyph | printscan | 2 | dev | 6/6 | 0 | 0.0% | - | 41.2 |
| glyph | printscan | 2 | heldout | 6/6 | 0 | 0.0% | - | 42.2 |
| glyph | printscan200 | 1 | dev | 6/6 | 0 | 0.1% | - | 31.4 |
| glyph | printscan200 | 1 | heldout | 6/6 | 0 | 0.1% | - | 34.4 |
| glyph | printscan200 | 2 | dev | 6/6 | 0 | 0.1% | - | 41.2 |
| glyph | printscan200 | 2 | heldout | 6/6 | 0 | 0.2% | - | 42.1 |
| glyph+layout0.25 | printscan | 1 | dev | 6/6 | 0 | 0.1% | 0.0% | 35.3 |
| glyph+layout0.25 | printscan | 1 | heldout | 6/6 | 0 | 0.0% | 0.0% | 37.3 |
| glyph+layout0.25 | printscan | 2 | dev | 6/6 | 0 | 0.1% | 0.0% | 46.3 |
| glyph+layout0.25 | printscan | 2 | heldout | 6/6 | 0 | 0.0% | 0.0% | 46.0 |
| glyph+layout0.25 | printscan200 | 1 | dev | 6/6 | 0 | 0.2% | 0.0% | 35.1 |
| glyph+layout0.25 | printscan200 | 1 | heldout | 6/6 | 0 | 0.1% | 0.0% | 37.2 |
| glyph+layout0.25 | printscan200 | 2 | dev | 6/6 | 0 | 0.2% | 0.0% | 46.3 |
| glyph+layout0.25 | printscan200 | 2 | heldout | 6/6 | 0 | 0.1% | 0.0% | 45.8 |

Innocent codewords scored against the real observations: 960000, at or above the per-copy threshold: 0, largest innocent z 4.55.

## H9 Tardos Monte Carlo

`trace_tardos_real_capacity.json`: catch rate = share of trials with at least one colluder accused (1,000 users, 200 trials per cell; c = 1 is a single leaker). False accusations over all cells: 0 in 25114800 innocent tests; largest innocent z: 5.36.

| code length n | channel flip | colluders c | majority | minority | random | interleave | all0 |
|---|---|---|---|---|---|---|---|
| 1600 | 0.0 | 1 | 100.0% | - | - | - | - |
| 1600 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 1600 | 0.0 | 3 | 100.0% | 99.5% | 100.0% | 99.5% | 99.5% |
| 1600 | 0.0 | 4 | 50.0% | 14.5% | 31.0% | 27.0% | 26.0% |
| 1600 | 0.0 | 5 | 1.5% | 1.0% | 1.5% | 0.5% | 1.5% |
| 1600 | 0.05 | 1 | 100.0% | - | - | - | - |
| 1600 | 0.05 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 1600 | 0.05 | 3 | 97.5% | 81.0% | 91.0% | 93.0% | 87.5% |
| 1600 | 0.05 | 4 | 11.5% | 2.0% | 7.5% | 7.5% | 1.5% |
| 1600 | 0.05 | 5 | 0.5% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1600 | 0.2 | 1 | 100.0% | - | - | - | - |
| 1600 | 0.2 | 2 | 75.0% | 84.0% | 79.0% | 78.5% | 79.5% |
| 1600 | 0.2 | 3 | 1.0% | 0.0% | 1.0% | 2.0% | 1.5% |
| 1600 | 0.2 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1600 | 0.2 | 5 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 3500 | 0.0 | 1 | 100.0% | - | - | - | - |
| 3500 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.0 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.0 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.0 | 5 | 100.0% | 99.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.05 | 1 | 100.0% | - | - | - | - |
| 3500 | 0.05 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.05 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.05 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.05 | 5 | 98.0% | 79.0% | 94.5% | 97.0% | 93.5% |
| 3500 | 0.2 | 1 | 100.0% | - | - | - | - |
| 3500 | 0.2 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 3500 | 0.2 | 3 | 100.0% | 99.0% | 99.0% | 99.5% | 98.0% |
| 3500 | 0.2 | 4 | 42.0% | 14.5% | 36.0% | 29.0% | 33.5% |
| 3500 | 0.2 | 5 | 1.5% | 0.5% | 2.5% | 3.0% | 0.5% |

`trace_tardos_average.json`: catch rate = share of trials with at least one colluder accused (1,000 users, 200 trials per cell; c = 1 is a single leaker). False accusations over all cells: 0 in 4783200 innocent tests; largest innocent z: 4.91.

| code length n | channel flip | colluders c | average |
|---|---|---|---|
| 1600 | 0.0 | 2 | 100.0% |
| 1600 | 0.0 | 3 | 100.0% |
| 1600 | 0.0 | 4 | 98.5% |
| 1600 | 0.0 | 5 | 5.5% |
| 1600 | 0.05 | 2 | 100.0% |
| 1600 | 0.05 | 3 | 100.0% |
| 1600 | 0.05 | 4 | 46.0% |
| 1600 | 0.05 | 5 | 0.0% |
| 1600 | 0.2 | 2 | 99.0% |
| 1600 | 0.2 | 3 | 0.0% |
| 1600 | 0.2 | 4 | 0.0% |
| 1600 | 0.2 | 5 | 0.0% |
| 3500 | 0.0 | 2 | 100.0% |
| 3500 | 0.0 | 3 | 100.0% |
| 3500 | 0.0 | 4 | 100.0% |
| 3500 | 0.0 | 5 | 100.0% |
| 3500 | 0.05 | 2 | 100.0% |
| 3500 | 0.05 | 3 | 100.0% |
| 3500 | 0.05 | 4 | 100.0% |
| 3500 | 0.05 | 5 | 100.0% |
| 3500 | 0.2 | 2 | 100.0% |
| 3500 | 0.2 | 3 | 100.0% |
| 3500 | 0.2 | 4 | 97.0% |
| 3500 | 0.2 | 5 | 23.0% |

`trace_tardos.json`: catch rate = share of trials with at least one colluder accused (1,000 users, 200 trials per cell; c = 1 is a single leaker). False accusations over all cells: 0 in 77652000 innocent tests; largest innocent z: 5.73.

| code length n | channel flip | colluders c | majority | minority | random | interleave | all0 |
|---|---|---|---|---|---|---|---|
| 500 | 0.0 | 1 | 100.0% | - | - | - | - |
| 500 | 0.0 | 2 | 1.0% | 0.0% | 3.0% | 2.0% | 2.0% |
| 500 | 0.0 | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.0 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.0 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.0 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.05 | 1 | 100.0% | - | - | - | - |
| 500 | 0.05 | 2 | 1.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.05 | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.05 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.05 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.05 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.2 | 1 | 30.5% | - | - | - | - |
| 500 | 0.2 | 2 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.2 | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.2 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.2 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 500 | 0.2 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.0 | 1 | 100.0% | - | - | - | - |
| 1000 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 1000 | 0.0 | 3 | 37.5% | 7.5% | 25.0% | 15.0% | 10.0% |
| 1000 | 0.0 | 4 | 0.5% | 0.0% | 0.5% | 0.0% | 0.0% |
| 1000 | 0.0 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.0 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.05 | 1 | 100.0% | - | - | - | - |
| 1000 | 0.05 | 2 | 100.0% | 99.0% | 99.5% | 99.5% | 100.0% |
| 1000 | 0.05 | 3 | 7.5% | 0.5% | 3.0% | 3.0% | 2.0% |
| 1000 | 0.05 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.05 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.05 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.2 | 1 | 100.0% | - | - | - | - |
| 1000 | 0.2 | 2 | 2.5% | 1.0% | 2.0% | 3.5% | 2.5% |
| 1000 | 0.2 | 3 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.2 | 4 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.2 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 1000 | 0.2 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 2000 | 0.0 | 1 | 100.0% | - | - | - | - |
| 2000 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 2000 | 0.0 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 2000 | 0.0 | 4 | 97.0% | 64.0% | 96.5% | 95.0% | 87.0% |
| 2000 | 0.0 | 6 | 3.0% | 0.0% | 1.0% | 0.5% | 0.0% |
| 2000 | 0.0 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 2000 | 0.05 | 1 | 100.0% | - | - | - | - |
| 2000 | 0.05 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 2000 | 0.05 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 2000 | 0.05 | 4 | 66.0% | 20.5% | 57.0% | 59.5% | 43.5% |
| 2000 | 0.05 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 2000 | 0.05 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 2000 | 0.2 | 1 | 100.0% | - | - | - | - |
| 2000 | 0.2 | 2 | 99.5% | 99.5% | 100.0% | 100.0% | 100.0% |
| 2000 | 0.2 | 3 | 17.0% | 6.5% | 12.5% | 14.0% | 7.0% |
| 2000 | 0.2 | 4 | 0.0% | 0.0% | 0.0% | 0.5% | 0.0% |
| 2000 | 0.2 | 6 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 2000 | 0.2 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 4000 | 0.0 | 1 | 100.0% | - | - | - | - |
| 4000 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.0 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.0 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.0 | 6 | 100.0% | 50.0% | 100.0% | 97.5% | 93.0% |
| 4000 | 0.0 | 8 | 33.5% | 0.5% | 18.5% | 19.0% | 5.0% |
| 4000 | 0.05 | 1 | 100.0% | - | - | - | - |
| 4000 | 0.05 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.05 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.05 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.05 | 6 | 90.0% | 19.5% | 79.5% | 78.0% | 50.5% |
| 4000 | 0.05 | 8 | 7.0% | 0.5% | 5.0% | 4.0% | 1.0% |
| 4000 | 0.2 | 1 | 100.0% | - | - | - | - |
| 4000 | 0.2 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.2 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 4000 | 0.2 | 4 | 79.0% | 27.0% | 60.5% | 64.5% | 48.0% |
| 4000 | 0.2 | 6 | 2.5% | 0.5% | 1.5% | 0.0% | 0.0% |
| 4000 | 0.2 | 8 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| 8000 | 0.0 | 1 | 100.0% | - | - | - | - |
| 8000 | 0.0 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.0 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.0 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.0 | 6 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.0 | 8 | 100.0% | 96.5% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.05 | 1 | 100.0% | - | - | - | - |
| 8000 | 0.05 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.05 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.05 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.05 | 6 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.05 | 8 | 100.0% | 65.0% | 100.0% | 99.5% | 98.5% |
| 8000 | 0.2 | 1 | 100.0% | - | - | - | - |
| 8000 | 0.2 | 2 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.2 | 3 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.2 | 4 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| 8000 | 0.2 | 6 | 77.0% | 33.5% | 77.5% | 72.0% | 58.0% |
| 8000 | 0.2 | 8 | 7.0% | 0.0% | 5.5% | 6.0% | 3.0% |

## H10 Core + Trace

| core mode | Trace amplitude (em) | split | L1 recovery | L2 compose recovery | FT default pass | FT strict pass | FT mean (median) | FT blur (median) | WOFF2 B (median) |
|---|---|---|---|---|---|---|---|---|---|
| fragment | none | dev | 0.0% | 98.4% | 3/3 | 0/3 | 1.21 | 11.4 | 10828 |
| fragment | none | heldout | 0.0% | 98.0% | 2/3 | 0/3 | 0.96 | 25.0 | 11220 |
| fragment | 0.001 | dev | 0.0% | 98.4% | 0/3 | 0/3 | 7.36 | 17.5 | 19836 |
| fragment | 0.001 | heldout | 0.0% | 98.0% | 0/3 | 0/3 | 4.81 | 26.1 | 19440 |
| fragment | 0.003 | dev | 0.0% | 98.4% | 0/3 | 0/3 | 20.75 | 29.6 | 19784 |
| fragment | 0.003 | heldout | 0.0% | 98.1% | 0/3 | 0/3 | 15.40 | 31.3 | 20280 |
| unit | none | dev | 98.4% | 98.4% | 3/3 | 3/3 | 0.03 | 1.8 | 4816 |
| unit | none | heldout | 98.0% | 98.0% | 3/3 | 3/3 | 0.03 | 1.4 | 5316 |
| unit | 0.001 | dev | 98.4% | 98.4% | 0/3 | 0/3 | 6.90 | 10.3 | 7704 |
| unit | 0.001 | heldout | 98.0% | 98.0% | 0/3 | 0/3 | 5.27 | 7.8 | 8304 |
| unit | 0.003 | dev | 98.4% | 98.4% | 0/3 | 0/3 | 20.06 | 24.6 | 8020 |
| unit | 0.003 | heldout | 98.0% | 98.0% | 0/3 | 0/3 | 15.16 | 22.0 | 8740 |

## H10 raster decode with fragment mode

Raster decoding with Core in FRAGMENT mode (Trace variants applied to every fragment piece):

| condition | DPR | split | copy identified | wrong accusations | median BER | median z |
|---|---|---|---|---|---|---|
| jpeg75 | 1.0 | dev | 3/3 | 0 | 2.3% | 27.6 |
| jpeg75 | 1.0 | heldout | 3/3 | 0 | 3.5% | 27.9 |
| jpeg75 | 1.5 | dev | 3/3 | 0 | 0.5% | 28.6 |
| jpeg75 | 1.5 | heldout | 3/3 | 0 | 0.6% | 28.6 |
| png | 1.0 | dev | 3/3 | 0 | 1.4% | 27.8 |
| png | 1.0 | heldout | 3/3 | 0 | 2.6% | 28.1 |
| png | 1.5 | dev | 3/3 | 0 | 0.7% | 28.4 |
| png | 1.5 | heldout | 3/3 | 0 | 0.8% | 28.5 |

Fonts with a run error: none

## Cross-media: print-to-PDF

HTML copy -> browser print-to-PDF (Chromium page.pdf, 816x1056 px (Letter), margins 40/24 px, scale 1) -> L0 / vector / MuPDF page renders:

| font | split | channel | decision | char recovery | word recovery | BER | z |
|---|---|---|---|---|---|---|---|
| literata | dev | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| literata | dev | vector_text_layer | copy identified | - | - | 0.0% | 29.8 |
| literata | dev | raster_pages 96 dpi | copy identified | - | - | 28.2% | 11.85 |
| literata | dev | raster_pages 150 dpi | copy identified | - | - | 19.2% | 18.29 |
| montserrat | dev | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| montserrat | dev | vector_text_layer | copy identified | - | - | 0.0% | 28.24 |
| montserrat | dev | raster_pages 96 dpi | copy identified | - | - | 22.8% | 15.01 |
| montserrat | dev | raster_pages 150 dpi | copy identified | - | - | 8.8% | 23.91 |
| nunito | dev | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| nunito | dev | vector_text_layer | copy identified | - | - | 0.0% | 28.33 |
| nunito | dev | raster_pages 96 dpi | copy identified | - | - | 25.1% | 14.18 |
| nunito | dev | raster_pages 150 dpi | copy identified | - | - | 11.1% | 22.61 |
| be-vietnam-pro | heldout | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| be-vietnam-pro | heldout | vector_text_layer | copy identified | - | - | 0.0% | 27.91 |
| be-vietnam-pro | heldout | raster_pages 96 dpi | copy identified | - | - | 28.5% | 12.05 |
| be-vietnam-pro | heldout | raster_pages 150 dpi | copy identified | - | - | 15.5% | 19.27 |
| crimson-pro | heldout | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| crimson-pro | heldout | vector_text_layer | copy identified | - | - | 0.0% | 28.78 |
| crimson-pro | heldout | raster_pages 96 dpi | copy identified | - | - | 27.5% | 15.25 |
| crimson-pro | heldout | raster_pages 150 dpi | copy identified | - | - | 12.5% | 22.36 |
| dancing-script | heldout | L0 text layer (PyMuPDF) | - | 0.0% | 0.0% | - | - |
| dancing-script | heldout | vector_text_layer | copy identified | - | - | 0.0% | 28.05 |
| dancing-script | heldout | raster_pages 96 dpi | copy identified | - | - | 6.0% | 25.55 |
| dancing-script | heldout | raster_pages 150 dpi | copy identified | - | - | 7.8% | 23.9 |

## Confirmation reruns on the final code

`trace_raster_confirm.json` vs. `trace_raster.json`: 58 rows with the same decision, 6 different:

| row | main run | confirmation | BER main | BER confirm |
|---|---|---|---|---|
| literata / resize0.8 / 1.0 | insufficient evidence | copy identified | 0.3889 | 0.3864 |
| literata / resize0.6 / 1.25 | copy identified | insufficient evidence | 0.3652 | 0.3664 |
| literata / phone / 1.25 | copy identified | insufficient evidence | 0.3708 | 0.4132 |
| be-vietnam-pro / resize0.8 / 1.0 | copy identified | insufficient evidence | 0.3597 | 0.3566 |
| be-vietnam-pro / resize0.6 / 1.25 | insufficient evidence | copy identified | 0.3803 | 0.3666 |
| be-vietnam-pro / phone / 1.25 | copy identified | insufficient evidence | 0.3766 | 0.3728 |

`trace_print_confirm.json` vs. `trace_print_amp0.001.json`: 64 rows with the same decision, 0 different.

`trace_tardos_real_capacity_rerun.json` (final code, same fixed seed) vs. the original: 126 of 126 rows identical (the Monte Carlo is deterministic).

## Raster decoder ablation

Raster decoder ablation (dev fonts only, unit mode, amplitude 0.001 em; same captures for every variant; errors: 0)

| decoder variant | condition | DPR | copy identified | median BER | median z |
|---|---|---|---|---|---|
| full | jpeg75 | 1.0 | 3/3 | 1.6% | 27.0 |
| full | jpeg75 | 1.25 | 3/3 | 1.1% | 28.0 |
| full | phone | 1.0 | 3/3 | 14.0% | 20.0 |
| full | phone | 1.25 | 3/3 | 27.2% | 14.3 |
| full | png | 1.0 | 3/3 | 0.9% | 27.3 |
| full | png | 1.25 | 3/3 | 0.8% | 28.1 |
| full | resize0.8 | 1.0 | 3/3 | 36.1% | 9.0 |
| full | resize0.8 | 1.25 | 3/3 | 30.0% | 12.2 |
| no_line_refine | jpeg75 | 1.0 | 3/3 | 1.5% | 26.9 |
| no_line_refine | jpeg75 | 1.25 | 3/3 | 1.2% | 28.1 |
| no_line_refine | phone | 1.0 | 3/3 | 15.9% | 19.9 |
| no_line_refine | phone | 1.25 | 3/3 | 28.1% | 14.4 |
| no_line_refine | png | 1.0 | 3/3 | 0.9% | 27.3 |
| no_line_refine | png | 1.25 | 3/3 | 0.8% | 28.1 |
| no_line_refine | resize0.8 | 1.0 | 2/3 | 35.4% | 9.5 |
| no_line_refine | resize0.8 | 1.25 | 3/3 | 31.1% | 11.2 |
| no_blur_fit | jpeg75 | 1.0 | 3/3 | 1.8% | 27.0 |
| no_blur_fit | jpeg75 | 1.25 | 3/3 | 1.1% | 28.0 |
| no_blur_fit | phone | 1.0 | 2/3 | 31.0% | 12.2 |
| no_blur_fit | phone | 1.25 | 1/3 | 38.9% | 7.5 |
| no_blur_fit | png | 1.0 | 3/3 | 0.9% | 27.3 |
| no_blur_fit | png | 1.25 | 3/3 | 0.8% | 28.1 |
| no_blur_fit | resize0.8 | 1.0 | 1/3 | 39.6% | 7.4 |
| no_blur_fit | resize0.8 | 1.25 | 3/3 | 36.2% | 8.3 |
| no_ecc | jpeg75 | 1.0 | 3/3 | 1.7% | 27.0 |
| no_ecc | jpeg75 | 1.25 | 3/3 | 1.2% | 28.1 |
| no_ecc | phone | 1.0 | 3/3 | 22.4% | 16.1 |
| no_ecc | phone | 1.25 | 1/3 | 41.5% | 7.4 |
| no_ecc | png | 1.0 | 3/3 | 0.8% | 27.3 |
| no_ecc | png | 1.25 | 3/3 | 0.8% | 28.1 |
| no_ecc | resize0.8 | 1.0 | 3/3 | 36.7% | 8.9 |
| no_ecc | resize0.8 | 1.25 | 3/3 | 30.6% | 11.9 |
| no_refine_no_blur_no_ecc | jpeg75 | 1.0 | 3/3 | 1.6% | 26.9 |
| no_refine_no_blur_no_ecc | jpeg75 | 1.25 | 3/3 | 1.2% | 28.1 |
| no_refine_no_blur_no_ecc | phone | 1.0 | 1/3 | 41.1% | 7.9 |
| no_refine_no_blur_no_ecc | phone | 1.25 | 0/3 | 43.8% | 4.7 |
| no_refine_no_blur_no_ecc | png | 1.0 | 3/3 | 0.9% | 27.3 |
| no_refine_no_blur_no_ecc | png | 1.25 | 3/3 | 0.8% | 28.2 |
| no_refine_no_blur_no_ecc | resize0.8 | 1.0 | 1/3 | 39.6% | 7.0 |
| no_refine_no_blur_no_ecc | resize0.8 | 1.25 | 1/3 | 38.2% | 7.3 |

## Adaptive

`adaptive_default.json` (objective = protection, profile default): chosen strategy per split: {"dev": {"fragment-3": 22, "fragment-2": 2, "unit": 2}, "heldout": {"unit": 3, "fragment-3": 16, "fragment-2": 4, "remap": 2}}; no strategy passed (fail closed): none

Fonts where the first candidate (fragment-3) failed the gate:

| font | split | category | chosen | failed candidates (reasons) |
|---|---|---|---|---|
| be-vietnam-pro | heldout | sans | unit | fragment-3: blurred difference 33.6/255 > 32.0; fragment-2: blurred difference 34.4/255 > 32.0 |
| eb-garamond | heldout | serif | fragment-2 | fragment-3: blurred difference 32.3/255 > 32.0 |
| playfair-display | heldout | serif | remap | fragment-3: line advance differs by 30 font units; fragment-2: blurred difference 36.2/255 > 32.0, line advance differs by 30 font units; unit: line advance differs by 30 font units |
| my-soul | heldout | script | remap | fragment-3: line advance differs by 50 font units; fragment-2: line advance differs by 50 font units; unit: line advance differs by 50 font units |
| smiley-sans | heldout | sans | fragment-2 | fragment-3: blurred difference 32.1/255 > 32.0 |
| arsenal-sc | heldout | sans | fragment-2 | fragment-3: blurred difference 36.1/255 > 32.0 |
| playwrite-gb-j-guides | heldout | script | fragment-2 | fragment-3: blurred difference 38.7/255 > 32.0 |
| gothic-a1 | dev | sans | fragment-2 | fragment-3: blurred difference 33.8/255 > 32.0 |
| tiny5-duo-crt | heldout | display | unit | fragment-3: mean difference 4.36/255 > 4.00; fragment-2: mean difference 4.26/255 > 4.00 |
| tinos | dev | serif | unit | fragment-3: blurred difference 36.1/255 > 32.0; fragment-2: blurred difference 36.1/255 > 32.0 |
| bona-nova | heldout | serif | unit | fragment-3: blurred difference 35.8/255 > 32.0; fragment-2: blurred difference 37.9/255 > 32.0 |
| cochineal | dev | serif | fragment-2 | fragment-3: blurred difference 34.7/255 > 32.0 |
| alumni-sans-inline-one | dev | display | unit | fragment-3: blurred difference 33.4/255 > 32.0; fragment-2: blurred difference 33.2/255 > 32.0 |

## H11 scale

Machine load: start {'cpu_load_percent': 97.0, 'python_processes': 8}, end {'cpu_load_percent': 100.0, 'python_processes': 7}

| font | mode | words | protect s (wall) | protect s (CPU) | WOFF2 s (wall) | WOFF2 s (CPU) | WOFF2 B | glyphs | process peak RSS MB (cumulative) |
|---|---|---|---|---|---|---|---|---|---|
| literata | remap | 250 | 1.88 | 1.17 | 0.57 | 0.31 | 10380 | 191 | 93.1 |
| literata | unit | 250 | 0.33 | 0.20 | 0.38 | 0.30 | 6200 | 149 | 93.1 |
| literata | fragment | 250 | 1.92 | 1.38 | 0.50 | 0.42 | 13412 | 296 | 93.1 |
| literata | remap | 1000 | 2.69 | 1.86 | 0.83 | 0.33 | 12908 | 236 | 93.1 |
| literata | unit | 1000 | 0.54 | 0.33 | 0.66 | 0.42 | 8244 | 223 | 94.0 |
| literata | fragment | 1000 | 2.89 | 2.08 | 1.05 | 0.50 | 17776 | 419 | 94.2 |
| literata | remap | 4000 | 3.01 | 1.67 | 0.56 | 0.38 | 14036 | 254 | 98.1 |
| literata | unit | 4000 | 0.82 | 0.72 | 0.72 | 0.48 | 9808 | 286 | 99.0 |
| literata | fragment | 4000 | 3.79 | 2.64 | 0.78 | 0.56 | 20160 | 501 | 100.1 |
| literata | remap | 16000 | 4.70 | 3.03 | 0.63 | 0.44 | 14944 | 276 | 115.9 |
| literata | unit | 16000 | 2.43 | 1.92 | 0.96 | 0.72 | 11040 | 351 | 124.7 |
| literata | fragment | 16000 | 5.81 | 3.81 | 1.22 | 0.81 | 23300 | 604 | 127.8 |
| literata | remap | 30000 | 5.95 | 4.30 | 0.59 | 0.47 | 15084 | 277 | 147.5 |
| literata | unit | 30000 | 3.67 | 2.67 | 0.94 | 0.66 | 11276 | 360 | 158.0 |
| literata | fragment | 30000 | 7.75 | 5.38 | 0.88 | 0.72 | 22824 | 597 | 161.1 |
| montserrat | remap | 250 | 2.62 | 1.81 | 0.36 | 0.22 | 10672 | 242 | 163.4 |
| montserrat | unit | 250 | 0.20 | 0.12 | 0.18 | 0.12 | 4104 | 101 | 163.4 |
| montserrat | fragment | 250 | 1.28 | 0.78 | 0.28 | 0.27 | 9400 | 241 | 163.4 |
| montserrat | remap | 1000 | 2.83 | 2.09 | 0.46 | 0.41 | 13088 | 309 | 163.4 |
| montserrat | unit | 1000 | 0.36 | 0.27 | 0.33 | 0.22 | 5336 | 149 | 163.4 |
| montserrat | fragment | 1000 | 2.05 | 1.30 | 0.47 | 0.28 | 12420 | 336 | 163.4 |
| montserrat | remap | 4000 | 3.36 | 2.16 | 0.74 | 0.39 | 14112 | 339 | 163.4 |
| montserrat | unit | 4000 | 0.82 | 0.59 | 0.46 | 0.22 | 6292 | 193 | 163.4 |
| montserrat | fragment | 4000 | 2.88 | 1.88 | 0.44 | 0.36 | 14040 | 401 | 163.4 |
| montserrat | remap | 16000 | 4.33 | 3.56 | 0.56 | 0.50 | 15068 | 375 | 163.4 |
| montserrat | unit | 16000 | 2.12 | 1.69 | 0.48 | 0.33 | 7424 | 255 | 163.4 |
| montserrat | fragment | 16000 | 4.22 | 3.31 | 0.58 | 0.38 | 16324 | 505 | 163.4 |
| montserrat | remap | 30000 | 6.30 | 4.31 | 0.81 | 0.55 | 15240 | 377 | 163.4 |
| montserrat | unit | 30000 | 5.01 | 3.27 | 0.66 | 0.25 | 7452 | 257 | 163.4 |
| montserrat | fragment | 30000 | 6.52 | 4.34 | 0.56 | 0.50 | 16392 | 502 | 163.4 |

| registered copies | positions | copies issued in step | issue s (step, wall) | issue s (step, CPU) | verify s (wall) | verify s (CPU) | decision | process peak RSS MB |
|---|---|---|---|---|---|---|---|---|
| 10 | 3484 | 10 | 3.0 | 1.4 | 0.85 | 0.27 | copy identified | 163.4 |
| 100 | 3484 | 90 | 10.5 | 5.1 | 3.18 | 2.20 | copy identified | 163.4 |
| 1000 | 3484 | 900 | 90.3 | 53.0 | 29.67 | 21.83 | copy identified | 218.0 |
| 5000 | 3484 | 4000 | 495.1 | 234.1 | 152.09 | 102.08 | copy identified | 456.9 |

