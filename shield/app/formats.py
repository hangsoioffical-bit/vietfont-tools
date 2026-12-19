"""Upload validation and structure audit for existing documents (TXT, PDF, DOCX, PPTX).

Shield's engine writes NEW pages from text: it cannot protect the vector content of an existing PDF in place
(KNOWN-LIMITATIONS §2). So an uploaded document is audited first, and only a document whose whole content is
text that Shield can set again is accepted. Anything Shield would lose or alter (images, tables, vector
drawings, equations, text boxes, charts, form fields, scripts, tracked changes, unsupported list styles, text in
headers or footers) is listed and the document is REFUSED - never silently dropped, never turned into an image.

An accepted document is re-typeset: the protected output keeps the text and its paragraph order, not the
original page layout, fonts, sizes or bold/italic. The UI says so and shows the extracted paragraphs for the
user to confirm before anything is protected.

These functions run inside the job worker (a child process with a wall-clock watchdog and a memory cap), never
in the HTTP server process: parsers of untrusted files (MuPDF, lxml via python-docx / python-pptx) are a risk
surface of their own.
"""
from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path

from . import config

_PATH_OPS = re.compile(rb'(?<![A-Za-z])(?:m|re)(?![A-Za-z*])')   # PDF path starts: moveto, rectangle
QUICK_PATHS = 2000
MATH_FONT_RX = re.compile(r'(math|cmmi|cmsy|cmex|msbm|msam|stix|mt ?extra|symbol|euclid|mathtime|esint)', re.I)


class Refused(Exception):
    """The upload cannot be processed safely; `reasons` lists why (shown to the user)."""

    def __init__(self, reasons, **info):
        super().__init__('; '.join(reasons))
        self.reasons = list(reasons)
        self.info = info


# ------------------------------------------------------------------------------------------------ sniffing
def sniff(data: bytes, filename: str = '') -> str:
    head = data[:8]
    if head.startswith(b'%PDF-'):
        return 'pdf'
    if head.startswith(b'PK\x03\x04'):
        import io
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = set(z.namelist()[:config.MAX_ZIP_ENTRIES + 1])
        except zipfile.BadZipFile:
            return 'unknown'
        if 'word/document.xml' in names:
            return 'docx'
        if 'ppt/presentation.xml' in names:
            return 'pptx'
        return 'zip'
    if head[:4] in (b'\x00\x01\x00\x00', b'OTTO', b'true', b'wOFF', b'wOF2', b'ttcf'):
        return 'font'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'png'
    if head[:3] == b'\xff\xd8\xff':
        return 'jpeg'
    if b'\x00' not in data[:4096]:
        try:
            data[:65536].decode('utf-8')
            return 'text'
        except UnicodeDecodeError:
            pass
    return 'unknown'


def zip_guard(path: Path):
    """Decompression-bomb and structure guard for OOXML containers (checked before any XML is parsed)."""
    reasons = []
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise Refused(['tệp không phải ZIP/OOXML hợp lệ'])
    with z:
        infos = z.infolist()
        if len(infos) > config.MAX_ZIP_ENTRIES:
            reasons.append('quá nhiều phần trong tệp (%d)' % len(infos))
        total = 0
        for i in infos:
            total += i.file_size
            n = i.filename
            if n.startswith('/') or '..' in n.split('/') or '\\' in n:
                reasons.append('đường dẫn bất thường trong tệp: %s' % n[:60])
            if i.compress_size and i.file_size / max(i.compress_size, 1) > config.MAX_ZIP_RATIO and i.file_size > 1_000_000:
                reasons.append('phần %s nén bất thường (nghi bom giải nén)' % n[:60])
            low = n.lower()
            printer = re.fullmatch(r'(word|ppt)/printersettings/printersettings\d+\.bin', low)   # written by Office itself
            if ('vbaproject' in low or low.endswith(('.exe', '.dll', '.js', '.vbs', '.vba')) or
                    (low.endswith('.bin') and not printer)):
                reasons.append('tệp chứa macro / mã nhúng (%s)' % n[:60])
            if low.startswith(('word/embeddings/', 'ppt/embeddings/', 'word/activex/', 'ppt/activex/')):
                reasons.append('tệp chứa đối tượng nhúng (%s)' % n[:60])
        if total > config.MAX_ZIP_UNCOMPRESSED:
            reasons.append('dung lượng giải nén quá lớn (%d MB)' % (total // 1_000_000))
    if reasons:
        raise Refused(sorted(set(reasons))[:12])


# ------------------------------------------------------------------------------------------------ text helpers
_WS = re.compile(r'[ \t  -   　]+')


def clean(s: str) -> str:
    s = unicodedata.normalize('NFC', s.replace('­', ''))
    s = ''.join(ch for ch in s if ch in '\n\t' or unicodedata.category(ch)[0] != 'C' or ch in '​⁠')
    return _WS.sub(' ', s).strip()


def _finish(paras, kind, info, notes, reasons):
    paras = [p for p in (clean(x) for x in paras) if p]
    chars = sum(len(p) for p in paras)
    if not paras:
        reasons.append('không tìm thấy văn bản để bảo vệ')
    if chars > config.MAX_TEXT_CHARS:
        reasons.append('văn bản dài %d ký tự, vượt giới hạn %d của bản xem thử' % (chars, config.MAX_TEXT_CHARS))
    words = sum(len(p.split()) for p in paras)
    out = dict(info, kind=kind, paragraphs=paras, chars=chars, words=words, notes=notes,
               reasons=reasons, supported=not reasons)
    return out


def audit_text(path: Path):
    raw = path.read_bytes()
    if raw.startswith(b'\xef\xbb\xbf'):
        raw = raw[3:]
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        raise Refused(['tệp văn bản phải mã hoá UTF-8'])
    pars = [p.strip() for p in text.replace('\r\n', '\n').replace('\r', '\n').split('\n\n')]
    return _finish([p.replace('\n', ' ') for p in pars], 'text', {}, [], [])


# ------------------------------------------------------------------------------------------------ PDF
def audit_pdf(path: Path):
    import pymupdf
    reasons, notes = [], []
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:
        raise Refused(['PDF không đọc được (%s)' % type(exc).__name__])
    with doc:
        if doc.needs_pass or doc.is_encrypted:
            raise Refused(['PDF có mật khẩu hoặc mã hoá'])
        n = doc.page_count
        if n > config.MAX_PDF_PAGES:
            raise Refused(['PDF có %d trang, giới hạn %d' % (n, config.MAX_PDF_PAGES)])
        try:
            if doc.embfile_count():
                reasons.append('PDF có tệp đính kèm nhúng')
        except Exception:
            pass
        try:
            if doc.is_form_pdf:
                reasons.append('PDF có trường biểu mẫu (form)')
        except Exception:
            pass
        try:
            names = ' '.join(doc.xref_get_keys(doc.pdf_catalog()))
            if 'OpenAction' in names or 'AA' in names.split():
                reasons.append('PDF có hành động tự chạy (OpenAction / JavaScript)')
        except Exception:
            pass
        fonts, math_fonts, images, drawings, annots, links, paras = set(), set(), 0, 0, 0, 0, []
        dropped_numbers = 0
        for page in doc:
            # refused already (a picture, drawings, a formula): the rest of the file changes nothing, so stop.
            # A crafted file with thousands of paths on 300 pages took ~630 s here (redteam1 T8).
            if images or drawings > 6 or math_fonts:
                notes.append('dừng đọc ở trang %d: tài liệu đã không xử lý được' % (page.number + 1))
                break
            for f in page.get_fonts(full=False):
                nm = re.sub(r'^[A-Z]{6}\+', '', str(f[3] or ''))
                if nm:
                    fonts.add(nm)
                    if MATH_FONT_RX.search(nm):
                        math_fonts.add(nm)
            images += len(page.get_images(full=False))
            # a rough count of path starts in the raw content first: get_drawings() on a page of 100k paths is the
            # slow part. Only a page far over the limit skips it (text strings can look like operators: no refusal
            # comes from this count alone below QUICK_PATHS)
            try:
                quick = len(_PATH_OPS.findall(page.read_contents() or b''))
            except Exception:
                quick = 0
            if quick > QUICK_PATHS:
                drawings += quick
            else:
                drawings += len(page.get_drawings())
            annots += sum(1 for _ in page.annots())
            links += len(page.get_links())
            blocks = page.get_text('blocks', sort=True)
            for b in blocks:
                if b[6] != 0:          # image block
                    continue
                txt = b[4].replace('\n', ' ').strip()
                if re.fullmatch(r'[\d\s./\-–]{1,7}', txt):
                    dropped_numbers += 1   # bare page numbers
                    continue
                if txt:
                    paras.append(txt)
        if images:
            reasons.append('PDF có %d hình ảnh: Shield không giữ được hình, nên không xử lý (không đổi tài liệu thành ảnh)' % images)
        if drawings > 6:
            reasons.append('PDF có %d nét vẽ / khung (bảng, biểu đồ, đường kẻ): không giữ được trong bản bảo vệ' % drawings)
        if math_fonts:
            reasons.append('PDF có công thức toán (font %s)' % ', '.join(sorted(math_fonts)[:4]))
        if annots:
            notes.append('%d chú thích (annotation) sẽ không có trong bản bảo vệ' % annots)
        if links:
            notes.append('%d liên kết sẽ không bấm được trong bản bảo vệ' % links)
        if dropped_numbers:
            notes.append('bỏ %d dòng chỉ có số trang' % dropped_numbers)
        if not paras and images:
            reasons.append('PDF dạng ảnh quét, không có lớp chữ')
        info = {'pages': n, 'fonts': sorted(fonts)[:20], 'images': images, 'drawings': drawings}
    return _finish(paras, 'pdf', info, notes, reasons)


# ------------------------------------------------------------------------------------------------ DOCX
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def _numbering(docx_doc):
    """numId -> ilvl -> (numFmt, lvlText) from numbering.xml (only what we render)."""
    try:
        part = docx_doc.part.numbering_part
    except Exception:
        return {}
    root = part.element
    absn = {}
    for an in root.findall(W + 'abstractNum'):
        aid = an.get(W + 'abstractNumId')
        lv = {}
        for l in an.findall(W + 'lvl'):
            fmt = l.find(W + 'numFmt')
            txt = l.find(W + 'lvlText')
            lv[l.get(W + 'ilvl')] = (fmt.get(W + 'val') if fmt is not None else 'decimal',
                                     txt.get(W + 'val') if txt is not None else '%1.')
        absn[aid] = lv
    out = {}
    for num in root.findall(W + 'num'):
        a = num.find(W + 'abstractNumId')
        if a is not None:
            out[num.get(W + 'numId')] = absn.get(a.get(W + 'val'), {})
    return out


_WNS = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
_ANS = '{http://schemas.openxmlformats.org/drawingml/2006/main}'


def _docx_para_text(p_el, reasons):
    """Every character the reader sees in a w:p, in document order: runs inside hyperlinks, smart tags and simple
    containers included (python-docx's p.runs skips those). Hidden text, symbol-font glyphs and complex fields are
    refused rather than guessed."""
    out = []
    for el in p_el.iter():
        tag = el.tag
        if tag == _WNS + 't':
            r = el.getparent()
            while r is not None and r.tag != _WNS + 'r':
                r = r.getparent()
            rpr = r.find(_WNS + 'rPr') if r is not None else None
            if rpr is not None and (rpr.find(_WNS + 'vanish') is not None or rpr.find(_WNS + 'webHidden') is not None):
                v = rpr.find(_WNS + 'vanish')
                if v is None or v.get(_WNS + 'val') not in ('0', 'false'):
                    reasons.append('DOCX có chữ ẩn (hidden text)')
                    continue
            out.append(el.text or '')
        elif tag in (_WNS + 'tab', _WNS + 'br', _WNS + 'cr'):
            out.append(' ')
        elif tag == _WNS + 'noBreakHyphen':
            out.append('-')
        elif tag == _WNS + 'sym':
            reasons.append('DOCX có ký hiệu từ font Symbol/Wingdings')
        elif tag in (_WNS + 'fldChar', _WNS + 'instrText'):
            reasons.append('DOCX có trường tự động (field)')
    return ''.join(out)


def _pptx_para_text(p_el):
    """Text of an a:p: runs, field text (slide number, date) and line breaks as spaces."""
    out = []
    for el in p_el:
        if el.tag in (_ANS + 'r', _ANS + 'fld'):
            t = el.find(_ANS + 't')
            out.append(t.text or '' if t is not None else '')
        elif el.tag == _ANS + 'br':
            out.append(' ')
    return ''.join(out)


def audit_docx(path: Path):
    zip_guard(path)
    import docx
    reasons, notes = [], []
    try:
        d = docx.Document(str(path))
    except Exception as exc:
        raise Refused(['DOCX không đọc được (%s)' % type(exc).__name__])
    body = d.element.body
    xml = body.xml
    checks = [('w:tbl', 'bảng'), ('w:drawing', 'hình / biểu đồ'), ('w:pict', 'hình / hộp chữ cũ'),
              ('m:oMath', 'công thức toán'), ('w:txbxContent', 'hộp chữ (text box)'), ('w:object', 'đối tượng nhúng'),
              ('w:ins ', 'thay đổi đang theo dõi (track changes)'), ('w:del ', 'thay đổi đang theo dõi (track changes)'),
              ('w:moveFrom', 'thay đổi đang theo dõi (track changes)'), ('w:moveTo', 'thay đổi đang theo dõi (track changes)'),
              ('w:fldSimple', 'trường tự động (field)'), ('w:sdt>', 'khối nội dung có điều kiện (content control)'),
              ('w:footnoteReference', 'chú thích cuối trang'), ('w:endnoteReference', 'chú thích cuối tài liệu'),
              ('w:commentReference', 'bình luận')]
    for tag, label in checks:
        if '<' + tag in xml:
            reasons.append('DOCX có %s' % label)
    # hidden text can also come from a character or paragraph style: refuse any style that hides text
    try:
        for st in d.styles:
            if st.element.find('.//' + _WNS + 'vanish') is not None and any(
                    v.get(_WNS + 'val') not in ('0', 'false') for v in st.element.iter(_WNS + 'vanish')):
                if ('w:val="%s"' % st.style_id) in xml or st.style_id in ('Normal', 'DefaultParagraphFont'):
                    reasons.append('DOCX có chữ ẩn (hidden text, qua kiểu chữ “%s”)' % st.name)
        dd = d.styles.element.find(_WNS + 'docDefaults')
        if dd is not None and any(v.get(_WNS + 'val') not in ('0', 'false') for v in dd.iter(_WNS + 'vanish')):
            reasons.append('DOCX có chữ ẩn (hidden text, đặt mặc định)')
    except Exception:
        reasons.append('DOCX có kiểu chữ không đọc được')
    for sec in d.sections:
        for hf in (sec.header, sec.footer):
            try:
                if not hf.is_linked_to_previous and any(p.text.strip() for p in hf.paragraphs):
                    reasons.append('DOCX có chữ ở đầu trang / chân trang')
            except Exception:
                pass
    numbering = _numbering(d)
    counters, paras, fonts = {}, [], set()
    for p in d.paragraphs:
        text = _docx_para_text(p._p, reasons)
        for r in p.runs:
            if r.font is not None and r.font.name:
                fonts.add(r.font.name)
        text = text.replace('\t', ' ')
        ppr = p._p.pPr
        num = ppr.numPr if ppr is not None else None
        if num is not None and num.numId is not None and text.strip():
            nid = str(num.numId.val)
            ilvl = str(num.ilvl.val) if num.ilvl is not None else '0'
            fmt, lvltext = numbering.get(nid, {}).get(ilvl, ('decimal', '%1.'))
            if fmt == 'bullet':
                text = '• ' + text
            elif fmt == 'decimal':
                key = (nid, ilvl)
                counters[key] = counters.get(key, 0) + 1
                for k in list(counters):                     # deeper levels restart under a new parent item
                    if k[0] == nid and int(k[1]) > int(ilvl):
                        counters.pop(k)
                text = re.sub(r'%\d', str(counters[key]), lvltext) + ' ' + text
            else:
                reasons.append('DOCX có kiểu đánh số danh sách chưa hỗ trợ (%s)' % fmt)
        paras.append(text)
    if any(p.style is not None and str(p.style.name).lower().startswith(('heading', 'title')) for p in d.paragraphs):
        notes.append('tiêu đề được giữ như đoạn văn thường (cỡ chữ, đậm không giữ)')
    notes.append('Shield dựng lại tài liệu bằng một font, một cỡ chữ: định dạng đậm/nghiêng/màu và bố cục trang gốc không giữ')
    return _finish(paras, 'docx', {'fonts': sorted(fonts)[:20]}, notes, sorted(set(reasons)))


# ------------------------------------------------------------------------------------------------ PPTX
def audit_pptx(path: Path):
    zip_guard(path)
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    reasons, notes, paras = [], [], []
    try:
        prs = Presentation(str(path))
    except Exception as exc:
        raise Refused(['PPTX không đọc được (%s)' % type(exc).__name__])
    bad = {MSO_SHAPE_TYPE.PICTURE: 'hình ảnh', MSO_SHAPE_TYPE.CHART: 'biểu đồ', MSO_SHAPE_TYPE.TABLE: 'bảng',
           MSO_SHAPE_TYPE.MEDIA: 'âm thanh / video', MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT: 'đối tượng nhúng',
           MSO_SHAPE_TYPE.GROUP: 'nhóm hình', MSO_SHAPE_TYPE.LINKED_PICTURE: 'hình liên kết'}
    n = 0
    for si, slide in enumerate(prs.slides, 1):
        n += 1
        for sh in slide.shapes:
            st = getattr(sh, 'shape_type', None)
            if st in bad:
                reasons.append('slide %d có %s' % (si, bad[st]))
                continue
            if getattr(sh, 'has_chart', False) or getattr(sh, 'has_table', False):
                reasons.append('slide %d có bảng / biểu đồ' % si)
                continue
            if getattr(sh, 'has_text_frame', False) and sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    t = _pptx_para_text(p._p)
                    if t.strip():
                        paras.append(t)
            elif st not in (MSO_SHAPE_TYPE.PLACEHOLDER, MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.TEXT_BOX, None):
                reasons.append('slide %d có đối tượng chưa hỗ trợ' % si)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
            notes.append('ghi chú người nói ở slide %d không đưa vào bản bảo vệ' % si)
    notes.append('Chữ của các slide được dựng thành tài liệu dạng trang, theo thứ tự slide: bố cục slide không giữ')
    return _finish(paras, 'pptx', {'slides': n}, notes[:12], sorted(set(reasons))[:20])


def audit(path: Path, kind: str):
    if kind == 'text':
        return audit_text(path)
    if kind == 'pdf':
        return audit_pdf(path)
    if kind == 'docx':
        return audit_docx(path)
    if kind == 'pptx':
        return audit_pptx(path)
    raise Refused(['định dạng chưa hỗ trợ'])
