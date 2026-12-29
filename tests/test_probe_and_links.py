"""Integration tests for probe, Tier 1 LINK_GOTO, Tier 2 front/back ToC vs Index,
2-column/wrapped ToCs, legacy VN decoding in ToC, and render-pages (T012).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pymupdf
import pytest

CLI = Path(__file__).resolve().parent.parent / "scripts" / "vpdf_bookmark.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


class TestPreflightAndErrors:
    def test_missing_pdf_returns_exit_2(self, tmp_path: Path) -> None:
        out_json = tmp_path / "probe.json"
        proc = _run_cli("probe", "--pdf", str(tmp_path / "nope.pdf"), "--out", str(out_json))
        assert proc.returncode == 2
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["exit_code"] == 2

    def test_fake_pdf_without_header_returns_exit_2(self, tmp_path: Path) -> None:
        fake = tmp_path / "fake.pdf"
        fake.write_text("NOT A REAL PDF FILE", encoding="utf-8")
        out_json = tmp_path / "probe.json"
        proc = _run_cli("probe", "--pdf", str(fake), "--out", str(out_json))
        assert proc.returncode == 2
        payload = json.loads(proc.stdout)
        assert payload["error_code"] == "INVALID_INPUT"


class TestTier1LinkGoto:
    def test_valid_clickable_links_promoted_to_tier1(
        self, pdf_valid_links_toc: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_links.json"
        proc = _run_cli("probe", "--pdf", str(pdf_valid_links_toc), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["schema_version"] == "1.0"
        assert len(manifest["source_sha256"]) == 64
        assert manifest["recommended_tier"] == "link_goto"
        assert manifest["one_shot_eligible"] is True
        t1 = manifest["toc_links_tier1"]
        assert t1["valid"] is True
        assert t1["rejection_reason"] is None
        assert 1 in t1["toc_pages"]
        targets = [e["target_page"] for e in t1["entries"]]
        assert targets == [2, 4, 6, 8, 11]
        assert any("Chương 1" in e["title"] for e in t1["entries"])

    def test_word_all_page_1_broken_links_rejected_falls_back_to_tier2(
        self, pdf_broken_word_links: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_broken.json"
        proc = _run_cli("probe", "--pdf", str(pdf_broken_word_links), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        t1 = manifest["toc_links_tier1"]
        assert t1["valid"] is False
        assert t1["rejection_reason"] is not None
        assert manifest["recommended_tier"] == "printed_toc"

    def test_non_monotonic_links_rejected(
        self, pdf_non_monotonic_links: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_nonmono.json"
        proc = _run_cli("probe", "--pdf", str(pdf_non_monotonic_links), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        t1 = manifest["toc_links_tier1"]
        assert t1["valid"] is False
        assert t1["rejection_reason"] is not None

    def test_tier1_excludes_clickable_index_lof_and_references_pages(
        self, tmp_path: Path
    ) -> None:
        """T041: Clickable Index, List of Figures/Tables, and References must be excluded from Tier 1."""
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "clickable_toc_plus_index_lof_refs.pdf"
        doc = pymupdf.open()
        for idx in range(1, 13):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 200), f"Nội dung trang {idx}", fontsize=11)

        # Page 1: Genuine clickable front MỤC LỤC (monotonic targets: 3, 5, 7, 9)
        p1 = doc[0]
        _insert_vn_text(p1, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
        toc_items = [
            ("Chương 1: Mở đầu", 3),
            ("Chương 2: Cơ sở lý thuyết", 5),
            ("Chương 3: Thực nghiệm", 7),
            ("Chương 4: Kết luận", 9),
        ]
        y = 120
        for title, target in toc_items:
            _insert_vn_text(p1, (72, y), f"{title} .................... {target}", fontsize=11)
            p1.insert_link(
                {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, y - 14, 520, y + 4), "page": target - 1}
            )
            _insert_vn_text(doc[target - 1], (72, 90), title, fontsize=15, bold=True)
            y += 28

        # Page 2: Clickable DANH MỤC HÌNH (List of Figures -> MUST be excluded!)
        p2 = doc[1]
        _insert_vn_text(p2, (190, 70), "DANH MỤC HÌNH", fontsize=15, bold=True)
        for idx, (fig_title, target) in enumerate(
            [("Hình 1.1: Sơ đồ tổng quan", 4), ("Hình 2.1: Mô hình dữ liệu", 6), ("Hình 3.1: Biểu đồ kết quả", 8)]
        ):
            yy = 120 + idx * 28
            _insert_vn_text(p2, (72, yy), f"{fig_title} ............ {target}", fontsize=11)
            p2.insert_link(
                {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, yy - 14, 520, yy + 4), "page": target - 1}
            )

        # Page 11: Clickable TÀI LIỆU THAM KHẢO (References -> MUST be excluded!)
        p11 = doc[10]
        _insert_vn_text(p11, (180, 70), "TÀI LIỆU THAM KHẢO", fontsize=15, bold=True)
        for idx, (ref_title, target) in enumerate(
            [("[1] Tài liệu chuẩn 1", 3), ("[2] Tài liệu chuẩn 2", 5), ("[3] Tài liệu chuẩn 3", 7)]
        ):
            yy = 120 + idx * 28
            _insert_vn_text(p11, (72, yy), ref_title, fontsize=11)
            p11.insert_link(
                {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, yy - 14, 520, yy + 4), "page": target - 1}
            )

        # Page 12: Clickable CHỈ MỤC / INDEX with non-monotonic page links (MUST be excluded!)
        p12 = doc[11]
        _insert_vn_text(p12, (200, 70), "CHỈ MỤC (INDEX)", fontsize=15, bold=True)
        for idx, (kw, target) in enumerate(
            [("An toàn, 9, 4, 3", 9), ("Kiến trúc, 4, 8, 5", 4), ("Thuật toán, 8, 3, 7", 8), ("Xác thực, 3, 6, 9", 3)]
        ):
            yy = 120 + idx * 28
            _insert_vn_text(p12, (72, yy), kw, fontsize=11)
            p12.insert_link(
                {"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, yy - 14, 520, yy + 4), "page": target - 1}
            )

        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_t1_excl.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["recommended_tier"] == "link_goto"
        t1 = manifest["toc_links_tier1"]
        assert t1["valid"] is True
        assert t1["toc_pages"] == [1]
        assert [e["target_page"] for e in t1["entries"]] == [3, 5, 7, 9]
        titles = [e["title"] for e in t1["entries"]]
        assert not any("Hình " in t or "An toàn" in t or "Tài liệu chuẩn" in t for t in titles)


class TestMalformedPagesRanges:
    @pytest.mark.parametrize("bad_pages", ["", "   ", "abc", "1-foo", "10-5", "0-3", "-", "--1", "-0", "0-", "1-2-3", "999-1000"])
    def test_probe_malformed_and_empty_pages_return_exit_2_json(
        self, pdf_front_toc_roman: Path, tmp_path: Path, bad_pages: str
    ) -> None:
        out_json = tmp_path / "probe_bad_pages.json"
        proc = _run_cli(
            "probe",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            bad_pages,
            "--out",
            str(out_json),
        )
        assert proc.returncode == 2, f"Expected exit 2 for --pages={bad_pages!r}, got {proc.returncode}: {proc.stdout}\n{proc.stderr}"
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2
        assert not out_json.exists()

    @pytest.mark.parametrize("bad_pages", ["", "10-5", "999-1000", "abc"])
    def test_render_pages_malformed_and_empty_pages_return_exit_2_json(
        self, pdf_front_toc_roman: Path, tmp_path: Path, bad_pages: str
    ) -> None:
        proc = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            bad_pages,
            "--out-dir",
            str(tmp_path / "bad_renders"),
        )
        assert proc.returncode == 2
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2


class TestTier2PrintedTocAndIndexExclusion:
    def test_front_toc_with_roman_numerals(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_front.json"
        proc = _run_cli("probe", "--pdf", str(pdf_front_toc_roman), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["recommended_tier"] == "printed_toc"
        assert manifest["one_shot_eligible"] is True
        t2 = manifest["printed_toc_tier2"]
        assert t2["location"] == "front"
        assert 3 in t2["candidate_pages"]
        lines = t2["lines"]
        assert any("Lời nói đầu" in ln["text"] and ln["trailing_page"] == "ii" for ln in lines)
        assert any("Chương 1" in ln["text"] and ln["trailing_page"] == "1" for ln in lines)
        assert any("UBND" in ln["text"] and ln["trailing_page"] == "4" for ln in lines)

    def test_back_toc_excludes_adjacent_index_and_handles_wrapped_years(
        self, pdf_back_toc_with_index: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_back.json"
        proc = _run_cli("probe", "--pdf", str(pdf_back_toc_with_index), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["recommended_tier"] == "printed_toc"
        t2 = manifest["printed_toc_tier2"]
        assert t2["location"] == "back"
        assert 15 in t2["excluded_index_pages"]
        assert 15 not in t2["candidate_pages"]
        assert 16 in t2["candidate_pages"]

        # Check wrapped multi-line entry with "2025 - 2030" maps to trailing_page "4", not "2030"!
        matching = [ln for ln in t2["lines"] if "2025 - 2030" in ln["text"]]
        assert len(matching) == 1
        assert matching[0]["trailing_page"] == "4"
        assert "Chương 2" in matching[0]["text"]

    def test_two_column_toc_preserves_columns_and_years(
        self, pdf_two_col_toc: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_2col.json"
        proc = _run_cli("probe", "--pdf", str(pdf_two_col_toc), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        t2 = manifest["printed_toc_tier2"]
        assert 1 in t2["candidate_pages"]
        texts = [(ln["text"], ln["trailing_page"]) for ln in t2["lines"]]
        # Left and right columns must not bleed into each other
        assert any("Chapter 1" in t and p == "2" and "Chapter 4" not in t for t, p in texts)
        assert any("2025 - 2030" in t and p == "5" for t, p in texts)
        assert any("Chapter 4" in t and p == "10" and "Chapter 1" not in t for t, p in texts)
        assert any("Appendix" in t and p == "14" for t, p in texts)

    def test_legacy_vn_mixed_spans_decoded_cleanly_in_probe(
        self, pdf_legacy_vn_mixed: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_legacy.json"
        proc = _run_cli("probe", "--pdf", str(pdf_legacy_vn_mixed), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["text_health"]["classification"] == "digital_legacy_vn"
        t2 = manifest["printed_toc_tier2"]
        assert 1 in t2["candidate_pages"]
        lines = t2["lines"]
        assert any("Điều 1: Tổng quan" in ln["text"] and ln["trailing_page"] == "2" for ln in lines)
        assert any("Điều 2: Công nghệ UBND" in ln["text"] and ln["trailing_page"] == "5" for ln in lines)
        assert any("Điều 3: Kiểm định tiếng Việt chuẩn" in ln["text"] and ln["trailing_page"] == "7" for ln in lines)

    def test_single_span_spaced_toc_with_year_ranges_and_bare_year_wrap_lines(
        self, tmp_path: Path
    ) -> None:
        """T048: Single-span space-separated ToC lines ending with a year range + trailing page
        must extract trailing_page, while bare year-range wrap lines stay guarded from splitting.
        """
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "single_span_spaced_year_toc.pdf"
        doc = pymupdf.open()

        p_toc = doc.new_page(width=595, height=842)
        _insert_vn_text(p_toc, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
        # Single-span spaced entries (title + 3+ spaces + trailing page)
        _insert_vn_text(p_toc, (72, 120), "Chương 1: Tổng quan   2", fontsize=11)
        _insert_vn_text(p_toc, (72, 150), "Chương 2: Chiến lược 2025 - 2030   5", fontsize=11)
        _insert_vn_text(p_toc, (72, 180), "Chương 3: Kế hoạch 2025-2030   15", fontsize=11)
        _insert_vn_text(p_toc, (72, 210), "Chapter 4: Plan 2025-2030   120", fontsize=11)
        # Wrapped multi-line entry with bare year-range wrap line ("2025 -   2030")
        _insert_vn_text(p_toc, (72, 250), "Chương 5: Định hướng phát triển giai đoạn", fontsize=11)
        _insert_vn_text(p_toc, (72, 268), "2025 -   2030", fontsize=11)
        _insert_vn_text(p_toc, (72, 286), "khu vực Đông Nam Á   135", fontsize=11)
        # Standalone bare year-range lines (no trailing page, separated by >28pt from previous)
        _insert_vn_text(p_toc, (72, 340), "Chiến lược 2025 - 2030", fontsize=11)
        _insert_vn_text(p_toc, (72, 380), "2025 -      2030", fontsize=11)

        # Add body pages so the PDF is a normal multi-page document
        for idx in range(2, 11):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Nội dung trang {idx}", fontsize=11)

        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_spaced_years.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        t2 = manifest["printed_toc_tier2"]
        assert 1 in t2["candidate_pages"]
        lines = t2["lines"]
        by_text = [(ln["text"], ln["trailing_page"]) for ln in lines]

        assert ("Chương 1: Tổng quan", "2") in by_text
        assert ("Chương 2: Chiến lược 2025 - 2030", "5") in by_text
        assert ("Chương 3: Kế hoạch 2025-2030", "15") in by_text
        assert ("Chapter 4: Plan 2025-2030", "120") in by_text
        # Bare wrap lines ("2025 -   2030", "2025 -      2030", "Chiến lược 2025 - 2030")
        # must NOT be falsely split as trailing_page="2030"
        assert not any(tp == "2030" for _, tp in by_text), f"False year split detected: {by_text}"
        assert any(
            "Chương 5" in txt and "2025 - 2030" in txt and "Đông Nam Á" in txt and tp == "135"
            for txt, tp in by_text
        ), f"Wrapped year-range line did not stitch cleanly: {by_text}"
        # Only the 5 real entries with trailing pages should be emitted in printed_toc_tier2.lines
        assert len(by_text) == 5, f"Unexpected ToC lines extracted: {by_text}"

    def test_parse_column_toc_lines_year_range_anchor_edge_cases(self) -> None:
        """T048 unit test: verify _parse_column_toc_lines directly on spaced year-range cases,
        including >15-char spaced bare year ranges ('2025 -      2030').
        """
        from _pdf_probe import _parse_column_toc_lines

        def _make_frag(text: str, y0: float, x0: float = 72.0, x1: float = 450.0) -> dict:
            return {
                "x0": x0,
                "y0": y0,
                "x1": x1,
                "y1": y0 + 12.0,
                "text": text,
                "font_size": 11.0,
                "is_bold": False,
                "dir": (1.0, 0.0),
            }

        # Space each row > 35pt apart so stitcher keeps each row independent
        frags = [
            _make_frag("Chương 2: Chiến lược 2025 - 2030   5", 100.0),
            _make_frag("Chương 2: Kế hoạch 2025-2030   15", 150.0),
            _make_frag("Chapter 2: Plan 2025-2030   120", 200.0),
            _make_frag("2025 -   2030", 250.0),
            _make_frag("2025 -      2030", 300.0),
            _make_frag("Chiến lược 2025 - 2030", 350.0),
            _make_frag("Chiến lược 2025 -   2030", 400.0),
            # Split 2-fragment bare year range (gap >= 14pt) must stay guarded
            _make_frag("2025 -", 450.0, x0=72.0, x1=110.0),
            _make_frag("2030", 450.0, x0=135.0, x1=165.0),
            # Split 2-fragment title ending in year range + valid page token (gap >= 14pt)
            _make_frag("Chapter 2: Plan 2025 - 2030", 500.0, x0=72.0, x1=260.0),
            _make_frag("2005", 500.0, x0=500.0, x1=530.0),
        ]
        parsed = _parse_column_toc_lines(frags, page_num=1, page_height=842.0)
        got = [(ln["text"], ln["trailing_page"]) for ln in parsed]
        assert got == [
            ("Chương 2: Chiến lược 2025 - 2030", "5"),
            ("Chương 2: Kế hoạch 2025-2030", "15"),
            ("Chapter 2: Plan 2025-2030", "120"),
            ("2025 - 2030", None),
            ("2025 - 2030", None),
            ("Chiến lược 2025 - 2030", None),
            ("Chiến lược 2025 - 2030", None),
            ("2025 - 2030", None),
            ("Chapter 2: Plan 2025 - 2030", "2005"),
        ]


class TestRenderPages:
    def test_render_grid_96dpi_and_single_180dpi(
        self, pdf_scanned_with_toc: Path, tmp_path: Path
    ) -> None:
        src_files_before = set(pdf_scanned_with_toc.parent.iterdir())
        grid_dir = tmp_path / "renders_grid"
        single_dir = tmp_path / "renders_single"

        p_grid = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_scanned_with_toc),
            "--pages",
            "1-4",
            "--out-dir",
            str(grid_dir),
            "--mode",
            "grid",
        )
        assert p_grid.returncode == 0, p_grid.stderr + p_grid.stdout
        grid_data = json.loads(p_grid.stdout)
        assert grid_data["status"] == "OK"
        assert len(grid_data["files"]) == 1  # 4 pages fit into one 2x2 contact sheet
        assert grid_data["files"][0]["dpi"] == 96
        assert grid_data["files"][0]["pages"] == [1, 2, 3, 4]
        assert Path(grid_data["files"][0]["path"]).exists()

        p_single = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_scanned_with_toc),
            "--pages",
            "2,3",
            "--out-dir",
            str(single_dir),
            "--mode",
            "single",
            "--dpi",
            "180",
        )
        assert p_single.returncode == 0, p_single.stderr + p_single.stdout
        single_data = json.loads(p_single.stdout)
        assert len(single_data["files"]) == 2
        for entry in single_data["files"]:
            assert entry["dpi"] >= 180
            assert len(entry["pages"]) == 1
            assert Path(entry["path"]).exists()
            # 180 DPI on A4 (8.27x11.69 in) yields ~1488x2105 px
            assert entry["width"] >= 1400

        # Ensure source PDF folder wasn't cluttered with extra renders when out-dir is separate
        # (Here tmp_path is shared with fixture, so check only our subdirs were added)
        new_items = set(pdf_scanned_with_toc.parent.iterdir()) - src_files_before
        assert new_items <= {grid_dir, single_dir}


class TestVisualTocCheckRoutingV101:
    """T005 (US1 / QA-004): Verify PdfProbeManifest and ProbeStdoutSummary emit
    visual_toc_check_required and next_action while preserving recommended_tier & one_shot_eligible.
    """

    def _make_heavy_hybrid_fake_ocr(self, tmp_path: Path, page_count: int = 32) -> Path:
        """Create a fast >30p hybrid_fake_ocr PDF using a tiny full-page stretched PNG + garbled hidden text."""
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 84), False)
        pix.set_rect(pix.irect, (255, 255, 255))
        png_bytes = pix.tobytes("png")

        pdf_path = tmp_path / f"hybrid_fake_ocr_{page_count}p.pdf"
        doc = pymupdf.open()
        for num in range(1, page_count + 1):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=png_bytes, keep_proportion=False)
            garbled = (
                f"Chu'o'ng l\ufffd Di6u {num} \ufffd\ufffd\ue001\ue002 "
                "M\ufffd\ufffd c l\ufffd c kh\ufffdng h\ufffdp l\ufffd " * 4
            )
            pg.insert_text((72, 100), garbled, fontname="helv", fontsize=11, render_mode=3)
        doc.save(str(pdf_path))
        doc.close()
        return pdf_path

    def test_scanned_and_fake_ocr_full_probes_require_visual_toc_check(
        self,
        pdf_scanned_short: Path,
        pdf_scanned_with_toc: Path,
        pdf_scanned_heavy: Path,
        pdf_hybrid_fake_ocr: Path,
        tmp_path: Path,
    ) -> None:
        pdf_hybrid_heavy = self._make_heavy_hybrid_fake_ocr(tmp_path, page_count=32)

        cases = [
            (pdf_scanned_short, "scanned_image_only", "scanned_short"),
            (pdf_scanned_with_toc, "scanned_image_only", "scanned_short"),
            (pdf_scanned_heavy, "scanned_image_only", "scanned_heavy_opt_in_ocr"),
            (pdf_hybrid_fake_ocr, "hybrid_fake_ocr", "scanned_short"),
            (pdf_hybrid_heavy, "hybrid_fake_ocr", "scanned_heavy_opt_in_ocr"),
        ]
        for idx, (pdf_path, expected_cls, expected_tier) in enumerate(cases):
            out_json = tmp_path / f"probe_scan_route_{idx}.json"
            proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
            assert proc.returncode == 0, proc.stderr + proc.stdout

            stdout_summary = json.loads(proc.stdout)
            manifest = json.loads(out_json.read_text(encoding="utf-8"))

            assert manifest["text_health"]["classification"] == expected_cls
            assert manifest["recommended_tier"] == expected_tier
            assert manifest["one_shot_eligible"] is False
            assert manifest["visual_toc_check_required"] is True
            assert manifest["next_action"] == "render_grid_check_visual_toc_before_ocr"

            # Consistency invariant between probe.json and stdout summary
            assert stdout_summary["recommended_tier"] == expected_tier
            assert stdout_summary["one_shot_eligible"] is False
            assert stdout_summary["visual_toc_check_required"] is True
            assert stdout_summary["next_action"] == "render_grid_check_visual_toc_before_ocr"
            assert manifest["visual_toc_check_required"] == stdout_summary["visual_toc_check_required"]
            assert manifest["next_action"] == stdout_summary["next_action"]

    def test_digital_and_chunked_probes_do_not_require_visual_toc_check(
        self,
        pdf_valid_links_toc: Path,
        pdf_front_toc_roman: Path,
        pdf_body_headings_with_chrome: Path,
        pdf_unstructured: Path,
        pdf_legacy_vn_mixed: Path,
        pdf_scanned_heavy: Path,
        tmp_path: Path,
    ) -> None:
        digital_cases = [
            (pdf_valid_links_toc, "digital_clean", "link_goto", True),
            (pdf_front_toc_roman, "digital_clean", "printed_toc", True),
            (pdf_body_headings_with_chrome, "digital_clean", "body_headings", False),
            (pdf_unstructured, "digital_clean", "unstructured", False),
            (pdf_legacy_vn_mixed, "digital_legacy_vn", "printed_toc", True),
        ]
        for idx, (pdf_path, expected_cls, expected_tier, expected_oneshot) in enumerate(digital_cases):
            out_json = tmp_path / f"probe_dig_route_{idx}.json"
            proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
            assert proc.returncode == 0, proc.stderr + proc.stdout

            stdout_summary = json.loads(proc.stdout)
            manifest = json.loads(out_json.read_text(encoding="utf-8"))

            assert manifest["text_health"]["classification"] == expected_cls
            assert manifest["recommended_tier"] == expected_tier
            assert manifest["one_shot_eligible"] is expected_oneshot
            assert manifest["visual_toc_check_required"] is False
            assert manifest["next_action"] == "follow_recommended_tier"

            assert stdout_summary["visual_toc_check_required"] is False
            assert stdout_summary["next_action"] == "follow_recommended_tier"
            assert manifest["visual_toc_check_required"] == stdout_summary["visual_toc_check_required"]
            assert manifest["next_action"] == stdout_summary["next_action"]

        # Chunked --pages calls (both scanned and digital) MUST emit visual_toc_check_required == False
        chunk_cases = [
            (pdf_scanned_heavy, "1-10", "scanned_heavy_opt_in_ocr"),
            (pdf_front_toc_roman, "1-10", "body_headings"),
        ]
        for idx, (pdf_path, pages_spec, expected_tier) in enumerate(chunk_cases):
            out_json = tmp_path / f"probe_chunk_route_{idx}.json"
            proc = _run_cli(
                "probe",
                "--pdf",
                str(pdf_path),
                "--pages",
                pages_spec,
                "--out",
                str(out_json),
            )
            assert proc.returncode == 0, proc.stderr + proc.stdout

            stdout_summary = json.loads(proc.stdout)
            manifest = json.loads(out_json.read_text(encoding="utf-8"))

            assert manifest["recommended_tier"] == expected_tier
            assert manifest["one_shot_eligible"] is False
            assert manifest["visual_toc_check_required"] is False
            assert manifest["next_action"] == "follow_recommended_tier"
            assert stdout_summary["visual_toc_check_required"] is False
            assert stdout_summary["next_action"] == "follow_recommended_tier"


class TestV110DeepTocAuditCropPageSizesAndOpenPages:
    """T008 (US1 / FR-003, FR-006, FR-014)."""

    def test_deep_existing_toc_audit_flags_broken_and_passes_valid_vpdf_outline(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from _pdf_probe import audit_existing_toc

        # 1. Valid outline written via v-pdf-bookmark apply MUST yield quality_flags == [] and status == "healthy"
        outline_p = tmp_path / "valid_outline.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Lời nói đầu", "page": 2},
                        {"level": 1, "title": "Chương 1: Tổng quan về Kiến trúc", "page": 5},
                        {"level": 2, "title": "1.1 Khái niệm cơ bản", "page": 6},
                        {"level": 1, "title": "Chương 2: Thiết kế Hệ thống", "page": 10},
                        {"level": 1, "title": "Chương 3: Triển khai và Kiểm thử", "page": 15},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        valid_out_pdf = tmp_path / "valid_bookmarked.pdf"
        p_app = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_p),
            "--out",
            str(valid_out_pdf),
        )
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout

        probe_valid = tmp_path / "probe_valid_toc.json"
        p_pr = _run_cli("probe", "--pdf", str(valid_out_pdf), "--out", str(probe_valid))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        stdout_valid = json.loads(p_pr.stdout)
        manifest_valid = json.loads(probe_valid.read_text(encoding="utf-8"))
        assert manifest_valid["existing_toc"]["status"] == "healthy"
        assert manifest_valid["existing_toc"]["quality_flags"] == []
        assert stdout_valid["existing_toc"]["quality_flags"] == []

        # 2. Broken outline with dead_dest, nul/control char, literal escape, scanner bullet, and abnormal_fixed_y (y=750)
        broken_pdf = tmp_path / "broken_quality_flags.pdf"
        bdoc = pymupdf.open()
        for i in range(6):
            bdoc.new_page(width=595, height=842)
        bdoc.set_toc(
            [
                [1, "Chương 1\x00: Lỗi NUL ∙∙", 1, {"kind": pymupdf.LINK_GOTO, "page": 0, "to": pymupdf.Point(0, 750.0), "zoom": 0.0}],
                [1, r"Chương 2\u001b: Lỗi mã thoát ∙", 2, {"kind": pymupdf.LINK_GOTO, "page": 1, "to": pymupdf.Point(0, 750.0), "zoom": 0.0}],
                [1, "Chương 3: Tọa độ cố định sai ∙", 3, {"kind": pymupdf.LINK_GOTO, "page": 2, "to": pymupdf.Point(0, 750.0), "zoom": 0.0}],
                [1, "Chương 4: Đích chết", -1, {"kind": pymupdf.LINK_NONE}],
            ]
        )
        bdoc.save(str(broken_pdf))
        bdoc.close()

        with pymupdf.open(str(broken_pdf)) as d:
            audit = audit_existing_toc(d)
        assert audit["status"] == "broken"
        flags = set(audit["quality_flags"])
        assert "dead_dest" in flags
        assert "nul_or_control_title" in flags
        assert "literal_escape_title" in flags
        assert "scanner_bullet_title" in flags
        assert "abnormal_fixed_y" in flags

        # Verify probe CLI stdout summary exposes quality_flags
        probe_broken = tmp_path / "probe_broken_toc.json"
        p_br = _run_cli("probe", "--pdf", str(broken_pdf), "--out", str(probe_broken))
        assert p_br.returncode == 0, p_br.stderr + p_br.stdout
        br_stdout = json.loads(p_br.stdout)
        assert br_stdout["existing_toc"]["status"] == "broken"
        assert "dead_dest" in br_stdout["existing_toc"]["quality_flags"]
        assert "abnormal_fixed_y" in br_stdout["existing_toc"]["quality_flags"]

    def test_render_pages_opaque_rgb_and_normalized_crop(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        out_full = tmp_path / "render_full"
        out_crop = tmp_path / "render_crop"
        out_grid = tmp_path / "render_grid"

        # Full single page MUST be opaque RGB (alpha == 0)
        p_full = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            "3",
            "--out-dir",
            str(out_full),
            "--mode",
            "single",
            "--dpi",
            "150",
        )
        assert p_full.returncode == 0, p_full.stderr + p_full.stdout
        full_data = json.loads(p_full.stdout)
        assert full_data["crop"] is None
        full_pix = pymupdf.Pixmap(full_data["files"][0]["path"])
        assert full_pix.alpha == 0

        # Cropped half-width, half-height region MUST be opaque RGB and ~half dimensions
        p_crop = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            "3",
            "--out-dir",
            str(out_crop),
            "--mode",
            "single",
            "--dpi",
            "150",
            "--crop",
            "0.0,0.0,0.5,0.5",
        )
        assert p_crop.returncode == 0, p_crop.stderr + p_crop.stdout
        crop_data = json.loads(p_crop.stdout)
        assert crop_data["crop"] == [0.0, 0.0, 0.5, 0.5]
        crop_pix = pymupdf.Pixmap(crop_data["files"][0]["path"])
        assert crop_pix.alpha == 0
        assert abs(crop_pix.width - full_pix.width / 2) <= 3
        assert abs(crop_pix.height - full_pix.height / 2) <= 3

        # Grid mode MUST also emit opaque RGB (alpha == 0)
        p_grid = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            "-2",
            "--out-dir",
            str(out_grid),
            "--mode",
            "grid",
        )
        assert p_grid.returncode == 0, p_grid.stderr + p_grid.stdout
        grid_data = json.loads(p_grid.stdout)
        assert grid_data["files"][0]["pages"] == [1, 2]
        grid_pix = pymupdf.Pixmap(grid_data["files"][0]["path"])
        assert grid_pix.alpha == 0

        # Invalid --crop specs MUST return Exit Code 2 JSON
        for bad_crop in ("0,0,0,0.5", "-0.1,0,0.5,0.5", "0.6,0,0.5,0.5", "0,0,1.2,0.5", "0,0,0.5", "a,b,c,d"):
            p_bad = _run_cli(
                "render-pages",
                "--pdf",
                str(pdf_front_toc_roman),
                "--pages",
                "1",
                "--out-dir",
                str(tmp_path / "bad_crop"),
                "--crop",
                bad_crop,
            )
            assert p_bad.returncode == 2, f"Expected exit 2 for --crop={bad_crop!r}: {p_bad.stdout}"
            assert json.loads(p_bad.stdout)["error_code"] == "INVALID_INPUT"

    def test_page_sizes_manifest_grouping_and_open_ended_pages(self, tmp_path: Path) -> None:
        from _pdf_probe import parse_page_spec
        from conftest import _insert_vn_text

        # Open-ended page specs
        assert parse_page_spec("18-", 20) == [18, 19, 20]
        assert parse_page_spec("-3", 20) == [1, 2, 3]
        assert parse_page_spec("-2,19-", 20) == [1, 2, 19, 20]
        for bad in ("-", "--1", "-0", "0-", "1-2-3", "", "25-"):
            with pytest.raises(ValueError):
                parse_page_spec(bad, 20)

        # Mixed page-size PDF: 1 cover (600x900), 4 A4 portrait (595x842), 2 A4 landscape (842x595)
        mixed_pdf = tmp_path / "mixed_page_sizes.pdf"
        doc = pymupdf.open()
        dims = [
            (600, 900),
            (595, 842),
            (595, 842),
            (842, 595),
            (595, 842),
            (842, 595),
            (595, 842),
        ]
        for idx, (w, h) in enumerate(dims, start=1):
            pg = doc.new_page(width=w, height=h)
            _insert_vn_text(pg, (72, 200), f"Nội dung trang {idx} khổ giấy {w}x{h}.", fontsize=11)
        doc.save(str(mixed_pdf))
        doc.close()

        out_json = tmp_path / "probe_mixed_sizes.json"
        proc = _run_cli("probe", "--pdf", str(mixed_pdf), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        psizes = manifest["page_sizes"]
        assert sum(g["pages"] for g in psizes) == 7
        assert psizes == [
            {"width_pt": 595.0, "height_pt": 842.0, "pages": 4, "first_page": 2},
            {"width_pt": 842.0, "height_pt": 595.0, "pages": 2, "first_page": 4},
            {"width_pt": 600.0, "height_pt": 900.0, "pages": 1, "first_page": 1},
        ]

        # Open-ended --pages "5-" works on CLI render-pages
        open_dir = tmp_path / "render_open"
        p_open = _run_cli(
            "render-pages",
            "--pdf",
            str(mixed_pdf),
            "--pages",
            "6-",
            "--out-dir",
            str(open_dir),
            "--mode",
            "single",
            "--dpi",
            "96",
        )
        assert p_open.returncode == 0, p_open.stderr + p_open.stdout
        open_data = json.loads(p_open.stdout)
        assert [f["pages"][0] for f in open_data["files"]] == [6, 7]


class TestV110MixedTocTier3LayoutAndRunningHeaderResets:
    """T018 (US3 / FR-010, FR-011, FR-012, FR-017)."""

    def test_mixed_toc_and_auxiliary_page_split_decimal_currency_and_seed_expansion(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        # 40-page book where front window is pages 1..6 (ceil(0.15*40)=6).
        # Page 5: MỤC LỤC start with decimal/percentage/currency in titles + right-aligned folio rail
        # Page 6: Shared page containing final MỤC LỤC entries ABOVE "DANH MỤC HÌNH"
        # Page 7 (just outside front window 1..6!): Contiguous continuation page (wait: put ToC on 5-6 and expand to 7!)
        # Actually put shared MỤC LỤC + DANH MỤC HÌNH on page 7 and continuation on page 6 so seed expansion catches page 7 too!
        pdf_path = tmp_path / "mixed_toc_and_seed_expansion.pdf"
        doc = pymupdf.open()
        for p in range(1, 41):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 160), f"Nội dung thân bài trang {p} mô tả chi tiết mô hình kinh tế.", fontsize=11)

        # Page 5: Main MỤC LỤC with decimals/percentages/currency inside titles + right folio rail at x=505
        p5 = doc[4]
        _insert_vn_text(p5, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
        rows_p5 = [
            ("Chương 1: Tăng trưởng 12,5% và hệ số 3.14", "10"),
            ("Chương 2: Ngân sách $50 và định mức 50.000đ", "15"),
            ("Chương 3: Chính sách tài khóa", "20"),
        ]
        y = 120
        for title, pg_tok in rows_p5:
            _insert_vn_text(p5, (72, y), title, fontsize=11)
            _insert_vn_text(p5, (505, y), pg_tok, fontsize=11)
            y += 28

        # Page 6: Continuation with tight gap + right folio rail aligned at x=505
        p6 = doc[5]
        rows_p6 = [
            ("Chương 4: Phân tích biến động lãi suất tỷ lệ 12,5% toàn vùng", "25"),
            ("Chương 5: Đầu tư công và hiệu quả kinh tế", "30"),
        ]
        y = 120
        for title, pg_tok in rows_p6:
            _insert_vn_text(p6, (72, y), title, fontsize=11)
            _insert_vn_text(p6, (505, y), pg_tok, fontsize=11)
            y += 28

        # Page 7 (contiguous beyond initial 1..6 front window): shared page with final MỤC LỤC lines ABOVE DANH MỤC HÌNH
        p7 = doc[6]
        _insert_vn_text(p7, (72, 120), "Chương 6: Tổng kết khuyến nghị", fontsize=11)
        _insert_vn_text(p7, (505, 120), "35", fontsize=11)
        _insert_vn_text(p7, (72, 148), "Phụ lục A: Dữ liệu gốc", fontsize=11)
        _insert_vn_text(p7, (505, 148), "38", fontsize=11)
        # Auxiliary section below boundary on the SAME page!
        _insert_vn_text(p7, (200, 260), "DANH MỤC HÌNH", fontsize=14, bold=True)
        _insert_vn_text(p7, (72, 300), "Hình 1.1: Biểu đồ tăng trưởng ................... 11", fontsize=11)
        _insert_vn_text(p7, (72, 326), "Hình 2.1: Cơ cấu ngân sách ...................... 16", fontsize=11)

        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_mixed_toc.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        t2 = manifest["printed_toc_tier2"]

        assert 5 in t2["candidate_pages"]
        assert 6 in t2["candidate_pages"]
        # Seed cluster expansion + mainBeforeAuxiliary split MUST retain page 7's main ToC lines above DANH MỤC HÌNH
        assert 7 in t2["candidate_pages"]
        lines = [(ln["text"], ln["trailing_page"]) for ln in t2["lines"]]
        assert any("12,5%" in t and "3.14" in t and p == "10" for t, p in lines)
        assert any("$50" in t and "50.000đ" in t and p == "15" for t, p in lines)
        assert any("Chương 6: Tổng kết khuyến nghị" in t and p == "35" for t, p in lines)
        assert any("Phụ lục A: Dữ liệu gốc" in t and p == "38" for t, p in lines)
        # Auxiliary lines below DANH MỤC HÌNH MUST be excluded!
        assert not any("Hình 1.1" in t or "Hình 2.1" in t for t, _ in lines)

        # Unit check: bare decimal/percentage/currency strings without trailing page are never mis-split
        from _pdf_probe import _parse_column_toc_lines

        def _mk(text: str, y0: float, x0: float = 72.0, x1: float = 400.0) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + 12.0,
                "text": text, "font_size": 11.0, "is_bold": False, "dir": (1.0, 0.0),
            }

        guarded = _parse_column_toc_lines(
            [
                _mk("Tăng trưởng đạt 12,5%", 100.0),
                _mk("Hệ số quy đổi 3.14", 150.0),
                _mk("Chi phí ước tính $", 200.0, x0=72.0, x1=180.0),
                _mk("50", 200.0, x0=205.0, x1=225.0),
                _mk("Giá trị đơn vị 50.000", 250.0, x0=72.0, x1=200.0),
                _mk("đ", 250.0, x0=220.0, x1=230.0),
            ],
            page_num=1,
            page_height=842.0,
        )
        assert all(ln["trailing_page"] is None for ln in guarded), f"Mis-split decimal/currency: {guarded}"

    def test_tier3_shadow_dedup_superscript_rule_skip_table_peers_and_2line_join(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "tier3_complex_layout.pdf"
        doc = pymupdf.open()

        # Page 1: 4pt bold-shadow duplicate heading (with stacked Vietnamese diacritics!),
        # inline superscript, oversized >36pt decorative rule glyph, 3-column table row, and 2-line wrapped heading
        p1 = doc.new_page(width=595, height=842)
        # Faux-bold shadow duplicate of "Chương 1: Tiếng Việt ệữỹợ" offset by +1.5pt horizontally
        _insert_vn_text(p1, (72.0, 120.0), "Chương 1: Tiếng Việt ệữỹợ", fontsize=16, bold=False)
        _insert_vn_text(p1, (73.5, 120.0), "Chương 1: Tiếng Việt ệữỹợ", fontsize=16, bold=False)

        # Oversized decorative vertical rule glyph (>36pt tall)
        p1.insert_text((40.0, 200.0), "|", fontname="helv", fontsize=48)

        # Body prose at 11pt (sets modal_body_size = 11.0)
        for row in range(6):
            _insert_vn_text(
                p1,
                (72, 200 + row * 22),
                f"Đoạn nội dung văn bản thân bài dòng {row + 1} trình bày chi tiết các tham số thực nghiệm.",
                fontsize=11,
            )

        # 3-column table header row at 12pt bold on the same baseline (peer_count == 2 -> MUST be filtered!)
        _insert_vn_text(p1, (72, 380), "Chỉ tiêu", fontsize=12, bold=True)
        _insert_vn_text(p1, (240, 380), "Giá trị đo", fontsize=12, bold=True)
        _insert_vn_text(p1, (410, 380), "Ghi chú", fontsize=12, bold=True)

        # Page 2: 2-line wrapped heading + raised superscript (sup.y0 < host.y0) + lowered subscript
        p2 = doc.new_page(width=595, height=842)
        _insert_vn_text(p2, (72, 120), "Chương 2: Phương pháp Phân tích Dữ liệu", fontsize=16, bold=True)
        _insert_vn_text(p2, (72, 140), "trong Hệ thống Thông tin Hiện đại", fontsize=16, bold=True)

        # Measure exact rendered host bboxes so sub/superscript placement is deterministic across OS fonts
        _insert_vn_text(p2, (72, 220), "2.1 Mô hình hóa H", fontsize=14, bold=True)
        _insert_vn_text(p2, (72, 260), "2.2 Công thức CO", fontsize=14, bold=True)
        h1_bbox = None
        h2_bbox = None
        for blk in p2.get_text("dict").get("blocks", []):
            for ln in blk.get("lines", []):
                ltxt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                if "2.1" in ltxt and ltxt.endswith("H"):
                    h1_bbox = ln["bbox"]
                elif "2.2" in ltxt and ltxt.endswith("CO"):
                    h2_bbox = ln["bbox"]
        assert h1_bbox is not None and h2_bbox is not None

        for row in range(5):
            _insert_vn_text(
                p2,
                (72, 315 + row * 22),
                f"Đoạn văn bản thân bài trang 2 dòng {row + 1} giải thích chi tiết thuật toán.",
                fontsize=11,
            )

        # Insert raised superscript and lowered subscript in separate text objects (like LaTeX/Word font switches)
        # so MuPDF emits them as distinct lines exercising _extract_decoded_fragments cross-fragment merging.
        _insert_vn_text(p2, (h1_bbox[2] + 0.5, 220.0 - 7.5), "2", fontsize=9, bold=False)
        _insert_vn_text(p2, (h2_bbox[2] + 0.5, 260.0 + 5.0), "2", fontsize=9, bold=False)

        # Verify raw PyMuPDF geometry genuinely places raised sup above host.y0 and lowered sub below host.y1
        raw_lines_p2 = [
            (
                "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip(),
                ln["bbox"],
            )
            for blk in p2.get_text("dict").get("blocks", [])
            if blk.get("type") == 0
            for ln in blk.get("lines", [])
        ]
        sup_lines = [bb for txt, bb in raw_lines_p2 if txt == "2" and bb[1] < h1_bbox[1]]
        sub_lines = [bb for txt, bb in raw_lines_p2 if txt == "2" and bb[3] > h2_bbox[3]]
        assert sup_lines, f"Expected raised superscript with y0 < {h1_bbox[1]}, got: {raw_lines_p2}"
        assert sub_lines, f"Expected lowered subscript with y1 > {h2_bbox[3]}, got: {raw_lines_p2}"

        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_t3_complex.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        cands = [c["text"] for c in manifest["body_headings_tier3"]["candidates"]]

        # Shadow duplicate collapsed into ONE clean Vietnamese heading preserving stacked diacritics
        ch1_hits = [t for t in cands if "Chương 1: Tiếng Việt ệữỹợ" in t]
        assert ch1_hits == ["Chương 1: Tiếng Việt ệữỹợ"]

        # Oversized decorative rule skipped
        assert "|" not in cands

        # 3-column table header cells excluded by peer_count >= 2
        assert not any(t in ("Chỉ tiêu", "Giá trị đo", "Ghi chú") for t in cands)

        # 2-line wrapped chapter heading joined into ONE candidate
        assert any(
            "Chương 2: Phương pháp Phân tích Dữ liệu trong Hệ thống Thông tin Hiện đại" == t
            for t in cands
        ), f"Expected joined 2-line heading, got: {cands}"
        assert not any(t == "trong Hệ thống Thông tin Hiện đại" for t in cands)

        # Both raised superscript and lowered subscript MUST merge into their host headings
        assert "2.1 Mô hình hóa H2" in cands, f"Expected merged superscript heading in: {cands}"
        assert "2.2 Công thức CO2" in cands, f"Expected merged subscript heading in: {cands}"
        assert "2" not in cands

    def test_running_header_inline_page_number_resets_guard_decimals_and_years(
        self, tmp_path: Path
    ) -> None:
        from _pdf_probe import extract_inline_margin_page_number
        from conftest import _insert_vn_text

        # Unit checks on extract_inline_margin_page_number
        assert extract_inline_margin_page_number("12 | Chương 1: Mở đầu") == 12
        assert extract_inline_margin_page_number("Báo cáo kỹ thuật — 7") == 7
        assert extract_inline_margin_page_number("Tài liệu nội bộ | Trang 15") == 15
        assert extract_inline_margin_page_number("Phiên bản 2.0 | Tài liệu") is None
        assert extract_inline_margin_page_number("Báo cáo tổng kết — 2025") is None
        assert extract_inline_margin_page_number("2026 | Kế hoạch năm mới") is None

        # Synthetic 16-page concatenated PDF where printed page numbers appear ONLY inside running headers
        pdf_path = tmp_path / "running_header_reset.pdf"
        doc = pymupdf.open()
        for p in range(1, 17):
            pg = doc.new_page(width=595, height=842)
            if p <= 8:
                _insert_vn_text(pg, (72, 42), f"{p} | Phần 1: Hồ sơ khảo sát", fontsize=10)
            else:
                _insert_vn_text(pg, (72, 42), f"Phần 2: Phụ lục nghiệm thu — {p - 8}", fontsize=10)
            if p in (1, 9):
                _insert_vn_text(pg, (72, 130), f"HỒ SƠ {1 if p == 1 else 2}: TIÊU ĐỀ CHÍNH", fontsize=18, bold=True)
            for row in range(5):
                _insert_vn_text(
                    pg,
                    (72, 190 + row * 22),
                    f"Nội dung văn bản chi tiết trang {p} dòng {row + 1} trình bày thông số kỹ thuật.",
                    fontsize=11,
                )
        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_hdr_reset.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--pages", "1-16", "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        assert 9 in manifest["recognition_chunk"]["detected_page_resets"]

    def test_standalone_margin_year_does_not_mask_inline_resets_or_cause_false_resets(
        self, tmp_path: Path
    ) -> None:
        """T032 (FR-012): Standalone unlabelled 4-digit years (1900..2100) in margins must
        neither mask running-header inline page resets nor trigger false resets.
        """
        from _pdf_probe import _detect_printed_page_resets
        from conftest import _insert_vn_text

        # 1. Concatenated 16-page PDF with standalone bottom-margin year "2025" on every page
        #    AND running-header inline page numbers resetting at page 9.
        pdf_masked = tmp_path / "year_margin_with_inline_reset.pdf"
        doc = pymupdf.open()
        for p in range(1, 17):
            pg = doc.new_page(width=595, height=842)
            if p <= 8:
                _insert_vn_text(pg, (72, 42), f"{p} | Phần 1: Hồ sơ khảo sát", fontsize=10)
            else:
                _insert_vn_text(pg, (72, 42), f"Phần 2: Phụ lục nghiệm thu — {p - 8}", fontsize=10)
            _insert_vn_text(pg, (290, 805), "2025", fontsize=10)
            if p in (1, 9):
                _insert_vn_text(pg, (72, 130), f"HỒ SƠ {1 if p == 1 else 2}: TIÊU ĐỀ CHÍNH", fontsize=18, bold=True)
            for row in range(4):
                _insert_vn_text(
                    pg,
                    (72, 190 + row * 22),
                    f"Nội dung văn bản chi tiết trang {p} dòng {row + 1} trình bày thông số kỹ thuật.",
                    fontsize=11,
                )
        doc.save(str(pdf_masked))
        doc.close()

        out_masked = tmp_path / "probe_year_masked.json"
        p_m = _run_cli("probe", "--pdf", str(pdf_masked), "--pages", "1-16", "--out", str(out_masked))
        assert p_m.returncode == 0, p_m.stderr + p_m.stdout
        manifest_m = json.loads(out_masked.read_text(encoding="utf-8"))
        assert manifest_m["recognition_chunk"]["detected_page_resets"] == [9]

        # 2. Normal 6-page PDF where page 1 footer has standalone year "2025" and pages 2..6 have "2".."6"
        #    -> MUST NOT trigger a false reset at page 2!
        pdf_false = tmp_path / "year_margin_no_false_reset.pdf"
        doc2 = pymupdf.open()
        for p in range(1, 7):
            pg = doc2.new_page(width=595, height=842)
            _insert_vn_text(pg, (290, 805), "2025" if p == 1 else str(p), fontsize=10)
            _insert_vn_text(pg, (72, 130), f"Chương {p}: Nội dung bình thường", fontsize=16, bold=True)
            for row in range(4):
                _insert_vn_text(pg, (72, 190 + row * 22), f"Nội dung trang {p} dòng {row + 1}.", fontsize=11)
        doc2.save(str(pdf_false))
        doc2.close()

        out_false = tmp_path / "probe_year_false.json"
        p_f = _run_cli("probe", "--pdf", str(pdf_false), "--pages", "1-6", "--out", str(out_false))
        assert p_f.returncode == 0, p_f.stderr + p_f.stdout
        manifest_f = json.loads(out_false.read_text(encoding="utf-8"))
        assert manifest_f["recognition_chunk"]["detected_page_resets"] == []

        # 3. Direct unit check on boundary years (1900, 2025, 2100 ignored when unlabelled; explicit 'Trang 2025' kept)
        def _mk_margin(text: str, y0: float = 800.0) -> dict:
            return {"x0": 280.0, "y0": y0, "x1": 320.0, "y1": y0 + 12.0, "text": text, "font_size": 10.0, "is_bold": False, "dir": (1.0, 0.0)}

        unit_frags = {
            1: (842.0, [_mk_margin("1900"), _mk_margin("2100")]),
            2: (842.0, [_mk_margin("2")]),
            3: (842.0, [_mk_margin("2025")]),
            4: (842.0, [_mk_margin("4")]),
        }
        assert _detect_printed_page_resets(unit_frags) == []
        labelled_frags = {
            1: (842.0, [_mk_margin("Trang 2025")]),
            2: (842.0, [_mk_margin("1")]),
        }
        assert _detect_printed_page_resets(labelled_frags) == [2]


class TestV120DeepExistingTocAuditAndInspectToc:
    """T004 (US1 / FR-001..FR-005, SC-001, SC-002)."""

    def test_degraded_existing_toc_defects_hidden_after_item_15_and_ux_flags(
        self, tmp_path: Path
    ) -> None:
        import unicodedata

        from conftest import _insert_vn_text

        pdf_path = tmp_path / "degraded_160p_tc02.pdf"
        doc = pymupdf.open()
        for p in range(1, 161):
            pg = doc.new_page(width=595, height=842)
            if p in (1, 158):
                _insert_vn_text(pg, (72, 100), f"Nội dung trang {p}", fontsize=12)

        # Build 30-node 2-level outline (>25 nodes) where nodes 1..15 are clean and ALL defects sit after item 15!
        toc_full: list[list] = []
        # Nodes 1..15 (indices 0..14): clean, monotonic, pages 1..30 (spacing ~2 pages)
        for idx in range(15):
            lvl = 1 if idx % 3 == 0 else 2
            pg = idx * 2 + 1
            toc_full.append(
                [
                    lvl,
                    f"Mục chuẩn số {idx + 1}: Dược liệu sạch",
                    pg,
                    {"kind": pymupdf.LINK_GOTO, "page": pg - 1, "to": pymupdf.Point(0, 0), "zoom": 0.0, "collapse": False},
                ]
            )

        # Nodes 16..30 (indices 15..29): hidden defects after item 15
        nfd_title = unicodedata.normalize("NFD", "Chương 16: Tiếng Việt dấu tổ hợp rời")
        defects = [
            # idx 15: NFD title + nonzero zoom (1.5)
            [1, nfd_title, 32, {"kind": pymupdf.LINK_GOTO, "page": 31, "to": pymupdf.Point(0, 0), "zoom": 1.5, "collapse": False}],
            # idx 16: child pointing BEFORE parent (page 30 < parent page 32)
            [2, "16.1 Mục con trỏ trước cha", 30, {"kind": pymupdf.LINK_GOTO, "page": 29, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 17: normal child advancing to 35
            [2, "16.2 Mục con hợp lệ", 35, {"kind": pymupdf.LINK_GOTO, "page": 34, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 18: sibling stepping backward (page 33 < prev L2 sibling page 35)
            [2, "16.3 Anh em lùi trang", 33, {"kind": pymupdf.LINK_GOTO, "page": 32, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 19: unbalanced open parenthesis
            [1, "Bạch chỉ (rễ", 37, {"kind": pymupdf.LINK_GOTO, "page": 36, "to": pymupdf.Point(0, 0), "zoom": 0.0, "collapse": False}],
            # idx 20: unbalanced close paren + orphan lowercase fragment
            [2, "vỏ cành)", 38, {"kind": pymupdf.LINK_GOTO, "page": 37, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 21: raw appendix code prefix PL-9.4
            [2, "PL-9.4 Thử nghiệm độ hòa tan", 40, {"kind": pymupdf.LINK_GOTO, "page": 39, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 22: embedded page reference (tr.1258)
            [2, "Chuyên luận Cam thảo (tr.1258)", 42, {"kind": pymupdf.LINK_GOTO, "page": 41, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 23: split Vietnamese syllable ("dượ c")
            [2, "Kiểm nghiệm dượ c liệu", 44, {"kind": pymupdf.LINK_GOTO, "page": 43, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 24: split Vietnamese syllable ("hó a")
            [2, "Phân tích hó a lý", 46, {"kind": pymupdf.LINK_GOTO, "page": 45, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 25: orphan lowercase continuation fragment (no parens)
            [2, "của các dẫn chất tinh khiết", 48, {"kind": pymupdf.LINK_GOTO, "page": 47, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 26..28: normal entries up to page 54
            [1, "Chương 17: Phụ lục tổng quát", 50, {"kind": pymupdf.LINK_GOTO, "page": 49, "to": pymupdf.Point(0, 0), "zoom": 0.0, "collapse": False}],
            [2, "17.1 Phương pháp chung", 52, {"kind": pymupdf.LINK_GOTO, "page": 51, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            [2, "17.2 Tiêu chuẩn đối chiếu", 54, {"kind": pymupdf.LINK_GOTO, "page": 53, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
            # idx 29: huge anomalous uncovered gap 54 -> 158 (span = 104 >= 50 and >= 5*median_gap!)
            [1, "Chỉ mục cuối sách", 158, {"kind": pymupdf.LINK_GOTO, "page": 157, "to": pymupdf.Point(0, 0), "zoom": 0.0}],
        ]
        toc_full.extend(defects)
        doc.set_toc(toc_full, collapse=0)
        # Intentionally leave /PageMode unset ("") so missing_page_mode_outlines triggers
        doc.save(str(pdf_path))
        doc.close()

        probe_out = tmp_path / "probe_degraded.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(probe_out))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        stdout_sum = json.loads(proc.stdout)
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))

        et = manifest["existing_toc"]
        assert et["status"] == "degraded"
        assert et["count"] == 30
        assert manifest["one_shot_eligible"] is False
        assert manifest["existing_toc_review_required"] is True
        assert manifest["existing_toc_action"] == "inspect_existing_toc_first"

        qflags = set(et["quality_flags"])
        assert {
            "non_nfc_title",
            "non_monotonic_outline",
            "malformed_or_fragment_title",
            "large_uncovered_gap",
        } <= qflags

        uflags = set(et["ux_flags"])
        assert {
            "missing_page_mode_outlines",
            "uncollapsed_large_outline",
            "nonzero_zoom_dest",
        } <= uflags

        counts = et["audit_counts"]
        assert counts["non_nfc_count"] >= 1
        assert counts["backward_jump_count"] >= 2
        assert counts["sibling_backward_count"] >= 1
        assert counts["child_before_parent_count"] >= 1
        assert counts["malformed_title_count"] >= 7
        assert counts["large_gap_count"] >= 1
        assert counts["max_uncovered_gap"] == 104
        assert counts["collapsed_parent_count"] == 0
        assert counts["nonzero_zoom_count"] >= 1

        # Stdout summary must echo new routing hints, ux_flags, and audit_counts
        assert stdout_sum["existing_toc_review_required"] is True
        assert stdout_sum["existing_toc_action"] == "inspect_existing_toc_first"
        assert stdout_sum["existing_toc"]["status"] == "degraded"
        assert set(stdout_sum["existing_toc"]["ux_flags"]) == uflags
        assert stdout_sum["existing_toc"]["audit_counts"] == counts

        # Chunk probe (--pages) must ALSO emit additive routing keys cleanly
        chunk_probe = tmp_path / "probe_degraded_chunk.json"
        p_ch = _run_cli("probe", "--pdf", str(pdf_path), "--pages", "1-10", "--out", str(chunk_probe))
        assert p_ch.returncode == 0, p_ch.stderr + p_ch.stdout
        ch_stdout = json.loads(p_ch.stdout)
        ch_manifest = json.loads(chunk_probe.read_text(encoding="utf-8"))
        assert ch_manifest["existing_toc_review_required"] is True
        assert ch_manifest["existing_toc_action"] == "inspect_existing_toc_first"
        assert ch_stdout["existing_toc_review_required"] is True
        assert ch_stdout["existing_toc_action"] == "inspect_existing_toc_first"

    def test_zero_false_positives_on_three_chapter_150p_book_and_vpdf_apply_output(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        # 1. 150-page book with 3 long chapters (50 pages each) + normal Vietnamese words ("và", "của", "sở")
        book_3ch = tmp_path / "book_3ch_150p.pdf"
        doc = pymupdf.open()
        for i in range(1, 151):
            pg = doc.new_page(width=595, height=842)
            if i in (1, 51, 101):
                _insert_vn_text(pg, (72, 90), f"Chương {((i - 1) // 50) + 1}", fontsize=16, bold=True)
        doc.set_toc(
            [
                [1, "Chương 1: Sở Y tế và Kế hoạch triển khai", 1],
                [1, "Chương 2: Đánh giá của Hội đồng chuyên môn", 51],
                [1, "Chương 3: Tổng kết và Kiến nghị", 101],
            ]
        )
        doc.set_pagemode("UseOutlines")
        doc.save(str(book_3ch))
        doc.close()

        probe_3ch = tmp_path / "probe_3ch.json"
        p1 = _run_cli("probe", "--pdf", str(book_3ch), "--out", str(probe_3ch))
        assert p1.returncode == 0, p1.stderr + p1.stdout
        m1 = json.loads(probe_3ch.read_text(encoding="utf-8"))
        assert m1["existing_toc"]["status"] == "healthy"
        assert m1["existing_toc"]["quality_flags"] == []
        assert m1["existing_toc"]["ux_flags"] == []
        assert m1["existing_toc"]["audit_counts"]["large_gap_count"] == 0
        assert m1["existing_toc"]["audit_counts"]["malformed_title_count"] == 0
        assert m1["existing_toc_review_required"] is False
        assert m1["existing_toc_action"] == "inspect_existing_toc_first"

        # 2. 60-page PDF with 35 entries (2 levels) written via v-pdf-bookmark apply (auto collapse + UseOutlines)
        src_60 = tmp_path / "book_60p.pdf"
        d60 = pymupdf.open()
        for i in range(1, 61):
            pg = d60.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Nội dung trang {i}", fontsize=11)
        d60.save(str(src_60))
        d60.close()

        entries_35 = []
        for ch in range(1, 8):
            base = (ch - 1) * 8 + 1
            entries_35.append({"level": 1, "title": f"Chương {ch}: Sở khoa học và công nghệ", "page": base})
            for sub in range(1, 5):
                entries_35.append({"level": 2, "title": f"{ch}.{sub} Mục con của chương {ch}", "page": base + sub})
        assert len(entries_35) == 35

        outline_35 = tmp_path / "outline_35.json"
        outline_35.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(src_60),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries_35,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        applied_60 = tmp_path / "book_60p_applied.pdf"
        p_app = _run_cli("apply", "--pdf", str(src_60), "--outline", str(outline_35), "--out", str(applied_60))
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout

        probe_app = tmp_path / "probe_applied_60.json"
        p2 = _run_cli("probe", "--pdf", str(applied_60), "--out", str(probe_app))
        assert p2.returncode == 0, p2.stderr + p2.stdout
        m2 = json.loads(probe_app.read_text(encoding="utf-8"))
        assert m2["existing_toc"]["status"] == "healthy"
        assert m2["existing_toc"]["quality_flags"] == []
        assert m2["existing_toc"]["ux_flags"] == []
        assert m2["existing_toc"]["audit_counts"]["collapsed_parent_count"] == 7
        assert m2["existing_toc"]["audit_counts"]["nonzero_zoom_count"] == 0
        assert m2["existing_toc_review_required"] is False

    def test_inspect_toc_exports_100_percent_800_nodes_password_and_empty_guard(
        self, tmp_path: Path
    ) -> None:
        import os
        import unicodedata

        from _toc_sanitizer import validate_outline_document

        # 1. 800-node PDF with defects deep inside the tree
        pdf_800 = tmp_path / "toc_800_nodes.pdf"
        doc = pymupdf.open()
        for _ in range(200):
            doc.new_page(width=595, height=842)

        toc_800: list[list] = []
        for i in range(800):
            rem = i % 20
            lvl = 1 if rem == 0 else (2 if rem in (1, 5, 9, 13, 17) else 3)
            pg = min(200, (i // 4) + 1)
            title = f"Chuyên luận số {i + 1}"
            if i == 500:
                title = unicodedata.normalize("NFD", "Chuyên luận tiếng Việt NFD số 501")
            elif i == 600:
                title = "PL-12.5 Phụ lục kỹ thuật (tr.601)"
            elif i == 700:
                pg = max(1, pg - 5)  # Backward jump deep at node 701
            toc_800.append([lvl, title, pg])
        doc.set_toc(toc_800, collapse=0)
        doc.save(str(pdf_800))
        doc.close()

        report_file = tmp_path / "inspect_800_report.json"
        export_file = tmp_path / "inspect_800_outline.json"
        p_ins = _run_cli(
            "inspect-toc",
            "--pdf",
            str(pdf_800),
            "--out",
            str(report_file),
            "--export-outline",
            str(export_file),
        )
        assert p_ins.returncode == 0, p_ins.stderr + p_ins.stdout
        summary = json.loads(p_ins.stdout)
        assert summary["status"] == "OK"
        assert Path(summary["out_file"]).resolve() == report_file.resolve()
        assert Path(summary["export_outline_file"]).resolve() == export_file.resolve()
        assert summary["existing_toc_status"] == "degraded"
        assert summary["count"] == 800
        assert summary["max_depth"] == 3
        assert "non_nfc_title" in summary["quality_flags"]
        assert "malformed_or_fragment_title" in summary["quality_flags"]
        assert "non_monotonic_outline" in summary["quality_flags"]
        assert "missing_page_mode_outlines" in summary["ux_flags"]
        assert "uncollapsed_large_outline" in summary["ux_flags"]

        envelope = json.loads(report_file.read_text(encoding="utf-8"))
        assert envelope["status"] == "OK"
        assert len(envelope["source_sha256"]) == 64
        ar = envelope["audit_report"]
        assert ar["count"] == 800
        assert ar["page_count"] == 200
        assert sum(ar["level_counts"].values()) == 800
        assert any(e["index"] == 500 for e in ar["non_nfc_entries"])
        assert any(e["index"] == 600 and "appendix_code_prefix" in e["reasons"] and "embedded_page_ref" in e["reasons"] for e in ar["malformed_entries"])
        assert any(j["index"] == 700 for j in ar["backward_jumps"])
        assert isinstance(ar["top_gaps"], list) and len(ar["top_gaps"]) <= 5

        exported_doc = json.loads(export_file.read_text(encoding="utf-8"))
        assert exported_doc == envelope["outline_document"]
        assert len(exported_doc["entries"]) == 800
        assert exported_doc["extraction_tier"] == "custom"
        assert exported_doc["one_shot_eligible"] is False
        assert validate_outline_document(exported_doc, page_count=200) == []

        # Calling inspect-toc without --out streams full InspectTocEnvelope to stdout
        p_stdout = _run_cli("inspect-toc", "--pdf", str(pdf_800))
        assert p_stdout.returncode == 0, p_stdout.stderr + p_stdout.stdout
        streamed = json.loads(p_stdout.stdout)
        assert streamed["status"] == "OK"
        assert len(streamed["outline_document"]["entries"]) == 800

        # 2. Password-locked PDF with existing TOC -> Exit 3 without pw, Exit 0 with --password-env
        pw_pdf = tmp_path / "pw_existing_toc.pdf"
        pw_doc = pymupdf.open()
        for _ in range(5):
            pw_doc.new_page(width=595, height=842)
        pw_doc.set_toc([[1, "Chương 1: Bảo mật", 1], [1, "Chương 2: Kết thúc", 4]])
        pw_doc.save(
            str(pw_pdf),
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner_pw",
            user_pw="open_secret_99",
            permissions=int(pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_MODIFY),
        )
        pw_doc.close()

        p_nopw = _run_cli("inspect-toc", "--pdf", str(pw_pdf))
        assert p_nopw.returncode == 3
        assert json.loads(p_nopw.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"

        env = dict(os.environ)
        env["VPDF_INSPECT_PW"] = "open_secret_99"
        pw_export = tmp_path / "pw_exported_outline.json"
        p_pw = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "inspect-toc",
                "--pdf",
                str(pw_pdf),
                "--export-outline",
                str(pw_export),
                "--password-env",
                "VPDF_INSPECT_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_pw.returncode == 0, p_pw.stderr + p_pw.stdout
        assert "open_secret_99" not in p_pw.stdout
        assert "open_secret_99" not in p_pw.stderr
        assert len(json.loads(pw_export.read_text(encoding="utf-8"))["entries"]) == 2

        # 3. 0-bookmark PDF with --export-outline -> Exit 2 INVALID_INPUT and file NOT written
        empty_pdf = tmp_path / "empty_toc.pdf"
        ed = pymupdf.open()
        ed.new_page(width=595, height=842)
        ed.save(str(empty_pdf))
        ed.close()

        bad_export = tmp_path / "should_not_exist_outline.json"
        p_empty_exp = _run_cli("inspect-toc", "--pdf", str(empty_pdf), "--export-outline", str(bad_export))
        assert p_empty_exp.returncode == 2
        assert json.loads(p_empty_exp.stdout)["error_code"] == "INVALID_INPUT"
        assert not bad_export.exists()

        # Without --export-outline -> Exit 0 with outline_document is None
        p_empty_ok = _run_cli("inspect-toc", "--pdf", str(empty_pdf))
        assert p_empty_ok.returncode == 0
        empty_env = json.loads(p_empty_ok.stdout)
        assert empty_env["audit_report"]["status"] == "empty"
        assert empty_env["outline_document"] is None

    def test_single_node_outline_with_non_fatal_quality_flags_stays_broken(
        self, tmp_path: Path
    ) -> None:
        """T033 (FR-002): 1-node outlines must ALWAYS classify as 'broken' (precedence:
        broken > degraded > flat > healthy), even when carrying non-fatal quality_flags
        such as non_nfc_title or malformed_or_fragment_title.
        """
        import unicodedata

        from _pdf_probe import audit_existing_toc, inspect_existing_toc

        def _make_pdf_with_toc(name: str, toc: list[list], pages: int = 10) -> Path:
            p = tmp_path / name
            d = pymupdf.open()
            for _ in range(pages):
                d.new_page(width=595, height=842)
            d.set_toc(toc)
            d.save(str(p))
            d.close()
            return p

        # 1. Clean 1-node outline -> broken
        p_clean = _make_pdf_with_toc("single_clean.pdf", [[1, "Chương 1: Tổng quan", 1]])
        with pymupdf.open(str(p_clean)) as d:
            aud_clean = audit_existing_toc(d)
        assert aud_clean["status"] == "broken"
        assert aud_clean["quality_flags"] == []

        # 2. 1-node outline with NFD title -> MUST remain broken (not upgraded to degraded)
        nfd_title = unicodedata.normalize("NFD", "Chương 1: Tổng quan tiếng Việt")
        p_nfd = _make_pdf_with_toc("single_nfd.pdf", [[1, nfd_title, 1]])
        with pymupdf.open(str(p_nfd)) as d:
            aud_nfd = audit_existing_toc(d)
            ins_nfd = inspect_existing_toc(d, source_pdf=p_nfd, source_sha256="0" * 64)
        assert aud_nfd["status"] == "broken"
        assert "non_nfc_title" in aud_nfd["quality_flags"]
        assert aud_nfd["audit_counts"]["non_nfc_count"] == 1
        assert ins_nfd["audit_report"]["status"] == "broken"
        assert ins_nfd["outline_document"]["confidence"] == "low"

        # Verify CLI probe agrees on status and routing
        probe_out = tmp_path / "probe_single_nfd.json"
        proc = _run_cli("probe", "--pdf", str(p_nfd), "--out", str(probe_out))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        m_nfd = json.loads(probe_out.read_text(encoding="utf-8"))
        assert m_nfd["existing_toc"]["status"] == "broken"
        assert "non_nfc_title" in m_nfd["existing_toc"]["quality_flags"]
        assert m_nfd["existing_toc_action"] == "none"

        # 3. 1-node outline with malformed title (unbalanced paren / PL-prefix / embedded page ref) -> broken
        p_mal = _make_pdf_with_toc("single_malformed.pdf", [[1, "PL-9.4 Bạch chỉ (rễ (tr.12)", 2]])
        with pymupdf.open(str(p_mal)) as d:
            aud_mal = audit_existing_toc(d)
        assert aud_mal["status"] == "broken"
        assert "malformed_or_fragment_title" in aud_mal["quality_flags"]
        assert aud_mal["audit_counts"]["malformed_title_count"] == 1

        # 4. Contrast: 2-node outline on distinct pages with NFD title -> degraded
        p_two_nfd = _make_pdf_with_toc(
            "two_node_nfd.pdf",
            [[1, nfd_title, 1], [1, "Chương 2: Nội dung chính", 5]],
        )
        with pymupdf.open(str(p_two_nfd)) as d:
            aud_two = audit_existing_toc(d)
        assert aud_two["status"] == "degraded"
        assert "non_nfc_title" in aud_two["quality_flags"]


class TestV120NativeJpegDynamicGridAndValidation:
    """T010 (US2 / FR-007, FR-008, SC-003)."""

    def _make_textured_scanned_pdf(self, tmp_path: Path, page_count: int = 12) -> Path:
        """Create a fast synthetic scanned PDF with realistic photographic scan-grain texture
        so PNG vs native PyMuPDF JPEG compression reflects real scanned book savings (>=5x).
        """
        w, h = 420, 594
        # Deterministic pseudo-random textured RGB page resembling scanned paper with subtle noise & ink
        raw = bytearray(w * h * 3)
        seed = 123456789
        for y in range(h):
            base_g = 232 - (y % 19)
            row_off = y * w * 3
            for x in range(w):
                seed = (1103515245 * seed + 12345) & 0x7FFFFFFF
                noise = (seed >> 16) % 27 - 13
                v = max(0, min(255, base_g - (x % 13) + noise))
                idx = row_off + x * 3
                raw[idx] = v
                raw[idx + 1] = max(0, v - 3)
                raw[idx + 2] = max(0, v - 8)
        base_pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(raw), False)
        page_png = base_pix.tobytes("png")

        pdf_path = tmp_path / f"textured_scan_{page_count}p.pdf"
        doc = pymupdf.open()
        for p in range(1, page_count + 1):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=page_png, keep_proportion=False)
        doc.save(str(pdf_path))
        doc.close()
        return pdf_path

    def test_render_pages_auto_png_vs_native_jpeg_dynamic_grids_and_size_savings(
        self, tmp_path: Path
    ) -> None:
        scan_pdf = self._make_textured_scanned_pdf(tmp_path, page_count=12)

        # 1. <= 6 single pages under default --format auto -> PNG (100% backward compatible)
        d_single4 = tmp_path / "single4"
        p_s4 = _run_cli(
            "render-pages",
            "--pdf",
            str(scan_pdf),
            "--pages",
            "1-4",
            "--out-dir",
            str(d_single4),
            "--mode",
            "single",
            "--dpi",
            "96",
        )
        assert p_s4.returncode == 0, p_s4.stderr + p_s4.stdout
        s4 = json.loads(p_s4.stdout)
        assert s4["status"] == "OK"
        assert s4["mode"] == "single"
        assert s4["format"] == "png"
        assert s4["jpeg_quality"] is None
        assert s4["grid_cols"] is None
        assert s4["grid_rows"] is None
        assert len(s4["files"]) == 4
        assert s4["total_bytes"] == sum(f["bytes"] for f in s4["files"])
        for f in s4["files"]:
            fp = Path(f["path"])
            assert fp.suffix == ".png"
            assert f["format"] == "png"
            assert f["bytes"] == fp.stat().st_size > 0
            assert fp.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
            assert pymupdf.Pixmap(str(fp)).alpha == 0

        # 2. > 6 single pages under --format auto -> auto-switches to native JPEG
        d_single8 = tmp_path / "single8"
        p_s8 = _run_cli(
            "render-pages",
            "--pdf",
            str(scan_pdf),
            "--pages",
            "1-8",
            "--out-dir",
            str(d_single8),
            "--mode",
            "single",
            "--dpi",
            "96",
        )
        assert p_s8.returncode == 0, p_s8.stderr + p_s8.stdout
        s8 = json.loads(p_s8.stdout)
        assert s8["format"] == "jpeg"
        assert s8["jpeg_quality"] == 78
        assert len(s8["files"]) == 8
        assert s8["total_bytes"] == sum(f["bytes"] for f in s8["files"])
        for f in s8["files"]:
            fp = Path(f["path"])
            assert fp.suffix == ".jpg"
            assert f["format"] == "jpeg"
            assert fp.read_bytes().startswith(b"\xff\xd8\xff")
            assert pymupdf.Pixmap(str(fp)).alpha == 0

        # 3. 3x2 grid (6 pages/sheet) under --format auto -> JPEG, 5x-15x smaller than equivalent PNG!
        d_grid_jpg = tmp_path / "grid3x2_jpg"
        d_grid_png = tmp_path / "grid3x2_png"
        p_gjpg = _run_cli(
            "render-pages",
            "--pdf",
            str(scan_pdf),
            "--pages",
            "1-12",
            "--out-dir",
            str(d_grid_jpg),
            "--mode",
            "grid",
            "--grid-cols",
            "3",
            "--grid-rows",
            "2",
            "--dpi",
            "90",
            "--jpeg-quality",
            "65",
        )
        assert p_gjpg.returncode == 0, p_gjpg.stderr + p_gjpg.stdout
        gjpg = json.loads(p_gjpg.stdout)
        assert gjpg["format"] == "jpeg"
        assert gjpg["jpeg_quality"] == 65
        assert gjpg["grid_cols"] == 3
        assert gjpg["grid_rows"] == 2
        assert len(gjpg["files"]) == 2
        assert gjpg["files"][0]["pages"] == [1, 2, 3, 4, 5, 6]
        assert gjpg["files"][1]["pages"] == [7, 8, 9, 10, 11, 12]
        assert Path(gjpg["files"][0]["path"]).read_bytes().startswith(b"\xff\xd8\xff")
        assert pymupdf.Pixmap(gjpg["files"][0]["path"]).alpha == 0

        p_gpng = _run_cli(
            "render-pages",
            "--pdf",
            str(scan_pdf),
            "--pages",
            "1-12",
            "--out-dir",
            str(d_grid_png),
            "--mode",
            "grid",
            "--grid-cols",
            "3",
            "--grid-rows",
            "2",
            "--dpi",
            "90",
            "--format",
            "png",
        )
        assert p_gpng.returncode == 0, p_gpng.stderr + p_gpng.stdout
        gpng = json.loads(p_gpng.stdout)
        assert gpng["format"] == "png"
        assert gpng["jpeg_quality"] is None
        ratio = gpng["total_bytes"] / max(1, gjpg["total_bytes"])
        assert ratio >= 5.0, f"Expected >=5x JPEG size reduction on scanned grid, got {ratio:.2f}x (png={gpng['total_bytes']}, jpg={gjpg['total_bytes']})"

        # 4. 2x1 tall side-by-side grid with --format jpg alias and --jpeg-quality 82
        d_grid2x1 = tmp_path / "grid2x1"
        p_g21 = _run_cli(
            "render-pages",
            "--pdf",
            str(scan_pdf),
            "--pages",
            "1-4",
            "--out-dir",
            str(d_grid2x1),
            "--mode",
            "grid",
            "--grid-cols",
            "2",
            "--grid-rows",
            "1",
            "--format",
            "jpg",
            "--jpeg-quality",
            "82",
            "--dpi",
            "96",
        )
        assert p_g21.returncode == 0, p_g21.stderr + p_g21.stdout
        g21 = json.loads(p_g21.stdout)
        assert g21["format"] == "jpeg"
        assert g21["jpeg_quality"] == 82
        assert g21["grid_cols"] == 2
        assert g21["grid_rows"] == 1
        assert len(g21["files"]) == 2
        assert g21["files"][0]["pages"] == [1, 2]
        assert g21["files"][1]["pages"] == [3, 4]
        # 2x1 portrait pages side-by-side must be wider than tall
        assert g21["files"][0]["width"] > g21["files"][0]["height"]

    @pytest.mark.parametrize(
        "extra_args",
        [
            ["--grid-cols", "0"],
            ["--grid-cols", "5"],
            ["--grid-cols", "-1"],
            ["--grid-cols", "abc"],
            ["--grid-rows", "0"],
            ["--grid-rows", "5"],
            ["--grid-rows", "-2"],
            ["--jpeg-quality", "29"],
            ["--jpeg-quality", "96"],
            ["--jpeg-quality", "-5"],
            ["--jpeg-quality", "high"],
            ["--format", "bmp"],
            ["--format", "-png"],
            ["--dpi", "10"],
            ["--dpi", "700"],
            ["--dpi", "-96"],
        ],
    )
    def test_render_pages_invalid_format_grid_quality_and_dpi_return_exit_2_json(
        self, pdf_front_toc_roman: Path, tmp_path: Path, extra_args: list[str]
    ) -> None:
        proc = _run_cli(
            "render-pages",
            "--pdf",
            str(pdf_front_toc_roman),
            "--pages",
            "1-2",
            "--out-dir",
            str(tmp_path / "bad_render_opts"),
            "--mode",
            "grid",
            *extra_args,
        )
        assert proc.returncode == 2, f"Expected exit 2 for {extra_args}, got {proc.returncode}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "Traceback" not in proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2


class TestV120FullVisualSweepFlagOver300Pages:
    """T019 (US3 / FR-011)."""

    def _make_fast_scanned_pdf(self, path: Path, page_count: int, *, fake_ocr: bool = False) -> Path:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 56), False)
        pix.set_rect(pix.irect, (255, 255, 255))
        tiny_png = pix.tobytes("png")
        doc = pymupdf.open()
        for num in range(1, page_count + 1):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=tiny_png, keep_proportion=False)
            if fake_ocr:
                garbled = (
                    f"Chu'o'ng l\ufffd Di6u {num} \ufffd\ufffd\ue001\ue002 "
                    "M\ufffd\ufffd c l\ufffd c kh\ufffdng h\ufffdp l\ufffd " * 3
                )
                pg.insert_text((72, 100), garbled, fontname="helv", fontsize=11, render_mode=3)
        doc.save(str(path))
        doc.close()
        return path

    def test_full_visual_sweep_required_true_over_300p_scans_and_false_otherwise(
        self, pdf_scanned_heavy: Path, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        # 1. 305-page scanned_image_only PDF -> full_visual_sweep_required == True, one_shot_eligible == False
        scan_305 = self._make_fast_scanned_pdf(tmp_path / "scan_305p.pdf", 305)
        out_305 = tmp_path / "probe_305.json"
        p_305 = _run_cli("probe", "--pdf", str(scan_305), "--out", str(out_305))
        assert p_305.returncode == 0, p_305.stderr + p_305.stdout
        sum_305 = json.loads(p_305.stdout)
        m_305 = json.loads(out_305.read_text(encoding="utf-8"))
        assert m_305["text_health"]["classification"] == "scanned_image_only"
        assert m_305["full_visual_sweep_required"] is True
        assert m_305["visual_toc_check_required"] is True
        assert m_305["one_shot_eligible"] is False
        assert sum_305["full_visual_sweep_required"] is True

        # Chunk probe (--pages 1-10) on the 305p scan -> full_visual_sweep_required == False
        out_305_chunk = tmp_path / "probe_305_chunk.json"
        p_305c = _run_cli("probe", "--pdf", str(scan_305), "--pages", "1-10", "--out", str(out_305_chunk))
        assert p_305c.returncode == 0, p_305c.stderr + p_305c.stdout
        assert json.loads(p_305c.stdout)["full_visual_sweep_required"] is False
        assert json.loads(out_305_chunk.read_text(encoding="utf-8"))["full_visual_sweep_required"] is False

        # 2. 305-page hybrid_fake_ocr PDF -> full_visual_sweep_required == True
        fake_305 = self._make_fast_scanned_pdf(tmp_path / "fake_305p.pdf", 305, fake_ocr=True)
        out_fake = tmp_path / "probe_fake_305.json"
        p_fake = _run_cli("probe", "--pdf", str(fake_305), "--out", str(out_fake))
        assert p_fake.returncode == 0, p_fake.stderr + p_fake.stdout
        m_fake = json.loads(out_fake.read_text(encoding="utf-8"))
        assert m_fake["text_health"]["classification"] == "hybrid_fake_ocr"
        assert m_fake["full_visual_sweep_required"] is True
        assert json.loads(p_fake.stdout)["full_visual_sweep_required"] is True

        # 3. Exactly 300-page scanned PDF (boundary <= 300) and 35p scanned PDF -> False
        scan_300 = self._make_fast_scanned_pdf(tmp_path / "scan_300p.pdf", 300)
        for idx, spdf in enumerate((scan_300, pdf_scanned_heavy)):
            out_le = tmp_path / f"probe_le300_{idx}.json"
            p_le = _run_cli("probe", "--pdf", str(spdf), "--out", str(out_le))
            assert p_le.returncode == 0, p_le.stderr + p_le.stdout
            assert json.loads(out_le.read_text(encoding="utf-8"))["full_visual_sweep_required"] is False
            assert json.loads(p_le.stdout)["full_visual_sweep_required"] is False

        # 4. 305-page digital_clean PDF -> full_visual_sweep_required == False
        dig_305 = tmp_path / "digital_305p.pdf"
        dd = pymupdf.open()
        for num in range(1, 306):
            pg = dd.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 120), f"Nội dung văn bản số sạch trang {num} phục vụ kiểm thử.", fontsize=11)
        dd.save(str(dig_305))
        dd.close()
        out_dig = tmp_path / "probe_dig_305.json"
        p_dig = _run_cli("probe", "--pdf", str(dig_305), "--out", str(out_dig))
        assert p_dig.returncode == 0, p_dig.stderr + p_dig.stdout
        m_dig = json.loads(out_dig.read_text(encoding="utf-8"))
        assert m_dig["text_health"]["classification"] == "digital_clean"
        assert m_dig["full_visual_sweep_required"] is False
        assert json.loads(p_dig.stdout)["full_visual_sweep_required"] is False


class TestV130InspectTocStyleCountsAndCompactExport:
    """T006 (US1 / FR-004, SC-001)."""

    def test_probe_and_inspect_toc_count_and_export_styles_compactly(self, tmp_path: Path) -> None:
        from _toc_sanitizer import validate_outline_document

        styled_pdf = tmp_path / "styled_inspect_toc.pdf"
        doc = pymupdf.open()
        for p in range(1, 11):
            doc.new_page(width=595, height=842)
        doc.set_toc(
            [
                [1, "Mục thường", 1],
                [1, "Mục in nghiêng", 2, {"kind": pymupdf.LINK_GOTO, "page": 1, "zoom": 0.0, "italic": True}],
                [2, "Mục in đậm", 3, {"kind": pymupdf.LINK_GOTO, "page": 2, "zoom": 0.0, "bold": True}],
                [
                    2,
                    "Mục đậm nghiêng tô màu",
                    4,
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "page": 3,
                        "zoom": 0.0,
                        "italic": True,
                        "bold": True,
                        "color": (0.75, 0.25, 0.125),
                    },
                ],
                [
                    1,
                    "Mục đen mặc định Foxit",
                    6,
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "page": 5,
                        "zoom": 0.0,
                        "color": (0.0, 0.0, 0.0),
                    },
                ],
            ],
            collapse=0,
        )
        doc.set_pagemode("UseOutlines")
        doc.save(str(styled_pdf))
        doc.close()

        # 1. probe reports style counts without degrading status or polluting quality_flags
        probe_out = tmp_path / "probe_styled.json"
        p_pr = _run_cli("probe", "--pdf", str(styled_pdf), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        pr_stdout = json.loads(p_pr.stdout)
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))
        assert manifest["existing_toc"]["status"] == "healthy"
        assert manifest["existing_toc"]["quality_flags"] == []
        counts = manifest["existing_toc"]["audit_counts"]
        assert counts["italic_count"] == 2
        assert counts["bold_count"] == 2
        assert counts["colored_count"] == 1  # Default black /C [0 0 0] MUST be ignored!
        assert pr_stdout["existing_toc"]["audit_counts"]["italic_count"] == 2
        assert pr_stdout["existing_toc"]["audit_counts"]["bold_count"] == 2
        assert pr_stdout["existing_toc"]["audit_counts"]["colored_count"] == 1

        # 2. inspect-toc exports compact non-default styles rounded to 4 decimals
        rep_file = tmp_path / "inspect_styled.json"
        exp_file = tmp_path / "export_styled.json"
        p_ins = _run_cli(
            "inspect-toc",
            "--pdf",
            str(styled_pdf),
            "--out",
            str(rep_file),
            "--export-outline",
            str(exp_file),
        )
        assert p_ins.returncode == 0, p_ins.stderr + p_ins.stdout
        ins_stdout = json.loads(p_ins.stdout)
        assert ins_stdout["audit_counts"]["italic_count"] == 2
        assert ins_stdout["audit_counts"]["bold_count"] == 2
        assert ins_stdout["audit_counts"]["colored_count"] == 1

        exported = json.loads(exp_file.read_text(encoding="utf-8"))
        assert validate_outline_document(exported, page_count=10) == []
        e0, e1, e2, e3, e4 = exported["entries"]

        assert "italic" not in e0 and "bold" not in e0 and "color" not in e0
        assert e1.get("italic") is True and "bold" not in e1 and "color" not in e1
        assert e2.get("bold") is True and "italic" not in e2 and "color" not in e2
        assert e3.get("italic") is True and e3.get("bold") is True
        assert e3["color"] == [0.75, 0.25, 0.125]
        # Default black /C [0 0 0] omitted from compact export!
        assert "italic" not in e4 and "bold" not in e4 and "color" not in e4

        # 3. Round-trip apply on exported outline preserves 100% of styles
        rt_pdf = tmp_path / "styled_roundtrip.pdf"
        p_rt = _run_cli("apply", "--pdf", str(styled_pdf), "--outline", str(exp_file), "--out", str(rt_pdf))
        assert p_rt.returncode == 0, p_rt.stderr + p_rt.stdout
        rcpt = json.loads(p_rt.stdout)
        assert rcpt["status"] == "PASS"
        assert rcpt["styles_preserved"] is True
        assert rcpt["styled_bookmark_count"] == 3


class TestV130AlphabeticalOrderingAuditRecognition:
    """T014 (US2 / FR-008, SC-003)."""

    def test_letter_grouped_az_index_with_synonym_jumps_classifies_healthy(self, tmp_path: Path) -> None:
        az_pdf = tmp_path / "az_letter_grouped_index.pdf"
        doc = pymupdf.open()
        for _ in range(80):
            doc.new_page(width=595, height=842)
        # Intentional Vần A..Đ index with cross-ref synonyms causing child_before_parent & sibling backward jumps
        doc.set_toc(
            [
                [1, "Vần A", 10],
                [2, "Acid ascorbic", 10],
                [2, "Atropin sulfat", 35],
                [1, "Vần B", 20],
                [2, "Ba kích (rễ)", 20],
                [2, "Bạch chỉ", 15],
                [1, "Vần C", 30],
                [2, "Cam thảo (rễ và thân rễ)", 30],
                [2, "Cam thảo nam", 12],
                [1, "Vần D", 40],
                [2, "Dạ cẩm", 40],
                [2, "Dây ruột gà", 20, {"kind": pymupdf.LINK_GOTO, "page": 19, "zoom": 0.0, "italic": True}],
                [1, "Vần Đ", 50],
                [2, "Đan sâm", 50],
            ],
            collapse=1,
        )
        doc.set_pagemode("UseOutlines")
        doc.save(str(az_pdf))
        doc.close()

        probe_out = tmp_path / "probe_az_grouped.json"
        p_pr = _run_cli("probe", "--pdf", str(az_pdf), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        pr_stdout = json.loads(p_pr.stdout)
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))

        assert manifest["existing_toc"]["detected_ordering"] == "alphabetical"
        assert pr_stdout["existing_toc"]["detected_ordering"] == "alphabetical"
        assert manifest["existing_toc"]["status"] == "healthy"
        assert "non_monotonic_outline" not in manifest["existing_toc"]["quality_flags"]
        assert manifest["existing_toc"]["quality_flags"] == []
        # Raw jump counts still reported for audit transparency!
        assert manifest["existing_toc"]["audit_counts"]["backward_jump_count"] >= 3
        assert manifest["existing_toc"]["audit_counts"]["child_before_parent_count"] >= 2

        # inspect-toc stamps ordering == "alphabetical" and suppresses non-monotonic node warnings
        rep_out = tmp_path / "inspect_az.json"
        exp_out = tmp_path / "export_az.json"
        p_ins = _run_cli("inspect-toc", "--pdf", str(az_pdf), "--out", str(rep_out), "--export-outline", str(exp_out))
        assert p_ins.returncode == 0, p_ins.stderr + p_ins.stdout
        ins_stdout = json.loads(p_ins.stdout)
        assert ins_stdout["detected_ordering"] == "alphabetical"
        exported = json.loads(exp_out.read_text(encoding="utf-8"))
        assert exported["ordering"] == "alphabetical"
        assert all(not (e.get("warning") and "không đơn điệu" in e["warning"]) for e in exported["entries"])

    def test_direct_az_sibling_group_without_letter_headers_classifies_healthy(self, tmp_path: Path) -> None:
        vac_pdf = tmp_path / "az_direct_sibling_group.pdf"
        doc = pymupdf.open()
        for _ in range(100):
            doc.new_page(width=595, height=842)
        # Tap 4 style: direct A-Z sibling group under "Vắc xin" (no Vần A..Z headers)
        doc.set_toc(
            [
                [1, "Chuyên luận chung", 1],
                [1, "Vắc xin", 10],
                [2, "Vắc xin bại liệt", 45],
                [2, "Vắc xin bạch hầu", 12],
                [2, "Vắc xin cúm", 60],
                [2, "Vắc xin dại", 22],
                [2, "Vắc xin ho gà", 55],
                [2, "Vắc xin sởi", 18],
                [2, "Vắc xin thương hàn", 70],
                [2, "Vắc xin uốn ván", 30],
                [1, "Phụ lục", 85],
            ],
            collapse=1,
        )
        doc.set_pagemode("UseOutlines")
        doc.save(str(vac_pdf))
        doc.close()

        probe_out = tmp_path / "probe_vac.json"
        p_pr = _run_cli("probe", "--pdf", str(vac_pdf), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))
        assert manifest["existing_toc"]["detected_ordering"] == "alphabetical"
        assert manifest["existing_toc"]["status"] == "healthy"
        assert manifest["existing_toc"]["quality_flags"] == []

    def test_page_ordered_outline_with_random_backward_jumps_stays_degraded(self, tmp_path: Path) -> None:
        broken_pdf = tmp_path / "page_ordered_4_random_jumps.pdf"
        doc = pymupdf.open()
        for _ in range(120):
            doc.new_page(width=595, height=842)

        # 60 non-alphabetical monographs in page order with 4 random backward jumps
        titles = [
            "Nhân sâm", "Táo nhân", "Cam thảo", "Bạch chỉ", "Hương phụ", "Đương quy",
            "Mạch môn", "Liên kiều", "Kim ngân hoa", "Sinh địa", "Hoài sơn", "Phục linh",
            "Trạch tả", "Mẫu đơn bì", "Sơn thù du", "Kỷ tử", "Hoàng kỳ", "Phòng phong",
            "Bạch truật", "Trần bì", "Bán hạ", "Cát cánh", "Chỉ thực", "Hậu phác",
            "Mộc hương", "Sa nhân", "Đậu khấu", "Thảo quả", "Quế chi", "Ma hoàng",
            "Tế tân", "Cảo bản", "Khương hoạt", "Độc hoạt", "Tần giao", "Uy linh tiên",
            "Ngưu tất", "Đỗ trọng", "Tục đoạn", "Cẩu tích", "Ba kích", "Nhục thung dung",
            "Dâm dương hoắc", "Ích trí nhân", "Bổ cốt chỉ", "Thỏ ty tử", "Sa uyển tử", "Khiếm thực",
            "Liên nhục", "Sơn dược", "Ý dĩ", "Biển đậu", "Đại táo", "Mật ong",
            "Đảng sâm", "Thái tử sâm", "Tây dương sâm", "Hoàng tinh", "Ngọc trúc", "Sa sâm",
        ]
        toc = []
        for idx, t in enumerate(titles):
            pg = (idx * 2) + 1
            # Inject 4 random backward page jumps (Tap 1/2 style defects)
            if idx in (10, 25, 40, 52):
                pg = max(1, pg - 7)
            toc.append([1, t, min(120, pg)])
        doc.set_toc(toc, collapse=0)
        doc.set_pagemode("UseOutlines")
        doc.save(str(broken_pdf))
        doc.close()

        probe_out = tmp_path / "probe_random_jumps.json"
        p_pr = _run_cli("probe", "--pdf", str(broken_pdf), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))
        assert manifest["existing_toc"]["detected_ordering"] == "physical_page"
        assert "non_monotonic_outline" in manifest["existing_toc"]["quality_flags"]
        assert manifest["existing_toc"]["status"] == "degraded"

        # Also guard against sequentially numbered chapters ("Chương 1..8") with 2 backward bugs
        ch_pdf = tmp_path / "numbered_chapters_with_jumps.pdf"
        cdoc = pymupdf.open()
        for _ in range(50):
            cdoc.new_page(width=595, height=842)
        cdoc.set_toc(
            [
                [1, "Chương 1: Mở đầu", 1],
                [1, "Chương 2: Cơ sở lý thuyết", 10],
                [1, "Chương 3: Phương pháp lỗi lùi", 7],
                [1, "Chương 4: Thực nghiệm", 20],
                [1, "Chương 5: Thảo luận lỗi lùi", 15],
                [1, "Chương 6: Kết luận", 35],
            ],
            collapse=0,
        )
        cdoc.set_pagemode("UseOutlines")
        cdoc.save(str(ch_pdf))
        cdoc.close()

        p_ch = _run_cli("probe", "--pdf", str(ch_pdf), "--out", str(tmp_path / "probe_ch_jumps.json"))
        assert p_ch.returncode == 0
        m_ch = json.loads((tmp_path / "probe_ch_jumps.json").read_text(encoding="utf-8"))
        assert m_ch["existing_toc"]["detected_ordering"] == "physical_page"
        assert "non_monotonic_outline" in m_ch["existing_toc"]["quality_flags"]
        assert m_ch["existing_toc"]["status"] == "degraded"


class TestV130ScientificIupacPrefixesAndSystemicGapGating:
    """T027 (US4 / FR-011, FR-012, SC-005)."""

    def test_iupac_scientific_lowercase_prefixes_zero_fp_vs_real_orphan_fragments(
        self, tmp_path: Path
    ) -> None:
        # 1. Clean scientific/pharmacopoeia PDF with IUPAC lowercase prefixes -> 0 malformed, healthy!
        iupac_pdf = tmp_path / "iupac_scientific_clean.pdf"
        doc = pymupdf.open()
        for _ in range(30):
            doc.new_page(width=595, height=842)
        doc.set_toc(
            [
                [1, "Chuyên luận Hóa dược", 1],
                [2, "all-rac-Alpha Tocopherol", 1],
                [2, "all-rac-Alpha Tocopheryl acetat", 3],
                [2, "rac-Menthol", 5],
                [2, "dl-Camphor", 7],
                [2, "meso-Tartaric acid", 9],
                [2, "endo-Borneol", 11],
                [2, "exo-Norbornane", 12],
                [2, "syn-Oxime derivative", 13],
                [2, "anti-Isomer", 14],
                [2, "ortho-Chlorophenol", 15],
                [2, "meta-Cresol", 16],
                [2, "para-Aminobenzoic acid", 17],
                [2, "alpha-Tocopherol", 18],
                [2, "beta-Carotene", 19],
                [2, "gamma-Oryzanol", 20],
                [2, "delta-Lactone", 21],
                [2, "omega-3 Acid ethyl esters", 22],
                [2, "cyclo-Hexane", 23],
                [2, "poly-Ethylene glycol", 24],
                [2, "sn-Glycerol 3-phosphate", 25],
                [2, "erythro-Mefloquine", 26],
                [2, "e.g. Reference Standard", 27],
                [2, "i.e. Pharmacopoeia Grade", 28],
            ],
            collapse=1,
        )
        doc.set_pagemode("UseOutlines")
        doc.save(str(iupac_pdf))
        doc.close()

        p_iupac = _run_cli("probe", "--pdf", str(iupac_pdf), "--out", str(tmp_path / "probe_iupac.json"))
        assert p_iupac.returncode == 0, p_iupac.stderr + p_iupac.stdout
        m_iupac = json.loads((tmp_path / "probe_iupac.json").read_text(encoding="utf-8"))
        assert m_iupac["existing_toc"]["status"] == "healthy"
        assert m_iupac["existing_toc"]["quality_flags"] == []
        assert m_iupac["existing_toc"]["audit_counts"]["malformed_title_count"] == 0

        # 2. Real broken lowercase fragments MUST still be flagged 100% as orphan_fragment -> degraded!
        orphan_pdf = tmp_path / "real_orphan_fragments.pdf"
        odoc = pymupdf.open()
        for _ in range(15):
            odoc.new_page(width=595, height=842)
        odoc.set_toc(
            [
                [1, "Chương 1: Tổng quan", 1],
                [2, "vỏ cành)", 3],
                [2, "tinh dầu", 6],
                [2, "của các dẫn chất tinh khiết", 9],
                [1, "Chương 2: Kết luận", 12],
            ],
            collapse=0,
        )
        odoc.set_pagemode("UseOutlines")
        odoc.save(str(orphan_pdf))
        odoc.close()

        rep_orph = tmp_path / "inspect_orphan.json"
        p_orph = _run_cli("inspect-toc", "--pdf", str(orphan_pdf), "--out", str(rep_orph))
        assert p_orph.returncode == 0, p_orph.stderr + p_orph.stdout
        env_orph = json.loads(rep_orph.read_text(encoding="utf-8"))
        ar = env_orph["audit_report"]
        assert ar["status"] == "degraded"
        assert "malformed_or_fragment_title" in ar["quality_flags"]
        assert ar["audit_counts"]["malformed_title_count"] == 3
        flagged_titles = {e["raw_title"]: e["reasons"] for e in ar["malformed_entries"]}
        assert "orphan_fragment" in flagged_titles["vỏ cành)"]
        assert "orphan_fragment" in flagged_titles["tinh dầu"]
        assert "orphan_fragment" in flagged_titles["của các dẫn chất tinh khiết"]

    def test_systemic_vs_localized_large_uncovered_gap_gating(self, tmp_path: Path) -> None:
        # 1. Tap 4 complete pattern: 816p dense reference book with 2 localized gaps (73p + 58p = 131p = 16.05% < 25%)
        #    -> status == "healthy", quality_flags == [], "localized_large_gap" in ux_flags, uncovered_gaps preserved!
        loc_pdf = tmp_path / "dense_816p_2_localized_gaps.pdf"
        doc = pymupdf.open()
        for _ in range(816):
            doc.new_page(width=595, height=842)

        toc_loc: list[list] = []
        # Dense monographs every 2 pages from 1..399 (200 entries), then 73p IR spectra gap (399..472),
        # then dense entries 472..698 (114 entries), then 58p reagent table gap (698..756), then 756..816 (31 entries)
        idx_num = 1
        for pg in range(1, 400, 2):
            toc_loc.append([1, f"Chuyên luận {idx_num}", pg])
            idx_num += 1
        for pg in range(472, 699, 2):
            toc_loc.append([1, f"Phụ lục {idx_num}", pg])
            idx_num += 1
        for pg in range(756, 817, 2):
            toc_loc.append([1, f"Bảng tra cứu {idx_num}", pg])
            idx_num += 1
        # Add 1 child to keep depth >= 2 and collapse=1 so other ux_flags don't interfere
        toc_loc.insert(1, [2, "Tiểu mục 1.1", 1])

        doc.set_toc(toc_loc, collapse=1)
        doc.set_pagemode("UseOutlines")
        doc.save(str(loc_pdf))
        doc.close()

        rep_loc = tmp_path / "inspect_localized_816p.json"
        p_loc = _run_cli("inspect-toc", "--pdf", str(loc_pdf), "--out", str(rep_loc))
        assert p_loc.returncode == 0, p_loc.stderr + p_loc.stdout
        ar_loc = json.loads(rep_loc.read_text(encoding="utf-8"))["audit_report"]
        assert ar_loc["status"] == "healthy"
        assert ar_loc["quality_flags"] == []
        assert "localized_large_gap" in ar_loc["ux_flags"]
        assert ar_loc["audit_counts"]["large_gap_count"] == 2
        assert ar_loc["audit_counts"]["large_gap_span_total"] == 131
        assert [g["span"] for g in ar_loc["uncovered_gaps"]] == [73, 58]

        # 2. Tap 4 original pattern: 816p with 7 large gaps (~74%) -> systemic degraded!
        sys7_pdf = tmp_path / "systemic_816p_7_gaps.pdf"
        d7 = pymupdf.open()
        for _ in range(816):
            d7.new_page(width=595, height=842)
        toc_7: list[list] = [[1, f"Mục đầu {i}", i] for i in range(1, 31)]
        # 7 gaps of 85p each across pages 30..750
        p_cursor = 30
        for g_i in range(7):
            p_cursor += 85
            toc_7.append([1, f"Phụ lục thưa {g_i + 1}", p_cursor])
        toc_7.append([1, "Kết thúc", 815])
        d7.set_toc(toc_7, collapse=1)
        d7.set_pagemode("UseOutlines")
        d7.save(str(sys7_pdf))
        d7.close()

        p_s7 = _run_cli("probe", "--pdf", str(sys7_pdf), "--out", str(tmp_path / "probe_sys7.json"))
        assert p_s7.returncode == 0
        m_s7 = json.loads((tmp_path / "probe_sys7.json").read_text(encoding="utf-8"))
        assert m_s7["existing_toc"]["status"] == "degraded"
        assert "large_uncovered_gap" in m_s7["existing_toc"]["quality_flags"]
        assert "localized_large_gap" not in m_s7["existing_toc"]["ux_flags"]
        assert m_s7["existing_toc"]["audit_counts"]["large_gap_count"] >= 7

        # 3. Single huge gap >= max(120, int(page_count * 0.35)) on 300p book (1 gap of 125p -> 125 >= 120) -> degraded!
        single_big_pdf = tmp_path / "single_huge_gap_300p.pdf"
        ds = pymupdf.open()
        for _ in range(300):
            ds.new_page(width=595, height=842)
        toc_sb = [[1, f"Chương {i}", i * 2] for i in range(1, 60)]  # pages 2..118
        toc_sb.extend([[1, f"Phần cuối {i}", 243 + i * 2] for i in range(25)])  # gap 118..243 = 125p!
        ds.set_toc(toc_sb, collapse=1)
        ds.set_pagemode("UseOutlines")
        ds.save(str(single_big_pdf))
        ds.close()

        p_sb = _run_cli("probe", "--pdf", str(single_big_pdf), "--out", str(tmp_path / "probe_sb.json"))
        assert p_sb.returncode == 0
        m_sb = json.loads((tmp_path / "probe_sb.json").read_text(encoding="utf-8"))
        assert m_sb["existing_toc"]["status"] == "degraded"
        assert "large_uncovered_gap" in m_sb["existing_toc"]["quality_flags"]
        assert m_sb["existing_toc"]["audit_counts"]["max_uncovered_gap"] == 125
        assert m_sb["existing_toc"]["audit_counts"]["large_gap_span_total"] == 125


class TestV140HighDpiWhitespaceAndDynamic2ColToc:
    """T005 (US1 / FR-001, FR-003, FR-004, FR-015, SC-001, SC-002)."""

    def test_high_dpi_1576x2050_whitespace_preservation_and_decorative_glyph_filter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from _pdf_probe import _extract_decoded_fragments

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
                return {
                    "blocks": [
                        {
                            "type": 0,
                            "lines": [
                                # High-DPI normal line with explicit 40pt whitespace spans (>36pt old bug!)
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (100.0, 120.0, 650.0, 162.0),
                                    "spans": [
                                        {"text": "Mục", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (100.0, 120.0, 190.0, 162.0)},
                                        {"text": " ", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (190.0, 120.0, 210.0, 162.0)},
                                        {"text": "lục", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (210.0, 120.0, 280.0, 162.0)},
                                        {"text": " ", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (280.0, 120.0, 300.0, 162.0)},
                                        {"text": "tra", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (300.0, 120.0, 370.0, 162.0)},
                                        {"text": " ", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (370.0, 120.0, 390.0, 162.0)},
                                        {"text": "cứu", "font": "Arial", "size": 40.0, "flags": 16, "bbox": (390.0, 120.0, 470.0, 162.0)},
                                    ],
                                },
                                # High-DPI line with word gaps (no explicit space span) + 49- prefix
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (100.0, 220.0, 620.0, 260.0),
                                    "spans": [
                                        {"text": "49‐", "font": "Arial", "size": 38.0, "flags": 0, "bbox": (100.0, 220.0, 155.0, 260.0)},
                                        {"text": "Bách", "font": "Arial", "size": 38.0, "flags": 0, "bbox": (168.0, 220.0, 260.0, 260.0)},
                                        {"text": "bộ", "font": "Arial", "size": 38.0, "flags": 0, "bbox": (272.0, 220.0, 320.0, 260.0)},
                                        {"text": "Collins", "font": "Arial", "size": 38.0, "flags": 0, "bbox": (334.0, 220.0, 460.0, 260.0)},
                                    ],
                                },
                                # Giant decorative non-alnum glyph (> 4.5% of 2050 = 92.25pt) MUST be filtered
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (80.0, 300.0, 100.0, 415.0),
                                    "spans": [
                                        {"text": "{", "font": "Arial", "size": 110.0, "flags": 0, "bbox": (80.0, 300.0, 100.0, 415.0)},
                                    ],
                                },
                                # Cross-gutter merged horizontal line (gap_x = 120 >= max(24, 1.65*30=49.5)) MUST split into 2 fragments
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (100.0, 480.0, 1400.0, 512.0),
                                    "spans": [
                                        {"text": "Aconitum", "font": "Arial", "size": 30.0, "flags": 0, "bbox": (100.0, 480.0, 260.0, 512.0)},
                                        {"text": "12", "font": "Arial", "size": 30.0, "flags": 0, "bbox": (680.0, 480.0, 720.0, 512.0)},
                                        {"text": "     ", "font": "Arial", "size": 30.0, "flags": 0, "bbox": (720.0, 480.0, 840.0, 512.0)},
                                        {"text": "Aloe", "font": "Arial", "size": 30.0, "flags": 0, "bbox": (840.0, 480.0, 920.0, 512.0)},
                                        {"text": "45", "font": "Arial", "size": 30.0, "flags": 0, "bbox": (1360.0, 480.0, 1400.0, 512.0)},
                                    ],
                                },
                            ],
                        }
                    ]
                }

        frags = _extract_decoded_fragments(_FakePage())
        texts = [f["text"] for f in frags]
        assert "Mục lục tra cứu" in texts
        assert "49‐ Bách bộ Collins" in texts
        assert "{" not in texts
        # Cross-gutter line must have been split into two separate fragments
        assert any("Aconitum" in t and "Aloe" not in t for t in texts)
        assert any("Aloe" in t and "Aconitum" not in t for t in texts)
        left_frag = next(f for f in frags if "Aconitum" in f["text"])
        right_frag = next(f for f in frags if "Aloe" in f["text"])
        assert left_frag["x1"] < 760.0
        assert right_frag["x0"] > 800.0

    def test_off_center_2col_toc_extraction_and_1col_folio_rail_guard(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text
        from _pdf_probe import _split_column_fragments, extract_tier2_printed_toc

        # 1. Off-center 2-column ToC (1576x2050 pt, gutter at x ~ 845 pt = 53.6% width, font 28pt)
        pdf_2col = tmp_path / "high_dpi_off_center_2col_toc.pdf"
        doc = pymupdf.open()
        for i in range(1, 31):
            pg = doc.new_page(width=1576, height=2050)
            _insert_vn_text(pg, (120, 200), f"Nội dung cây thuốc trang {i}", fontsize=30)

        # Back ToC across 4 pages (pages 31..34)
        page_cursor = 1
        for tp in range(4):
            pg = doc.new_page(width=1576, height=2050)
            if tp == 0:
                _insert_vn_text(pg, (560, 140), "MỤC LỤC TRA CỨU", fontsize=40, bold=True)
            y = 260
            for row in range(6):
                # Left column x=100..780 (folio at 730)
                if tp == 0 and row == 1:
                    # Wrapped multi-line title at font size 28pt (dy > 28pt old fixed threshold!)
                    _insert_vn_text(pg, (100, y), f"Mục {page_cursor} Cây thuốc quý", fontsize=28)
                    _insert_vn_text(pg, (100, y + 40), "phân vùng Tây Bắc", fontsize=28)
                    _insert_vn_text(pg, (710, y + 40), str(page_cursor), fontsize=28)
                    y += 100
                else:
                    _insert_vn_text(pg, (100, y), f"Mục trái {tp + 1}.{row + 1}", fontsize=28)
                    _insert_vn_text(pg, (710, y), str(page_cursor), fontsize=28)
                    y += 64
                page_cursor += 1
            y = 260
            for row in range(6):
                # Right column x=900..1490 (shifted right of center 788pt!)
                _insert_vn_text(pg, (900, y), f"Mục phải {tp + 1}.{row + 1}", fontsize=28)
                _insert_vn_text(pg, (1430, y), str(page_cursor), fontsize=28)
                y += 64
                page_cursor += 1

        doc.save(str(pdf_2col))
        doc.close()

        with pymupdf.open(str(pdf_2col)) as d:
            t2 = extract_tier2_printed_toc(d)

        assert t2["location"] == "back"
        assert t2["candidate_pages"] == [31, 32, 33, 34]
        assert len(t2["lines"]) >= 48
        # Verify monotonic trailing page order within each ToC page (left col then right col)
        for pnum in (31, 32, 33, 34):
            pg_nums = [int(ln["trailing_page"]) for ln in t2["lines"] if ln["page"] == pnum and str(ln["trailing_page"]).isdigit()]
            assert pg_nums == sorted(pg_nums), f"Page {pnum} trailing pages not monotonic: {pg_nums}"
        # Verify wrapped high-DPI title was stitched together
        assert any("Cây thuốc quý phân vùng Tây Bắc" in ln["text"] for ln in t2["lines"])

        # 2. 1-column standard ToC with right-aligned page numbers MUST NOT be split into 2 columns
        one_col_frags = []
        for idx in range(6):
            y0 = 120.0 + idx * 24.0
            one_col_frags.append(
                {
                    "x0": 60.0,
                    "y0": y0,
                    "x1": 210.0,
                    "y1": y0 + 14.0,
                    "text": f"Chương {idx + 1}: Tổng quan",
                    "font_size": 11.0,
                    "is_bold": False,
                    "dir": (1.0, 0.0),
                }
            )
            one_col_frags.append(
                {
                    "x0": 510.0,
                    "y0": y0,
                    "x1": 530.0,
                    "y1": y0 + 14.0,
                    "text": str((idx + 1) * 10),
                    "font_size": 11.0,
                    "is_bold": False,
                    "dir": (1.0, 0.0),
                }
            )
        cols = _split_column_fragments(one_col_frags, 595.0)
        assert len(cols) == 1


class TestV140ZeroImageCopyAndBisectChrome:
    """T010 (US2 / FR-005, FR-007, FR-015, SC-003)."""

    def test_zero_image_copy_flags_in_probe_extractors(self) -> None:
        from _pdf_probe import _extract_decoded_fragments, _extract_text_in_rect
        from _vn_encoding import TEXT_DICT_NO_IMAGES_FLAGS

        seen_flags: list[int | None] = []

        class _FakeRect:
            x0 = 0.0
            y0 = 0.0
            x1 = 595.0
            y1 = 842.0
            width = 595.0
            height = 842.0

        class _FakePage:
            rect = _FakeRect()

            def get_text(self, mode: str, flags: int | None = None, clip=None):
                assert mode == "dict"
                seen_flags.append(flags)
                return {
                    "blocks": [
                        {
                            "type": 0,
                            "lines": [
                                {
                                    "dir": (1.0, 0.0),
                                    "bbox": (72.0, 100.0, 320.0, 114.0),
                                    "spans": [
                                        {"text": "Chương", "font": "Arial", "size": 12.0, "flags": 16, "bbox": (72.0, 100.0, 120.0, 114.0)},
                                        {"text": "1", "font": "Arial", "size": 12.0, "flags": 16, "bbox": (126.0, 100.0, 134.0, 114.0)},
                                    ],
                                }
                            ],
                        }
                    ]
                }

        fp = _FakePage()
        frags = _extract_decoded_fragments(fp)
        rect_txt = _extract_text_in_rect(fp, pymupdf.Rect(70, 95, 330, 120))
        assert [f["text"] for f in frags] == ["Chương 1"]
        assert rect_txt == "Chương 1"
        assert seen_flags == [TEXT_DICT_NO_IMAGES_FLAGS, TEXT_DICT_NO_IMAGES_FLAGS]

    def test_detect_sliding_window_chrome_bisect_parity(self) -> None:
        from _pdf_probe import _STANDALONE_PAGE_NUM_RE, _chrome_key, _detect_sliding_window_chrome

        def _make_frag(txt: str, y0: float, y1: float) -> dict:
            return {"x0": 72.0, "y0": y0, "x1": 300.0, "y1": y1, "text": txt, "font_size": 10.0, "is_bold": False, "dir": (1.0, 0.0)}

        page_frags: dict[int, tuple[float, list[dict]]] = {}
        for pnum in range(1, 41):
            frags = []
            # Continuous header on pages 1..15 (10-page window)
            if 1 <= pnum <= 15:
                frags.append(_make_frag(f"Chương 1: Kiến trúc - {pnum}", 30.0, 42.0))
            # Alternating recto/verso header on pages 18..36 (14-page parity window)
            if 18 <= pnum <= 36:
                if pnum % 2 == 0:
                    frags.append(_make_frag("Tên Sách Chẵn", 30.0, 42.0))
                else:
                    frags.append(_make_frag("Tên Chương Lẻ", 30.0, 42.0))
            # Sparse non-chrome header on pages 1, 20, 39 (gap > 13)
            if pnum in (1, 20, 39):
                frags.append(_make_frag("Ghi chú đặc biệt", 60.0, 72.0))
            # Standalone footer page number
            frags.append(_make_frag(str(pnum), 780.0, 792.0))
            # Middle body text (never chrome)
            frags.append(_make_frag("Thân bài trang", 400.0, 414.0))
            page_frags[pnum] = (842.0, frags)

        # Reference O(N^2) implementation matching v1.3.0 semantics
        occ: dict[tuple[str, str], list[tuple[int, int]]] = {}
        ref_strip: set[tuple[int, int]] = set()
        ref_pats: set[str] = set()
        for pnum, (page_h, frags) in page_frags.items():
            for f_idx, frag in enumerate(frags):
                in_top = frag["y0"] <= page_h * 0.12
                in_bot = frag["y1"] >= page_h * 0.88
                if not (in_top or in_bot):
                    continue
                txt = frag["text"].strip()
                if _STANDALONE_PAGE_NUM_RE.match(txt):
                    ref_strip.add((pnum, f_idx))
                    ref_pats.add("#")
                    continue
                key = _chrome_key(txt)
                if key:
                    occ.setdefault(("top" if in_top else "bottom", key), []).append((pnum, f_idx))
        for (_band, key), occ_list in occ.items():
            if len(occ_list) < 3:
                continue
            pages_only = [p for p, _ in occ_list]
            for pnum, f_idx in occ_list:
                in_10 = sum(1 for p in pages_only if abs(p - pnum) <= 9)
                in_14_p = sum(1 for p in pages_only if abs(p - pnum) <= 13 and (p % 2 == pnum % 2))
                if in_10 >= 3 or in_14_p >= 3:
                    ref_strip.add((pnum, f_idx))
                    ref_pats.add(key)

        got_strip, got_pats = _detect_sliding_window_chrome(page_frags)
        assert got_strip == ref_strip
        assert got_pats == ref_pats
        assert len(got_strip) > 40


class TestV140OcrLayeredProbeGate:
    """T016 (US3 / FR-008, FR-009, FR-015, SC-004)."""

    def test_build_probe_manifest_ocr_layered_locks_one_shot_and_keeps_digital_eligible(
        self, pdf_valid_links_toc: Path, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text
        from _pdf_probe import build_probe_manifest

        # 1. Clean born-digital PDF with valid LINK_GOTO ToC stays eligible
        with pymupdf.open(str(pdf_valid_links_toc)) as d:
            m_clean = build_probe_manifest(
                d,
                source_pdf=pdf_valid_links_toc,
                source_sha256="a" * 64,
                encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            )
        assert m_clean["text_health"]["is_ocr_layered"] is False
        assert m_clean["ocr_verification_required"] is False
        assert m_clean["one_shot_eligible"] is True

        # 2. OCR-layered scanned PDF with valid LINK_GOTO ToC MUST lock one_shot_eligible=False
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 112), False)
        pix.set_rect(pix.irect, (248, 248, 248))
        img_png = pix.tobytes("png")

        ocr_pdf = tmp_path / "ocr_layered_with_links.pdf"
        doc = pymupdf.open()
        for _ in range(8):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=img_png, keep_proportion=False)
        p1 = doc[0]
        _insert_vn_text(p1, (220, 70), "MỤC LỤC", fontsize=16, bold=True)
        items = [
            ("Chương 1: Mở đầu", 2),
            ("Chương 2: Phương pháp", 4),
            ("Chương 3: Kết quả", 6),
            ("Chương 4: Kết luận", 8),
        ]
        y = 120
        for title, target in items:
            _insert_vn_text(p1, (72, y), f"{title} .................... {target}", fontsize=11)
            p1.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(70, y - 14, 520, y + 4), "page": target - 1})
            _insert_vn_text(doc[target - 1], (72, 120), f"{title} với nội dung văn bản OCR đầy đủ.", fontsize=14, bold=True)
            y += 28
        for idx in range(1, 8):
            _insert_vn_text(doc[idx], (72, 200), "Đoạn văn bản lớp chữ OCR ẩn có thể tìm kiếm.", fontsize=11)
        doc.set_metadata({"producer": "ABBYY FineReader 15"})
        doc.save(str(ocr_pdf))
        doc.close()

        with pymupdf.open(str(ocr_pdf)) as d:
            m_ocr = build_probe_manifest(
                d,
                source_pdf=ocr_pdf,
                source_sha256="b" * 64,
                encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            )
        assert m_ocr["recommended_tier"] == "link_goto"
        assert m_ocr["text_health"]["classification"] == "digital_clean"
        assert m_ocr["text_health"]["is_ocr_layered"] is True
        assert m_ocr["text_health"]["pdf_producer"] == "ABBYY FineReader 15"
        assert m_ocr["ocr_verification_required"] is True
        assert m_ocr["one_shot_eligible"] is False


class TestV140ExemptBackMatterGapsAndMonotonicOrdering:
    """T022 (US4 / FR-010, FR-011, FR-012, FR-015, SC-005, SC-006)."""

    def test_exempt_back_matter_3_table_gaps_stay_healthy_and_systemic_body_gaps_degrade(
        self, tmp_path: Path
    ) -> None:
        # 1. TC-04 mirror: 1,676p dictionary with 3 exempt back-matter tables (101 + 64 + 99 = 264p = 15.75%)
        tc04_pdf = tmp_path / "dict_1676p_3_exempt_tables.pdf"
        doc = pymupdf.open()
        for _ in range(1676):
            doc.new_page(width=595, height=842)
        toc: list[list] = [[1, "Vần A", 1], [2, "Cây thuốc 1", 1]]
        idx = 2
        for pg in range(3, 1412, 2):
            toc.append([2, f"Cây thuốc {idx}", pg])
            idx += 1
        toc.append([1, "Bảng tra tổng quát theo Hệ thống phân loại", 1412])
        toc.append([1, "Bảng tra cứu tên khoa học", 1513])
        toc.append([1, "Bảng tra cứu tên tiếng Việt", 1577])
        doc.set_toc(toc, collapse=1)
        doc.set_pagemode("UseOutlines")
        doc.save(str(tc04_pdf))
        doc.close()

        rep_tc04 = tmp_path / "inspect_tc04.json"
        p_tc04 = _run_cli("inspect-toc", "--pdf", str(tc04_pdf), "--out", str(rep_tc04))
        assert p_tc04.returncode == 0, p_tc04.stderr + p_tc04.stdout
        ar = json.loads(rep_tc04.read_text(encoding="utf-8"))["audit_report"]
        assert ar["status"] == "healthy"
        assert ar["quality_flags"] == []
        assert "localized_large_gap" in ar["ux_flags"]
        ac = ar["audit_counts"]
        assert ac["large_gap_count"] == 3
        assert ac["large_gap_span_total"] == 264
        assert ac["exempt_gap_count"] == 3
        assert ac["non_exempt_gap_count"] == 0
        assert ac["non_exempt_gap_span_total"] == 0
        assert len(ar["uncovered_gaps"]) == 3

        # 2. Systemic non-exempt: 700p with 3 body gaps of 52p each (156/700 = 22.3% >= 20%, < 25%) -> degraded!
        sys3_pdf = tmp_path / "body_700p_3_gaps_22pct.pdf"
        d3 = pymupdf.open()
        for _ in range(700):
            d3.new_page(width=595, height=842)
        toc3: list[list] = [[1, "Phần thân bài", 1]]
        cur = 1
        for i in range(60):
            toc3.append([2, f"Mục {i + 1}", cur])
            cur += 2
        # Gap 1: 119 -> 171 (52p)
        cur = 171
        for i in range(60):
            toc3.append([2, f"Chương B.{i + 1}", cur])
            cur += 2
        # Gap 2: 289 -> 341 (52p)
        cur = 341
        for i in range(60):
            toc3.append([2, f"Chương C.{i + 1}", cur])
            cur += 2
        # Gap 3: 459 -> 511 (52p)
        cur = 511
        for i in range(90):
            toc3.append([2, f"Chương D.{i + 1}", cur])
            cur += 2
        d3.set_toc(toc3, collapse=1)
        d3.set_pagemode("UseOutlines")
        d3.save(str(sys3_pdf))
        d3.close()

        rep_sys3 = tmp_path / "inspect_sys3.json"
        p_s3 = _run_cli("inspect-toc", "--pdf", str(sys3_pdf), "--out", str(rep_sys3))
        assert p_s3.returncode == 0
        ar3 = json.loads(rep_sys3.read_text(encoding="utf-8"))["audit_report"]
        assert ar3["status"] == "degraded"
        assert "large_uncovered_gap" in ar3["quality_flags"]
        assert ar3["audit_counts"]["exempt_gap_count"] == 0
        assert ar3["audit_counts"]["non_exempt_gap_count"] == 3
        assert ar3["audit_counts"]["non_exempt_gap_span_total"] == 156

        # 3. Boundary: 1,000p with 3 non-exempt body gaps of 55p each (165/1000 = 16.5% < 20%) -> healthy!
        ok3_pdf = tmp_path / "body_1000p_3_gaps_16pct.pdf"
        dok = pymupdf.open()
        for _ in range(1000):
            dok.new_page(width=595, height=842)
        toc_ok: list[list] = [[1, "Phần thân bài", 1]]
        cur = 1
        for grp in range(4):
            n_items = 80 if grp < 3 else 180
            for i in range(n_items):
                if cur <= 1000:
                    toc_ok.append([2, f"Chuyên đề {grp + 1}.{i + 1}", cur])
                    cur += 2
            if grp < 3:
                cur += 53  # jump of 55p from last entry (cur-2)
        dok.set_toc(toc_ok, collapse=1)
        dok.set_pagemode("UseOutlines")
        dok.save(str(ok3_pdf))
        dok.close()

        rep_ok3 = tmp_path / "inspect_ok3.json"
        p_ok3 = _run_cli("inspect-toc", "--pdf", str(ok3_pdf), "--out", str(rep_ok3))
        assert p_ok3.returncode == 0
        ar_ok = json.loads(rep_ok3.read_text(encoding="utf-8"))["audit_report"]
        assert ar_ok["status"] == "healthy"
        assert "localized_large_gap" in ar_ok["ux_flags"]
        assert ar_ok["audit_counts"]["non_exempt_gap_count"] == 3
        assert ar_ok["audit_counts"]["non_exempt_gap_span_total"] < 200

        # 4. Exempt regex covers all documented back-matter reference headings
        from _pdf_probe import _EXEMPT_LARGE_GAP_HEADING_RE

        for heading in (
            "Bảng tra tổng quát theo Hệ thống phân loại",
            "Bảng tra cứu tên khoa học",
            "Bảng tra cứu tên tiếng Việt",
            "Chỉ mục",
            "Index",
            "Tài liệu tham khảo",
            "References",
            "Bibliography",
            "Danh mục hình",
            "Danh mục bảng",
            "Danh mục từ viết tắt",
            "Danh mục ký hiệu",
            "List of Figures",
            "List of Tables",
            "Chuẩn bị phổ",
            "Phổ hồng ngoại",
            "II. Tài liệu tham khảo",
            "3. Bảng tra cứu",
        ):
            assert _EXEMPT_LARGE_GAP_HEADING_RE.match(heading), f"Should be exempt: {heading}"
        for body_heading in ("Chương 3: Dược liệu nhiệt đới", "Chuyên luận 120", "Phụ lục thưa 1"):
            assert not _EXEMPT_LARGE_GAP_HEADING_RE.match(body_heading), f"Must NOT be exempt: {body_heading}"

    def test_monotonic_van_a_to_l_returns_physical_page_vs_cross_jump_alphabetical(
        self, tmp_path: Path
    ) -> None:
        # 1. Monotonic Vần A..L (0 backward jumps) MUST return detected_ordering == "physical_page"
        mono_pdf = tmp_path / "dict_monotonic_van_a_l.pdf"
        dm = pymupdf.open()
        for _ in range(120):
            dm.new_page(width=595, height=842)
        toc_m: list[list] = []
        pg = 1
        for letter in ("A", "B", "C", "D", "E", "G", "H", "K", "L"):
            toc_m.append([1, f"Vần {letter}", pg])
            toc_m.append([2, f"Cây {letter}1", pg])
            toc_m.append([2, f"Cây {letter}2", pg + 3])
            pg += 10
        dm.set_toc(toc_m, collapse=1)
        dm.set_pagemode("UseOutlines")
        dm.save(str(mono_pdf))
        dm.close()

        rep_m = tmp_path / "inspect_mono_van.json"
        pm = _run_cli("inspect-toc", "--pdf", str(mono_pdf), "--out", str(rep_m))
        assert pm.returncode == 0
        env_m = json.loads(rep_m.read_text(encoding="utf-8"))
        assert env_m["audit_report"]["status"] == "healthy"
        assert env_m["audit_report"]["detected_ordering"] == "physical_page"
        assert env_m["outline_document"]["ordering"] == "physical_page"

        # 2. Cross-jump A-Z index (>= 1 backward jump) MUST keep detected_ordering == "alphabetical"
        az_pdf = tmp_path / "index_az_cross_jump.pdf"
        da = pymupdf.open()
        for _ in range(100):
            da.new_page(width=595, height=842)
        toc_a = [
            [1, "Vần A", 10],
            [2, "An tức hương", 10],
            [2, "A ngùy", 80],
            [1, "Vần B", 25],
            [2, "Bạc hà", 25],
            [2, "Bạch cập", 5],
            [1, "Vần C", 40],
            [2, "Cam thảo", 40],
            [2, "Cát căn", 15],
        ]
        da.set_toc(toc_a, collapse=1)
        da.set_pagemode("UseOutlines")
        da.save(str(az_pdf))
        da.close()

        rep_a = tmp_path / "inspect_az_jump.json"
        pa = _run_cli("inspect-toc", "--pdf", str(az_pdf), "--out", str(rep_a))
        assert pa.returncode == 0
        env_a = json.loads(rep_a.read_text(encoding="utf-8"))
        assert env_a["audit_report"]["status"] == "healthy"
        assert env_a["audit_report"]["detected_ordering"] == "alphabetical"
        assert env_a["outline_document"]["ordering"] == "alphabetical"


class TestV141Tilted2ColDotFolioAndWrapGuards:
    """T003 (US1 / QA-024 / FR-001, FR-002, FR-003, FR-010, FR-011, SC-001)."""

    def test_tilted_2col_toc_1to1_right_rail_pairing_and_tight_adjacent_rows(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text
        from _pdf_probe import _parse_column_toc_lines, extract_tier2_printed_toc

        # 1. End-to-end synthetic high-DPI 1576x2050 2-col ToC with 9-11pt vertical scan tilt,
        #    single-dot folios (.46, .450, .454), and standalone letter header 'Y' above '1‐ Ý dĩ'.
        pdf_path = tmp_path / "tilted_2col_high_dpi_toc.pdf"
        doc = pymupdf.open()
        for i in range(1, 21):
            pg = doc.new_page(width=1576, height=2050)
            _insert_vn_text(pg, (120, 200), f"Thân bài chuyên luận cây thuốc trang {i}", fontsize=26)

        toc_pg = doc.new_page(width=1576, height=2050)
        _insert_vn_text(toc_pg, (580, 120), "MỤC LỤC", fontsize=36, bold=True)

        # Left column (x0=100, folio rail x0=710), fontsize=22 -> row_tol ~= 6.16pt; tilt dy = +9..11pt!
        left_items = [
            ("14- Mạch môn đông", ".46", 9.5),
            ("15- Mạn kinh tử", "58", 10.5),
            ("51- Quyển bá xanh", ".450", -9.0),
            ("52- Quyển bá hai dạng", ".454", 10.0),
            ("53- Quế thanh", "462", 0.0),
        ]
        y = 260.0
        for title, folio, dy in left_items:
            _insert_vn_text(toc_pg, (100.0, y), title, fontsize=22)
            _insert_vn_text(toc_pg, (710.0, y + dy), folio, fontsize=22)
            y += 64.0

        # Right column (x0=900, folio rail x0=1430): standalone 'Y' letter header + tilted folios
        _insert_vn_text(toc_pg, (900.0, 260.0), "Y", fontsize=24, bold=True)
        right_items = [
            ("1- Ý dĩ", "1200", 10.0),
            ("2- Yến mạch", "1215", -9.5),
            ("3- Yến sào", "1230", 8.5),
            ("4- Yêu cầu kiểm nghiệm", "1248", 0.0),
        ]
        y = 324.0
        for title, folio, dy in right_items:
            _insert_vn_text(toc_pg, (900.0, y), title, fontsize=22)
            _insert_vn_text(toc_pg, (1430.0, y + dy), folio, fontsize=22)
            y += 64.0

        doc.save(str(pdf_path))
        doc.close()

        with pymupdf.open(str(pdf_path)) as d:
            t2 = extract_tier2_printed_toc(d)

        assert t2["location"] == "back"
        assert t2["candidate_pages"] == [21]
        expected_pairs = [
            ("14- Mạch môn đông", "46"),
            ("15- Mạn kinh tử", "58"),
            ("51- Quyển bá xanh", "450"),
            ("52- Quyển bá hai dạng", "454"),
            ("53- Quế thanh", "462"),
            ("1- Ý dĩ", "1200"),
            ("2- Yến mạch", "1215"),
            ("3- Yến sào", "1230"),
            ("4- Yêu cầu kiểm nghiệm", "1248"),
        ]
        actual_pairs = [(ln["text"], ln["trailing_page"]) for ln in t2["lines"]]
        assert actual_pairs == expected_pairs
        # Temporary geometry keys MUST be stripped from returned dicts
        expected_keys = {"page", "x0", "y0", "text", "trailing_page", "font_size", "is_bold"}
        for ln in t2["lines"]:
            assert set(ln.keys()) == expected_keys

        # 2. Direct unit check on tight adjacent rows (11pt font, 14pt spacing):
        #    - Already-paired row MUST NOT be overwritten
        #    - Greedy 1-to-1 min mid_y_delta pairs two adjacent tilted folios cleanly without collision
        #    - Distant orphan folio outside tilt_tol (> max(9.0, 0.55*11)=9.0) MUST NOT pair
        def _mk(text: str, x0: float, y0: float, x1: float, y1: float, sz: float = 11.0) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "text": text, "font_size": sz, "is_bold": False, "dir": (1.0, 0.0),
            }

        tight_frags = [
            # Row 0: already paired straight row at y=100..111 (sets rail_x1=520)
            _mk("1. Mục thẳng hàng A", 72.0, 100.0, 260.0, 111.0),
            _mk("10", 500.0, 100.0, 520.0, 111.0),
            # Row 1: unpaired title at y=116..127 with tilted folio "12" at y=122..133 (mid_y_delta=6.0 <= 9.0)
            _mk("2. Mục nghiêng nhẹ B", 72.0, 116.0, 265.0, 127.0),
            _mk("12", 500.0, 122.0, 520.0, 133.0),
            # Row 2: unpaired title at y=134..145 with tilted folio ".14" at y=140..151 (mid_y_delta=6.0 <= 9.0)
            _mk("3. Mục nghiêng nhẹ C", 72.0, 134.0, 265.0, 145.0),
            _mk(".14", 498.0, 140.0, 520.0, 151.0),
            # Row 3: unpaired title at y=200..211 with distant orphan folio "99" at y=225..236 (mid_y_delta=25.0 > 9.0)
            _mk("4. Mục không có số trang gần", 72.0, 200.0, 280.0, 211.0),
            _mk("99", 500.0, 225.0, 520.0, 236.0),
        ]
        parsed = _parse_column_toc_lines(tight_frags, page_num=1, page_height=842.0)
        by_text = {ln["text"]: ln["trailing_page"] for ln in parsed}
        assert by_text["1. Mục thẳng hàng A"] == "10"
        assert by_text["2. Mục nghiêng nhẹ B"] == "12"
        assert by_text["3. Mục nghiêng nhẹ C"] == "14"
        assert by_text["4. Mục không có số trang gần"] is None
        assert "99" not in by_text

        # 3. Column where EVERY folio is tilted onto its own row -> rail_x1 MUST still be detected
        #    from standalone right-half folio fragments (x0 >= col_min_x0 + 0.45 * col_span)
        all_tilted = [
            _mk("1. Cỏ tranh", 100.0, 100.0, 260.0, 122.0, sz=22.0),
            _mk("12", 710.0, 110.0, 745.0, 132.0, sz=22.0),
            _mk("2. Cỏ xước", 100.0, 164.0, 260.0, 186.0, sz=22.0),
            _mk(".28", 705.0, 174.0, 745.0, 196.0, sz=22.0),
            _mk("3. Cúc tần", 100.0, 228.0, 260.0, 250.0, sz=22.0),
            _mk("44", 710.0, 238.0, 745.0, 260.0, sz=22.0),
        ]
        res_all_tilted = _parse_column_toc_lines(all_tilted, page_num=1, page_height=2050.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_all_tilted] == [
            ("1. Cỏ tranh", "12"),
            ("2. Cỏ xước", "28"),
            ("3. Cúc tần", "44"),
        ]

    def test_single_dot_folio_normalization_1col_rail_guard_and_decimal_currency_initial_year_guards(
        self,
    ) -> None:
        from _pdf_probe import (
            _extract_folio_token,
            _parse_column_toc_lines,
            _split_column_fragments,
        )

        # _extract_folio_token unit checks
        assert _extract_folio_token("46") == "46"
        assert _extract_folio_token("iv") == "iv"
        assert _extract_folio_token(".46") is None
        assert _extract_folio_token(".46", allow_leading_dot=True) == "46"
        assert _extract_folio_token(",450", allow_leading_dot=True) == "450"
        assert _extract_folio_token("·454", allow_leading_dot=True) == "454"
        assert _extract_folio_token(".iv", allow_leading_dot=True) == "iv"
        assert _extract_folio_token("3.5", allow_leading_dot=True) is None

        def _mk(text: str, x0: float, y0: float, x1: float, sz: float = 11.0) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + sz,
                "text": text, "font_size": sz, "is_bold": False, "dir": (1.0, 0.0),
            }

        # 2-fragment & 1-fragment single-dot folios (right rail at x1=520)
        dot_frags = [
            _mk("52‐ Quyển bá hai dạng", 72.0, 100.0, 320.0),
            _mk(".454", 495.0, 100.0, 520.0),
            _mk("Nhóm 2", 72.0, 130.0, 150.0),
            _mk(".450", 495.0, 130.0, 520.0),
            _mk("14‐ Mạch môn .46", 72.0, 160.0, 520.0),
            _mk("Phần 2   .450", 72.0, 190.0, 520.0),
            _mk("Lời nói đầu   .iv", 72.0, 220.0, 520.0),
        ]
        res_dot = _parse_column_toc_lines(dot_frags, page_num=1, page_height=842.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_dot] == [
            ("52‐ Quyển bá hai dạng", "454"),
            ("Nhóm 2", "450"),
            ("14‐ Mạch môn", "46"),
            ("Phần 2", "450"),
            ("Lời nói đầu", "iv"),
        ]

        # Guards: decimal (3.5, Hệ số 3 .5), currency (USD .50, $ .50), percentage, initial (.L), year-range
        guard_frags = [
            _mk("Mục 3.5", 72.0, 100.0, 220.0),
            _mk("Hệ số 3 .5", 72.0, 140.0, 240.0),
            # 2-fragment off-rail close gap (< 20pt) bare-digit + ".5"
            _mk("Hệ số 3", 72.0, 180.0, 140.0),
            _mk(".5", 155.0, 180.0, 170.0),
            _mk("Chi phí USD .50", 72.0, 220.0, 240.0),
            _mk("Định mức $ .50", 72.0, 260.0, 240.0),
            _mk("Nguyễn Văn .L", 72.0, 300.0, 240.0),
            _mk("Kế hoạch 2025 - 2030", 72.0, 340.0, 280.0),
        ]
        res_guard = _parse_column_toc_lines(guard_frags, page_num=1, page_height=842.0)
        assert all(ln["trailing_page"] is None for ln in res_guard), f"Unexpected split: {res_guard}"
        guard_texts = [ln["text"] for ln in res_guard]
        assert any("Mục 3.5" in t for t in guard_texts)
        assert any("Hệ số 3 .5" in t for t in guard_texts)
        assert any("USD .50" in t for t in guard_texts)
        assert any("Nguyễn Văn .L" in t for t in guard_texts)
        assert any("2025 - 2030" in t for t in guard_texts)

        # 1-column ToC with single-dot right-aligned folio rail (.46, .120, .450...) MUST stay 1 column
        one_col_dot_frags = []
        for idx, tok in enumerate((".46", ".120", ".240", ".350", ".450", ".520")):
            y0 = 120.0 + idx * 24.0
            one_col_dot_frags.append(_mk(f"Chương {idx + 1}: Nội dung tổng quan", 60.0, y0, 230.0))
            one_col_dot_frags.append(_mk(tok, 505.0, y0, 535.0))
        cols = _split_column_fragments(one_col_dot_frags, 595.0)
        assert len(cols) == 1

    def test_pending_buf_wrap_stitching_guards_and_legitimate_wraps(self) -> None:
        from _pdf_probe import _parse_column_toc_lines

        def _mk(text: str, x0: float, y0: float, x1: float, sz: float = 11.0, bold: bool = False) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + sz,
                "text": text, "font_size": sz, "is_bold": bold, "dir": (1.0, 0.0),
            }

        frags = [
            # Standalone single-letter header 'Y' directly above '1‐ Ý dĩ'
            _mk("Y", 72.0, 100.0, 84.0, bold=True),
            _mk("1‐ Ý dĩ", 72.0, 118.0, 160.0),
            _mk("1200", 500.0, 118.0, 530.0),
            # Standalone 'Vần Y' directly above '2‐ Yến mạch'
            _mk("Vần Y", 72.0, 160.0, 115.0, bold=True),
            _mk("2‐ Yến mạch", 72.0, 178.0, 190.0),
            _mk("1215", 500.0, 178.0, 530.0),
            # Unattached bare orphan folio far from any title (must NOT glue onto next row)
            _mk("888", 72.0, 220.0, 100.0),
            _mk("3‐ Yến sào", 72.0, 236.0, 180.0),
            _mk("1230", 500.0, 236.0, 530.0),
            # Consecutive numbered items where item 51 lost its page number -> MUST NOT merge with 52
            _mk("51‐ Quyển bá xanh", 72.0, 280.0, 220.0),
            _mk("52‐ Quyển bá hai dạng", 72.0, 298.0, 250.0),
            _mk("454", 500.0, 298.0, 530.0),
            # Consecutive structural headers where Chương 1 lost its page -> MUST NOT merge with Chương 2
            _mk("Chương 1: Tổng quan", 72.0, 340.0, 220.0),
            _mk("Chương 2: Thiết kế", 72.0, 358.0, 220.0),
            _mk("15", 500.0, 358.0, 530.0),
            # Legitimate multi-line wrap of numbered item -> MUST stitch cleanly!
            _mk("12‐ Cây thuốc nam quý hiếm", 72.0, 410.0, 270.0),
            _mk("vùng núi cao phía Bắc", 84.0, 428.0, 250.0),
            _mk("145", 500.0, 428.0, 530.0),
            # Legitimate multi-line wrap with year-range line -> MUST stitch cleanly!
            _mk("Chiến lược phát triển giai đoạn", 72.0, 480.0, 270.0),
            _mk("2025 - 2030 ... 18", 84.0, 498.0, 320.0),
        ]
        stitched = _parse_column_toc_lines(frags, page_num=1, page_height=842.0)
        pairs = [(ln["text"], ln["trailing_page"]) for ln in stitched]

        assert ("Y", None) in pairs
        assert ("1‐ Ý dĩ", "1200") in pairs
        assert not any("Y 1‐" in t for t, _ in pairs)
        assert ("Vần Y", None) in pairs
        assert ("2‐ Yến mạch", "1215") in pairs
        assert not any("Vần Y 2‐" in t for t, _ in pairs)
        assert ("3‐ Yến sào", "1230") in pairs
        assert not any("888" in t for t, _ in pairs)
        assert ("51‐ Quyển bá xanh", None) in pairs
        assert ("52‐ Quyển bá hai dạng", "454") in pairs
        assert not any("51‐" in t and "52‐" in t for t, _ in pairs)
        assert ("Chương 1: Tổng quan", None) in pairs
        assert ("Chương 2: Thiết kế", "15") in pairs
        assert not any("Chương 1" in t and "Chương 2" in t for t, _ in pairs)
        assert ("12‐ Cây thuốc nam quý hiếm vùng núi cao phía Bắc", "145") in pairs
        assert ("Chiến lược phát triển giai đoạn 2025 - 2030", "18") in pairs

    def test_ocr_chunk_worker_preserved_regex_exports_compatibility(self) -> None:
        import ocr_chunk_worker
        from _pdf_probe import (
            _CURRENCY_PREFIX_END_RE,
            _DECIMAL_PREFIX_END_RE,
            _LEADER_PAGE_SPLIT_RE,
            _PAGE_TOKEN_RE,
            _PERCENT_OR_CURRENCY_TOK_RE,
            _SPACED_PAGE_SPLIT_RE,
            _TOC_HEADER_RE,
            _YEAR_RANGE_RE,
        )

        # Exported regex constants consumed by ocr_chunk_worker MUST preserve exact v1.4.0 semantics
        assert _PAGE_TOKEN_RE.match("454") is not None
        assert _PAGE_TOKEN_RE.match(".454") is None
        assert _LEADER_PAGE_SPLIT_RE.match("Mục 3.5") is None
        assert _LEADER_PAGE_SPLIT_RE.match("Mục A ..... 12") is not None
        assert _SPACED_PAGE_SPLIT_RE.match("Mục A   12") is not None
        assert _YEAR_RANGE_RE.search("2025 - 2030") is not None
        assert _CURRENCY_PREFIX_END_RE.search("Chi phí USD ") is not None
        assert _DECIMAL_PREFIX_END_RE.search("3.") is not None
        assert _PERCENT_OR_CURRENCY_TOK_RE.match("%") is not None
        assert _TOC_HEADER_RE.match("MỤC LỤC") is not None

        # ocr_chunk_worker caller compatibility
        title, pg, _raw = ocr_chunk_worker._split_toc_row_title_and_page(
            [
                {"text": "Chương 1: Tổng quan", "x0": 80.0, "x1": 360.0},
                {"text": "12", "x0": 620.0, "x1": 650.0},
            ]
        )
        assert (title, pg) == ("Chương 1: Tổng quan", "12")
        title_yr, pg_yr, _raw_yr = ocr_chunk_worker._split_toc_row_title_and_page(
            [{"text": "Kế hoạch 2020 - 2025", "x0": 80.0, "x1": 400.0}]
        )
        assert (title_yr, pg_yr) == ("Kế hoạch 2020 - 2025", None)

    def test_standalone_uppercase_roman_letter_headers_vs_right_rail_roman_folios(
        self, tmp_path: Path
    ) -> None:
        """T018 (FR-003): Standalone uppercase Roman-letter headers (C, D, I, L, M, V, X)
        not on the right rail MUST be preserved as standalone letter headers (never dropped as
        orphan folios, never polluting folio_x1s or orphan_folio_indices), while genuine
        right-rail Roman folios (lowercase and right-rail uppercase) still pair cleanly.
        """
        from _pdf_probe import _parse_column_toc_lines, extract_tier2_printed_toc
        from conftest import _insert_vn_text

        def _mk(text: str, x0: float, y0: float, x1: float, sz: float = 11.0, bold: bool = False) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + sz,
                "text": text, "font_size": sz, "is_bold": bold, "dir": (1.0, 0.0),
            }

        # 1. All 7 uppercase Roman-letter headers (left-aligned C/D/I/L/M and centered V/X)
        #    alongside an established right rail at x1=530.0
        frags_headers: list[dict] = []
        y = 80.0
        header_cases = [
            ("C", 72.0, 86.0, "1‐ Cam thảo", "12"),
            ("D", 72.0, 86.0, "1‐ Dành dành", "45"),
            ("I", 72.0, 82.0, "1‐ Ích mẫu", "90"),
            ("L", 72.0, 86.0, "1‐ Liên kiều", "130"),
            ("M", 72.0, 88.0, "1‐ Mạch môn", "180"),
            ("V", 290.0, 304.0, "1‐ Vông nem", "420"),
            ("X", 290.0, 304.0, "1‐ Xuyên khung", "510"),
        ]
        for letter, lx0, lx1, item_title, folio in header_cases:
            frags_headers.append(_mk(letter, lx0, y, lx1, bold=True))
            frags_headers.append(_mk(item_title, 72.0, y + 18.0, 220.0))
            frags_headers.append(_mk(folio, 505.0, y + 18.0, 530.0))
            y += 56.0

        res_headers = _parse_column_toc_lines(frags_headers, page_num=1, page_height=842.0)
        pairs_headers = [(ln["text"], ln["trailing_page"]) for ln in res_headers]
        for letter, _lx0, _lx1, item_title, folio in header_cases:
            assert (letter, None) in pairs_headers, f"Missing standalone letter header {letter!r}: {pairs_headers}"
            assert (item_title, folio) in pairs_headers
            assert not any(t.startswith(f"{letter} 1‐") for t, _ in pairs_headers)

        # 2. Centered M/V/X headers MUST NOT enter folio_x1s and hijack rail_x1 away from real right-rail folio
        frags_no_hijack = [
            _mk("M", 290.0, 100.0, 304.0, bold=True),
            _mk("V", 290.0, 160.0, 304.0, bold=True),
            _mk("X", 290.0, 220.0, 304.0, bold=True),
            _mk("1‐ Mạch môn đông", 72.0, 240.0, 240.0),
            _mk("12", 505.0, 246.0, 530.0),
        ]
        res_no_hijack = _parse_column_toc_lines(frags_no_hijack, page_num=1, page_height=842.0)
        pairs_no_hijack = [(ln["text"], ln["trailing_page"]) for ln in res_no_hijack]
        assert ("M", None) in pairs_no_hijack
        assert ("V", None) in pairs_no_hijack
        assert ("X", None) in pairs_no_hijack
        assert ("1‐ Mạch môn đông", "12") in pairs_no_hijack

        # 3. Centered uppercase Roman letter on its own row (delta 6.0 > row_tol 4.5, <= tilt_tol 9.0)
        #    when rail_x1 is None MUST NOT enter orphan_folio_indices
        frags_no_rail_letter = [
            _mk("1‐ Mục không có số trang", 72.0, 100.0, 180.0),
            _mk("M", 200.0, 106.0, 214.0, bold=True),
        ]
        res_no_rail = _parse_column_toc_lines(frags_no_rail_letter, page_num=1, page_height=842.0)
        pairs_no_rail = [(ln["text"], ln["trailing_page"]) for ln in res_no_rail]
        assert ("1‐ Mục không có số trang", None) in pairs_no_rail
        assert ("M", None) in pairs_no_rail

        # 4. Real right-rail Roman folios (lowercase i/v/x/iv/ix AND right-rail uppercase I/V/X on rail_x1)
        #    MUST still pair cleanly in TiltedFolioPairCandidate, and unattached right-rail orphan I is dropped.
        frags_roman_rail = [
            # Straight rows establish rail_x1 = 520.0
            _mk("Lời giới thiệu", 72.0, 100.0, 220.0),
            _mk("II", 506.0, 100.0, 520.0),
            _mk("Lời nói đầu", 72.0, 130.0, 220.0),
            _mk("IV", 506.0, 130.0, 520.0),
            # Tilted right-rail uppercase Roman folios V and X strictly aligned with rail_x1=520.0
            _mk("Danh mục chữ viết tắt", 72.0, 160.0, 240.0),
            _mk("V", 510.0, 166.0, 520.0),
            _mk("Lời cảm ơn", 72.0, 190.0, 210.0),
            _mk("X", 510.0, 196.0, 520.0),
            # Tilted right-rail lowercase Roman folios v and ix
            _mk("Tóm tắt", 72.0, 220.0, 200.0),
            _mk("v", 511.0, 226.0, 520.0),
            _mk("Mở đầu", 72.0, 250.0, 200.0),
            _mk("ix", 508.0, 256.0, 520.0),
            # Unattached right-rail orphan uppercase Roman folio far from any title -> dropped
            _mk("I", 513.0, 340.0, 520.0),
        ]
        res_roman_rail = _parse_column_toc_lines(frags_roman_rail, page_num=1, page_height=842.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_roman_rail] == [
            ("Lời giới thiệu", "II"),
            ("Lời nói đầu", "IV"),
            ("Danh mục chữ viết tắt", "V"),
            ("Lời cảm ơn", "X"),
            ("Tóm tắt", "v"),
            ("Mở đầu", "ix"),
        ]

        # 5. All-tilted lowercase Roman column (i, v, x, iv) still establishes rail_x1 and pairs cleanly
        frags_lower_roman = [
            _mk("Lời tựa", 72.0, 100.0, 200.0),
            _mk("i", 512.0, 106.0, 520.0),
            _mk("Mở đầu", 72.0, 134.0, 200.0),
            _mk("iv", 508.0, 140.0, 520.0),
            _mk("Dẫn nhập", 72.0, 168.0, 200.0),
            _mk("v", 511.0, 174.0, 520.0),
            _mk("Tổng quan", 72.0, 202.0, 200.0),
            _mk("x", 511.0, 208.0, 520.0),
        ]
        res_lower_roman = _parse_column_toc_lines(frags_lower_roman, page_num=1, page_height=842.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_lower_roman] == [
            ("Lời tựa", "i"),
            ("Mở đầu", "iv"),
            ("Dẫn nhập", "v"),
            ("Tổng quan", "x"),
        ]

        # 6. Synthetic PDF end-to-end check with standalone M and V headers above tilted entries
        pdf_path = tmp_path / "roman_letter_headers_toc.pdf"
        doc = pymupdf.open()
        for i in range(1, 6):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 120), f"Nội dung trang {i}", fontsize=11)
        toc_pg = doc[0]
        _insert_vn_text(toc_pg, (230, 60), "MỤC LỤC", fontsize=16, bold=True)
        _insert_vn_text(toc_pg, (72, 110), "M", fontsize=13, bold=True)
        _insert_vn_text(toc_pg, (72, 130), "1- Mạch môn", fontsize=11)
        _insert_vn_text(toc_pg, (505, 136), "2", fontsize=11)
        _insert_vn_text(toc_pg, (280, 170), "V", fontsize=13, bold=True)
        _insert_vn_text(toc_pg, (72, 190), "1- Vông nem", fontsize=11)
        _insert_vn_text(toc_pg, (505, 196), "4", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        with pymupdf.open(str(pdf_path)) as d:
            t2 = extract_tier2_printed_toc(d)
        assert [(ln["text"], ln["trailing_page"]) for ln in t2["lines"]] == [
            ("1- Mạch môn", "2"),
            ("1- Vông nem", "4"),
        ]

    def test_orphan_folio_right_half_fallback_only_when_rail_x1_is_none(self) -> None:
        """T019 (FR-002): Right-half x0 >= col_min_x0 + 0.55 * col_span fallback MUST trigger
        strictly when rail_x1 is None; off-rail right-half numbers MUST NOT pair when rail_x1 is known.
        """
        from _pdf_probe import _parse_column_toc_lines

        def _mk(text: str, x0: float, y0: float, x1: float, sz: float = 11.0) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + sz,
                "text": text, "font_size": sz, "is_bold": False, "dir": (1.0, 0.0),
            }

        # 1. rail_x1 IS known (established at x1=520.0 by rows 1 & 2):
        #    An off-rail number at x0=360, x1=385 sits in the right half (>= 72 + 0.55*448 = 318.4)
        #    and within tilt_tol (mid_y_delta=6.0 <= 9.0), BUT is 135pt away from rail_x1=520.0 -> MUST NOT pair!
        frags_known_rail = [
            _mk("1. Chương mở đầu", 72.0, 100.0, 240.0),
            _mk("10", 500.0, 100.0, 520.0),
            _mk("2. Phân tích số liệu", 72.0, 130.0, 240.0),
            _mk("20", 500.0, 130.0, 520.0),
            _mk("3. Mục thiếu số trang trên trục", 72.0, 160.0, 240.0),
            _mk("77", 360.0, 166.0, 385.0),
            # Meanwhile a genuine tilted folio ON rail_x1=520.0 MUST still pair cleanly
            _mk("4. Mục nghiêng đúng trục", 72.0, 200.0, 240.0),
            _mk("35", 500.0, 206.0, 520.0),
        ]
        res_known = _parse_column_toc_lines(frags_known_rail, page_num=1, page_height=842.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_known] == [
            ("1. Chương mở đầu", "10"),
            ("2. Phân tích số liệu", "20"),
            ("3. Mục thiếu số trang trên trục", None),
            ("4. Mục nghiêng đúng trục", "35"),
        ]

        # 2. rail_x1 IS None (only 1 folio fragment in the column -> len(folio_x1s) < 2):
        #    Right-half tilted folio at x0=495 (>= 72 + 0.55*448 = 318.4) MUST still pair via fallback!
        frags_no_rail = [
            _mk("1. Mục duy nhất bị nghiêng", 72.0, 100.0, 240.0),
            _mk("42", 495.0, 106.0, 520.0),
        ]
        res_no_rail = _parse_column_toc_lines(frags_no_rail, page_num=1, page_height=842.0)
        assert [(ln["text"], ln["trailing_page"]) for ln in res_no_rail] == [
            ("1. Mục duy nhất bị nghiêng", "42"),
        ]

        # 3. rail_x1 IS None and orphan number is in the LEFT half (< col_min_x0 + 0.55 * col_span):
        #    MUST NOT pair with the title!
        frags_no_rail_left = [
            _mk("1. Mục có số ở nửa trái", 72.0, 100.0, 200.0),
            _mk("88", 220.0, 106.0, 240.0),
            _mk("Dòng rộng xác lập độ rộng cột mục lục", 72.0, 180.0, 520.0),
        ]
        res_left = _parse_column_toc_lines(frags_no_rail_left, page_num=1, page_height=842.0)
        by_text_left = {ln["text"]: ln["trailing_page"] for ln in res_left}
        assert by_text_left["1. Mục có số ở nửa trái"] is None

    def test_year_range_anchored_in_is_new_numbered_or_structural_item(self) -> None:
        """T020 (FR-003): _is_new_numbered_or_structural_item MUST anchor _YEAR_RANGE_RE with
        .match(s) so numbered/structural items ending in a year range properly flush pending_buf,
        while pure year-range wrap lines still stitch onto the preceding wrapped title.
        """
        from _pdf_probe import _is_new_numbered_or_structural_item, _parse_column_toc_lines

        # Direct unit checks
        assert _is_new_numbered_or_structural_item("2025 - 2030") is False
        assert _is_new_numbered_or_structural_item("1995–2005") is False
        assert _is_new_numbered_or_structural_item("2020 — 2025") is False
        assert _is_new_numbered_or_structural_item("Chương 2: Chiến lược 2025 - 2030") is True
        assert _is_new_numbered_or_structural_item("52‐ Kế hoạch 2025 - 2030") is True
        assert _is_new_numbered_or_structural_item("2. Định hướng phát triển 2020–2025") is True
        assert _is_new_numbered_or_structural_item("Phần 2: Tầm nhìn 2025 - 2035") is True
        assert _is_new_numbered_or_structural_item("Chapter 3: Roadmap 2025 - 2030") is True

        def _mk(text: str, x0: float, y0: float, x1: float, sz: float = 11.0) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y0 + sz,
                "text": text, "font_size": sz, "is_bold": False, "dir": (1.0, 0.0),
            }

        frags = [
            # Unpaired Chương 1 followed closely by Chương 2 ending in year range -> MUST NOT merge!
            _mk("Chương 1: Tổng quan", 72.0, 100.0, 220.0),
            _mk("Chương 2: Chiến lược 2025 - 2030", 72.0, 118.0, 290.0),
            _mk("24", 505.0, 118.0, 530.0),
            # Unpaired numbered item 51 followed closely by 52 ending in year range -> MUST NOT merge!
            _mk("51‐ Báo cáo tổng kết", 72.0, 160.0, 220.0),
            _mk("52‐ Kế hoạch 2025 - 2030", 72.0, 178.0, 260.0),
            _mk("454", 500.0, 178.0, 530.0),
            # Two consecutive unpaired structural items where second ends in year range -> MUST NOT merge!
            _mk("Chương 3: Đánh giá", 72.0, 220.0, 220.0),
            _mk("Chương 4: Giai đoạn 2025 - 2030", 72.0, 238.0, 290.0),
            # Legitimate pure year-range wrap continuation -> MUST stitch cleanly!
            _mk("Chiến lược phát triển giai đoạn", 72.0, 300.0, 270.0),
            _mk("2025 - 2030", 84.0, 318.0, 180.0),
            _mk("18", 505.0, 318.0, 530.0),
        ]
        stitched = _parse_column_toc_lines(frags, page_num=1, page_height=842.0)
        pairs = [(ln["text"], ln["trailing_page"]) for ln in stitched]
        assert ("Chương 1: Tổng quan", None) in pairs
        assert ("Chương 2: Chiến lược 2025 - 2030", "24") in pairs
        assert not any("Chương 1" in t and "Chương 2" in t for t, _ in pairs)
        assert ("51‐ Báo cáo tổng kết", None) in pairs
        assert ("52‐ Kế hoạch 2025 - 2030", "454") in pairs
        assert not any("51‐" in t and "52‐" in t for t, _ in pairs)
        assert ("Chương 3: Đánh giá", None) in pairs
        assert ("Chương 4: Giai đoạn 2025 - 2030", None) in pairs
        assert not any("Chương 3" in t and "Chương 4" in t for t, _ in pairs)
        assert ("Chiến lược phát triển giai đoạn 2025 - 2030", "18") in pairs



