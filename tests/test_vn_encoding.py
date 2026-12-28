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


class TestV130VietnameseDictionaryCollation:
    """T012 (US2 / FR-007, SC-002)."""

    def test_vietnamese_sort_key_tap3_parenthetical_vs_compound_pairs(self) -> None:
        from _vn_encoding import vietnamese_sort_key

        # All 4 Tap 3 parenthetical-vs-compound pairs MUST put base headword + (...) BEFORE longer compound
        pairs = [
            ("Ba kích (rễ)", "Ba kích nhục"),
            ("Bạch cập (thân rễ)", "Bạch cập thái phiến"),
            ("Cam thảo (rễ và thân rễ)", "Cam thảo nam"),
            ("Gai (rễ)", "Gai chống"),
            ("Ba kích (lá)", "Ba kích (rễ)"),
            ("Ba kích", "Ba kích (lá)"),
        ]
        for first, second in pairs:
            assert vietnamese_sort_key(first) < vietnamese_sort_key(second), (
                f"Expected {first!r} < {second!r}"
            )

        # Full shuffled sample from quickstart Scenario B
        raw = [
            "Gai chống",
            "Ba kích nhục",
            "Bạch cập thái phiến",
            "Cam thảo nam",
            "Đan sâm",
            "Bá tử nhân",
            "Dây ruột gà",
            "Ba kích (rễ)",
            "Bá bệnh",
            "Ấu tàu",
            "Bạch cập (thân rễ)",
            "Gai (rễ)",
            "Cam thảo (rễ và thân rễ)",
            "Ba kích (lá)",
            "Dạ cẩm",
        ]
        ordered = sorted(raw, key=vietnamese_sort_key)
        assert ordered == [
            "Ấu tàu",
            "Ba kích (lá)",
            "Ba kích (rễ)",
            "Ba kích nhục",
            "Bá bệnh",
            "Bá tử nhân",
            "Bạch cập (thân rễ)",
            "Bạch cập thái phiến",
            "Cam thảo (rễ và thân rễ)",
            "Cam thảo nam",
            "Dạ cẩm",
            "Dây ruột gà",
            "Đan sâm",
            "Gai (rễ)",
            "Gai chống",
        ]

    def test_vietnamese_sort_key_alphabet_tones_nfd_digits_and_stereochemical_prefixes(self) -> None:
        from _vn_encoding import vietnamese_letter_bucket, vietnamese_sort_key

        # Vietnamese primary letter order: A < Ă < Â, D < Đ, E < Ê, O < Ô < Ơ, U < Ư
        assert sorted(["Ân", "Ăn", "An"], key=vietnamese_sort_key) == ["An", "Ăn", "Ân"]
        assert sorted(["Đa", "Da"], key=vietnamese_sort_key) == ["Da", "Đa"]
        assert sorted(["Êm", "Em"], key=vietnamese_sort_key) == ["Em", "Êm"]
        assert sorted(["Ơn", "Ông", "Ong"], key=vietnamese_sort_key) == ["Ong", "Ông", "Ơn"]
        assert sorted(["Ước", "Uống"], key=vietnamese_sort_key) == ["Uống", "Ước"]

        # Tone tie-breakers: ngang < huyền < hỏi < ngã < sắc < nặng
        tones = ["Bạ", "Bá", "Bã", "Bả", "Bà", "Ba"]
        assert sorted(tones, key=vietnamese_sort_key) == ["Ba", "Bà", "Bả", "Bã", "Bá", "Bạ"]

        # NFD vs NFC equivalence
        nfd_item = unicodedata.normalize("NFD", "Đan sâm (rễ)")
        nfc_item = unicodedata.normalize("NFC", "Đan sâm (rễ)")
        assert vietnamese_sort_key(nfd_item) == vietnamese_sort_key(nfc_item)

        # Leading digits & stereochemical prefixes stay deterministic
        chem = ["all-rac-Alpha Tocopherol", "2-Propanol", "(±)-Menthol", "Acid ascorbic"]
        chem_sorted = sorted(chem, key=vietnamese_sort_key)
        assert chem_sorted[0] == "2-Propanol"
        assert chem_sorted.index("Acid ascorbic") < chem_sorted.index("all-rac-Alpha Tocopherol")
        assert chem_sorted[-1] == "(±)-Menthol"

        # vietnamese_letter_bucket preserves diacritic letters (Ă, Â, Đ, Ê, Ô, Ơ, Ư), strips tones, and maps digits to '#'
        assert vietnamese_letter_bucket("Ba kích (rễ)") == "B"
        assert vietnamese_letter_bucket("Ấu tàu") == "Â"
        assert vietnamese_letter_bucket("Ăn kiêng") == "Ă"
        assert vietnamese_letter_bucket("Đan sâm") == "Đ"
        assert vietnamese_letter_bucket("Dạ cẩm") == "D"
        assert vietnamese_letter_bucket("Ếch đồng") == "Ê"
        assert vietnamese_letter_bucket("Ổi (lá)") == "Ô"
        assert vietnamese_letter_bucket("Ớt (quả)") == "Ơ"
        assert vietnamese_letter_bucket("Ứng dụng") == "Ư"
        assert vietnamese_letter_bucket("all-rac-Alpha Tocopherol") == "A"
        assert vietnamese_letter_bucket("(±)-Menthol") == "M"
        assert vietnamese_letter_bucket("2-Propanol") == "#"
        assert vietnamese_letter_bucket("---") == "#"


class TestV130TransientFileLockRetry:
    """T022 (US3 / FR-010, SC-004)."""

    def test_atomic_replace_with_retry_unlocked_transient_persistent_and_non_lock(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import errno
        import os

        from _vn_encoding import (
            DEFAULT_REPLACE_RETRY_DELAYS,
            DEFAULT_UNLINK_RETRY_DELAYS,
            atomic_replace_with_retry,
            unlink_with_retry,
        )

        # Verify bounded policy defaults per data-model.md TransientRetryConfig
        assert DEFAULT_REPLACE_RETRY_DELAYS == (0.15, 0.30, 0.60, 1.00, 1.50)
        assert sum(DEFAULT_REPLACE_RETRY_DELAYS) <= 4.0
        assert DEFAULT_UNLINK_RETRY_DELAYS == (0.10, 0.25, 0.50)

        # 1. Unlocked path: 0 sleeps, returns 0 retries
        src1 = tmp_path / "src1.tmp"
        dst1 = tmp_path / "dst1.txt"
        src1.write_text("hello", encoding="utf-8")
        sleeps: list[float] = []
        retries = atomic_replace_with_retry(src1, dst1, sleep_fn=sleeps.append)
        assert retries == 0
        assert sleeps == []
        assert dst1.read_text(encoding="utf-8") == "hello"
        assert not src1.exists()

        # 2. 2 transient locks (PermissionError then WinError 32 OSError) -> recovers on attempt 3
        real_replace = os.replace
        calls = {"n": 0}

        def _flaky_replace(s, d):
            calls["n"] += 1
            if calls["n"] == 1:
                raise PermissionError(errno.EACCES, "Access denied", d)
            if calls["n"] == 2:
                err = OSError(errno.EACCES, "Sharing violation", d)
                err.winerror = 32
                raise err
            return real_replace(s, d)

        monkeypatch.setattr(os, "replace", _flaky_replace)
        src2 = tmp_path / "src2.tmp"
        dst2 = tmp_path / "dst2.txt"
        src2.write_text("recovered", encoding="utf-8")
        sleeps2: list[float] = []
        retries2 = atomic_replace_with_retry(src2, dst2, sleep_fn=sleeps2.append)
        assert retries2 == 2
        assert sleeps2 == [0.15, 0.30]
        assert dst2.read_text(encoding="utf-8") == "recovered"

        # 3. Persistent lock -> exhausts all 5 delays (6 attempts total) then re-raises
        def _always_locked(s, d):
            err = OSError(errno.EACCES, "WinError 5 Access denied", d)
            err.winerror = 5
            raise err

        monkeypatch.setattr(os, "replace", _always_locked)
        src3 = tmp_path / "src3.tmp"
        dst3 = tmp_path / "dst3.txt"
        src3.write_text("locked", encoding="utf-8")
        sleeps3: list[float] = []
        with pytest.raises(OSError):
            atomic_replace_with_retry(src3, dst3, sleep_fn=sleeps3.append)
        assert sleeps3 == list(DEFAULT_REPLACE_RETRY_DELAYS)

        # 4. Non-lock OSError (ENOSPC / ENOENT) -> re-raises immediately with 0 retries / 0 sleeps
        for code in (errno.ENOSPC, errno.ENOENT):
            def _non_lock(s, d, c=code):
                raise OSError(c, "Non-lock OS error", d)

            monkeypatch.setattr(os, "replace", _non_lock)
            sleeps_nl: list[float] = []
            with pytest.raises(OSError) as exc_info:
                atomic_replace_with_retry(src3, dst3, sleep_fn=sleeps_nl.append)
            assert exc_info.value.errno == code
            assert sleeps_nl == []

        monkeypatch.undo()

        # 5. unlink_with_retry: unlocked, missing, transient lock recovery, persistent lock -> False, non-lock -> 0 sleeps
        f_ok = tmp_path / "del_ok.tmp"
        f_ok.write_text("x", encoding="utf-8")
        u_sleeps: list[float] = []
        assert unlink_with_retry(f_ok, sleep_fn=u_sleeps.append) is True
        assert u_sleeps == []
        assert not f_ok.exists()
        # Already missing file returns True with 0 sleeps
        assert unlink_with_retry(f_ok, sleep_fn=u_sleeps.append) is True
        assert u_sleeps == []

        real_unlink = os.unlink
        u_calls = {"n": 0}

        def _flaky_unlink(p):
            u_calls["n"] += 1
            if u_calls["n"] <= 2:
                raise PermissionError(errno.EACCES, "AV scanning", p)
            return real_unlink(p)

        monkeypatch.setattr(os, "unlink", _flaky_unlink)
        f_rec = tmp_path / "del_rec.tmp"
        f_rec.write_text("y", encoding="utf-8")
        u_sleeps2: list[float] = []
        assert unlink_with_retry(f_rec, sleep_fn=u_sleeps2.append) is True
        assert u_sleeps2 == [0.10, 0.25]
        assert not f_rec.exists()

        monkeypatch.setattr(os, "unlink", lambda p: (_ for _ in ()).throw(PermissionError(errno.EACCES, "locked", p)))
        u_sleeps3: list[float] = []
        assert unlink_with_retry(tmp_path / "still_locked.tmp", sleep_fn=u_sleeps3.append) is False
        assert u_sleeps3 == list(DEFAULT_UNLINK_RETRY_DELAYS)

        monkeypatch.setattr(os, "unlink", lambda p: (_ for _ in ()).throw(OSError(errno.ENOSPC, "disk full", p)))
        u_sleeps4: list[float] = []
        assert unlink_with_retry(tmp_path / "enospc.tmp", sleep_fn=u_sleeps4.append) is False
        assert u_sleeps4 == []


class TestV140WhitespaceAndGapSynthesis:
    """T004 (US1 / FR-002, FR-015, SC-001)."""

    def test_needs_gap_space_word_gap_and_stacked_diacritics(self) -> None:
        from _vn_encoding import needs_gap_space

        # Standard 11pt font: threshold = max(1.5, 11 * 0.15) = 1.65pt
        assert needs_gap_space("Mục", "lục", 4.0, 11.0, 11.0) is True
        assert needs_gap_space("Mục", "lục", 1.6, 11.0, 11.0) is False
        assert needs_gap_space("Mục", "lục", -0.5, 11.0, 11.0) is False

        # Existing boundary whitespace -> never double space
        assert needs_gap_space("Mục ", "lục", 10.0, 11.0, 11.0) is False
        assert needs_gap_space("Mục", " lục", 10.0, 11.0, 11.0) is False
        assert needs_gap_space("", "lục", 10.0, 11.0, 11.0) is False
        assert needs_gap_space("Mục", "", 10.0, 11.0, 11.0) is False

        # Stacked Vietnamese combining diacritic -> never split base char from combining mark
        assert needs_gap_space("a", "\u0301", 8.0, 11.0, 11.0) is False
        assert needs_gap_space("e", "\u0323", 8.0, 40.0, 40.0) is False

        # High-DPI 40pt font: threshold = max(1.5, 40 * 0.15) = 6.0pt
        assert needs_gap_space("Bách", "bộ", 5.5, 40.0, 40.0) is False
        assert needs_gap_space("Bách", "bộ", 6.2, 40.0, 40.0) is True

    def test_extract_page_decoded_text_and_middle_band_whitespace_handling(self) -> None:
        from _vn_encoding import (
            TEXT_DICT_NO_IMAGES_FLAGS,
            _extract_middle_band_text,
            extract_page_decoded_text,
        )

        seen_flags: list[int | None] = []

        class _FakeRect:
            x0 = 0.0
            y0 = 0.0
            x1 = 1576.0
            y1 = 2050.0
            width = 1576.0
            height = 2050.0

        class _FakePage:
            rect = _FakeRect()

            def get_text(self, mode: str, flags: int | None = None):
                assert mode == "dict"
                seen_flags.append(flags)
                return {
                    "blocks": [
                        {
                            "type": 0,
                            "lines": [
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (100.0, 900.0, 700.0, 944.0),
                                    "spans": [
                                        {"text": "Mục", "font": "Arial", "size": 40.0, "bbox": (100.0, 900.0, 180.0, 944.0)},
                                        {"text": "lục", "font": "Arial", "size": 40.0, "bbox": (195.0, 900.0, 260.0, 944.0)},
                                        {"text": " ", "font": "Arial", "size": 40.0, "bbox": (260.0, 900.0, 276.0, 944.0)},
                                        {"text": "tra", "font": "Arial", "size": 40.0, "bbox": (276.0, 900.0, 340.0, 944.0)},
                                        {"text": "cứu", "font": "Arial", "size": 40.0, "bbox": (356.0, 900.0, 440.0, 944.0)},
                                    ],
                                },
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (100.0, 1000.0, 300.0, 1044.0),
                                    "spans": [
                                        {"text": "ca", "font": "Arial", "size": 40.0, "bbox": (100.0, 1000.0, 140.0, 1044.0)},
                                        {"text": "\u0301", "font": "Arial", "size": 40.0, "bbox": (148.0, 1000.0, 152.0, 1044.0)},
                                        {"text": "nh", "font": "Arial", "size": 40.0, "bbox": (152.0, 1000.0, 200.0, 1044.0)},
                                    ],
                                },
                            ],
                        }
                    ]
                }

        fake_pg = _FakePage()
        full_text, _ = extract_page_decoded_text(fake_pg)
        mid_text = _extract_middle_band_text(fake_pg)

        assert seen_flags == [TEXT_DICT_NO_IMAGES_FLAGS, TEXT_DICT_NO_IMAGES_FLAGS]
        assert "Mục lục tra cứu" in full_text
        assert "Mục lục tra cứu" in mid_text
        assert "cánh" in full_text  # wait -> 'ca' + combining acute + 'nh' == NFC 'cánh'
        assert "cánh" in mid_text


class TestV140ZeroImageCopyFlags:
    """T009 (US2 / FR-005, FR-015, SC-003)."""

    def test_text_dict_no_images_flags_clears_preserve_images_and_keeps_parity(
        self, tmp_path
    ) -> None:
        from conftest import _insert_vn_text
        from _vn_encoding import TEXT_DICT_NO_IMAGES_FLAGS

        assert (TEXT_DICT_NO_IMAGES_FLAGS & pymupdf.TEXT_PRESERVE_IMAGES) == 0
        assert (TEXT_DICT_NO_IMAGES_FLAGS & pymupdf.TEXT_PRESERVE_WHITESPACE) == (
            pymupdf.TEXTFLAGS_DICT & pymupdf.TEXT_PRESERVE_WHITESPACE
        )

        # Create synthetic heavy-image page behind Vietnamese text
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 600, 800), False)
        pix.set_rect(pix.irect, (210, 225, 240))
        img_bytes = pix.tobytes("png")

        pdf_path = tmp_path / "heavy_bg_parity.pdf"
        doc = pymupdf.open()
        pg = doc.new_page(width=595, height=842)
        pg.insert_image(pg.rect, stream=img_bytes, keep_proportion=False)
        _insert_vn_text(pg, (72, 120), "Chương 1: Kiểm tra tốc độ trích xuất chữ", fontsize=16, bold=True)
        _insert_vn_text(pg, (72, 180), "Văn bản tiếng Việt NFC đầy đủ dấu Đđ Ăă Ââ.", fontsize=12)
        doc.save(str(pdf_path))
        doc.close()

        with pymupdf.open(str(pdf_path)) as d:
            page = d[0]
            with_imgs = page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT)
            no_imgs = page.get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)

        img_blocks_with = [b for b in with_imgs["blocks"] if b.get("type") == 1]
        img_blocks_without = [b for b in no_imgs["blocks"] if b.get("type") == 1]
        assert len(img_blocks_with) >= 1
        assert img_blocks_without == []

        txt_blocks_with = [{k: v for k, v in b.items() if k != "number"} for b in with_imgs["blocks"] if b.get("type") == 0]
        txt_blocks_without = [{k: v for k, v in b.items() if k != "number"} for b in no_imgs["blocks"] if b.get("type") == 0]
        assert txt_blocks_without == txt_blocks_with


class TestV140OcrLayeredDetection:
    """T015 (US3 / FR-008, FR-015, SC-004)."""

    def test_assess_text_layer_health_detects_ocr_layered_and_normalizes_producer(
        self, tmp_path
    ) -> None:
        from conftest import _insert_vn_text

        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 112), False)
        pix.set_rect(pix.irect, (250, 250, 250))
        img_png = pix.tobytes("png")

        def _make_pdf(name: str, page_count: int, img_pages: set[int], producer: str = "", creator: str = "", legacy: bool = False):
            out = tmp_path / name
            d = pymupdf.open()
            for i in range(1, page_count + 1):
                pg = d.new_page(width=595, height=842)
                if i in img_pages:
                    pg.insert_image(pg.rect, stream=img_png, keep_proportion=False)
                if legacy:
                    pg.insert_text((72, 200), "M\xf4c l\xf4c ti\xd5ng Vi\xd6t", fontname="helv", fontsize=12)
                    for fi in pg.get_fonts():
                        if "Helvetica" in fi[3]:
                            d.xref_set_key(fi[0], "BaseFont", "/.VnTime")
                else:
                    _insert_vn_text(pg, (72, 200), f"Chương {i}: Nội dung tiếng Việt sạch có lớp chữ đầy đủ.", fontsize=12)
            d.set_metadata({"producer": producer, "creator": creator})
            d.save(str(out))
            d.close()
            return out

        # 1. >=85% full-page images + clean text, no OCR producer -> digital_clean + is_ocr_layered=True
        p_85 = _make_pdf("ocr_90pct.pdf", 10, set(range(1, 10)), producer="")
        with pymupdf.open(str(p_85)) as d:
            h1 = assess_text_layer_health(d)
        assert h1["classification"] == "digital_clean"
        assert h1["is_ocr_layered"] is True
        assert h1["pdf_producer"] == ""

        # 2. 60% full-page images (>=50% and <85%) + NFD/whitespace-padded ABBYY producer -> True & normalized
        nfd_prod = unicodedata.normalize("NFD", "  ABBYY\t FineReader 15 — Tiếng Việt  ")
        p_60_ocr = _make_pdf("ocr_75pct_abbyy.pdf", 4, {1, 2, 3}, producer=nfd_prod)
        with pymupdf.open(str(p_60_ocr)) as d:
            h2 = assess_text_layer_health(d)
        assert h2["classification"] == "digital_clean"
        assert h2["is_ocr_layered"] is True
        assert h2["pdf_producer"] == "ABBYY FineReader 15 — Tiếng Việt"
        assert unicodedata.is_normalized("NFC", h2["pdf_producer"])

        # 3. >=85% images + legacy TCVN3 font -> digital_legacy_vn + is_ocr_layered=True
        p_leg = _make_pdf("ocr_legacy.pdf", 5, {1, 2, 3, 4, 5}, producer="Tesseract OCR", legacy=True)
        with pymupdf.open(str(p_leg)) as d:
            h3 = assess_text_layer_health(d)
        assert h3["classification"] == "digital_legacy_vn"
        assert h3["is_ocr_layered"] is True

        # 4. Born-digital negative control (1 cover image = 20% < 50%, Word producer)
        p_dig = _make_pdf("born_digital_cover.pdf", 5, {1}, producer="Microsoft Word")
        with pymupdf.open(str(p_dig)) as d:
            h4 = assess_text_layer_health(d)
        assert h4["classification"] == "digital_clean"
        assert h4["is_ocr_layered"] is False
        assert h4["pdf_producer"] == "Microsoft Word"

        # 5. Negative control: 60% images + non-OCR producer
        p_nonocr = _make_pdf("nonocr_75pct.pdf", 4, {1, 2, 3}, producer="ReportLab PDF Library")
        with pymupdf.open(str(p_nonocr)) as d:
            h5 = assess_text_layer_health(d)
        assert 0.50 <= h5["full_page_image_ratio"] < 0.85
        assert h5["is_ocr_layered"] is False

        # 6. Producer length capped <= 200 chars
        long_prod = "OCRmyPDF " + ("X" * 240)
        p_long = _make_pdf("ocr_long_prod.pdf", 4, {1, 2, 3}, producer=long_prod)
        with pymupdf.open(str(p_long)) as d:
            h6 = assess_text_layer_health(d)
        assert h6["is_ocr_layered"] is True
        assert len(h6["pdf_producer"]) <= 200

        # 7. Empty / 0-page fallback handled by scanned_image_only in existing code
        # Pure scanned PDF (no text layer) -> is_ocr_layered=False
        p_scan = tmp_path / "pure_scan_no_text.pdf"
        ds = pymupdf.open()
        for _ in range(3):
            pg = ds.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=img_png, keep_proportion=False)
        ds.set_metadata({"producer": "ABBYY FineReader 15"})
        ds.save(str(p_scan))
        ds.close()
        with pymupdf.open(str(p_scan)) as d:
            h7 = assess_text_layer_health(d)
        assert h7["classification"] == "scanned_image_only"
        assert h7["is_ocr_layered"] is False

