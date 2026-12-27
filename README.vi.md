# V-PDF Bookmark (`v-pdf-bookmark`)

[![CI](https://github.com/vietdq99tb/v-pdf-bookmark/actions/workflows/ci.yml/badge.svg)](https://github.com/vietdq99tb/v-pdf-bookmark/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vietdq99tb/v-pdf-bookmark)](https://github.com/vietdq99tb/v-pdf-bookmark/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)

> **Ngôn ngữ / Language:** [English (README.md)](./README.md) | **Tiếng Việt**

**V-PDF Bookmark** là Agent Skill độc lập hỗ trợ **tự động nhận diện cấu trúc tài liệu và tạo cây bookmark (PDF outline) phân cấp an toàn, không phá hủy file gốc** cho tài liệu PDF **tiếng Việt và tiếng Anh** — bao gồm PDF gốc điện tử, PDF có Mục lục đầu/cuối sách, PDF dùng font tiếng Việt cũ (`TCVN3` / `VNI-Windows`), PDF không có Mục lục hoặc tài liệu ghép dài nhiều tập, và PDF scan (có Mục lục ảnh hoặc OCR cục bộ cô lập theo lựa chọn người dùng).

---

## Tính năng nổi bật

### 1. Chuỗi nhận diện cấu trúc 4 tầng ưu tiên
- **Tầng 1 — Liên kết nội bộ (`LINK_GOTO`)**: Trích xuất trực tiếp liên kết Mục lục có sẵn, đồng thời tự động loại bỏ lỗi xuất Word/WPS trỏ toàn bộ về trang 1, liên kết tự trỏ/không đơn điệu và các trang `CHỈ MỤC` / `INDEX` / `TÀI LIỆU THAM KHẢO` / `DANH MỤC HÌNH` / `BẢNG`.
- **Tầng 2 — Mục lục in đầu/cuối sách & Mục lục ảnh (`printed_toc` / `vision_toc`)**: Quét đồng thời đầu và cuối tài liệu, phân biệt Mục lục thật với Chỉ mục (hỗ trợ tách trang trộn chung `MỤC LỤC` + `DANH MỤC HÌNH`/`INDEX`, trục số trang căn lề phải, chống cắt nhầm số thập phân/phần trăm/tiền tệ, mở rộng cụm trang Mục lục liền kề, bố cục 2 cột, tiêu đề ngắt nhiều dòng và khoảng năm `2025 - 2030`). Với PDF scan ảnh (phân loại chuẩn theo trung vị vùng thân giữa `[0.15h, 0.85h]` chống nhiễu bìa sau) hoặc lỗi phông `/Identity-H` thiếu `/ToUnicode` / OCR ẩn hỏng, `probe` phát tín hiệu tường minh `visual_toc_check_required` / `next_action` định tuyến qua lưới nền đục `96 DPI` 2 đầu (`1–12` và `N-11..N`) cùng đọc trực quan ở `>= 180 DPI` (hỗ trợ `--crop left,top,width,height` phóng to cột Mục lục nhỏ) trước khi hỏi OCR, tự động bổ sung 1 node Cấp 1 đã xác minh cho Front/Back Matter bị bỏ sót và giữ nguyên chính tả gốc của tác giả.
- **Tầng 3 — Tiêu đề thân bài không có Mục lục (`body_headings`)**: Khử đầu/chân trang lặp lại theo cửa sổ trượt 10–14 trang (kể cả trang chẵn/lẻ), loại watermark xoay chéo (`abs(dir[1]) > 0.05`), chú thích `Hình`/`Bảng`/`Figure`/`Table`, đường kẻ trang trí `> 36pt`, ô bảng cùng hàng và câu văn thường lệch cỡ chữ nhỏ; khử bóng chữ in đúp `<= 4pt` (bảo toàn dấu tiếng Việt xếp tầng & phông cũ), gộp chỉ số trên/dưới ngắn, ghép tiêu đề ngắt 2 dòng, bắt số trang in trong tiêu đề chạy và hiệu chuẩn cỡ chữ thân bài cục bộ theo từng phân đoạn reset số trang.
- **Tầng 4 — PDF scan không có Mục lục & OCR cục bộ opt-in**: Tài liệu ngắn `<= 30` trang đọc trực quan theo mẫu; tài liệu nặng `> 30` trang **dừng bắt buộc với 3 lựa chọn rõ ràng** (tuyệt đối không tự tải model ngầm). Khi người dùng đồng ý, `scripts/ocr_chunk_worker.py` chạy cô lập qua PEP 723 (`rapidocr>=3.0` có dự phòng v1.x, mặc định `--ocr-lang latin` cho tiếng Việt/Anh, giới hạn luồng CPU `--max-threads`, phóng đại `native_dpi` cho trang nhỏ, lưu điểm khôi phục `.partial.json` mỗi 10 trang, tự thử xoay `180°` khi độ tin cậy thấp và lưu cache SHA-256 tại `%LOCALAPPDATA%\v-pdf-bookmark\cache\`).

### 2. Hiệu chuẩn lệch trang đa neo & Chia đoạn chỉ để nhận diện
- Giải chính xác offset cho **số trang La Mã (`roman`)**, **độ lệch cố định (`constant`)**, **trang đôi 2-up (`spread_2up`, `scale=0.5`)**, và **lệch giữa sách / tài liệu ghép reset trang về 1 (`piecewise_reset`)** qua chấm điểm đa tín hiệu (bổ trợ nhãn trang `/PageLabels`, ghép tiêu đề 2–3 dòng, thưởng `displayHeading`, phạt chú thích/bảng/chrome, bỏ phiếu theo trọng số tương đồng, cảnh báo từng mục lệch `> 1` trang và loại trang Mục lục dày chữ không chấm dẫn).
- Tự động lập `chunk_plan` cho PDF không Mục lục `> 80` trang (`60 trang + 3 trang chồng lấn`) và PDF ghép reset trang `<= 80` trang (cắt theo ranh giới reset), ghép nối thống nhất qua `stitch-chunks` (khử trùng lắp vùng chồng lấn, nâng ranh giới tập mới lên Cấp 1), rồi **ghi outline 1 lần duy nhất lên file PDF gốc nguyên vẹn** — không bao giờ cắt/ghép vật lý làm hỏng liên kết chéo hay cấu trúc PDF.

### 3. Chuẩn tiếng Việt & Ngân sách văn bản pháp luật thích ứng
- **Giải mã font cũ theo từng span**: Chuyển đổi chính xác `TCVN3` (`.Vn*`, `.Vn*H` chữ hoa) và `VNI-Windows` (`VNI-*`) theo từng span, giữ nguyên các span Unicode đi kèm và từ viết tắt (`UBND`, `HĐQT`, `CNTT`).
- **Chuẩn hóa Unicode NFC & làm sạch tiêu đề**: Xóa dấu chấm dẫn (`.....`), số trang thừa, ký tự điều khiển và chuẩn hóa NFC 100%.
- **Bộ chuẩn hóa cây phân cấp bảo toàn anh em**: Đảm bảo gốc là Cấp 1, bước tăng tối đa `+1`, giữ nguyên quan hệ đồng cấp (`[1, 3, 3, 2] -> [1, 2, 2, 2]`).
- **Trần thích ứng ~250 mục cho văn bản pháp luật**: Giữ toàn bộ `Điều` khi văn bản không có tầng cao hơn (`Phần`/`Chương`/`Mục`) hoặc tổng số mục `<= 250`; chỉ dừng trên mức `Điều` khi có tầng cao hơn và vượt `250` mục (cho phép mở rộng 1 câu qua `--legal-budget 0` hoặc `--max-depth`).

### 4. Cổng an toàn không phá hủy & Kiểm chứng Toàn vẹn 100% Số Trang
- **Xuất nguyên tử mặc định & khóa va chạm đường dẫn**: Ghi sang `<tên_gốc>_bookmarked.pdf` qua tệp tạm `<out>.tmp.<pid>` → `os.replace`, bảo toàn từng byte file gốc. Hỗ trợ `--if-exists suffix|overwrite|error`, chặn `--out` trùng với `--pdf` (khi không truyền `--in-place`), `--outline` hoặc `<tên_gốc>.bak.pdf`.
- **Bảo vệ chữ ký số `/Sig` 7 vector**: Phát hiện `/SigFlags`, widget chữ ký, xref `/Sig`, từ điển `/Perms` cấp catalog, `/DocTimeStamp`, `/ByteRange` + `/Contents` và kế thừa đệ quy `/FT /Sig` trong `AcroForm.Fields` (Exit Code `4`); cấm `--in-place` ngay cả khi dùng `--allow-signed`.
- **Phòng chống Prompt Injection gián tiếp & kiểm tra thiếu thư viện lõi**: Coi toàn bộ văn bản, tiêu đề bookmark cũ, siêu dữ liệu, liên kết và ảnh trang PDF là dữ liệu không đáng tin cậy; trả JSON lỗi cấu trúc `INVALID_INPUT` (`Exit Code 2`) kèm gợi ý `uv run` nếu thiếu `pymupdf`.
- **Cổng mật khẩu & phân quyền**: Xác thực qua biến môi trường `--password-env` không ghi log mật khẩu (Exit Code `3`), mặc định giữ nguyên mã hóa bằng `PDF_ENCRYPT_KEEP`, và chỉ xuất bản giải mã khi có cờ tường minh `--allow-unlock-copy` kèm cảnh báo tiếng Việt.
- **Thu gọn thông minh & kiểm chứng toàn vẹn 100% số trang**: Hỗ trợ `--collapse-level auto|0|1..10` (mặc định thu gọn Cấp 2+ dưới Cấp 1 khi `> 25` mục & `>= 2` cấp, bảo toàn `zoom == 0` trên cả trang xoay `0°/90°/180°/270°` và `CropBox`), kiểm toán sâu `existing_toc` không đánh nhầm cây chuẩn, chỉ đặt `/PageMode /UseOutlines` khi chưa đặt/`UseNone`, bắt lỗi khóa ghi `WinError 32` (Exit Code `5`), và mở lại tệp đối chiếu **100% số trang** (`VerificationReceipt` xác minh luồng nội dung giải nén `stream_dec`, khung hình học/góc xoay, liên kết, biểu mẫu, `/PageLabels`, tệp đính kèm và mã hóa — phân biệt `IDENTICAL`/`RECOMPRESSED` với `CONTENT_DIFF` Exit Code `6`).
- **Chỉnh sửa 1 lượt, `--recalibrate-offset` & dọn phiên tạm có giới hạn**: Lưu phiên `%TEMP%\v-pdf-bookmark\<sha256_8>\outline.json` (có thể ghi đè qua `VPDF_TEMP_DIR`) để sửa nhanh hoặc dịch lại độ lệch trang theo phân đoạn trong 1 lượt (`--recalibrate-offset "roman=@0,arabic=@4"` / `"arabic:+2"` giữ nguyên 100% tiêu đề) từ file gốc nguyên vẹn, dọn PNG/file tạm sau `PASS`, tự động tỉa các phiên cũ (`<= 20` LRU, `<= 14` ngày TTL) đồng thời bảo vệ thư mục `job_*` đang chạy trong `< 1 giờ`.

---

## Cài đặt nhanh

### Cách 1 — Cài qua Agent Skills CLI (Khuyên dùng)
```bash
npx skills add vietdq99tb/v-pdf-bookmark
```

### Cách 2 — Đồng bộ Global Skill trên Windows PowerShell
Hỗ trợ an toàn đường dẫn có dấu ngoặc vuông `[Skill]`, khoảng trắng và tiếng Việt có dấu nhờ `-LiteralPath`:
```powershell
git clone https://github.com/vietdq99tb/v-pdf-bookmark.git
cd v-pdf-bookmark
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Clean
```
*(Đồng bộ tự động đủ 13 tệp runtime — gồm cả `agents/openai.yaml` — vào `$HOME\.gemini\config\skills\v-pdf-bookmark\`.)*

### Cách 3 — Cài offline từ gói `.skill` (GitHub Releases)
Tải tệp `v-pdf-bookmark.skill` tại trang [GitHub Releases mới nhất](https://github.com/vietdq99tb/v-pdf-bookmark/releases/latest) và giải nén vào thư mục skills:
```powershell
# Windows PowerShell
Copy-Item v-pdf-bookmark.skill v-pdf-bookmark.zip -Force
Expand-Archive v-pdf-bookmark.zip -DestinationPath "$env:USERPROFILE\.gemini\config\skills" -Force
```
```bash
# macOS / Linux
unzip v-pdf-bookmark.skill -d ~/.gemini/config/skills/
```

### Yêu cầu môi trường
- **Nhánh tiêu chuẩn (offline 100%)**: Python `3.11+` và `pymupdf>=1.24` (`pip install pymupdf`).
- **Nhánh OCR cục bộ tùy chọn (chỉ dùng cho PDF scan nặng `> 30` trang khi người dùng đồng ý)**: [`uv`](https://docs.astral.sh/uv/) (tự chạy cô lập trên Python `3.12` qua `scripts/ocr_chunk_worker.py`).

---

## Tham chiếu CLI (`scripts/vpdf_bookmark.py`)

Tất cả lệnh con xuất JSON UTF-8 chuẩn ra `stdout` với mã thoát xác định:

| Lệnh con | Chức năng |
| :--- | :--- |
| `probe` | Khảo sát metadata, `/Sig` 7 vector, mật khẩu/quyền sửa, kiểm toán sâu `existing_toc` (`quality_flags`), `TextLayerHealth`, `page_sizes`, ứng viên Tầng 1/2/3 và `chunk_plan` (hỗ trợ dải trang mở `--pages`, `--password-env`). |
| `render-pages` | Xuất ảnh nền đục RGB lưới `grid` (`96 DPI`) hoặc ảnh đơn `single` (`>= 180 DPI`) hỗ trợ `--crop left,top,width,height` và dải trang mở `--pages` vào `%TEMP%\v-pdf-bookmark\`. |
| `verify-anchors` | Hiệu chuẩn độ lệch số trang in ↔ số trang PDF (`roman`, `constant`, `spread_2up`, `piecewise_reset`) bằng chấm điểm đa tín hiệu + bổ trợ `/PageLabels` và cảnh báo từng mục lệch `> 1` trang. |
| `stitch-chunks` | Ghép các tệp `RecognitionChunk`, khử trùng lắp vùng chồng lấn, chuẩn hóa cấp độ toàn cục, nâng ranh giới reset lên Cấp 1 và xuất `BookmarkOutlineDocument` (hỗ trợ `--password-env`). |
| `apply` | Kiểm tra schema & ràng buộc SHA-256 file gốc, hỗ trợ `--collapse-level` và `--recalibrate-offset` 1 lượt, thực thi cổng `/Sig` 7 vector, mã hóa & va chạm đường dẫn, ghi nguyên tử, mở panel `/UseOutlines`, kiểm chứng toàn vẹn 100% số trang và dọn file tạm sau `PASS`. |

### Mã thoát (Exit Codes)
| Mã | Ý nghĩa |
| :---: | :--- |
| `0` | Thành công (`PASS`) |
| `2` | Đầu vào / schema / `--pages` không hợp lệ hoặc sai khớp nguồn |
| `3` | Bị chặn do mật khẩu hoặc quyền chỉnh sửa (`AUTH_OR_PERMISSION_BLOCKED`) |
| `4` | Yêu cầu xác nhận tài liệu có chữ ký số `/Sig` (`SIGNATURE_CONSENT_REQUIRED`) |
| `5` | Tệp đích đang bị khóa bởi ứng dụng khác (`FILE_LOCKED` / `WinError 32`) |
| `6` | Kiểm chứng round-trip sau khi ghi thất bại (`VERIFICATION_FAILED`) |

---

## Cấu trúc dự án & Kiểm thử

```text
v-pdf-bookmark/
├── SKILL.md                       # Runbook skill đa tác nhân & rào chắn chống Prompt Injection
├── agents/
│   └── openai.yaml                # Tệp khai báo siêu dữ liệu đa tác nhân (tổng 13 tệp runtime)
├── pyproject.toml                 # Cấu hình phụ thuộc cốt lõi & phát triển (v1.1.0)
├── scripts/
│   ├── vpdf_bookmark.py           # Điểm vào CLI thống nhất (PEP 723)
│   ├── _vn_encoding.py            # Giải mã TCVN3/VNI theo span, chuẩn hóa NFC & TextLayerHealth
│   ├── _toc_sanitizer.py          # Chuẩn hóa cây phân cấp, cảnh báo thứ tự, trần pháp luật ~250 & kiểm tra schema
│   ├── _pdf_probe.py              # Kiểm tra `/Sig` 7 vector & TOC sâu, trích xuất Tầng 1/2/3, `--crop` & `chunk_plan`
│   ├── _chunk_stitcher.py         # Hiệu chuẩn offset đa tín hiệu & ghép đoạn toàn cục
│   ├── _pdf_writer.py             # Thu gọn thông minh, kiểm chứng toàn vẹn 100% trang & dịch offset 1 lượt
│   ├── ocr_chunk_worker.py        # Worker RapidOCR cục bộ cô lập (`LangRec.LATIN`, khôi phục 10 trang, xoay 180°)
│   └── install.ps1                # Trình cài đặt global Windows 13 tệp dùng -LiteralPath
├── references/
│   ├── outline-schema.json        # JSON Schema chuẩn (Draft 2020-12)
│   ├── vietnamese-patterns.md     # Mẫu cấu trúc văn bản pháp luật/học thuật tiếng Việt
│   └── pdf-edge-cases.md          # Sổ tay xử lý tình huống biên (offset, scan, khóa, chữ ký 7 vector)
└── tests/                         # 164 kiểm thử tổng hợp pytest + kiểm tra chéo bằng pypdf
```

Chạy toàn bộ bộ kiểm thử tổng hợp (tạo PDF tự động hoàn toàn trong `tmp_path`, không chứa PDF bản quyền):

```powershell
# Windows PowerShell (dùng uv, không tạo thư mục rác trong dự án)
$env:PYTHONDONTWRITEBYTECODE = '1'
uv run --no-project --with pytest --with pymupdf --with pypdf python -m pytest -o "cache_dir=$env:TEMP\vpdf-pytest-cache" tests/ -v
```

```bash
# macOS / Linux (bộ kiểm thử cốt lõi đa nền tảng)
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest tests/ --ignore=tests/test_install_ps1.py -v
```

---

## Giấy phép

Phát hành theo [Giấy phép MIT](./LICENSE).
