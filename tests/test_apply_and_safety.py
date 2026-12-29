"""Integration tests for verify-anchors, atomic apply, safe /PageMode, rotated/cropped
zoom==0, and offline pypdf cross-reader verification (T013).
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

import pymupdf
import pypdf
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


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _flatten_pypdf_outline(reader: pypdf.PdfReader, items=None, level: int = 1):
    if items is None:
        items = reader.outline
    out = []
    for item in items:
        if isinstance(item, list):
            out.extend(_flatten_pypdf_outline(reader, item, level + 1))
        else:
            page_num = reader.get_destination_page_number(item) + 1
            out.append((level, item.title, page_num))
    return out


class TestVerifyAnchorsUs1:
    def test_roman_and_arabic_offset_calibration(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        anchors_file = tmp_path / "anchors.json"
        calib_file = tmp_path / "calibration.json"
        anchors_file.write_text(
            json.dumps(
                [
                    {"title": "Lời nói đầu", "printed_page": "ii", "expected_level": 1},
                    {"title": "Chương 1: Tổng quan về Kiến trúc", "printed_page": "1", "expected_level": 1},
                    {"title": "Chương 2: Thiết kế Hệ thống", "printed_page": "6", "expected_level": 1},
                    {"title": "Chương 3: Triển khai và Kiểm thử", "printed_page": "11", "expected_level": 1},
                    {"title": "Phụ lục A: Biểu mẫu tham chiếu", "printed_page": "15", "expected_level": 1},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_front_toc_roman),
            "--anchors",
            str(anchors_file),
            "--out",
            str(calib_file),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        calib = json.loads(calib_file.read_text(encoding="utf-8"))
        assert calib["anchors_checked"] == 5
        assert calib["anchors_matched"] == 5
        assert calib["verified_rate"] >= 0.95
        assert calib["monotonic_rate"] == 1.0
        assert calib["anomalies"] == []

        modes = {seg["mode"] for seg in calib["segments"]}
        assert "roman" in modes
        assert "constant" in modes
        const_seg = next(seg for seg in calib["segments"] if seg["mode"] == "constant")
        assert const_seg["offset"] == 4


class TestApplyAtomicAndCrossReader:
    def test_non_destructive_apply_and_pypdf_cross_check(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        src_sha_before = _sha256(pdf_front_toc_roman)
        outline_path = tmp_path / "outline.json"
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_front_toc_roman),
            "source_sha256": src_sha_before,
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "legal_budget_capped": False,
            "one_shot_eligible": True,
            "entries": [
                {"level": 1, "title": "Lời nói đầu", "page": 2, "printed_page": "ii", "anchor_verified": True, "warning": None},
                {"level": 1, "title": "Chương 1: Tổng quan về Kiến trúc", "page": 5, "printed_page": "1", "anchor_verified": True, "warning": None},
                {"level": 2, "title": "1.1 Khái niệm cơ bản", "page": 6, "printed_page": "2", "anchor_verified": True, "warning": None},
                {"level": 2, "title": "1.2 Mô hình UBND và chuẩn CNTT", "page": 8, "printed_page": "4", "anchor_verified": True, "warning": None},
                {"level": 1, "title": "Chương 2: Thiết kế Hệ thống", "page": 10, "printed_page": "6", "anchor_verified": True, "warning": None},
                {"level": 1, "title": "Chương 3: Triển khai và Kiểm thử", "page": 15, "printed_page": "11", "anchor_verified": True, "warning": None},
                {"level": 1, "title": "Phụ lục A: Biểu mẫu tham chiếu", "page": 19, "printed_page": "15", "anchor_verified": True, "warning": None},
            ],
        }
        outline_path.write_text(json.dumps(outline_doc, ensure_ascii=False), encoding="utf-8")

        proc = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_path))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        receipt = json.loads(proc.stdout)

        assert receipt["status"] == "PASS"
        assert receipt["source_untouched"] is True
        assert _sha256(pdf_front_toc_roman) == src_sha_before
        out_pdf = Path(receipt["output_pdf"])
        assert out_pdf.name == f"{pdf_front_toc_roman.stem}_bookmarked.pdf"
        assert out_pdf.exists()
        assert receipt["page_count_before"] == 20
        assert receipt["page_count_after"] == 20
        assert receipt["expected_bookmark_count"] == 7
        assert receipt["actual_bookmark_count"] == 7
        assert receipt["max_depth"] == 2
        assert receipt["page_mode_applied"] == "UseOutlines"
        assert receipt["nfc_clean"] is True
        assert receipt["bounds_valid"] is True
        assert receipt["zoom_inherit_valid"] is True

        # Offline cross-reader check using pypdf
        reader = pypdf.PdfReader(str(out_pdf))
        assert len(reader.pages) == 20
        flat = _flatten_pypdf_outline(reader)
        assert flat == [
            (1, "Lời nói đầu", 2),
            (1, "Chương 1: Tổng quan về Kiến trúc", 5),
            (2, "1.1 Khái niệm cơ bản", 6),
            (2, "1.2 Mô hình UBND và chuẩn CNTT", 8),
            (1, "Chương 2: Thiết kế Hệ thống", 10),
            (1, "Chương 3: Triển khai và Kiểm thử", 15),
            (1, "Phụ lục A: Biểu mẫu tham chiếu", 19),
        ]
        for _, title, _ in flat:
            assert unicodedata.is_normalized("NFC", title)

    def test_preserves_fullscreen_pagemode_and_respects_no_open_panel(
        self, pdf_fullscreen: Path, tmp_path: Path
    ) -> None:
        outline_path = tmp_path / "outline_fs.json"
        outline_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_fullscreen),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Slide 1", "page": 1},
                        {"level": 1, "title": "Slide 3", "page": 3},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli("apply", "--pdf", str(pdf_fullscreen), "--outline", str(outline_path))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        receipt = json.loads(proc.stdout)
        assert receipt["status"] == "PASS"
        assert receipt["page_mode_applied"] == "FullScreen"

    def test_rotated_and_cropped_pages_preserve_zoom_zero(
        self, pdf_rotated_cropped: Path, tmp_path: Path
    ) -> None:
        outline_path = tmp_path / "outline_rot.json"
        outline_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_rotated_cropped),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": f"Chương {i}: Trang xoay", "page": i}
                        for i in range(1, 7)
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli("apply", "--pdf", str(pdf_rotated_cropped), "--outline", str(outline_path))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        receipt = json.loads(proc.stdout)
        assert receipt["status"] == "PASS"
        assert receipt["zoom_inherit_valid"] is True

        out_pdf = Path(receipt["output_pdf"])
        with pymupdf.open(str(out_pdf)) as doc:
            for item in doc.get_toc(simple=False):
                dest = item[3]
                assert dest.get("zoom", 0.0) == 0.0
        reader = pypdf.PdfReader(str(out_pdf))
        flat = _flatten_pypdf_outline(reader)
        assert [p for _, _, p in flat] == [1, 2, 3, 4, 5, 6]


class TestExistingTocModesAndOneTurnRefinement:
    def test_existing_toc_audit_classifications(
        self,
        pdf_front_toc_roman: Path,
        pdf_existing_healthy_toc: Path,
        pdf_existing_flat_toc: Path,
        pdf_existing_broken_toc: Path,
        tmp_path: Path,
    ) -> None:
        cases = [
            (pdf_front_toc_roman, "empty", True),
            (pdf_existing_healthy_toc, "healthy", False),
            (pdf_existing_flat_toc, "flat", False),
            (pdf_existing_broken_toc, "broken", False),
        ]
        for idx, (pdf_p, expected_status, expected_oneshot) in enumerate(cases):
            out_json = tmp_path / f"probe_exist_{idx}.json"
            proc = _run_cli("probe", "--pdf", str(pdf_p), "--out", str(out_json))
            assert proc.returncode == 0, proc.stderr + proc.stdout
            manifest = json.loads(out_json.read_text(encoding="utf-8"))
            assert manifest["existing_toc"]["status"] == expected_status
            assert manifest["one_shot_eligible"] is expected_oneshot

    def test_apply_modes_replace_append_merge(
        self, pdf_existing_healthy_toc: Path, tmp_path: Path
    ) -> None:
        outline_path = tmp_path / "outline_mod.json"
        outline_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_existing_healthy_toc),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Phụ lục Bổ sung", "page": 10},
                        {"level": 1, "title": "Chương 1: Mở đầu", "page": 1},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # replace -> 2 entries
        out_rep = tmp_path / "out_replace.pdf"
        p_rep = _run_cli("apply", "--pdf", str(pdf_existing_healthy_toc), "--outline", str(outline_path), "--out", str(out_rep), "--mode", "replace")
        assert p_rep.returncode == 0, p_rep.stderr + p_rep.stdout
        r_rep = json.loads(p_rep.stdout)
        assert r_rep["actual_bookmark_count"] == 2
        assert any("thay thế" in w.lower() for w in r_rep["warnings"])

        # append -> 6 existing + 2 new = 8 entries
        out_app = tmp_path / "out_append.pdf"
        p_app = _run_cli("apply", "--pdf", str(pdf_existing_healthy_toc), "--outline", str(outline_path), "--out", str(out_app), "--mode", "append")
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout
        r_app = json.loads(p_app.stdout)
        assert r_app["actual_bookmark_count"] == 8

        # merge -> 6 existing + 1 unique new ("Chương 1: Mở đầu" at p.1 deduped) = 7 entries
        out_mrg = tmp_path / "out_merge.pdf"
        p_mrg = _run_cli("apply", "--pdf", str(pdf_existing_healthy_toc), "--outline", str(outline_path), "--out", str(out_mrg), "--mode", "merge")
        assert p_mrg.returncode == 0, p_mrg.stderr + p_mrg.stdout
        r_mrg = json.loads(p_mrg.stdout)
        assert r_mrg["actual_bookmark_count"] == 7

    def test_if_exists_policies_and_one_turn_refinement_from_untouched_source(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from vpdf_bookmark import get_temp_root

        src_sha = _sha256(pdf_front_toc_roman)
        outline_v1 = tmp_path / "outline_v1.json"
        outline_v1.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Chương 1: Tổng quan", "page": 5},
                        {"level": 2, "title": "1.1 Chi tiết", "page": 6},
                        {"level": 3, "title": "1.1.1 Rất chi tiết", "page": 7},
                        {"level": 1, "title": "Chương 2: Thiết kế", "page": 10},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Turn 1: default produces <stem>_bookmarked.pdf
        p1 = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_v1))
        assert p1.returncode == 0, p1.stderr + p1.stdout
        r1 = json.loads(p1.stdout)
        first_out = Path(r1["output_pdf"])
        assert first_out.name == f"{pdf_front_toc_roman.stem}_bookmarked.pdf"
        assert r1["actual_bookmark_count"] == 4

        # Verify session outline persisted in <temp_root>\<sha256_8>\outline.json
        sess_outline = get_temp_root() / src_sha[:8] / "outline.json"
        assert sess_outline.exists()

        # Default --if-exists suffix creates non-clobbering _bookmarked_2.pdf
        p_suf = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_v1))
        assert p_suf.returncode == 0
        r_suf = json.loads(p_suf.stdout)
        assert Path(r_suf["output_pdf"]).name == f"{pdf_front_toc_roman.stem}_bookmarked_2.pdf"

        # --if-exists error refuses to overwrite existing output
        p_err = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_v1),
            "--if-exists",
            "error",
        )
        assert p_err.returncode == 2

        # 1-turn follow-up refinement: mutate session outline & re-apply from UNTOUCHED original with --if-exists overwrite --max-depth 2
        sess_data = json.loads(sess_outline.read_text(encoding="utf-8"))
        sess_data["entries"][-1]["page"] = 11  # Move Chương 2 from p.10 to p.11
        sess_outline.write_text(json.dumps(sess_data, ensure_ascii=False), encoding="utf-8")

        p2 = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(sess_outline),
            "--if-exists",
            "overwrite",
            "--max-depth",
            "2",
        )
        assert p2.returncode == 0, p2.stderr + p2.stdout
        r2 = json.loads(p2.stdout)
        assert Path(r2["output_pdf"]) == first_out  # No _v2/_v3 sprawl!
        assert r2["source_untouched"] is True
        assert _sha256(pdf_front_toc_roman) == src_sha
        assert r2["actual_bookmark_count"] == 3  # Level 3 dropped by --max-depth 2
        with pymupdf.open(str(first_out)) as doc:
            toc = doc.get_toc()
            assert toc[-1] == [1, "Chương 2: Thiết kế", 11]


class TestSafetyGatesUs4:
    def test_three_layer_signature_detection_and_hard_stop(
        self,
        pdf_signed_sigflags: Path,
        pdf_signed_widget: Path,
        pdf_signed_xref: Path,
        tmp_path: Path,
    ) -> None:
        for idx, (signed_pdf, layer_key) in enumerate(
            [
                (pdf_signed_sigflags, "sigflags"),
                (pdf_signed_widget, "signed_widget_count"),
                (pdf_signed_xref, "sig_xref_count"),
            ]
        ):
            probe_out = tmp_path / f"probe_sig_{idx}.json"
            p_pr = _run_cli("probe", "--pdf", str(signed_pdf), "--out", str(probe_out))
            assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
            manifest = json.loads(probe_out.read_text(encoding="utf-8"))
            assert manifest["signature_audit"]["has_signature"] is True
            assert manifest["signature_audit"][layer_key] > 0
            assert manifest["one_shot_eligible"] is False

            outline_p = tmp_path / f"outline_sig_{idx}.json"
            outline_p.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "source_pdf": str(signed_pdf),
                        "extraction_tier": "custom",
                        "chunked": False,
                        "confidence": "high",
                        "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            # Without --allow-signed -> Exit Code 4, NO output created
            p_block = _run_cli("apply", "--pdf", str(signed_pdf), "--outline", str(outline_p))
            assert p_block.returncode == 4
            err = json.loads(p_block.stdout)
            assert err["error_code"] == "SIGNATURE_CONSENT_REQUIRED"
            assert not signed_pdf.with_name(f"{signed_pdf.stem}_bookmarked.pdf").exists()

            # --in-place --allow-signed STILL refused with Exit Code 4!
            sha_before = _sha256(signed_pdf)
            p_inplace = _run_cli(
                "apply",
                "--pdf",
                str(signed_pdf),
                "--outline",
                str(outline_p),
                "--in-place",
                "--allow-signed",
            )
            assert p_inplace.returncode == 4
            assert _sha256(signed_pdf) == sha_before

            # Copy with --allow-signed succeeds, leaves original untouched, logs warning
            p_copy = _run_cli(
                "apply",
                "--pdf",
                str(signed_pdf),
                "--outline",
                str(outline_p),
                "--allow-signed",
            )
            assert p_copy.returncode == 0, p_copy.stderr + p_copy.stdout
            rcpt = json.loads(p_copy.stdout)
            assert rcpt["status"] == "PASS"
            assert rcpt["source_untouched"] is True
            assert _sha256(signed_pdf) == sha_before
            assert any("chữ ký số" in w.lower() for w in rcpt["warnings"])

    def test_password_and_owner_permission_gates_with_zero_password_logging(
        self,
        pdf_password_locked: Path,
        pdf_owner_restricted: Path,
        tmp_path: Path,
    ) -> None:
        import os

        # 1. Password-locked without password -> Exit Code 3
        p_nopw = _run_cli("probe", "--pdf", str(pdf_password_locked), "--out", str(tmp_path / "p_nopw.json"))
        assert p_nopw.returncode == 3
        assert json.loads(p_nopw.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"

        # 2. Password-locked WITH env var -> Exit Code 0, sticky needs_pass handled, ZERO password leaked
        env = dict(os.environ)
        env["VPDF_TEST_PW"] = "secret123"
        p_auth = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "probe",
                "--pdf",
                str(pdf_password_locked),
                "--out",
                str(tmp_path / "p_auth.json"),
                "--password-env",
                "VPDF_TEST_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_auth.returncode == 0, p_auth.stderr + p_auth.stdout
        assert "secret123" not in p_auth.stdout
        assert "secret123" not in p_auth.stderr
        raw_manifest = (tmp_path / "p_auth.json").read_text(encoding="utf-8")
        assert "secret123" not in raw_manifest
        manifest = json.loads(raw_manifest)
        assert manifest["encryption_audit"]["is_encrypted"] is True
        assert manifest["encryption_audit"]["authenticated"] is True
        assert manifest["encryption_audit"]["can_modify"] is True

        # 3. Owner-restricted (PDF_PERM_MODIFY == 0): probe detects can_modify==False, apply blocks with Exit 3
        p_own_probe = _run_cli("probe", "--pdf", str(pdf_owner_restricted), "--out", str(tmp_path / "p_own.json"))
        assert p_own_probe.returncode == 0, p_own_probe.stderr + p_own_probe.stdout
        own_manifest = json.loads((tmp_path / "p_own.json").read_text(encoding="utf-8"))
        assert own_manifest["encryption_audit"]["is_encrypted"] is True
        assert own_manifest["encryption_audit"]["can_modify"] is False
        assert own_manifest["one_shot_eligible"] is False

        outline_own = tmp_path / "outline_own.json"
        outline_own.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_owner_restricted),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_own_block = _run_cli("apply", "--pdf", str(pdf_owner_restricted), "--outline", str(outline_own))
        assert p_own_block.returncode == 3
        assert json.loads(p_own_block.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"

        p_own_ok = _run_cli(
            "apply",
            "--pdf",
            str(pdf_owner_restricted),
            "--outline",
            str(outline_own),
            "--allow-unlock-copy",
        )
        assert p_own_ok.returncode == 0, p_own_ok.stderr + p_own_ok.stdout
        assert json.loads(p_own_ok.stdout)["status"] == "PASS"

    def test_in_place_creates_verified_bak_pdf(
        self, pdf_fullscreen: Path, tmp_path: Path
    ) -> None:
        orig_sha = _sha256(pdf_fullscreen)
        outline_p = tmp_path / "outline_inplace.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_fullscreen),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli("apply", "--pdf", str(pdf_fullscreen), "--outline", str(outline_p), "--in-place")
        assert proc.returncode == 0, proc.stderr + proc.stdout
        rcpt = json.loads(proc.stdout)
        assert rcpt["status"] == "PASS"
        bak = Path(rcpt["backup_pdf"])
        assert bak.exists()
        assert bak.name == f"{pdf_fullscreen.stem}.bak.pdf"
        assert _sha256(bak) == orig_sha
        with pymupdf.open(str(pdf_fullscreen)) as updated:
            assert updated.get_toc() == [[1, "Slide 1", 1]]

    def test_winerror_32_file_lock_returns_exit_5_and_cleans_tmp(
        self, pdf_fullscreen: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        from _pdf_writer import apply_outline_to_pdf

        def _fake_replace(src, dst):
            raise PermissionError(13, "WinError 32: file is being used by another process", dst)

        monkeypatch.setattr(os, "replace", _fake_replace)
        doc = pymupdf.open(str(pdf_fullscreen))
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_fullscreen),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
        }
        code, payload = apply_outline_to_pdf(
            doc,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
        )
        assert code == 5
        assert payload["error_code"] == "FILE_LOCKED"
        assert payload["exit_code"] == 5
        # Ensure zero .tmp.* leftovers remain in source folder
        leftovers = list(pdf_fullscreen.parent.glob("*.tmp.*"))
        assert leftovers == []


class TestConvergenceSecurityAndContracts:
    """Regression tests for Phase 9 Convergence tasks (T037, T038, T040, T042, T043)."""

    def test_t037_password_locked_apply_preserves_encryption_by_default(
        self, pdf_password_locked: Path, tmp_path: Path
    ) -> None:
        import os

        sha_before = _sha256(pdf_password_locked)
        outline_p = tmp_path / "outline_pw.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_password_locked),
                    "source_sha256": sha_before,
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục mật khẩu 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Without password -> Exit Code 3
        p_nopw = _run_cli("apply", "--pdf", str(pdf_password_locked), "--outline", str(outline_p))
        assert p_nopw.returncode == 3
        assert json.loads(p_nopw.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"

        # With valid password, WITHOUT --allow-unlock-copy -> preserves encryption via PDF_ENCRYPT_KEEP
        env = dict(os.environ)
        env["VPDF_TEST_PW"] = "secret123"
        p_keep = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "apply",
                "--pdf",
                str(pdf_password_locked),
                "--outline",
                str(outline_p),
                "--password-env",
                "VPDF_TEST_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_keep.returncode == 0, p_keep.stderr + p_keep.stdout
        assert "secret123" not in p_keep.stdout
        assert "secret123" not in p_keep.stderr
        rcpt = json.loads(p_keep.stdout)
        assert rcpt["status"] == "PASS"
        assert rcpt["source_untouched"] is True
        assert _sha256(pdf_password_locked) == sha_before

        out_pdf = Path(rcpt["output_pdf"])
        with pymupdf.open(str(out_pdf)) as out_doc:
            assert bool(out_doc.needs_pass) is True
            assert bool(out_doc.is_encrypted) is True
            assert bool(out_doc.authenticate("wrongpass")) is False
            assert bool(out_doc.authenticate("secret123")) is True
            assert out_doc.get_toc() == [[1, "Mục mật khẩu 1", 1]]

    def test_t037_password_locked_allow_unlock_copy_warns_and_forbids_in_place_decrypt(
        self, pdf_password_locked: Path, tmp_path: Path
    ) -> None:
        import os

        sha_before = _sha256(pdf_password_locked)
        outline_p = tmp_path / "outline_pw_unlock.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_password_locked),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục mở khóa", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["VPDF_TEST_PW"] = "secret123"

        # --in-place + --allow-unlock-copy MUST be forbidden (Exit Code 3)
        p_inpl_unlock = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "apply",
                "--pdf",
                str(pdf_password_locked),
                "--outline",
                str(outline_p),
                "--in-place",
                "--allow-unlock-copy",
                "--password-env",
                "VPDF_TEST_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_inpl_unlock.returncode == 3
        assert json.loads(p_inpl_unlock.stdout)["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"
        assert _sha256(pdf_password_locked) == sha_before

        # Copy with --allow-unlock-copy succeeds, emits Vietnamese warning, writes unencrypted copy
        out_unlocked = tmp_path / "unlocked_copy.pdf"
        p_copy = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "apply",
                "--pdf",
                str(pdf_password_locked),
                "--outline",
                str(outline_p),
                "--out",
                str(out_unlocked),
                "--allow-unlock-copy",
                "--password-env",
                "VPDF_TEST_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_copy.returncode == 0, p_copy.stderr + p_copy.stdout
        rcpt = json.loads(p_copy.stdout)
        assert rcpt["status"] == "PASS"
        assert rcpt["source_untouched"] is True
        assert _sha256(pdf_password_locked) == sha_before
        assert any("không mã hóa" in w.lower() or "gỡ" in w.lower() or "mã hóa" in w.lower() for w in rcpt["warnings"])
        with pymupdf.open(str(out_unlocked)) as out_doc:
            assert bool(out_doc.needs_pass) is False
            assert out_doc.get_toc() == [[1, "Mục mở khóa", 1]]

    def test_t037_password_locked_in_place_preserves_encryption_and_refuses_silent_strip(
        self, pdf_password_locked: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        from _pdf_writer import apply_outline_to_pdf

        sha_before = _sha256(pdf_password_locked)
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_password_locked),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "entries": [{"level": 1, "title": "Mục bảo toàn mã hóa", "page": 1}],
        }

        # Simulate encryption-keep stripping encryption -> MUST fail with Exit Code 3 (no silent decryption!)
        orig_save = pymupdf.Document.save

        def _strip_save(self, filename, *args, **kwargs):
            kwargs.pop("encryption", None)
            return orig_save(self, filename, *args, encryption=pymupdf.PDF_ENCRYPT_NONE, **kwargs)

        monkeypatch.setattr(pymupdf.Document, "save", _strip_save)
        doc_fail = pymupdf.open(str(pdf_password_locked))
        assert bool(doc_fail.authenticate("secret123")) is True
        code, payload = apply_outline_to_pdf(
            doc_fail,
            source_pdf=pdf_password_locked,
            source_sha256_before=sha_before,
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": True, "needs_pass": True, "authenticated": True, "can_modify": True},
            password="secret123",
        )
        assert code == 3
        assert payload["error_code"] == "AUTH_OR_PERMISSION_BLOCKED"
        assert doc_fail.is_closed is True
        assert not pdf_password_locked.with_name(f"{pdf_password_locked.stem}_bookmarked.pdf").exists()
        assert list(pdf_password_locked.parent.glob("*.tmp.*")) == []

        # Restore real save -> --in-place preserves encryption AND creates verified .bak.pdf
        monkeypatch.undo()
        outline_p = tmp_path / "outline_pw_inplace.json"
        outline_p.write_text(json.dumps(outline_doc, ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ)
        env["VPDF_TEST_PW"] = "secret123"
        p_inpl = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "apply",
                "--pdf",
                str(pdf_password_locked),
                "--outline",
                str(outline_p),
                "--in-place",
                "--password-env",
                "VPDF_TEST_PW",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_inpl.returncode == 0, p_inpl.stderr + p_inpl.stdout
        rcpt = json.loads(p_inpl.stdout)
        assert rcpt["status"] == "PASS"
        bak = Path(rcpt["backup_pdf"])
        assert bak.exists() and _sha256(bak) == sha_before
        with pymupdf.open(str(pdf_password_locked)) as updated:
            assert bool(updated.needs_pass) is True
            assert bool(updated.authenticate("secret123")) is True
            assert updated.get_toc() == [[1, "Mục bảo toàn mã hóa", 1]]

    def test_t038_out_resolving_to_source_rejected_unsigned_and_signed(
        self, pdf_fullscreen: Path, pdf_signed_sigflags: Path, tmp_path: Path
    ) -> None:
        # 1. Unsigned PDF: --out == --pdf without --in-place -> Exit Code 2 (even with --if-exists overwrite)
        src_sha = _sha256(pdf_fullscreen)
        outline_u = tmp_path / "outline_u.json"
        outline_u.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_fullscreen),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        for if_ex in ("overwrite", "suffix", "error"):
            same_out_arg = (
                str(pdf_fullscreen).upper()
                if os.name == "nt"
                else str(pdf_fullscreen.parent / "." / pdf_fullscreen.name)
            )
            p_same = _run_cli(
                "apply",
                "--pdf",
                str(pdf_fullscreen),
                "--outline",
                str(outline_u),
                "--out",
                same_out_arg,
                "--if-exists",
                if_ex,
            )
            assert p_same.returncode == 2, p_same.stdout + p_same.stderr
            err = json.loads(p_same.stdout)
            assert err["error_code"] == "INVALID_INPUT"
            assert _sha256(pdf_fullscreen) == src_sha
            assert not pdf_fullscreen.with_name(f"{pdf_fullscreen.stem}.bak.pdf").exists()

        # 2. Signed PDF: --out == --pdf without --in-place (even with --allow-signed) -> Exit Code 4
        sig_sha = _sha256(pdf_signed_sigflags)
        outline_s = tmp_path / "outline_s.json"
        outline_s.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_signed_sigflags),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_sig_same = _run_cli(
            "apply",
            "--pdf",
            str(pdf_signed_sigflags),
            "--outline",
            str(outline_s),
            "--out",
            str(pdf_signed_sigflags),
            "--if-exists",
            "overwrite",
            "--allow-signed",
        )
        assert p_sig_same.returncode == 4, p_sig_same.stdout + p_sig_same.stderr
        err_s = json.loads(p_sig_same.stdout)
        assert err_s["error_code"] == "SIGNATURE_CONSENT_REQUIRED"
        assert _sha256(pdf_signed_sigflags) == sig_sha

    def test_t040_source_pdf_sha256_binding_and_one_shot_invariants(
        self, pdf_front_toc_roman: Path, pdf_fullscreen: Path, tmp_path: Path
    ) -> None:
        # 1. Mismatched source_pdf -> Exit Code 2
        outline_bad_src = tmp_path / "outline_bad_src.json"
        outline_bad_src.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_fullscreen),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_bad_src = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_bad_src))
        assert p_bad_src.returncode == 2
        assert json.loads(p_bad_src.stdout)["error_code"] == "INVALID_INPUT"

        # 2. Mismatched non-null source_sha256 -> Exit Code 2
        outline_bad_sha = tmp_path / "outline_bad_sha.json"
        outline_bad_sha.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": "0" * 64,
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_bad_sha = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_bad_sha))
        assert p_bad_sha.returncode == 2
        assert json.loads(p_bad_sha.stdout)["error_code"] == "INVALID_INPUT"

        # 3. Invalid one_shot_eligible=True with body_headings -> Exit Code 2
        outline_bad_ose = tmp_path / "outline_bad_ose.json"
        outline_bad_ose.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "body_headings",
                    "chunked": False,
                    "confidence": "medium",
                    "one_shot_eligible": True,
                    "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_bad_ose = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_bad_ose))
        assert p_bad_ose.returncode == 2
        assert json.loads(p_bad_ose.stdout)["error_code"] == "INVALID_INPUT"

        # 4. Different path casing on Windows (or non-canonical dot segment on POSIX) still matches source_pdf cleanly
        outline_case = tmp_path / "outline_case.json"
        source_pdf_variant = (
            str(pdf_front_toc_roman).upper()
            if os.name == "nt"
            else str(pdf_front_toc_roman.parent / "." / pdf_front_toc_roman.name)
        )
        outline_case.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": source_pdf_variant,
                    "source_sha256": _sha256(pdf_front_toc_roman).upper(),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Chương 1", "page": 5}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_case = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_case),
            "--out",
            str(tmp_path / "case_ok.pdf"),
        )
        assert p_case.returncode == 0, p_case.stderr + p_case.stdout

    def test_t042_post_pass_cleanup_removes_temp_renders_and_preserves_session_outline(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        import shutil

        from vpdf_bookmark import get_temp_root

        src_sha = _sha256(pdf_front_toc_roman)
        temp_root = get_temp_root()
        sess_dir = temp_root / src_sha[:8]
        job_dir = temp_root / f"job_t042_{src_sha[:8]}"

        try:
            # Seed temporary renders & intermediate JSONs under both sess_dir and job_dir
            (sess_dir / "renders_single").mkdir(parents=True, exist_ok=True)
            (sess_dir / "renders_single" / "page_0002.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            (sess_dir / "chunks").mkdir(parents=True, exist_ok=True)
            (sess_dir / "chunks" / "chunk_0.json").write_text("{}", encoding="utf-8")
            (sess_dir / "probe.json").write_text("{}", encoding="utf-8")
            (sess_dir / "anchors.json").write_text("[]", encoding="utf-8")
            (sess_dir / "calibration.json").write_text("{}", encoding="utf-8")

            (job_dir / "renders").mkdir(parents=True, exist_ok=True)
            (job_dir / "renders" / "grid_001.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
            (job_dir / "probe.json").write_text("{}", encoding="utf-8")
            job_outline = job_dir / "outline.json"
            job_outline.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "source_pdf": str(pdf_front_toc_roman),
                        "source_sha256": src_sha,
                        "extraction_tier": "printed_toc",
                        "chunked": False,
                        "confidence": "high",
                        "entries": [
                            {"level": 1, "title": "Lời nói đầu", "page": 2},
                            {"level": 1, "title": "Chương 1: Tổng quan", "page": 5},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            proc = _run_cli(
                "apply",
                "--pdf",
                str(pdf_front_toc_roman),
                "--outline",
                str(job_outline),
                "--out",
                str(tmp_path / "cleaned_out.pdf"),
            )
            assert proc.returncode == 0, proc.stderr + proc.stdout
            assert json.loads(proc.stdout)["status"] == "PASS"

            # Temporary renders & intermediate JSONs MUST be cleaned up
            assert not (sess_dir / "renders_single").exists()
            assert not (sess_dir / "chunks").exists()
            assert not (sess_dir / "probe.json").exists()
            assert not (sess_dir / "anchors.json").exists()
            assert not (sess_dir / "calibration.json").exists()
            assert not job_dir.exists()

            # Session outline.json MUST be preserved for 1-turn follow-up edits
            preserved_outline = sess_dir / "outline.json"
            assert preserved_outline.is_file()
            saved = json.loads(preserved_outline.read_text(encoding="utf-8"))
            assert len(saved["entries"]) == 2
        finally:
            shutil.rmtree(sess_dir, ignore_errors=True)
            shutil.rmtree(job_dir, ignore_errors=True)

    def test_t043_apply_closes_doc_on_all_early_error_paths_and_exit_6_schema(
        self,
        pdf_fullscreen: Path,
        pdf_signed_sigflags: Path,
        pdf_owner_restricted: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import os

        from _pdf_writer import apply_outline_to_pdf, verify_written_pdf

        valid_enc = {"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True}
        valid_outline = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_fullscreen),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
        }

        # 1. Early return: invalid schema -> Exit 2 + doc closed
        d1 = pymupdf.open(str(pdf_fullscreen))
        c1, _ = apply_outline_to_pdf(
            d1,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc={"schema_version": "bad"},
            encryption_audit=valid_enc,
        )
        assert c1 == 2 and d1.is_closed is True

        # 2. Early return: signed without --allow-signed -> Exit 4 + doc closed
        d2 = pymupdf.open(str(pdf_signed_sigflags))
        c2, _ = apply_outline_to_pdf(
            d2,
            source_pdf=pdf_signed_sigflags,
            source_sha256_before=_sha256(pdf_signed_sigflags),
            outline_doc={**valid_outline, "source_pdf": str(pdf_signed_sigflags)},
            encryption_audit=valid_enc,
        )
        assert c2 == 4 and d2.is_closed is True

        # 3. Early return: owner restricted without --allow-unlock-copy -> Exit 3 + doc closed
        d3 = pymupdf.open(str(pdf_owner_restricted))
        c3, _ = apply_outline_to_pdf(
            d3,
            source_pdf=pdf_owner_restricted,
            source_sha256_before=_sha256(pdf_owner_restricted),
            outline_doc={**valid_outline, "source_pdf": str(pdf_owner_restricted)},
            encryption_audit={"is_encrypted": True, "needs_pass": False, "authenticated": True, "can_modify": False},
        )
        assert c3 == 3 and d3.is_closed is True

        # 4. Early return: --out == --pdf without --in-place -> Exit 2 + doc closed
        d4 = pymupdf.open(str(pdf_fullscreen))
        c4, _ = apply_outline_to_pdf(
            d4,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=valid_outline,
            encryption_audit=valid_enc,
            out_arg=str(pdf_fullscreen),
            if_exists="overwrite",
        )
        assert c4 == 2 and d4.is_closed is True

        # 5. Unreadable post-write output -> Exit 6 ERROR envelope (NOT schema-invalid page_count_after: 0)
        corrupt_out = tmp_path / "corrupt_written.pdf"
        corrupt_out.write_bytes(b"NOT A VALID PDF AFTER WRITE")
        rcpt_err, passed = verify_written_pdf(
            corrupt_out,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            in_place=False,
            backup_pdf=None,
            page_count_before=4,
            expected_toc=[[1, "Slide 1", 1]],
            sanitizer_adjustments=0,
            warnings=[],
        )
        assert passed is False
        assert rcpt_err["status"] == "ERROR"
        assert rcpt_err["error_code"] == "VERIFICATION_FAILED"
        assert rcpt_err["exit_code"] == 6
        assert rcpt_err.get("page_count_after") != 0

        # 6. End-to-end apply_outline_to_pdf producing unreadable output returns Exit Code 6 ERROR envelope
        orig_replace = os.replace

        def _corrupt_replace(src, dst):
            orig_replace(src, dst)
            Path(dst).write_bytes(b"CORRUPTED POST-WRITE BYTES")

        monkeypatch.setattr(os, "replace", _corrupt_replace)
        d5 = pymupdf.open(str(pdf_fullscreen))
        c5, p5 = apply_outline_to_pdf(
            d5,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=valid_outline,
            encryption_audit=valid_enc,
            out_arg=str(tmp_path / "corrupt_apply_out.pdf"),
        )
        assert c5 == 6
        assert d5.is_closed is True
        assert p5["status"] == "ERROR"
        assert p5["error_code"] == "VERIFICATION_FAILED"
        assert p5["exit_code"] == 6
        assert p5.get("page_count_after") != 0
        monkeypatch.undo()

        # 7. Readable post-write output with mismatched TOC emits schema-valid FAIL receipt (page_count_after >= 1)
        rcpt_fail, passed_fail = verify_written_pdf(
            pdf_fullscreen,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            in_place=False,
            backup_pdf=None,
            page_count_before=4,
            expected_toc=[[1, "Expected Missing Bookmark", 1]],
            sanitizer_adjustments=0,
            warnings=[],
        )
        assert passed_fail is False
        assert rcpt_fail["status"] == "FAIL"
        assert rcpt_fail["page_count_after"] == 4
        assert rcpt_fail["page_count_after"] >= 1


class TestTempRootAndBoundedPruningV101:
    """T013 (US3 / QA-003): Direct unit + CLI integration tests for get_temp_root(),
    TempSessionStorePolicy constants, LRU (<=20), TTL (<=14d), active session protection,
    concurrent <1h job_* grace window vs >1h stale job_* pruning, and zero host %TEMP% leakage.
    """

    def test_get_temp_root_honors_env_override_and_default_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import tempfile

        from vpdf_bookmark import (
            CONCURRENT_JOB_GRACE_SECONDS,
            MAX_RETAINED_SESSIONS,
            SESSION_TTL_SECONDS,
            _SESSION_DIR_RE,
            get_temp_root,
        )

        # Policy constants per data-model.md TempSessionStorePolicy
        assert MAX_RETAINED_SESSIONS == 20
        assert SESSION_TTL_SECONDS == 14 * 86400
        assert CONCURRENT_JOB_GRACE_SECONDS == 3600
        assert _SESSION_DIR_RE.fullmatch("deadbeef") is not None
        assert _SESSION_DIR_RE.fullmatch("01234567") is not None
        assert _SESSION_DIR_RE.fullmatch("DEADBEEF") is None
        assert _SESSION_DIR_RE.fullmatch("1234567") is None
        assert _SESSION_DIR_RE.fullmatch("job_1234") is None

        # Autouse fixture already isolates VPDF_TEMP_DIR inside tmp_path
        assert get_temp_root().resolve() == (tmp_path / "_vpdf_temp").resolve()

        # Custom non-empty override (with surrounding whitespace trimmed)
        custom = tmp_path / "custom_temp_root"
        monkeypatch.setenv("VPDF_TEMP_DIR", f"  {custom}  ")
        assert get_temp_root() == custom

        # Empty / whitespace-only / unset VPDF_TEMP_DIR falls back to %TEMP%/v-pdf-bookmark
        expected_default = Path(tempfile.gettempdir()) / "v-pdf-bookmark"
        monkeypatch.setenv("VPDF_TEMP_DIR", "   ")
        assert get_temp_root() == expected_default
        monkeypatch.delenv("VPDF_TEMP_DIR", raising=False)
        assert get_temp_root() == expected_default

    def test_cleanup_prunes_lru_ttl_preserves_active_and_protects_concurrent_jobs(
        self, tmp_path: Path
    ) -> None:
        import time

        from vpdf_bookmark import (
            CONCURRENT_JOB_GRACE_SECONDS,
            MAX_RETAINED_SESSIONS,
            SESSION_TTL_SECONDS,
            cleanup_session_temp_files,
            get_temp_root,
        )

        temp_root = get_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        now_ts = time.time()

        # 1. Active session with old outline mtime (30d ago) -> MUST NEVER be pruned
        active_sha = "a1b2c3d4" + "0" * 56
        active_dir = temp_root / active_sha[:8]
        (active_dir / "renders").mkdir(parents=True, exist_ok=True)
        (active_dir / "renders" / "p1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (active_dir / "probe.json").write_text("{}", encoding="utf-8")
        active_outline = active_dir / "outline.json"
        active_outline.write_text('{"entries": []}', encoding="utf-8")
        very_old = now_ts - (30 * 86400)
        os.utime(active_outline, (very_old, very_old))
        os.utime(active_dir, (very_old, very_old))

        # Current job dir holding --outline -> MUST be removed immediately in Step (a)
        cur_job_dir = temp_root / "job_current_run"
        cur_job_dir.mkdir(parents=True, exist_ok=True)
        cur_job_outline = cur_job_dir / "outline.json"
        cur_job_outline.write_text('{"entries": []}', encoding="utf-8")

        # 2. Three expired sibling sessions (> 14 days old) -> MUST be pruned by TTL
        expired_names = ["e0000001", "e0000002", "e0000003"]
        for i, name in enumerate(expired_names):
            d = temp_root / name
            d.mkdir()
            ts = now_ts - (SESSION_TTL_SECONDS + (i + 1) * 3600)
            if i < 2:
                f = d / "outline.json"
                f.write_text("{}", encoding="utf-8")
                os.utime(f, (ts, ts))
            os.utime(d, (ts, ts))

        # 3. Twenty-three fresh sibling sessions (< 14 days old) -> oldest 4 evicted by LRU
        # so total retained sessions = 1 (active) + 19 (newest siblings) == 20 (MAX_RETAINED_SESSIONS)
        fresh_names = [f"f00000{i:02x}" for i in range(23)]
        for i, name in enumerate(fresh_names):
            d = temp_root / name
            d.mkdir()
            # Ascending mtimes: index 0 is oldest (10 days ago), index 22 is newest (10 min ago)
            ts = now_ts - ((23 - i) * 6 * 3600)
            f = d / "outline.json"
            f.write_text("{}", encoding="utf-8")
            os.utime(f, (ts, ts))
            os.utime(d, (ts, ts))

        # 4. Concurrent recent job_* (< 1h) -> MUST be protected
        recent_job = temp_root / "job_concurrent_recent"
        recent_job.mkdir()
        recent_job_file = recent_job / "probe.json"
        recent_job_file.write_text("{}", encoding="utf-8")
        recent_ts = now_ts - (15 * 60)
        os.utime(recent_job_file, (recent_ts, recent_ts))
        os.utime(recent_job, (recent_ts, recent_ts))

        # Concurrent nested job_* whose top dir is > 1h old but nested file is 5 min old -> MUST be protected
        nested_job = temp_root / "job_concurrent_nested"
        (nested_job / "renders").mkdir(parents=True)
        nested_png = nested_job / "renders" / "page_0001.png"
        nested_png.write_bytes(b"\x89PNG\r\n\x1a\n")
        stale_ts = now_ts - (CONCURRENT_JOB_GRACE_SECONDS + 3600)
        os.utime(nested_job, (stale_ts, stale_ts))
        fresh_nested_ts = now_ts - (5 * 60)
        os.utime(nested_png, (fresh_nested_ts, fresh_nested_ts))

        # 5. Two stale abandoned job_* (> 1h) -> MUST be pruned
        stale_jobs = ["job_stale_abandoned_1", "job_stale_abandoned_2"]
        for i, jname in enumerate(stale_jobs):
            jd = temp_root / jname
            jd.mkdir()
            jf = jd / "probe.json"
            jf.write_text("{}", encoding="utf-8")
            old_jts = now_ts - (CONCURRENT_JOB_GRACE_SECONDS + (i + 1) * 1800)
            os.utime(jf, (old_jts, old_jts))
            os.utime(jd, (old_jts, old_jts))

        # 6. Non-matching directories (custom name, uppercase hex) -> MUST NEVER be pruned
        non_matching = [temp_root / "custom_notes_dir", temp_root / "ABCDEF01"]
        for nm in non_matching:
            nm.mkdir()
            os.utime(nm, (very_old, very_old))

        summary = cleanup_session_temp_files(
            active_sha,
            outline_path=cur_job_outline,
            keep_outline=True,
            now=now_ts,
        )

        # Verify TempCleanupSummary return keys & exact counts
        assert summary["removed_files"] == 1  # probe.json inside active_dir
        assert summary["removed_dirs"] == 2  # renders/ inside active_dir + job_current_run
        assert summary["pruned_session_dirs"] == 7  # 3 TTL + 4 LRU
        assert summary["pruned_stale_job_dirs"] == 2  # 2 stale job_*

        # Active session preserved with outline.json, intermediates gone
        assert active_outline.is_file()
        assert not (active_dir / "probe.json").exists()
        assert not (active_dir / "renders").exists()
        assert not cur_job_dir.exists()

        # All expired sessions gone
        for name in expired_names:
            assert not (temp_root / name).exists()

        # Oldest 4 fresh siblings evicted by LRU; newest 19 preserved
        for name in fresh_names[:4]:
            assert not (temp_root / name).exists()
        for name in fresh_names[4:]:
            assert (temp_root / name).is_dir()

        # Total remaining <sha256_8> session directories == 20 (MAX_RETAINED_SESSIONS)
        remaining_sessions = [
            p.name for p in temp_root.iterdir()
            if p.is_dir() and len(p.name) == 8 and all(c in "0123456789abcdef" for c in p.name)
        ]
        assert len(remaining_sessions) == MAX_RETAINED_SESSIONS
        assert active_sha[:8] in remaining_sessions

        # Concurrent <1h jobs and non-matching dirs survived; stale >1h jobs pruned
        assert recent_job.is_dir()
        assert nested_job.is_dir()
        for jname in stale_jobs:
            assert not (temp_root / jname).exists()
        for nm in non_matching:
            assert nm.is_dir()

    def test_cli_apply_prunes_overflow_sessions_with_zero_host_temp_leak(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        import tempfile
        import time

        from vpdf_bookmark import (
            CONCURRENT_JOB_GRACE_SECONDS,
            MAX_RETAINED_SESSIONS,
            SESSION_TTL_SECONDS,
            get_temp_root,
        )

        real_host_temp = Path(tempfile.gettempdir()) / "v-pdf-bookmark"
        real_before = (
            {p.name for p in real_host_temp.iterdir()} if real_host_temp.is_dir() else set()
        )

        isolated_root = get_temp_root()
        isolated_root.mkdir(parents=True, exist_ok=True)
        now_ts = time.time()

        # Seed 22 fresh + 2 expired sibling sessions + 1 live job + 1 stale job in isolated_root
        for i in range(2):
            d = isolated_root / f"d000000{i}"
            d.mkdir()
            ts = now_ts - (SESSION_TTL_SECONDS + 7200)
            os.utime(d, (ts, ts))
        for i in range(22):
            d = isolated_root / f"c00000{i:02x}"
            d.mkdir()
            f = d / "outline.json"
            f.write_text("{}", encoding="utf-8")
            ts = now_ts - ((22 - i) * 3600)
            os.utime(f, (ts, ts))
            os.utime(d, (ts, ts))

        live_job = isolated_root / "job_live_peer"
        live_job.mkdir()
        stale_job = isolated_root / "job_old_peer"
        stale_job.mkdir()
        old_jts = now_ts - (CONCURRENT_JOB_GRACE_SECONDS + 7200)
        os.utime(stale_job, (old_jts, old_jts))

        src_sha = _sha256(pdf_front_toc_roman)
        outline_p = tmp_path / "outline_prune_cli.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": src_sha,
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Lời nói đầu", "page": 2},
                        {"level": 1, "title": "Chương 1: Tổng quan", "page": 5},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        proc = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_p),
            "--out",
            str(tmp_path / "pruned_out.pdf"),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert json.loads(proc.stdout)["status"] == "PASS"

        # Active outline persisted; total sessions capped to 20; expired & stale job pruned; live job kept
        assert (isolated_root / src_sha[:8] / "outline.json").is_file()
        remaining_sessions = [
            p.name for p in isolated_root.iterdir()
            if p.is_dir() and len(p.name) == 8 and all(c in "0123456789abcdef" for c in p.name)
        ]
        assert len(remaining_sessions) == MAX_RETAINED_SESSIONS
        assert src_sha[:8] in remaining_sessions
        assert not (isolated_root / "d0000000").exists()
        assert not (isolated_root / "d0000001").exists()
        assert live_job.is_dir()
        assert not stale_job.exists()

        # Zero leakage into host %TEMP%\v-pdf-bookmark
        real_after = (
            {p.name for p in real_host_temp.iterdir()} if real_host_temp.is_dir() else set()
        )
        assert real_after - real_before == set()


class TestV110CollapseIntegritySig7MissingPymupdfAndProtectedPaths:
    """T012 (US2 / FR-004, FR-005, FR-007, FR-008, FR-015)."""

    def test_smart_subtree_collapsing_auto_and_explicit_preserves_zoom_zero(
        self, tmp_path: Path
    ) -> None:
        from _toc_sanitizer import validate_verification_receipt
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "collapse_book.pdf"
        doc = pymupdf.open()
        for i in range(1, 36):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 120), f"Nội dung trang {i}", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        # 1. 30-entry 2-level outline (>25 & >=2 levels) under default --collapse-level auto -> collapse_level_applied == 1
        entries_30 = []
        for ch in range(1, 7):
            base_p = (ch - 1) * 5 + 1
            entries_30.append({"level": 1, "title": f"Chương {ch}: Nội dung", "page": base_p})
            for sub in range(1, 5):
                entries_30.append({"level": 2, "title": f"{ch}.{sub} Mục con", "page": base_p + sub})
        assert len(entries_30) == 30

        outline_30 = tmp_path / "outline_30.json"
        outline_30.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_path),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries_30,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_auto_30 = tmp_path / "out_auto_30.pdf"
        p_auto_30 = _run_cli("apply", "--pdf", str(pdf_path), "--outline", str(outline_30), "--out", str(out_auto_30))
        assert p_auto_30.returncode == 0, p_auto_30.stderr + p_auto_30.stdout
        rcpt_30 = json.loads(p_auto_30.stdout)
        assert validate_verification_receipt(rcpt_30) == []
        assert rcpt_30["status"] == "PASS"
        assert rcpt_30["collapse_level_applied"] == 1
        assert rcpt_30["zoom_inherit_valid"] is True
        with pymupdf.open(str(out_auto_30)) as od:
            rb = od.get_toc(simple=False)
            assert len(rb) == 30
            l1_nodes = [r for r in rb if r[0] == 1]
            assert all(r[3].get("collapse") is True for r in l1_nodes)
            assert all(float(r[3].get("zoom", 0.0)) == 0.0 for r in rb)

        # Explicit --collapse-level 0 overrides auto and expands all 30 entries
        out_exp_30 = tmp_path / "out_exp_30.pdf"
        p_exp_30 = _run_cli(
            "apply",
            "--pdf",
            str(pdf_path),
            "--outline",
            str(outline_30),
            "--out",
            str(out_exp_30),
            "--collapse-level",
            "0",
        )
        assert p_exp_30.returncode == 0, p_exp_30.stderr + p_exp_30.stdout
        rcpt_exp = json.loads(p_exp_30.stdout)
        assert rcpt_exp["collapse_level_applied"] == 0
        assert rcpt_exp["zoom_inherit_valid"] is True
        with pymupdf.open(str(out_exp_30)) as od:
            rb = od.get_toc(simple=False)
            l1_nodes = [r for r in rb if r[0] == 1]
            assert all(r[3].get("collapse") is False for r in l1_nodes)

        # 2. 10-entry 2-level outline (<=25) under auto -> collapse_level_applied == 0 (expanded)
        outline_10 = tmp_path / "outline_10.json"
        outline_10.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_path),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries_30[:10],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_auto_10 = tmp_path / "out_auto_10.pdf"
        p_auto_10 = _run_cli("apply", "--pdf", str(pdf_path), "--outline", str(outline_10), "--out", str(out_auto_10))
        assert p_auto_10.returncode == 0, p_auto_10.stderr + p_auto_10.stdout
        rcpt_10 = json.loads(p_auto_10.stdout)
        assert rcpt_10["collapse_level_applied"] == 0
        with pymupdf.open(str(out_auto_10)) as od:
            l1_nodes = [r for r in od.get_toc(simple=False) if r[0] == 1]
            assert all(r[3].get("collapse") is False for r in l1_nodes)

        # 3. 30-entry 1-level flat outline (>25 but max_depth == 1) under auto -> collapse_level_applied == 0
        outline_flat_30 = tmp_path / "outline_flat_30.json"
        outline_flat_30.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_path),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": f"Mục {i}", "page": i} for i in range(1, 31)],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_flat = _run_cli(
            "apply",
            "--pdf",
            str(pdf_path),
            "--outline",
            str(outline_flat_30),
            "--out",
            str(tmp_path / "out_flat_30.pdf"),
        )
        assert p_flat.returncode == 0, p_flat.stderr + p_flat.stdout
        assert json.loads(p_flat.stdout)["collapse_level_applied"] == 0

        # 4. Invalid --collapse-level -> Exit Code 2
        for bad_col in ("-1", "11", "nope"):
            p_bad = _run_cli(
                "apply",
                "--pdf",
                str(pdf_path),
                "--outline",
                str(outline_10),
                "--out",
                str(tmp_path / f"bad_col_{bad_col}.pdf"),
                "--collapse-level",
                bad_col,
            )
            assert p_bad.returncode == 2

    def test_100_percent_all_pages_content_integrity_and_tampered_content_diff_exit_6(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from _pdf_writer import apply_outline_to_pdf
        from _toc_sanitizer import validate_verification_receipt
        from conftest import _insert_vn_text

        # Build rich PDF with /PageLabels, embedded attachment, internal & URI links, and form widget
        rich_pdf = tmp_path / "rich_integrity.pdf"
        doc = pymupdf.open()
        for p in range(1, 6):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Chương {p}: Nội dung bảo toàn tuyệt đối", fontsize=15, bold=True)
            _insert_vn_text(pg, (72, 160), f"Đoạn văn trang {p} kiểm chứng luồng nội dung giải nén.", fontsize=11)
        doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 220, 220, 240), "page": 3})
        doc[1].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 220, 240, 240), "uri": "https://example.org/spec"})
        w = pymupdf.Widget()
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.field_name = "ReviewerNote"
        w.rect = pymupdf.Rect(72, 300, 260, 330)
        doc[2].add_widget(w)
        doc.set_page_labels([{"startpage": 0, "prefix": "A-", "style": "D", "firstpagenum": 1}])
        doc.embfile_add("appendix.txt", b"Vietnamese UTF-8 attachment payload", filename="appendix.txt")
        doc.save(str(rich_pdf))
        doc.close()

        outline_p = tmp_path / "rich_outline.json"
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(rich_pdf),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "entries": [
                {"level": 1, "title": "Chương 1: Nội dung bảo toàn tuyệt đối", "page": 1},
                {"level": 1, "title": "Chương 3: Nội dung bảo toàn tuyệt đối", "page": 3},
                {"level": 1, "title": "Chương 5: Nội dung bảo toàn tuyệt đối", "page": 5},
            ],
        }
        outline_p.write_text(json.dumps(outline_doc, ensure_ascii=False), encoding="utf-8")

        out_ok = tmp_path / "rich_ok.pdf"
        p_ok = _run_cli("apply", "--pdf", str(rich_pdf), "--outline", str(outline_p), "--out", str(out_ok))
        assert p_ok.returncode == 0, p_ok.stderr + p_ok.stdout
        rcpt = json.loads(p_ok.stdout)
        assert validate_verification_receipt(rcpt) == []
        assert rcpt["status"] == "PASS"
        assert rcpt["content_integrity_valid"] is True
        assert rcpt["integrity_status"] in ("IDENTICAL", "RECOMPRESSED")
        assert rcpt["hierarchy_warnings"] == []

        # Tamper post-write content stream on page 5 during os.replace -> MUST trigger CONTENT_DIFF + Exit Code 6!
        orig_replace = os.replace

        def _tamper_replace(src, dst):
            orig_replace(src, dst)
            tdoc = pymupdf.open(str(dst))
            tdoc[4].insert_text((72, 500), "TAMPERED CONTENT STREAM", fontname="helv", fontsize=12)
            tampered_tmp = Path(dst).with_name("tampered_tmp.pdf")
            tdoc.save(str(tampered_tmp))
            tdoc.close()
            orig_replace(str(tampered_tmp), str(dst))

        monkeypatch.setattr(os, "replace", _tamper_replace)
        src_doc = pymupdf.open(str(rich_pdf))
        code, bad_rcpt = apply_outline_to_pdf(
            src_doc,
            source_pdf=rich_pdf,
            source_sha256_before=_sha256(rich_pdf),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            out_arg=str(tmp_path / "rich_tampered.pdf"),
        )
        assert code == 6
        assert bad_rcpt["status"] == "FAIL"
        assert bad_rcpt["content_integrity_valid"] is False
        assert bad_rcpt["integrity_status"] == "CONTENT_DIFF"
        assert validate_verification_receipt(bad_rcpt) == []

    @pytest.mark.parametrize(
        ("tamper_kind", "expected_warning_substr"),
        [
            ("remove_internal_link", "Liên kết"),
            ("mutate_uri_link", "Liên kết"),
            ("remove_form_widget", "biểu mẫu"),
            ("remove_embfile", "embfiles"),
            ("mutate_embfile", "embfiles"),
            ("remove_page_labels", "/PageLabels"),
            ("mutate_page_labels", "/PageLabels"),
        ],
    )
    def test_post_write_tamper_links_widgets_embfiles_and_page_labels_trigger_exit_6(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        tamper_kind: str,
        expected_warning_substr: str,
    ) -> None:
        """T031 (SC-004): Post-write removal or mutation of links, form widgets, embedded files,
        and /PageLabels must each trigger FAIL + CONTENT_DIFF + schema-valid receipt + Exit Code 6.
        """
        from _pdf_writer import apply_outline_to_pdf
        from _toc_sanitizer import validate_verification_receipt
        from conftest import _insert_vn_text

        rich_pdf = tmp_path / f"rich_{tamper_kind}.pdf"
        doc = pymupdf.open()
        for p in range(1, 5):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Chương {p}: Nội dung bảo toàn", fontsize=15, bold=True)
            _insert_vn_text(pg, (72, 160), f"Đoạn văn trang {p}.", fontsize=11)
        doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 220, 220, 240), "page": 2})
        doc[1].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 220, 240, 240), "uri": "https://example.org/spec"})
        w = pymupdf.Widget()
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.field_name = "ReviewerNote"
        w.rect = pymupdf.Rect(72, 300, 260, 330)
        doc[2].add_widget(w)
        doc.set_page_labels([{"startpage": 0, "prefix": "A-", "style": "D", "firstpagenum": 1}])
        doc.embfile_add("appendix.txt", b"Vietnamese UTF-8 attachment payload", filename="appendix.txt")
        doc.save(str(rich_pdf))
        doc.close()

        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(rich_pdf),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "entries": [
                {"level": 1, "title": "Chương 1: Nội dung bảo toàn", "page": 1},
                {"level": 1, "title": "Chương 3: Nội dung bảo toàn", "page": 3},
            ],
        }

        orig_replace = os.replace

        def _tamper_replace(src, dst):
            orig_replace(src, dst)
            tdoc = pymupdf.open(str(dst))
            if tamper_kind == "remove_internal_link":
                links = tdoc[0].get_links()
                assert links
                tdoc[0].delete_link(links[0])
            elif tamper_kind == "mutate_uri_link":
                links = tdoc[1].get_links()
                assert links
                tdoc[1].delete_link(links[0])
                tdoc[1].insert_link(
                    {"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 220, 240, 240), "uri": "https://tampered.invalid/x"}
                )
            elif tamper_kind == "remove_form_widget":
                page2 = tdoc[2]
                widgets = list(page2.widgets() or [])
                assert widgets
                page2.delete_widget(widgets[0])
            elif tamper_kind == "remove_embfile":
                tdoc.embfile_del("appendix.txt")
            elif tamper_kind == "mutate_embfile":
                tdoc.embfile_del("appendix.txt")
                tdoc.embfile_add("appendix.txt", b"TAMPERED PAYLOAD", filename="appendix.txt")
            elif tamper_kind == "remove_page_labels":
                tdoc.xref_set_key(tdoc.pdf_catalog(), "PageLabels", "null")
            elif tamper_kind == "mutate_page_labels":
                tdoc.set_page_labels([{"startpage": 0, "prefix": "Z-", "style": "R", "firstpagenum": 1}])
            tampered_tmp = Path(dst).with_name(f"tampered_{tamper_kind}.pdf")
            tdoc.save(str(tampered_tmp))
            tdoc.close()
            orig_replace(str(tampered_tmp), str(dst))

        monkeypatch.setattr(os, "replace", _tamper_replace)
        src_doc = pymupdf.open(str(rich_pdf))
        code, bad_rcpt = apply_outline_to_pdf(
            src_doc,
            source_pdf=rich_pdf,
            source_sha256_before=_sha256(rich_pdf),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            out_arg=str(tmp_path / f"out_{tamper_kind}.pdf"),
        )
        assert code == 6
        assert bad_rcpt["status"] == "FAIL"
        assert bad_rcpt["content_integrity_valid"] is False
        assert bad_rcpt["integrity_status"] == "CONTENT_DIFF"
        assert validate_verification_receipt(bad_rcpt) == []
        assert any(expected_warning_substr in w for w in bad_rcpt["warnings"]), bad_rcpt["warnings"]

    def test_extended_7_vector_signature_detection_blocks_with_exit_4(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        # Vector 4: Catalog /Perms /DocMDP lock
        pdf_perms = tmp_path / "sig_perms.pdf"
        d1 = pymupdf.open()
        _insert_vn_text(d1.new_page(), (72, 90), "Văn bản khóa /Perms /DocMDP", fontsize=13)
        sig_x = d1.get_new_xref()
        d1.update_object(sig_x, "<</Filter/Adobe.PPKLite>>")
        d1.xref_set_key(d1.pdf_catalog(), "Perms", f"<</DocMDP {sig_x} 0 R>>")
        d1.save(str(pdf_perms))
        d1.close()

        # Vector 5: /DocTimeStamp
        pdf_ts = tmp_path / "sig_doctimestamp.pdf"
        d2 = pymupdf.open()
        _insert_vn_text(d2.new_page(), (72, 90), "Văn bản có dấu thời gian RFC3161", fontsize=13)
        ts_x = d2.get_new_xref()
        d2.update_object(ts_x, "<</Type/DocTimeStamp/SubFilter/ETSI.RFC3161>>")
        d2.xref_set_key(d2.pdf_catalog(), "TimestampRef", f"{ts_x} 0 R")
        d2.save(str(pdf_ts))
        d2.close()

        # Vector 6: /ByteRange + /Contents without /Type /Sig
        pdf_br = tmp_path / "sig_byterange.pdf"
        d3 = pymupdf.open()
        _insert_vn_text(d3.new_page(), (72, 90), "Văn bản chứa /ByteRange + /Contents", fontsize=13)
        br_x = d3.get_new_xref()
        d3.update_object(br_x, "<</ByteRange[0 100 200 300]/Contents<DEADBEEF>>>")
        d3.xref_set_key(d3.pdf_catalog(), "RawSigDict", f"{br_x} 0 R")
        d3.save(str(pdf_br))
        d3.close()

        # Vector 7: Recursive inherited AcroForm.Fields /FT /Sig (with cycle guard)
        pdf_inh = tmp_path / "sig_inherited_acroform.pdf"
        d4 = pymupdf.open()
        _insert_vn_text(d4.new_page(), (72, 90), "Văn bản kế thừa /FT /Sig trong AcroForm.Fields", fontsize=13)
        leaf_x = d4.get_new_xref()
        parent_x = d4.get_new_xref()
        af_x = d4.get_new_xref()
        d4.update_object(leaf_x, "<</T(LeafSig)/Rect[10 10 100 40]>>")
        d4.update_object(parent_x, f"<</FT/Sig/T(GroupSig)/Kids[{leaf_x} 0 R]>>")
        d4.update_object(af_x, f"<</Fields[{parent_x} 0 R]>>")
        d4.xref_set_key(d4.pdf_catalog(), "AcroForm", f"{af_x} 0 R")
        d4.save(str(pdf_inh))
        d4.close()

        cases = [
            (pdf_perms, "has_perms_lock", True),
            (pdf_ts, "doctimestamp_count", 1),
            (pdf_br, "byterange_sig_count", 1),
            (pdf_inh, "inherited_acroform_sig_count", 1),
        ]
        for idx, (spdf, key, expected_min) in enumerate(cases):
            probe_out = tmp_path / f"probe_sig7_{idx}.json"
            p_pr = _run_cli("probe", "--pdf", str(spdf), "--out", str(probe_out))
            assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
            manifest = json.loads(probe_out.read_text(encoding="utf-8"))
            sa = manifest["signature_audit"]
            assert sa["has_signature"] is True
            if isinstance(expected_min, bool):
                assert sa[key] is expected_min
            else:
                assert sa[key] >= expected_min
            assert manifest["one_shot_eligible"] is False

            outl = tmp_path / f"outline_sig7_{idx}.json"
            outl.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "source_pdf": str(spdf),
                        "extraction_tier": "custom",
                        "chunked": False,
                        "confidence": "high",
                        "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            # Without --allow-signed -> Exit Code 4
            p_blk = _run_cli("apply", "--pdf", str(spdf), "--outline", str(outl))
            assert p_blk.returncode == 4
            assert json.loads(p_blk.stdout)["error_code"] == "SIGNATURE_CONSENT_REQUIRED"
            # --in-place --allow-signed -> STILL Exit Code 4
            p_inp = _run_cli("apply", "--pdf", str(spdf), "--outline", str(outl), "--in-place", "--allow-signed")
            assert p_inp.returncode == 4

    def test_inline_acroform_dict_with_indirect_fields_array_sig_blocks_with_exit_4(
        self, tmp_path: Path
    ) -> None:
        """T033 (FR-007): Inline catalog /AcroForm dict with an indirect /Fields array xref
        inheriting /FT /Sig must report inherited_acroform_sig_count >= 1, has_signature == True,
        and block apply with Exit Code 4.
        """
        from conftest import _insert_vn_text

        pdf_inline_af = tmp_path / "sig_inline_acroform_indirect_fields.pdf"
        doc = pymupdf.open()
        _insert_vn_text(doc.new_page(), (72, 90), "Văn bản có inline /AcroForm và indirect /Fields", fontsize=13)
        leaf_x = doc.get_new_xref()
        parent_x = doc.get_new_xref()
        fields_arr_x = doc.get_new_xref()
        doc.update_object(leaf_x, "<</T(LeafSig)/Rect[10 10 100 40]>>")
        doc.update_object(parent_x, f"<</FT/Sig/T(GroupSig)/Kids[{leaf_x} 0 R]>>")
        doc.update_object(fields_arr_x, f"[{parent_x} 0 R]")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields {fields_arr_x} 0 R>>")
        doc.save(str(pdf_inline_af))
        doc.close()

        # Verify saved PDF actually exercises the inline /AcroForm dict + indirect /Fields xref branch
        with pymupdf.open(str(pdf_inline_af)) as chk:
            cat = chk.pdf_catalog()
            assert chk.xref_get_key(cat, "AcroForm")[0] == "dict"
            assert chk.xref_get_key(cat, "AcroForm/Fields")[0] == "xref"

        probe_out = tmp_path / "probe_inline_af.json"
        p_pr = _run_cli("probe", "--pdf", str(pdf_inline_af), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))
        sa = manifest["signature_audit"]
        assert sa["has_signature"] is True
        assert sa["inherited_acroform_sig_count"] >= 1
        assert manifest["one_shot_eligible"] is False

        outl = tmp_path / "outline_inline_af.json"
        outl.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_inline_af),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_blk = _run_cli("apply", "--pdf", str(pdf_inline_af), "--outline", str(outl))
        assert p_blk.returncode == 4
        assert json.loads(p_blk.stdout)["error_code"] == "SIGNATURE_CONSENT_REQUIRED"

        p_inp = _run_cli("apply", "--pdf", str(pdf_inline_af), "--outline", str(outl), "--in-place", "--allow-signed")
        assert p_inp.returncode == 4
        assert json.loads(p_inp.stdout)["error_code"] == "SIGNATURE_CONSENT_REQUIRED"

    def test_missing_pymupdf_emits_structured_exit_2_json(self) -> None:
        harness = (
            "import builtins, runpy, sys\n"
            "orig = builtins.__import__\n"
            "def block(name, *a, **kw):\n"
            "    if name == 'pymupdf' or name.startswith('pymupdf.'):\n"
            "        raise ModuleNotFoundError(\"No module named 'pymupdf'\", name='pymupdf')\n"
            "    return orig(name, *a, **kw)\n"
            "builtins.__import__ = block\n"
            f"runpy.run_path({str(CLI)!r}, run_name='__main__')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-B", "-c", harness],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 2
        assert "Traceback" not in proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2
        assert payload["details"]["missing_package"] == "pymupdf"
        assert "uv run" in payload["details"]["recovery_hint"]

    def test_protected_output_path_collisions_with_outline_and_bak_rejected(
        self, pdf_fullscreen: Path, tmp_path: Path
    ) -> None:
        outline_p = tmp_path / "protected_outline.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_fullscreen),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        outline_bytes_before = outline_p.read_bytes()

        # 1. --out == --outline MUST fail with Exit Code 2 and preserve outline.json intact
        p_col_outl = _run_cli(
            "apply",
            "--pdf",
            str(pdf_fullscreen),
            "--outline",
            str(outline_p),
            "--out",
            str(outline_p),
            "--if-exists",
            "overwrite",
        )
        assert p_col_outl.returncode == 2
        assert json.loads(p_col_outl.stdout)["error_code"] == "INVALID_INPUT"
        assert outline_p.read_bytes() == outline_bytes_before

        # 2. --out == <stem>.bak.pdf MUST fail with Exit Code 2
        bak_path = pdf_fullscreen.with_name(f"{pdf_fullscreen.stem}.bak.pdf")
        p_col_bak = _run_cli(
            "apply",
            "--pdf",
            str(pdf_fullscreen),
            "--outline",
            str(outline_p),
            "--out",
            str(bak_path),
            "--if-exists",
            "overwrite",
        )
        assert p_col_bak.returncode == 2
        assert json.loads(p_col_bak.stdout)["error_code"] == "INVALID_INPUT"
        assert not bak_path.exists()


class TestV110SegmentOffsetRecalibration:
    """T025 (US5 / FR-015)."""

    def test_one_turn_recalibrate_offset_delta_and_direct_printed_page_preserves_titles(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from vpdf_bookmark import get_temp_root

        src_sha = _sha256(pdf_front_toc_roman)
        # Initial outline with deliberately wrong offsets (Roman offset +1 instead of 0, Arabic offset +2 instead of +4)
        entries_init = [
            {"level": 1, "title": "Bìa sách (không số in)", "page": 1, "printed_page": None},
            {"level": 1, "title": "Lời nói đầu", "page": 3, "printed_page": "ii"},
            {"level": 1, "title": "Chương 1: Tổng quan về Kiến trúc", "page": 3, "printed_page": "1"},
            {"level": 2, "title": "1.1 Khái niệm cơ bản", "page": 4, "printed_page": "2"},
            {"level": 1, "title": "Chương 2: Thiết kế Hệ thống", "page": 8, "printed_page": "6"},
            {"level": 1, "title": "Chương 3: Triển khai và Kiểm thử", "page": 13, "printed_page": "11"},
        ]
        outline_p = tmp_path / "outline_recal.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": src_sha,
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries_init,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # 1. Explicit delta shift: roman:-1,arabic:+2 -> Roman ii: 3-1=2, Arabic: +2 -> 5, 6, 10, 15; cover stays 1!
        out_delta = tmp_path / "recal_delta.pdf"
        p_delta = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_p),
            "--out",
            str(out_delta),
            "--recalibrate-offset",
            "roman:-1,arabic:+2",
        )
        assert p_delta.returncode == 0, p_delta.stderr + p_delta.stdout
        rcpt_d = json.loads(p_delta.stdout)
        assert rcpt_d["status"] == "PASS"
        with pymupdf.open(str(out_delta)) as od:
            toc_d = od.get_toc()
        assert toc_d == [
            [1, "Bìa sách (không số in)", 1],
            [1, "Lời nói đầu", 2],
            [1, "Chương 1: Tổng quan về Kiến trúc", 5],
            [2, "1.1 Khái niệm cơ bản", 6],
            [1, "Chương 2: Thiết kế Hệ thống", 10],
            [1, "Chương 3: Triển khai và Kiểm thử", 15],
        ]

        # Cached <temp_root>\<sha256_8>\outline.json MUST be persisted with recalibrated pages & identical titles
        sess_outline = get_temp_root() / src_sha[:8] / "outline.json"
        assert sess_outline.is_file()
        saved_doc = json.loads(sess_outline.read_text(encoding="utf-8"))
        assert [e["title"] for e in saved_doc["entries"]] == [e["title"] for e in entries_init]
        assert [e["level"] for e in saved_doc["entries"]] == [e["level"] for e in entries_init]
        assert [e["page"] for e in saved_doc["entries"]] == [1, 2, 5, 6, 10, 15]

        # 2. Direct @N recomputation from printed_page: roman=@0,arabic=@4 -> identical exact mapping directly from printed_page!
        out_at = tmp_path / "recal_at.pdf"
        p_at = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_p),
            "--out",
            str(out_at),
            "--recalibrate-offset",
            "roman=@0,arabic=@4",
        )
        assert p_at.returncode == 0, p_at.stderr + p_at.stdout
        with pymupdf.open(str(out_at)) as od:
            assert od.get_toc() == toc_d

        # 3. Bare delta '+1' shifts ONLY Arabic entries when printed_page exists (from saved_doc: 5,6,10,15 -> 6,7,11,16)
        out_bare = tmp_path / "recal_bare.pdf"
        p_bare = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(sess_outline),
            "--out",
            str(out_bare),
            "--recalibrate-offset",
            "+1",
        )
        assert p_bare.returncode == 0, p_bare.stderr + p_bare.stdout
        with pymupdf.open(str(out_bare)) as od:
            assert [r[2] for r in od.get_toc()] == [1, 2, 6, 7, 11, 16]

        # 4. Bare delta '-1' on outline with NO printed_page shifts ALL entries (leading-dash CLI value safe!)
        outline_no_pp = tmp_path / "outline_no_pp.json"
        outline_no_pp.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "body_headings",
                    "chunked": False,
                    "confidence": "medium",
                    "entries": [
                        {"level": 1, "title": "Chương 1", "page": 6},
                        {"level": 1, "title": "Chương 2", "page": 11},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        out_nopp = tmp_path / "recal_nopp.pdf"
        p_nopp = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_no_pp),
            "--out",
            str(out_nopp),
            "--recalibrate-offset",
            "-1",
        )
        assert p_nopp.returncode == 0, p_nopp.stderr + p_nopp.stdout
        with pymupdf.open(str(out_nopp)) as od:
            assert od.get_toc() == [[1, "Chương 1", 5], [1, "Chương 2", 10]]

        # 5. Out-of-bounds shift or invalid syntax -> Exit Code 2 JSON
        for bad_spec in ("arabic:+100", "arabic:-50", "bad:spec", ""):
            p_bad = _run_cli(
                "apply",
                "--pdf",
                str(pdf_front_toc_roman),
                "--outline",
                str(outline_p),
                "--out",
                str(tmp_path / "recal_bad.pdf"),
                "--recalibrate-offset",
                bad_spec,
            )
            assert p_bad.returncode == 2, f"Expected exit 2 for spec={bad_spec!r}: {p_bad.stdout}"
            assert json.loads(p_bad.stdout)["error_code"] == "INVALID_INPUT"

    @pytest.mark.parametrize(
        "bad_entries",
        [
            [],
            ["not-a-dict"],
            [{"level": 1, "title": "Thiếu page"}],
            [{"level": 1, "title": "Page boolean", "page": True}],
            [{"level": 1, "title": "Page string", "page": "5"}],
            [{"level": 1, "title": "Page zero", "page": 0}],
            [{"level": 1, "page": 5}],
            [{"level": 1, "title": "   ", "page": 5}],
            [{"level": 1, "title": 123, "page": 5}],
            [{"title": "Thiếu level", "page": 5}],
            [{"level": True, "title": "Level boolean", "page": 5}],
            [{"level": "1", "title": "Level string", "page": 5}],
            [{"level": 0, "title": "Level zero", "page": 5}],
            [{"level": 11, "title": "Level overflow", "page": 5}],
        ],
    )
    def test_recalibrate_offset_malformed_outline_emits_exit_2_json_without_traceback(
        self,
        pdf_front_toc_roman: Path,
        tmp_path: Path,
        bad_entries: list,
    ) -> None:
        """T034 (FR-015): Malformed outline.json passed with --recalibrate-offset must emit
        structured INVALID_INPUT JSON Exit Code 2 with zero Python traceback.
        """
        bad_outline = tmp_path / "malformed_recal_outline.json"
        bad_outline.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": bad_entries,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        proc = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(bad_outline),
            "--out",
            str(tmp_path / "should_not_exist.pdf"),
            "--recalibrate-offset",
            "+1",
        )
        assert proc.returncode == 2, f"Expected exit 2, got {proc.returncode}\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
        assert "Traceback" not in proc.stderr
        assert "Traceback" not in proc.stdout
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2
        assert not (tmp_path / "should_not_exist.pdf").exists()


class TestV120DegradedOneShotGuardAndExportApply:
    """T005 (US1 / FR-004, FR-005, SC-001, SC-002)."""

    def test_degraded_existing_toc_blocks_one_shot_and_inspect_export_applies_cleanly(
        self, pdf_valid_links_toc: Path, tmp_path: Path
    ) -> None:
        import unicodedata

        from _toc_sanitizer import validate_verification_receipt

        # Start from a clean Tier-1 clickable-links PDF (which normally has one_shot_eligible == True)
        # and embed a pre-existing degraded outline (NFD title + malformed title).
        degraded_pdf = tmp_path / "clickable_with_degraded_toc.pdf"
        doc = pymupdf.open(str(pdf_valid_links_toc))
        doc.set_toc(
            [
                [1, "Chương 1: Giới thiệu", 2],
                [2, unicodedata.normalize("NFD", "1.1 Mục tiêu nghiên cứu"), 4],
                [1, "PL-2.1 Phương pháp (tr.6)", 6],
                [2, "2.1 Thiết kế mô hình", 8],
                [1, "Chương 3: Kết luận", 11],
            ]
        )
        doc.save(str(degraded_pdf))
        doc.close()

        # 1. probe MUST classify existing_toc as "degraded" and block blind 1-shot overwrite!
        probe_out = tmp_path / "probe_degraded_guard.json"
        p_pr = _run_cli("probe", "--pdf", str(degraded_pdf), "--out", str(probe_out))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        manifest = json.loads(probe_out.read_text(encoding="utf-8"))
        assert manifest["recommended_tier"] == "link_goto"
        assert manifest["existing_toc"]["status"] == "degraded"
        assert manifest["one_shot_eligible"] is False
        assert manifest["existing_toc_review_required"] is True
        assert manifest["existing_toc_action"] == "inspect_existing_toc_first"

        # 2. inspect-toc --export-outline exports 100% of nodes ready to apply cleanly
        exported_outline = tmp_path / "exported_from_degraded.json"
        p_ins = _run_cli(
            "inspect-toc",
            "--pdf",
            str(degraded_pdf),
            "--export-outline",
            str(exported_outline),
        )
        assert p_ins.returncode == 0, p_ins.stderr + p_ins.stdout
        assert exported_outline.is_file()

        # Clean up the malformed entry title in exported outline (simulating 1-turn refinement) and apply
        out_doc = json.loads(exported_outline.read_text(encoding="utf-8"))
        assert len(out_doc["entries"]) == 5
        assert unicodedata.is_normalized("NFC", out_doc["entries"][1]["title"])
        out_doc["entries"][2]["title"] = "Chương 2: Phương pháp"
        exported_outline.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        applied_pdf = tmp_path / "degraded_rebuilt.pdf"
        p_app = _run_cli(
            "apply",
            "--pdf",
            str(degraded_pdf),
            "--outline",
            str(exported_outline),
            "--out",
            str(applied_pdf),
        )
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout
        rcpt = json.loads(p_app.stdout)
        assert validate_verification_receipt(rcpt) == []
        assert rcpt["status"] == "PASS"
        assert rcpt["actual_bookmark_count"] == 5

        # Re-probing the rebuilt PDF yields status == "healthy", quality_flags == [], ux_flags == []
        reprobe = tmp_path / "reprobe_rebuilt.json"
        p_re = _run_cli("probe", "--pdf", str(applied_pdf), "--out", str(reprobe))
        assert p_re.returncode == 0, p_re.stderr + p_re.stdout
        rm = json.loads(reprobe.read_text(encoding="utf-8"))
        assert rm["existing_toc"]["status"] == "healthy"
        assert rm["existing_toc"]["quality_flags"] == []
        assert rm["existing_toc"]["ux_flags"] == []


class TestV120SameSourceTempCleanupAndLevel4Depth:
    """T026 (US4 / FR-013, FR-014, SC-006)."""

    def test_same_source_under_1h_job_dir_cleanup_protects_concurrent_other_pdfs_and_honors_job_dir(
        self, pdf_front_toc_roman: Path, pdf_fullscreen: Path, tmp_path: Path
    ) -> None:
        import time

        from vpdf_bookmark import cleanup_session_temp_files, get_temp_root

        temp_root = get_temp_root()
        temp_root.mkdir(parents=True, exist_ok=True)
        now_ts = time.time()

        sha_a = _sha256(pdf_front_toc_roman)
        sha_b = _sha256(pdf_fullscreen)

        # 1. Direct unit check on cleanup_session_temp_files
        job_probe_a = temp_root / "job_unit_probe_a"
        job_probe_a.mkdir()
        (job_probe_a / "probe.json").write_text(
            json.dumps({"source_sha256": sha_a, "page_count": 20}), encoding="utf-8"
        )
        job_probe_b = temp_root / "job_unit_probe_b"
        job_probe_b.mkdir()
        (job_probe_b / "probe.json").write_text(
            json.dumps({"source_sha256": sha_b, "page_count": 4}), encoding="utf-8"
        )
        job_mixed = temp_root / "job_unit_mixed"
        job_mixed.mkdir()
        (job_mixed / "probe_a.json").write_text(json.dumps({"source_sha256": sha_a}), encoding="utf-8")
        (job_mixed / "probe_b.json").write_text(json.dumps({"source_sha256": sha_b}), encoding="utf-8")
        job_empty = temp_root / "job_unit_empty"
        job_empty.mkdir()
        (job_empty / "notes.txt").write_text("in progress", encoding="utf-8")

        outside_dir = tmp_path / "outside_protected_dir"
        outside_dir.mkdir()
        (outside_dir / "keep.txt").write_text("never delete outside temp_root", encoding="utf-8")

        summary = cleanup_session_temp_files(
            sha_a,
            job_dir=outside_dir,
            keep_outline=True,
            now=now_ts,
        )
        assert summary["pruned_same_source_job_dirs"] == 1
        assert not job_probe_a.exists()
        assert job_probe_b.is_dir()
        assert job_mixed.is_dir()
        assert job_empty.is_dir()
        assert outside_dir.is_dir() and (outside_dir / "keep.txt").is_file()

        # 2. End-to-end CLI apply test: sibling job_probe_a (<1h) + job_apply_a + explicit --job-dir
        #    ALL cleaned immediately after PASS, while job_probe_b (<1h) & <sha_a[:8]>/outline.json survive!
        cli_probe_a = temp_root / "job_cli_probe_a"
        (cli_probe_a / "sub").mkdir(parents=True)
        (cli_probe_a / "sub" / "probe.json").write_text(
            json.dumps({"source_sha256": sha_a}), encoding="utf-8"
        )
        cli_extra_a = temp_root / "job_cli_extra_a"
        cli_extra_a.mkdir()
        (cli_extra_a / "renders.txt").write_text("temp render marker", encoding="utf-8")
        cli_apply_a = temp_root / "job_cli_apply_a"
        cli_apply_a.mkdir()
        outline_a = cli_apply_a / "outline.json"
        outline_a.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": sha_a,
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Lời nói đầu", "page": 2},
                        {"level": 1, "title": "Chương 1: Tổng quan về Kiến trúc", "page": 5},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        out_pdf_a = tmp_path / "pdf_a_applied.pdf"
        proc = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_a),
            "--job-dir",
            str(cli_extra_a),
            "--out",
            str(out_pdf_a),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert json.loads(proc.stdout)["status"] == "PASS"

        # All 3 same-source / explicit job dirs for PDF A removed immediately!
        assert not cli_apply_a.exists()
        assert not cli_probe_a.exists()
        assert not cli_extra_a.exists()
        # Session outline for 1-turn follow-up preserved!
        assert (temp_root / sha_a[:8] / "outline.json").is_file()
        # Concurrent <1h job dir for PDF B untouched 100%!
        assert job_probe_b.is_dir() and (job_probe_b / "probe.json").is_file()

    def test_default_max_depth_none_preserves_level_4_technical_hierarchy(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from _toc_sanitizer import validate_verification_receipt

        outline_l4 = tmp_path / "outline_level4_appendix.json"
        entries_l4 = [
            {"level": 1, "title": "PHỤ LỤC 10: PHÉP THỬ VẬT LÝ", "page": 5},
            {"level": 2, "title": "10.12 Phép thử độ hòa tan", "page": 6},
            {"level": 3, "title": "10.12.2 Thiết bị giỏ quay và cánh khuấy", "page": 7},
            {"level": 4, "title": "Bảng 10.12.2.1 Thông số hiệu chuẩn tốc độ khuấy", "page": 8},
            {"level": 4, "title": "Bảng 10.12.2.2 Giới hạn dung sai độ hòa tan", "page": 9},
            {"level": 1, "title": "PHỤ LỤC 11: PHÉP THỬ HÓA HỌC", "page": 12},
        ]
        outline_l4.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries_l4,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # Default apply (no --max-depth) MUST preserve all 4 levels intact!
        out_l4 = tmp_path / "out_level4_default.pdf"
        p_def = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(outline_l4), "--out", str(out_l4))
        assert p_def.returncode == 0, p_def.stderr + p_def.stdout
        rcpt_l4 = json.loads(p_def.stdout)
        assert validate_verification_receipt(rcpt_l4) == []
        assert rcpt_l4["status"] == "PASS"
        assert rcpt_l4["max_depth"] == 4
        assert rcpt_l4["actual_bookmark_count"] == 6
        with pymupdf.open(str(out_l4)) as od:
            assert [r[0] for r in od.get_toc()] == [1, 2, 3, 4, 4, 1]

        # Explicit --max-depth 3 truncates Level 4 cleanly
        out_l3 = tmp_path / "out_level3_capped.pdf"
        p_cap = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_l4),
            "--out",
            str(out_l3),
            "--max-depth",
            "3",
        )
        assert p_cap.returncode == 0, p_cap.stderr + p_cap.stdout
        rcpt_l3 = json.loads(p_cap.stdout)
        assert rcpt_l3["max_depth"] == 3
        assert rcpt_l3["actual_bookmark_count"] == 4


class TestV130BookmarkStylingRoundTripMergeAndCache:
    """T005 (US1 / FR-001, FR-002, FR-003, FR-005, SC-001)."""

    def test_apply_styled_bookmarks_roundtrip_collapse_zoom_zero_and_invalid_reject(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from _toc_sanitizer import validate_verification_receipt
        from vpdf_bookmark import get_temp_root

        src_sha = _sha256(pdf_front_toc_roman)
        entries = [
            {"level": 1, "title": "Mục thường không kiểu", "page": 2, "printed_page": "ii"},
            {"level": 1, "title": "Dây ruột gà (đồng nghĩa)", "page": 5, "printed_page": "1", "italic": True},
            {"level": 2, "title": "Đề mục chính in đậm", "page": 6, "printed_page": "2", "bold": True},
            {
                "level": 2,
                "title": "Đề mục đậm nghiêng",
                "page": 7,
                "printed_page": "3",
                "italic": True,
                "bold": True,
            },
            {
                "level": 1,
                "title": "Nhóm màu RGB",
                "page": 10,
                "printed_page": "6",
                "color": [0.8, 0.1, 0.2],
            },
            {
                "level": 2,
                "title": "Nhóm màu Hex",
                "page": 11,
                "printed_page": "7",
                "italic": True,
                "color": "#1E64C8",
            },
            {
                "level": 1,
                "title": "Màu đen mặc định parity",
                "page": 15,
                "printed_page": "11",
                "color": "#000000",
            },
        ]
        outline_p = tmp_path / "styled_outline.json"
        outline_p.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": src_sha,
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": entries,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        out_pdf = tmp_path / "styled_out.pdf"
        p_ok = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(outline_p),
            "--out",
            str(out_pdf),
            "--collapse-level",
            "1",
        )
        assert p_ok.returncode == 0, p_ok.stderr + p_ok.stdout
        rcpt = json.loads(p_ok.stdout)
        assert validate_verification_receipt(rcpt) == []
        assert rcpt["status"] == "PASS"
        assert rcpt["styles_preserved"] is True
        assert rcpt["styled_bookmark_count"] == 5  # #000000 excluded from non-default styled count
        assert rcpt["zoom_inherit_valid"] is True
        assert rcpt["collapse_level_applied"] == 1
        assert rcpt["content_integrity_valid"] is True

        # Verify read-back styles, RGB tolerance <= 1e-3, zoom == 0.0, and collapse preserved
        with pymupdf.open(str(out_pdf)) as od:
            rb = od.get_toc(simple=False)
        assert len(rb) == 7
        assert all(float(item[3].get("zoom", 0.0)) == 0.0 for item in rb)
        # Level-1 parent with level-2 children must have collapse == True
        assert rb[1][3].get("collapse") is True
        assert rb[1][3].get("italic") is True
        assert bool(rb[1][3].get("bold", False)) is False
        assert rb[2][3].get("bold") is True
        assert rb[3][3].get("italic") is True and rb[3][3].get("bold") is True
        c_rgb = rb[4][3].get("color")
        assert c_rgb is not None
        assert all(abs(float(a) - e) <= 1e-3 for a, e in zip(c_rgb, (0.8, 0.1, 0.2)))
        c_hex = rb[5][3].get("color")
        assert c_hex is not None and rb[5][3].get("italic") is True
        assert all(abs(float(a) - e) <= 1e-3 for a, e in zip(c_hex, (0x1E / 255.0, 0x64 / 255.0, 0xC8 / 255.0)))

        # 1-turn session cache MUST persist 100% normalized styles & survive --recalibrate-offset
        sess_outline = get_temp_root() / src_sha[:8] / "outline.json"
        assert sess_outline.is_file()
        cached = json.loads(sess_outline.read_text(encoding="utf-8"))
        assert cached["entries"][1]["italic"] is True
        assert cached["entries"][2]["bold"] is True
        assert cached["entries"][4]["color"] == [0.8, 0.1, 0.2]
        assert cached["entries"][5]["color"] == [0.1176, 0.3922, 0.7843]

        recal_pdf = tmp_path / "styled_recal.pdf"
        p_recal = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(sess_outline),
            "--out",
            str(recal_pdf),
            "--recalibrate-offset",
            "+1",
            "--if-exists",
            "overwrite",
        )
        assert p_recal.returncode == 0, p_recal.stderr + p_recal.stdout
        rcpt_r = json.loads(p_recal.stdout)
        assert rcpt_r["status"] == "PASS"
        assert rcpt_r["styles_preserved"] is True
        assert rcpt_r["styled_bookmark_count"] == 5
        with pymupdf.open(str(recal_pdf)) as od:
            rb_r = od.get_toc(simple=False)
        assert rb_r[1][2] == 6 and rb_r[1][3].get("italic") is True
        assert rb_r[5][2] == 12 and rb_r[5][3].get("italic") is True
        assert all(abs(float(a) - e) <= 1e-3 for a, e in zip(rb_r[5][3]["color"], (0x1E / 255.0, 0x64 / 255.0, 0xC8 / 255.0)))

        # Invalid style/color inputs MUST reject with Exit 2 before creating output PDF
        for idx, bad_node in enumerate(
            [
                {"level": 1, "title": "Bad Hex", "page": 2, "color": "#XYZ123"},
                {"level": 1, "title": "Bad Range", "page": 2, "color": [1.5, 0.0, 0.0]},
                {"level": 1, "title": "Bad Italic", "page": 2, "italic": "yes"},
            ]
        ):
            bad_outline = tmp_path / f"bad_style_{idx}.json"
            bad_outline.write_text(
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "source_pdf": str(pdf_front_toc_roman),
                        "extraction_tier": "custom",
                        "chunked": False,
                        "confidence": "high",
                        "entries": [bad_node],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            bad_out = tmp_path / f"bad_style_out_{idx}.pdf"
            p_bad = _run_cli("apply", "--pdf", str(pdf_front_toc_roman), "--outline", str(bad_outline), "--out", str(bad_out))
            assert p_bad.returncode == 2
            assert json.loads(p_bad.stdout)["error_code"] == "INVALID_INPUT"
            assert not bad_out.exists()

    def test_tampered_bookmark_style_triggers_fail_exit_6(
        self, pdf_fullscreen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from _pdf_writer import apply_outline_to_pdf
        from _toc_sanitizer import validate_verification_receipt

        orig_replace = os.replace

        def _strip_styles_replace(src, dst):
            orig_replace(src, dst)
            # Strip italic/bold/color post-write to simulate style loss
            d = pymupdf.open(str(dst))
            plain_toc = [[lvl, title, pg] for lvl, title, pg in d.get_toc(simple=True)]
            d.set_toc(plain_toc, collapse=0)
            tmp2 = Path(dst).with_name("tampered_styles.pdf")
            d.save(str(tmp2), garbage=3, deflate=True)
            d.close()
            orig_replace(str(tmp2), str(dst))

        monkeypatch.setattr(os, "replace", _strip_styles_replace)
        doc = pymupdf.open(str(pdf_fullscreen))
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_fullscreen),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "entries": [
                {"level": 1, "title": "Slide 1 in nghiêng", "page": 1, "italic": True, "color": "#CC3300"},
                {"level": 1, "title": "Slide 2 in đậm", "page": 2, "bold": True},
            ],
        }
        code, rcpt = apply_outline_to_pdf(
            doc,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            out_arg=str(tmp_path / "tampered_style_out.pdf"),
        )
        assert code == 6
        assert rcpt["status"] == "FAIL"
        assert rcpt["styles_preserved"] is False
        assert rcpt["styled_bookmark_count"] == 0
        assert validate_verification_receipt(rcpt) == []

    def test_merge_and_append_preserve_existing_bookmark_styles(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from vpdf_bookmark import get_temp_root

        # Seed a PDF with pre-existing italic, bold, and colored bookmarks
        seeded_pdf = tmp_path / "pre_styled.pdf"
        doc = pymupdf.open(str(pdf_front_toc_roman))
        doc.set_toc(
            [
                [1, "Mục cũ in đậm", 2, {"kind": pymupdf.LINK_GOTO, "page": 1, "zoom": 0.0, "bold": True}],
                [
                    1,
                    "Tên đồng nghĩa cũ",
                    8,
                    {
                        "kind": pymupdf.LINK_GOTO,
                        "page": 7,
                        "zoom": 0.0,
                        "italic": True,
                        "color": (0.1, 0.5, 0.2),
                    },
                ],
            ],
            collapse=0,
        )
        doc.save(str(seeded_pdf))
        doc.close()

        new_outline = tmp_path / "new_merge_entry.json"
        new_outline.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(seeded_pdf),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Mục mới tô màu", "page": 5, "color": "#2040A0"},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        # --mode merge preserves BOTH existing styles and new styles
        out_merge = tmp_path / "out_merge_styled.pdf"
        p_m = _run_cli(
            "apply",
            "--pdf",
            str(seeded_pdf),
            "--outline",
            str(new_outline),
            "--out",
            str(out_merge),
            "--mode",
            "merge",
        )
        assert p_m.returncode == 0, p_m.stderr + p_m.stdout
        rm = json.loads(p_m.stdout)
        assert rm["status"] == "PASS"
        assert rm["styles_preserved"] is True
        assert rm["styled_bookmark_count"] == 3
        with pymupdf.open(str(out_merge)) as od:
            rb_m = od.get_toc(simple=False)
        by_title_m = {r[1]: r[3] for r in rb_m}
        assert by_title_m["Mục cũ in đậm"].get("bold") is True
        assert by_title_m["Tên đồng nghĩa cũ"].get("italic") is True
        assert all(abs(float(a) - e) <= 1e-3 for a, e in zip(by_title_m["Tên đồng nghĩa cũ"]["color"], (0.1, 0.5, 0.2)))
        assert all(
            abs(float(a) - e) <= 1e-3
            for a, e in zip(by_title_m["Mục mới tô màu"]["color"], (0x20 / 255.0, 0x40 / 255.0, 0xA0 / 255.0))
        )

        # Session cache after --mode merge persists ALL 3 merged styled entries!
        sess_outline = get_temp_root() / _sha256(seeded_pdf)[:8] / "outline.json"
        cached = json.loads(sess_outline.read_text(encoding="utf-8"))
        assert len(cached["entries"]) == 3
        cached_by_title = {e["title"]: e for e in cached["entries"]}
        assert cached_by_title["Mục cũ in đậm"]["bold"] is True
        assert cached_by_title["Tên đồng nghĩa cũ"]["italic"] is True

        # --mode append preserves existing styles too
        out_app = tmp_path / "out_append_styled.pdf"
        p_a = _run_cli(
            "apply",
            "--pdf",
            str(seeded_pdf),
            "--outline",
            str(new_outline),
            "--out",
            str(out_app),
            "--mode",
            "append",
        )
        assert p_a.returncode == 0, p_a.stderr + p_a.stdout
        ra = json.loads(p_a.stdout)
        assert ra["status"] == "PASS"
        assert ra["styles_preserved"] is True
        assert ra["styled_bookmark_count"] == 3
        with pymupdf.open(str(out_app)) as od:
            rb_a = od.get_toc(simple=False)
        assert [r[1] for r in rb_a] == ["Mục cũ in đậm", "Tên đồng nghĩa cũ", "Mục mới tô màu"]
        assert rb_a[0][3].get("bold") is True
        assert rb_a[1][3].get("italic") is True


class TestV130SortOutlineCliAndApplyOrdering:
    """T015 (US2 / FR-005, FR-006, FR-007, SC-002)."""

    def test_sort_outline_cli_to_apply_alphabetical_zero_warnings_and_cache_ordering(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        from _toc_sanitizer import validate_verification_receipt
        from vpdf_bookmark import get_temp_root

        src_sha = _sha256(pdf_front_toc_roman)
        raw_outline = tmp_path / "raw_tap3_sample.json"
        raw_outline.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "source_sha256": src_sha,
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Gai chống", "page": 18},
                        {"level": 1, "title": "Ba kích nhục", "page": 8},
                        {"level": 1, "title": "Ba kích (rễ)", "page": 7},
                        {"level": 1, "title": "Dây ruột gà", "page": 7, "italic": True},
                        {"level": 1, "title": "Dạ cẩm", "page": 12},
                        {"level": 1, "title": "Đan sâm", "page": 14},
                        {"level": 1, "title": "Gai (rễ)", "page": 17},
                        {"level": 1, "title": "Cam thảo nam", "page": 11},
                        {"level": 1, "title": "Cam thảo (rễ và thân rễ)", "page": 10},
                        {"level": 1, "title": "Ấu tàu", "page": 5},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        sorted_outline = tmp_path / "az_sorted_outline.json"
        p_sort = _run_cli(
            "sort-outline",
            "--in",
            str(raw_outline),
            "--out",
            str(sorted_outline),
            "--group-by-letter",
        )
        assert p_sort.returncode == 0, p_sort.stderr + p_sort.stdout
        s_rep = json.loads(p_sort.stdout)
        assert s_rep["status"] == "OK"
        assert Path(s_rep["in_file"]).resolve() == raw_outline.resolve()
        assert Path(s_rep["out_file"]).resolve() == sorted_outline.resolve()
        assert s_rep["ordering"] == "alphabetical"
        assert s_rep["group_by_letter"] is True
        assert s_rep["input_entry_count"] == 10
        assert s_rep["output_entry_count"] == 16  # 6 letter buckets (Â, B, C, D, Đ, G) + 10 entries
        assert s_rep["groups_sorted"] == 1
        assert s_rep["letter_buckets_created"] == 6
        assert s_rep["styled_entry_count"] == 1

        # Apply sorted A-Z outline -> 0 hierarchy_warnings, styles_preserved == True, cache keeps ordering == alphabetical
        az_pdf = tmp_path / "az_bookmarked.pdf"
        p_app = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(sorted_outline),
            "--out",
            str(az_pdf),
        )
        assert p_app.returncode == 0, p_app.stderr + p_app.stdout
        rcpt = json.loads(p_app.stdout)
        assert validate_verification_receipt(rcpt) == []
        assert rcpt["status"] == "PASS"
        assert rcpt["hierarchy_warnings"] == []
        assert not any("lùi trang" in w or "trỏ trước" in w for w in rcpt["warnings"])
        assert rcpt["styles_preserved"] is True
        assert rcpt["styled_bookmark_count"] == 1

        sess_outline = get_temp_root() / src_sha[:8] / "outline.json"
        cached = json.loads(sess_outline.read_text(encoding="utf-8"))
        assert cached["ordering"] == "alphabetical"

        # CLI --ordering alphabetical overrides an outline with no ordering field
        p_override = _run_cli(
            "apply",
            "--pdf",
            str(pdf_front_toc_roman),
            "--outline",
            str(raw_outline),
            "--out",
            str(tmp_path / "az_override.pdf"),
            "--ordering",
            "alphabetical",
        )
        assert p_override.returncode == 0, p_override.stderr + p_override.stdout
        rcpt_ov = json.loads(p_override.stdout)
        assert rcpt_ov["hierarchy_warnings"] == []
        cached_ov = json.loads(sess_outline.read_text(encoding="utf-8"))
        assert cached_ov["ordering"] == "alphabetical"

        # Re-probing the generated A-Z PDF confirms healthy + detected_ordering == alphabetical
        p_pr = _run_cli("probe", "--pdf", str(az_pdf), "--out", str(tmp_path / "probe_az_out.json"))
        assert p_pr.returncode == 0, p_pr.stderr + p_pr.stdout
        pr = json.loads(p_pr.stdout)
        assert pr["existing_toc"]["status"] == "healthy"
        assert pr["existing_toc"]["detected_ordering"] == "alphabetical"
        assert pr["existing_toc"]["quality_flags"] == []

    @pytest.mark.parametrize(
        "argv_builder",
        [
            lambda raw, pdf, out: ["apply", "--pdf", str(pdf), "--outline", str(raw), "--ordering", "random"],
            lambda raw, pdf, out: ["apply", "--pdf", str(pdf), "--outline", str(raw), "--ordering", "-bad"],
            lambda raw, pdf, out: ["sort-outline", "--in", str(raw), "--out", str(out), "--target-level", "-1"],
            lambda raw, pdf, out: ["sort-outline", "--in", str(raw), "--out", str(out), "--target-level", "0"],
            lambda raw, pdf, out: ["sort-outline", "--in", str(raw), "--out", str(out), "--target-level", "11"],
            lambda raw, pdf, out: ["sort-outline", "--in", str(raw), "--out", str(out), "--target-level", "abc"],
        ],
    )
    def test_invalid_ordering_and_target_level_return_structured_exit_2_json(
        self, pdf_front_toc_roman: Path, tmp_path: Path, argv_builder
    ) -> None:
        raw_outline = tmp_path / "valid_for_flag_guard.json"
        raw_outline.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_front_toc_roman),
                    "extraction_tier": "custom",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [{"level": 1, "title": "Mục 1", "page": 1}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        argv = argv_builder(raw_outline, pdf_front_toc_roman, tmp_path / "unused.json")
        proc = _run_cli(*argv)
        assert proc.returncode == 2, f"Expected exit 2 for {argv}, got {proc.returncode}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        assert "Traceback" not in proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["status"] == "ERROR"
        assert payload["error_code"] == "INVALID_INPUT"
        assert payload["exit_code"] == 2


class TestV130TransientLockResilienceApplyAndJson:
    """T023 (US3 / FR-010, SC-004)."""

    def test_apply_recovers_from_transient_os_replace_lock_and_cleans_on_persistent_lock(
        self, pdf_fullscreen: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import time

        from _pdf_writer import apply_outline_to_pdf
        from vpdf_bookmark import write_json_utf8

        sleeps: list[float] = []
        monkeypatch.setattr(time, "sleep", sleeps.append)

        # 1. Transient PermissionError x2 on apply -> succeeds on 3rd attempt with 0 stray .tmp.*
        real_replace = os.replace
        attempts = {"n": 0}

        def _transient_replace(src, dst):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise PermissionError(13, "OneDrive/DriveFS transient scan lock", dst)
            return real_replace(src, dst)

        monkeypatch.setattr(os, "replace", _transient_replace)

        out_pdf = tmp_path / "transient_recovered.pdf"
        doc = pymupdf.open(str(pdf_fullscreen))
        outline_doc = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_fullscreen),
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": "high",
            "entries": [{"level": 1, "title": "Slide 1", "page": 1}],
        }
        code, rcpt = apply_outline_to_pdf(
            doc,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            out_arg=str(out_pdf),
        )
        assert code == 0, rcpt
        assert rcpt["status"] == "PASS"
        assert attempts["n"] == 3
        assert len(sleeps) == 2
        assert out_pdf.is_file()
        assert list(tmp_path.glob("*.tmp.*")) == []

        # 2. Transient PermissionError x2 on write_json_utf8 -> recovers cleanly
        j_attempts = {"n": 0}
        sleeps.clear()

        def _transient_json_replace(src, dst):
            j_attempts["n"] += 1
            if j_attempts["n"] <= 2:
                raise PermissionError(13, "Transient AV lock on JSON", dst)
            return real_replace(src, dst)

        monkeypatch.setattr(os, "replace", _transient_json_replace)
        json_target = tmp_path / "recovered_state.json"
        write_json_utf8(json_target, {"ok": True, "title": "Tiếng Việt NFC"})
        assert j_attempts["n"] == 3
        assert len(sleeps) == 2
        assert json.loads(json_target.read_text(encoding="utf-8"))["ok"] is True
        assert list(tmp_path.glob("*.tmp.*")) == []

        # 3. Persistent PermissionError on write_json_utf8 -> raises & cleans stray .tmp.*
        sleeps.clear()
        monkeypatch.setattr(os, "replace", lambda s, d: (_ for _ in ()).throw(PermissionError(13, "hard lock", d)))
        with pytest.raises(PermissionError):
            write_json_utf8(tmp_path / "hard_locked.json", {"ok": False})
        assert len(sleeps) == 5
        assert list(tmp_path.glob("*.tmp.*")) == []

        # 4. Persistent lock on apply -> Exit 5 FILE_LOCKED & 0 stray .tmp.*
        sleeps.clear()
        doc2 = pymupdf.open(str(pdf_fullscreen))
        code2, payload2 = apply_outline_to_pdf(
            doc2,
            source_pdf=pdf_fullscreen,
            source_sha256_before=_sha256(pdf_fullscreen),
            outline_doc=outline_doc,
            encryption_audit={"is_encrypted": False, "needs_pass": False, "authenticated": True, "can_modify": True},
            out_arg=str(tmp_path / "persistent_locked.pdf"),
        )
        assert code2 == 5
        assert payload2["error_code"] == "FILE_LOCKED"
        assert len(sleeps) == 5
        assert list(tmp_path.glob("*.tmp.*")) == []


class TestV140CliLazyVerifyAnchors:
    """T012 (US2 / FR-006, FR-007, FR-015)."""

    def test_verify_anchors_cli_emits_lazy_metrics_and_outline_parity(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "cli_lazy_80p.pdf"
        doc = pymupdf.open()
        for i in range(1, 5):
            pg = doc.new_page(width=595, height=842)
            _insert_vn_text(pg, (72, 100), f"Bìa và phụ đầu {i}", fontsize=12)
        headings = {
            1: "Chương 1: Mở đầu quy trình",
            35: "Chương 2: Phân tích thực nghiệm",
            70: "Chương 3: Đánh giá tổng hợp",
        }
        for pr in range(1, 77):
            pg = doc.new_page(width=595, height=842)
            if pr in headings:
                _insert_vn_text(pg, (72, 100), headings[pr], fontsize=16, bold=True)
            _insert_vn_text(pg, (72, 150), f"Thân bài trang in {pr}", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        anchors_file = tmp_path / "anchors.json"
        calib_file = tmp_path / "calib.json"
        anchors_file.write_text(
            json.dumps(
                [
                    {"title": "Chương 1: Mở đầu quy trình", "printed_page": "1"},
                    {"title": "Chương 2: Phân tích thực nghiệm", "printed_page": "35"},
                    {"title": "Chương 3: Đánh giá tổng hợp", "printed_page": "70"},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_anc = _run_cli(
            "verify-anchors",
            "--pdf", str(pdf_path),
            "--anchors", str(anchors_file),
            "--window", "5",
            "--out", str(calib_file),
        )
        assert p_anc.returncode == 0, p_anc.stderr + p_anc.stdout
        stdout_anc = json.loads(p_anc.stdout)
        calib = json.loads(calib_file.read_text(encoding="utf-8"))
        assert calib["lazy_fallback_triggered"] is False
        assert 0 < calib["pages_extracted"] < 80
        assert stdout_anc["lazy_fallback_triggered"] is False
        assert stdout_anc["pages_extracted"] == calib["pages_extracted"]

        outline_file = tmp_path / "outline.json"
        ver_file = tmp_path / "outline_verify.json"
        outline_file.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(pdf_path),
                    "extraction_tier": "printed_toc",
                    "chunked": False,
                    "confidence": "high",
                    "entries": [
                        {"level": 1, "title": "Chương 1: Mở đầu quy trình", "page": 5},
                        {"level": 1, "title": "Chương 2: Phân tích thực nghiệm", "page": 39},
                        {"level": 1, "title": "Chương 3: Đánh giá tổng hợp", "page": 74},
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        p_out = _run_cli(
            "verify-anchors",
            "--pdf", str(pdf_path),
            "--outline", str(outline_file),
            "--out", str(ver_file),
        )
        assert p_out.returncode == 0, p_out.stderr + p_out.stdout
        stdout_out = json.loads(p_out.stdout)
        assert stdout_out["mode"] == "outline"
        assert stdout_out["exact_count"] == 3
        assert stdout_out["verified_rate"] == 1.0


class TestV140CliProbeOcrLayeredEcho:
    """T017 (US3 / FR-009, FR-015)."""

    def test_probe_cli_stdout_echoes_ocr_layered_and_producer(self, tmp_path: Path) -> None:
        from conftest import _insert_vn_text

        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 112), False)
        pix.set_rect(pix.irect, (250, 250, 250))
        img_png = pix.tobytes("png")

        ocr_pdf = tmp_path / "cli_ocr_layered.pdf"
        doc = pymupdf.open()
        for i in range(1, 5):
            pg = doc.new_page(width=595, height=842)
            pg.insert_image(pg.rect, stream=img_png, keep_proportion=False)
            _insert_vn_text(pg, (72, 180), f"Nội dung chương {i} có lớp chữ nhận dạng ẩn.", fontsize=12)
        doc.set_metadata({"producer": "ABBYY FineReader 15"})
        doc.save(str(ocr_pdf))
        doc.close()

        out_json = tmp_path / "probe_ocr.json"
        proc = _run_cli("probe", "--pdf", str(ocr_pdf), "--out", str(out_json))
        assert proc.returncode == 0, proc.stderr + proc.stdout
        stdout_obj = json.loads(proc.stdout)
        manifest = json.loads(out_json.read_text(encoding="utf-8"))

        assert stdout_obj["ocr_verification_required"] is True
        assert stdout_obj["one_shot_eligible"] is False
        assert stdout_obj["text_health"]["is_ocr_layered"] is True
        assert stdout_obj["text_health"]["pdf_producer"] == "ABBYY FineReader 15"
        assert manifest["ocr_verification_required"] is True
        assert manifest["text_health"]["is_ocr_layered"] is True
        assert manifest["text_health"]["pdf_producer"] == "ABBYY FineReader 15"


class TestV141CliOutlineVerifyContract:
    """T008 (US2 / QA-025 / FR-005, FR-006, FR-007, FR-010, FR-011)."""

    def test_verify_anchors_outline_cli_schema_distant_misplaced_wrappers_and_catalog_short_core(
        self, tmp_path: Path
    ) -> None:
        from conftest import _insert_vn_text

        pdf_path = tmp_path / "cli_v141_outline_verify_65p.pdf"
        doc = pymupdf.open()
        for p in range(1, 66):
            pg = doc.new_page(width=595, height=842)
            if p == 5:
                _insert_vn_text(pg, (72, 95), "Và (Cây)", fontsize=16, bold=True)
            elif p == 6:
                for row in range(6):
                    _insert_vn_text(
                        pg,
                        (72, 110 + row * 22),
                        "Đoạn văn xuôi nhắc đến câu vè dân gian trong y học cổ truyền.",
                        fontsize=11,
                    )
                continue
            elif p == 7:
                _insert_vn_text(pg, (72, 95), "Mí", fontsize=16, bold=True)
            elif p == 8:
                _insert_vn_text(pg, (72, 95), "TỈNH HOA ĐẸP", fontsize=16, bold=True)
            elif p == 50:
                _insert_vn_text(pg, (72, 95), "Trang bìa", fontsize=16, bold=True)
                _insert_vn_text(pg, (72, 130), "Vần M", fontsize=16, bold=True)
            elif p == 55:
                _insert_vn_text(pg, (72, 170), "Cây Bạch Truật Quý Hiếm", fontsize=16, bold=True)
            for row in range(4):
                _insert_vn_text(pg, (72, 240 + row * 22), f"Nội dung thân bài trang {p} dòng {row + 1}.", fontsize=11)
        doc.save(str(pdf_path))
        doc.close()

        outline_file = tmp_path / "outline_v141.json"
        outline_data = {
            "schema_version": "1.0",
            "source_pdf": str(pdf_path),
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "medium",
            "entries": [
                {"level": 1, "title": "Trang bìa", "page": 1, "printed_page": None},
                {"level": 1, "title": "Vần M", "page": 4, "printed_page": None},
                {"level": 2, "title": "1. Và", "page": 5, "printed_page": "5"},
                {"level": 2, "title": "99. Vè", "page": 6, "printed_page": "6"},
                {"level": 2, "title": "145. Mí", "page": 7, "printed_page": "7"},
                {"level": 2, "title": "401. Tinh hoa đẹp", "page": 8, "printed_page": "8"},
                {"level": 2, "title": "305. Cây Bạch Truật Quý Hiếm", "page": 10, "printed_page": "10"},
            ],
        }
        outline_file.write_text(json.dumps(outline_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outline_bytes_before = outline_file.read_bytes()

        report_file = tmp_path / "verify_v141_report.json"
        proc = _run_cli(
            "verify-anchors",
            "--pdf",
            str(pdf_path),
            "--outline",
            str(outline_file),
            "--local-window",
            "0",
            "--window",
            "25",
            "--out",
            str(report_file),
        )
        assert proc.returncode == 0, proc.stderr + proc.stdout
        assert outline_file.read_bytes() == outline_bytes_before

        stdout_obj = json.loads(proc.stdout)
        assert stdout_obj["status"] == "OK"
        assert stdout_obj["mode"] == "outline"
        assert stdout_obj["entries_checked"] == 7
        assert stdout_obj["exact_count"] == 3
        assert stdout_obj["shifted_count"] == 0
        assert stdout_obj["misplaced_count"] == 1
        assert stdout_obj["unmatched_count"] == 3

        report = json.loads(report_file.read_text(encoding="utf-8"))
        # Preserve 100% JSON report schema compatibility per contracts/cli-contract.md
        expected_top_keys = {
            "mode",
            "source_pdf",
            "entries_checked",
            "exact_count",
            "shifted_count",
            "misplaced_count",
            "unmatched_count",
            "verified_rate",
            "locatable_rate",
            "local_window",
            "entry_results",
            "anomalies",
        }
        assert set(report.keys()) == expected_top_keys
        expected_entry_keys = {
            "index",
            "level",
            "title",
            "expected_page",
            "printed_page",
            "status",
            "matched_page",
            "suggested_page",
            "drift",
            "similarity",
            "page_label_corroborated",
            "warning",
        }
        for er in report["entry_results"]:
            assert set(er.keys()) == expected_entry_keys

        by_title = {r["title"]: r for r in report["entry_results"]}
        assert by_title["Trang bìa"]["status"] == "unmatched"
        assert by_title["Vần M"]["status"] == "unmatched"
        assert by_title["1. Và"]["status"] == "exact" and by_title["1. Và"]["matched_page"] == 5
        assert by_title["99. Vè"]["status"] == "unmatched" and by_title["99. Vè"]["matched_page"] is None
        assert by_title["145. Mí"]["status"] == "exact" and by_title["145. Mí"]["matched_page"] == 7
        assert by_title["401. Tinh hoa đẹp"]["status"] == "exact" and by_title["401. Tinh hoa đẹp"]["matched_page"] == 8
        r305 = by_title["305. Cây Bạch Truật Quý Hiếm"]
        assert r305["status"] == "misplaced"
        assert r305["matched_page"] == 55
        assert r305["suggested_page"] == 55
        assert r305["drift"] == 45


