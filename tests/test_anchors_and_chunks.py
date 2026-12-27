"""Integration tests for Tier 3 body headings, sliding-window chrome stripping,
60p+3p chunking, piecewise/2-up/reset calibration, and stitch-chunks (T018).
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


class TestTier3BodyHeadingsAndChromeFilter:
    def test_strips_per_chapter_headers_watermarks_and_captions(
        self, pdf_body_headings_with_chrome: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_body.json"
        proc = _run_cli("probe", "--pdf", str(pdf_body_headings_with_chrome), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert manifest["recommended_tier"] == "body_headings"
        assert manifest["one_shot_eligible"] is False  # Never 1-shot on Tier 3!

        t3 = manifest["body_headings_tier3"]
        assert t3 is not None
        assert t3["page_range"] == [1, 16]
        assert abs(t3["modal_body_size"] - 11.0) <= 0.5
        assert t3["stripped_chrome_count"] >= 10
        assert t3["truncated"] is False
        assert t3["omitted_candidates"] == 0

        cand_texts = [c["text"] for c in t3["candidates"]]
        # Real headings MUST be captured
        assert any("Chương 1: Kiến trúc Tổng thể" == t for t in cand_texts)
        assert any("1.1 Thành phần lõi" == t for t in cand_texts)
        assert any("1.2 Giao thức dữ liệu" == t for t in cand_texts)
        assert any("Chương 2: Hiệu năng Hệ thống" == t for t in cand_texts)
        assert any("2.1 Đo lường độ trễ" == t for t in cand_texts)
        assert any("2.2 Tối ưu bộ nhớ" == t for t in cand_texts)

        # Running headers, footers, rotated watermarks, and Hình/Bảng captions MUST be filtered out
        assert not any("BẢN NHÁP" in t for t in cand_texts)
        assert not any(t.startswith("Hình 1.1") for t in cand_texts)
        assert not any(t.startswith("Bảng 2.1") for t in cand_texts)
        assert not any("Báo cáo kỹ thuật nội bộ" in t for t in cand_texts)
        # Running header variants ("Chương 1: Kiến trúc Tổng thể - 2", etc.) must NOT leak
        assert not any("Tổng thể - " in t or "Hệ thống - " in t for t in cand_texts)

        # Style clusters must distinguish 18pt bold vs 14pt bold
        sizes = {cl["font_size"] for cl in t3["style_clusters"]}
        assert any(abs(s - 18.0) <= 0.5 for s in sizes)
        assert any(abs(s - 14.0) <= 0.5 for s in sizes)

    def test_stratified_truncation_flags_explicitly(
        self, pdf_body_headings_with_chrome: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_trunc.json"
        proc = _run_cli(
            "probe",
            "--pdf",
            str(pdf_body_headings_with_chrome),
            "--out",
            str(out_json),
            "--max-candidates",
            "3",
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        t3 = manifest["body_headings_tier3"]
        assert t3["truncated"] is True
        assert t3["omitted_candidates"] >= 3
        assert len(t3["candidates"]) == 3
        assert isinstance(t3["omitted_by_cluster"], dict)
        assert sum(t3["omitted_by_cluster"].values()) == t3["omitted_candidates"]

    def test_unstructured_plain_pdf_classified_honestly(
        self, pdf_unstructured: Path, tmp_path: Path
    ) -> None:
        out_json = tmp_path / "probe_plain.json"
        proc = _run_cli("probe", "--pdf", str(pdf_unstructured), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        assert manifest["recommended_tier"] == "unstructured"
        assert manifest["one_shot_eligible"] is False

    def test_t044_unbolded_small_delta_prose_guarded_without_reset(
        self, tmp_path: Path
    ) -> None:
        """T044: Unbolded prose sentences at +1.0pt delta with pattern=None must NOT leak as headings,
        even within a single span without page resets, while real bold/patterned/large headings remain."""
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "unbolded_small_delta_prose.pdf"
        doc = pymupdf.open()
        for page_num in range(1, 7):
            pg = doc.new_page(width=595, height=842)
            if page_num == 1:
                _insert_vn_text(pg, (72, 110), "Chương 1: Khảo sát thực địa", fontsize=16, bold=True)
            elif page_num == 4:
                # Large unbolded heading (+4pt) without numbering pattern -> still valid heading
                _insert_vn_text(pg, (72, 110), "Phân tích kết quả tổng hợp", fontsize=15, bold=False)
            # Dominant 11pt body prose
            for row in range(6):
                _insert_vn_text(
                    pg,
                    (72, 170 + row * 22),
                    f"Nội dung văn bản chuẩn cỡ 11pt trên trang {page_num} dòng {row + 1} mô tả dữ liệu.",
                    fontsize=11,
                    bold=False,
                )
            # Slightly larger unbolded 12pt (+1.0pt) plain prose sentence (pattern=None) -> MUST NOT leak!
            _insert_vn_text(
                pg,
                (72, 340),
                f"Đoạn văn trích dẫn thường cỡ 12pt trên trang {page_num} giải thích chi tiết ngữ cảnh.",
                fontsize=12,
                bold=False,
            )
        doc.save(str(pdf_path))
        doc.close()

        out_json = tmp_path / "probe_guard.json"
        proc = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        manifest = json.loads(out_json.read_text(encoding="utf-8"))
        cands = [c["text"] for c in manifest["body_headings_tier3"]["candidates"]]
        assert "Chương 1: Khảo sát thực địa" in cands
        assert "Phân tích kết quả tổng hợp" in cands
        assert not any("Đoạn văn trích dẫn thường" in t for t in cands)
        assert len(cands) == 2


class TestChunkingAndStitching:
    def test_long_concatenated_pdf_chunk_plan_probe_stitch_and_single_apply(
        self, pdf_concatenated_long: Path, tmp_path: Path
    ) -> None:
        # 1. Full probe detects >80p TOC-less doc -> emits 60p+3p chunk_plan
        full_probe = tmp_path / "probe_full.json"
        p_full = _run_cli("probe", "--pdf", str(pdf_concatenated_long), "--out", str(full_probe))
        assert p_full.returncode == 0, p_full.stderr + p_full.stdout
        manifest = json.loads(full_probe.read_text(encoding="utf-8"))
        assert manifest["page_count"] == 100
        assert manifest["one_shot_eligible"] is False
        plan = manifest["chunk_plan"]
        assert isinstance(plan, list) and len(plan) == 2
        assert plan[0]["start_page"] == 1 and plan[0]["end_page"] == 60
        assert plan[1]["start_page"] == 58 and plan[1]["end_page"] == 100

        # 2. Probe each chunk with --pages (also test an artificial overlap heading at p.59)
        chunk0_path = tmp_path / "chunk_0.json"
        chunk1_path = tmp_path / "chunk_1.json"
        p0 = _run_cli("probe", "--pdf", str(pdf_concatenated_long), "--pages", "1-60", "--out", str(chunk0_path))
        p1 = _run_cli("probe", "--pdf", str(pdf_concatenated_long), "--pages", "58-100", "--out", str(chunk1_path))
        assert p0.returncode == 0, p0.stderr + p0.stdout
        assert p1.returncode == 0, p1.stderr + p1.stdout

        c0 = json.loads(chunk0_path.read_text(encoding="utf-8"))
        c1 = json.loads(chunk1_path.read_text(encoding="utf-8"))
        # Chunk 0 covers pages 1..60, so printed page reset at physical page 51 must be detected
        assert 51 in c0["recognition_chunk"]["detected_page_resets"]
        assert c1["recognition_chunk"]["overlap_start"] >= 58
        # T044: Zero body-prose leakage ("Thân bài") across font-size shift in Chunk 0 & Chunk 1
        assert not any("Thân bài" in cand["title"] for cand in c0["recognition_chunk"]["candidates"])
        assert not any("Thân bài" in cand["title"] for cand in c1["recognition_chunk"]["candidates"])

        # 3. Stitch chunks into one unified BookmarkOutlineDocument
        stitched_path = tmp_path / "stitched_outline.json"
        p_st = _run_cli(
            "stitch-chunks",
            "--chunks",
            str(chunk0_path),
            str(chunk1_path),
            "--source-pdf",
            str(pdf_concatenated_long),
            "--out",
            str(stitched_path),
        )
        assert p_st.returncode == 0, p_st.stderr + p_st.stdout
        stdout_st = json.loads(p_st.stdout)
        assert stdout_st["status"] == "OK"
        assert stdout_st["total_chunks"] == 2
        assert 51 in stdout_st["document_boundaries"]

        outline_doc = json.loads(stitched_path.read_text(encoding="utf-8"))
        assert outline_doc["schema_version"] == "1.0"
        assert outline_doc["chunked"] is True
        assert outline_doc["chunks_processed"] == [[1, 60], [58, 100]]
        assert outline_doc["one_shot_eligible"] is False

        entries = outline_doc["entries"]
        # T044: Exact expected 7 headings (4 in Part 1 + 3 in Part 2) and zero body-prose leakage
        assert not any("Thân bài" in e["title"] for e in entries)
        assert len(entries) == 7
        by_title = {e["title"]: e for e in entries}
        assert set(by_title.keys()) == {
            "HỒ SƠ 1: BÁO CÁO QUY HOẠCH",
            "1.1 Hiện trạng hạ tầng",
            "1.2 Giải pháp kỹ thuật",
            "1.3 Dự toán kinh phí",
            "HỒ SƠ 2: PHỤ LỤC PHÁP LÝ",
            "2.1 Căn cứ pháp lý",
            "2.2 Điều khoản thi hành",
        }
        assert by_title["HỒ SƠ 1: BÁO CÁO QUY HOẠCH"]["level"] == 1
        assert by_title["HỒ SƠ 2: PHỤ LỤC PHÁP LÝ"]["level"] == 1
        assert by_title["HỒ SƠ 2: PHỤ LỤC PHÁP LÝ"]["page"] == 51
        assert by_title["1.1 Hiện trạng hạ tầng"]["level"] == 2
        assert by_title["2.1 Căn cứ pháp lý"]["level"] == 2
        assert by_title["2.1 Căn cứ pháp lý"]["page"] == 62
        # Ensure zero duplicates
        keys = [(e["title"], e["page"]) for e in entries]
        assert len(keys) == len(set(keys))

        # 4. Single atomic apply on intact 100p source PDF preserves internal cross-doc link (p.5 -> p.90)!
        p_app = _run_cli("apply", "--pdf", str(pdf_concatenated_long), "--outline", str(stitched_path))
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout
        receipt = json.loads(p_app.stdout)
        assert receipt["status"] == "PASS"
        assert receipt["actual_bookmark_count"] == 7
        assert receipt["page_count_before"] == 100
        assert receipt["page_count_after"] == 100

        with pymupdf.open(receipt["output_pdf"]) as out_doc:
            p5_links = [lk for lk in out_doc[4].get_links() if lk.get("kind") == pymupdf.LINK_GOTO]
            assert any(lk["page"] == 89 for lk in p5_links)

    def test_overlap_deduplication_explicit_chunks(
        self, pdf_concatenated_long: Path, tmp_path: Path
    ) -> None:
        # Synthetic two RecognitionChunk JSONs with duplicate entry on overlap page 59
        c0 = {
            "chunk_index": 0,
            "start_page": 1,
            "end_page": 60,
            "overlap_start": 0,
            "source_mode": "digital_headings",
            "local_modal_font_size": 11.0,
            "stripped_header_patterns": [],
            "detected_page_resets": [],
            "candidates": [
                {"page": 1, "y0": 100.0, "title": "Chương 1: Mở đầu", "size_ratio": 1.6, "is_bold": True, "pattern_family": "chuong", "confidence": 0.95},
                {"page": 59, "y0": 110.0, "title": "2.1 Ranh giới gối biên", "size_ratio": 1.27, "is_bold": True, "pattern_family": "num_2", "confidence": 0.9},
            ],
        }
        c1 = {
            "chunk_index": 1,
            "start_page": 58,
            "end_page": 100,
            "overlap_start": 58,
            "source_mode": "digital_headings",
            "local_modal_font_size": 12.0,
            "stripped_header_patterns": [],
            "detected_page_resets": [],
            "candidates": [
                {"page": 59, "y0": 110.0, "title": "2.1 Ranh giới gối biên", "size_ratio": 1.25, "is_bold": True, "pattern_family": "num_2", "confidence": 0.9},
                {"page": 80, "y0": 100.0, "title": "Chương 3: Kết thúc", "size_ratio": 1.65, "is_bold": True, "pattern_family": "chuong", "confidence": 0.95},
            ],
        }
        f0 = tmp_path / "c0.json"
        f1 = tmp_path / "c1.json"
        out_st = tmp_path / "out_st.json"
        f0.write_text(json.dumps(c0, ensure_ascii=False), encoding="utf-8")
        f1.write_text(json.dumps(c1, ensure_ascii=False), encoding="utf-8")

        proc = _run_cli(
            "stitch-chunks",
            "--chunks",
            str(f0),
            str(f1),
            "--source-pdf",
            str(pdf_concatenated_long),
            "--out",
            str(out_st),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        res = json.loads(proc.stdout)
        assert res["overlap_dedup_count"] == 1
        doc_out = json.loads(out_st.read_text(encoding="utf-8"))
        assert len(doc_out["entries"]) == 3

    def test_t045_short_concatenated_reset_pdf_emits_boundary_chunk_plan_and_stitches(
        self, tmp_path: Path
    ) -> None:
        """T045: <= 80-page TOC-less concatenated PDF resetting printed page numbers to 1
        MUST emit a boundary-aware overlapping chunk_plan, probe chunks cleanly, stitch, and apply."""
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "concatenated_short_40p.pdf"
        doc = pymupdf.open()

        # Part 1: physical pages 1..20 (printed 1..20, body 11pt, L1=18pt bold, L2=14pt bold)
        p1_headings = {
            1: ("HỒ SƠ A: TỔNG QUAN DỰ ÁN", 18),
            8: ("1.1 Mục tiêu đầu tư", 14),
            15: ("1.2 Phạm vi thực hiện", 14),
        }
        for num in range(1, 21):
            pg = doc.new_page(width=595, height=842)
            if num in p1_headings:
                title, fsize = p1_headings[num]
                _insert_vn_text(pg, (72, 130), title, fontsize=fsize, bold=True)
            for row in range(6):
                _insert_vn_text(
                    pg,
                    (72, 190 + row * 22),
                    f"Thân bài Hồ sơ A trang {num} dòng {row + 1} trình bày thông số kỹ thuật.",
                    fontsize=11,
                )
            _insert_vn_text(pg, (290, 805), str(num), fontsize=10)

        # Part 2: physical pages 21..40 (printed RESETS to 1..20, body 12pt, L1=20pt bold, L2=15pt bold)
        p2_headings = {
            1: ("HỒ SƠ B: HỒ SƠ PHÁP LÝ", 20),
            7: ("2.1 Quyết định phê duyệt", 15),
            14: ("2.2 Biên bản nghiệm thu", 15),
        }
        for local_num in range(1, 21):
            pg = doc.new_page(width=595, height=842)
            if local_num in p2_headings:
                title, fsize = p2_headings[local_num]
                _insert_vn_text(pg, (72, 130), title, fontsize=fsize, bold=True)
            for row in range(6):
                _insert_vn_text(
                    pg,
                    (72, 190 + row * 24),
                    f"Thân bài Hồ sơ B trang in {local_num} dòng {row + 1} mô tả căn cứ pháp lý.",
                    fontsize=12,
                )
            _insert_vn_text(pg, (290, 805), str(local_num), fontsize=10)

        # Cross-document internal link (p.3 -> p.35) to verify intact single-pass apply
        doc[2].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 350, 220, 370), "page": 34})
        doc.save(str(pdf_path))
        doc.close()

        # 1. Full probe on 40p (<= 80p) concatenated reset PDF MUST emit boundary-aware chunk_plan
        full_probe = tmp_path / "probe_short_concat.json"
        p_full = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(full_probe))
        assert p_full.returncode == 0, p_full.stderr + p_full.stdout
        stdout_probe = json.loads(p_full.stdout)
        manifest = json.loads(full_probe.read_text(encoding="utf-8"))

        assert manifest["page_count"] == 40
        assert manifest["one_shot_eligible"] is False
        plan = manifest["chunk_plan"]
        assert isinstance(plan, list) and len(plan) == 2
        assert stdout_probe["chunk_plan_count"] == 2
        assert plan[0]["chunk_index"] == 0
        assert plan[0]["start_page"] == 1 and plan[0]["end_page"] == 20 and plan[0]["overlap_start"] == 0
        assert plan[1]["chunk_index"] == 1
        assert plan[1]["start_page"] == 18 and plan[1]["end_page"] == 40 and plan[1]["overlap_start"] == 18

        # 2. Probe each window from chunk_plan
        chunk_paths: list[str] = []
        for win in plan:
            c_path = tmp_path / f"short_chunk_{win['chunk_index']}.json"
            p_win = _run_cli(
                "probe",
                "--pdf",
                str(pdf_path),
                "--pages",
                f"{win['start_page']}-{win['end_page']}",
                "--out",
                str(c_path),
            )
            assert p_win.returncode == 0, p_win.stderr + p_win.stdout
            c_data = json.loads(c_path.read_text(encoding="utf-8"))
            assert not any("Thân bài" in c["title"] for c in c_data["recognition_chunk"]["candidates"])
            chunk_paths.append(str(c_path))

        # Chunk 1 (18-40) overlaps across reset boundary and detects page 21 reset
        c1_data = json.loads(Path(chunk_paths[1]).read_text(encoding="utf-8"))
        assert 21 in c1_data["recognition_chunk"]["detected_page_resets"]

        # 3. Stitch chunks -> 6 clean headings, zero prose leakage, boundary 21 promoted to Level 1
        stitched_path = tmp_path / "short_stitched.json"
        p_st = _run_cli(
            "stitch-chunks",
            "--chunks",
            *chunk_paths,
            "--source-pdf",
            str(pdf_path),
            "--out",
            str(stitched_path),
        )
        assert p_st.returncode == 0, p_st.stderr + p_st.stdout
        st_stdout = json.loads(p_st.stdout)
        assert 21 in st_stdout["document_boundaries"]

        outline_doc = json.loads(stitched_path.read_text(encoding="utf-8"))
        assert outline_doc["chunked"] is True
        assert outline_doc["one_shot_eligible"] is False
        entries = outline_doc["entries"]
        assert not any("Thân bài" in e["title"] for e in entries)
        assert len(entries) == 6
        by_title = {e["title"]: e for e in entries}
        assert by_title["HỒ SƠ A: TỔNG QUAN DỰ ÁN"]["level"] == 1
        assert by_title["HỒ SƠ A: TỔNG QUAN DỰ ÁN"]["page"] == 1
        assert by_title["HỒ SƠ B: HỒ SƠ PHÁP LÝ"]["level"] == 1
        assert by_title["HỒ SƠ B: HỒ SƠ PHÁP LÝ"]["page"] == 21
        assert by_title["1.1 Mục tiêu đầu tư"]["level"] == 2
        assert by_title["2.1 Quyết định phê duyệt"]["level"] == 2
        assert by_title["2.1 Quyết định phê duyệt"]["page"] == 27

        # 4. Single atomic apply preserves cross-doc link
        p_app = _run_cli("apply", "--pdf", str(pdf_path), "--outline", str(stitched_path))
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout
        rcpt = json.loads(p_app.stdout)
        assert rcpt["status"] == "PASS"
        assert rcpt["actual_bookmark_count"] == 6
        with pymupdf.open(rcpt["output_pdf"]) as out_doc:
            p3_links = [lk for lk in out_doc[2].get_links() if lk.get("kind") == pymupdf.LINK_GOTO]
            assert any(lk["page"] == 34 for lk in p3_links)

    def test_t046_stitch_chunks_authenticates_password_locked_pdf(
        self, pdf_password_locked: Path, tmp_path: Path
    ) -> None:
        """T046: stitch-chunks MUST require authentication for password-locked --source-pdf
        (Exit Code 3 when missing/wrong password, Exit Code 0 with valid --password-env, zero password logging)."""
        import os

        chunk_file = tmp_path / "pw_chunk_0.json"
        chunk_file.write_text(
            json.dumps(
                {
                    "chunk_index": 0,
                    "start_page": 1,
                    "end_page": 1,
                    "overlap_start": 0,
                    "source_mode": "digital_headings",
                    "local_modal_font_size": 11.0,
                    "stripped_header_patterns": [],
                    "detected_page_resets": [],
                    "candidates": [
                        {
                            "page": 1,
                            "y0": 90.0,
                            "title": "Chương 1: Tài liệu bảo mật",
                            "size_ratio": 1.4,
                            "is_bold": True,
                            "pattern_family": "chuong",
                            "confidence": 0.95,
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # 1. Missing password -> Exit Code 3 AUTH_OR_PERMISSION_BLOCKED
        out_nopw = tmp_path / "stitched_nopw.json"
        p_nopw = _run_cli(
            "stitch-chunks",
            "--chunks",
            str(chunk_file),
            "--source-pdf",
            str(pdf_password_locked),
            "--out",
            str(out_nopw),
        )
        assert p_nopw.returncode == 3, p_nopw.stderr + p_nopw.stdout
        err_nopw = json.loads(p_nopw.stdout)
        assert err_nopw["status"] == "ERROR"
        assert err_nopw["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"
        assert err_nopw["exit_code"] == 3
        assert not out_nopw.exists()

        # 2. Wrong password -> Exit Code 3 AUTH_OR_PERMISSION_BLOCKED, password not logged
        out_wrong = tmp_path / "stitched_wrong.json"
        env_wrong = dict(os.environ)
        env_wrong["VPDF_STITCH_PW"] = "wrong_pw_999"
        p_wrong = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "stitch-chunks",
                "--chunks",
                str(chunk_file),
                "--source-pdf",
                str(pdf_password_locked),
                "--out",
                str(out_wrong),
                "--password-env",
                "VPDF_STITCH_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env_wrong,
            check=False,
        )
        assert p_wrong.returncode == 3, p_wrong.stderr + p_wrong.stdout
        assert "wrong_pw_999" not in p_wrong.stdout
        assert "wrong_pw_999" not in p_wrong.stderr
        assert json.loads(p_wrong.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"
        assert not out_wrong.exists()

        # 3. Valid password -> Exit Code 0, clean stitched outline, zero password logging
        out_ok = tmp_path / "stitched_ok.json"
        env_ok = dict(os.environ)
        env_ok["VPDF_STITCH_PW"] = "secret123"
        p_ok = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "stitch-chunks",
                "--chunks",
                str(chunk_file),
                "--source-pdf",
                str(pdf_password_locked),
                "--out",
                str(out_ok),
                "--password-env",
                "VPDF_STITCH_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env_ok,
            check=False,
        )
        assert p_ok.returncode == 0, p_ok.stderr + p_ok.stdout
        assert "secret123" not in p_ok.stdout
        assert "secret123" not in p_ok.stderr
        raw_out = out_ok.read_text(encoding="utf-8")
        assert "secret123" not in raw_out
        stitched = json.loads(raw_out)
        assert stitched["chunked"] is True
        assert stitched["one_shot_eligible"] is False
        assert len(stitched["entries"]) == 1
        assert stitched["entries"][0]["title"] == "Chương 1: Tài liệu bảo mật"

    def test_t049_long_tocless_empty_chunk0_resolves_body_headings_and_recovers_late_chapters(
        self, tmp_path: Path
    ) -> None:
        """T049 Case 1: >80-page digital TOC-less PDF with plain prose on pages 1-60
        (0 candidates in chunk 0) and real chapters starting on pages 65-85 MUST resolve
        recommended_tier == 'body_headings' with non-null chunk_plan and one_shot_eligible == False,
        and probing all planned chunks + stitch-chunks MUST recover the late chapters cleanly."""
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "long_85p_late_chapters.pdf"
        doc = pymupdf.open()
        late_headings = {
            65: ("Chương 1: Phân tích Chuyên sâu", 18),
            70: ("1.1 Kết quả định lượng", 14),
            76: ("Chương 2: Đề xuất Giải pháp", 18),
            82: ("2.1 Lộ trình triển khai", 14),
        }
        for page_num in range(1, 86):
            pg = doc.new_page(width=595, height=842)
            if page_num in late_headings:
                title, fsize = late_headings[page_num]
                _insert_vn_text(pg, (72, 130), title, fontsize=fsize, bold=True)
            for row in range(5):
                _insert_vn_text(
                    pg,
                    (72, 190 + row * 22),
                    f"Nội dung văn bản trơn trang {page_num} dòng {row + 1} trình bày thông tin chi tiết.",
                    fontsize=11,
                )
            _insert_vn_text(pg, (290, 805), str(page_num), fontsize=10)
        doc.save(str(pdf_path))
        doc.close()

        # 1. Full probe scans chunk 0 (1..60) with 0 candidates -> still body_headings + non-null chunk_plan
        full_probe = tmp_path / "probe_long_late.json"
        p_full = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(full_probe))
        assert p_full.returncode == 0, p_full.stderr + p_full.stdout
        stdout_summary = json.loads(p_full.stdout)
        manifest = json.loads(full_probe.read_text(encoding="utf-8"))

        assert manifest["page_count"] == 85
        assert manifest["text_health"]["classification"] == "digital_clean"
        assert manifest["body_headings_tier3"] is not None
        assert manifest["body_headings_tier3"]["page_range"] == [1, 60]
        assert manifest["body_headings_tier3"]["candidates"] == []

        plan = manifest["chunk_plan"]
        assert plan == [
            {"chunk_index": 0, "start_page": 1, "end_page": 60, "overlap_start": 0},
            {"chunk_index": 1, "start_page": 58, "end_page": 85, "overlap_start": 58},
        ]
        assert manifest["recommended_tier"] == "body_headings"
        assert manifest["one_shot_eligible"] is False
        assert stdout_summary["recommended_tier"] == "body_headings"
        assert stdout_summary["one_shot_eligible"] is False
        assert stdout_summary["chunk_plan_count"] == 2

        # 2. Probe each planned chunk and stitch-chunks -> recovers all 4 late chapters cleanly
        chunk_paths: list[str] = []
        for win in plan:
            c_path = tmp_path / f"late_chunk_{win['chunk_index']}.json"
            p_win = _run_cli(
                "probe",
                "--pdf",
                str(pdf_path),
                "--pages",
                f"{win['start_page']}-{win['end_page']}",
                "--out",
                str(c_path),
            )
            assert p_win.returncode == 0, p_win.stderr + p_win.stdout
            chunk_paths.append(str(c_path))

        c0_data = json.loads(Path(chunk_paths[0]).read_text(encoding="utf-8"))
        c1_data = json.loads(Path(chunk_paths[1]).read_text(encoding="utf-8"))
        assert c0_data["recognition_chunk"]["candidates"] == []
        assert len(c1_data["recognition_chunk"]["candidates"]) == 4

        stitched_path = tmp_path / "late_stitched.json"
        p_st = _run_cli(
            "stitch-chunks",
            "--chunks",
            *chunk_paths,
            "--source-pdf",
            str(pdf_path),
            "--out",
            str(stitched_path),
        )
        assert p_st.returncode == 0, p_st.stderr + p_st.stdout
        outline_doc = json.loads(stitched_path.read_text(encoding="utf-8"))
        assert outline_doc["chunked"] is True
        assert outline_doc["chunks_processed"] == [[1, 60], [58, 85]]
        assert outline_doc["one_shot_eligible"] is False

        entries = outline_doc["entries"]
        assert [(e["level"], e["title"], e["page"]) for e in entries] == [
            (1, "Chương 1: Phân tích Chuyên sâu", 65),
            (2, "1.1 Kết quả định lượng", 70),
            (1, "Chương 2: Đề xuất Giải pháp", 76),
            (2, "2.1 Lộ trình triển khai", 82),
        ]

    def test_t049_short_unstructured_reset_pdf_returns_unstructured_and_null_chunk_plan(
        self, tmp_path: Path
    ) -> None:
        """T049 Case 2: <=80-page plain unstructured digital PDF with a printed page reset to 1
        (0 heading candidates across all pages) MUST return recommended_tier == 'unstructured',
        chunk_plan is None, and one_shot_eligible == False with zero contradiction."""
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "short_20p_unstructured_reset.pdf"
        doc = pymupdf.open()
        for page_num in range(1, 21):
            pg = doc.new_page(width=595, height=842)
            printed = page_num if page_num <= 10 else page_num - 10
            for row in range(6):
                _insert_vn_text(
                    pg,
                    (72, 140 + row * 22),
                    f"Đoạn văn bản trơn hoàn toàn không có tiêu đề ở trang {page_num} dòng {row + 1}.",
                    fontsize=11,
                )
            _insert_vn_text(pg, (290, 805), str(printed), fontsize=10)
        doc.save(str(pdf_path))
        doc.close()

        # Verify printed page reset at physical page 11 is genuinely detected in Tier 3 scan
        chunk_probe = tmp_path / "probe_unstructured_reset_pages.json"
        p_pages = _run_cli(
            "probe",
            "--pdf",
            str(pdf_path),
            "--pages",
            "1-20",
            "--out",
            str(chunk_probe),
        )
        assert p_pages.returncode == 0, p_pages.stderr + p_pages.stdout
        chunk_manifest = json.loads(chunk_probe.read_text(encoding="utf-8"))
        assert 11 in chunk_manifest["recognition_chunk"]["detected_page_resets"]
        assert chunk_manifest["recognition_chunk"]["candidates"] == []

        # Full probe MUST emit unstructured AND chunk_plan is None (zero contradiction)
        full_probe = tmp_path / "probe_unstructured_reset_full.json"
        p_full = _run_cli("probe", "--pdf", str(pdf_path), "--out", str(full_probe))
        assert p_full.returncode == 0, p_full.stderr + p_full.stdout
        stdout_summary = json.loads(p_full.stdout)
        manifest = json.loads(full_probe.read_text(encoding="utf-8"))

        assert manifest["page_count"] == 20
        assert manifest["text_health"]["classification"] == "digital_clean"
        assert manifest["body_headings_tier3"] is not None
        assert manifest["body_headings_tier3"]["page_range"] == [1, 20]
        assert manifest["body_headings_tier3"]["candidates"] == []
        assert manifest["recommended_tier"] == "unstructured"
        assert manifest["chunk_plan"] is None
        assert manifest["one_shot_eligible"] is False
        assert stdout_summary["recommended_tier"] == "unstructured"
        assert stdout_summary["chunk_plan_count"] == 0
        assert stdout_summary["one_shot_eligible"] is False


class TestSpread2UpAndPiecewiseCalibration:
    def test_verify_anchors_detects_2up_spread(
        self, pdf_2up_spread: Path, tmp_path: Path
    ) -> None:
        anchors_path = tmp_path / "anchors_2up.json"
        out_path = tmp_path / "calib_2up.json"
        anchors_path.write_text(
            json.dumps(
                [
                    {"title": "Chương 1: Khởi đầu", "printed_page": "1", "expected_level": 1},
                    {"title": "Chương 2: Phát triển", "printed_page": "7", "expected_level": 1},
                    {"title": "Chương 3: Ứng dụng", "printed_page": "13", "expected_level": 1},
                    {"title": "Chương 4: Tổng kết", "printed_page": "19", "expected_level": 1},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_2up_spread),
            "--anchors",
            str(anchors_path),
            "--out",
            str(out_path),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        calib = json.loads(out_path.read_text(encoding="utf-8"))
        assert calib["anchors_matched"] == 4
        assert any(s["mode"] == "spread_2up" and abs(s["scale"] - 0.5) < 0.05 for s in calib["segments"])

    def test_verify_anchors_detects_piecewise_reset(
        self, pdf_concatenated_long: Path, tmp_path: Path
    ) -> None:
        anchors_path = tmp_path / "anchors_reset.json"
        out_path = tmp_path / "calib_reset.json"
        anchors_path.write_text(
            json.dumps(
                [
                    {"title": "HỒ SƠ 1: BÁO CÁO QUY HOẠCH", "printed_page": "1", "expected_level": 1},
                    {"title": "1.2 Giải pháp kỹ thuật", "printed_page": "25", "expected_level": 2},
                    {"title": "HỒ SƠ 2: PHỤ LỤC PHÁP LÝ", "printed_page": "1", "expected_level": 1},
                    {"title": "2.2 Điều khoản thi hành", "printed_page": "30", "expected_level": 2},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_concatenated_long),
            "--anchors",
            str(anchors_path),
            "--out",
            str(out_path),
            "--window",
            "60",
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        calib = json.loads(out_path.read_text(encoding="utf-8"))
        assert calib["anchors_matched"] == 4
        reset_segs = [s for s in calib["segments"] if s["mode"] == "piecewise_reset"]
        assert len(reset_segs) == 2
        assert reset_segs[0]["offset"] == 0
        assert reset_segs[1]["offset"] == 50


class TestTier4ScannedTriageAndMockedOcrWorker:
    def test_scanned_short_vs_scanned_heavy_opt_in_ocr_triage(
        self,
        pdf_scanned_short: Path,
        pdf_scanned_heavy: Path,
        pdf_hybrid_fake_ocr: Path,
        tmp_path: Path,
    ) -> None:
        # <= 30p scanned -> scanned_short
        out_short = tmp_path / "probe_short.json"
        p_s = _run_cli("probe", "--pdf", str(pdf_scanned_short), "--out", str(out_short))
        assert p_s.returncode == 0, p_s.stderr + p_s.stdout
        m_s = json.loads(out_short.read_text(encoding="utf-8"))
        assert m_s["recommended_tier"] == "scanned_short"
        assert m_s["one_shot_eligible"] is False
        assert m_s["text_health"]["classification"] == "scanned_image_only"

        # > 30p scanned -> scanned_heavy_opt_in_ocr with chunk_plan, zero silent OCR
        out_heavy = tmp_path / "probe_heavy.json"
        p_h = _run_cli("probe", "--pdf", str(pdf_scanned_heavy), "--out", str(out_heavy))
        assert p_h.returncode == 0, p_h.stderr + p_h.stdout
        m_h = json.loads(out_heavy.read_text(encoding="utf-8"))
        assert m_h["recommended_tier"] == "scanned_heavy_opt_in_ocr"
        assert m_h["one_shot_eligible"] is False
        assert isinstance(m_h["chunk_plan"], list) and len(m_h["chunk_plan"]) >= 1

        # Hybrid fake OCR <= 30p -> hybrid_fake_ocr & scanned_short
        out_fake = tmp_path / "probe_fake.json"
        p_f = _run_cli("probe", "--pdf", str(pdf_hybrid_fake_ocr), "--out", str(out_fake))
        assert p_f.returncode == 0, p_f.stderr + p_f.stdout
        m_f = json.loads(out_fake.read_text(encoding="utf-8"))
        assert m_f["text_health"]["classification"] == "hybrid_fake_ocr"
        assert m_f["recommended_tier"] == "scanned_short"
        assert m_f["one_shot_eligible"] is False

    def test_ocr_chunk_worker_pep723_cache_and_stitch_compatibility(
        self, pdf_scanned_heavy: Path, tmp_path: Path
    ) -> None:
        worker_script = Path(__file__).resolve().parent.parent / "scripts" / "ocr_chunk_worker.py"
        assert worker_script.exists()
        src_text = worker_script.read_text(encoding="utf-8")
        assert "# /// script" in src_text
        assert ">=3.11,<3.13" in src_text
        assert "rapidocr-onnxruntime" in src_text
        assert "import pymupdf" in src_text
        assert "import fitz" not in src_text

        import ocr_chunk_worker

        calls = {"count": 0}

        def fake_ocr(img_bytes: bytes, band: str, page_num: int):
            calls["count"] += 1
            if band == "bottom":
                # Simulate printed page reset at page 20
                pr = page_num if page_num < 20 else (page_num - 19)
                return [(str(pr), 14.0, 20.0, 0.99)]
            # Top band heading lines on selected pages
            if page_num == 1:
                return [("Chương 1: Tổng quan Scan", 34.0, 60.0, 0.94), ("Đoạn văn mở đầu", 14.0, 120.0, 0.91)]
            if page_num == 10:
                return [("1.1 Chi tiết phân tích", 24.0, 65.0, 0.92), ("Nội dung thường", 14.0, 125.0, 0.90)]
            if page_num == 20:
                return [("Chương 2: Phần ghép mới", 34.0, 58.0, 0.95)]
            return [("Nội dung thường trên trang scan", 14.0, 110.0, 0.89)]

        cache_dir = tmp_path / "localappdata_cache"
        chunk_out = tmp_path / "ocr_chunk_0.json"

        chunk1 = ocr_chunk_worker.run_ocr_chunk(
            pdf_path=pdf_scanned_heavy,
            pages_spec="1-35",
            out_path=chunk_out,
            top_band_ratio=0.35,
            dpi=120,
            cache_dir=cache_dir,
            ocr_fn=fake_ocr,
        )
        assert calls["count"] > 0
        assert chunk1["source_mode"] == "ocr_heading_bands"
        assert chunk1["start_page"] == 1
        assert chunk1["end_page"] == 35
        assert 20 in chunk1["detected_page_resets"]
        assert len(chunk1["candidates"]) >= 3
        assert chunk_out.exists()
        assert len(list(cache_dir.glob("*.json"))) == 1

        # Second invocation with identical inputs MUST hit SHA-256 cache (0 new OCR calls!)
        calls_before_cache_hit = calls["count"]
        chunk2 = ocr_chunk_worker.run_ocr_chunk(
            pdf_path=pdf_scanned_heavy,
            pages_spec="1-35",
            out_path=tmp_path / "ocr_chunk_0_cached.json",
            top_band_ratio=0.35,
            dpi=120,
            cache_dir=cache_dir,
            ocr_fn=fake_ocr,
        )
        assert calls["count"] == calls_before_cache_hit
        assert chunk2["candidates"] == chunk1["candidates"]

        # Verify output feeds cleanly into vpdf_bookmark.py stitch-chunks
        stitched_out = tmp_path / "stitched_ocr.json"
        p_st = _run_cli(
            "stitch-chunks",
            "--chunks",
            str(chunk_out),
            "--source-pdf",
            str(pdf_scanned_heavy),
            "--out",
            str(stitched_out),
        )
        assert p_st.returncode == 0, p_st.stderr + p_st.stdout
        outline = json.loads(stitched_out.read_text(encoding="utf-8"))
        assert outline["extraction_tier"] == "opt_in_ocr"
        assert outline["chunked"] is True
        assert outline["one_shot_eligible"] is False
        assert len(outline["entries"]) >= 3

