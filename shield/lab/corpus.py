"""Vietnamese benchmark corpora.

Sources
  kieu     Nguyễn Du, Truyện Kiều (public domain), vi.wikisource.org raw page "Truyện Kiều", fetched 2026-12-10.
  tatden   Ngô Tất Tố (d. 1954), Tắt đèn chapters I-V (public domain in Vietnam), vi.wikisource.org
           "Tắt đèn/I" ... "/V", fetched 2026-12-10.
  self     Texts below written for this benchmark (news, technical with digits/units/punctuation, mixed
           Vietnamese-English, dialogue, short sentence). No third-party text.

Raw downloads live in VFE_shield_data/corpora (not in the repo). If they are missing, the self-written
texts are still available; `available()` reports what is present.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

DATA = Path(os.environ.get('SHIELD_DATA', r'C:/Users/Admin/Documents/VFE_shield_data')) / 'corpora'

SELF = {
    'short': ['Hôm nay trời Hà Nội se lạnh, những hàng cây trên phố Phan Đình Phùng đã bắt đầu thay lá.'],
    'news': [
        'Sáng nay, mưa lớn kéo dài khiến nhiều tuyến phố ở trung tâm thành phố ngập sâu từ 20 đến 40 cm. Người dân '
        'phải dắt xe qua những đoạn đường trũng, trong khi lực lượng chức năng điều tiết giao thông tại các nút giao '
        'quan trọng.',
        'Trung tâm dự báo khí tượng cho biết đợt mưa này do ảnh hưởng của không khí lạnh kết hợp với gió đông; lượng '
        'mưa phổ biến 80–150 mm, có nơi trên 200 mm. Các trường học được khuyến cáo cho học sinh nghỉ nếu đường đến '
        'trường bị ngập. Ở vùng ven biển, ngư dân đã đưa tàu thuyền vào nơi tránh trú an toàn.',
        'Theo ghi nhận của phóng viên, đến trưa cùng ngày nước đã rút ở phần lớn các tuyến đường. Tuy vậy, một số '
        'khu dân cư thấp trũng vẫn còn ngập, nhiều hộ gia đình phải kê cao đồ đạc. Chính quyền địa phương đã cử cán '
        'bộ xuống từng tổ dân phố để kiểm tra, hỗ trợ người già và trẻ nhỏ.',
    ],
    'tech': [
        'Bản cập nhật 3.0 của trình biên tập phông chữ được phát hành ngày 09/12/2026. Theo nhóm phát triển, thời '
        'gian dựng một bộ phông trung bình giảm từ 41,8 giây xuống còn 12,3 giây (nhanh hơn khoảng 3,4 lần) trên máy '
        'có 16 GB RAM.',
        'Tệp xuất ra hỗ trợ ba định dạng: TTF, OTF và WOFF2; kích thước trung bình là 186 KB. Các lỗi thường gặp gồm '
        'dấu hỏi lệch 2–3 đơn vị, dấu ngã chạm vào chữ ô, và râu của chữ ư bị cắt ở cỡ 9 pt. Mọi số liệu được đo '
        'trên bộ thử 167 phông, sai số ±0,5%.',
        'Người dùng có thể gửi phản hồi qua mục “Góp ý” hoặc thư điện tử hỗ trợ (không kèm dữ liệu cá nhân). Lưu ý: '
        'phiên bản dành cho máy Mac cần macOS 13 trở lên; bản Windows chạy được trên Windows 10 (64-bit).',
    ],
    'mixed': [
        'Nhóm chúng tôi dùng Python 3.12 và thư viện fontTools để xử lý file font. Pipeline gồm ba bước: shaping '
        'bằng HarfBuzz, render bằng FreeType, rồi so sánh từng pixel.',
        'Kết quả benchmark trên dev set cho thấy mean error dưới 1/255, còn trên held-out set thì cao hơn một chút. '
        'Nếu bạn muốn deploy lên production, hãy đọc kỹ phần Known Limitations trước khi bật tính năng này.',
    ],
    'dialogue': [
        '— Chị ơi, cho em hỏi đường ra bến xe với ạ?',
        '— Em cứ đi thẳng, đến ngã tư thứ hai thì rẽ phải, đi thêm chừng năm trăm mét nữa là tới.',
        '— Dạ, em cảm ơn chị nhiều! Ở đó có xe đi Huế không chị?',
        '— Có chứ, chuyến cuối lúc 21 giờ 30. Đi cẩn thận nhé!',
    ],
}


def _clean_wiki(text: str) -> str:
    text = re.sub(r'\{\{(?:văn|khối giữa|giữa)\|', '', text)      # wrapper templates around the body
    text = re.sub(r'\{\{số\|\d+\}\}', '', text)
    text = re.sub(r'\{\{drop cap\|(.)\}\}', r'\1', text)
    text = re.sub(r'\{\{[^{}]*\}\}', '', text)
    text = re.sub(r'\{\{[^{}]*\}\}', '', text)
    text = re.sub(r'\[\[(?:[^|\]]*\|)?([^\]]*)\]\]', r'\1', text)
    text = re.sub(r"'''?", '', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = re.sub(r'^[=*:{}|].*$', '', text, flags=re.M)
    text = re.sub(r'^\s*\}\}\s*$', '', text, flags=re.M)
    return unicodedata.normalize('NFC', text)


def kieu(lines_per_par=8):
    p = DATA / 'raw_kieu.txt'
    if not p.exists():
        return []
    raw = _clean_wiki(p.read_text(encoding='utf-8'))
    lines = [l.strip() for l in raw.splitlines() if l.strip() and not l.strip().startswith(('Truyện', 'Đoạn'))]
    lines = [l for l in lines if len(l.split()) in (6, 8) or (5 <= len(l.split()) <= 9)]
    return [' '.join(lines[i:i + lines_per_par]) for i in range(0, len(lines), lines_per_par)]


def tatden():
    p = DATA / 'raw_tatden.txt'
    if not p.exists():
        return []
    raw = _clean_wiki(p.read_text(encoding='utf-8'))
    pars = [re.sub(r'\s+', ' ', x).strip() for x in re.split(r'\n\s*\n', raw)]
    return [x for x in pars if len(x.split()) >= 8]


def words(pars):
    return sum(len(p.split()) for p in pars)


def take_words(pars, n):
    out, k = [], 0
    for p in pars:
        if k >= n:
            break
        w = p.split()
        if k + len(w) > n:
            w = w[:n - k]
            p = ' '.join(w)
        out.append(p)
        k += len(w)
    return out


def sets():
    """Named text sets used by the benchmarks."""
    td = tatden()
    kv = kieu()
    s = {
        'short': SELF['short'],
        'news': SELF['news'],
        'tech': SELF['tech'],
        'mixed': SELF['mixed'],
        'dialogue': SELF['dialogue'],
    }
    if kv:
        s['poetry'] = kv[:6]
    if td:
        s['article1000'] = take_words(td, 1000)
        s['page'] = take_words(td, 450)
        s['chapter'] = td            # Tắt đèn I-V, ~7k words
    return s


def available():
    return {k: words(v) for k, v in sets().items()}
