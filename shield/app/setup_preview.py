"""Set up the local preview: data directory, bundled OFL fonts, demo workspaces and sample files.

    python -m shield.app.setup_preview [--fonts DIR]

Idempotent: running it again keeps existing data. There are no accounts or passwords: on this machine sign-in is
off (config.AUTH 'off') and the page opens as the local user, owner of every workspace. All sample documents and
recipients are invented for the demo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import shutil
from pathlib import Path

from . import config, ids
from .db import DB, jdump, now

FONTS = [('lora', 'lora-regular.ttf'), ('be-vietnam-pro', 'be-vietnam-pro-regular.ttf'),
         ('merriweather', 'merriweather-light.ttf'), ('source-serif-4', 'source-serif-4-regular.ttf'),
         ('literata', 'literata-regular.ttf')]

SAMPLE_TEXT = """Sổ tay biên tập: giữ giọng văn khi rút gọn bản thảo

Một bản thảo dài thường mất giọng ở những đoạn bị cắt vội. Người biên tập cần đọc lại cả chương trước khi bỏ một câu, vì câu ấy có khi là nhịp nghỉ mà tác giả cố ý đặt vào giữa hai đoạn tả cảnh. Khi rút gọn, hãy ưu tiên bỏ những chi tiết lặp lại ý đã nói, giữ lại hình ảnh riêng của tác giả và những từ địa phương làm nên màu sắc của trang viết.

Với sách dịch, việc rút gọn còn khó hơn. Người dịch đã chọn từng chữ để giữ nhịp của nguyên tác; một câu bị bỏ có thể làm đứt mạch lập luận ở trang sau. Vì vậy, mọi chỗ cắt nên được ghi chú lại, kèm lý do, để người dịch xem và đồng ý trước khi bản thảo sang khâu dàn trang.

Khi làm việc với tài liệu khoá học, nhóm biên tập nên thống nhất cách viết thuật ngữ ngay từ đầu. Một bảng thuật ngữ ngắn, đặt ở đầu thư mục chung, giúp mọi người dùng cùng một chữ cho cùng một khái niệm. Bảng ấy cần ghi cả cách viết hoa, cách viết tắt và những từ không nên dùng.

Bản thảo hoàn chỉnh được gửi tới người đọc thử theo từng đợt nhỏ. Mỗi người đọc thử nhận một bản riêng, có ghi số thứ tự, và được nhắc không chuyển tiếp tài liệu cho người khác. Nhờ vậy, nếu một trang bị chia sẻ ra ngoài trước ngày phát hành, nhóm biên tập biết được bản nào đã rời khỏi vòng đọc thử, mà không cần đoán.

Cuối cùng, trước khi in, cả nhóm đọc lại toàn bộ dấu tiếng Việt: dấu hỏi và dấu ngã, chữ ư và chữ ơ, những chữ có hai dấu chồng như ầ, ẫ, ặ. Lỗi dấu nhỏ nhưng người đọc nhận ra rất nhanh, và nó làm giảm niềm tin vào cả cuốn sách."""

RECIPIENTS = [('R-0001', 'Nguyễn Thị Lan', 'lan.nguyen@example.com', 'DH-24001', '149000', '2026-12-01 09:12'),
              ('R-0002', 'Trần Minh Quân', 'quan.tran@example.com', 'DH-24002', '149000', '2026-12-01 10:40'),
              ('R-0003', 'Lê Hoàng Anh', '0900000003', 'DH-24003', '199000', '2026-12-02 14:05'),
              ('R-0004', 'Phạm Thu Hà', 'ha.pham@example.com', 'DH-24004', '149000', '2026-12-03 08:30'),
              ('R-0005', 'Đỗ Gia Bảo', 'bao.do@example.com', 'DH-24005', '199000', '2026-12-03 21:17')]


def _font_info(path: Path):
    from fontTools.ttLib import TTFont
    f = TTFont(str(path), lazy=True)
    n = f['name']
    fam = n.getDebugName(16) or n.getDebugName(1) or path.stem
    sub = n.getDebugName(17) or n.getDebugName(2) or ''
    return fam, sub, len(f.getGlyphOrder())


def install_fonts(db: DB, src_root: Path):
    dest = config.data_dir() / 'fonts'
    added = 0
    for folder, fn in FONTS:
        cand = list(src_root.glob('%s/**/%s' % (folder, fn)))
        if not cand:
            continue
        p = cand[0]
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if db.one('SELECT 1 FROM fonts WHERE sha256=? AND workspace_id IS NULL', (sha,)):
            continue
        fid = ids.new('FNT')
        out = dest / ('%s.ttf' % folder)
        out.write_bytes(data)
        ofl = p.parent / 'OFL.txt'
        if ofl.exists():
            shutil.copyfile(ofl, dest / ('%s-OFL.txt' % folder))
        fam, sub, glyphs = _font_info(out)
        db.run('INSERT INTO fonts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
               (fid, None, fam, sub, fn, sha, len(data), 'ofl', str(out), glyphs, 1,
                jdump({'licence': 'SIL Open Font License 1.1', 'bundled': True}), now(), None))
        added += 1
    return added


def write_samples(dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    (dest / 'so-tay-bien-tap.txt').write_text(SAMPLE_TEXT, encoding='utf-8')
    lines = ['ma_nguoi_nhan,ten,email,ma_don,so_tien,thoi_gian'] + [','.join(r) for r in RECIPIENTS]
    (dest / 'nguoi-nhan-mau.csv').write_text('﻿' + '\n'.join(lines) + '\n', encoding='utf-8')
    paras = [p for p in SAMPLE_TEXT.split('\n\n') if p.strip()]
    try:
        import docx
        d = docx.Document()
        d.add_heading(paras[0], level=1)
        for p in paras[1:]:
            d.add_paragraph(p)
        d.add_paragraph('Giữ giọng văn', style='List Bullet')
        d.add_paragraph('Ghi chú mọi chỗ cắt', style='List Bullet')
        d.save(str(dest / 'so-tay-bien-tap.docx'))
        d2 = docx.Document()
        d2.add_paragraph('Bảng giá có bảng biểu: Shield sẽ từ chối tài liệu này thay vì làm mất bảng.')
        t = d2.add_table(rows=2, cols=2)
        t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = 'Gói', 'Giá', 'Sách', '149.000đ'
        d2.save(str(dest / 'co-bang-bi-tu-choi.docx'))
    except Exception as exc:
        print('  (bỏ qua DOCX mẫu: %s)' % type(exc).__name__)
    try:
        from pptx import Presentation
        from pptx.util import Inches
        prs = Presentation()
        for i in range(0, 4, 2):
            s = prs.slides.add_slide(prs.slide_layouts[1])
            s.shapes.title.text = 'Quy trình biên tập %d' % (i // 2 + 1)
            s.placeholders[1].text = paras[1 + i // 2][:300]
        prs.save(str(dest / 'quy-trinh-bien-tap.pptx'))
    except Exception as exc:
        print('  (bỏ qua PPTX mẫu: %s)' % type(exc).__name__)
    try:
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page()
        font = config.data_dir() / 'fonts' / 'be-vietnam-pro.ttf'
        page.insert_font(fontname='bvp', fontfile=str(font))
        rect = pymupdf.Rect(60, 60, 540, 800)
        page.insert_textbox(rect, '\n\n'.join(paras[1:4]), fontname='bvp', fontsize=11)
        doc.save(str(dest / 'ban-thao-chi-chu.pdf'))
        doc.close()
    except Exception as exc:
        print('  (bỏ qua PDF mẫu: %s)' % type(exc).__name__)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--fonts', default=str(Path.home() / 'Documents' / 'VFE_shield_data' / 'fonts'))
    ap.add_argument('--fonts-only', action='store_true',
                    help='a real server: the bundled fonts only, no demo workspaces or sample files')
    a = ap.parse_args(argv)
    d = config.ensure_dirs()
    db = DB(d / 'db' / 'shield.sqlite')
    from .service import Service
    svc = Service(db)
    n = install_fonts(db, Path(a.fonts))
    print('font có sẵn: thêm %d' % n)
    if a.fonts_only:
        return 0
    if not db.one('SELECT 1 FROM workspaces'):
        svc.create_workspace('Nhà xuất bản Mẫu', 'max')
        svc.create_workspace('Studio Thử', 'free')
        print('không gian mẫu: Nhà xuất bản Mẫu, Studio Thử')
    # no passwords any more: clear hashes left by an older preview, and its demo accounts file
    db.run("UPDATE users SET pw_hash='' WHERE pw_hash != ''")
    old = d / 'TAI-KHOAN-DEMO.txt'
    if old.is_file():
        old.unlink()
    (d / 'DA-CAI-DAT.txt').write_text('VFE Shield: dữ liệu xem thử đã cài. Không có tài khoản hay mật khẩu.\n', encoding='utf-8')
    write_samples(d / 'samples')
    print('tài liệu mẫu: %s' % (d / 'samples'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
