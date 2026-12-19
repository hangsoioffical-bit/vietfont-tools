"""Decoupled pre-parse container, raw-table, and composite DAG input safety guards.

Validates untrusted font containers (SFNT, TTC, WOFF, WOFF2), raw table counts/bounds, orphan
variation tables, cmap format 12/13 ranges, CFF charstring lengths, and TrueType composite DAG
acyclicity / subtree depth before glyph parsers run — while preserving clean TrueType hinting on
exported fonts.
"""
from __future__ import annotations

import io
import struct

MIN_FONTTOOLS = (4, 60, 2)     # CVE-2025-66034 (varLib designspace) fixed in 4.60.2+

_COMMON = (
    'head', 'hhea', 'maxp', 'OS/2', 'hmtx', 'cmap', 'name', 'post',
    'GSUB', 'GPOS', 'GDEF', 'STAT', 'BASE', 'kern', 'vhea', 'vmtx', 'meta',
)
ALLOWED_GLYF = frozenset(_COMMON + ('glyf', 'loca', 'gasp'))
ALLOWED_CFF = frozenset(_COMMON + ('CFF ', 'VORG'))

MAX_TABLES = 64
MAX_OPENED = 96 * 1024 * 1024
MAX_TTC_FONTS = 64
MAX_NAME_RECORDS = 4096
MAX_GLYPH_POINTS = 60000
MAX_GLYPH_CONTOURS = 20000
MAX_GLYPH_COMPONENTS = 256
MAX_COMPOSITE_DEPTH = 32
MAX_CHARSTRING = 512 * 1024
MAX_CMAP_SUBTABLES = 64
MAX_CMAP_CODES = 0x110000
VARIATION_NEEDS_FVAR = ('gvar', 'cvar')
_ADVICE = ' Hãy tải lại font từ nguồn gốc, hoặc mở bằng FontForge rồi xuất lại thành TTF / OTF.'

# Core tables that must never appear twice in one SFNT directory (DSIG may appear twice in real ADF fonts).
_MUST_BE_UNIQUE = ALLOWED_GLYF | ALLOWED_CFF | frozenset(('CFF2', 'fvar', 'gvar', 'cvar', 'avar', 'HVAR', 'VVAR', 'MVAR'))


class FontRejected(ValueError):
    """An uploaded or input font file VFE refuses to open, with a user-readable Vietnamese message."""


def _reject(text):
    raise FontRejected(text + _ADVICE)


def _walk_glyph(data):
    """Validate one glyph's raw `glyf` record -> (kind, instruction offset, instruction length, flag offsets)."""
    n = len(data)
    if n == 0:
        return 'empty', 0, 0, ()
    if n < 10:
        raise ValueError('glyph record shorter than its header')
    nc = struct.unpack_from('>h', data, 0)[0]
    if nc >= 0:
        i = 10 + 2 * nc
        if nc == 0 and n < i + 2:
            return 'simple', n, 0, ()
        if i + 2 > n:
            raise ValueError('glyph contour list runs past the record')
        ilen = (data[i] << 8) | data[i + 1]
        if i + 2 + ilen > n:
            raise ValueError('glyph instructions run past the record')
        return 'simple', i, ilen, ()
    i = 10
    flagged = []
    for _ in range(65536):
        if i + 4 > n:
            raise ValueError('composite glyph runs past the record')
        flags = (data[i] << 8) | data[i + 1]
        if flags & 0x0100:
            flagged.append(i)
        i += 4
        i += 4 if flags & 0x0001 else 2
        if flags & 0x0008:
            i += 2
        elif flags & 0x0040:
            i += 4
        elif flags & 0x0080:
            i += 8
        if i > n:
            raise ValueError('composite glyph runs past the record')
        if not flags & 0x0020:
            break
    else:
        raise ValueError('composite glyph has too many components')
    ilen = 0
    if flagged and i + 2 <= n:
        ilen = min((data[i] << 8) | data[i + 1], n - i - 2)
    return 'composite', i, ilen, tuple(flagged)


def _check_directory(raw, base, shared=False):
    n = len(raw)
    if base + 12 > n:
        _reject('File font bị cắt cụt: thiếu phần đầu.')
    num = struct.unpack_from('>H', raw, base + 4)[0]
    if not 1 <= num <= MAX_TABLES:
        _reject('Phần mục lục của font khai %d bảng (font thật chỉ có vài chục): file hỏng hoặc đã bị sửa.' % num)
    end = base + 12 + 16 * num
    if end > n:
        _reject('Phần mục lục của font dài hơn chính file: file tải về bị thiếu.')
    seen = set()
    spans = []
    for k in range(num):
        tag, _sum, off, length = struct.unpack_from('>4sLLL', raw, base + 12 + 16 * k)
        if any(c < 0x20 or c > 0x7E for c in tag):
            _reject('Mục lục của font có tên bảng không hợp lệ: file hỏng hoặc không phải font.')
        name = tag.decode('ascii')
        if tag in seen and name in _MUST_BE_UNIQUE:
            _reject('Mục lục của font khai bảng %s hai lần: file hỏng hoặc đã bị sửa.' % name.strip())
        seen.add(tag)
        if off + length > n:
            _reject('Bảng %s nằm vượt quá cuối file: file tải về bị thiếu hoặc hỏng.' % name.strip())
        if length and (off < 12 or (not shared and off < end)):
            _reject('Bảng %s đè lên phần mục lục của font: file hỏng hoặc đã bị sửa.' % name.strip())
        if length:
            spans.append((off, off + length, name.strip()))
    notes = []
    spans.sort()
    for (a0, a1, an), (b0, b1, bn) in zip(spans, spans[1:]):
        if b0 < a1 and (a0, a1) != (b0, b1):
            notes.append('Hai bảng %s và %s trong file gốc khai đè lên nhau (lỗi của công cụ tạo font cũ). '
                         'VFE vẫn đọc được và ghi lại file mới đúng chuẩn.' % (an, bn))
            break
    return notes


def _check_ttc(raw):
    n = len(raw)
    if n < 12:
        _reject('File TTC bị cắt cụt.')
    num = struct.unpack_from('>L', raw, 8)[0]
    if not 1 <= num <= MAX_TTC_FONTS or 12 + 4 * num > n:
        _reject('File TTC khai %d font: file hỏng hoặc đã bị sửa.' % num)
    for off in struct.unpack_from('>%dL' % num, raw, 12):
        if off + 12 > n:
            _reject('File TTC trỏ tới font nằm ngoài file: file tải về bị thiếu.')
        _check_directory(raw, off, shared=True)
    return []


def _check_woff(raw):
    import zlib
    n = len(raw)
    if n < 44:
        _reject('File WOFF bị cắt cụt.')
    num = struct.unpack_from('>H', raw, 12)[0]
    total = struct.unpack_from('>L', raw, 16)[0]
    if not 1 <= num <= MAX_TABLES or 44 + 20 * num > n:
        _reject('Phần mục lục của file WOFF khai %d bảng: file hỏng hoặc đã bị sửa.' % num)
    if total > MAX_OPENED:
        _reject('File WOFF khai kích thước sau khi mở là %d MB, quá lớn.' % (total >> 20))
    seen = set()
    opened = 0
    for k in range(num):
        tag, off, comp, orig, _sum = struct.unpack_from('>4sLLLL', raw, 44 + 20 * k)
        name = tag.decode('latin-1').strip()
        if tag in seen:
            _reject('Mục lục của file WOFF khai bảng %s hai lần.' % name)
        seen.add(tag)
        if off + comp > n or comp > orig:
            _reject('Bảng %s trong file WOFF nằm ngoài file hoặc khai sai kích thước.' % name)
        opened += orig
        if opened > MAX_OPENED:
            _reject('File WOFF mở ra lớn hơn %d MB.' % (MAX_OPENED >> 20))
        if comp < orig:
            d = zlib.decompressobj()
            try:
                got = d.decompress(bytes(raw[off:off + comp]), orig + 1)
            except zlib.error:
                _reject('Bảng %s trong file WOFF không giải nén được: file hỏng.' % name)
            if len(got) != orig or d.unconsumed_tail:
                _reject('Bảng %s trong file WOFF giải nén ra khác kích thước đã khai: file hỏng hoặc đã bị sửa.' % name)


def _base128(raw, i):
    value = 0
    for k in range(5):
        if i >= len(raw):
            _reject('File WOFF2 bị cắt cụt.')
        b = raw[i]
        i += 1
        if k == 0 and b == 0x80:
            _reject('Mục lục của file WOFF2 không hợp lệ.')
        if value & 0xFE000000:
            _reject('Mục lục của file WOFF2 không hợp lệ.')
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            return value, i
    _reject('Mục lục của file WOFF2 không hợp lệ.')


def _check_woff2(raw):
    n = len(raw)
    if n < 48:
        _reject('File WOFF2 bị cắt cụt.')
    flavor = bytes(raw[4:8])
    num = struct.unpack_from('>H', raw, 12)[0]
    total, comp = struct.unpack_from('>LL', raw, 16)
    if flavor == b'ttcf':
        _reject('File WOFF2 chứa nhiều font (collection) chưa được hỗ trợ.')
    if not 1 <= num <= MAX_TABLES:
        _reject('Phần mục lục của file WOFF2 khai %d bảng: file hỏng hoặc đã bị sửa.' % num)
    if total > MAX_OPENED or comp > n:
        _reject('File WOFF2 khai kích thước không hợp lệ (mở ra %d MB).' % (total >> 20))
    i = 48
    stream = 0
    for _ in range(num):
        if i >= n:
            _reject('File WOFF2 bị cắt cụt.')
        flags = raw[i]
        i += 1
        index = flags & 0x3F
        if index == 0x3F:
            i += 4
        orig, i = _base128(raw, i)
        length = orig
        version = flags >> 6
        if (index in (10, 11) and version == 0) or (index not in (10, 11) and version != 0):
            length, i = _base128(raw, i)
        stream += length
        if orig > MAX_OPENED or stream > MAX_OPENED:
            _reject('File WOFF2 mở ra lớn hơn %d MB.' % (MAX_OPENED >> 20))
    if i + comp > n:
        _reject('File WOFF2 bị cắt cụt: thiếu dữ liệu nén.')
    try:
        import brotli
        dec = brotli.Decompressor()
        if not (hasattr(dec, 'can_accept_more_data') and hasattr(dec, 'is_finished')):
            return
    except Exception:
        return
    try:
        got = len(dec.process(bytes(raw[i:i + comp]), output_buffer_limit=stream + 1))
        while got <= stream and not dec.is_finished() and not dec.can_accept_more_data():
            got += len(dec.process(b'', output_buffer_limit=stream + 1 - got))
    except TypeError:
        return
    except brotli.error:
        _reject('Dữ liệu nén của file WOFF2 không giải nén được: file hỏng.')
    if got > stream:
        _reject('File WOFF2 giải nén ra lớn hơn kích thước đã khai: file hỏng hoặc đã bị sửa.')


def check_container(raw):
    """Validate raw container structure before any font parser reads it."""
    if not isinstance(raw, (bytes, bytearray, memoryview)) or len(raw) < 12:
        return []
    magic = bytes(raw[:4])
    if magic == b'ttcf':
        return _check_ttc(raw) or []
    if magic == b'wOFF':
        _check_woff(raw)
    elif magic == b'wOF2':
        _check_woff2(raw)
    elif magic in (b'\x00\x01\x00\x00', b'true', b'OTTO'):
        return _check_directory(raw, 0)
    return []


def _check_cmap(data):
    n = len(data)
    if n < 4:
        return
    num = struct.unpack_from('>H', data, 2)[0]
    if num > MAX_CMAP_SUBTABLES or 4 + 8 * num > n:
        _reject('Bảng mã ký tự (cmap) của font khai %d bảng con: file hỏng hoặc đã bị sửa.' % num)
    done = set()
    for k in range(num):
        off = struct.unpack_from('>L', data, 8 + 8 * k)[0]
        if off in done:
            continue
        done.add(off)
        if off + 2 > n:
            _reject('Bảng mã ký tự (cmap) của font trỏ ra ngoài dữ liệu: file hỏng.')
        fmt = struct.unpack_from('>H', data, off)[0]
        if fmt in (12, 13):
            if off + 16 > n:
                _reject('Bảng mã ký tự (cmap) của font bị cắt cụt.')
            groups = struct.unpack_from('>L', data, off + 12)[0]
            if off + 16 + 12 * groups > n:
                _reject('Bảng mã ký tự (cmap) của font khai nhiều nhóm hơn dữ liệu có: file hỏng.')
            covered = 0
            for g in range(groups):
                start, end, _gid = struct.unpack_from('>LLL', data, off + 16 + 12 * g)
                if end < start:
                    _reject('Bảng mã ký tự (cmap) của font khai dải ký tự chạy ngược: file hỏng hoặc đã bị sửa.')
                covered += end - start + 1
                if covered > MAX_CMAP_CODES:
                    _reject('Bảng mã ký tự (cmap) của font khai quá nhiều ký tự: file hỏng hoặc đã bị sửa.')


def _raw(font, tag):
    reader = getattr(font, 'reader', None)
    if reader is None or tag not in reader:
        return None
    try:
        return reader[tag]
    except Exception:
        return None


def _loca_offsets(font):
    """Read glyph offsets from raw `loca` and `head` bytes without binding glyph names prematurely."""
    loca, head = _raw(font, 'loca'), _raw(font, 'head')
    if loca is None or head is None or len(head) < 52:
        try:
            return list(font['loca'].locations)
        except Exception:
            return []
    if struct.unpack_from('>h', head, 50)[0]:
        return list(struct.unpack('>%dL' % (len(loca) // 4), loca[:len(loca) // 4 * 4]))
    return [2 * v for v in struct.unpack('>%dH' % (len(loca) // 2), loca[:len(loca) // 2 * 2])]


def _biggest_charstring(font):
    data = _raw(font, 'CFF ')
    if data is None or len(data) < 4:
        return 0
    try:
        def index(at):
            count = struct.unpack_from('>H', data, at)[0]
            if not count:
                return [], at + 2
            size = data[at + 2]
            if not 1 <= size <= 4:
                raise ValueError
            offs = [int.from_bytes(data[at + 3 + size * k: at + 3 + size * (k + 1)], 'big') for k in range(count + 1)]
            base = at + 3 + size * (count + 1) - 1
            if offs[0] != 1 or any(b < a for a, b in zip(offs, offs[1:])) or base + offs[-1] > len(data):
                raise ValueError
            return [(base + a, base + b) for a, b in zip(offs, offs[1:])], base + offs[-1]

        at = data[2]
        _names, at = index(at)
        tops, at = index(at)
        if not tops:
            return 0
        top = data[tops[0][0]:tops[0][1]]
        stack = []
        i = 0
        cs_off = None
        while i < len(top):
            b = top[i]
            if b <= 21:
                if b == 12:
                    i += 1
                elif b == 17 and stack:
                    cs_off = stack[-1]
                stack = []
                i += 1
            elif b == 28:
                stack.append(int.from_bytes(top[i + 1:i + 3], 'big', signed=True))
                i += 3
            elif b == 29:
                stack.append(int.from_bytes(top[i + 1:i + 5], 'big', signed=True))
                i += 5
            elif b == 30:
                i += 1
                while i < len(top) and (top[i] & 0x0F) != 0x0F and (top[i] >> 4) != 0x0F:
                    i += 1
                i += 1
                stack.append(0)
            elif 32 <= b <= 246:
                stack.append(b - 139)
                i += 1
            elif 247 <= b <= 250:
                stack.append((b - 247) * 256 + top[i + 1] + 108)
                i += 2
            elif 251 <= b <= 254:
                stack.append(-(b - 251) * 256 - top[i + 1] - 108)
                i += 2
            else:
                i += 1
        if cs_off is None or not 0 < cs_off < len(data):
            return 0
        items, _ = index(cs_off)
        return max((b - a for a, b in items), default=0)
    except (ValueError, IndexError, struct.error):
        return 0


def check_font(font):
    """Validate raw tables of an opened (possibly lazy) TTFont before full table decompilation."""
    tags = set(font.keys())
    if 'fvar' not in tags:
        orphan = [t for t in VARIATION_NEEDS_FVAR if t in tags]
        if orphan:
            _reject('Font có dữ liệu biến thiên (%s) nhưng thiếu bảng fvar: file hỏng hoặc đã bị sửa. '
                    'Hãy dùng bản tĩnh (static) của font.' % ', '.join(orphan))
    cmap = _raw(font, 'cmap')
    if cmap is not None:
        _check_cmap(cmap)
    name = _raw(font, 'name')
    if name is not None and len(name) >= 6:
        count = struct.unpack_from('>H', name, 2)[0]
        if count > MAX_NAME_RECORDS or 6 + 12 * count > len(name):
            _reject('Bảng tên (name) của font khai %d dòng: file hỏng hoặc đã bị sửa.' % count)
    glyf = _raw(font, 'glyf') if 'glyf' in tags else None
    if glyf is not None and 'loca' in tags:
        locs = _loca_offsets(font)
        size = len(glyf)
        for i in range(len(locs) - 1):
            a, b = int(locs[i]), int(locs[i + 1])
            if b <= a or b > size or b - a < 10:
                continue
            nc = struct.unpack_from('>h', glyf, a)[0]
            if nc > MAX_GLYPH_CONTOURS:
                _reject('Một glyph của font khai %d nét kín, quá nhiều để là chữ thật: file hỏng hoặc đã bị sửa.' % nc)
            if nc > 0 and a + 10 + 2 * nc <= b:
                points = struct.unpack_from('>H', glyf, a + 8 + 2 * nc)[0] + 1
                if points > MAX_GLYPH_POINTS:
                    _reject('Một glyph của font có %d điểm, quá nhiều để VFE dựng dấu.' % points)
            elif nc < 0:
                try:
                    _walk_glyph(glyf[a:b])
                except ValueError:
                    continue
                comps = 0
                j = a + 10
                while j + 4 <= b:
                    flags = (glyf[j] << 8) | glyf[j + 1]
                    comps += 1
                    j += 4 + (4 if flags & 0x0001 else 2) + (2 if flags & 0x0008 else 4 if flags & 0x0040 else 8 if flags & 0x0080 else 0)
                    if not flags & 0x0020:
                        break
                if comps > MAX_GLYPH_COMPONENTS:
                    _reject('Một glyph ghép của font gọi %d glyph con, quá nhiều: file hỏng hoặc đã bị sửa.' % comps)
    if 'CFF ' in tags and 'glyf' not in tags:
        biggest = _biggest_charstring(font)
        if biggest > MAX_CHARSTRING:
            _reject('Một glyph của font dài %d KB, quá lớn để VFE dựng dấu.' % (biggest >> 10))


def check_glyf_composites(font, max_depth=MAX_COMPOSITE_DEPTH):
    """Verify TrueType `glyf` composite DAG acyclicity, valid component references, and exact subtree depth <= max_depth."""
    glyf = font['glyf']
    order_list = font.getGlyphOrder()
    order = set(order_list)
    heights = {}

    def visit(name, stack, depth):
        if depth > max_depth or name in stack:
            raise ValueError('Font có glyph composite lồng vòng lặp hoặc vượt độ sâu an toàn.')
        if name not in order:
            raise ValueError('Font có tham chiếu glyph composite không tồn tại.')
        if name in heights:
            if depth + heights[name] > max_depth:
                raise ValueError('Font có glyph composite lồng vòng lặp hoặc vượt độ sâu an toàn.')
            return heights[name]
        try:
            g = glyf[name]
            comps = [comp.glyphName for comp in g.components] if g.isComposite() else ()
        except Exception as exc:
            raise ValueError('Font có tham chiếu glyph composite không tồn tại.') from exc
        sub_h = 0
        if comps:
            nxt = stack | {name}
            for cname in comps:
                sub_h = max(sub_h, 1 + visit(cname, nxt, depth + 1))
            if depth + sub_h > max_depth:
                raise ValueError('Font có glyph composite lồng vòng lặp hoặc vượt độ sâu an toàn.')
        heights[name] = sub_h
        return sub_h

    for gname in order_list:
        visit(gname, frozenset(), 0)


def check_file(path):
    """Run `check_container` + `check_font` on a file path. Raises FontRejected; returns container notes."""
    from fontTools.ttLib import TTFont
    with open(path, 'rb') as fh:
        raw = fh.read()
    notes = check_container(raw)
    if bytes(raw[:4]) in (b'\x00\x01\x00\x00', b'true', b'OTTO'):
        with TTFont(io.BytesIO(raw), lazy=True) as font:
            check_font(font)
    return notes


def is_parse_error(exc):
    """True for the errors a damaged font raises inside a parser. A TypeError, AttributeError, NameError...
    is a bug in VFE, not in the user's file: callers let those through so they are reported as engine errors."""
    import zlib
    from fontTools.ttLib import TTLibError
    kinds = (TTLibError, struct.error, KeyError, IndexError, AssertionError, OverflowError, EOFError,
             RecursionError, zlib.error)
    try:
        import brotli
        kinds += (brotli.error,)
    except Exception:
        pass
    return isinstance(exc, kinds)


def unreadable(exc):
    """Translate a low-level parser error (KeyError, struct.error, TTLibError...) into a Vietnamese FontRejected."""
    from fontTools.ttLib import TTLibError
    table = ''
    if isinstance(exc, KeyError) and exc.args and isinstance(exc.args[0], str) and len(exc.args[0]) <= 8:
        table = exc.args[0].strip()
    kind = type(exc).__name__
    if table:
        text = 'Không đọc được file font này: thiếu hoặc hỏng bảng %s.' % table
    elif isinstance(exc, (TTLibError, struct.error, AssertionError, IndexError, OverflowError, EOFError)):
        text = 'Không đọc được file font này: dữ liệu bên trong bị hỏng hoặc khai sai kích thước (%s).' % kind
    elif isinstance(exc, RecursionError):
        text = 'Không đọc được file font này: dữ liệu lồng nhau quá sâu.'
    else:
        text = 'Không đọc được file font này: dữ liệu bị hỏng (%s).' % kind
    return FontRejected(text + _ADVICE)


def require_fonttools():
    """Ensure installed fontTools is at least MIN_FONTTOOLS."""
    import re
    import fontTools
    got = tuple(int(x) for x in re.findall(r'\d+', fontTools.version)[:3])
    if got < MIN_FONTTOOLS:
        raise RuntimeError('fontTools %s quá cũ: cần từ %s trở lên (bản vá an toàn).'
                           % (fontTools.version, '.'.join(map(str, MIN_FONTTOOLS))))
