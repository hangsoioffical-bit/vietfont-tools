"""Benchmark font manifest: scan OFL Vietnamese fonts, classify, split dev / held-out by family-name hash.

Sources (read-only): the 16 families already unpacked in VFE_shield_data/fonts and the vietfont.vn store
zips (VFE_dist_seo_0912c/cua-hang/tai/*.zip). Selected store families are copied (unzipped) into
VFE_shield_data/fonts_ext/; the source folder is never modified.

Split rule: dev if sha256(family name)[0] < 128 else held-out (fixed, independent of any result).
Categories come from outlines/tables (font_profiler judgements, post.isFixedPitch, OS/2 panose/class),
never from benchmark outcomes.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

DATA = Path(os.environ.get('SHIELD_DATA', r'C:/Users/Admin/Documents/VFE_shield_data'))
STORE = Path(os.environ.get('SHIELD_STORE', r'C:/Users/Admin/Documents/VFE_dist_seo_0912c/cua-hang/tai'))
VN_LOWER = ('aàáảãạăằắẳẵặâầấẩẫậeèéẻẽẹêềếểễệiìíỉĩịoòóỏõọôồốổỗộơờớởỡợuùúủũụưừứửữựyỳýỷỹỵđ'
            'bcdghklmnpqrstvx')
VN_ALL = VN_LOWER + VN_LOWER.upper() + '0123456789.,;:!?-()"\''


def split_of(family: str) -> str:
    return 'dev' if hashlib.sha256(family.strip().lower().encode('utf-8')).digest()[0] < 128 else 'heldout'


def _pick_regular(names):
    fonts = [n for n in names if n.lower().endswith(('.ttf', '.otf'))]
    if not fonts:
        return None
    def score(n):
        b = n.lower().rsplit('/', 1)[-1]
        s = 0
        if 'regular' in b: s -= 10
        if 'italic' in b: s += 5
        if any(w in b for w in ('bold', 'black', 'thin', 'light', 'medium', 'semi', 'extra')): s += 3
        return (s, len(b))
    return sorted(fonts, key=score)[0]


def describe(data: bytes, name: str) -> dict:
    from fontTools.ttLib import TTFont
    f = TTFont(io.BytesIO(data), lazy=True)
    cm = f.getBestCmap() or {}
    cover = sum(1 for c in VN_ALL if ord(c) in cm)
    os2 = f['OS/2'] if 'OS/2' in f else None
    post = f['post'] if 'post' in f else None
    lic = ' '.join(str(f['name'].getDebugName(i) or '') for i in (0, 13, 14)) if 'name' in f else ''
    hinted = 'fpgm' in f or 'prep' in f
    d = {
        'file': name, 'format': 'CFF' if 'CFF ' in f else ('CFF2' if 'CFF2' in f else 'TTF'),
        'variable': 'fvar' in f, 'hinted': hinted, 'glyphs': f['maxp'].numGlyphs,
        'vn_coverage': cover / len(VN_ALL), 'ofl': ('Open Font License' in lic) or ('OFL' in lic),
        'fixed_pitch': bool(post.isFixedPitch) if post else False,
        'panose_family': getattr(getattr(os2, 'panose', None), 'bFamilyType', 0) if os2 else 0,
        'panose_serif': getattr(getattr(os2, 'panose', None), 'bSerifStyle', 0) if os2 else 0,
        'ibm_class': (getattr(os2, 'sFamilyClass', 0) >> 8) if os2 else 0,
        'family': str(f['name'].getDebugName(16) or f['name'].getDebugName(1) or name) if 'name' in f else name,
    }
    f.close()
    return d


def categorise(d: dict, judgements: dict | None) -> str:
    j = judgements or {}
    val = lambda k: bool(j.get(k, {}).get('value'))
    if d['fixed_pitch']:
        return 'mono'
    if val('script') or d['panose_family'] == 3 or d['ibm_class'] == 10:
        return 'script'
    if val('pixel') or val('decorative') or val('distressed') or val('shadow_3d') or d['panose_family'] == 4 \
            or d['ibm_class'] == 9:
        return 'display'
    if 2 <= d['panose_serif'] <= 10 or 1 <= d['ibm_class'] <= 7:
        return 'serif'
    if 11 <= d['panose_serif'] <= 15 or d['ibm_class'] == 8:
        return 'sans'
    return 'unknown'


def scan_store(out_path: Path, limit=None):
    """Light scan of every store zip -> JSON list (no profiling)."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    zips = sorted(STORE.glob('*.zip'))[:limit]
    rows = []
    for zp in zips:
        try:
            with zipfile.ZipFile(zp) as z:
                pick = _pick_regular(z.namelist())
                if not pick:
                    continue
                info = describe(z.read(pick), pick)
                info['zip'] = zp.name
                info['native_vn'] = not any('-vn/' in n or n.split('/')[0].endswith('-vn') for n in z.namelist())
                rows.append(info)
        except Exception as exc:     # report, never hide
            rows.append({'zip': zp.name, 'error': repr(exc)[:200]})
    out_path.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding='utf-8')
    return rows


if __name__ == '__main__':
    scan_store(Path(sys.argv[1]))


# Fonts that were looked at during development of the fragmentation rules (before the split existed).
# They fall in the held-out split by the hash rule; results are reported with and without them.
PROBE_FONTS = {'lora', 'roboto', 'eb-garamond'}


def cached_source(path, **kw):
    """load_font with an on-disk cache of variable-font instances (VFE_shield_data/cache/inst)."""
    from shield.core.intake import load_font
    data = Path(path).read_bytes()
    key = hashlib.sha256(data + json.dumps(kw, sort_keys=True, default=str).encode()).hexdigest()[:24]
    cdir = DATA / 'cache' / 'inst'
    cdir.mkdir(parents=True, exist_ok=True)
    cf = cdir / (key + '.ttf')
    meta = cdir / (key + '.json')
    if cf.exists() and meta.exists():
        src = load_font(cf.read_bytes(), licence_ack=True, **kw)
        src.warnings = json.loads(meta.read_text(encoding='utf-8')) + src.warnings
        return src
    src = load_font(data, licence_ack=True, **kw)
    if src.variable_instance:
        cf.write_bytes(src.data)
        meta.write_text(json.dumps(src.warnings), encoding='utf-8')
    return src
