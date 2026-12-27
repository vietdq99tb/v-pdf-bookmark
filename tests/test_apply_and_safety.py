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


