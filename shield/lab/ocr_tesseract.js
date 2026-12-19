// OCR harness helper: Tesseract (tesseract.js, WASM) with the Vietnamese model.
// usage: node ocr_tesseract.js <dir containing node_modules/tesseract.js> <cache dir> <langs> <out.json> <img>...
// The language model is downloaded once (free, Apache-2.0 tessdata) into <cache dir>; images never leave
// the machine.
const path = require('path');
const fs = require('fs');
const { createRequire } = require('module');

async function main() {
  const [modDir, cacheDir, langs, outPath, ...imgs] = process.argv.slice(2);
  const req = createRequire(path.join(modDir, 'package.json'));
  const Tesseract = req('tesseract.js');
  fs.mkdirSync(cacheDir, { recursive: true });
  const worker = await Tesseract.createWorker(langs.split('+'), 1, { cachePath: cacheDir, logger: () => {} });
  await worker.setParameters({ preserve_interword_spaces: '1' });
  const out = [];
  for (const img of imgs) {
    const t0 = Date.now();
    const { data } = await worker.recognize(img);
    out.push({ image: img, text: data.text, confidence: data.confidence, ms: Date.now() - t0 });
  }
  await worker.terminate();
  fs.writeFileSync(outPath, JSON.stringify(out));
}

main().catch((e) => { console.error(e && e.stack ? e.stack : e); process.exit(1); });
