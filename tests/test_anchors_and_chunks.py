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
        assert ">=3.11" in src_text
        assert "rapidocr>=3.0" in src_text
        assert "rapidocr_onnxruntime" in src_text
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


class TestV110MultiSignalAnchorsAndDenseLeaderlessToc:
    """T019 (US3 / FR-009, FR-010)."""

    def test_multi_signal_anchor_scoring_page_labels_wraps_penalties_and_drift_warning(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        # 20-page academic PDF with:
        # - Physical 1..3: front matter (page 2 is a DENSE LEADERLESS ToC matching >=3 anchor titles!)
        # - Physical 4..20: printed 1..17 (offset +3), WITH /PageLabels set cleanly
        # - Page 4 (printed 1): Chapter 1 as a 2-line wrapped display heading
        # - Page 6 (printed 3): Attribution citation "(Nguyễn Văn A, 2020)" mentioning Chapter 2 title + table row
        # - Page 8 (printed 5): Real Chapter 2 display heading
        # - Page 13 (printed 10): Real Chapter 3 display heading (ToC claims printed 7 -> drift +3 > 1 -> warning!)
        # - Page 18 (printed 15): Real Chapter 4 display heading
        pdf_path = tmp_path / "multisignal_academic.pdf"
        doc = pymupdf.open()
        for p in range(1, 21):
            pg = doc.new_page(width=595, height=842)
            # Repeated running header on pages 5..19 mentioning Chapter 1 (chrome penalty!)
            if 5 <= p <= 19:
                _insert_vn_text(pg, (72, 42), "Chương 1: Kiến trúc Phân tán Đa tầng trong Hệ thống", fontsize=10)
            for row in range(5):
                _insert_vn_text(
                    pg,
                    (72, 260 + row * 22),
                    f"Nội dung văn bản thân bài chuẩn 11pt trên trang vật lý {p} dòng {row + 1}.",
                    fontsize=11,
                )

        # Page 2: Dense leaderless ToC (NO "MỤC LỤC" header, NO dot leaders, just 4 matching anchor lines!)
        p2 = doc[1]
        _insert_vn_text(p2, (72, 100), "Chương 1: Kiến trúc Phân tán Đa tầng trong Hệ thống  1", fontsize=11)
        _insert_vn_text(p2, (72, 125), "Chương 2: Phương pháp Đánh giá Hiệu năng  5", fontsize=11)
        _insert_vn_text(p2, (72, 150), "Chương 3: Thực nghiệm và Phân tích  7", fontsize=11)
        _insert_vn_text(p2, (72, 175), "Chương 4: Kết luận và Hướng phát triển  15", fontsize=11)

        # Page 4 (printed 1): 2-line wrapped Chapter 1 display heading (17pt bold)
        _insert_vn_text(doc[3], (72, 110), "Chương 1: Kiến trúc Phân tán Đa tầng", fontsize=17, bold=True)
        _insert_vn_text(doc[3], (72, 130), "trong Hệ thống", fontsize=17, bold=True)

        # Page 6 (printed 3): Decoy parenthetical attribution + table mention of Chapter 2 at 11pt
        _insert_vn_text(doc[5], (72, 120), "Chương 2: Phương pháp Đánh giá Hiệu năng (Nguyễn Văn A, 2020)", fontsize=11)
        # Page 8 (printed 5): Real Chapter 2 display heading (17pt bold)
        _insert_vn_text(doc[7], (72, 110), "Chương 2: Phương pháp Đánh giá Hiệu năng", fontsize=17, bold=True)

        # Page 13 (printed 10): Real Chapter 3 display heading (misprinted in ToC as 7 -> drift +3)
        _insert_vn_text(doc[12], (72, 110), "Chương 3: Thực nghiệm và Phân tích", fontsize=17, bold=True)

        # Page 18 (printed 15): Real Chapter 4 display heading
        _insert_vn_text(doc[17], (72, 110), "Chương 4: Kết luận và Hướng phát triển", fontsize=17, bold=True)

        # Set viewer /PageLabels: physical 1..3 -> Roman i..iii; physical 4..20 -> Arabic 1..17
        doc.set_page_labels(
            [
                {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                {"startpage": 3, "prefix": "", "style": "D", "firstpagenum": 1},
            ]
        )
        doc.save(str(pdf_path))
        doc.close()

        anchors_file = tmp_path / "anchors_multi.json"
        calib_file = tmp_path / "calib_multi.json"
        anchors_file.write_text(
            json.dumps(
                [
                    {"title": "Chương 1: Kiến trúc Phân tán Đa tầng trong Hệ thống", "printed_page": "1", "expected_level": 1},
                    {"title": "Chương 2: Phương pháp Đánh giá Hiệu năng", "printed_page": "5", "expected_level": 1},
                    {"title": "Chương 3: Thực nghiệm và Phân tích", "printed_page": "7", "expected_level": 1},
                    {"title": "Chương 4: Kết luận và Hướng phát triển", "printed_page": "15", "expected_level": 1},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_path),
            "--anchors",
            str(anchors_file),
            "--out",
            str(calib_file),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        calib = json.loads(calib_file.read_text(encoding="utf-8"))
        results = calib["anchor_results"]
        assert len(results) == 4

        # Dense leaderless ToC on page 2 MUST NOT be matched for any anchor!
        assert all(r["matched_page"] != 2 for r in results)

        # Ch 1 matched page 4 (2-line wrap joined, beat running header on p.5..19), corroborated by /PageLabels!
        assert results[0]["matched_page"] == 4
        assert results[0]["page_label_corroborated"] is True
        assert results[0]["warning"] is None

        # Ch 2 matched page 8 (display heading + /PageLabels beat decoy attribution on p.6)!
        assert results[1]["matched_page"] == 8
        assert results[1]["page_label_corroborated"] is True
        assert results[1]["warning"] is None

        # Ch 3 matched page 13 (predicted 7+3=10, drift +3 > 1 -> per-entry warning populated!)
        assert results[2]["matched_page"] == 13
        assert results[2]["drift"] == 3
        assert results[2]["warning"] is not None and "+3" in results[2]["warning"]

        # Ch 4 matched page 18 (constant segment offset == 3 preserved around isolated outlier!)
        assert results[3]["matched_page"] == 18
        assert results[3]["page_label_corroborated"] is True
        assert results[3]["warning"] is None

        const_segs = [s for s in calib["segments"] if s["mode"] == "constant"]
        assert len(const_segs) == 1
        assert const_segs[0]["offset"] == 3


class TestV110OcrChunkWorkerUpgrades:
    """T023 (US4 / FR-012, FR-013)."""

    def test_ocr_worker_cli_defaults_latin_threads_and_bounds(self) -> None:
        import ocr_chunk_worker

        parser = ocr_chunk_worker.build_parser()
        args = parser.parse_args(["--pdf", "dummy.pdf", "--pages", "1-10", "--out", "out.json"])
        assert args.ocr_lang == "latin"
        assert 1 <= args.max_threads <= 16
        assert args.checkpoint_interval == 10

        args_en = parser.parse_args(
            ["--pdf", "dummy.pdf", "--pages", "1-10", "--out", "out.json", "--ocr-lang", "en", "--max-threads", "2", "--checkpoint-interval", "5"]
        )
        assert args_en.ocr_lang == "en"
        assert args_en.max_threads == 2
        assert args_en.checkpoint_interval == 5

    def test_ocr_worker_small_page_native_dpi_opaque_checkpoint_resume_180_retry_and_header_resets(
        self, tmp_path: Path
    ) -> None:
        import ocr_chunk_worker

        # Build a 25-page small-dimension scanned PDF (width=360pt < 480, height=520pt < 650)
        # with high-resolution (250 DPI equivalent -> 1250x1805 px) embedded images.
        # Keep image compact (solid white PNG compressed tiny) so generation is <0.3s!
        big_pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1250, 1805), False)
        big_pix.set_rect(big_pix.irect, (255, 255, 255))
        high_res_png = big_pix.tobytes("png")

        scan_pdf = tmp_path / "small_highres_25p_scan.pdf"
        doc = pymupdf.open()
        for _ in range(25):
            pg = doc.new_page(width=360, height=520)
            pg.insert_image(pg.rect, stream=high_res_png, keep_proportion=False)
        doc.save(str(scan_pdf))
        doc.close()

        cache_dir = tmp_path / "ocr_cache"
        out_file = tmp_path / "ocr_resumed_chunk.json"

        # Phase 1: Simulate interruption after page 12 (checkpoint flushed at page 10!)
        run1_pages: list[int] = []
        observed_widths: list[int] = []
        observed_alphas: list[int] = []

        def ocr_interrupt_at_13(img_bytes: bytes, band: str, page_num: int):
            if band == "top":
                run1_pages.append(page_num)
                pix = pymupdf.Pixmap(img_bytes)
                observed_widths.append(pix.width)
                observed_alphas.append(pix.alpha)
                if page_num == 13:
                    raise RuntimeError("Simulated mid-chunk crash on page 13")
                if page_num == 1:
                    return [("1 | Hồ sơ phần 1", 14.0, 12.0, 0.92), ("Chương 1: Mở đầu Quét", 32.0, 60.0, 0.94)]
                return [(f"{page_num} | Hồ sơ phần 1", 14.0, 12.0, 0.92), ("Nội dung thân bài quét", 14.0, 110.0, 0.90)]
            return []

        with pytest.raises(RuntimeError, match="Simulated mid-chunk crash"):
            ocr_chunk_worker.run_ocr_chunk(
                pdf_path=scan_pdf,
                pages_spec="1-25",
                out_path=out_file,
                dpi=150,
                ocr_lang="latin",
                max_threads=2,
                checkpoint_interval=10,
                cache_dir=cache_dir,
                ocr_fn=ocr_interrupt_at_13,
            )

        # Verify opaque RGB (alpha == 0) and small-page native_dpi upscaling (360pt * 250 / 72 ~= 1250px > 750px at 150 DPI)
        assert all(a == 0 for a in observed_alphas)
        assert max(observed_widths) >= 1000, f"Expected native_dpi upscaling >1000px, got {observed_widths[:3]}"

        # Verify .partial.json checkpoint was flushed at page 10
        partial_files = list(cache_dir.glob("*.partial.json"))
        assert len(partial_files) == 1
        partial_data = json.loads(partial_files[0].read_text(encoding="utf-8"))
        assert sorted(int(k) for k in partial_data["completed_pages"].keys()) == list(range(1, 11))

        # Phase 2: Resume run -> MUST skip pages 1..10, run pages 11..25,
        # trigger 180-degree retry on page 15 (low upright conf 0.42 -> rotated conf 0.91),
        # and detect running-header inline page reset back to 1 on page 16!
        run2_top_pages: list[int] = []
        rot180_called_pages: list[int] = []

        def ocr_resume_fn(img_bytes: bytes, band: str, page_num: int):
            if band == "top":
                run2_top_pages.append(page_num)
                if page_num == 15:
                    # Upside-down page yields low upright confidence (< 0.65)
                    return [("gibberish upside down", 14.0, 60.0, 0.42)]
                if page_num >= 16:
                    # Running-header inline reset back to printed page 1 at physical page 16!
                    local_pr = page_num - 15
                    if page_num == 16:
                        return [(f"Phần 2 — {local_pr}", 14.0, 12.0, 0.93), ("Chương 2: Phần Ghép Mới", 34.0, 62.0, 0.95)]
                    return [(f"Phần 2 — {local_pr}", 14.0, 12.0, 0.93), ("Nội dung phần 2", 14.0, 110.0, 0.90)]
                return [(f"{page_num} | Hồ sơ phần 1", 14.0, 12.0, 0.92), ("Nội dung phần 1", 14.0, 110.0, 0.90)]
            if band == "top_180":
                rot180_called_pages.append(page_num)
                return [("15 | Hồ sơ phần 1", 14.0, 12.0, 0.90), ("1.2 Mục bị quét ngược chiều", 28.0, 60.0, 0.91)]
            return []

        resumed_chunk = ocr_chunk_worker.run_ocr_chunk(
            pdf_path=scan_pdf,
            pages_spec="1-25",
            out_path=out_file,
            dpi=150,
            ocr_lang="latin",
            max_threads=2,
            checkpoint_interval=10,
            cache_dir=cache_dir,
            ocr_fn=ocr_resume_fn,
        )

        # Pages 1..10 were NOT re-processed!
        assert run2_top_pages == list(range(11, 26))
        # Page 15 triggered 180-degree retry and was recorded in rotated_180_pages
        assert rot180_called_pages == [15]
        assert resumed_chunk["rotated_180_pages"] == [15]
        assert any("1.2 Mục bị quét ngược chiều" == c["title"] and c["page"] == 15 for c in resumed_chunk["candidates"])
        # Running-header inline page reset at physical page 16 detected!
        assert 16 in resumed_chunk["detected_page_resets"]
        # Partial checkpoint removed after final chunk cache committed
        assert list(cache_dir.glob("*.partial.json")) == []
        assert out_file.is_file()


class TestV120OptInColumnarTocOcrDraft:
    """T011 (US2 / FR-010, SC-004)."""

    def test_ocr_worker_mode_toc_two_column_clustering_wrap_stitch_year_guard_and_cache(
        self, tmp_path: Path
    ) -> None:
        import ocr_chunk_worker

        # Build a 2-page synthetic scanned ToC PDF (A4 portrait, at 180 DPI -> ~1488 x 2105 px)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 168), False)
        pix.set_rect(pix.irect, (255, 255, 255))
        white_png = pix.tobytes("png")
        toc_pdf = tmp_path / "scanned_2col_toc.pdf"
        doc = pymupdf.open()
        for _ in range(2):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=white_png, keep_proportion=False)
        doc.save(str(toc_pdf))
        doc.close()

        calls = {"full": 0, "full_180": 0}

        def mock_box_ocr(img_bytes: bytes, band: str, page_num: int):
            # Returns [(text, x0, y0, x1, y1, confidence)]
            if band == "full":
                calls["full"] += 1
                if page_num == 1:
                    # 2-column ToC page: left column x in [80..680], right column x in [790..1390]
                    # Deliberately returned out-of-order (interleaved left/right) to test sorting & clustering!
                    return [
                        ("MỤC LỤC", 540.0, 60.0, 940.0, 96.0, 0.98),
                        ("Cam thảo", 790.0, 160.0, 1080.0, 186.0, 0.95),
                        ("110", 1340.0, 160.0, 1390.0, 186.0, 0.97),
                        ("Acid ascorbic ..... 12", 80.0, 160.0, 670.0, 186.0, 0.96),
                        # Wrapped 2-line entry in left column containing year range 2020 - 2025!
                        ("Chiến lược dược liệu giai đoạn 2020 - 2025", 80.0, 210.0, 650.0, 236.0, 0.93),
                        ("tại Việt Nam ..... 45", 80.0, 240.0, 670.0, 266.0, 0.94),
                        ("Diazepam ..... 142", 790.0, 220.0, 1390.0, 246.0, 0.96),
                        # Split title + page box in left column
                        ("Bạch chỉ (rễ)", 80.0, 310.0, 420.0, 336.0, 0.95),
                        ("68", 635.0, 310.0, 675.0, 336.0, 0.98),
                        # Standalone year-range line with no trailing page (far below prev) -> MUST guard 2025!
                        ("Phụ lục tổng hợp 2020 - 2025", 80.0, 410.0, 610.0, 436.0, 0.92),
                        ("Ethanol ..... 185", 790.0, 280.0, 1390.0, 306.0, 0.95),
                    ]
                # Page 2 upside-down low confidence -> triggers 180 retry
                return [("upside down noise", 100.0, 100.0, 500.0, 130.0, 0.35)]
            if band == "full_180":
                calls["full_180"] += 1
                return [
                    ("Phụ lục 1: Định lượng ..... 210", 80.0, 160.0, 1200.0, 190.0, 0.94),
                    ("Phụ lục 2: Phổ hồng ngoại ..... 240", 80.0, 220.0, 1200.0, 250.0, 0.95),
                ]
            return []

        cache_dir = tmp_path / "toc_ocr_cache"
        out_draft = tmp_path / "toc_draft.json"
        draft = ocr_chunk_worker.run_ocr_toc_draft(
            pdf_path=toc_pdf,
            pages_spec="1-2",
            out_path=out_draft,
            dpi=180,
            ocr_lang="latin",
            cache_dir=cache_dir,
            ocr_box_fn=mock_box_ocr,
        )

        assert draft["schema_version"] == "1.0"
        assert draft["mode"] == "toc"
        assert draft["start_page"] == 1
        assert draft["end_page"] == 2
        assert draft["ocr_lang"] == "latin"
        assert draft["dpi"] == 180
        assert len(draft["source_sha256"]) == 64
        assert draft["rotated_180_pages"] == [2]
        assert draft["page_column_counts"] == {"1": 2, "2": 1}
        assert draft["line_count"] == len(draft["toc_draft_lines"])
        assert out_draft.is_file()

        p1_lines = [ln for ln in draft["toc_draft_lines"] if ln["source_page"] == 1]
        # Left column (column == 0) MUST come completely BEFORE right column (column == 1)
        col_seq = [ln["column"] for ln in p1_lines]
        assert col_seq == sorted(col_seq)
        assert 0 in col_seq and 1 in col_seq

        left_lines = [ln for ln in p1_lines if ln["column"] == 0]
        right_lines = [ln for ln in p1_lines if ln["column"] == 1]
        assert [(ln["title"], ln["printed_page"]) for ln in left_lines] == [
            ("Acid ascorbic", "12"),
            ("Chiến lược dược liệu giai đoạn 2020 - 2025 tại Việt Nam", "45"),
            ("Bạch chỉ (rễ)", "68"),
            ("Phụ lục tổng hợp 2020 - 2025", None),
        ]
        assert [(ln["title"], ln["printed_page"]) for ln in right_lines] == [
            ("Cam thảo", "110"),
            ("Diazepam", "142"),
            ("Ethanol", "185"),
        ]

        p2_lines = [ln for ln in draft["toc_draft_lines"] if ln["source_page"] == 2]
        assert [(ln["title"], ln["printed_page"]) for ln in p2_lines] == [
            ("Phụ lục 1: Định lượng", "210"),
            ("Phụ lục 2: Phổ hồng ngoại", "240"),
        ]

        # Second invocation hits %LOCALAPPDATA% cache with 0 new OCR calls
        calls_before = dict(calls)
        draft2 = ocr_chunk_worker.run_ocr_toc_draft(
            pdf_path=toc_pdf,
            pages_spec="1-2",
            out_path=tmp_path / "toc_draft_cached.json",
            dpi=180,
            ocr_lang="latin",
            cache_dir=cache_dir,
            ocr_box_fn=mock_box_ocr,
        )
        assert calls == calls_before
        assert draft2["toc_draft_lines"] == draft["toc_draft_lines"]

    def test_ocr_worker_cli_mode_defaults_invalid_mode_exit_2_and_toc_stdout_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import ocr_chunk_worker

        parser = ocr_chunk_worker.build_parser()
        default_args = parser.parse_args(["--pdf", "dummy.pdf", "--pages", "1-10", "--out", "out.json"])
        assert default_args.mode == "headings"
        assert default_args.dpi is None

        # Invalid --mode emits structured INVALID_INPUT JSON (Exit 2)
        rc_bad = ocr_chunk_worker.main(
            ["--pdf", "dummy.pdf", "--pages", "1-2", "--mode", "invalid_mode", "--out", str(tmp_path / "bad.json")]
        )
        assert rc_bad == 2
        bad_payload = json.loads(capsys.readouterr().out)
        assert bad_payload["status"] == "ERROR"
        assert bad_payload["error_code"] == "INVALID_INPUT"
        assert bad_payload["exit_code"] == 2

        # --mode toc CLI resolves dpi=180 and emits structured stdout summary
        dummy_pdf = tmp_path / "dummy_toc_cli.pdf"
        d = pymupdf.open()
        d.new_page(width=595, height=842)
        d.save(str(dummy_pdf))
        d.close()

        captured_dpi: list[int] = []

        def fake_run_toc(**kwargs):
            captured_dpi.append(kwargs["dpi"])
            out_f = Path(kwargs["out_path"])
            payload = {
                "schema_version": "1.0",
                "source_pdf": str(dummy_pdf.resolve()),
                "source_sha256": "a" * 64,
                "mode": "toc",
                "start_page": 1,
                "end_page": 1,
                "ocr_lang": kwargs["ocr_lang"],
                "dpi": kwargs["dpi"],
                "rotated_180_pages": [],
                "page_column_counts": {"1": 2},
                "toc_draft_lines": [
                    {
                        "source_page": 1,
                        "column": 0,
                        "y0": 100.0,
                        "title": "Acid ascorbic",
                        "printed_page": "12",
                        "raw_line": "Acid ascorbic 12",
                        "confidence": 0.96,
                    }
                ],
                "line_count": 1,
            }
            out_f.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            return payload

        monkeypatch.setattr(ocr_chunk_worker, "run_ocr_toc_draft", fake_run_toc)
        out_toc_cli = tmp_path / "cli_toc_draft.json"
        rc_ok = ocr_chunk_worker.main(
            ["--pdf", str(dummy_pdf), "--pages", "1", "--mode", "toc", "--out", str(out_toc_cli)]
        )
        assert rc_ok == 0
        assert captured_dpi == [180]
        ok_summary = json.loads(capsys.readouterr().out)
        assert ok_summary["status"] == "OK"
        assert ok_summary["mode"] == "toc"
        assert ok_summary["dpi"] == 180
        assert ok_summary["line_count"] == 1
        assert ok_summary["page_column_counts"] == {"1": 2}
        assert ok_summary["rotated_180_pages"] == []


class TestV120FullTreeOutlineVerification:
    """T018 (US3 / FR-012, SC-004)."""

    def test_verify_anchors_outline_detects_local_shifts_misplaced_anti_self_exclusion_and_zero_mutation(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "digital_50p_fulltree_verify.pdf"
        doc = pymupdf.open()
        for p in range(1, 51):
            pg = doc.new_page(width=595, height=842)
            for row in range(4):
                _insert_vn_text(
                    pg,
                    (72, 340 + row * 22),
                    f"Đoạn văn thân bài chuẩn 11pt trên trang {p} dòng {row + 1} trình bày thông số dược học.",
                    fontsize=11,
                )

        # Page 2: Leaderless ToC listing 5 distant monographs (MUST be excluded as ToC page!)
        p2 = doc[1]
        _insert_vn_text(p2, (72, 90), "Chuyên luận 1: Acid benzoic  5", fontsize=11)
        _insert_vn_text(p2, (72, 115), "Chuyên luận 5: Bạch chỉ  10", fontsize=11)
        _insert_vn_text(p2, (72, 140), "Chuyên luận 15: Cam thảo  22", fontsize=11)
        _insert_vn_text(p2, (72, 165), "Chuyên luận 20: Diệp hạ châu  30", fontsize=11)
        _insert_vn_text(p2, (72, 190), "Chuyên luận 28: Ngưu tất  45", fontsize=11)

        # Build 32 entries across pages 5..48:
        # - Exact entries including 3 subsections sharing body page 12 (anti-self-exclusion guard!)
        # - 3 localized ±1 shifted clusters (total 5 shifted entries)
        # - 1 misplaced digit-swap entry (expected p.18, actual p.38 -> drift +20)
        # - 1 unmatched phantom entry
        actual_placements: list[tuple[int, str, int, int]] = [
            # (level, title, expected_page, actual_page; actual_page == 0 means absent/unmatched)
            (1, "Chuyên luận 1: Acid benzoic", 5, 5),
            (1, "Chuyên luận 2: Acid citric", 6, 6),
            (1, "Chuyên luận 3: Acid folic", 7, 7),
            (1, "Chuyên luận 4: Atropin sulfat", 8, 8),
            (1, "Chuyên luận 5: Bạch chỉ", 10, 10),
            (1, "Chuyên luận 6: Bạch truật", 11, 11),
            # Multi-heading body page 12: 3 subsections on the SAME page!
            (2, "3.1 Khái niệm cơ bản về dược liệu", 12, 12),
            (2, "3.2 Kiến trúc quy trình định lượng", 12, 12),
            (2, "3.3 Ứng dụng kiểm nghiệm sắc ký", 12, 12),
            (1, "Chuyên luận 7: Bạc hà", 13, 13),
            (1, "Chuyên luận 8: Bình vôi", 14, 14),
            # Shifted cluster 1 (+1 page): expected 15, 16 -> actual 16, 17
            (1, "Chuyên luận 9: Cát cánh", 15, 16),
            (1, "Chuyên luận 10: Cẩu tích", 16, 17),
            # Misplaced digit-swap (+20 pages): expected 18 -> actual 38
            (1, "Chuyên luận 11: Kim tiền thảo đặc hiệu", 18, 38),
            (1, "Chuyên luận 12: Cốt toái bổ", 19, 19),
            (1, "Chuyên luận 13: Cúc hoa vàng", 20, 20),
            (1, "Chuyên luận 14: Đan sâm", 21, 21),
            (1, "Chuyên luận 15: Cam thảo", 22, 22),
            # Shifted cluster 2 (-1 page): expected 24, 25 -> actual 23, 24
            (1, "Chuyên luận 16: Đương quy", 24, 23),
            (1, "Chuyên luận 17: Hà thủ ô đỏ", 25, 24),
            (1, "Chuyên luận 18: Hoài sơn", 27, 27),
            (1, "Chuyên luận 19: Hoàng cầm", 28, 28),
            (1, "Chuyên luận 20: Diệp hạ châu", 30, 30),
            # Shifted cluster 3 (+1 page): expected 32 -> actual 33
            (1, "Chuyên luận 21: Ích mẫu", 32, 33),
            (1, "Chuyên luận 22: Ké đầu ngựa", 35, 35),
            (1, "Chuyên luận 23: Liên kiều", 36, 36),
            (1, "Chuyên luận 24: Mạch môn", 40, 40),
            (1, "Chuyên luận 25: Mẫu đơn bì", 41, 41),
            (1, "Chuyên luận 26: Mộc hương", 42, 42),
            (1, "Chuyên luận 27: Nga truật", 43, 43),
            (1, "Chuyên luận 28: Ngưu tất", 45, 45),
            # Unmatched phantom entry
            (1, "Chuyên luận 29: Dược chất không tồn tại XYZ999", 48, 0),
        ]
        assert len(actual_placements) == 32

        # Place headings on their actual pages (stacking Y vertically for shared pages)
        page_y: dict[int, float] = {}
        for _lvl, title, _exp_p, act_p in actual_placements:
            if act_p <= 0:
                continue
            y = page_y.get(act_p, 95.0)
            _insert_vn_text(doc[act_p - 1], (72, y), title, fontsize=15, bold=True)
            page_y[act_p] = y + 36.0

        doc.save(str(pdf_path))
        doc.close()

        outline_path = tmp_path / "outline_32.json"
        outline_payload = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": [
                {
                    "level": lvl,
                    "title": title,
                    "page": exp_p,
                    "printed_page": str(exp_p),
                    "anchor_verified": None,
                    "warning": None,
                }
                for lvl, title, exp_p, _act_p in actual_placements
            ],
        }
        outline_path.write_text(json.dumps(outline_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outline_bytes_before = outline_path.read_bytes()

        verify_out = tmp_path / "fulltree_verify.json"
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_path),
            "--outline",
            str(outline_path),
            "--local-window",
            "2",
            "--out",
            str(verify_out),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout

        # Zero mutation of outline.json on disk!
        assert outline_path.read_bytes() == outline_bytes_before

        stdout_sum = json.loads(proc.stdout)
        assert stdout_sum["status"] == "OK"
        assert stdout_sum["mode"] == "outline"
        assert stdout_sum["entries_checked"] == 32
        assert stdout_sum["exact_count"] == 25
        assert stdout_sum["shifted_count"] == 5
        assert stdout_sum["misplaced_count"] == 1
        assert stdout_sum["unmatched_count"] == 1
        assert abs(stdout_sum["verified_rate"] - round(25 / 32, 4)) < 1e-6
        assert abs(stdout_sum["locatable_rate"] - round(31 / 32, 4)) < 1e-6

        report = json.loads(verify_out.read_text(encoding="utf-8"))
        assert report["mode"] == "outline"
        assert report["local_window"] == 2
        assert len(report["entry_results"]) == 32
        assert len(report["anomalies"]) == 7  # 5 shifted + 1 misplaced + 1 unmatched

        # Verify every single entry keeps verbatim title and exact expected classification
        for idx, ((lvl, title, exp_p, act_p), res) in enumerate(zip(actual_placements, report["entry_results"])):
            assert res["index"] == idx
            assert res["level"] == lvl
            assert res["title"] == title
            assert res["expected_page"] == exp_p
            assert res["printed_page"] == str(exp_p)
            assert res["matched_page"] != 2  # Never self-matched leaderless ToC page 2!
            if act_p == 0:
                assert res["status"] == "unmatched"
                assert res["matched_page"] is None
                assert res["suggested_page"] is None
                assert res["drift"] is None
                assert res["warning"] is not None
            elif act_p == exp_p:
                assert res["status"] == "exact", f"Expected exact for {title}, got {res}"
                assert res["matched_page"] == act_p
                assert res["suggested_page"] is None
                assert res["drift"] == 0
                assert res["warning"] is None
            elif abs(act_p - exp_p) <= 2:
                assert res["status"] == "shifted", f"Expected shifted for {title}, got {res}"
                assert res["matched_page"] == act_p
                assert res["suggested_page"] == act_p
                assert res["drift"] == act_p - exp_p
                assert res["warning"] is not None
            else:
                assert res["status"] == "misplaced", f"Expected misplaced for {title}, got {res}"
                assert res["matched_page"] == act_p
                assert res["suggested_page"] == act_p
                assert res["drift"] == act_p - exp_p
                assert res["warning"] is not None

    def test_verify_anchors_xor_local_window_and_invalid_outline_return_exit_2_json(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        anchors_p = tmp_path / "a.json"
        anchors_p.write_text('[{"title": "Lời nói đầu", "printed_page": "ii"}]', encoding="utf-8")
        valid_outl = tmp_path / "valid_o.json"
        valid_outl.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Lời nói đầu", "page": 2}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        oob_outl = tmp_path / "oob_o.json"
        oob_outl.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Vượt biên", "page": 999}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cases = [
            # Missing both --anchors and --outline
            ["verify-anchors", "--pdf", str(pdf_front_toc_roman), "--out", str(tmp_path / "v1.json")],
            # Both --anchors and --outline provided simultaneously
            [
                "verify-anchors",
                "--pdf",
                str(pdf_front_toc_roman),
                "--anchors",
                str(anchors_p),
                "--outline",
                str(valid_outl),
                "--out",
                str(tmp_path / "v2.json"),
            ],
            # Negative --local-window
            [
                "verify-anchors",
                "--pdf",
                str(pdf_front_toc_roman),
                "--outline",
                str(valid_outl),
                "--local-window",
                "-1",
                "--out",
                str(tmp_path / "v3.json"),
            ],
            # Non-integer --local-window
            [
                "verify-anchors",
                "--pdf",
                str(pdf_front_toc_roman),
                "--outline",
                str(valid_outl),
                "--local-window",
                "abc",
                "--out",
                str(tmp_path / "v4.json"),
            ],
            # Out-of-bounds page in outline.json
            [
                "verify-anchors",
                "--pdf",
                str(pdf_front_toc_roman),
                "--outline",
                str(oob_outl),
                "--out",
                str(tmp_path / "v5.json"),
            ],
        ]
        for argv in cases:
            proc = _run_cli(*argv)
            assert proc.returncode == 2, f"Expected exit 2 for {argv}, got {proc.returncode}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
            assert "Traceback" not in proc.stderr
            payload = json.loads(proc.stdout)
            assert payload["status"] == "ERROR"
            assert payload["error_code"] == "INVALID_INPUT"
            assert payload["exit_code"] == 2


class TestV130OcrAtomicRetryAndStyledOutlineVerifyCompat:
    """T024 (US3 & US1/US2 compat / FR-010, FR-014, SC-004)."""

    def test_ocr_chunk_worker_atomic_write_and_partial_unlink_recover_transient_locks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os
        import time

        import ocr_chunk_worker

        sleeps: list[float] = []
        monkeypatch.setattr(time, "sleep", sleeps.append)

        # 1. _write_json_atomic recovers from 2 transient PermissionErrors with 0 stray .tmp.*
        real_replace = os.replace
        rep_calls = {"n": 0}

        def _flaky_replace(s, d):
            rep_calls["n"] += 1
            if rep_calls["n"] <= 2:
                raise PermissionError(13, "Transient cloud lock on checkpoint", d)
            return real_replace(s, d)

        monkeypatch.setattr(os, "replace", _flaky_replace)
        out_json = tmp_path / "checkpoint_retry.json"
        ocr_chunk_worker._write_json_atomic(out_json, {"chunk_index": 0, "ok": True})
        assert rep_calls["n"] == 3
        assert len(sleeps) == 2
        assert json.loads(out_json.read_text(encoding="utf-8"))["ok"] is True
        assert list(tmp_path.glob("*.tmp.*")) == []

        # Persistent lock on _write_json_atomic cleans stray .tmp.* before re-raising
        sleeps.clear()
        monkeypatch.setattr(os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "locked", d)))
        with pytest.raises(PermissionError):
            ocr_chunk_worker._write_json_atomic(tmp_path / "fail_atomic.json", {"ok": False})
        assert len(sleeps) == 5
        assert list(tmp_path.glob("*.tmp.*")) == []

        # 2. run_ocr_chunk partial_file cleanup tolerates transient PermissionError on os.unlink
        monkeypatch.setattr(os, "replace", real_replace)
        sleeps.clear()
        real_unlink = os.unlink
        unlink_calls = {"n": 0}

        def _flaky_unlink(p):
            if str(p).endswith(".partial.json"):
                unlink_calls["n"] += 1
                if unlink_calls["n"] <= 2:
                    raise PermissionError(13, "Transient AV lock on partial cleanup", p)
            return real_unlink(p)

        monkeypatch.setattr(os, "unlink", _flaky_unlink)

        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 112), False)
        pix.set_rect(pix.irect, (255, 255, 255))
        white_png = pix.tobytes("png")
        scan_pdf = tmp_path / "ocr_retry_2p.pdf"
        doc = pymupdf.open()
        for _ in range(2):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=white_png, keep_proportion=False)
        doc.save(str(scan_pdf))
        doc.close()

        cache_dir = tmp_path / "ocr_retry_cache"
        chunk_out = tmp_path / "ocr_retry_out.json"
        res = ocr_chunk_worker.run_ocr_chunk(
            pdf_path=scan_pdf,
            pages_spec="1-2",
            out_path=chunk_out,
            checkpoint_interval=1,
            cache_dir=cache_dir,
            ocr_fn=lambda img, band, p: [("Chương 1: Kiểm thử", 30.0, 50.0, 0.95)] if band == "top" and p == 1 else [],
        )
        assert res["start_page"] == 1
        assert unlink_calls["n"] == 3
        assert len(sleeps) == 2
        assert list(cache_dir.glob("*.partial.json")) == []

    def test_verify_outline_entries_compatible_with_styled_and_alphabetical_outlines(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "styled_az_verify_compat.pdf"
        doc = pymupdf.open()
        for p, heading in ((1, "Ba kích (rễ)"), (2, "Cam thảo (rễ và thân rễ)"), (3, "Đan sâm")):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 95), heading, fontsize=16, bold=True)
            _insert_vn_text(pg, (72, 200), f"Nội dung chuyên luận trang {p}.", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        styled_az_outline = tmp_path / "styled_az_outline.json"
        outline_data = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "ordering": "alphabetical",
            "entries": [
                {"level": 1, "title": "Ba kích (rễ)", "page": 1, "bold": True, "color": "#1E64C8"},
                {"level": 1, "title": "Cam thảo (rễ và thân rễ)", "page": 2, "italic": True},
                {"level": 1, "title": "Đan sâm", "page": 3, "color": [0.7, 0.2, 0.1]},
            ],
        }
        styled_az_outline.write_text(json.dumps(outline_data, ensure_ascii=False, indent=2), encoding="utf-8")
        before_bytes = styled_az_outline.read_bytes()

        out_verify = tmp_path / "styled_az_verify_report.json"
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_path),
            "--outline",
            str(styled_az_outline),
            "--out",
            str(out_verify),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert styled_az_outline.read_bytes() == before_bytes
        summary = json.loads(proc.stdout)
        assert summary["status"] == "OK"
        assert summary["entries_checked"] == 3
        assert summary["exact_count"] == 3
        assert summary["verified_rate"] == 1.0


class TestV140LazyAnchorsAndIndexedOutlineVerify:
    """T011 (US2 / FR-005, FR-006, FR-007, FR-015, SC-003)."""

    def test_verify_anchors_lazy_window_first_and_pass2_fallback(self, tmp_path: Path) -> None:
        from conftest import _insert_vn_text
        from _chunk_stitcher import verify_anchors

        pdf_path = tmp_path / "lazy_anchors_140p.pdf"
        doc = pymupdf.open()
        for i in range(1, 5):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Trang đầu sách {i}", fontsize=12)

        headings = {
            1: "Chương 1: Khởi nguồn dược liệu",
            55: "Chương 2: Phương pháp chiết xuất",
            120: "Chương 3: Kiểm nghiệm chất lượng",
        }
        # Physical pages 5..140 => printed 1..136 (offset +4)
        for printed in range(1, 137):
            pg = doc.new_page(width=595, height=842)
            if printed in headings:
                _insert_vn_text(pg, (72, 100), headings[printed], fontsize=16, bold=True)
            _insert_vn_text(pg, (72, 150), f"Nội dung thân bài trang in {printed}.", fontsize=11)
            _insert_vn_text(pg, (290, 805), str(printed), fontsize=10)
        doc.save(str(pdf_path))
        doc.close()

        # Pass 1 fast path: 3 anchors match strongly inside window=10 -> pages_extracted << 140
        anchors_near = [
            {"title": "Chương 1: Khởi nguồn dược liệu", "printed_page": "1"},
            {"title": "Chương 2: Phương pháp chiết xuất", "printed_page": "55"},
            {"title": "Chương 3: Kiểm nghiệm chất lượng", "printed_page": "120"},
        ]
        with pymupdf.open(str(pdf_path)) as d:
            calib_fast = verify_anchors(d, anchors_near, source_pdf=pdf_path, window=10)

        assert calib_fast["anchors_matched"] == 3
        assert calib_fast["verified_rate"] == 1.0
        assert calib_fast["lazy_fallback_triggered"] is False
        assert 0 < calib_fast["pages_extracted"] < 140
        assert [a["matched_page"] for a in calib_fast["anchor_results"]] == [5, 59, 124]
        assert calib_fast["segments"][0]["offset"] == 4

        # Pass 2 fallback: anchor printed_page missing -> expands to full book and still matches!
        anchors_missing_pr = [
            {"title": "Chương 1: Khởi nguồn dược liệu", "printed_page": ""},
            {"title": "Chương 2: Phương pháp chiết xuất", "printed_page": "55"},
        ]
        with pymupdf.open(str(pdf_path)) as d:
            calib_fb1 = verify_anchors(d, anchors_missing_pr, source_pdf=pdf_path, window=5)
        assert calib_fb1["lazy_fallback_triggered"] is True
        assert calib_fb1["pages_extracted"] == 140
        assert [a["matched_page"] for a in calib_fb1["anchor_results"]] == [5, 59]

        # Pass 2 fallback: anchor shifted outside small window=1 (offset is +4 > window=1)
        with pymupdf.open(str(pdf_path)) as d:
            calib_fb2 = verify_anchors(d, anchors_near, source_pdf=pdf_path, window=1)
        assert calib_fb2["lazy_fallback_triggered"] is True
        assert calib_fb2["pages_extracted"] == 140
        assert [a["matched_page"] for a in calib_fb2["anchor_results"]] == [5, 59, 124]

    def test_zero_image_copy_speedup_smoke_on_heavy_image_pages(self, tmp_path: Path) -> None:
        import time
        from conftest import _insert_vn_text
        from _vn_encoding import TEXT_DICT_NO_IMAGES_FLAGS

        # Generate a noisy RGB image so JPEG/pixmap copy work is non-trivial
        w, h = 900, 1200
        samples = bytearray((i * 37 + (i >> 3) * 17) & 0xFF for i in range(w * h * 3))
        pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(samples), False)
        img_bytes = pix.tobytes("jpeg", jpg_quality=85)

        pdf_path = tmp_path / "heavy_noise_img.pdf"
        doc = pymupdf.open()
        for idx in range(1, 5):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=img_bytes, keep_proportion=False)
            _insert_vn_text(pg, (72, 120), f"Chương {idx}: Kiểm tra tốc độ ảnh nền nặng", fontsize=16, bold=True)
        doc.save(str(pdf_path))
        doc.close()

        with pymupdf.open(str(pdf_path)) as d:
            # Warmup
            _ = d[0].get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)
            t0 = time.perf_counter()
            texts_no_img = [
                "".join(sp["text"] for b in pg.get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)["blocks"] if b.get("type") == 0 for ln in b["lines"] for sp in ln["spans"])
                for pg in d
            ]
            dt_no_img = time.perf_counter() - t0

            t1 = time.perf_counter()
            texts_with_img = [
                "".join(sp["text"] for b in pg.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT)["blocks"] if b.get("type") == 0 for ln in b["lines"] for sp in ln["spans"])
                for pg in d
            ]
            dt_with_img = time.perf_counter() - t1

        assert texts_no_img == texts_with_img
        assert dt_no_img < dt_with_img

    def test_indexed_identify_outline_toc_pages_and_verify_outline_parity(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text
        from _chunk_stitcher import _identify_outline_toc_pages, verify_outline_entries

        # Synthetic 30-page book with explicit ToC header (p.1), dense leaderless ToC (p.2),
        # and multi-heading body page (p.15) that MUST NOT be self-excluded.
        page_texts: dict[int, list[str]] = {
            1: ["MỤC LỤC", "Giới thiệu", "Phần I"],
            2: [
                "Chuyên luận cây Đinh lăng Việt Nam",
                "Chuyên luận cây Bách bộ vùng núi cao",
                "Chuyên luận cây Cam thảo dây ngọt",
                "Chuyên luận cây Tam thất hoang dã",
                "Chuyên luận cây Sâm Ngọc Linh quý",
            ],
            15: [
                "Chuyên luận cây Đinh lăng Việt Nam",
                "Chuyên luận cây Bách bộ vùng núi cao",
                "Chuyên luận cây Cam thảo dây ngọt",
            ],
        }
        entries = [
            {"level": 1, "title": "Mục lục", "page": 1},
            {"level": 1, "title": "Chuyên luận cây Đinh lăng Việt Nam", "page": 15},
            {"level": 1, "title": "Chuyên luận cây Bách bộ vùng núi cao", "page": 15},
            {"level": 1, "title": "Chuyên luận cây Cam thảo dây ngọt", "page": 15},
            {"level": 1, "title": "Chuyên luận cây Tam thất hoang dã", "page": 22},
            {"level": 1, "title": "Chuyên luận cây Sâm Ngọc Linh quý", "page": 28},
        ]
        toc_pages = _identify_outline_toc_pages(page_texts, entries, local_window=2)
        assert toc_pages == {1, 2}
        assert 15 not in toc_pages

        # End-to-end verify_outline_entries parity
        pdf_path = tmp_path / "indexed_outline_verify.pdf"
        doc = pymupdf.open()
        for p in range(1, 31):
            pg = doc.new_page(width=595, height=842)
            if p in page_texts:
                y = 100
                for line in page_texts[p]:
                    _insert_vn_text(pg, (72, y), line, fontsize=14, bold=True)
                    y += 28
            elif p == 22:
                _insert_vn_text(pg, (72, 100), "Chuyên luận cây Tam thất hoang dã", fontsize=14, bold=True)
            elif p == 28:
                _insert_vn_text(pg, (72, 100), "Chuyên luận cây Sâm Ngọc Linh quý", fontsize=14, bold=True)
            else:
                _insert_vn_text(pg, (72, 100), f"Trang nội dung {p}", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "entries": entries,
        }
        with pymupdf.open(str(pdf_path)) as d:
            rep = verify_outline_entries(d, outline_doc, source_pdf=pdf_path, local_window=2)
        assert rep["entries_checked"] == 6
        assert rep["exact_count"] == 6
        assert rep["verified_rate"] == 1.0

    def test_ocr_chunk_worker_caller_compatibility_with_v140_exports(
        self, tmp_path: Path
    ) -> None:
        import ocr_chunk_worker
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "ocr_worker_compat.pdf"
        doc = pymupdf.open()
        for i in range(1, 3):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Chương {i}: Kiểm thử tương thích OCR", fontsize=16, bold=True)
        doc.save(str(pdf_path))
        doc.close()

        def _stub_ocr(_png: bytes, band: str, pnum: int):
            if band == "top":
                return [(f"Chương {pnum}: Kiểm thử tương thích OCR", 24.0, 40.0, 0.96)]
            return [(str(pnum), 12.0, 10.0, 0.95)]

        out_json = tmp_path / "ocr_chunk_out.json"
        cache_dir = tmp_path / "ocr_cache"
        chunk = ocr_chunk_worker.run_ocr_chunk(
            pdf_path=pdf_path,
            pages_spec="1-2",
            out_path=out_json,
            cache_dir=cache_dir,
            ocr_fn=_stub_ocr,
        )
        assert out_json.is_file()
        assert chunk["source_mode"] == "ocr_heading_bands"
        assert len(chunk["candidates"]) >= 1

    def test_verify_anchors_roman_pass2_full_book_fallback_both_branches(
        self, tmp_path: Path
    ) -> None:
        """T032 (FR-006): Both Pass 2 branches of verify_anchors must fall back to all_pages
        for unmatched Roman anchors located beyond front_pages."""
        from conftest import _insert_vn_text
        from _chunk_stitcher import verify_anchors

        # Branch 1: large PDF (60p) so Pass 1 extracts < page_count; Roman anchor sits on p.45
        # (> max(30, 2 + window=5) == 30).
        pdf_large = tmp_path / "roman_fallback_branch1_60p.pdf"
        doc1 = pymupdf.open()
        for p in range(1, 61):
            pg = doc1.new_page(width=595, height=842)
            if p == 45:
                _insert_vn_text(pg, (72, 100), "Lời nói đầu đặc biệt bản mở rộng", fontsize=16, bold=True)
            elif p == 15:
                _insert_vn_text(pg, (72, 100), "Chương 1: Khởi đầu nội dung", fontsize=16, bold=True)
            else:
                _insert_vn_text(pg, (72, 100), f"Trang nội dung {p}", fontsize=11)
        doc1.save(str(pdf_large))
        doc1.close()

        anchors_b1 = [
            {"title": "Lời nói đầu đặc biệt bản mở rộng", "printed_page": "ii"},
            {"title": "Chương 1: Khởi đầu nội dung", "printed_page": "15"},
        ]
        with pymupdf.open(str(pdf_large)) as d1:
            calib_b1 = verify_anchors(d1, anchors_b1, source_pdf=pdf_large, window=5)
        assert calib_b1["lazy_fallback_triggered"] is True
        assert calib_b1["pages_extracted"] == 60
        assert calib_b1["anchors_matched"] == 2
        assert calib_b1["anchor_results"][0]["matched_page"] == 45
        assert calib_b1["anchor_results"][1]["matched_page"] == 15

        # Branch 2: small PDF (40p) with window=15 so Pass 1 ALREADY extracts all 40 pages
        # (arabic=25 with window=15 covers 1..40), while Roman front_pages is capped at 30.
        # Roman anchor sits on p.38 (> 30) and must be recovered by Branch 2 all_pages fallback.
        pdf_small = tmp_path / "roman_fallback_branch2_40p.pdf"
        doc2 = pymupdf.open()
        for p in range(1, 41):
            pg = doc2.new_page(width=595, height=842)
            if p == 38:
                _insert_vn_text(pg, (72, 100), "Lời tựa cuối sách đặc biệt", fontsize=16, bold=True)
            elif p == 25:
                _insert_vn_text(pg, (72, 100), "Chương 2: Thân bài trung tâm", fontsize=16, bold=True)
            else:
                _insert_vn_text(pg, (72, 100), f"Nội dung trang {p}", fontsize=11)
        doc2.save(str(pdf_small))
        doc2.close()

        anchors_b2 = [
            {"title": "Lời tựa cuối sách đặc biệt", "printed_page": "ii"},
            {"title": "Chương 2: Thân bài trung tâm", "printed_page": "25"},
        ]
        with pymupdf.open(str(pdf_small)) as d2:
            calib_b2 = verify_anchors(d2, anchors_b2, source_pdf=pdf_small, window=15)
        assert calib_b2["lazy_fallback_triggered"] is True
        assert calib_b2["pages_extracted"] == 40
        assert calib_b2["anchors_matched"] == 2
        assert calib_b2["anchor_results"][0]["matched_page"] == 38
        assert calib_b2["anchor_results"][1]["matched_page"] == 25

    def test_identify_outline_toc_pages_substring_fast_path_parity(self) -> None:
        """T033 (FR-007): Covering 4-gram index in _identify_outline_toc_pages must match
        brute-force _line_similarity substring matching for glued, truncated, and non-token lines
        without self-excluding multi-heading body pages."""
        from _chunk_stitcher import (
            _DOT_LEADER_RE,
            _TOC_HEADER_RE,
            _identify_outline_toc_pages,
            _line_similarity,
        )
        from _vn_encoding import clean_title, strip_vietnamese_diacritics

        def _bruteforce_toc_pages(page_texts, entries, local_window=2):
            far_margin = max(3, int(local_window))
            distinct = []
            seen = set()
            for entry in entries:
                ct = clean_title(str(entry.get("title", "")))
                if len(ct) < 4:
                    continue
                f = strip_vietnamese_diacritics(ct)
                if not f or f in seen:
                    continue
                seen.add(f)
                distinct.append((ct, int(entry.get("page", 1))))
            out = set()
            for pnum, lines in page_texts.items():
                if any(_TOC_HEADER_RE.match(ln) for ln in lines[:4]):
                    out.add(pnum)
                    continue
                if len(lines) >= 4 and sum(1 for ln in lines if _DOT_LEADER_RE.search(ln)) >= 3:
                    out.add(pnum)
                    continue
                if len(distinct) >= 3 and len(lines) >= 3:
                    top_lines = lines[:40]
                    matched_far = 0
                    for atitle, exp_pg in distinct:
                        if abs(exp_pg - pnum) <= far_margin:
                            continue
                        if any(_line_similarity(atitle, ln) >= 0.80 for ln in top_lines):
                            matched_far += 1
                            if matched_far >= 3:
                                out.add(pnum)
                                break
            return out

        entries = [
            {"level": 1, "title": "Kiến trúc", "page": 15},
            {"level": 1, "title": "Phân tích", "page": 22},
            {"level": 1, "title": "Định lượng", "page": 29},
            {"level": 1, "title": "Tổng quan", "page": 35},
        ]
        page_texts = {
            # Page 1: zero/low token overlap — glued edges + truncated line, ALL score 1.0 via substring
            1: [
                "xKien trucy",      # q_fold in c_fold (9/11 >= 0.55), 0 token overlap
                "Phan tic",         # c_fold in q_fold (8/9 >= 0.55), 1/2 < 0.6 token overlap
                "aDinh luong2",     # q_fold in c_fold (10/12 >= 0.55), 0 token overlap
                "Chú thích khác",
            ],
            # Page 2: only 2 matches (should NOT be marked as ToC)
            2: [
                "xKien trucy",
                "Phan tic",
                "Một dòng không liên quan",
            ],
            # Page 3: dot-leader line does NOT count toward substring matches
            3: [
                "xKien trucy ...... 15",
                "Phan tic",
                "aDinh luong2",
                "Trang bình thường",
            ],
            # Page 15: near body page for "Kiến trúc" (must NOT self-exclude)
            15: [
                "xKien trucy",
                "Phan tic",
                "aDinh luong2",
            ],
        }
        expected = _bruteforce_toc_pages(page_texts, entries, local_window=2)
        actual = _identify_outline_toc_pages(page_texts, entries, local_window=2)
        assert expected == {1}
        assert actual == expected
        assert 2 not in actual
        assert 3 not in actual
        assert 15 not in actual

        # Also cover a 4-token-zero/symbol-only line set
        sym_entries = [
            {"level": 1, "title": "####", "page": 10},
            {"level": 1, "title": "====", "page": 12},
            {"level": 1, "title": "++++", "page": 14},
        ]
        sym_pages = {1: ["####", "====", "++++", "note"]}
        assert _identify_outline_toc_pages(sym_pages, sym_entries) == _bruteforce_toc_pages(sym_pages, sym_entries) == {1}

    def test_verify_anchors_pass2_branch1_weak_decoy_recovers_outside_window(
        self, tmp_path: Path
    ) -> None:
        """T034 (FR-006): In Pass 2 Branch 1 (len(page_texts) < page_count), weak decoy hits
        (0.55 <= sim < 0.72) inside Pass 1's window must still fall back to all_pages so both
        Arabic and Roman anchors recover their true sim >= 0.72 headings outside the window."""
        from conftest import _insert_vn_text
        from _chunk_stitcher import _best_page_match, verify_anchors
        from _pdf_probe import _extract_decoded_fragments

        ar_title = "Chương 1: Phân tích hệ thống dữ liệu"
        ar_decoy = "Chương 1: Phân tích hệ thống (Lê Minh)"
        ro_title = "Lời nói đầu về phương pháp nghiên cứu"
        ro_decoy = "Lời nói đầu về phương pháp (Trần Văn B)"

        pdf_path = tmp_path / "pass2_branch1_weak_decoy_60p.pdf"
        doc = pymupdf.open()
        for p in range(1, 61):
            pg = doc.new_page(width=595, height=842)
            if p == 2:
                _insert_vn_text(pg, (72, 100), ro_decoy, fontsize=11)
            elif p == 15:
                _insert_vn_text(pg, (72, 100), ar_decoy, fontsize=11)
            elif p == 48:
                _insert_vn_text(pg, (72, 100), ar_title, fontsize=16, bold=True)
            elif p == 52:
                _insert_vn_text(pg, (72, 100), ro_title, fontsize=16, bold=True)
            else:
                _insert_vn_text(pg, (72, 100), f"Nội dung trang {p}", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        anchors = [
            {"title": ro_title, "printed_page": "ii"},
            {"title": ar_title, "printed_page": "15"},
        ]
        with pymupdf.open(str(pdf_path)) as d:
            # Confirm decoys genuinely land in 0.55 <= sim < 0.72 inside Pass 1's window
            frags_ro = _extract_decoded_fragments(d[1])
            frags_ar = _extract_decoded_fragments(d[14])
            mp_ro, sim_ro, _ = _best_page_match(
                ro_title,
                {2: [f["text"] for f in frags_ro]},
                set(),
                [2],
                preferred_page=2,
                page_frags={2: (842.0, frags_ro)},
                modal_body_size=11.0,
            )
            mp_ar, sim_ar, _ = _best_page_match(
                ar_title,
                {15: [f["text"] for f in frags_ar]},
                set(),
                [15],
                preferred_page=15,
                page_frags={15: (842.0, frags_ar)},
                modal_body_size=11.0,
            )
            assert mp_ro == 2 and 0.55 <= sim_ro < 0.72
            assert mp_ar == 15 and 0.55 <= sim_ar < 0.72

            calib = verify_anchors(d, anchors, source_pdf=pdf_path, window=5)

        assert calib["lazy_fallback_triggered"] is True
        assert calib["pages_extracted"] == 60
        assert calib["anchors_matched"] == 2
        ro_res, ar_res = calib["anchor_results"]
        assert ro_res["matched_page"] == 52
        assert ro_res["similarity"] >= 0.72
        assert ar_res["matched_page"] == 48
        assert ar_res["similarity"] >= 0.72


class TestV141GlobalInvertedIndexCachedCandidatesAndCatalogCore:
    """T007 (US2 / QA-025 / FR-004, FR-005, FR-006, FR-007, FR-010, FR-011, SC-002, SC-003, SC-004)."""

    def test_precomputed_page_candidates_cache_parity_and_high_dpi_wrap_scaling(self) -> None:
        from _chunk_stitcher import _best_page_match, _build_page_candidates_cache

        def _mk(text: str, x0: float, y0: float, x1: float, y1: float, sz: float, bold: bool = False) -> dict:
            return {
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                "text": text, "font_size": sz, "is_bold": bold, "dir": (1.0, 0.0),
            }

        # Page 1: standard 11pt with chrome header, 3-line wrapped heading, and 3-column table row
        # Page 2: high-DPI 1576x2050 page with 32pt wrapped heading whose line gap dy=42pt (>28pt old limit!)
        page_frags = {
            1: (
                842.0,
                [
                    _mk("Tiêu đề chạy lặp lại", 72.0, 30.0, 260.0, 40.0, 10.0, False),
                    _mk("Chương 1: Kiến trúc", 72.0, 90.0, 240.0, 106.0, 16.0, True),
                    _mk("Phân tán Đa tầng", 72.0, 112.0, 220.0, 128.0, 16.0, True),
                    _mk("trong Hệ thống Lớn", 72.0, 134.0, 230.0, 150.0, 16.0, True),
                    _mk("Cột A", 72.0, 300.0, 120.0, 312.0, 11.0, False),
                    _mk("Cột B", 220.0, 300.0, 270.0, 312.0, 11.0, False),
                    _mk("Cột C", 370.0, 300.0, 420.0, 312.0, 11.0, False),
                ],
            ),
            2: (
                2050.0,
                [
                    _mk("Chuyên luận Cây Bạch Truật", 120.0, 150.0, 720.0, 184.0, 32.0, True),
                    _mk("Vùng Núi Cao Miền Bắc", 120.0, 226.0, 680.0, 260.0, 32.0, True),
                    _mk("Việt Nam Cổ Truyền", 120.0, 302.0, 640.0, 336.0, 32.0, True),
                ],
            ),
        }
        page_texts = {
            pnum: [f["text"] for f in frags]
            for pnum, (_h, frags) in page_frags.items()
        }
        chrome_positions = {(1, 0)}

        cache = _build_page_candidates_cache(page_frags, chrome_positions)
        assert set(cache.keys()) == {1, 2}

        # Verify CachedPageHeadingCandidate 6-tuple invariants on page 1
        p1_cands = cache[1]
        assert any(
            txt == "Chương 1: Kiến trúc Phân tán Đa tầng trong Hệ thống Lớn"
            and pos_idx == 1
            and max_sz == 16.0
            and is_bld is True
            and is_ch is False
            and p_cnt == 0
            for (txt, pos_idx, max_sz, is_bld, is_ch, p_cnt) in p1_cands
        )
        assert any(txt == "Tiêu đề chạy lặp lại" and is_ch is True for (txt, _, _, _, is_ch, _) in p1_cands)
        assert any(txt == "Cột A" and p_cnt >= 2 for (txt, _, _, _, _, p_cnt) in p1_cands)

        # Verify font-scaled wrap join on high-DPI page 2 (dy = 42.0 <= max(28.0, 32.0*1.65) = 52.8)
        p2_texts = [c[0] for c in cache[2]]
        assert "Chuyên luận Cây Bạch Truật Vùng Núi Cao Miền Bắc" in p2_texts
        assert "Chuyên luận Cây Bạch Truật Vùng Núi Cao Miền Bắc Việt Nam Cổ Truyền" in p2_texts

        # Backward-compatible direct _best_page_match (without cache) == cached _best_page_match
        for query in (
            "Chương 1: Kiến trúc Phân tán Đa tầng trong Hệ thống Lớn",
            "Chuyên luận Cây Bạch Truật Vùng Núi Cao Miền Bắc Việt Nam Cổ Truyền",
        ):
            direct_res = _best_page_match(
                query,
                page_texts,
                set(),
                [1, 2],
                page_frags=page_frags,
                chrome_positions=chrome_positions,
                modal_body_size=11.0,
            )
            cached_res = _best_page_match(
                query,
                page_texts,
                set(),
                [1, 2],
                page_frags=page_frags,
                chrome_positions=chrome_positions,
                modal_body_size=11.0,
                page_cands_cache=cache,
            )
            assert direct_res == cached_res
            assert cached_res[0] is not None

    def test_global_inverted_index_rest_pages_acceleration_distant_305_to_1305_and_small_book_fallback(
        self, tmp_path: Path
    ) -> None:
        import time

        from _chunk_stitcher import (
            _best_page_match,
            _build_outline_page_search_index,
            _build_page_candidates_cache,
            _covering_fourgrams,
            _select_indexed_rest_pages,
            verify_outline_entries,
        )
        from conftest import _insert_vn_text

        # Unit check on shared _covering_fourgrams
        grams = _covering_fourgrams("bach truat rung")
        assert len(grams) >= 2 and all(len(g) == 4 for g in grams)

        # Build a 1,350-page synthetic book with fast filler pages and Vietnamese monograph targets
        # - 1,300+ exact pages (plus 2,000+ total entries via 2 entries per page on subset)
        # - >= 15 completely absent/missed entries to stress rest_pages fallback
        # - 10 synthetic structural wrappers (Trang bìa, Vần M..Y)
        # - 2 distant misplaced monographs:
        #     (a) 305 -> 1305 (exact heading on p.1305, expected p.305 -> drift +1000)
        #     (b) 867 -> 125  (catalog-prefixed title, body on p.125 omits prefix -> drift -742)
        total_pages = 1350
        pdf_path = tmp_path / "large_1350p_dictionary.pdf"
        doc = pymupdf.open()
        for p in range(1, total_pages + 1):
            pg = doc.new_page(width=595, height=842)
            if p == 1305:
                _insert_vn_text(pg, (72, 95), "305. Cây Bạch Truật Rừng Đặc Hữu", fontsize=16, bold=True)
                pg.insert_text((72, 140), f"Monograph {p} body text.", fontname="helv", fontsize=11)
            elif p == 125:
                _insert_vn_text(pg, (72, 95), "Cây Hoàng Liên Gai Quý Hiếm", fontsize=16, bold=True)
                pg.insert_text((72, 140), f"Monograph {p} body text.", fontname="helv", fontsize=11)
            elif p == 1:
                pg.insert_text((72, 95), "Tu dien Cay thuoc Tap 2", fontname="helv", fontsize=18)
            else:
                pg.insert_text((72, 95), f"Muc {p} Chuyen luan duoc lieu {p}", fontname="helv", fontsize=15)
                pg.insert_text((72, 140), f"Body content line on page {p}.", fontname="helv", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        # Construct 2,010-entry outline matching realistic TC-05 scale
        entries: list[dict] = [
            {"level": 1, "title": "Trang bìa", "page": 1},
            {"level": 1, "title": "Vần M", "page": 10},
            {"level": 1, "title": "Vần N", "page": 200},
            {"level": 1, "title": "Vần O, Ô, Ơ", "page": 400},
            {"level": 1, "title": "Vần P", "page": 600},
            {"level": 1, "title": "Vần Q", "page": 800},
            {"level": 1, "title": "Vần R", "page": 900},
            {"level": 1, "title": "Vần S", "page": 1000},
            {"level": 1, "title": "Vần T", "page": 1100},
            {"level": 1, "title": "Vần Y", "page": 1300},
        ]
        # 2 distant misplaced entries
        entries.append({"level": 2, "title": "305. Cây Bạch Truật Rừng Đặc Hữu", "page": 305})
        entries.append({"level": 2, "title": "867. Cây Hoàng Liên Gai Quý Hiếm", "page": 867})
        # 18 genuinely missed entries (forces 18 global rest_pages lookups!)
        for m in range(1, 19):
            entries.append({"level": 2, "title": f"Mục không tồn tại đặc biệt số {m} xyzq", "page": 20 + m * 50})
        # Fill up to 2,010 entries referencing real body pages
        for p in range(2, total_pages + 1):
            if p in (125, 1305):
                continue
            entries.append({"level": 2, "title": f"Muc {p} Chuyen luan duoc lieu {p}", "page": p})
        # Duplicate a subset to reach >= 2,000 entries total
        for p in range(2, 690):
            if p in (125, 1305):
                continue
            entries.append({"level": 2, "title": f"Muc {p} Chuyen luan duoc lieu {p}", "page": p})
        assert len(entries) >= 2000

        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": entries,
        }

        with pymupdf.open(str(pdf_path)) as d:
            t0 = time.perf_counter()
            report = verify_outline_entries(d, outline_doc, source_pdf=pdf_path, local_window=2, wide_window=25)
            elapsed = time.perf_counter() - t0

        assert elapsed < 10.0, f"verify_outline_entries took {elapsed:.2f}s (must be < 10s)"
        assert report["entries_checked"] == len(entries)

        by_title = {r["title"]: r for r in report["entry_results"]}
        # Distant 305 -> 1305 and 867 -> 125 MUST be caught with 100% recall!
        r305 = by_title["305. Cây Bạch Truật Rừng Đặc Hữu"]
        assert r305["status"] == "misplaced"
        assert r305["matched_page"] == 1305
        assert r305["suggested_page"] == 1305
        assert r305["drift"] == 1000

        r867 = by_title["867. Cây Hoàng Liên Gai Quý Hiếm"]
        assert r867["status"] == "misplaced"
        assert r867["matched_page"] == 125
        assert r867["suggested_page"] == 125
        assert r867["drift"] == -742

        # All synthetic structural wrappers MUST be unmatched (zero false misplaced)
        for wrapper in ("Trang bìa", "Vần M", "Vần O, Ô, Ơ", "Vần Y"):
            assert by_title[wrapper]["status"] == "unmatched"
            assert by_title[wrapper]["matched_page"] is None

        # Direct per-miss latency benchmark (< 25 ms per miss on 1,350-page index)
        page_texts_bench = {p: [f"Muc {p} Chuyen luan duoc lieu {p}"] for p in range(1, total_pages + 1)}
        page_texts_bench[1305] = ["305. Cây Bạch Truật Rừng Đặc Hữu"]
        page_frags_bench = {
            p: (
                842.0,
                [
                    {
                        "x0": 72.0, "y0": 95.0, "x1": 360.0, "y1": 111.0,
                        "text": page_texts_bench[p][0], "font_size": 15.0, "is_bold": True, "dir": (1.0, 0.0),
                    }
                ],
            )
            for p in range(1, total_pages + 1)
        }
        cands_cache = _build_page_candidates_cache(page_frags_bench, set())
        search_idx = _build_outline_page_search_index(cands_cache, page_texts_bench)
        assert search_idx["top_k_limit"] == 25

        miss_queries = [f"Chuyên luận dược liệu không có số {k} zzz" for k in range(20)]
        t_miss0 = time.perf_counter()
        for q in miss_queries:
            rest = _select_indexed_rest_pages([q], search_idx, set(range(1, 52)), total_pages)
            assert len(rest) <= 25
            _best_page_match(
                q,
                page_texts_bench,
                set(),
                rest,
                page_frags=page_frags_bench,
                chrome_positions=set(),
                modal_body_size=11.0,
                page_cands_cache=cands_cache,
            )
        avg_miss_ms = (time.perf_counter() - t_miss0) * 1000.0 / len(miss_queries)
        assert avg_miss_ms < 25.0, f"Per-miss rest_pages latency was {avg_miss_ms:.2f} ms (must be < 25 ms)"

        # Empty-index safety fallback: small book (<= 40p) falls back to remaining unsearched pages;
        # large book (> 40p) returns [] when index has zero hits
        small_texts = {p: [f"Trang {p}"] for p in range(1, 36)}
        small_idx = _build_outline_page_search_index({}, small_texts)
        fb_small = _select_indexed_rest_pages(["qqqqq_no_hit"], small_idx, {1, 2, 3}, 35)
        assert fb_small == list(range(4, 36))
        fb_large = _select_indexed_rest_pages(["qqqqq_no_hit"], search_idx, {1, 2, 3}, total_pages)
        assert fb_large == []

    def test_synthetic_structural_wrappers_skip_global_scan_and_zero_false_misplaced(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import _chunk_stitcher
        from conftest import _insert_vn_text

        decoy_pages = {
            51: "Trang bìa",
            52: "Bìa trước",
            53: "Bìa sau",
            54: "Cover",
            55: "Vần M",
            56: "Vần O, Ô, Ơ",
            57: "Vần Y",
        }
        pdf_path = tmp_path / "synthetic_wrappers_60p.pdf"
        doc = pymupdf.open()
        for p in range(1, 61):
            pg = doc.new_page(width=595, height=842)
            if p in decoy_pages:
                # 1 decoy per page so none of pages 51..57 are excluded as leaderless ToC pages
                _insert_vn_text(pg, (72, 90), decoy_pages[p], fontsize=16, bold=True)
            else:
                _insert_vn_text(pg, (72, 100), f"Nội dung thân bài trang {p}", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        wrapper_titles = [
            "Trang bìa",
            "Bìa trước",
            "Bìa sau",
            "Bìa lót",
            "Cover",
            "Front Cover",
            "Back Cover",
            "Vần M",
            "Vần O, Ô, Ơ",
            "Vần Y",
        ]
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": [{"level": 1, "title": t, "page": i + 1} for i, t in enumerate(wrapper_titles)],
        }

        observed_calls: dict[str, list[list[int]]] = {}
        orig_best = _chunk_stitcher._best_page_match

        def _spy_best(title, page_texts, toc_pages, candidate_pages, **kwargs):
            observed_calls.setdefault(title, []).append(list(candidate_pages))
            return orig_best(title, page_texts, toc_pages, candidate_pages, **kwargs)

        monkeypatch.setattr(_chunk_stitcher, "_best_page_match", _spy_best)

        with pymupdf.open(str(pdf_path)) as d:
            report = _chunk_stitcher.verify_outline_entries(
                d, outline_doc, source_pdf=pdf_path, local_window=2, wide_window=25
            )

        assert report["unmatched_count"] == len(wrapper_titles)
        assert report["misplaced_count"] == 0
        for res in report["entry_results"]:
            assert res["status"] == "unmatched"
            assert res["matched_page"] is None
            # Each synthetic structural wrapper MUST ONLY invoke _best_page_match once (local_window only!)
            assert len(observed_calls[res["title"]]) == 1
            assert 55 not in observed_calls[res["title"]][0]

    def test_catalog_prefix_core_matching_short_corroboration_prose_rejection_and_tone_ocr_drift(
        self, tmp_path: Path
    ) -> None:
        from _chunk_stitcher import verify_outline_entries
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "catalog_core_matching.pdf"
        doc = pymupdf.open()

        # Page 1: bold large display heading "Và (Cây)" (corroborated short core!) + prose
        p1 = doc.new_page(width=595, height=842)
        _insert_vn_text(p1, (72, 95), "Và (Cây)", fontsize=16, bold=True)
        for row in range(6):
            _insert_vn_text(p1, (72, 160 + row * 22), f"Thân bài mô tả dược liệu và công dụng dòng {row + 1}.", fontsize=11)

        # Page 2: bold large display heading "Mí" (corroborated!) + prose
        p2 = doc.new_page(width=595, height=842)
        _insert_vn_text(p2, (72, 95), "Mí", fontsize=16, bold=True)
        for row in range(6):
            _insert_vn_text(p2, (72, 160 + row * 22), f"Thân bài mô tả chi tiết cây thuốc dòng {row + 1}.", fontsize=11)

        # Page 3: standalone exact line "Vả" at top of page (regular 11pt, exact line match c_fold == q_fold)
        p3 = doc.new_page(width=595, height=842)
        _insert_vn_text(p3, (72, 95), "Vả", fontsize=11, bold=False)
        for row in range(6):
            _insert_vn_text(p3, (72, 160 + row * 22), f"Nội dung mô tả cây thuốc dòng {row + 1}.", fontsize=11)

        # Page 4: OCR tone-drifted heading "TỈNH HOA ĐẸP" (body omits "401. ")
        p4 = doc.new_page(width=595, height=842)
        _insert_vn_text(p4, (72, 95), "TỈNH HOA ĐẸP", fontsize=16, bold=True)
        for row in range(6):
            _insert_vn_text(p4, (72, 160 + row * 22), f"Nội dung mô tả thảo dược dòng {row + 1}.", fontsize=11)

        # Page 5: catalog prefixes with hyphen / parenthesis separators where body omits prefix
        p5 = doc.new_page(width=595, height=842)
        _insert_vn_text(p5, (72, 95), "Cam thảo dây", fontsize=15, bold=True)
        _insert_vn_text(p5, (72, 240), "Đương quy nam", fontsize=15, bold=True)
        for row in range(5):
            _insert_vn_text(p5, (72, 320 + row * 22), f"Thân bài mô tả công dụng dòng {row + 1}.", fontsize=11)

        doc.save(str(pdf_path))
        doc.close()

        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": [
                {"level": 1, "title": "1. Và", "page": 1},
                {"level": 1, "title": "145. Mí", "page": 2},
                {"level": 1, "title": "2. Vả", "page": 3},
                {"level": 1, "title": "401. Tinh hoa đẹp", "page": 4},
                {"level": 1, "title": "12- Cam thảo dây", "page": 5},
                {"level": 1, "title": "18) Đương quy nam", "page": 5},
            ],
        }
        with pymupdf.open(str(pdf_path)) as d:
            report = verify_outline_entries(d, outline_doc, source_pdf=pdf_path, local_window=0, wide_window=2)

        res_by_title = {r["title"]: r for r in report["entry_results"]}
        assert res_by_title["1. Và"]["status"] == "exact"
        assert res_by_title["1. Và"]["matched_page"] == 1
        assert res_by_title["145. Mí"]["status"] == "exact"
        assert res_by_title["145. Mí"]["matched_page"] == 2
        assert res_by_title["2. Vả"]["status"] == "exact"
        assert res_by_title["2. Vả"]["matched_page"] == 3
        assert res_by_title["401. Tinh hoa đẹp"]["status"] == "exact"
        assert res_by_title["401. Tinh hoa đẹp"]["matched_page"] == 4
        assert res_by_title["12- Cam thảo dây"]["status"] == "exact"
        assert res_by_title["18) Đương quy nam"]["status"] == "exact"

        # Isolated prose-only PDF: common word "và" in long prose (even at top) AND in short mid-page
        # unbolded prose (pos_idx >= 5) MUST be rejected by short-core heading corroboration!
        prose_pdf = tmp_path / "prose_only_short_core_rejection.pdf"
        dp = pymupdf.open()
        pp = dp.new_page(width=595, height=842)
        for row in range(6):
            _insert_vn_text(
                pp,
                (72, 110 + row * 24),
                "Nghiên cứu chiết xuất và kiểm nghiệm dược liệu cổ truyền vùng núi cao.",
                fontsize=11,
            )
        # pos_idx == 6 (>= 5), regular 11pt, short 3-word non-exact line containing "và"
        _insert_vn_text(pp, (72, 270), "và các loài", fontsize=11, bold=False)
        dp.save(str(prose_pdf))
        dp.close()

        prose_outline = {
            "schema_version": "1.0",
            "source_pdf": str(prose_pdf),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": [{"level": 1, "title": "1. Và", "page": 1}],
        }
        with pymupdf.open(str(prose_pdf)) as d:
            prose_rep = verify_outline_entries(d, prose_outline, source_pdf=prose_pdf, local_window=0, wide_window=2)
        assert prose_rep["entry_results"][0]["status"] == "unmatched"
        assert prose_rep["entry_results"][0]["matched_page"] is None



