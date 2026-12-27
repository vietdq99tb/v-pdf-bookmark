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
