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
    @pytest.mark.parametrize("bad_pages", ["", "   ", "abc", "1-foo", "10-5", "0-3", "-2", "999-1000"])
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
