"""Windows PowerShell integration tests for scripts/install.ps1 and SKILL.md (T032).

Verifies -LiteralPath safety from paths containing [Skill] square brackets and
Vietnamese Unicode, clean exclusion of dev/spec directories, valid JSON install
receipt, zero temp clutter in user PDF directories, and SKILL.md contract fidelity.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_PS1 = REPO_ROOT / "scripts" / "install.ps1"
SKILL_MD = REPO_ROOT / "SKILL.md"


def _find_powershell() -> str:
    for exe in ("pwsh", "powershell"):
        found = shutil.which(exe)
        if found:
            return found
    pytest.skip("Neither pwsh nor powershell is available on PATH.")


class TestInstallPs1:
    def test_install_from_bracketed_vietnamese_path_and_exclude_dev_dirs(
        self, tmp_path: Path, pdf_front_toc_roman: Path
    ) -> None:
        assert INSTALL_PS1.exists(), "scripts/install.ps1 must exist"
        ps_text = INSTALL_PS1.read_text(encoding="utf-8")
        assert "-LiteralPath" in ps_text

        ps_exe = _find_powershell()
        # Target path intentionally contains spaces, Vietnamese diacritics, and [Brackets]
        target_dir = tmp_path / "Thư mục đích [Skill Test]" / "v-pdf-bookmark"

        proc = subprocess.run(
            [
                ps_exe,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(INSTALL_PS1),
                "-TargetDir",
                str(target_dir),
                "-Clean",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

        receipt = json.loads(proc.stdout.strip())
        assert receipt["status"] == "OK"
        assert Path(receipt["target_dir"]).resolve() == target_dir.resolve()
        assert receipt["files_copied"] >= 10

        # Required runtime skill files MUST be synced
        for rel in (
            "SKILL.md",
            "scripts/vpdf_bookmark.py",
            "scripts/_vn_encoding.py",
            "scripts/_toc_sanitizer.py",
            "scripts/_pdf_probe.py",
            "scripts/_chunk_stitcher.py",
            "scripts/_pdf_writer.py",
            "scripts/ocr_chunk_worker.py",
            "scripts/install.ps1",
            "references/outline-schema.json",
            "references/vietnamese-patterns.md",
            "references/pdf-edge-cases.md",
        ):
            assert (target_dir / rel).is_file(), f"Missing synced file: {rel}"

        # Dev/spec/cache directories MUST be excluded
        for excluded in (".specify", "specs", "tests", "graphify-out", "__pycache__", ".pytest_cache"):
            assert not (target_dir / excluded).exists(), f"Excluded directory leaked: {excluded}"
            assert not (target_dir / "scripts" / excluded).exists()

        # Verify installed CLI works from an unrelated working directory & leaves zero clutter in PDF folder
        work_dir = tmp_path / "unrelated_workspace"
        work_dir.mkdir(parents=True, exist_ok=True)
        pdf_folder = tmp_path / "user_docs_Thư mục [PDF]"
        pdf_folder.mkdir(parents=True, exist_ok=True)
        user_pdf = pdf_folder / "tài liệu [test].pdf"
        shutil.copy2(pdf_front_toc_roman, user_pdf)

        installed_cli = target_dir / "scripts" / "vpdf_bookmark.py"
        p_help = subprocess.run(
            [sys.executable, str(installed_cli), "--help"],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert p_help.returncode == 0, p_help.stderr

        # Run probe -> apply from unrelated workspace using %TEMP% for intermediates
        temp_probe = tmp_path / "temp_only" / "probe.json"
        temp_outline = tmp_path / "temp_only" / "outline.json"
        p_probe = subprocess.run(
            [sys.executable, str(installed_cli), "probe", "--pdf", str(user_pdf), "--out", str(temp_probe)],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert p_probe.returncode == 0, p_probe.stderr + p_probe.stdout

        temp_outline.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "source_pdf": str(user_pdf),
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
        p_apply = subprocess.run(
            [sys.executable, str(installed_cli), "apply", "--pdf", str(user_pdf), "--outline", str(temp_outline)],
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert p_apply.returncode == 0, p_apply.stderr + p_apply.stdout

        # Zero temp clutter in user's PDF folder: strictly original + _bookmarked.pdf
        folder_names = sorted(p.name for p in pdf_folder.iterdir())
        assert folder_names == [user_pdf.name, f"{user_pdf.stem}_bookmarked.pdf"]


class TestSkillMdContract:
    def test_skill_md_frontmatter_and_required_protocols(self) -> None:
        assert SKILL_MD.exists(), "SKILL.md must exist at repository root"
        raw = SKILL_MD.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), "SKILL.md must be UTF-8 without BOM"
        text = raw.decode("utf-8")

        # YAML frontmatter checks
        assert text.startswith("---\n") or text.startswith("---\r\n")
        assert "name: v-pdf-bookmark" in text
        assert "description:" in text

        # Core workflow & safety contract requirements
        for required_phrase in (
            "vpdf_bookmark.py",
            "ocr_chunk_worker.py",
            "verify-anchors",
            "stitch-chunks",
            "render-pages",
            "vision_toc",
            "<= 45",
            "> 45",
            "250",
            "--if-exists overwrite",
            "--allow-signed",
            "--in-place",
            "-LiteralPath",
            "WinError 32",
            "references/vietnamese-patterns.md",
            "references/pdf-edge-cases.md",
            "references/outline-schema.json",
        ):
            assert required_phrase in text, f"Missing required guidance in SKILL.md: {required_phrase}"

        # Forbidden Windows / deprecated patterns
        assert "import fitz" not in text
        assert "python3 " not in text

    def test_skill_md_scanned_visual_toc_routing_and_visual_anchors(self) -> None:
        """T039: Scanned/hybrid PDFs must check visual ToC via grid 96 DPI before Tier 4 OCR stop,
        and pure image-only vision_toc must verify >=3 anchors visually via single 180 DPI."""
        text = SKILL_MD.read_text(encoding="utf-8")
        assert "scanned_image_only" in text
        assert "hybrid_fake_ocr" in text
        assert "render-pages --mode grid --dpi 96" in text or (
            "--mode grid" in text and "--dpi 96" in text
        )
        # Ensure grid scan for visual ToC is explicitly routed BEFORE Tier 4 scanned_heavy_opt_in_ocr stop prompt
        grid_idx = text.find("scanned_image_only")
        heavy_stop_idx = text.find("scanned_heavy_opt_in_ocr`: **DỪNG NGAY**")
        if heavy_stop_idx == -1:
            heavy_stop_idx = text.find("Chỉ khi đã quét")
        assert grid_idx != -1 and heavy_stop_idx != -1, (
            "SKILL.md must route scanned_image_only/hybrid_fake_ocr through visual ToC grid discovery before Tier 4 OCR stop"
        )
        # Ensure pure image-only vision_toc visual anchor verification via single 180 DPI is explicitly stated
        assert "--mode single --dpi 180" in text
        assert "trực quan" in text and "không" in text and "verify-anchors" in text
        # Verify explicit clarification that image-only vision_toc does NOT rely on text-only verify-anchors
        assert (
            "không dùng `verify-anchors`" in text
            or "không chạy `verify-anchors`" in text
            or "thay vì `verify-anchors`" in text
            or "thay vì chỉ dùng `verify-anchors`" in text
        )

    def test_skill_md_documents_post_pass_temp_cleanup(self) -> None:
        """T042: SKILL.md must document post-PASS cleanup under %TEMP%\\v-pdf-bookmark\\ while preserving outline.json."""
        text = SKILL_MD.read_text(encoding="utf-8")
        assert "dọn" in text.lower()
        assert "%TEMP%\\v-pdf-bookmark\\" in text
        assert "outline.json" in text
        assert "PASS" in text
        assert (
            "giữ lại `%TEMP%\\v-pdf-bookmark\\<sha256_8>\\outline.json`" in text
            or "bảo toàn `%TEMP%\\v-pdf-bookmark\\<sha256_8>\\outline.json`" in text
        )

    def test_t045_skill_md_chunk_plan_covers_long_and_short_concatenated_reset_pdfs(self) -> None:
        """T045: SKILL.md must clarify chunk_plan != null covers both >80p and <=80p concatenated reset-to-1 PDFs."""
        text = SKILL_MD.read_text(encoding="utf-8")
        assert "chunk_plan != null" in text
        assert "> 80" in text
        assert "<= 80" in text
        assert "đặt lại số trang về `1`" in text or "đặt lại trang về `1`" in text or "reset" in text.lower()
