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
- **Tầng 2 — Mục lục in đầu/cuối sách & Mục lục ảnh (`printed_toc` / `vision_toc`)**: Quét đồng thời đầu và cuối tài liệu, phân biệt Mục lục thật với Chỉ mục (hỗ trợ tách trang trộn chung `MỤC LỤC` + `DANH MỤC HÌNH`/`INDEX`, trục số trang căn lề phải, chống cắt nhầm số thập phân/phần trăm/tiền tệ, mở rộng cụm trang Mục lục liền kề, bố cục 2 cột, tiêu đề ngắt nhiều dòng và khoảng năm `2025 - 2030`). Với PDF scan ảnh (phân loại chuẩn theo trung vị vùng thân giữa `[0.15h, 0.85h]` chống nhiễu bìa sau) hoặc lỗi phông `/Identity-H` thiếu `/ToUnicode` / OCR ẩn hỏng, `probe` phát tín hiệu tường minh `visual_toc_check_required` / `next_action` định tuyến qua lưới nền đục 2 đầu (`1–12` và `N-11..N`) và đọc trực quan độ nét cao (hỗ trợ nén **JPEG thuần `pymupdf`** `--format auto|jpeg|png` giảm 5–15 lần dung lượng với 0 phụ thuộc Pillow, tùy chỉnh lưới `--grid-cols` × `--grid-rows` `1..4`, `--jpeg-quality` `30..95`, `--crop left,top,width,height` và kiểm soát ngân sách ảnh phiên `<= 25 MB` tránh tràn trần `64 MB` HTTP 413) trước khi hỏi OCR, tự động bổ sung 1 node Cấp 1 đã xác minh cho Front/Back Matter bị bỏ sót, giữ nguyên chính tả gốc và bảo toàn tuyệt đối thứ tự đọc vật lý từ trên xuống trên trang dùng chung. Với mọi PDF ảnh quét dài **`> 300` trang** (`full_visual_sweep_required: true`), hệ thống tắt 1-shot 3 điểm mốc và bắt buộc quét lưới trực quan JPEG `3×2` kiểm chứng 100% thân bài để bắt trọn lỗi lệch cục bộ `±1` trang của nhà xuất bản.
- **Tầng 3 — Tiêu đề thân bài không có Mục lục (`body_headings`)**: Khử đầu/chân trang lặp lại theo cửa sổ trượt 10–14 trang (kể cả trang chẵn/lẻ), loại watermark xoay chéo (`abs(dir[1]) > 0.05`), chú thích `Hình`/`Bảng`/`Figure`/`Table`, ký tự/đường kẻ trang trí `max(36 pt, 4.5% page_h)`, ô bảng cùng hàng và câu văn thường lệch cỡ chữ nhỏ; khử bóng chữ in đúp `<= 4pt` (bảo toàn dấu tiếng Việt xếp tầng & phông cũ), gộp chỉ số trên/dưới ngắn, ghép tiêu đề ngắt 2 dòng, bắt số trang in trong tiêu đề chạy và hiệu chuẩn cỡ chữ thân bài cục bộ theo từng phân đoạn reset số trang.
- **Tầng 4 — PDF scan không có Mục lục & OCR cục bộ opt-in**: Tài liệu ngắn `<= 30` trang đọc trực quan theo mẫu; tài liệu nặng `> 30` trang **dừng bắt buộc với 3 lựa chọn rõ ràng** (tuyệt đối không tự tải model ngầm). Khi người dùng đồng ý, `scripts/ocr_chunk_worker.py` chạy cô lập qua PEP 723 (`rapidocr>=3.0` an toàn mảng đa phần tử có dự phòng v1.x, `Global.use_cls=False` chống lật ngược dòng tiếng Việt đứng thẳng trong khi giữ xoay `180°` cấp trang, hỗ trợ `--ocr-lang latin` `PP-OCRv5` `~12 MB` mặc định và `--ocr-lang vi` `PP-OCRv6` `MEDIUM` tự dự phòng an toàn, giới hạn luồng CPU `--max-threads`, phóng đại `native_dpi` cho trang nhỏ, lưu điểm khôi phục `.partial.json` mỗi 10 trang, lưu cache SHA-256 tại `%LOCALAPPDATA%\v-pdf-bookmark\cache\`, và bổ sung chế độ tùy chọn `--mode toc` trích nháp Mục lục nhiều cột/đa tập hỗ trợ lọc `--volume` kèm bắt buộc đối chiếu ảnh `>= 180 DPI` khôi phục nguyên âm dấu kép bên cạnh `--mode headings` mặc định).

### 2. Hiệu chuẩn lệch trang đa neo, Hậu kiểm Toàn Cây & Chia đoạn chỉ để nhận diện
- Giải chính xác offset cho **số trang La Mã (`roman`)**, **độ lệch cố định (`constant`)**, **trang đôi 2-up (`spread_2up`, `scale=0.5`)**, và **lệch giữa sách / tài liệu ghép reset trang về 1 (`piecewise_reset`)** qua chấm điểm đa tín hiệu (bổ trợ nhãn trang `/PageLabels`, ghép tiêu đề 2–3 dòng, thưởng `displayHeading`, phạt chú thích/bảng/chrome, bỏ phiếu theo trọng số tương đồng, cảnh báo từng mục lệch `> 1` trang và loại trang Mục lục dày chữ không chấm dẫn).
- Hỗ trợ **hậu kiểm tự động toàn cây 100% mục** cho PDF có lớp chữ qua `verify-anchors --outline <outline.json> [--local-window 2]` (kèm bộ chống tự loại trang thân bài nhiều tiêu đề) để phân loại chính xác từng mục `exact`, `shifted` (`±1`/`±2` kèm `suggested_page`), `misplaced` (lỗi in đảo chữ số) hoặc `unmatched` mà không sửa tiêu đề gốc.
- Tự động lập `chunk_plan` cho PDF không Mục lục `> 80` trang (`60 trang + 3 trang chồng lấn`) và PDF ghép reset trang `<= 80` trang (cắt theo ranh giới reset), ghép nối thống nhất qua `stitch-chunks` (khử trùng lắp vùng chồng lấn, nâng ranh giới tập mới lên Cấp 1), rồi **ghi outline 1 lần duy nhất lên file PDF gốc nguyên vẹn** — không bao giờ cắt/ghép vật lý làm hỏng liên kết chéo hay cấu trúc PDF.

### 3. Chuẩn tiếng Việt, Kiểu chữ Bookmark Đầu Cuối, Sắp xếp Từ điển A–Z Xác định & Ngân sách Pháp luật
- **Kiểu chữ & Màu sắc Bookmark đầu cuối (`italic`, `bold`, `color`)**: Hỗ trợ gốc 3 thuộc tính tùy chọn theo chuẩn ISO 32000-1 (`"italic": true`, `"bold": true`, `"color": [r, g, b]` trong `[0, 1]` hoặc `"#RRGGBB"`) xuyên suốt `outline.json`, bước chuẩn hóa, ghi 4-tuple PyMuPDF (`zoom=0.0`, giữ nguyên `--collapse-level`), bảo toàn kiểu chữ cũ qua `--mode merge`/`append`, xuất gọn qua `inspect-toc` kèm bộ đếm thống kê (`italic_count`, `bold_count`, `colored_count`), lưu nguyên vẹn trong bộ nhớ đệm phiên (`<sha256_8>/outline.json`), và tự kiểm chứng khứ hồi (`styles_preserved`, `styled_bookmark_count`, dung sai màu `1e-3`, trả `Exit Code 6` nếu thất thoát).
- **Chế độ thứ tự tường minh & Bộ sắp xếp từ điển tiếng Việt A–Z xác định (`sort-outline`)**: Mặc định giữ nghiêm thứ tự đọc vật lý từ trên xuống trên trang dùng chung (`"ordering": "physical_page"`), đồng thời hỗ trợ chế độ tường minh `"alphabetical"` / `"custom"` (`apply --ordering`) tắt cảnh báo lùi trang giả và lệnh con `vpdf_bookmark.py sort-outline [--group-by-letter] [--target-level N] [--parent-title "..."] [--letter-prefix "Vần "]` tách khóa chính trước phần trong ngoặc đơn (*Ba kích (rễ)* luôn đứng trước *Ba kích nhục*), chuẩn bảng chữ cái tiếng Việt (`A < Ă < Â ... D < Đ ... U < Ư`) cùng thứ bậc thanh điệu, gán trang mục cha `Vần X` theo mục con đầu tiên và bảo toàn `100%` kiểu chữ/màu sắc.
- **Giải mã font cũ theo từng span**: Chuyển đổi chính xác `TCVN3` (`.Vn*`, `.Vn*H` chữ hoa) và `VNI-Windows` (`VNI-*`) theo từng span, giữ nguyên các span Unicode đi kèm và từ viết tắt (`UBND`, `HĐQT`, `CNTT`).
- **Chuẩn hóa Unicode NFC & làm sạch tiêu đề**: Xóa dấu chấm dẫn (`.....`), số trang thừa, ký tự điều khiển và chuẩn hóa NFC 100%.
- **Bộ chuẩn hóa cây phân cấp bảo toàn anh em**: Đảm bảo gốc là Cấp 1, bước tăng tối đa `+1`, giữ nguyên quan hệ đồng cấp (`[1, 3, 3, 2] -> [1, 2, 2, 2]`).
- **Trần thích ứng ~250 mục cho văn bản pháp luật**: Giữ toàn bộ `Điều` khi văn bản không có tầng cao hơn (`Phần`/`Chương`/`Mục`) hoặc tổng số mục `<= 250`; chỉ dừng trên mức `Điều` khi có tầng cao hơn và vượt `250` mục (cho phép mở rộng 1 câu qua `--legal-budget 0` hoặc `--max-depth`).

### 4. Cổng an toàn không phá hủy & Kiểm chứng Toàn vẹn 100% Số Trang
- **Xuất nguyên tử mặc định, Chịu khóa thoáng qua đám mây Windows & khóa va chạm đường dẫn**: Ghi sang `<tên_gốc>_bookmarked.pdf` qua tệp tạm `<out>.tmp.<pid>` → `atomic_replace_with_retry` (thử lại có giới hạn ~`3,55` giây trước khóa đọc/quét thoáng qua `WinError 5/32` của OneDrive / Google DriveFS / Windows Defender, `0 ms` độ trễ thêm khi không khóa, dọn tệp tạm qua `unlink_with_retry` trước khi trả `Exit Code 5 / FILE_LOCKED` nếu tệp bị khóa cứng), bảo toàn từng byte file gốc. Hỗ trợ `--if-exists suffix|overwrite|error`, chặn `--out` trùng với `--pdf` (khi không truyền `--in-place`), `--outline` hoặc `<tên_gốc>.bak.pdf`.
- **Bảo vệ chữ ký số `/Sig` 7 vector**: Phát hiện `/SigFlags`, widget chữ ký, xref `/Sig`, từ điển `/Perms` cấp catalog, `/DocTimeStamp`, `/ByteRange` + `/Contents` và kế thừa đệ quy `/FT /Sig` trong `AcroForm.Fields` (Exit Code `4`); cấm `--in-place` ngay cả khi dùng `--allow-signed`.
- **Phòng chống Prompt Injection gián tiếp & kiểm tra thiếu thư viện lõi**: Coi toàn bộ văn bản, tiêu đề bookmark cũ, siêu dữ liệu, liên kết và ảnh trang PDF là dữ liệu không đáng tin cậy; trả JSON lỗi cấu trúc `INVALID_INPUT` (`Exit Code 2`) kèm gợi ý `uv run` nếu thiếu `pymupdf`.
- **Cổng mật khẩu & phân quyền**: Xác thực qua biến môi trường `--password-env` không ghi log mật khẩu (Exit Code `3`), mặc định giữ nguyên mã hóa bằng `PDF_ENCRYPT_KEEP`, và chỉ xuất bản giải mã khi có cờ tường minh `--allow-unlock-copy` kèm cảnh báo tiếng Việt.
- **Kiểm toán Sâu 100% Nút Cây Có Sẵn, Nhận diện Chỉ mục A–Z, Lọc Danh pháp Khoa học IUPAC, Thu gọn Thông minh & Kiểm chứng Toàn vẹn 100% Trang + Kiểu chữ**: Kiểm toán toàn bộ 100% nút cây mục lục sẵn có (không cắt ở 15 mục đầu) theo 5 trạng thái `empty | healthy | degraded | flat | broken`, kèm `detected_ordering` (`physical_page | alphabetical`, tự nhận diện chỉ mục `Vần A..Y` và nhóm anh em A–Z trực tiếp mà không làm yếu khả năng bắt nhảy lùi ngẫu nhiên trên cây theo thứ tự trang), miễn trừ tiền tố danh pháp khoa học/IUPAC (`all-rac-`, `rac-`, `meso-`, `ortho-/meta-/para-`, `alpha-..omega-`, `sn-`), tách riêng `quality_flags` (`non_nfc_title`, `non_monotonic_outline`, `malformed_or_fragment_title`, `large_uncovered_gap` chỉ kích hoạt khi khoảng trống thân bài không miễn trừ mang tính hệ thống: `non_exempt_gap_span_total / page_count >= 25%` / `non_exempt_gap_count >= 3` đạt `>= 20%` tổng trang / `non_exempt_max_gap >= max(120, 35%)`), `ux_flags` (`missing_page_mode_outlines`, `uncollapsed_large_outline`, `nonzero_zoom_dest`, gợi ý `localized_large_gap` cho 1–2 vùng tập ảnh phổ/bảng thuốc thử cục bộ) và `audit_counts` (gồm `italic_count`, `bold_count`, `colored_count`, `large_gap_span_total`) — khóa chặt ghi đè 1-shot trên cây `"degraded"`; xuất đủ 100% nút (gồm kiểu chữ gọn `italic`/`bold`/`color` và `ordering`) qua `inspect-toc`; bộ ghi mặc định giữ trọn mọi cấp bậc (`--max-depth None`, hỗ trợ phụ lục kỹ thuật Cấp `4+`); hỗ trợ `--collapse-level auto|0|1..10`, chỉ đặt `/PageMode /UseOutlines` khi chưa đặt/`UseNone`, thử lại khóa thoáng qua trước `WinError 32` (`Exit Code 5`), và mở lại tệp đối chiếu **100% số trang + kiểu chữ** (`VerificationReceipt` xác minh `stream_dec`, khung hình học/góc xoay, liên kết, biểu mẫu, `/PageLabels`, tệp đính kèm, mã hóa và `styles_preserved` — phân biệt `IDENTICAL`/`RECOMPRESSED` với `CONTENT_DIFF` Exit Code `6`).
- **Chỉnh sửa 1 lượt, `--recalibrate-offset` & Dọn Tạm Cùng Tệp Nguồn Đa Tệp**: Lưu phiên `%TEMP%\v-pdf-bookmark\<sha256_8>\outline.json` (có thể ghi đè qua `VPDF_TEMP_DIR`) để sửa nhanh hoặc dịch lại độ lệch trang theo phân đoạn trong 1 lượt (`--recalibrate-offset "roman=@0,arabic=@4"` / `"arabic:+2"` giữ nguyên 100% tiêu đề) từ file gốc nguyên vẹn; tự động dọn ngay sau `PASS` ảnh kết xuất, `--job-dir`, và mọi thư mục khảo sát tạm `job_*` anh em (`< 1` giờ) chỉ mang `source_sha256` trùng tệp vừa ghi xong trong khi bảo toàn `100%` thư mục `job_*` `< 1` giờ của tệp PDF song song khác, đồng thời tỉa các phiên cũ (`<= 20` LRU, `<= 14` ngày TTL).

---

## Điểm mới trên `v1.4.2` (`QA-025`, `QA-027`, `QA-028`, tương thích ngược `v1.4.1`)
- **Hậu kiểm toàn cây văn xuôi dày đặc từng dòng `< 5` giây (`QA-025`)**: Thay thế đối chiếu túi từ cả trang văn xuôi trong `_identify_outline_toc_pages` bằng đối chiếu chặt từng dòng qua chỉ mục ngược và bổ sung bộ đệm ứng viên đã gập dấu dùng lại một lần (`_build_page_folded_candidates_cache`) trong `verify_outline_entries`, rút thời gian hậu kiểm toàn cây văn xuôi dày từ ~18,8 phút xuống `< 5` giây trong bộ nhớ với độ tương đương toán học `100%` và `0` trang thân bài bị gắn cờ nhầm.
- **Khôi phục `rapidocr>=3.0`, chống lật ngược tiếng Việt & bắt buộc đối chiếu ảnh `>= 180 DPI` dấu kép (`QA-027`)**: Khắc phục lỗi sập chân trị mảng `numpy` nhiều phần tử (`is None` / `len == 0`, không thêm `numpy` vào lõi) cho cả `--mode headings` lẫn `--mode toc`; tắt xoay góc từng dòng (`Global.use_cls=False` / `use_angle_cls=False`) để không lật ngược dòng tiếng Việt đứng thẳng trong khi giữ cơ chế xoay `180°` cấp trang; hỗ trợ đa hồ sơ `--ocr-lang latin` (`PP-OCRv5` `~12 MB` mặc định) và `--ocr-lang vi` (`PP-OCRv6` `MEDIUM` tự dự phòng `latin`); đồng thời quy định bắt buộc đối chiếu trực quan ảnh `>= 180 DPI` trên mọi bản nháp OCR cục bộ để khôi phục nguyên âm dấu kép tiếng Việt (`ệ`, `ễ`, `ậ`).
- **Mục lục đa tập/đa trang `--mode toc`, lọc `--volume`, chốt nối `<= 2` dòng & rãnh `3` cột kháng lệch lề (`QA-028`)**: Trích tách chuẩn tham chiếu đa tập/đa trang (`101 (I)`, `127 (II)`, `90, 99 (I)`, `141 (I), 1155 (II)`) thành mảng `page_refs` có cấu trúc trong khi bảo toàn ngoặc thực vật (`Ba kích (rễ)`), số thập phân, tiền tệ và khoảng năm; bổ sung cờ lọc tập `--volume <VOL>` (`filtered_other_volume_count`, khóa cache riêng theo tập); giới hạn nối dòng liên tiếp tối đa `<= 2` dòng và bảo toàn tiêu đề vần chữ cái độc lập (`A`, `I`, `V`, `Vần A`); đồng thời chuyển dò rãnh `1–3` cột theo khung nội dung thực `[min_x..max_x]` kháng lệch lề trang chẵn/lẻ.

## Điểm mới trên `v1.4.1` (`QA-024`..`QA-026`, tương thích ngược `v1.4.0`)
- **Khôi phục Mục lục `2` cột hơi nghiêng scan, số trang dính dấu chấm đơn & chốt chặn `pending_buf` (`QA-024`)**: Chuẩn hóa số trang dính dấu chấm/phẩy dẫn đơn (`.46`, `.450`, `.454`) trong `_extract_folio_token` và `_split_column_fragments` mà vẫn bảo toàn tuyệt đối số thập phân (`3.5`, `Hệ số 3 .5`), tiền tệ (`USD .50`), viết tắt tên (`.L`) và khoảng năm (`2025 - 2030`); bổ sung ghép cặp tham lam `1–1` số trang lề phải mồ côi theo tâm dọc kháng nghiêng `max(9 pt, 55% cỡ chữ)`; và khóa `pending_buf` không nuốt số trang trần, tiêu đề chữ cái vần đơn (`Y`, `Vần Y`) hay gộp hai mục đánh số/cấu trúc độc lập trong khi vẫn nối mượt tiêu đề dài xuống dòng hợp lệ.
- **Tăng tốc tức thời hậu kiểm toàn cây bằng chỉ mục ngược toàn sách (`QA-025`)**: Lưu đệm ứng viên tiêu đề một lần theo từng trang (`_build_page_candidates_cache` với ngưỡng nối dòng tỷ lệ cỡ chữ `max(28 pt, 1.65 * cỡ chữ)`), lập chỉ mục ngược từ khóa bỏ dấu + 4-gram phủ toàn sách một lần duy nhất giới hạn `rest_pages` về tối đa `top-25` trang (dự phòng tuyến tính chỉ cho sách `<= 40` trang khi chỉ mục trống) giúp hậu kiểm sách nghìn trang hoàn tất trong vài giây (`< 25 ms`/mục trượt) mà vẫn bắt trọn `100%` mục lệch xa hàng trăm trang (`305 -> 1305`); miễn quét toàn sách cho nút vỏ cấu trúc tổng hợp (*Trang bìa*, *Vần A..Z*); và bổ sung đối chiếu tên lõi bỏ tiền tố số thứ tự trong `local_window` kèm xác nhận tiêu đề nổi bật cho tên lõi `<= 3` ký tự không dấu (`1. Và`, `145. Mí`, chống khớp nhầm từ `"và"` trong văn xuôi).
- **Đồng bộ nhất quán cổng Xem trước cho PDF có lớp OCR ẩn (`QA-026`)**: Thống nhất tuyệt đối `SKILL.md` Mục 3 Bước 1 với Mục 4 Điều kiện 3 và Hiến chương `v1.4.0` Nguyên tắc III — luôn khóa 1-shot và hoàn tất hậu kiểm toàn cây `verify-anchors --outline` trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi, bảo toàn `100%` lược đồ và đúng `13/13` tệp runtime.

## Điểm mới trên `v1.4.0` (`QA-018`..`QA-023`, tương thích ngược `v1.3.0`)
- **Bảo toàn khoảng trắng khổ điểm ảnh cao & tách Mục lục 2 cột rãnh dọc động (`QA-018`, `QA-019`)**: Không bao giờ xóa span khoảng trắng, quy đổi ngưỡng lọc ký tự trang trí theo `max(36 pt, 4,5% chiều cao trang)`, tự tổng hợp dấu cách khe ngang qua `needs_gap_space` (bảo vệ dấu tiếng Việt xếp chồng), cắt đôi dòng xuyên rãnh cột (`gap_x >= max(24 pt, 1.65 * max_size)`), tự dò rãnh trắng dọc lệch tâm `[0.32W..0.68W]` kèm dung sai co giãn theo cỡ chữ, và bảo vệ Mục lục 1 cột có số trang căn phải (`right_page_token_ratio >= 0.70`).
- **Tăng tốc 23x+ đọc chữ, trích lười `verify-anchors` & chỉ mục `O(N)` hậu kiểm toàn cây (`QA-020`)**: Tắt `TEXT_PRESERVE_IMAGES` trên mọi lệnh `page.get_text("dict", ...)` (`TEXT_DICT_NO_IMAGES_FLAGS`), bổ sung trích lười 2 pha theo cửa sổ mốc (`pages_extracted`, `lazy_fallback_triggered`) trong `verify-anchors --anchors`, tối ưu `_detect_sliding_window_chrome` bằng `bisect` (`O(N log N)`), và dùng chỉ mục từ khóa đảo ngược trong `_identify_outline_toc_pages` cho `verify-anchors --outline`.
- **Cổng an toàn PDF ảnh quét có lớp chữ OCR ẩn (`QA-021`)**: Nhận diện PDF ảnh quét nhúng sẵn lớp văn bản OCR (`text_health.is_ocr_layered`, `text_health.pdf_producer` chuẩn NFC, `ocr_verification_required`), giữ nguyên `classification` tương thích ngược, khóa cứng `one_shot_eligible: false`, và yêu cầu hậu kiểm toàn cây `verify-anchors --outline` kèm rà lỗi chữ số trang/tiêu đề OCR trước khi bàn giao.
- **Miễn trừ bảng tra cứu cuối sách & chốt chặn thứ tự đơn điệu (`QA-022`, `QA-023`)**: Miễn trừ khoảng trống bảng tra cứu/chỉ mục/tài liệu tham khảo/phổ đối chiếu không bung mục con (`exempt_gap_count`, `non_exempt_gap_count`, `non_exempt_gap_span_total`) khỏi hạ cấp `large_uncovered_gap` (nhánh `>= 3` khoảng thân bài cần `>= 20%` tổng trang), và khóa cứng `detected_ordering: "physical_page"` khi tổng số bước nhảy lùi bằng `0` (kể cả trên từ điển `Vần A..L`).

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
| `probe` | Khảo sát metadata, `/Sig` 7 vector, mật khẩu/quyền sửa, kiểm toán toàn cây `existing_toc` (`degraded`, `detected_ordering`, lọc IUPAC & khoảng trống hệ thống/cục bộ, `quality_flags`, `ux_flags`, `audit_counts` gồm số đếm kiểu chữ, `existing_toc_review_required`, `existing_toc_action`), `full_visual_sweep_required` (sách scan `> 300` trang), `TextLayerHealth`, `page_sizes`, ứng viên Tầng 1/2/3 và `chunk_plan` (hỗ trợ `--pages` mở & `--password-env`). |
| `inspect-toc` | Xuất trọn vẹn 100% nút cây mục lục sẵn có (không cắt 15 mục đầu) kèm kiểu chữ gọn `italic`/`bold`/`color`, `detected_ordering` và báo cáo chẩn đoán chi tiết (`non_nfc_entries`, `backward_jumps`, `malformed_entries`, `uncovered_gaps`, `level_counts`, thống kê kiểu chữ) với tùy chọn `--export-outline <outline.json>` sẵn sàng sửa & `apply` (hỗ trợ `--password-env`). |
| `render-pages` | Xuất ảnh nền đục RGB lưới tùy chỉnh (`--grid-cols` × `--grid-rows` `1..4`, mặc định `2×2` ở `96 DPI`) hoặc ảnh đơn `single` (`>= 180 DPI`) với nén JPEG/PNG thuần `pymupdf` (`--format auto|jpeg|png`, `--jpeg-quality` `30..95`, 0 Pillow), thống kê `total_bytes`, `--crop left,top,width,height` và dải trang mở `--pages` vào `%TEMP%\v-pdf-bookmark\`. |
| `verify-anchors` | Hiệu chuẩn độ lệch số trang in ↔ số trang PDF (`--anchors`: `roman`, `constant`, `spread_2up`, `piecewise_reset` qua chấm điểm đa tín hiệu + `/PageLabels`) HOẶC hậu kiểm tự động toàn cây 100% mục (`--outline <outline.json> [--local-window 2]`) bắt trọn `exact`, `shifted`, `misplaced`, `unmatched` mà không sửa tiêu đề gốc. |
| `stitch-chunks` | Ghép các tệp `RecognitionChunk`, khử trùng lắp vùng chồng lấn, chuẩn hóa cấp độ toàn cục, nâng ranh giới reset lên Cấp 1 và xuất `BookmarkOutlineDocument` (hỗ trợ `--password-env`). |
| `sort-outline` | Sắp xếp xác định các nhóm anh em mục tiêu trong `outline.json` theo chuẩn từ điển tiếng Việt (tách khóa chính trước ngoặc đơn, bảng chữ cái `A Ă Â..D Đ..U Ư` & thanh điệu), tùy chọn gom nhóm vần (`--group-by-letter`, `--letter-prefix "Vần "`, `--target-level`, `--parent-title`) trỏ đúng trang mục con đầu tiên, đặt `"ordering": "alphabetical"` và bảo toàn `100%` kiểu chữ/màu sắc. |
| `apply` | Kiểm tra schema (gồm `italic`/`bold`/`color` & `ordering`) & ràng buộc SHA-256 file gốc, giữ trọn mọi cấp bậc mặc định (`--max-depth None`), hỗ trợ `--ordering`, `--collapse-level`, `--recalibrate-offset`, `--mode replace|merge|append` (bảo toàn kiểu chữ cũ) và `--job-dir`, thực thi cổng `/Sig` 7 vector, mã hóa & va chạm đường dẫn, ghi nguyên tử có thử lại khóa thoáng qua, mở panel `/UseOutlines`, kiểm chứng toàn vẹn 100% số trang + kiểu chữ, lưu đệm kiểu chữ/thứ tự và tự dọn các thư mục tạm `job_*` cùng mã nguồn sau `PASS`. |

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
├── pyproject.toml                 # Cấu hình phụ thuộc cốt lõi & phát triển (v1.4.2)
├── scripts/
│   ├── vpdf_bookmark.py           # Điểm vào CLI thống nhất PEP 723 (probe, inspect-toc, render-pages, verify-anchors, stitch-chunks, sort-outline, apply)
│   ├── _vn_encoding.py            # Giải mã TCVN3/VNI theo span, chuẩn hóa NFC, sắp xếp từ điển tiếng Việt, thử lại khóa thoáng qua & TextLayerHealth
│   ├── _toc_sanitizer.py          # Chuẩn hóa cây phân cấp, xác thực kiểu chữ/thứ tự, sắp xếp A-Z xác định, trần pháp luật ~250 & kiểm tra schema
│   ├── _pdf_probe.py              # Kiểm tra `/Sig` 7 vector & kiểm toán/xuất 100% TOC (nhận diện A-Z, IUPAC & khoảng trống hệ thống/cục bộ), Tầng 1/2/3, nén JPEG/lưới động & `chunk_plan`
│   ├── _chunk_stitcher.py         # Hiệu chuẩn offset đa tín hiệu, hậu kiểm 100% cây outline & ghép đoạn toàn cục
│   ├── _pdf_writer.py             # Ghi 4-tuple kiểu chữ, thu gọn thông minh, chịu khóa thoáng qua, kiểm chứng toàn vẹn 100% trang/kiểu chữ & dịch offset 1 lượt
│   ├── ocr_chunk_worker.py        # Worker RapidOCR cục bộ cô lập (`rapidocr>=3.0` an toàn mảng, `Global.use_cls=False`, `--ocr-lang latin|vi`, `--mode headings|toc`, `--volume`, khôi phục 10 trang, xoay 180°)
│   └── install.ps1                # Trình cài đặt global Windows 13 tệp dùng -LiteralPath
├── references/
│   ├── outline-schema.json        # JSON Schema chuẩn (Draft 2020-12)
│   ├── vietnamese-patterns.md     # Mẫu cấu trúc văn bản pháp luật/học thuật, Cấp 4+ & thứ tự đọc vật lý trên trang dùng chung
│   └── pdf-edge-cases.md          # Sổ tay xử lý tình huống biên (offset, lệch ±1 sách >300 trang, ngân sách ảnh <=25 MB, chữ ký 7 vector)
└── tests/                         # Bộ kiểm thử tự động tổng hợp pytest + kiểm tra chéo bằng pypdf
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
