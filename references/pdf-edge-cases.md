# PDF Edge-Case Playbook: V-PDF Bookmark

Sổ tay xử lý các tình huống biên khó trong thực tế tài liệu PDF tiếng Việt và môi trường Windows.

---

## 1. Độ lệch Số trang (Page Offset Drift, Roman Front-Matter, 2-Up & Reset)

| Tình huống | Triệu chứng | Cơ chế xử lý chuẩn |
| :--- | :--- | :--- |
| **Phần mở đầu số La Mã (`i..xx`)** | Trang in `1` nằm ở trang vật lý `15`; các mục mở đầu ghi `i, iii, v`. | `verify-anchors` tách phân đoạn `mode: "roman"` riêng với phân đoạn `mode: "constant"` cho thân bài Ả Rập. |
| **Trang phụ bản / thiếu trang scan giữa sách** | Đầu sách `offset = +12`, từ Chương 5 trở đi đột ngột nhảy thành `+16`. | Phân bố `>= 3` mốc đầu–giữa–cuối (thêm mốc theo chặng trên sách dài). Nếu độ lệch đổi giữa chừng, chia thành nhiều `OffsetSegment` (`piecewise_reset`) và gắn `warning` nếu lệch bất thường để hạ xuống cổng Preview. |
| **Sách scan 2 trang/khổ (2-up spread)** | Hai trang in liên tiếp (ví dụ `14` & `15`) nằm trên cùng 1 trang vật lý. | `verify-anchors` kiểm tra độ dốc `d(physical) / d(printed) ~= 0.5`, trả `mode: "spread_2up", scale: 0.5` và công thức ánh xạ tuyến tính theo nửa trang. |
| **Hồ sơ ghép nhiều văn bản (Reset về trang 1)** | Một file PDF 150 trang ghép 3 báo cáo/phụ lục, mỗi phần đánh số lại từ `1`. | `probe --pages` phát hiện `detected_page_resets`; `stitch-chunks` nâng ranh giới tài liệu mới lên **Level 1** và áp dụng hiệu chuẩn từng đoạn (`piecewise_reset`), sau đó ghi **1 lần duy nhất** lên PDF gốc nguyên vẹn (tuyệt đối không cắt vật lý PDF). |
| **Lệch trang cục bộ `±1` của nhà xuất bản trên sách tra cứu dày (`> 300` trang)** | Dù 3–18 điểm mốc đầu–giữa–cuối khớp `100%`, bản in Mục lục của nhà xuất bản vẫn chứa hàng chục cụm chuyên luận lệch cục bộ `+1`/`-1` trang hoặc lỗi in đảo chữ số lệch hàng chục trang (vd. Dược điển / Từ điển). | **PDF ảnh quét `> 300` trang (`full_visual_sweep_required == true`)**: tắt 1-shot 3 điểm mốc và **bắt buộc quét lưới trực quan kiểm chứng 100% thân bài** bằng lưới JPEG gọn (`--mode grid --grid-cols 3 --grid-rows 2 --format jpeg --jpeg-quality 65 --dpi 75..90`, chia từng lô 15–20 tờ giữ tổng dung lượng ảnh phiên `<= 25 MB`). **PDF có lớp chữ**: chạy hậu kiểm tự động toàn cây `verify-anchors --pdf <pdf> --outline <outline.json> --local-window 2 --out <verify.json>` để phát hiện `100%` mục `shifted` (`±1`/`±2`), `misplaced` (lỗi in đảo chữ số) và `unmatched` mà không tự sửa tiêu đề gốc. |

### Ngân sách Dung lượng Ảnh Thị giác Phiên (`<= 25 MB` vs trần `64 MB` HTTP 413)

- Luôn giữ tổng `total_bytes` ảnh nạp vào ngữ cảnh một phiên hội thoại **`<= 25 MB`** (an toàn sâu dưới trần gói tin `64 MB` gây lỗi `HTTP 413 Request Entity Too Large`).
- Mặc định `render-pages --format auto` giữ `.png` không suy hao cho lô nhỏ `<= 6` trang đơn và tự động chuyển sang `.jpg` thuần `pymupdf` (giảm `5x–15x` dung lượng, 0 phụ thuộc Pillow) cho mọi tờ lưới và lô `> 6` trang.
- Khuyến nghị cấu hình lưới theo mục đích:
  - **Quét kiểm chứng 100% thân bài sách lớn (`> 300` trang)**: `--mode grid --grid-cols 3 --grid-rows 2 --format jpeg --jpeg-quality 65 --dpi 80` (~`12–18 MB` cho 600 trang thân bài).
  - **Đọc Mục lục nhiều cột chữ nhỏ**: `--mode grid --grid-cols 2 --grid-rows 1 --format jpeg --jpeg-quality 82 --dpi 180` (2 trang cao cạnh nhau, giữ sắc nét dấu chồng tiếng Việt).

---

## 2. Font Tiếng Việt Cũ (`TCVN3` / `VNI-Windows`) & Lớp OCR Ẩn Hỏng (`hybrid_fake_ocr`)

- **Giải mã theo từng `span` (`scripts/_vn_encoding.py`)**:
  - Nhiều tài liệu Việt Nam trộn lẫn font `TCVN3` (`.VnTime`, `.VnArial`, `.VnTimeH`, `.VnAvantH`) hoặc `VNI-Windows` (`VNI-Times`, `VNI-Helve`, `VNI-Aptima`) chung trang với font Unicode (`Times New Roman`, `Arial`).
  - **Nguyên tắc**: Chỉ giải mã các `span` có tên font khớp `TCVN3` hoặc `VNI-Windows`; giữ nguyên 100% các `span` Unicode đứng cạnh, rồi chuẩn hóa toàn chuỗi về **Unicode NFC**.
  - Lưu ý chữ hoa `.Vn*H` (ví dụ `.VnTimeH`, `.VnArialH`): font in hoa toàn bộ của TCVN3, sau khi giải mã cần chuyển hoa đúng dấu tiếng Việt.
- **Lớp chữ OCR ẩn hỏng (`hybrid_fake_ocr`) & Phông `/Identity-H` thiếu `/ToUnicode`**:
  - Khi trang có ảnh nền phủ `>= 85%` diện tích trang kèm tỷ lệ ký tự thay thế `\ufffd`, vùng PUA (`U+E000..U+F8FF`), hoặc tỷ lệ từ vỡ dấu tiếng Việt cao (`mojibake_ratio >= 0.15`), hệ thống phân loại `hybrid_fake_ocr`.
  - Khi tài liệu chứa phông `/Identity-H` hoặc `/Identity-V` bị thiếu bảng ánh xạ `/ToUnicode` (`missing_tounicode_font_count > 0`) đi kèm tỷ lệ ký tự hệ chữ ngoại lai `exotic_script_ratio > 0.15` (dù không xuất hiện `\ufffd`), hệ thống cũng tự động phân loại `hybrid_fake_ocr`: lớp chữ trích xuất ra ký tự ngoại lai nhưng bố cục số trang vẫn có thể đọc trực quan trên ảnh.
  - **Hành động**: KHÔNG tin tưởng lớp chữ hỏng để ghi vào bookmark; luôn đọc tiêu đề trực quan trên ảnh đơn trang nền đục **`>= 180 DPI`** (`render-pages --mode single --dpi 180`, kết hợp `--crop left,top,width,height` cho Mục lục chữ nhỏ nhiều cột) hoặc đề xuất nhánh OCR cục bộ tùy chọn nếu `> 30` trang không có Mục lục.
- **Đọc Mục lục trực quan & Kiểm chứng trang mở đầu chương (`13/15`, `18/19`, `3/8` & `N-1` preview anti-match)**:
  - **Chữ số dễ nhìn nhầm khi đọc ảnh**: Kiểm tra kỹ các cặp chữ số dễ nhầm trên bản scan mờ (`13/15`, `18/19`, `3/8`) bằng `render-pages --mode single --dpi 180 --crop ...` phóng to đúng cột số trang khi phát hiện sai lệch điểm neo.
  - **Tránh khớp dòng xem trước trang liền trước (`N-1` preview anti-match)**: Khi đối chiếu trang mở đầu chương, luôn xác nhận **dòng tiêu đề mở đầu thực sự** của chương chứ không khớp nhầm đoạn giới thiệu nhắc tên chương ở cuối trang `N-1` hoặc dòng chú thích tác giả trong ngoặc đơn `(Author, 2020)`.

---

## 3. Bảo vệ Chữ ký số Đa lớp (7 Vector `/Sig`), Mật khẩu & Quyền Chỉnh sửa

- **Phát hiện chữ ký số 7 vector** (không dùng `Document.is_signed` vì không tồn tại trong PyMuPDF):
  1. `doc.get_sigflags() > 0`
  2. Quét widget từng trang: `widget.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE` hoặc `getattr(widget, "is_signed", False)`
  3. Quét bảng xref: `doc.xref_get_key(xref, "Type")[1] == "/Sig"` hoặc `doc.xref_get_key(xref, "FT")[1] == "/Sig"`
  4. Từ điển quyền hạn cấp catalog `/Perms` chứa `/DocMDP`, `/UR3` hoặc `/UR` (`has_perms_lock`)
  5. Dấu thời gian chứng thực `/Type /DocTimeStamp` hoặc `/SubFilter /ETSI.RFC3161` (`doctimestamp_count`)
  6. Từ điển chứa đồng thời `/ByteRange` và `/Contents` (`byterange_sig_count`)
  7. Duyệt đệ quy chống vòng lặp cây `/AcroForm` -> `/Fields` -> `/Kids` phát hiện `/FT /Sig` kế thừa (`inherited_acroform_sig_count`)
- **Quy tắc hành xử**:
  - Thiếu `--allow-signed` → trả **Exit Code `4`** (`SIGNATURE_CONSENT_REQUIRED`), không tạo tệp đích.
  - Kết hợp `--in-place` trên tệp có chữ ký số → **CẤM TUYỆT ĐỐI** (luôn trả Exit Code `4`, kể cả khi có `--allow-signed`).
- **Mật khẩu & Quyền (`Exit Code 3`)**:
  - Truyền mật khẩu qua biến môi trường tạm `--password-env VPDF_PASSWORD` (không truyền trên dòng lệnh, không in/log).
  - Luôn kiểm tra `auth_ok = bool(doc.authenticate(pw))` — **không** kiểm tra lại `doc.needs_pass` vì thuộc tính này vẫn giữ `True` sau khi xác thực.
  - Nếu `doc.is_encrypted` và `(doc.permissions & pymupdf.PDF_PERM_MODIFY) == 0`: yêu cầu xác nhận rõ từ người dùng và chỉ xuất bản sao khi có `--allow-unlock-copy`.

---

## 4. An toàn Trang Xoay (`90°/180°/270°`), `CropBox` & `/PageMode`

- **Đích nhảy cấp trang (`zoom == 0`)**:
  - Luôn xuất bookmark cấp trang `[level, title, page]` với đích `zoom = 0` (kế thừa mức thu phóng hiện tại của trình đọc), không gắn tọa độ `y` trong v1 để tránh lỗi nhảy lệch khung trên trang xoay `90°/270°` hoặc có `CropBox != MediaBox`.
- **Bảo toàn `/PageMode` hiện có**:
  - Chỉ gọi `doc.set_pagemode("UseOutlines")` khi `/PageMode` hiện tại là `""` hoặc `"UseNone"` (và không truyền `--no-open-panel`).
  - Tuyệt đối giữ nguyên `"FullScreen"` (bài trình chiếu), `"UseAttachments"`, `"UseThumbs"`, `"UseOC"`.

---

## 5. An toàn Hệ thống Windows, Google DriveFS & Khóa Tệp (`WinError 32`)

- **Ký tự ngoặc vuông `[Skill]` & tiếng Việt trong đường dẫn**:
  - Trong PowerShell, mọi lệnh (`Test-Path`, `Copy-Item`, `Get-ChildItem`, `Set-Location`, `Remove-Item`) **BẮT BUỘC dùng `-LiteralPath`** để tránh diễn giải `[Skill]` thành mẫu wildcard.
  - Trong Python, luôn dùng `pathlib.Path` và ép UTF-8 stdio (`sys.stdout.reconfigure(encoding="utf-8")`), đọc JSON bằng `encoding="utf-8-sig"`, ghi UTF-8 không BOM (`encoding="utf-8"`).
  - Không dùng bí danh `python3` trên Windows (tránh Microsoft Store stub); luôn dùng `python` (hoặc `uv run`).
- **Cách ly tệp tạm, Chịu khóa thoáng qua Windows (OneDrive / Google DriveFS / Defender) & Phục hồi `WinError 32`**:
  - Mọi tệp trung gian (`probe.json`, `calibration.json`, `outline.json`, `renders/*.png`, `chunks/*.json`) nằm hoàn toàn trong `%TEMP%\v-pdf-bookmark\<sha256_8>\`; 0 tệp tạm trong thư mục chứa PDF người dùng.
  - Ghi đầu ra nguyên tử: lưu sang `<out>.tmp.<pid>` rồi gọi `atomic_replace_with_retry(tmp, out)` (tự động thử lại có giới hạn tổng ~`3,5` giây theo lịch `(0.15, 0.30, 0.60, 1.00, 1.50)` giây chỉ cho khóa đọc/quét thoáng qua `PermissionError` / `WinError 5` / `WinError 32` / `EACCES` / `EBUSY` của OneDrive, Google DriveFS và Windows Defender — `0 ms` độ trễ thêm khi không khóa, dừng ngay không thử lại với lỗi phi-khóa như `ENOSPC`). Nếu tệp đích thực sự đang bị khóa cứng trên trình đọc PDF (Foxit/Acrobat/Edge) sau hết cửa sổ thử lại, script dọn tệp `.tmp.<pid>` qua `unlink_with_retry` (tránh bỏ sót tệp tạm hàng trăm MB) và trả **Exit Code `5`** (`FILE_LOCKED`) để Agent hướng dẫn người dùng đóng trình đọc hoặc lưu tên mới.

---

## 6. Tinh chỉnh Kiểm toán Khoa học / Dược điển (Danh pháp IUPAC & Khoảng trống Hệ thống vs Cục bộ)

- **Miễn trừ tiền tố danh pháp hóa học / khoa học viết thường (IUPAC)**:
  - Bộ kiểm toán tiêu đề (`scripts/_pdf_probe.py`) miễn trừ các tiền tố danh pháp viết thường hợp lệ (`all-rac-`, `rac-`, `dl-`, `meso-`, `endo-`, `exo-`, `syn-`, `anti-`, `ortho-`, `meta-`, `para-`, `alpha-`, `beta-`, `gamma-`, `delta-`, `omega-`, `cyclo-`, `poly-`, `mono-`, `di-`, `tri-`, `tetra-`, `penta-`, `sn-`, `e.g.`, `i.e.`) và mẫu tiền tố kỹ thuật chữ thường nối gạch ngang với phần gốc viết hoa (`all-rac-Alpha Tocopherol`, `sn-Glycerol`) khỏi cờ `orphan_fragment`, trong khi vẫn bắt chính xác `100%` các mảnh vỡ dòng gãy chữ thường thực sự (`vỏ cành)`, `tinh dầu`, `của các dẫn chất tinh khiết`).
- **Phân biệt Khoảng trống Hệ thống (`large_uncovered_gap`) với Vùng Phổ/Bảng Tra cứu Cục bộ (`localized_large_gap`)**:
  - Trước khi xét ngưỡng hệ thống, bộ kiểm toán (`scripts/_pdf_probe.py`) tách các khoảng trống lớn bắt đầu tại tiêu đề phụ trợ/bảng tra cứu không bung mục con (chẳng hạn `Bảng tra`, `Chỉ mục`, `Index`, `Tài liệu tham khảo`, `References`, `Bibliography`, `Danh mục hình/bảng/từ viết tắt/ký hiệu`, `Chuẩn bị phổ`, `Phổ đối chiếu`) sang `exempt_gap_count`; phần còn lại thuộc nhóm thân bài không miễn trừ (`non_exempt_gap_count`, `non_exempt_gap_span_total`).
  - Chỉ đưa `"large_uncovered_gap"` vào `quality_flags` (hạ cấp `status` xuống `"degraded"`) khi thiếu hụt **thân bài không miễn trừ** mang tính hệ thống: `non_exempt_gap_span_total / page_count >= 25%`, HOẶC có `non_exempt_gap_count >= 3` đồng thời `non_exempt_gap_span_total / page_count >= 20%`, HOẶC khoảng trống thân bài không miễn trừ lớn nhất `non_exempt_max_gap >= max(120, int(page_count * 0.35))`.
  - Khi các khoảng trống lớn đều thuộc vùng bản in gốc đặc thù không chia tiểu mục (như tập ảnh phổ hồng ngoại, bảng thuốc thử, chỉ mục tra cứu cuối sách) hoặc nhóm thân bài không đạt ngưỡng hệ thống trên, hệ thống giữ nguyên trạng thái `"healthy"`, ghi nhận cờ gợi ý hiển thị `"localized_large_gap"` trong `ux_flags`, và vẫn xuất đầy đủ danh sách `uncovered_gaps` trong `inspect-toc` để người dùng tra cứu khi cần.

---

## 7. Tài liệu Ảnh quét Khổ Điểm ảnh Cao Có Lớp Chữ OCR Ẩn & Tinh chỉnh Kiểm toán (`v1.4.0`, `QA-018`..`QA-023`)

- **Bảo toàn khoảng trắng khổ điểm ảnh cao (`QA-018`)**:
  - Trên các PDF scan khổ lớn (như `1576×2050 pt` nơi chữ văn bản thường cao `38–44 pt`), bộ trích xuất (`scripts/_pdf_probe.py`) **không bao giờ xóa span chỉ chứa khoảng trắng**, đồng thời quy đổi ngưỡng lọc ký tự trang trí khổng lồ theo tỷ lệ chiều cao trang: `max(36 pt, 4,5% chiều cao trang)`.
  - Hàm dùng chung `needs_gap_space` (`scripts/_vn_encoding.py`) tự tổng hợp đúng một khoảng trắng tại khe hở ngang giữa các từ rời (`dx > max(1.5, min_size * 0.15)`) trên toàn bộ nhánh trích xuất mà không bao giờ tách vỡ dấu tiếng Việt xếp chồng.
- **Tách Mục lục 2 cột rãnh dọc động `[0.32W..0.68W]` & bảo vệ 1 cột căn phải (`QA-019`)**:
  - Dòng ngang xuyên rãnh cột rộng (`gap_x >= max(24 pt, 1.65 * max_size)`) được cắt làm hai mảnh độc lập trước khi phân cột; dung sai gom hàng và nối tiêu đề xuống dòng trong `_parse_column_toc_lines` co giãn theo cỡ chữ.
  - `_split_column_fragments` quét động rãnh trắng dọc tối ưu trong dải `[0.32W..0.68W]` thay vì khóa cứng tâm `0.50W`, đồng thời từ chối tách nếu cụm ngay bên phải chỉ chứa số trang rời (`right_page_token_ratio >= 0.70`), bảo vệ Mục lục 1 cột có số trang căn lề phải.
- **Tắt `TEXT_PRESERVE_IMAGES`, trích lười `verify-anchors` & chỉ mục `O(N)` (`QA-020`)**:
  - Mọi lệnh `page.get_text("dict", ...)` truyền `flags=TEXT_DICT_NO_IMAGES_FLAGS` (xóa cờ `TEXT_PRESERVE_IMAGES`), tăng tốc `23x+` trên PDF ảnh nền nặng mà giữ `100%` độ chính xác chữ/tọa độ.
  - `verify-anchors --anchors` trích lười 2 pha (Pass 1 cửa sổ `[printed ± window]` + biên chạy lề, báo `pages_extracted` & `lazy_fallback_triggered`; Pass 2 mở rộng toàn sách chỉ khi mốc thiếu số trang in hoặc trượt cửa sổ gần).
  - `_detect_sliding_window_chrome` dùng `bisect_left`/`bisect_right` (`O(N log N)`) và `_identify_outline_toc_pages` dùng chỉ mục từ khóa đảo ngược cho `verify-anchors --outline`.
- **Cổng an toàn PDF ảnh quét có lớp chữ OCR ẩn (`is_ocr_layered`, `pdf_producer`, `ocr_verification_required` — `QA-021`)**:
  - `assess_text_layer_health` giữ nguyên `classification` để tương thích ngược, bổ sung `is_ocr_layered` (`True` khi lớp chữ đọc được kèm `full_page_image_ratio >= 85%`, hoặc `>= 50%` đi cùng `producer`/`creator` khớp ABBYY/FineReader/Tesseract/OCRmyPDF/OmniPage/Readiris/Paper Capture/OCR) và `pdf_producer` chuẩn hóa NFC (`<= 200` ký tự).
  - Khi `is_ocr_layered == True`, `probe` bật `ocr_verification_required: true` và **khóa cứng `one_shot_eligible: false`**, yêu cầu bắt buộc hậu kiểm toàn cây `verify-anchors --outline` và rà soát lỗi chữ số trang/tiêu đề OCR (như `305->1305`, `867->1867`, số thứ tự dính chữ số đầu dòng) trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi.
- **Miễn trừ khoảng trống bảng tra cứu cuối sách & chốt chặn thứ tự đơn điệu (`QA-022`, `QA-023`)**:
  - `_analyze_existing_toc` tách khoảng trống lớn bắt đầu tại tiêu đề phụ trợ/bảng tra cứu không bung mục con (`Bảng tra`, `Chỉ mục`, `Index`, `Tài liệu tham khảo`, `References`, `Bibliography`, `Danh mục hình/bảng/từ viết tắt/ký hiệu`, `Chuẩn bị phổ`, `Phổ đối chiếu`) vào `exempt_gap_count`; chỉ hạ cấp `large_uncovered_gap` (`degraded`) dựa trên nhóm **thân bài không miễn trừ** (`non_exempt_gap_span_total >= 25%` tổng trang, HOẶC `non_exempt_gap_count >= 3` đạt `>= 20%` tổng trang, HOẶC `non_exempt_max_gap >= max(120, 35%)`). Danh sách `uncovered_gaps` vẫn hiển thị đầy đủ để minh bạch và gắn `localized_large_gap` trong `ux_flags` khi không vi phạm.
  - `_detect_outline_ordering` luôn trả `"physical_page"` khi tổng số bước nhảy lùi (`backward_jump_count + sibling_backward_count + child_before_parent_count`) bằng `0`, ngay cả khi cây có tiêu đề nhóm `Vần A..L`.

---

## 8. Mục lục 2 Cột Hơi Nghiêng Scan, Chỉ mục Ngược Toàn Sách & Đồng bộ Cổng Xem trước OCR Ẩn (`v1.4.1`, `QA-024`..`QA-026`)

- **Mục lục `2` cột hơi nghiêng khi quét, số trang dính dấu chấm đơn & chốt chặn `pending_buf` (`QA-024`)**:
  - **Chuẩn hóa số trang dính dấu chấm/phẩy dẫn đơn (`.46`, `.450`, `.454`)**: `_extract_folio_token(..., allow_leading_dot=True)` làm sạch số trang lề phải ở cả hàng 1 mảnh và 2 mảnh (đồng thời giữ cổng bảo vệ Mục lục `1` cột trong `_split_column_fragments`), tuyệt đối không cắt nhầm số thập phân (`Mục 3.5`, `Hệ số 3 .5`), tiền tệ (`USD .50`, `$ .50`), viết tắt tên (`Nguyễn Văn .L`) hay khoảng năm (`2025 - 2030`).
  - **Ghép cặp `1–1` số trang trục lề phải kháng độ nghiêng scan**: phát hiện trục phải từ cả hàng đa mảnh lẫn mảnh số trang đứng rời ở nửa phải cột, rồi ghép tham lam `1–1` theo khoảng cách tâm dọc tăng dần trong ngưỡng tỷ lệ cỡ chữ `max(9 pt, 55% cỡ chữ lớn hơn)` mà không tranh chiếm số trang của dòng kề cận.
  - **Chốt chặn an toàn cho bộ nối dòng xuống hàng `pending_buf`**: không bao giờ nạp số trang trần mồ côi hoặc tiêu đề chữ cái vần đơn (`Y`, `Vần Y`) vào `pending_buf`, và tự xả `pending_buf` khi gặp mục đánh số hoặc đề mục cấu trúc mới độc lập (`52‐ ...`, `Chương ...`), trong khi vẫn nối mượt các tiêu đề dài xuống dòng hợp lệ (kể cả dòng gãy khoảng năm `2025 - 2030`).
- **Chỉ mục ngược toàn sách cho `verify-anchors --outline`, miễn quét nút vỏ cấu trúc & đối chiếu tên lõi danh mục (`QA-025`)**:
  - **Bộ đệm ứng viên trang một lần & chỉ mục ngược toàn sách**: `_build_page_candidates_cache` tính sẵn ứng viên 1/2/3 dòng một lần mỗi trang (ngưỡng nối dòng tỷ lệ `max(28 pt, 1.65 * cỡ chữ)` cho tài liệu khổ điểm ảnh cao); `_build_outline_page_search_index` lập chỉ mục ngược từ khóa bỏ dấu tiếng Việt kết hợp 4-gram phủ (`_covering_fourgrams`) giới hạn bước dự phòng `rest_pages` về tối đa `top-25` trang ứng viên (giữ dự phòng tuyến tính chỉ cho sách `<= 40` trang khi chỉ mục trống), rút thời gian mỗi mục trượt xuống `< 25 ms` mà vẫn bắt `100%` lỗi nhảy xa hàng trăm trang (`305->1305`).
  - **Miễn quét toàn sách cho nút vỏ cấu trúc tổng hợp**: các nút như *Trang bìa*, *Bìa trước/sau/lót/gấp*, *Cover*, *Vần A..Z* nếu trượt `local_window` sẽ bỏ qua `wide_window` và `rest_pages` (không đốt thời gian quét toàn sách và không sinh cảnh báo lạc trang giả).
  - **Đối chiếu bổ sung tên lõi bỏ tiền tố số thứ tự danh mục**: khi mục mở đầu bằng số thứ tự (`1. Và`, `145. Mí`, `401. Tinh hoa đẹp`) trượt khớp nguyên chuỗi trong `local_window`, hệ thống thử đối chiếu thêm bằng phần tên lõi đã bỏ số thứ tự; với tên lõi cực ngắn (`<= 3` ký tự sau bỏ dấu), bắt buộc đi kèm dấu hiệu tiêu đề nổi bật (cỡ chữ lớn/in đậm, top 5 đầu trang hoặc khớp trọn dòng độc lập) để ngăn khớp nhầm vào từ nối trong văn xuôi.
- **Nhất quán cổng Xem trước cho tài liệu ảnh quét có lớp chữ OCR ẩn (`QA-026`)**:
  - Thống nhất tuyệt đối giữa `SKILL.md` Mục 3 Bước 1, Mục 4 Điều kiện 3 và Hiến chương `v1.4.0` Nguyên tắc III: luôn khóa `one_shot_eligible: false` và bắt buộc hoàn tất hậu kiểm đối chiếu toàn cây `verify-anchors --outline` kèm rà soát bất thường chữ số trang OCR **trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi**.

---

## 9. Khôi phục `rapidocr>=3.0`, Hậu kiểm Văn Xuôi Dày Từng Dòng & Mục lục Đa Tập / `3` Cột Lệch Lề (`v1.4.2`, `QA-025`, `QA-027`, `QA-028`)

- **Khôi phục nhánh nhận dạng ký tự cục bộ tùy chọn trên `rapidocr>=3.0`, tắt `Global.use_cls` & đối chiếu trực quan dấu kép (`QA-027`)**:
  - **Giải nén mảng đa phần tử an toàn (`is None` / `len == 0`)**: `_parse_rapidocr_result` (`--mode headings`) và `_parse_rapidocr_boxes` (`--mode toc`) kiểm tra tường minh `is None` và `len(...) == 0` thay cho ép kiểu đúng/sai trực tiếp (`or []`, `if not result:`), chấm dứt hoàn toàn lỗi `ValueError` khi `rapidocr>=3.0` trả mảng `numpy.ndarray` đa phần tử cho `.boxes`/`.txts`/`.scores`.
  - **Tắt xoay dòng tự động (`Global.use_cls=False`) & giữ xoay `180°` cấp trang**: Hàm khởi tạo hợp nhất `_init_rapidocr_engine` luôn khóa `"Global.use_cls": False` (và `use_angle_cls=False` trên `rapidocr_onnxruntime` v1.x) cùng giới hạn luồng CPU ONNX (`intra_op_num_threads`, `inter_op_num_threads=1`) trên **mọi** nhánh khởi tạo và dự phòng, ngăn lật ngược `180°` các dòng chữ tiếng Việt đứng thẳng (*A phù dung*) trong khi vẫn giữ nguyên cơ chế tự thử xoay `180°` cấp trang khi độ tin cậy trung bình `< 0.65`.
  - **Hai hồ sơ ngôn ngữ cho tiếng Việt**: `--ocr-lang latin` (mặc định gọn nhẹ `~12 MB`, ép `PP-OCRv5` `MOBILE`) và `--ocr-lang vi` (`PP-OCRv6` `MEDIUM`, tối ưu hơn cho ký tự `Đ/đ/ơ/ư` và ký hiệu tập La Mã `(I)/(II)`, tự dự phòng an toàn về `latin` `PP-OCRv5` khi môi trường thiếu `PP-OCRv6`).
  - **Quy tắc bắt buộc đối chiếu trực quan ảnh `>= 180 DPI` khôi phục nguyên âm dấu kép tiếng Việt**: Từ điển nhận dạng ONNX của PaddleOCR thường làm rơi một số nguyên âm dấu kép tiếng Việt (`ệ`, `ễ`, `ậ`); do đó bản nháp OCR cục bộ chỉ được dùng làm khung tọa độ/số trang và **bắt buộc đối chiếu trực quan trên ảnh độ nét cao (`>= 180 DPI`)** để khôi phục đầy đủ `ệ`, `ễ`, `ậ` trước khi trình Xem trước (Preview) hoặc gọi `apply`.
- **Đối chiếu từng dòng `_identify_outline_toc_pages` & bộ đệm ứng viên tiền xử lý cho sách văn xuôi dày đặc (`QA-025`)**:
  - **Loại bỏ bùng nổ gom từ khóa cấp trang**: Thay vì gộp chung tập từ khóa và 4-gram của cả `40` dòng văn xuôi trên trang (gây quá tải hàng trăm triệu phép so khớp trên từ điển nghìn trang chứa nhiều từ phổ biến như *cây, lá, hoa, nam, 1, 2, 3*), `_identify_outline_toc_pages` đối chiếu trực tiếp từng dòng trong `top_lines[:40]` với cận giao từ khóa và cận độ dài 4-gram an toàn làm tròn (`_precomputed_line_similarity`), rút thời gian hậu kiểm `verify-anchors --outline` từ `~18,8` phút xuống chỉ vài giây mà bảo toàn `100%` độ khớp toán học.
  - **Bộ đệm chuỗi đã gấp dấu dùng chung (`_build_page_folded_candidates_cache`)**: Tiền tính một lần `folded_text`, `token_set` và cờ chấm dẫn `has_dot_leader` song song với `_build_page_candidates_cache` (giữ nguyên bộ `6` phần tử tương thích ngược), giúp `_best_page_match` và `verify_outline_entries` không phải lặp lại `strip_vietnamese_diacritics` hàng chục nghìn lần trong `local_window`, `wide_window` và `rest_pages`.
- **Mục lục đa tập/đa trang, tùy chọn `--volume`, chốt nối dòng tối đa `2` dòng & chia `1–3` cột theo khung nội dung (`QA-028`)**:
  - **Phân tích tham chiếu trang đa tập/đa trang & chống cắt/tách cột giả**: Hỗ trợ trọn vẹn hàng 1–3 hộp OCR chứa số trang đơn (`155`, `.454`, `iv`), số trang kèm tập (`101 (I)`, `127 (II)`, `45 [III]`, `101 (Tập I)`), lỗi OCR chữ số tập đứng ngay sau số trang (`101 (1)` → `"I"`, `127 (11)`/`(ll)`/`(Il)` → `"II"`), lan truyền ngược tập trong nhóm phẩy (`90, 99 (I)` → cả hai mang `"I"`) và đa tập (`141 (I), 1155 (II)`). Bảo vệ tuyệt đối chú thích thực vật (`Ba kích (rễ)`), số thập phân (`3.5`), tiền tệ (`USD 50`), phần trăm (`50%`), năm đơn không kèm tập (`1900..2100`) và khoảng năm (`2020 - 2025`); gắn `_is_toc_page_ref_token` vào `is_page_tok` để triệt tiêu hoàn toàn lỗi tách cột giả `1 → 2` trên bảng tra cứu 2–3 hộp/dòng.
  - **Siêu dữ liệu cộng thêm `page_refs` & lọc tập `--volume <VOL>`**: Mỗi `TocDraftLine` giữ nguyên `7` trường cũ và bổ sung danh sách `page_refs` (`[{"page": ..., "volume": ...}]`); khi truyền `--volume I` (hoặc `1`, `Tập I`, `II`...), hệ thống chọn đúng `printed_page` của tập mục tiêu trên mục xuất hiện ở cả hai tập (vẫn giữ nguyên `page_refs` đầy đủ để truy vết), loại mục chỉ thuộc tập khác (ghi nhận `target_volume`, `filtered_other_volume_count`), cách ly khóa cache bằng hậu tố `_v<VOL>`, và trả mã thoát `2` (`INVALID_INPUT`) nếu ký hiệu tập không hợp lệ.
  - **Chốt chặn an toàn bộ nối dòng `pending` (tối đa `2` dòng liên tiếp)**: Luôn kiểm tra tiêu đề chữ cái vần (`_STANDALONE_LETTER_HEADER_RE`: `A..Ư`, `Vần A..Ư`, gồm `C, D, I, L, M, V, X`) **trước** kiểm tra số trang La Mã mồ côi để xuất thẳng tiêu đề vần; loại bỏ và xả `pending` khi gặp số trang/tập rời mồ côi; xả `pending` khi gặp dòng kết thúc bằng cụm số trang/tập (`_ENDS_WITH_PAGE_OR_VOL_HINT_RE`) hoặc mục đánh số/cấu trúc mới (`_is_new_numbered_or_structural_item`, vẫn giữ nguyên dòng gãy khoảng năm `2020 - 2025`), đồng thời khóa cứng `len(pending) <= 1` để không bao giờ gộp dây chuyền quá `2` dòng liên tiếp.
  - **Chia `1–3` cột theo khung nội dung `[content_x0..content_x1]` kháng lệch lề trang chẵn/lẻ**: Mọi ngưỡng rãnh dọc (`[content_x0 + 0.16 * content_w .. content_x1 - 0.16 * content_w]`), độ rộng tối thiểu (`>= max(10, 0.015 * content_w)`), khoảng cách tối thiểu giữa hai rãnh (`>= 0.20 * content_w`) và tâm ưu tiên (`content_x0 + 0.5 * content_w`) đều tính tương đối theo độ rộng thực của khối chữ `content_width`, chia chính xác `3` cột theo đúng thứ tự `0 → 1 → 2` trên cả trang chẵn (dịch trái) lẫn trang lẻ (dịch phải).
