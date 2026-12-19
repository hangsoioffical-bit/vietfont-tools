# vietfont-tools

Công cụ mã nguồn mở của [VietFont](https://vietfont.vn) (Vietnamese Font Editor). Hiện có:

| Công cụ | Làm gì |
|---|---|
| [`shield/`](shield/) | **VietFont Shield**: xuất văn bản tiếng Việt thành PDF/HTML đọc bình thường, nhưng bôi đen, Ctrl+C, tìm kiếm hay trích chữ chỉ ra ký tự vô nghĩa. Kèm **Trace** (mỗi bản phát hành mang dấu riêng, lộ ra biết bản nào) và **Verify** (đối chiếu bản nghi vấn). |

Shield từng chạy online tại shield.vietfont.vn. Từ 19/12/2026 bản online dừng, mã được mở ở đây để ai cũng tự chạy được trên máy của mình.

> Muốn hiểu cách nó hoạt động, làm được gì và **không** làm được gì (chụp màn hình, OCR, gõ lại), đọc loạt bài
> [Chống sao chép tài liệu](https://vietfont.vn/bao-ve-tai-lieu) trên VietFont.

## Shield làm được gì, không làm được gì

- **Làm được:** người đọc thấy đúng chữ, đúng dấu; còn chép chữ, tìm kiếm, trích văn bản bằng công cụ, dán vào ChatGPT thì chỉ nhận chữ rác. Mỗi tài liệu dùng một bộ mã riêng, nên giải được một file không giải được file khác.
- **Không làm được:** chặn chụp màn hình, chặn OCR (máy đọc chữ từ ảnh) hay người gõ lại bằng tay. Không có cách bảo vệ nào chặn được những việc đó; Shield chỉ làm chúng tốn công hơn. Trace giúp biết **bản nào** bị lộ sau khi đã lộ.
- Chi tiết, số đo: [`shield/docs/KNOWN-LIMITATIONS.md`](shield/docs/KNOWN-LIMITATIONS.md), [`shield/docs/BENCHMARK-REPORT.md`](shield/docs/BENCHMARK-REPORT.md).

## Chạy nhanh

### Docker (khuyên dùng)

```sh
git clone https://github.com/hangsoioffical-bit/vietfont-tools.git
cd vietfont-tools
cp env.example .env          # chạy trên máy mình thì để nguyên
docker compose up -d --build # lần đầu 5-10 phút (tải Chromium để in PDF)
```

Mở http://127.0.0.1:8766/shield/

Đưa lên máy chủ công khai: điền `SHIELD_PUBLIC_HOST`, `TUNNEL_TOKEN` (Cloudflare Tunnel) và khoá gửi mail (Resend hoặc Brevo) trong `.env`, rồi `sh install.sh` (cài Docker, swap, lịch sao lưu hằng ngày bằng `backup.sh`).

### Python (để phát triển)

Python 3.12:

```sh
pip install -r requirements.txt
playwright install chromium-headless-shell
python -X utf8 -m shield.app          # http://127.0.0.1:8766/shield/
python -m pytest tests -q             # kiểm thử
```

Dòng lệnh không cần giao diện: `python -X utf8 -m shield --help`.

## Cấu trúc

```
shield/
  core/       xáo mã chữ trong font, dựng PDF/HTML, cổng kiểm tra đầu ra
  adaptive/   tự chọn mức bảo vệ theo tài liệu và font
  trace/      dấu riêng từng bản phát hành, ký số Ed25519, đối chiếu bản nghi vấn
  app/        máy chủ web + giao diện (đăng nhập email, không gian làm việc, hàng đợi tác vụ)
  lab/        bộ đo: tấn công thử (trích chữ, OCR, so khớp), số liệu trong docs/
  docs/       kiến trúc, giới hạn đã biết, nhật ký thí nghiệm, báo cáo đo
font_safety.py   kiểm tra file font đầu vào (chống file hỏng, bom giải nén)
license_core.py  Ed25519 thuần Python, dùng để ký manifest của Trace
web/             bộ màu, kiểu chữ giao diện (Be Vietnam Pro, Literata, OFL)
fonts/           font mẫu OFL cài sẵn cho người dùng chọn
```

## Quyền riêng tư

Mặc định **không gửi gì ra ngoài**. Thống kê ẩn danh chỉ bật khi bạn tự đặt `SHIELD_TELEMETRY_ORIGIN`. Tài liệu, font và tài khoản nằm trong thư mục `data/` trên máy bạn.

## Lưu ý về bằng sáng chế

Một số cơ chế của Shield (nhiều mã cho một hình chữ, biến thể hình chữ trong Trace) chạm tới các bằng sáng chế Mỹ US 9,442,898 và US 10,755,375. `shield/buildmode.py` có công tắc tắt chúng: `SHIELD_BUILD_MODE=no-variants` hoặc `strict` (hay `--build-mode` ở dòng lệnh). Đây là công tắc kỹ thuật, không phải tư vấn pháp lý: nếu dùng thương mại tại Mỹ, hãy hỏi luật sư sở hữu trí tuệ trước.

## Giấy phép

- Mã nguồn: [GNU AGPL-3.0](LICENSE). Bạn được dùng, sửa, chạy cho mình hay cho khách. Nếu cho người khác dùng bản đã sửa qua mạng, bạn phải công bố mã của bản đó theo cùng giấy phép.
- Font trong `fonts/` và `web/fonts/`: SIL Open Font License 1.1 (tệp OFL đi kèm từng font).
- "VietFont", "Vietnamese Font Editor" là tên của dự án; bản bạn tự phân phối nên đặt tên khác.

---

**English.** Open-source tools from [VietFont](https://vietfont.vn). `shield/` renders Vietnamese text to PDF/HTML that reads normally but yields garbage when copied, searched or extracted (per-document glyph/codepoint remapping), with per-copy tracing and verification. It does not stop screenshots, OCR or retyping. Run with `docker compose up -d --build` and open http://127.0.0.1:8766/shield/. Telemetry is off by default. Licensed AGPL-3.0; bundled fonts are OFL-1.1.
