"""Build the benchmark font manifest (shield/results/font_manifest.json).

Selection is fixed before any benchmark is run and never looks at results:
* the 16 families unpacked in VFE_shield_data/fonts (Regular upright file of each);
* store families (vietfont.vn catalogue, read-only): native Vietnamese support, OFL, zip <= 3 MB,
  grouped by catalogue style into five categories, ordered by sha256(slug), first N per category;
  for families that ship OTF and TTF, the OTF (CFF) file is used when sha256(slug)[1] is odd;
* the first 2 variable store families in hash order (exercises the instancing path).
Split: dev if sha256(lower(family))[0] < 128, else held-out.
The chosen store files are unzipped (copied) into VFE_shield_data/fonts_ext/<slug>/.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

from .fonts import DATA, STORE, describe, split_of

CATALOG = STORE.parent / 'catalog.json'
OUT = Path(__file__).resolve().parents[1] / 'results' / 'font_manifest.json'
EXT = DATA / 'fonts_ext'

STYLE_TO_CAT = {
    'sans': 'sans', 'rounded': 'sans', 'condensed': 'sans',
    'serif-text': 'serif', 'display-serif': 'serif', 'slab': 'serif',
    'mono': 'mono',
    'script': 'script', 'handwriting': 'script', 'brush': 'script',
    'decorative': 'display', 'pixel': 'display', 'retro': 'display', 'blackletter': 'display', 'stencil': 'display',
}
QUOTA = {'sans': 6, 'serif': 6, 'mono': 6, 'script': 7, 'display': 8}
LOCAL = {   # the 16 pre-unpacked families: category by inspection of the specimens (documented, not tuned)
    'be-vietnam-pro': 'sans', 'crimson-pro': 'serif', 'dancing-script': 'script', 'eb-garamond': 'serif',
    'ibm-plex-mono': 'mono', 'ibm-plex-sans': 'sans', 'inter': 'sans', 'literata': 'serif', 'lora': 'serif',
    'merriweather': 'serif', 'montserrat': 'sans', 'nunito': 'sans', 'open-sans': 'sans',
    'playfair-display': 'serif', 'roboto': 'sans', 'source-serif-4': 'serif',
}


def _h(s: str) -> bytes:
    return hashlib.sha256(s.strip().lower().encode('utf-8')).digest()


def _regular(names, prefer_otf):
    fonts = [n for n in names if n.lower().endswith(('.ttf', '.otf')) and '__macosx' not in n.lower()]
    if prefer_otf and any(n.lower().endswith('.otf') for n in fonts):
        fonts = [n for n in fonts if n.lower().endswith('.otf')]
    elif any(n.lower().endswith('.ttf') for n in fonts):
        fonts = [n for n in fonts if n.lower().endswith('.ttf')]

    def score(n):
        b = n.lower().rsplit('/', 1)[-1]
        s = 0 if 'regular' in b else 4
        s += 6 if 'italic' in b or 'oblique' in b else 0
        s += 3 if any(w in b for w in ('bold', 'black', 'thin', 'light', 'medium', 'semi', 'extra', 'heavy')) else 0
        s += 1 if '[' in b else 0           # variable file names
        return (s, len(b), b)
    return sorted(fonts, key=score)[0] if fonts else None


def _licence_file(names):
    for n in names:
        b = n.lower().rsplit('/', 1)[-1]
        if b.startswith(('ofl', 'license', 'licence')) and b.endswith(('.txt', '.md', '')):
            return n
    return None


def build():
    rows = []
    for slug, cat in LOCAL.items():
        d = DATA / 'fonts' / slug / slug
        f = d / ('%s-regular.ttf' % slug)
        if not f.exists():
            cands = sorted(p for p in d.glob('*.ttf') if 'italic' not in p.name)
            f = cands[0]
        data = f.read_bytes()
        info = describe(data, f.name)
        rows.append({'slug': slug, 'family': info['family'], 'category': cat, 'source': 'local16',
                     'file': str(f.relative_to(DATA)).replace('\\', '/'), 'sha256': hashlib.sha256(data).hexdigest(),
                     'format': info['format'], 'variable': info['variable'], 'hinted': info['hinted']})
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))
    have = {r['slug'] for r in rows}
    cands = [c for c in catalog if c.get('native') and c.get('lic') == 'OFL' and c.get('zip_kb', 9e9) <= 3000
             and c['slug'] not in have and STYLE_TO_CAT.get(c.get('style'))]
    cands.sort(key=lambda c: _h(c['slug']))
    filled = {k: 0 for k in QUOTA}
    nvar = 0
    skipped = []
    for c in cands:
        cat = STYLE_TO_CAT[c['style']]
        zp = STORE / (c['slug'] + '.zip')
        if not zp.exists():
            continue
        try:
            with zipfile.ZipFile(zp) as z:
                names = z.namelist()
                pick = _regular(names, prefer_otf=bool(_h(c['slug'])[1] & 1))
                if not pick:
                    continue
                data = z.read(pick)
                info = describe(data, pick)
                want_var = info['variable'] and nvar < 2
                if info['variable'] and not want_var:
                    continue
                if not want_var and filled[cat] >= QUOTA[cat]:
                    continue
                if info['vn_coverage'] < 0.999:
                    skipped.append((c['slug'], 'vn_coverage %.3f' % info['vn_coverage']))
                    continue
                dest = EXT / c['slug']
                dest.mkdir(parents=True, exist_ok=True)
                out = dest / pick.rsplit('/', 1)[-1]
                out.write_bytes(data)
                lic = _licence_file(names)
                if lic:
                    (dest / 'LICENSE.txt').write_bytes(z.read(lic))
        except zipfile.BadZipFile as exc:
            skipped.append((c['slug'], repr(exc)))
            continue
        if want_var:
            nvar += 1
        else:
            filled[cat] += 1
        rows.append({'slug': c['slug'], 'family': c['name'], 'category': cat, 'store_style': c['style'],
                     'source': 'store', 'file': str(out.relative_to(DATA)).replace('\\', '/'),
                     'sha256': hashlib.sha256(data).hexdigest(), 'format': info['format'],
                     'variable': info['variable'], 'hinted': info['hinted'], 'licence_file': bool(lic)})
        if nvar >= 2 and all(filled[k] >= QUOTA[k] for k in QUOTA):
            break
    for r in rows:
        r['split'] = split_of(r['family'])
    man = {'rule': __doc__, 'quota': QUOTA, 'n': len(rows),
           'split_counts': {s: sum(r['split'] == s for r in rows) for s in ('dev', 'heldout')},
           'skipped': skipped, 'fonts': rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding='utf-8')
    return man


def load(split=None, category=None):
    man = json.loads(OUT.read_text(encoding='utf-8'))
    out = []
    for r in man['fonts']:
        if split and r['split'] != split:
            continue
        if category and r['category'] != category:
            continue
        r = dict(r)
        r['path'] = str(DATA / r['file'])
        out.append(r)
    return out


if __name__ == '__main__':
    m = build()
    import collections
    print(m['n'], m['split_counts'], collections.Counter((r['category'], r['split']) for r in m['fonts']))
    print(collections.Counter(r['format'] for r in m['fonts']), 'variable', sum(r['variable'] for r in m['fonts']))
    print('skipped', m['skipped'][:10])
