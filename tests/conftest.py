"""Programmatic synthetic PyMuPDF fixture factory for V-PDF Bookmark tests.

Constitution Principle VI: 100% programmatically generated PDFs in pytest tmp_path;
zero copyrighted ebooks or private user PDFs in the repository.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Sequence

import pymupdf
import pytest

# Ensure scripts/ is importable from tests without mutating repo state
REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


@pytest.fixture(autouse=True)
def _isolate_vpdf_temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate every test's V-PDF Bookmark temporary session workspace inside tmp_path.

    Guarantees 0 directories leak into the host user's %TEMP%\\v-pdf-bookmark\\ during pytest runs.
    """
    isolated_root = tmp_path / "_vpdf_temp"
    monkeypatch.setenv("VPDF_TEMP_DIR", str(isolated_root))
    return isolated_root


def _find_vn_font_files() -> tuple[str | None, str | None]:
    """Locate system TrueType fonts supporting Vietnamese Unicode glyphs."""
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    candidates_reg = [
        windir / "Fonts" / "arial.ttf",
        windir / "Fonts" / "times.ttf",
        windir / "Fonts" / "segoeui.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    candidates_bold = [
        windir / "Fonts" / "arialbd.ttf",
        windir / "Fonts" / "timesbd.ttf",
        windir / "Fonts" / "segoeuib.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    reg = next((str(p) for p in candidates_reg if p.exists()), None)
    bold = next((str(p) for p in candidates_bold if p.exists()), None)
    return reg, bold


VN_FONT_REG, VN_FONT_BOLD = _find_vn_font_files()


def _register_vn_fonts(page: pymupdf.Page) -> tuple[str, str]:
    """Register Vietnamese-capable regular and bold fonts on a page."""
    reg_name = "helv"
    bold_name = "hebo"
    if VN_FONT_REG:
        page.insert_font(fontname="vnreg", fontfile=VN_FONT_REG)
        reg_name = "vnreg"
    if VN_FONT_BOLD:
        page.insert_font(fontname="vnbold", fontfile=VN_FONT_BOLD)
        bold_name = "vnbold"
    elif VN_FONT_REG:
        bold_name = reg_name
    return reg_name, bold_name


def _insert_vn_text(
    page: pymupdf.Page,
    point: tuple[float, float],
    text: str,
    *,
    fontsize: float = 11.0,
    bold: bool = False,
    rotate: int = 0,
    color: tuple[float, float, float] = (0, 0, 0),
) -> None:
    reg_name, bold_name = _register_vn_fonts(page)
    fname = bold_name if bold else reg_name
    if rotate:
        # Use morph to rotate around the insertion point for diagonal watermarks
        pivot = pymupdf.Point(point[0], point[1])
        mat = pymupdf.Matrix(rotate)
        page.insert_text(
            point,
            text,
            fontname=fname,
            fontsize=fontsize,
            color=color,
            morph=(pivot, mat),
        )
    else:
        page.insert_text(
            point,
            text,
            fontname=fname,
            fontsize=fontsize,
            color=color,
        )


def _rasterize_doc(src_doc: pymupdf.Document, out_path: Path, dpi: int = 120) -> Path:
    """Convert every page of src_doc into a rasterized image-only PDF (0 text layer)."""
    img_doc = pymupdf.open()
    for page in src_doc:
        pix = page.get_pixmap(dpi=dpi)
        new_page = img_doc.new_page(width=page.rect.width, height=page.rect.height)
        new_page.insert_image(new_page.rect, stream=pix.tobytes("png"))
    img_doc.save(str(out_path))
    img_doc.close()
    return out_path


@pytest.fixture
def pdf_front_toc_roman(tmp_path: Path) -> Path:
    """20-page VN digital PDF with Roman front matter (i..iv), front MỤC LỤC, offset +4."""
    path = tmp_path / "book_front_toc_roman.pdf"
    doc = pymupdf.open()

    # Page 1 (physical 1): Cover
    p1 = doc.new_page(width=595, height=842)
    _insert_vn_text(p1, (140, 220), "GIÁO TRÌNH HỆ THỐNG THÔNG TIN", fontsize=20, bold=True)
    _insert_vn_text(p1, (200, 270), "Tài liệu tổng hợp kiểm thử", fontsize=13)

    # Page 2 (physical 2, printed ii): Lời nói đầu
    p2 = doc.new_page(width=595, height=842)
    _insert_vn_text(p2, (72, 90), "Lời nói đầu", fontsize=16, bold=True)
    _insert_vn_text(p2, (72, 130), "Đây là phần mở đầu của giáo trình tiếng Việt chuẩn NFC.", fontsize=11)
    _insert_vn_text(p2, (290, 805), "ii", fontsize=10)

    # Page 3 (physical 3, printed iii): MỤC LỤC (Front ToC)
    p3 = doc.new_page(width=595, height=842)
    _insert_vn_text(p3, (220, 75), "MỤC LỤC", fontsize=16, bold=True)
    toc_lines = [
        (72, "Lời nói đầu ........................................................ ii"),
        (72, "Chương 1: Tổng quan về Kiến trúc ................................... 1"),
        (92, "1.1 Khái niệm cơ bản ............................................... 2"),
        (92, "1.2 Mô hình UBND và chuẩn CNTT ..................................... 4"),
        (72, "Chương 2: Thiết kế Hệ thống ........................................ 6"),
        (92, "2.1 Phân tích yêu cầu .............................................. 7"),
        (92, "2.2 Kiến trúc phân tầng ............................................ 9"),
        (72, "Chương 3: Triển khai và Kiểm thử .................................. 11"),
        (72, "Phụ lục A: Biểu mẫu tham chiếu .................................... 15"),
    ]
    y = 120
    for x, line in toc_lines:
        _insert_vn_text(p3, (x, y), line, fontsize=11)
        y += 24
    _insert_vn_text(p3, (290, 805), "iii", fontsize=10)

    # Page 4 (physical 4, printed iv): Blank/Notes
    p4 = doc.new_page(width=595, height=842)
    _insert_vn_text(p4, (72, 120), "Danh mục từ viết tắt: UBND, HĐQT, CNTT.", fontsize=11)
    _insert_vn_text(p4, (290, 805), "iv", fontsize=10)

    # Physical pages 5..20 => printed pages 1..16 (offset = +4)
    chapter_map = {
        1: ("Chương 1: Tổng quan về Kiến trúc", 16),
        2: ("1.1 Khái niệm cơ bản", 13),
        4: ("1.2 Mô hình UBND và chuẩn CNTT", 13),
        6: ("Chương 2: Thiết kế Hệ thống", 16),
        7: ("2.1 Phân tích yêu cầu", 13),
        9: ("2.2 Kiến trúc phân tầng", 13),
        11: ("Chương 3: Triển khai và Kiểm thử", 16),
        15: ("Phụ lục A: Biểu mẫu tham chiếu", 16),
    }
    for printed in range(1, 17):
        pg = doc.new_page(width=595, height=842)
        if printed in chapter_map:
            title, fsize = chapter_map[printed]
            _insert_vn_text(pg, (72, 95), title, fontsize=fsize, bold=True)
        _insert_vn_text(
            pg,
            (72, 145),
            f"Nội dung thân bài trang in số {printed} trình bày chi tiết phương pháp và kết quả thực nghiệm.",
            fontsize=11,
        )
        _insert_vn_text(pg, (290, 805), str(printed), fontsize=10)

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_back_toc_with_index(tmp_path: Path) -> Path:
    """18-page VN PDF with CHỈ MỤC (Index) on p.15 and MỤC LỤC (Back ToC) on p.16-17."""
    path = tmp_path / "book_back_toc_index.pdf"
    doc = pymupdf.open()

    # Physical 1..14: body pages (printed 1..14, offset 0)
    headings = {
        1: "Chương 1: Khởi nguồn và Bối cảnh",
        4: "Chương 2: Chiến lược phát triển giai đoạn 2025 - 2030",
        8: "Chương 3: Giải pháp Thực thi",
        11: "Chương 4: Đánh giá và Tổng kết",
    }
    for num in range(1, 15):
        pg = doc.new_page(width=595, height=842)
        if num in headings:
            _insert_vn_text(pg, (72, 90), headings[num], fontsize=16, bold=True)
        _insert_vn_text(
            pg,
            (72, 140),
            f"Đoạn văn bản thân bài của trang {num} nói về kiến trúc phần mềm và dữ liệu.",
            fontsize=11,
        )
        _insert_vn_text(pg, (290, 805), str(num), fontsize=10)

    # Physical 15: CHỈ MỤC / INDEX (must be excluded by Tier 2!)
    p_idx = doc.new_page(width=595, height=842)
    _insert_vn_text(p_idx, (220, 75), "CHỈ MỤC TỪ KHÓA (INDEX)", fontsize=15, bold=True)
    idx_lines = [
        "An toàn dữ liệu, 2, 5, 11",
        "Bảo mật hệ thống, 4, 8, 12, 14",
        "Cấu trúc cây, 1, 3, 9",
        "Kiểm thử tự động, 7, 10, 13",
        "Thuật toán hiệu chuẩn, 3, 6, 12",
        "Xác thực chữ ký, 2, 9, 14",
    ]
    y = 120
    for ln in idx_lines:
        _insert_vn_text(p_idx, (72, y), ln, fontsize=11)
        y += 22

    # Physical 16: MỤC LỤC (Back ToC with wrapped multi-line title containing 2025 - 2030)
    p_toc1 = doc.new_page(width=595, height=842)
    _insert_vn_text(p_toc1, (220, 75), "MỤC LỤC", fontsize=16, bold=True)
    _insert_vn_text(p_toc1, (72, 125), "Chương 1: Khởi nguồn và Bối cảnh", fontsize=11)
    _insert_vn_text(p_toc1, (500, 125), "1", fontsize=11)
    # Multi-line wrapped title with years "2025 - 2030"
    _insert_vn_text(p_toc1, (72, 155), "Chương 2: Chiến lược phát triển giai đoạn", fontsize=11)
    _insert_vn_text(p_toc1, (72, 173), "2025 - 2030", fontsize=11)
    _insert_vn_text(p_toc1, (500, 173), "4", fontsize=11)
    _insert_vn_text(p_toc1, (72, 205), "Chương 3: Giải pháp Thực thi ............................ 8", fontsize=11)

    # Physical 17: Continuation of MỤC LỤC
    p_toc2 = doc.new_page(width=595, height=842)
    _insert_vn_text(p_toc2, (72, 100), "Chương 4: Đánh giá và Tổng kết .......................... 11", fontsize=11)

    # Physical 18: Back cover
    p_end = doc.new_page(width=595, height=842)
    _insert_vn_text(p_end, (200, 400), "Hết sách.", fontsize=12)

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_two_col_toc(tmp_path: Path) -> Path:
    """14-page digital PDF with a 2-column ToC page and years in title."""
    path = tmp_path / "book_two_col_toc.pdf"
    doc = pymupdf.open()

    # Page 1: 2-column ToC
    p1 = doc.new_page(width=595, height=842)
    _insert_vn_text(p1, (220, 65), "TABLE OF CONTENTS", fontsize=15, bold=True)
    left_items = [
        ("Chapter 1: Foundations", "2"),
        ("Chapter 2: Plan 2025 - 2030", "5"),
        ("Chapter 3: Architecture", "8"),
    ]
    right_items = [
        ("Chapter 4: Operations", "10"),
        ("Chapter 5: Security", "12"),
        ("Appendix: Glossary", "14"),
    ]
    y = 120
    for title, pg_str in left_items:
        _insert_vn_text(p1, (50, y), title, fontsize=10)
        _insert_vn_text(p1, (260, y), pg_str, fontsize=10)
        y += 28
    y = 120
    for title, pg_str in right_items:
        _insert_vn_text(p1, (320, y), title, fontsize=10)
        _insert_vn_text(p1, (535, y), pg_str, fontsize=10)
        y += 28

    chapter_pages = {
        2: "Chapter 1: Foundations",
        5: "Chapter 2: Plan 2025 - 2030",
        8: "Chapter 3: Architecture",
        10: "Chapter 4: Operations",
        12: "Chapter 5: Security",
        14: "Appendix: Glossary",
    }
    for num in range(2, 15):
        pg = doc.new_page(width=595, height=842)
        if num in chapter_pages:
            _insert_vn_text(pg, (72, 90), chapter_pages[num], fontsize=15, bold=True)
        _insert_vn_text(pg, (72, 140), f"Body text on physical page {num}.", fontsize=11)

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_valid_links_toc(tmp_path: Path) -> Path:
    """12-page PDF with valid monotonic clickable LINK_GOTO ToC on page 1."""
    path = tmp_path / "book_valid_links.pdf"
    doc = pymupdf.open()
    for _ in range(12):
        doc.new_page(width=595, height=842)

    p1 = doc[0]
    _insert_vn_text(p1, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
    items = [
        (72, "Chương 1: Giới thiệu", 2),
        (92, "1.1 Mục tiêu nghiên cứu", 4),
        (72, "Chương 2: Phương pháp", 6),
        (92, "2.1 Thiết kế mô hình", 8),
        (72, "Chương 3: Kết luận", 11),
    ]
    y = 120
    for x, title, target_1based in items:
        _insert_vn_text(p1, (x, y), f"{title} .................... {target_1based}", fontsize=11)
        rect = pymupdf.Rect(x - 2, y - 14, 520, y + 4)
        p1.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": target_1based - 1})
        # Also write heading on target page
        _insert_vn_text(doc[target_1based - 1], (72, 90), title, fontsize=15, bold=True)
        y += 28

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_broken_word_links(tmp_path: Path) -> Path:
    """12-page PDF with Word/WPS bug: all 6 LINK_GOTO links on ToC point to page 1 (0-based 0)."""
    path = tmp_path / "book_broken_word_links.pdf"
    doc = pymupdf.open()
    for _ in range(12):
        doc.new_page(width=595, height=842)

    p1 = doc[0]
    _insert_vn_text(p1, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
    items = [
        ("Chương 1: Khái quát", 2),
        ("Chương 2: Phân tích", 4),
        ("Chương 3: Kiến trúc", 6),
        ("Chương 4: Cài đặt", 8),
        ("Chương 5: Kiểm thử", 10),
        ("Chương 6: Tổng kết", 12),
    ]
    y = 120
    for title, real_page in items:
        _insert_vn_text(p1, (72, y), f"{title} .................... {real_page}", fontsize=11)
        rect = pymupdf.Rect(70, y - 14, 520, y + 4)
        # Word bug: every link targets page 0 (page 1)!
        p1.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": 0})
        _insert_vn_text(doc[real_page - 1], (72, 90), title, fontsize=15, bold=True)
        y += 26

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_non_monotonic_links(tmp_path: Path) -> Path:
    """12-page PDF with scrambled non-monotonic LINK_GOTO targets."""
    path = tmp_path / "book_non_monotonic_links.pdf"
    doc = pymupdf.open()
    for _ in range(12):
        doc.new_page(width=595, height=842)

    p1 = doc[0]
    _insert_vn_text(p1, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
    scrambled = [
        ("Chương 1: Một", 10),
        ("Chương 2: Hai", 2),
        ("Chương 3: Ba", 9),
        ("Chương 4: Bốn", 3),
        ("Chương 5: Năm", 8),
        ("Chương 6: Sáu", 1),
    ]
    y = 120
    for title, target_1based in scrambled:
        _insert_vn_text(p1, (72, y), title, fontsize=11)
        rect = pymupdf.Rect(70, y - 14, 520, y + 4)
        p1.insert_link({"kind": pymupdf.LINK_GOTO, "from": rect, "page": target_1based - 1})
        y += 26

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_legacy_vn_mixed(tmp_path: Path) -> Path:
    """8-page PDF mixing TCVN3 (.VnTime), VNI-Windows (VNI-Times), and Unicode spans."""
    path = tmp_path / "book_legacy_vn_mixed.pdf"
    doc = pymupdf.open()

    # Page 1: ToC with TCVN3 font (.VnTime) and Unicode font on the SAME page
    p1 = doc.new_page(width=595, height=842)
    # TCVN3 encoded text: "Môc lôc" -> "Mục lục", "§iÒu 1: Tæng quan" -> "Điều 1: Tổng quan"
    p1.insert_text((220, 75), "M\xf4c l\xf4c", fontname="helv", fontsize=16)
    p1.insert_text((72, 125), "\xa7i\xd2u 1: T\xe6ng quan .................... 2", fontname="helv", fontsize=11)
    p1.insert_text((72, 155), "\xa7i\xd2u 2: C\xabng ngh\xd6 UBND ................. 5", fontname="helv", fontsize=11)
    # Rename Helvetica BaseFont on page 1 to /.VnTime
    for f_info in p1.get_fonts():
        if "Helvetica" in f_info[3]:
            doc.xref_set_key(f_info[0], "BaseFont", "/.VnTime")
    # Also add a clean Unicode line on the SAME page (must remain intact!)
    _insert_vn_text(p1, (72, 185), "Điều 3: Kiểm định tiếng Việt chuẩn ......... 7", fontsize=11)

    # Page 2: Body with VNI-Times span + Unicode span
    p2 = doc.new_page(width=595, height=842)
    # VNI-Windows: "Ñieàu 1: Toång quan" -> "Điều 1: Tổng quan"
    p2.insert_text((72, 95), "\xd1ie\xe0u 1: To\xe5ng quan", fontname="cour", fontsize=15)
    for f_info in p2.get_fonts():
        if "Courier" in f_info[3]:
            doc.xref_set_key(f_info[0], "BaseFont", "/VNI-Times")
    _insert_vn_text(p2, (72, 140), "Nội dung Unicode bổ sung không bị hỏng dấu.", fontsize=11)

    for num in range(3, 9):
        pg = doc.new_page(width=595, height=842)
        if num == 5:
            _insert_vn_text(pg, (72, 95), "Điều 2: Công nghệ UBND", fontsize=15, bold=True)
        elif num == 7:
            _insert_vn_text(pg, (72, 95), "Điều 3: Kiểm định tiếng Việt chuẩn", fontsize=15, bold=True)
        _insert_vn_text(pg, (72, 140), f"Nội dung trang {num}.", fontsize=11)

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_body_headings_with_chrome(tmp_path: Path) -> Path:
    """16-page TOC-less PDF with per-chapter running headers, rotated watermarks, and Hình/Bảng captions."""
    path = tmp_path / "report_body_headings_chrome.pdf"
    doc = pymupdf.open()

    for page_num in range(1, 17):
        pg = doc.new_page(width=595, height=842)
        # Per-chapter running header inside top 12% (y < 101)
        if 2 <= page_num <= 8:
            _insert_vn_text(pg, (72, 42), f"Chương 1: Kiến trúc Tổng thể - {page_num}", fontsize=13, bold=True)
        elif 10 <= page_num <= 16:
            _insert_vn_text(pg, (72, 42), f"Chương 2: Hiệu năng Hệ thống - {page_num}", fontsize=13, bold=True)

        # Running footer inside bottom 12% (y > 740)
        _insert_vn_text(pg, (72, 805), f"Báo cáo kỹ thuật nội bộ | Trang {page_num}", fontsize=10)

        # Rotated diagonal watermark (45 degrees)
        _insert_vn_text(
            pg,
            (180, 460),
            "BẢN NHÁP - KHÔNG PHÁT HÀNH",
            fontsize=22,
            bold=True,
            rotate=45,
            color=(0.75, 0.75, 0.75),
        )

        # Real headings
        if page_num == 1:
            _insert_vn_text(pg, (72, 140), "Chương 1: Kiến trúc Tổng thể", fontsize=18, bold=True)
        elif page_num == 3:
            _insert_vn_text(pg, (72, 140), "1.1 Thành phần lõi", fontsize=14, bold=True)
        elif page_num == 6:
            _insert_vn_text(pg, (72, 140), "1.2 Giao thức dữ liệu", fontsize=14, bold=True)
            _insert_vn_text(pg, (72, 300), "Hình 1.1: Sơ đồ luồng xử lý dữ liệu", fontsize=13, bold=True)
        elif page_num == 9:
            _insert_vn_text(pg, (72, 140), "Chương 2: Hiệu năng Hệ thống", fontsize=18, bold=True)
        elif page_num == 12:
            _insert_vn_text(pg, (72, 140), "2.1 Đo lường độ trễ", fontsize=14, bold=True)
            _insert_vn_text(pg, (72, 310), "Bảng 2.1: So sánh tốc độ trích xuất", fontsize=13, bold=True)
        elif page_num == 14:
            _insert_vn_text(pg, (72, 140), "2.2 Tối ưu bộ nhớ", fontsize=14, bold=True)

        # Plenty of modal body text at 11pt so modal_body_size == 11.0
        y = 190
        for para in range(5):
            _insert_vn_text(
                pg,
                (72, y),
                f"Đoạn nội dung chi tiết số {para + 1} trên trang {page_num} mô tả kiến trúc phân tán và quy trình kiểm chứng.",
                fontsize=11,
            )
            y += 22

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_rotated_cropped(tmp_path: Path) -> Path:
    """6-page PDF with 0/90/180/270 rotations and shifted CropBox."""
    path = tmp_path / "rotated_cropped.pdf"
    doc = pymupdf.open()
    rotations = [0, 90, 180, 270, 90, 270]
    for idx, rot in enumerate(rotations, start=1):
        pg = doc.new_page(width=595, height=842)
        _insert_vn_text(pg, (90, 120), f"Chương {idx}: Trang xoay {rot} độ", fontsize=15, bold=True)
        if idx in (2, 4, 6):
            pg.set_cropbox(pymupdf.Rect(40, 60, 520, 760))
        pg.set_rotation(rot)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_concatenated_long(tmp_path: Path) -> Path:
    """100-page (>80p) TOC-less concatenated PDF resetting printed page numbers to 1 at page 51."""
    path = tmp_path / "concatenated_100p.pdf"
    doc = pymupdf.open()

    # Part 1: physical pages 1..50 (printed 1..50, modal body 11pt, L1=18pt, L2=14pt)
    p1_headings = {
        1: ("HỒ SƠ 1: BÁO CÁO QUY HOẠCH", 18),
        10: ("1.1 Hiện trạng hạ tầng", 14),
        25: ("1.2 Giải pháp kỹ thuật", 14),
        40: ("1.3 Dự toán kinh phí", 14),
    }
    for num in range(1, 51):
        pg = doc.new_page(width=595, height=842)
        if num in p1_headings:
            title, fsize = p1_headings[num]
            _insert_vn_text(pg, (72, 130), title, fontsize=fsize, bold=True)
        for row in range(6):
            _insert_vn_text(
                pg,
                (72, 190 + row * 22),
                f"Thân bài Hồ sơ 1 trang {num} dòng {row + 1} với dữ liệu quy hoạch chi tiết.",
                fontsize=11,
            )
        _insert_vn_text(pg, (290, 805), str(num), fontsize=10)

    # Part 2: physical pages 51..100 (printed RESETS to 1..50, modal body 12pt, L1=20pt, L2=15pt)
    p2_headings = {
        1: ("HỒ SƠ 2: PHỤ LỤC PHÁP LÝ", 20),
        12: ("2.1 Căn cứ pháp lý", 15),
        30: ("2.2 Điều khoản thi hành", 15),
    }
    for local_num in range(1, 51):
        pg = doc.new_page(width=595, height=842)
        if local_num in p2_headings:
            title, fsize = p2_headings[local_num]
            _insert_vn_text(pg, (72, 130), title, fontsize=fsize, bold=True)
        for row in range(6):
            _insert_vn_text(
                pg,
                (72, 190 + row * 24),
                f"Thân bài Hồ sơ 2 trang in {local_num} dòng {row + 1} trình bày quy định áp dụng.",
                fontsize=12,
            )
        _insert_vn_text(pg, (290, 805), str(local_num), fontsize=10)

    # Add an internal cross-document link from page 5 to page 90 (to verify non-destructive apply)
    doc[4].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 350, 220, 370), "page": 89})

    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_2up_spread(tmp_path: Path) -> Path:
    """12-page PDF representing a 2-up book spread (2 printed pages per physical page)."""
    path = tmp_path / "book_2up_spread.pdf"
    doc = pymupdf.open()
    spread_chapters = {
        1: "Chương 1: Khởi đầu",
        7: "Chương 2: Phát triển",
        13: "Chương 3: Ứng dụng",
        19: "Chương 4: Tổng kết",
    }
    for phys in range(1, 13):
        pg = doc.new_page(width=842, height=595)
        left_p = 2 * phys - 1
        right_p = 2 * phys
        if left_p in spread_chapters:
            _insert_vn_text(pg, (50, 90), spread_chapters[left_p], fontsize=15, bold=True)
        if right_p in spread_chapters:
            _insert_vn_text(pg, (460, 90), spread_chapters[right_p], fontsize=15, bold=True)
        _insert_vn_text(pg, (50, 150), f"Nội dung trang in trái {left_p}.", fontsize=11)
        _insert_vn_text(pg, (460, 150), f"Nội dung trang in phải {right_p}.", fontsize=11)
        _insert_vn_text(pg, (200, 560), str(left_p), fontsize=10)
        _insert_vn_text(pg, (620, 560), str(right_p), fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_signed_sigflags(tmp_path: Path) -> Path:
    """Signed PDF detectable via Layer 1 (AcroForm /SigFlags 3)."""
    path = tmp_path / "signed_sigflags.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    _insert_vn_text(pg, (72, 90), "Hợp đồng điện tử đã ký số (Layer 1)", fontsize=14, bold=True)
    af = doc.get_new_xref()
    doc.update_object(af, "<</SigFlags 3/Fields[]>>")
    doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"{af} 0 R")
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_signed_widget(tmp_path: Path) -> Path:
    """Signed PDF detectable via Layer 2 (PDF_WIDGET_TYPE_SIGNATURE widget)."""
    path = tmp_path / "signed_widget.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    _insert_vn_text(pg, (72, 90), "Công văn có trường chữ ký số (Layer 2)", fontsize=14, bold=True)
    w = pymupdf.Widget()
    w.field_type = pymupdf.PDF_WIDGET_TYPE_SIGNATURE
    w.field_name = "OfficialSignature"
    w.rect = pymupdf.Rect(72, 200, 260, 260)
    pg.add_widget(w)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_signed_xref(tmp_path: Path) -> Path:
    """Signed PDF detectable ONLY via Layer 3 (standalone /Type /Sig xref, no SigFlags/widget)."""
    path = tmp_path / "signed_xref.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    _insert_vn_text(pg, (72, 90), "Văn bản chứa đối tượng /Type /Sig cấp thấp (Layer 3)", fontsize=14, bold=True)
    sx = doc.get_new_xref()
    doc.update_object(sx, "<</Type/Sig/Filter/Adobe.PPKLite/SubFilter/adbe.pkcs7.detached>>")
    doc.xref_set_key(doc.pdf_catalog(), "EmbeddedSigRef", f"{sx} 0 R")
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_password_locked(tmp_path: Path) -> Path:
    """User-password encrypted PDF requiring 'secret123' to open."""
    path = tmp_path / "password_locked.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    _insert_vn_text(pg, (72, 90), "Tài liệu bảo mật có mật khẩu mở tệp", fontsize=14, bold=True)
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="secret123",
        permissions=int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_MODIFY),
    )
    doc.close()
    return path


@pytest.fixture
def pdf_owner_restricted(tmp_path: Path) -> Path:
    """Owner-restricted PDF (opens without user password, but PDF_PERM_MODIFY == 0)."""
    path = tmp_path / "owner_restricted.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=595, height=842)
    _insert_vn_text(pg, (72, 90), "Tài liệu khóa quyền chỉnh sửa (Owner Lock)", fontsize=14, bold=True)
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner123",
        user_pw="",
        permissions=int(pymupdf.PDF_PERM_PRINT),
    )
    doc.close()
    return path


@pytest.fixture
def pdf_scanned_with_toc(tmp_path: Path) -> Path:
    """8-page rasterized image-only PDF containing a sharp visual ToC page on page 2."""
    src = pymupdf.open()
    p1 = src.new_page(width=595, height=842)
    _insert_vn_text(p1, (150, 260), "SÁCH SCAN CÓ MỤC LỤC", fontsize=20, bold=True)

    p2 = src.new_page(width=595, height=842)
    _insert_vn_text(p2, (220, 80), "MỤC LỤC", fontsize=16, bold=True)
    _insert_vn_text(p2, (72, 130), "Chương 1: Khởi đầu .......................... 3", fontsize=12)
    _insert_vn_text(p2, (72, 160), "Chương 2: Nội dung chính .................... 6", fontsize=12)

    for num in range(3, 9):
        pg = src.new_page(width=595, height=842)
        if num == 3:
            _insert_vn_text(pg, (72, 90), "Chương 1: Khởi đầu", fontsize=16, bold=True)
        elif num == 6:
            _insert_vn_text(pg, (72, 90), "Chương 2: Nội dung chính", fontsize=16, bold=True)
        _insert_vn_text(pg, (72, 150), f"Trang scan số {num}", fontsize=11)

    out = tmp_path / "scanned_with_toc.pdf"
    _rasterize_doc(src, out, dpi=110)
    src.close()
    return out


@pytest.fixture
def pdf_scanned_short(tmp_path: Path) -> Path:
    """8-page (<=30p) rasterized image-only PDF with no text layer."""
    src = pymupdf.open()
    for num in range(1, 9):
        pg = src.new_page(width=595, height=842)
        _insert_vn_text(pg, (72, 120), f"Trang scan ngắn {num}", fontsize=14, bold=True)
    out = tmp_path / "scanned_short_8p.pdf"
    _rasterize_doc(src, out, dpi=72)
    src.close()
    return out


@pytest.fixture
def pdf_scanned_heavy(tmp_path: Path) -> Path:
    """35-page (>30p) rasterized image-only PDF with no text layer."""
    src = pymupdf.open()
    for num in range(1, 36):
        pg = src.new_page(width=595, height=842)
        if num in (1, 15, 28):
            _insert_vn_text(pg, (72, 90), f"Chương {num}: Tiêu đề scan", fontsize=16, bold=True)
        _insert_vn_text(pg, (72, 160), f"Nội dung trang scan nặng {num}", fontsize=11)
    out = tmp_path / "scanned_heavy_35p.pdf"
    _rasterize_doc(src, out, dpi=72)
    src.close()
    return out


@pytest.fixture
def pdf_hybrid_fake_ocr(tmp_path: Path) -> Path:
    """6-page PDF with >85% full-page image + garbled hidden OCR text layer (hybrid_fake_ocr)."""
    src = pymupdf.open()
    for num in range(1, 7):
        pg = src.new_page(width=595, height=842)
        _insert_vn_text(pg, (72, 120), f"Trang scan có lớp chữ OCR lỗi {num}", fontsize=14)
    out = tmp_path / "hybrid_fake_ocr.pdf"
    img_doc = pymupdf.open()
    for num, page in enumerate(src, start=1):
        pix = page.get_pixmap(dpi=72)
        np = img_doc.new_page(width=page.rect.width, height=page.rect.height)
        np.insert_image(np.rect, stream=pix.tobytes("png"))
        # Inject garbled hidden OCR text with replacement chars & mojibake
        garbled = (
            f"Chu'o'ng l\ufffd Di6u {num} \ufffd\ufffd\ue001\ue002 "
            "M\ufffd\ufffd c l\ufffd c kh\ufffdng h\ufffdp l\ufffd " * 4
        )
        np.insert_text((72, 100), garbled, fontname="helv", fontsize=11, render_mode=3)
    img_doc.save(str(out))
    img_doc.close()
    src.close()
    return out


@pytest.fixture
def pdf_fullscreen(tmp_path: Path) -> Path:
    """4-page PDF with /PageMode /FullScreen (must be preserved during apply)."""
    path = tmp_path / "slides_fullscreen.pdf"
    doc = pymupdf.open()
    for i in range(1, 5):
        pg = doc.new_page(width=720, height=405)
        _insert_vn_text(pg, (60, 80), f"Slide {i}: Presentation Topic", fontsize=20, bold=True)
    doc.set_pagemode("FullScreen")
    doc.save(str(path))
    doc.close()
    return path


def _make_pdf_with_toc(path: Path, page_count: int, toc: Sequence[Sequence]) -> Path:
    doc = pymupdf.open()
    for i in range(1, page_count + 1):
        pg = doc.new_page(width=595, height=842)
        _insert_vn_text(pg, (72, 90), f"Trang nội dung {i}", fontsize=12)
    if toc:
        doc.set_toc(list(toc))
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def pdf_existing_healthy_toc(tmp_path: Path) -> Path:
    """10-page PDF with a healthy multi-level bookmark tree."""
    return _make_pdf_with_toc(
        tmp_path / "existing_healthy.pdf",
        10,
        [
            [1, "Chương 1: Mở đầu", 1],
            [2, "1.1 Bối cảnh", 2],
            [2, "1.2 Phạm vi", 4],
            [1, "Chương 2: Nội dung", 6],
            [2, "2.1 Phương pháp", 7],
            [1, "Chương 3: Kết luận", 9],
        ],
    )


@pytest.fixture
def pdf_existing_flat_toc(tmp_path: Path) -> Path:
    """10-page PDF with a flat single-level bookmark list."""
    return _make_pdf_with_toc(
        tmp_path / "existing_flat.pdf",
        10,
        [
            [1, "Phần 1", 1],
            [1, "Phần 2", 3],
            [1, "Phần 3", 5],
            [1, "Phần 4", 7],
            [1, "Phần 5", 9],
        ],
    )


@pytest.fixture
def pdf_existing_broken_toc(tmp_path: Path) -> Path:
    """10-page PDF with a trivially broken single-node 'Cover' outline."""
    return _make_pdf_with_toc(
        tmp_path / "existing_broken.pdf",
        10,
        [[1, "Cover", 1]],
    )


@pytest.fixture
def pdf_unstructured(tmp_path: Path) -> Path:
    """2-page uniform plain-text PDF with no headings or ToC."""
    path = tmp_path / "unstructured_plain.pdf"
    doc = pymupdf.open()
    for i in range(1, 3):
        pg = doc.new_page(width=595, height=842)
        for line_idx in range(8):
            _insert_vn_text(
                pg,
                (72, 100 + line_idx * 22),
                f"Đây là một đoạn văn bản thông thường không có cấu trúc tiêu đề phân cấp (trang {i}, dòng {line_idx + 1}).",
                fontsize=11,
            )
    doc.save(str(path))
    doc.close()
    return path
