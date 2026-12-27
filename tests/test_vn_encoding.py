"""Unit tests for scripts/_vn_encoding.py (T007).

Covers per-span TCVN3 (.Vn*) & VNI-Windows (VNI-*) decoding, mixed Unicode span
preservation, Unicode NFC normalization, title cleaning (preserving acronyms like
UBND/HĐQT), and TextLayerHealth mojibake/fake-OCR scoring.
"""

from __future__ import annotations

import unicodedata

import pymupdf
import pytest

from _vn_encoding import (
    assess_text_layer_health,
    clean_title,
    decode_span_text,
    decode_tcvn3,
    decode_vni,
    detect_legacy_font,
    normalize_nfc,
    score_mojibake,
)


class TestLegacyFontDetection:
    @pytest.mark.parametrize(
        "font_name,expected",
        [
            (".VnTime", "TCVN3"),
            (".VnArialH", "TCVN3"),
            ("ABCDEF+.VnTime", "TCVN3"),
            ("VNI-Times", "VNI-Windows"),
            ("XYZABC+VNI-Helve", "VNI-Windows"),
            ("Times New Roman", None),
            ("Arial", None),
            ("DejaVuSans", None),
        ],
    )
    def test_detect_legacy_font(self, font_name: str, expected: str | None) -> None:
        assert detect_legacy_font(font_name) == expected


class TestTcvn3Decoding:
    def test_basic_tcvn3_phrase(self) -> None:
        # "Mục lục" -> "M\xf4c l\xf4c"
        assert decode_tcvn3("M\xf4c l\xf4c") == "Mục lục"
        # "Chương 1: Tổng quan về Công nghệ"
        raw = "Ch\xad\xacng 1: T\xe6ng quan v\xd2 C\xabng ngh\xd6"
        assert decode_tcvn3(raw) == "Chương 1: Tổng quan về Công nghệ"
        # "Điều 1: Độc lập"
        assert decode_tcvn3("\xa7i\xd2u 1: \xa7\xe9c l\xcbp") == "Điều 1: Độc lập"

    def test_tcvn3_all_caps_font_suffix_h(self) -> None:
        # .VnTimeH / .VnArialH renders all lowercase TCVN3 slots as uppercase
        res = decode_span_text("M\xf4c l\xf4c", ".VnTimeH")
        assert res == "MỤC LỤC"
        assert unicodedata.is_normalized("NFC", res)


class TestVniDecoding:
    def test_basic_vni_phrases(self) -> None:
        assert decode_vni("Ch\xf6\xf4ng 1: To\xe5ng quan") == "Chương 1: Tổng quan"
        assert decode_vni("Mu\xefc lu\xefc") == "Mục lục"
        assert decode_vni("\xd1ie\xe0u 1: Tie\xe1ng Vie\xe4t") == "Điều 1: Tiếng Việt"
        assert decode_vni("Co\xe4ng ho\xf8a Xa\xf5 ho\xe4i") == "Cộng hòa Xã hội"
        assert decode_vni("Da\xe3n ch\xf6\xf9ng") == "Dẫn chứng"
        assert decode_vni("Va\xean ba\xfbn na\xeam 2025") == "Văn bản năm 2025"

    def test_mixed_spans_preserve_unicode(self) -> None:
        # TCVN3 span decoded, VNI span decoded, Unicode span untouched!
        s1 = decode_span_text("\xa7i\xd2u 1: T\xe6ng quan", ".VnTime")
        s2 = decode_span_text("Tie\xe1ng Vie\xe4t", "VNI-Times")
        s3 = decode_span_text("Kiểm định tiếng Việt chuẩn (UBND)", "Arial")
        assert s1 == "Điều 1: Tổng quan"
        assert s2 == "Tiếng Việt"
        assert s3 == "Kiểm định tiếng Việt chuẩn (UBND)"


class TestNfcAndTitleCleaning:
    def test_nfd_to_nfc_normalization(self) -> None:
        nfd = unicodedata.normalize("NFD", "Chương 1: Tiếng Việt chuẩn dấu")
        assert not unicodedata.is_normalized("NFC", nfd)
        nfc = normalize_nfc(nfd)
        assert unicodedata.is_normalized("NFC", nfc)
        assert nfc == "Chương 1: Tiếng Việt chuẩn dấu"

    def test_clean_title_preserves_acronyms_and_strips_junk(self) -> None:
        dirty = "  Chương\xa01:\tMô hình UBND & HĐQT về CNTT ........ 42\r\n"
        cleaned = clean_title(dirty)
        assert cleaned == "Chương 1: Mô hình UBND & HĐQT về CNTT"
        assert unicodedata.is_normalized("NFC", cleaned)

    def test_clean_title_preserves_year_range_inside_title(self) -> None:
        dirty = "Chiến lược phát triển giai đoạn 2025 - 2030 ........ 14"
        cleaned = clean_title(dirty)
        assert cleaned == "Chiến lược phát triển giai đoạn 2025 - 2030"

    def test_clean_title_strips_unicode_ellipsis_and_control_chars(self) -> None:
        dirty = "Mục 2.1\x00 Tiêu đề\u2026\u2026\u2026 105"
        assert clean_title(dirty) == "Mục 2.1 Tiêu đề"


class TestTextLayerHealth:
    def test_mojibake_score_distinguishes_clean_vs_garbled(self) -> None:
        clean = "Chương 1: Tổng quan về Kiến trúc Hệ thống và An toàn Dữ liệu."
        garbled = "Chu'o'ng l\ufffd Di6u 15 \ufffd\ufffd\ue001\ue002 kh\ufffdng h\ufffdp l\ufffd"
        assert score_mojibake(clean) < 0.05
        assert score_mojibake(garbled) >= 0.15

    def test_assess_text_layer_health_classifications(
        self,
        pdf_front_toc_roman,
        pdf_legacy_vn_mixed,
        pdf_scanned_short,
        pdf_hybrid_fake_ocr,
    ) -> None:
        with pymupdf.open(str(pdf_front_toc_roman)) as doc:
            h_clean = assess_text_layer_health(doc)
        assert h_clean["classification"] == "digital_clean"
        assert h_clean["avg_chars_per_page"] > 30
        assert h_clean["legacy_fonts_detected"] == []

        with pymupdf.open(str(pdf_legacy_vn_mixed)) as doc:
            h_legacy = assess_text_layer_health(doc)
        assert h_legacy["classification"] == "digital_legacy_vn"
        assert "TCVN3" in h_legacy["legacy_fonts_detected"]
        assert "VNI-Windows" in h_legacy["legacy_fonts_detected"]

        with pymupdf.open(str(pdf_scanned_short)) as doc:
            h_scan = assess_text_layer_health(doc)
        assert h_scan["classification"] == "scanned_image_only"
        assert h_scan["full_page_image_ratio"] >= 0.85

        with pymupdf.open(str(pdf_hybrid_fake_ocr)) as doc:
            h_fake = assess_text_layer_health(doc)
        assert h_fake["classification"] == "hybrid_fake_ocr"
        assert h_fake["mojibake_ratio"] >= 0.15
        assert h_fake["full_page_image_ratio"] >= 0.85


class TestV110ScanAntiBlurbIdentityHAndBullets:
    """T007 (US1 / FR-001, FR-002, FR-003, FR-017)."""

    def test_middle_band_anti_blurb_classifies_scanned_book_correctly(self, tmp_path) -> None:
        from conftest import _insert_vn_text

        # Create a 10-page scanned book: full-page scan images + repeated top/bottom chrome
        # + verbose 1200-char publisher blurb on final 2 pages (pages 9 and 10).
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 112), False)
        pix.set_rect(pix.irect, (245, 245, 245))
        scan_png = pix.tobytes("png")

        pdf_path = tmp_path / "scanned_with_back_blurb_and_chrome.pdf"
        doc = pymupdf.open()
        for p in range(1, 11):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=scan_png, keep_proportion=False)
            # Running header in top 12% and running footer in bottom 12% on every page
            _insert_vn_text(pg, (72, 42), f"GIÁO TRÌNH LỊCH SỬ TƯ TƯỞNG KINH TẾ - TRANG {p}", fontsize=10)
            _insert_vn_text(pg, (72, 805), f"Nhà xuất bản Tổng hợp | Trang {p}", fontsize=10)
            if p >= 9:
                # Verbose publisher back-cover blurb on final 2 pages
                y = 180
                for line_i in range(12):
                    _insert_vn_text(
                        pg,
                        (72, y),
                        f"Lời giới thiệu bìa sau dòng {line_i + 1}: Cuốn sách tổng hợp kiến thức kinh điển và ứng dụng thực tiễn.",
                        fontsize=11,
                    )
                    y += 22
        doc.save(str(pdf_path))
        doc.close()

        with pymupdf.open(str(pdf_path)) as d:
            health = assess_text_layer_health(d)

        assert health["classification"] == "scanned_image_only"
        assert health["median_middle_chars"] < 15.0
        assert health["full_page_image_ratio"] >= 0.85
        assert health["missing_tounicode_font_count"] == 0
        assert health["exotic_script_ratio"] == 0.0

    def test_identity_h_missing_tounicode_with_exotic_script_classifies_hybrid_fake_ocr(
        self, tmp_path
    ) -> None:
        from conftest import _insert_vn_text

        # 1. Clean Vietnamese PDF must have 0 missing_tounicode and 0.0 exotic_script_ratio
        clean_pdf = tmp_path / "clean_vn_tounicode.pdf"
        cdoc = pymupdf.open()
        for p in range(1, 4):
            pg = cdoc.new_page(width=595, height=842)
            _insert_vn_text(
                pg,
                (72, 200),
                f"Chương {p}: Giáo trình Tiếng Việt chuẩn dấu Đđ Ăă Ââ Êê Ôô Ơơ Ưư (UBND).",
                fontsize=12,
            )
        cdoc.save(str(clean_pdf))
        cdoc.close()

        with pymupdf.open(str(clean_pdf)) as d:
            h_clean = assess_text_layer_health(d)
        assert h_clean["classification"] == "digital_clean"
        assert h_clean["missing_tounicode_font_count"] == 0
        assert h_clean["exotic_script_ratio"] == 0.0

        # 2. Synthetic PDF with /Identity-H font missing /ToUnicode + Arabic exotic chars (>15%)
        broken_pdf = tmp_path / "broken_identity_h_no_tounicode.pdf"
        bdoc = pymupdf.open()
        for p in range(1, 4):
            pg = bdoc.new_page(width=595, height=842)
            # Arial / DejaVuSans contain Arabic glyphs natively (no \ufffd), yielding exotic_script_ratio > 0.15
            _insert_vn_text(
                pg,
                (72, 200),
                f"Page {p} " + ("\u0627\u0628\u062a\u062b\u062c\u062d\u062e" * 8),
                fontsize=12,
            )
            # Attach an explicit Type0 /Identity-H font missing /ToUnicode to page resources
            cid_xref = bdoc.get_new_xref()
            bdoc.update_object(
                cid_xref,
                "<</Type/Font/Subtype/CIDFontType2/BaseFont/ABCDEF+BrokenVN/CIDSystemInfo<</Registry(Adobe)/Ordering(Identity)/Supplement 0>>>>",
            )
            t0_xref = bdoc.get_new_xref()
            bdoc.update_object(
                t0_xref,
                f"<</Type/Font/Subtype/Type0/BaseFont/ABCDEF+BrokenVN/Encoding/Identity-H/DescendantFonts[{cid_xref} 0 R]>>",
            )
            rk, rv = bdoc.xref_get_key(pg.xref, "Resources")
            target_xref = int(rv.split()[0]) if rk == "xref" else pg.xref
            fk, fv = bdoc.xref_get_key(target_xref, "Font" if rk == "xref" else "Resources/Font")
            if fk == "xref":
                bdoc.xref_set_key(int(fv.split()[0]), "FBroken", f"{t0_xref} 0 R")
            else:
                key_path = "Font/FBroken" if rk == "xref" else "Resources/Font/FBroken"
                bdoc.xref_set_key(target_xref, key_path, f"{t0_xref} 0 R")
        bdoc.save(str(broken_pdf))
        bdoc.close()

        with pymupdf.open(str(broken_pdf)) as d:
            h_broken = assess_text_layer_health(d)
        assert h_broken["missing_tounicode_font_count"] >= 1
        assert h_broken["exotic_script_ratio"] > 0.15
        assert h_broken["classification"] == "hybrid_fake_ocr"

        # 3. Genuine exotic-script Unicode PDF WITH /ToUnicode (missing_tounicode_font_count == 0) stays digital_clean
        genuine_exotic = tmp_path / "genuine_exotic_with_tounicode.pdf"
        edoc = pymupdf.open()
        for p in range(1, 4):
            pg = edoc.new_page(width=595, height=842)
            _insert_vn_text(
                pg,
                (72, 200),
                f"Page {p} " + ("\u0627\u0628\u062a\u062b\u062c\u062d\u062e" * 6),
                fontsize=12,
            )
        edoc.save(str(genuine_exotic))
        edoc.close()

        with pymupdf.open(str(genuine_exotic)) as d:
            h_exotic_ok = assess_text_layer_health(d)
        assert h_exotic_ok["missing_tounicode_font_count"] == 0
        assert h_exotic_ok["classification"] == "digital_clean"

    def test_clean_title_strips_scanner_bullets_and_literal_escapes_preserving_nfc(self) -> None:
        # Trailing scanner bullets and bullet-leader page suffixes
        assert clean_title("Chương 1: Tổng quan ∙∙∙∙∙ 12") == "Chương 1: Tổng quan"
        assert clean_title("Chương 2: Phương pháp ··· 25") == "Chương 2: Phương pháp"
        assert clean_title("Mục 3: Kết quả ••••") == "Mục 3: Kết quả"
        assert clean_title("Phần I: Khái niệm ∙") == "Phần I: Khái niệm"
        assert clean_title("Chương 4 ∙∙ Phân tích UBND") == "Chương 4 Phân tích UBND"
        # Literal \u00xx and \x00 escape artifacts
        cleaned_esc = clean_title(r"Chương 5\u0000: Đánh giá\x1b hiệu quả")
        assert cleaned_esc == "Chương 5: Đánh giá hiệu quả"
        assert unicodedata.is_normalized("NFC", cleaned_esc)
        # Verbatim spelling & legacy decoding remain intact
        assert clean_title("Biochemie và Công nghệ 2025 - 2030") == "Biochemie và Công nghệ 2025 - 2030"
        assert decode_span_text("M\xf4c l\xf4c", ".VnTimeH") == "MỤC LỤC"
        assert decode_vni("\xd1ie\xe0u 1: Tie\xe1ng Vie\xe4t") == "Điều 1: Tiếng Việt"
