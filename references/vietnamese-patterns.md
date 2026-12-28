# Vietnamese & English PDF Heading Patterns, ToC vs Index & Legal Budget Reference

Tài liệu tham chiếu này hướng dẫn tầng suy luận AI (`SKILL.md`) và các bộ trích xuất Python (`scripts/_pdf_probe.py`, `scripts/_toc_sanitizer.py`, `scripts/_chunk_stitcher.py`) khi phân tích cấu trúc sách, giáo trình, báo cáo, luận văn và văn bản pháp luật Việt Nam / tiếng Anh.

---

## 1. Bậc Phân cấp Tiêu đề Chuẩn (Vietnamese & English Hierarchies)

### 1.1 Văn bản Pháp luật Việt Nam (`Luật`, `Bộ luật`, `Nghị định`, `Thông tư`, `Quyết định`)

Thứ tự phân cấp chuẩn theo Luật Ban hành văn bản quy phạm pháp luật:

| Bậc ưu tiên | Mẫu tiếng Việt | Ví dụ |
| :---: | :--- | :--- |
| **1 (Cao nhất)** | `PHẦN THỨ NHẤT` / `PHẦN I` / `PHẦN 1` | `PHẦN THỨ NHẤT: QUY ĐỊNH CHUNG` |
| **2** | `CHƯƠNG I` / `Chương 1` | `Chương I: Những quy định chung` |
| **3** | `Mục 1` / `MỤC I` | `Mục 1. Giao dịch dân sự` |
| **4** | `Tiểu mục 1` / `Tiểu mục I` | `Tiểu mục 1. Điều kiện có hiệu lực` |
| **5** | `Điều 1.` / `Điều 1:` / `Điều 1` | `Điều 1. Phạm vi điều chỉnh` |

*Lưu ý quan trọng*:
- Nếu văn bản không có `Phần`, thì `Chương` tự động là cấp 1 (bộ chuẩn hóa ngăn xếp `_toc_sanitizer.py` sẽ bảo toàn quan hệ ngang hàng giữa các cấp anh em).
- **Quy tắc Ngân sách Nút Pháp luật (`~250` nút — `FR-011`)**:
  - **Giữ đầy đủ `Điều`** khi: (a) người dùng yêu cầu tường minh (`"lấy đủ Điều"`), HOẶC (b) văn bản **không có cấp cao hơn** (`Phần`/`Chương`/`Mục` — ví dụ Thông tư hoặc Quyết định chỉ có `Điều 1..35`), HOẶC (c) tổng số nút kể cả `Điều` `<= 250`.
  - **Rút gọn trên cấp `Điều`** (đặt `legal_budget_capped: true`) CHỈ khi văn bản **có ít nhất 1 cấp cao hơn** (`Phần`/`Chương`/`Mục`) **VÀ** tổng số nút gồm cả `Điều` vượt quá `250` (ví dụ Bộ luật Dân sự 689 Điều). Thông báo rõ số lượng `Điều` đã ẩn và cách mở rộng trong 1 câu chat (`"lấy thêm cấp Điều"`).

### 1.2 Sách, Giáo trình, Luận văn & Báo cáo (VN & EN)

| Bậc gợi ý | Mẫu tiếng Việt | Mẫu tiếng Anh |
| :---: | :--- | :--- |
| **1** | `Phần I`, `Chương 1`, `CHƯƠNG I`, `Lời giới thiệu`, `Lời nói đầu`, `Mở đầu`, `Mục lục`, `Danh mục chữ viết tắt`, `Danh mục bảng`, `Danh mục hình`, `Kết luận`, `Phụ lục A` / `PHỤ LỤC 1..K`, `Tài liệu tham khảo` | `Part I`, `Chapter 1`, `Preface`, `Foreword`, `Introduction`, `Table of Contents`, `List of Abbreviations`, `List of Tables`, `List of Figures`, `Conclusion`, `Appendix A`, `References`, `Bibliography` |
| **2** | `1.1 ...`, `I. ...`, `Mục 1`, `Bài 1`, `Chủ đề 1` | `1.1 ...`, `Section 1`, `Unit 1`, `Module 1` |
| **3** | `1.1.1 ...`, `A. ...`, `1) ...`, `Tiểu mục 1` | `1.1.1 ...`, `Subsection 1.1` |
| **4+** | `1.1.1.1 ...`, `Bảng/Tiểu mục cấp 4` trong phụ lục kỹ thuật & sách tra cứu nhiều tầng | `1.1.1.1 ...` |

- **Đồng bộ mặc định độ sâu CLI (`--max-depth None`) vs Tầng trích xuất**:
  - Bộ ghi `vpdf_bookmark.py apply` mặc định `--max-depth None` (bảo toàn trọn vẹn mọi cấp bậc `1..10` có trong `outline.json`, chỉ cắt gọn khi chỉ định `--max-depth N` tường minh).
  - Khi người dùng **không** nêu giới hạn: sách/giáo trình/báo cáo phổ thông lấy mặc định tối đa **3 cấp** để cây điều hướng gọn gàng; riêng đối với **tài liệu tra cứu, dược điển, tiêu chuẩn và phụ lục kỹ thuật có cấu trúc nhiều tầng rõ ràng** (vd. `Phụ lục` → `10.12` → `10.12.2` → `Bảng/Tiểu mục cấp 4`), chủ động mở rộng lên **Cấp `4+`** để giữ trọn cấu trúc tra cứu kỹ thuật.
- **Quy tắc bổ sung Phần Đầu sách & Cuối sách Độc lập ngoài Bảng `MỤC LỤC` in (`SupplementaryOutlineRule`)**:
  - **Ứng viên Đầu sách (Front Matter)**: `Lời giới thiệu`, `Lời nói đầu`, `Mục lục`, `Danh mục chữ viết tắt`, `Danh mục bảng`, `Danh mục hình` (tiếng Anh: `Preface`, `Foreword`, `Table of Contents`, `List of Abbreviations`, `List of Tables`, `List of Figures`).
  - **Ứng viên Cuối sách (Back Matter)**: `Phụ lục` / `PHỤ LỤC 1..K`, `Tài liệu tham khảo` (tiếng Anh: `Appendix`, `References`, `Bibliography`).
  - **Cấp bậc đích**: Bắt buộc là **Cấp 1 (Level 1)**, đặt đúng theo thứ tự trang vật lý (Front Matter đứng trước chương/bài đầu tiên; Back Matter đứng sau chương/bài cuối cùng).
  - **Kiểm chứng trực tiếp trang mở đầu (Không đoán mù)**: Chỉ bổ sung khi trang đích vật lý mở đầu của mục được **xác nhận trực tiếp** từ trang lưới/đơn trang kết xuất (vùng `1-12` / `N-11..N`) hoặc lớp chữ đã khảo sát; cấm tuyệt đối suy đoán số trang cho mục nằm ngoài vùng đã kiểm chứng.
  - **Không trùng lặp**: Nếu mục đó đã xuất hiện trong bảng `MỤC LỤC` in thì tuyệt đối không tạo nút trùng lặp.

---

## 2. Quét Mục lục Đầu & Cuối Sách vs Loại trừ Chỉ mục (Index)

### 2.1 Vị trí Mục lục trong Xuất bản Việt Nam
- Sách dịch, tiểu thuyết, sách lý luận và nhiều giáo trình Việt Nam đặt **`MỤC LỤC`** ở **cuối sách** (2–25 trang cuối cùng), thậm chí nằm ngay cạnh `Tài liệu tham khảo` hoặc `Chỉ mục (Index)`.
- Luôn quét đồng thời vùng đầu (`1..min(25, ceil(15%))`) và vùng cuối (`max(1, N - min(25, ceil(15%)) + 1)..N`).

### 2.2 Từ khóa Nhận diện Mục lục vs Loại trừ Chỉ mục

| Nhóm | Tiêu đề điển hình | Dấu hiệu cấu trúc |
| :--- | :--- | :--- |
| **Mục lục hợp lệ (Include)** | `MỤC LỤC`, `Mục lục`, `Mục Lục`, `TABLE OF CONTENTS`, `CONTENTS`, `DANH MỤC NỘI DUNG` | Mỗi dòng có **1 số trang đích** ở lề phải hoặc sau dấu chấm dẫn (`.....`); thứ tự số trang **tăng dần đơn điệu** (cho phép chuyển từ số La Mã `i..xx` sang số Ả Rập `1..N`). |
| **Chỉ mục / Phụ bảng (Exclude nguồn parse dòng con)** | `CHỈ MỤC`, `CHỈ MỤC TỪ KHÓA`, `INDEX`, `SUBJECT INDEX`, `AUTHOR INDEX`, `BẢNG TRA CỨU`, `DANH MỤC HÌNH`, `DANH MỤC BẢNG`, `LIST OF FIGURES`, `LIST OF TABLES`, `TÀI LIỆU THAM KHẢO`, `REFERENCES`, `BIBLIOGRAPHY` | Chỉ mục có nhiều mục liệt kê **nhiều số trang cách nhau bằng dấu phẩy** (`12, 45, 89`, `23-25, 102`), sắp xếp theo bảng chữ cái A–Z thay vì thứ tự số trang tăng dần. |

- **Ranh giới giữa loại trừ parse dòng con và bổ sung 1 nút mục tổng Cấp 1**:
  - **Loại trừ tuyệt đối làm nguồn parse dòng con**: Không trích xuất từng dòng chi tiết bên trong `DANH MỤC BẢNG` (`Bảng 1.1`, `Bảng 2.3`), `DANH MỤC HÌNH` (`Hình 1.1`, `Hình 2.1`), từng mục trích dẫn trong `TÀI LIỆU THAM KHẢO` hay từng dòng từ khóa trong `CHỈ MỤC / INDEX` thành các nút con của cây bookmark.
  - **Cho phép & tự động bổ sung đúng 1 nút Cấp 1 cho mục tổng**: Với các phần Đầu sách độc lập (`Lời giới thiệu`, `Lời nói đầu`, `Mục lục`, `Danh mục chữ viết tắt`, `Danh mục bảng`, `Danh mục hình`) và Cuối sách độc lập (`Phụ lục` / `PHỤ LỤC 1..K`, `Tài liệu tham khảo`) bị bỏ sót trong bảng `MỤC LỤC` in, tự động bổ sung đúng **1 nút điều hướng Cấp 1** trỏ tới trang mở đầu đã kiểm chứng trực tiếp (không tạo trùng nếu đã có trong `MỤC LỤC`, không suy đoán số trang chưa kiểm chứng).
  - **Đồng bộ miễn trừ kiểm toán (`exempt_gap_count`, `v1.4.0`)**: Các phần phụ trợ không bung nút con (`Bảng tra cứu`, `Bảng tra tổng quát`, `Chỉ mục`, `Tài liệu tham khảo`, `Danh mục hình/bảng/từ viết tắt/ký hiệu`, `Chuẩn bị phổ` / `Phổ đối chiếu`) được `inspect-toc` tự động thống kê vào `exempt_gap_count` và miễn trừ khỏi hạ cấp `large_uncovered_gap` (`degraded`), giữ nguyên trạng thái `healthy` kèm gợi ý `localized_large_gap` (vẫn liệt kê đủ trong `uncovered_gaps`).

---

## 3. Quy tắc Làm sạch Tiêu đề & Lọc Nhiễu Thân bài

1. **Làm sạch tiêu đề Mục lục**:
   - Chuẩn hóa Unicode về **NFC** (`unicodedata.normalize("NFC", title)`).
   - Xóa ký tự điều khiển (`\x00`, `\r`, `\n`, `\t`), gộp khoảng trắng liên tiếp.
   - Xóa dấu chấm dẫn (`.....`, `…`, `. . . .`) và số trang thừa ở cuối tiêu đề.
   - **Không nhầm năm trong tiêu đề thành số trang**: các mẫu như `2020 - 2025`, `giai đoạn 2025–2030`, `(2024)` nằm giữa tiêu đề không phải số trang đích; chỉ tách số trang khi có dấu chấm dẫn, khoảng trắng cột rõ rệt hoặc nằm tại cột lề phải chuẩn của bảng Mục lục.
   - **Giữ nguyên hoa/thường gốc**: KHÔNG tự động `.title()` vì làm hỏng từ viết tắt tiếng Việt & tiếng Anh (`UBND`, `HĐQT`, `CNTT`, `TNHH`, `AI`, `PDF`, `ISO`, `ASEAN`).
   - **Bảo toàn nguyên văn chính tả & thuật ngữ tài liệu nguồn**: Giữ nguyên chính tả và thuật ngữ nguyên bản như tài liệu nguồn in (ví dụ `Biochemie` trên trang `MỤC LỤC` giữ nguyên `Biochemie`, không tự ý biên tập thành `Biochemical`). Chỉ thực hiện chuẩn hóa kỹ thuật (NFC, gộp khoảng trắng, xóa ký tự điều khiển, xóa dấu chấm dẫn và số trang thừa). Chỉ được phép đính chính ký tự trong đúng 2 trường hợp: (1) đối chiếu trực tiếp trang ảnh độ nét cao (`>= 180 DPI`) chứng minh AI vừa đọc nhầm nét chữ so với bản in gốc, hoặc (2) người dùng yêu cầu sửa tường minh trong chat.
2. **Loại trừ nhiễu khi trích tiêu đề thân bài (Tier 3)**:
   - Tiêu đề lặp đầu/cuối trang (running header/footer) ở dải 12% trên/dưới trang, phát hiện qua cửa sổ trượt 10–14 trang (bắt được cả tiêu đề lặp theo từng chương lẫn chẵn/lẻ).
   - Văn bản watermark xoay nghiêng (`abs(span["dir"][1]) > 0.05`).
   - Dòng chú thích bắt đầu bằng: `Hình `, `Bảng `, `Sơ đồ `, `Biểu đồ `, `Ảnh `, `Figure `, `Fig. `, `Table `, `Chart `, `Box `.
3. **Thứ tự đọc vật lý trên trang dùng chung & Đối chiếu chéo Mục lục tra cứu dài (`500+` mục)**:
   - **Thứ tự đọc vật lý tuyệt đối từ trên xuống trên trang dùng chung**: Khi nhiều chuyên luận hoặc một chuyên luận chính kèm các tên đồng nghĩa cùng nằm trên một trang vật lý, **BẮT BUỘC giữ đúng thứ tự đọc vật lý từ trên xuống của bản in gốc** — tiêu đề chuyên luận chính luôn đứng trước các tên đồng nghĩa, chuyên luận in ở nửa trên trang luôn đứng trước chuyên luận in ở nửa dưới trang. **CẤM tuyệt đối** sắp xếp lại các mục dùng chung một trang theo bảng chữ cái A–Z.
   - **Đối chiếu chéo số lượng mục theo nhóm vần và nhóm dạng bào chế**: Với bảng Mục lục tra cứu dài (`500+` mục như Dược điển, Từ điển chuyên ngành), sau khi phiên âm hoặc ghép bản nháp cột (`--mode toc`), bắt buộc đối chiếu chéo số lượng mục theo từng nhóm chữ cái đầu (vần A–Z) và từng nhóm dạng bào chế (`Viên nén`, `Thuốc tiêm`, `Cồn thuốc`, `Cao lỏng`...) để chặn 100% lỗi bỏ sót mục và mục ảo không có trong bản in.
   - **Ngoại lệ tường minh cho Chỉ mục Tra cứu A–Z (Theo yêu cầu người dùng)**: Khi người dùng yêu cầu tường minh tái cấu trúc thành **chỉ mục tra cứu theo bảng chữ cái A–Z kèm chéo tên đồng nghĩa** (thay vì mục lục theo trật tự trang in mặc định), **tuyệt đối không sắp xếp thủ công trong trí nhớ AI** mà bắt buộc gọi lệnh xác định `vpdf_bookmark.py sort-outline --in <in.json> --out <out.json> --group-by-letter` (tự động đặt `"ordering": "alphabetical"`, tách từ khóa gốc trước phần chú thích trong ngoặc đơn `(bộ phận dùng)` sao cho *Ba kích (rễ)* luôn đứng trước *Ba kích nhục*, tuân thủ chuẩn bảng chữ cái tiếng Việt `A < Ă < Â ... D < Đ ... O < Ô < Ơ ... U < Ư` và thứ bậc thanh điệu, tự gán trang mục cha `Vần X` theo mục con đầu tiên) và đánh dấu `"italic": true` cho các mục tên đồng nghĩa đặt vào đúng vần tương ứng. Khi áp dụng, truyền `--ordering alphabetical` (hoặc giữ `"ordering": "alphabetical"` trong `outline.json`) để tắt cảnh báo lùi trang giả.
   - **Từ điển đơn điệu theo trang (`Vần A..L` với `0` bước nhảy lùi, `v1.4.0`)**: Nếu toàn bộ cây từ điển (kể cả khi chia nhóm tiêu đề `Vần A..L`) tăng dần đơn điệu tuyệt đối (`0` bước nhảy lùi trang), `inspect-toc` và `probe` luôn giữ `detected_ordering: "physical_page"` để bảo toàn hàng rào kiểm tra tính đơn điệu cho các lượt chỉnh sửa tiếp theo; chỉ trả `"alphabetical"` khi thực sự có bước nhảy lùi chéo trang kiểu chỉ mục A–Z.
