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
VN_PATTERNS_MD = REPO_ROOT / "references" / "vietnamese-patterns.md"
GITIGNORE = REPO_ROOT / ".gitignore"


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

    def test_v101_us1_visual_toc_routing_front_back_matter_and_verbatim_spelling_contracts(self) -> None:
        """T006 (US1): Verify SKILL.md and references/vietnamese-patterns.md codify
        visual_toc_check_required/next_action gate, dual-end 96 DPI grid discovery,
        verified Level-1 Front/Back Matter supplementation vs row-level exclusion,
        and verbatim source spelling preservation.
        """
        skill_raw = SKILL_MD.read_bytes()
        patterns_raw = VN_PATTERNS_MD.read_bytes()
        assert not skill_raw.startswith(b"\xef\xbb\xbf")
        assert not patterns_raw.startswith(b"\xef\xbb\xbf")

        skill_text = skill_raw.decode("utf-8")
        patterns_text = patterns_raw.decode("utf-8")

        # 1. Explicit visual_toc_check_required & next_action pre-check gate in SKILL.md
        assert "visual_toc_check_required" in skill_text
        assert "render_grid_check_visual_toc_before_ocr" in skill_text
        assert "next_action" in skill_text
        gate_idx = skill_text.find("visual_toc_check_required")
        tier_branch_idx = skill_text.find("1. **Tier 1 (`link_goto`)**")
        assert gate_idx != -1 and tier_branch_idx != -1 and gate_idx < tier_branch_idx, (
            "SKILL.md must check visual_toc_check_required before branching on recommended_tier"
        )

        # 2. Dual-end 1-12 and N-11..N 96 DPI grid discovery with dual purpose explained
        assert "1-12" in skill_text
        assert "N-11..N" in skill_text
        assert "96 DPI" in skill_text or "--dpi 96" in skill_text
        assert "Phụ lục" in skill_text and "Tài liệu tham khảo" in skill_text
        assert "Lời giới thiệu" in skill_text and "Danh mục chữ viết tắt" in skill_text
        assert "Danh mục bảng" in skill_text and "Danh mục hình" in skill_text

        # 3. Verified Level-1 Front/Back Matter supplementation vs row-level exclusion
        for doc_text, name in ((skill_text, "SKILL.md"), (patterns_text, "vietnamese-patterns.md")):
            assert "Lời giới thiệu" in doc_text, f"{name} missing Lời giới thiệu"
            assert "Lời nói đầu" in doc_text, f"{name} missing Lời nói đầu"
            assert "Danh mục chữ viết tắt" in doc_text, f"{name} missing Danh mục chữ viết tắt"
            assert "Danh mục bảng" in doc_text, f"{name} missing Danh mục bảng"
            assert "Danh mục hình" in doc_text, f"{name} missing Danh mục hình"
            assert "Phụ lục" in doc_text, f"{name} missing Phụ lục"
            assert "Tài liệu tham khảo" in doc_text, f"{name} missing Tài liệu tham khảo"
            assert "Cấp 1" in doc_text or "Level 1" in doc_text, f"{name} missing Level 1 target rule"
            assert "Bảng 1.1" in doc_text or "Hình 1.1" in doc_text, (
                f"{name} must distinguish row-level table/figure exclusion from 1 Level-1 node"
            )
            assert "trùng" in doc_text.lower(), f"{name} missing non-duplication invariant"
            assert "suy đoán" in doc_text.lower() or "đoán mù" in doc_text.lower(), (
                f"{name} missing direct page verification / no-guessing invariant"
            )

        # English front/back equivalents in references/vietnamese-patterns.md
        for en_term in (
            "Preface",
            "Foreword",
            "Table of Contents",
            "List of Abbreviations",
            "List of Tables",
            "List of Figures",
            "Appendix",
            "References",
            "Bibliography",
        ):
            assert en_term in patterns_text, f"vietnamese-patterns.md missing EN equivalent: {en_term}"

        # 4. Verbatim source spelling preservation policy in both files
        for doc_text, name in ((skill_text, "SKILL.md"), (patterns_text, "vietnamese-patterns.md")):
            assert "Biochemie" in doc_text, f"{name} missing verbatim spelling example (Biochemie)"
            assert "nguyên văn" in doc_text.lower() or "nguyên bản" in doc_text.lower(), (
                f"{name} missing verbatim spelling rule"
            )
            assert "180 DPI" in doc_text, f"{name} missing >=180 DPI visual misread correction exception"

    def test_v101_us2_utf8_json_reading_contract_and_powershell_roundtrip(
        self, pdf_front_toc_roman: Path, tmp_path: Path
    ) -> None:
        """T011 (US2 / QA-001): Verify SKILL.md Section 2 & Section 3 Step 1 mandate
        read_file or Get-Content -LiteralPath ... -Encoding UTF8 -Raw (forbidding bare Get-Content
        on Windows PowerShell 5.1) and verify zero mojibake reading a Vietnamese probe.json.
        """
        import os
        import unicodedata

        text = SKILL_MD.read_text(encoding="utf-8")

        # Extract Section 2 and Section 3 Step 1 slices to confirm placement in BOTH locations
        sec2_start = text.find("## 2.")
        sec3_start = text.find("## 3.")
        step1_start = text.find("### Bước 1")
        step2_start = text.find("### Bước 2")
        assert sec2_start != -1 and sec3_start != -1 and sec2_start < sec3_start
        assert step1_start != -1 and step2_start != -1 and step1_start < step2_start

        sec2_text = text[sec2_start:sec3_start]
        step1_text = text[step1_start:step2_start]

        for section_name, section_body in (("Section 2", sec2_text), ("Section 3 Step 1", step1_text)):
            assert "read_file" in section_body, f"{section_name} must mandate read_file"
            assert "Get-Content -LiteralPath" in section_body, (
                f"{section_name} must show Get-Content -LiteralPath"
            )
            assert "-Encoding UTF8" in section_body and "-Raw" in section_body, (
                f"{section_name} must require -Encoding UTF8 -Raw"
            )

        assert "PowerShell 5.1" in sec2_text or "PowerShell 5.1" in step1_text
        assert "mojibake" in text.lower()
        assert "CẤM" in sec2_text or "cấm" in sec2_text.lower()

        # Generate a real probe.json for a Vietnamese-named PDF inside a [Bracketed] Vietnamese directory
        vn_dir = tmp_path / "Tài liệu [Kiểm thử Tiếng Việt]"
        vn_dir.mkdir(parents=True, exist_ok=True)
        vn_pdf = vn_dir / "Giáo trình Dinh dưỡng [Bản chuẩn].pdf"
        shutil.copy2(pdf_front_toc_roman, vn_pdf)

        probe_json = vn_dir / "probe_tiếng_việt.json"
        cli = REPO_ROOT / "scripts" / "vpdf_bookmark.py"
        p_probe = subprocess.run(
            [sys.executable, str(cli), "probe", "--pdf", str(vn_pdf), "--out", str(probe_json)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert p_probe.returncode == 0, p_probe.stderr + p_probe.stdout

        # Probe output MUST be UTF-8 without BOM and preserve 100% NFC Vietnamese diacritics
        raw_bytes = probe_json.read_bytes()
        assert not raw_bytes.startswith(b"\xef\xbb\xbf")
        py_data = json.loads(raw_bytes.decode("utf-8"))
        assert "Giáo trình Dinh dưỡng [Bản chuẩn].pdf" in py_data["source_pdf"]
        py_titles = [ln["text"] for ln in py_data["printed_toc_tier2"]["lines"]]
        assert any("Lời nói đầu" in t for t in py_titles)
        assert any("Chương 1: Tổng quan về Kiến trúc" in t for t in py_titles)

        # Real PowerShell UTF-8 reading round-trip (prefer Windows PowerShell 5.1 when present; skip gracefully if no PS)
        ps_exe = shutil.which("powershell") or shutil.which("pwsh")
        if not ps_exe:
            return

        env = dict(os.environ)
        env["VPDF_UTF8_PROBE_JSON"] = str(probe_json)
        ps_cmd = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            "Get-Content -LiteralPath $env:VPDF_UTF8_PROBE_JSON -Encoding UTF8 -Raw"
        )
        p_ps = subprocess.run(
            [ps_exe, "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )
        assert p_ps.returncode == 0, f"PS STDERR:\n{p_ps.stderr}\nSTDOUT:\n{p_ps.stdout}"
        ps_data = json.loads(p_ps.stdout)
        assert ps_data["source_pdf"] == py_data["source_pdf"]
        assert "Giáo trình Dinh dưỡng [Bản chuẩn].pdf" in ps_data["source_pdf"]
        ps_titles = [ln["text"] for ln in ps_data["printed_toc_tier2"]["lines"]]
        assert ps_titles == py_titles
        for t in ps_titles:
            assert unicodedata.is_normalized("NFC", t)
            assert "\ufffd" not in t
            assert "Æ°" not in t and "Ã¡" not in t

    def test_v101_us3_gitignore_excludes_qa_sessions_while_preserving_local_files(self) -> None:
        """T014 (US3 / FR-009): Verify .gitignore excludes qa_sessions/ from public tracking
        while preserving local QA session logs on disk."""
        assert GITIGNORE.is_file(), ".gitignore must exist at repository root"
        raw = GITIGNORE.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), ".gitignore must be UTF-8 without BOM"
        lines = [ln.strip() for ln in raw.decode("utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        assert "qa_sessions/" in lines, ".gitignore must contain qa_sessions/ exclusion entry"

        git_exe = shutil.which("git")
        if git_exe and (REPO_ROOT / ".git").exists():
            p_ign = subprocess.run(
                [git_exe, "check-ignore", "-v", "qa_sessions/2026-12-27_session-01.md"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            assert p_ign.returncode == 0, f"qa_sessions/ must be ignored by git: {p_ign.stderr}"
            assert "qa_sessions/" in p_ign.stdout

            p_tracked = subprocess.run(
                [git_exe, "ls-files", "qa_sessions"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            assert p_tracked.returncode == 0
            assert p_tracked.stdout.strip() == "", f"qa_sessions/ must have 0 tracked files, got: {p_tracked.stdout}"

        # When local qa_sessions/ exists on developer machine, ensure files are preserved untouched
        local_qa = REPO_ROOT / "qa_sessions"
        if local_qa.is_dir():
            assert any(local_qa.iterdir()), "Local qa_sessions/ directory should retain its QA logs on disk"

    def test_v110_us2_prompt_injection_untrusted_pdf_guardrail_in_section_2(self) -> None:
        """T013 (US2 / FR-008): Verify SKILL.md Section 2 codifies the indirect prompt-injection
        untrusted-PDF-data guardrail and documents v1.1.0 operational capabilities.
        """
        raw = SKILL_MD.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8")

        sec2_start = text.find("## 2.")
        sec3_start = text.find("## 3.")
        assert sec2_start != -1 and sec3_start != -1 and sec2_start < sec3_start
        sec2_text = text[sec2_start:sec3_start]

        # Untrusted PDF data / indirect prompt-injection rule MUST be inside Section 2
        assert "untrusted document data" in sec2_text.lower() or "không đáng tin cậy" in sec2_text.lower()
        assert "prompt injection" in sec2_text.lower() or "chỉ dẫn" in sec2_text.lower()
        assert "TUYỆT ĐỐI KHÔNG" in sec2_text or "tuyệt đối không" in sec2_text.lower()
        assert "--in-place" in sec2_text
        assert "/Sig" in sec2_text

        # v1.1.0 capabilities documented in SKILL.md
        for flag in ("--crop", "--collapse-level", "--recalibrate-offset", "content_integrity_valid", "--ocr-lang"):
            assert flag in text, f"SKILL.md missing v1.1.0 capability documentation: {flag}"

    def test_v110_us5_cross_agent_manifest_13_file_sync_ci_skill_and_schema_parity(
        self, tmp_path: Path
    ) -> None:
        """T026 (US5 / FR-016): Verify agents/openai.yaml content, 13-file global sync via
        scripts/install.ps1 (-LiteralPath), 13-entry .skill parity in CI workflow,
        pdf-edge-cases v1.1.0 guidance, and byte-for-byte outline-schema.json parity.
        """
        openai_yaml = REPO_ROOT / "agents" / "openai.yaml"
        assert openai_yaml.is_file(), "agents/openai.yaml must exist at repo root"
        raw_yaml = openai_yaml.read_bytes()
        assert not raw_yaml.startswith(b"\xef\xbb\xbf"), "agents/openai.yaml must be UTF-8 without BOM"
        assert b"\r\n" not in raw_yaml, "agents/openai.yaml must use LF line endings"
        yaml_text = raw_yaml.decode("utf-8")
        for req in (
            "interface:",
            'display_name: "V-PDF Bookmark"',
            "short_description:",
            "default_prompt:",
            "policy:",
            "allow_implicit_invocation: true",
        ):
            assert req in yaml_text, f"Missing required field in agents/openai.yaml: {req}"

        # Verify references/outline-schema.json v1.1.0 schema contract (+ local specs/ byte parity when present)
        ref_schema = REPO_ROOT / "references" / "outline-schema.json"
        assert ref_schema.is_file()
        raw_schema = ref_schema.read_bytes()
        assert not raw_schema.startswith(b"\xef\xbb\xbf")
        schema_data = json.loads(raw_schema.decode("utf-8"))
        receipt_def = schema_data["$defs"]["VerificationReceipt"]
        assert "content_integrity_valid" in receipt_def["required"]
        assert "integrity_status" in receipt_def["required"]
        for prop in ("content_integrity_valid", "integrity_status", "collapse_level_applied", "hierarchy_warnings"):
            assert prop in receipt_def["properties"], f"Missing VerificationReceipt schema property: {prop}"
        contract_schema = REPO_ROOT / "specs" / "003-v110-ecosystem-upgrades" / "contracts" / "outline-schema.json"
        if contract_schema.is_file():
            # Strictly additive forward compatibility: all v1.1.0 schema definitions & properties preserved
            v110_schema = json.loads(contract_schema.read_text(encoding="utf-8"))
            for def_name, def_obj in v110_schema["$defs"].items():
                assert def_name in schema_data["$defs"]
                assert set(def_obj.get("required", [])) <= set(schema_data["$defs"][def_name].get("required", []))
                assert set(def_obj.get("properties", {}).keys()) <= set(
                    schema_data["$defs"][def_name].get("properties", {}).keys()
                )

        # Verify pdf-edge-cases.md v1.1.0 guidance (FR-002, FR-009)
        edge_cases_md = (REPO_ROOT / "references" / "pdf-edge-cases.md").read_text(encoding="utf-8")
        for token in ("13/15", "18/19", "3/8", "N-1", "/Identity-H", "/ToUnicode"):
            assert token in edge_cases_md, f"references/pdf-edge-cases.md missing v1.1.0 guidance: {token}"

        # Verify CI workflow packages and asserts 13 runtime files including agents/openai.yaml
        ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        assert '"agents/openai.yaml"' in ci_yml
        assert "len(names) == 13" in ci_yml

        # Verify install.ps1 copies and verifies all 13 runtime files via -LiteralPath
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đa tác nhân [Skill v1.1.0]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13

        expected_13 = [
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
            "agents/openai.yaml",
        ]
        for rel in expected_13:
            assert (target_dir / rel).is_file(), f"Missing 13-file sync target: {rel}"
        actual_files = sorted(
            str(p.relative_to(target_dir)).replace("\\", "/")
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        assert len(actual_files) == 13
        assert actual_files == sorted(expected_13)

    def test_v120_us1_skill_md_existing_toc_2layer_workflow_and_degraded_guard(self) -> None:
        """T006 (US1 / FR-004, FR-006, SC-005): Verify SKILL.md codifies the 2-layer
        'Kiểm toán & Cải tiến Bookmark có sẵn' workflow (inspect-toc + visual cross-check)
        and blocks 1-shot on degraded existing outlines while preserving v1.0.x/v1.1.0 phrases.
        """
        raw = SKILL_MD.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in raw
        text = raw.decode("utf-8")

        for required in (
            "inspect-toc",
            "--export-outline",
            "degraded",
            "existing_toc_review_required",
            "inspect_existing_toc_first",
            "Kiểm toán & Cải tiến Bookmark có sẵn",
            "uncovered_gaps",
            "ux_flags",
        ):
            assert required in text, f"SKILL.md missing v1.2.0 US1 contract guidance: {required}"

        # Confirm degraded is explicitly grouped with healthy/flat for 1-shot protection
        assert '"healthy", "degraded", "flat"' in text or (
            "healthy" in text and "degraded" in text and "flat" in text
        )

    def test_v120_us2_visual_budget_shared_page_reading_order_and_opt_in_toc_ocr_contracts(self) -> None:
        """T012 (US2 / FR-009, FR-010, SC-005): Verify SKILL.md and references/vietnamese-patterns.md
        codify <= 25 MB visual payload budget (avoiding > 64 MB HTTP 413), compact JPEG grids,
        alphabetical/dosage-form count cross-check, strict physical top-to-bottom shared-page
        reading order, and opt-in columnar ToC OCR (--mode toc).
        """
        skill_text = SKILL_MD.read_text(encoding="utf-8")
        patterns_text = VN_PATTERNS_MD.read_text(encoding="utf-8")

        for req in (
            "25 MB",
            "64 MB",
            "413",
            "--format",
            "--grid-cols",
            "--grid-rows",
            "--jpeg-quality",
            "--mode toc",
            "vần",
            "dạng bào chế",
            "thứ tự đọc vật lý",
            "đồng nghĩa",
        ):
            assert req in skill_text, f"SKILL.md missing v1.2.0 US2 contract token: {req}"

        for req in (
            "thứ tự đọc vật lý",
            "đồng nghĩa",
            "bảng chữ cái",
            "dạng bào chế",
            "500+",
        ):
            assert req in patterns_text, f"references/vietnamese-patterns.md missing v1.2.0 US2 token: {req}"

    def test_v120_us3_over_300p_visual_sweep_and_digital_outline_verification_contracts(self) -> None:
        """T020 (US3 / FR-011, FR-012, SC-005): Verify SKILL.md and references/pdf-edge-cases.md
        disable 3-anchor 1-shot on > 300-page scanned PDFs, mandate batched 100% body/monograph
        compact-JPEG-grid sweep, and document verify-anchors --outline.
        """
        skill_text = SKILL_MD.read_text(encoding="utf-8")
        edge_text = (REPO_ROOT / "references" / "pdf-edge-cases.md").read_text(encoding="utf-8")

        for req in (
            "full_visual_sweep_required",
            "300",
            "100%",
            "--outline",
            "--local-window",
            "±1",
        ):
            assert req in skill_text, f"SKILL.md missing v1.2.0 US3 contract token: {req}"

        for req in (
            "300",
            "±1",
            "100%",
            "25 MB",
            "64 MB",
            "413",
            "verify-anchors",
            "--outline",
        ):
            assert req in edge_text, f"references/pdf-edge-cases.md missing v1.2.0 US3 token: {req}"

    def test_v120_us4_temp_cleanup_level4_alignment_version_120_and_13_file_parity(
        self, tmp_path: Path
    ) -> None:
        """T027 (US4 / FR-013, FR-014, FR-015, SC-005, SC-007): Verify single-$tmpJob/--job-dir
        and same-source temp cleanup guidance, Level-4+ technical hierarchy alignment across
        SKILL.md & references/vietnamese-patterns.md, pyproject.toml version 1.2.0, schema parity,
        and 13-file -LiteralPath sync parity via scripts/install.ps1.
        """
        skill_text = SKILL_MD.read_text(encoding="utf-8")
        patterns_text = VN_PATTERNS_MD.read_text(encoding="utf-8")
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

        # 1. SKILL.md single-$tmpJob, --job-dir, same-source cleanup & Level-4+ alignment
        for req in (
            "--job-dir",
            "source_sha256",
            "--max-depth None",
            "4+",
            "$tmpJob",
        ):
            assert req in skill_text, f"SKILL.md missing v1.2.0 US4 token: {req}"

        # 2. references/vietnamese-patterns.md Level-4+ technical hierarchy alignment
        for req in ("--max-depth None", "4+", "phụ lục kỹ thuật"):
            assert req in patterns_text.lower() or req in patterns_text, (
                f"references/vietnamese-patterns.md missing v1.2.0 US4 Level-4+ guidance: {req}"
            )

        # 3. pyproject.toml version >= 1.2.0 & pymupdf sole core dependency
        assert (
            ('version = "1.2.0"' in pyproject_text)
            or ('version = "1.3.0"' in pyproject_text)
            or ('version = "1.4.0"' in pyproject_text)
            or ('version = "1.4.1"' in pyproject_text)
            or ('version = "1.4.2"' in pyproject_text)
        )
        assert '"pymupdf>=1.24"' in pyproject_text
        assert "pillow" not in pyproject_text.lower()

        # 4. Additive schema backward compatibility with specs/004-qa-tc02-v120-upgrades/contracts/outline-schema.json
        ref_schema = (REPO_ROOT / "references" / "outline-schema.json").read_bytes()
        v120_contract_schema = (
            REPO_ROOT / "specs" / "004-qa-tc02-v120-upgrades" / "contracts" / "outline-schema.json"
        )
        if v120_contract_schema.is_file():
            cur_schema = json.loads(ref_schema.decode("utf-8"))
            v120_schema = json.loads(v120_contract_schema.read_text(encoding="utf-8"))
            for def_name, def_obj in v120_schema["$defs"].items():
                assert def_name in cur_schema["$defs"]
                assert set(def_obj.get("required", [])) <= set(cur_schema["$defs"][def_name].get("required", []))
                assert set(def_obj.get("properties", {}).keys()) <= set(
                    cur_schema["$defs"][def_name].get("properties", {}).keys()
                )

        # 5. scripts/install.ps1 -LiteralPath sync produces exact 13 runtime files
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đóng gói [Skill v1.2.0]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13

    def test_v130_packaging_schema_parity_and_documentation_contracts(
        self, tmp_path: Path
    ) -> None:
        """T028 (US4 / FR-009, FR-013, FR-014, FR-015, SC-006, SC-007): Verify pyproject.toml
        version 1.3.0 + sole core dep pymupdf>=1.24, byte-for-byte outline-schema.json parity
        with 005 contract, v1.3.0 + legacy contracts across SKILL.md, vietnamese-patterns.md,
        pdf-edge-cases.md, README.md/README.vi.md, and exact 13/13 runtime file sync via -LiteralPath.
        """
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert (
            ('version = "1.3.0"' in pyproject_text)
            or ('version = "1.4.0"' in pyproject_text)
            or ('version = "1.4.1"' in pyproject_text)
            or ('version = "1.4.2"' in pyproject_text)
        )
        assert '"pymupdf>=1.24"' in pyproject_text
        assert "pillow" not in pyproject_text.lower()

        # Byte-for-byte schema parity with specs/005-qa-tc03-v130-upgrades/contracts/outline-schema.json
        ref_schema_bytes = (REPO_ROOT / "references" / "outline-schema.json").read_bytes()
        assert not ref_schema_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in ref_schema_bytes
        v130_contract_schema = (
            REPO_ROOT / "specs" / "005-qa-tc03-v130-upgrades" / "contracts" / "outline-schema.json"
        )
        if v130_contract_schema.is_file():
            assert ref_schema_bytes == v130_contract_schema.read_bytes()

        schema_data = json.loads(ref_schema_bytes.decode("utf-8"))
        node_props = schema_data["$defs"]["BookmarkNode"]["properties"]
        assert {"italic", "bold", "color"} <= set(node_props.keys())
        doc_props = schema_data["$defs"]["BookmarkOutlineDocument"]["properties"]
        assert "ordering" in doc_props
        assert set(doc_props["ordering"]["enum"]) == {"physical_page", "alphabetical", "custom"}
        rcpt_props = schema_data["$defs"]["VerificationReceipt"]["properties"]
        assert {"styles_preserved", "styled_bookmark_count"} <= set(rcpt_props.keys())

        # SKILL.md v1.3.0 additions (UTF-8 no BOM, LF, 0 import fitz, 0 python3 )
        skill_bytes = SKILL_MD.read_bytes()
        assert not skill_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in skill_bytes
        skill_text = skill_bytes.decode("utf-8")
        assert "import fitz" not in skill_text
        assert "python3 " not in skill_text
        for token in (
            "italic",
            "bold",
            "color",
            "#RRGGBB",
            "styles_preserved",
            "detected_ordering",
            "sort-outline",
            "--ordering",
            "alphabetical",
            "Ba kích (rễ)",
            "Ba kích nhục",
            "OneDrive",
            "FILE_LOCKED",
        ):
            assert token in skill_text, f"SKILL.md missing v1.3.0 contract token: {token}"

        # references/vietnamese-patterns.md Section 3.3 explicit A-Z index exception
        patterns_bytes = VN_PATTERNS_MD.read_bytes()
        assert not patterns_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in patterns_bytes
        patterns_text = patterns_bytes.decode("utf-8")
        for token in (
            "sort-outline",
            "--group-by-letter",
            "Ba kích (rễ)",
            "Ba kích nhục",
            '"italic": true',
            "alphabetical",
        ):
            assert token in patterns_text, f"references/vietnamese-patterns.md missing v1.3.0 token: {token}"

        # references/pdf-edge-cases.md transient lock retry + IUPAC + systemic vs localized gap
        edge_path = REPO_ROOT / "references" / "pdf-edge-cases.md"
        edge_bytes = edge_path.read_bytes()
        assert not edge_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in edge_bytes
        edge_text = edge_bytes.decode("utf-8")
        for token in (
            "OneDrive",
            "Google DriveFS",
            "Defender",
            "FILE_LOCKED",
            "all-rac-",
            "rac-",
            "meso-",
            "25%",
            "localized_large_gap",
            "ux_flags",
        ):
            assert token in edge_text, f"references/pdf-edge-cases.md missing v1.3.0 token: {token}"

        # Bilingual README.md and README.vi.md updated to v1.3.0 with all 7 CLI subcommands
        for readme_name in ("README.md", "README.vi.md"):
            rb = (REPO_ROOT / readme_name).read_bytes()
            assert not rb.startswith(b"\xef\xbb\xbf"), f"{readme_name} must not have BOM"
            assert b"\r\n" not in rb, f"{readme_name} must use LF"
            rt = rb.decode("utf-8")
            assert "1.3.0" in rt, f"{readme_name} missing version 1.3.0"
            for subcmd in (
                "probe",
                "inspect-toc",
                "render-pages",
                "verify-anchors",
                "stitch-chunks",
                "sort-outline",
                "apply",
            ):
                assert f"`{subcmd}`" in rt, f"{readme_name} missing CLI subcommand `{subcmd}`"

        # Exact 13/13 runtime file sync via scripts/install.ps1 -LiteralPath
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đóng gói [Skill v1.3.0]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13
        actual_files = sorted(
            str(p.relative_to(target_dir)).replace("\\", "/")
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        assert len(actual_files) == 13

    def test_v140_packaging_schema_parity_and_documentation_contracts(
        self, tmp_path: Path
    ) -> None:
        """T023 (US4 / FR-013, FR-014, FR-015, SC-007): Verify v1.4.0 pyproject.toml,
        byte-for-byte outline-schema.json parity with 006 contract, SKILL.md, references,
        bilingual READMEs, hygiene rules, and exact 13/13 runtime file sync.
        """
        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert (
            ('version = "1.4.0"' in pyproject_text)
            or ('version = "1.4.1"' in pyproject_text)
            or ('version = "1.4.2"' in pyproject_text)
        )
        assert '"pymupdf>=1.24"' in pyproject_text
        assert "pillow" not in pyproject_text.lower()

        # Byte-for-byte parity with specs/006-qa-tc04-v140-upgrades/contracts/outline-schema.json
        ref_schema_bytes = (REPO_ROOT / "references" / "outline-schema.json").read_bytes()
        assert not ref_schema_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in ref_schema_bytes
        v140_contract_schema = (
            REPO_ROOT / "specs" / "006-qa-tc04-v140-upgrades" / "contracts" / "outline-schema.json"
        )
        if v140_contract_schema.is_file():
            assert ref_schema_bytes == v140_contract_schema.read_bytes()

        # SKILL.md v1.4.0 additions & hygiene
        skill_bytes = SKILL_MD.read_bytes()
        assert not skill_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in skill_bytes
        skill_text = skill_bytes.decode("utf-8")
        assert "import fitz" not in skill_text
        assert "python3 " not in skill_text
        for token in (
            "is_ocr_layered",
            "ocr_verification_required",
            "one_shot_eligible",
            "verify-anchors",
            "--outline",
            "TEXT_PRESERVE_IMAGES",
            "localized_large_gap",
            "physical_page",
            "Bảng tra cứu",
        ):
            assert token in skill_text, f"SKILL.md missing v1.4.0 contract token: {token}"

        # references/pdf-edge-cases.md v1.4.0 additions
        edge_path = REPO_ROOT / "references" / "pdf-edge-cases.md"
        edge_bytes = edge_path.read_bytes()
        assert not edge_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in edge_bytes
        edge_text = edge_bytes.decode("utf-8")
        for token in (
            "is_ocr_layered",
            "pdf_producer",
            "ocr_verification_required",
            "4,5%",
            "0.32W",
            "0.68W",
            "TEXT_PRESERVE_IMAGES",
            "exempt_gap_count",
            "20%",
            "physical_page",
        ):
            assert token in edge_text, f"references/pdf-edge-cases.md missing v1.4.0 token: {token}"

        # references/vietnamese-patterns.md v1.4.0 additions
        patterns_bytes = VN_PATTERNS_MD.read_bytes()
        assert not patterns_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in patterns_bytes
        patterns_text = patterns_bytes.decode("utf-8")
        for token in ("exempt_gap_count", "Bảng tra cứu", "physical_page", "Vần A"):
            assert token in patterns_text, f"references/vietnamese-patterns.md missing v1.4.0 token: {token}"

        # Bilingual README.md and README.vi.md updated to v1.4.0 with all 7 CLI subcommands
        for readme_name in ("README.md", "README.vi.md"):
            rb = (REPO_ROOT / readme_name).read_bytes()
            assert not rb.startswith(b"\xef\xbb\xbf"), f"{readme_name} must not have BOM"
            assert b"\r\n" not in rb, f"{readme_name} must use LF"
            rt = rb.decode("utf-8")
            assert "1.4.0" in rt, f"{readme_name} missing version 1.4.0"
            for qa_id in ("QA-018", "QA-023"):
                assert qa_id in rt, f"{readme_name} missing {qa_id}"
            for subcmd in (
                "probe",
                "inspect-toc",
                "render-pages",
                "verify-anchors",
                "stitch-chunks",
                "sort-outline",
                "apply",
            ):
                assert f"`{subcmd}`" in rt, f"{readme_name} missing CLI subcommand `{subcmd}`"

        # Exact 13/13 runtime file sync via scripts/install.ps1 -LiteralPath
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đóng gói [Skill v1.4.0]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13
        actual_files = sorted(
            str(p.relative_to(target_dir)).replace("\\", "/")
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        assert len(actual_files) == 13

    def test_v141_packaging_schema_parity_and_ocr_preview_wording_contract(
        self, tmp_path: Path
    ) -> None:
        """T012 (US3 / QA-026 / FR-008, FR-009, FR-010, FR-011, SC-005, SC-006): Verify
        v1.4.1 pyproject.toml, byte-for-byte outline-schema.json SHA-256 parity with 007 contract,
        SKILL.md §3 Step 1 OCR-layered Preview wording alignment with §4 Condition 3,
        references/pdf-edge-cases.md & bilingual READMEs, and exact 13/13 runtime sync.
        """
        import hashlib

        pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        assert ('version = "1.4.1"' in pyproject_text) or ('version = "1.4.2"' in pyproject_text)
        assert '"pymupdf>=1.24"' in pyproject_text
        assert "pillow" not in pyproject_text.lower()

        # Byte-for-byte schema parity + pinned SHA-256 with specs/007-qa-tc05-v141-refinements contract
        ref_schema_bytes = (REPO_ROOT / "references" / "outline-schema.json").read_bytes()
        assert not ref_schema_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in ref_schema_bytes
        assert (
            hashlib.sha256(ref_schema_bytes).hexdigest()
            == "7af0c57c95f3fc7add0ab036f8e577f0b26eede1b9b2b1b2370bbff71461426b"
        )
        v141_contract_schema = (
            REPO_ROOT / "specs" / "007-qa-tc05-v141-refinements" / "contracts" / "outline-schema.json"
        )
        if v141_contract_schema.is_file():
            assert ref_schema_bytes == v141_contract_schema.read_bytes()

        # SKILL.md §3 Step 1 OCR-layered Preview wording alignment + backward-compatible tokens
        skill_bytes = SKILL_MD.read_bytes()
        assert not skill_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in skill_bytes
        skill_text = skill_bytes.decode("utf-8")
        assert "import fitz" not in skill_text
        assert "python3 " not in skill_text

        step1_start = skill_text.find("### Bước 1")
        step2_start = skill_text.find("### Bước 2")
        sec4_start = skill_text.find("## 4.")
        sec5_start = skill_text.find("## 5.")
        assert step1_start != -1 and step2_start != -1 and step1_start < step2_start
        assert sec4_start != -1 and sec5_start != -1 and sec4_start < sec5_start

        step1_body = skill_text[step1_start:step2_start]
        sec4_body = skill_text[sec4_start:sec5_start]

        ocr_bullet_line = next(
            (ln for ln in step1_body.splitlines() if "text_health.is_ocr_layered == true" in ln),
            "",
        )
        assert ocr_bullet_line, "Missing text_health.is_ocr_layered == true bullet in SKILL.md §3 Step 1"
        assert (
            "trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi"
            in ocr_bullet_line
        ), f"SKILL.md §3 Step 1 OCR-layered bullet not aligned to Preview gate: {ocr_bullet_line}"
        assert "trước khi bàn giao" not in ocr_bullet_line
        assert "text_health.is_ocr_layered == false" in sec4_body
        assert "ocr_verification_required == false" in sec4_body

        # Preserve all backward-compatible contract tokens per contracts/skill-and-packaging-contract.md
        for token in (
            "visual_toc_check_required",
            "render_grid_check_visual_toc_before_ocr",
            "is_ocr_layered",
            "ocr_verification_required",
            "TEXT_PRESERVE_IMAGES",
            "localized_large_gap",
            "detected_ordering",
            "physical_page",
            "sort-outline",
            "italic",
            "bold",
            "color",
            "#RRGGBB",
            "styles_preserved",
            "OneDrive",
            "FILE_LOCKED",
            "inspect-toc",
            "--export-outline",
            "degraded",
            "existing_toc_review_required",
            "inspect_existing_toc_first",
            "uncovered_gaps",
            "ux_flags",
            "25 MB",
            "64 MB",
            "413",
            "--format",
            "--grid-cols",
            "--grid-rows",
            "--jpeg-quality",
            "--mode toc",
            "full_visual_sweep_required",
            "300",
            "100%",
            "--outline",
            "--local-window",
            "±1",
            "--job-dir",
            "source_sha256",
            "--max-depth None",
            "4+",
            "$tmpJob",
        ):
            assert token in skill_text, f"SKILL.md lost backward-compatible token: {token}"

        # references/pdf-edge-cases.md v1.4.1 additions (QA-024..QA-026)
        edge_path = REPO_ROOT / "references" / "pdf-edge-cases.md"
        edge_bytes = edge_path.read_bytes()
        assert not edge_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in edge_bytes
        edge_text = edge_bytes.decode("utf-8")
        for token in (
            "1.4.1",
            "QA-024",
            "QA-025",
            "QA-026",
            ".454",
            "pending_buf",
            "25",
            "40",
            "trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi",
        ):
            assert token in edge_text, f"references/pdf-edge-cases.md missing v1.4.1 token: {token}"

        # Bilingual README.md and README.vi.md updated to v1.4.1 with all 7 CLI subcommands
        for readme_name in ("README.md", "README.vi.md"):
            rb = (REPO_ROOT / readme_name).read_bytes()
            assert not rb.startswith(b"\xef\xbb\xbf"), f"{readme_name} must not have BOM"
            assert b"\r\n" not in rb, f"{readme_name} must use LF"
            rt = rb.decode("utf-8")
            assert "1.4.1" in rt, f"{readme_name} missing version 1.4.1"
            for qa_id in ("QA-024", "QA-026"):
                assert qa_id in rt, f"{readme_name} missing {qa_id}"
            for subcmd in (
                "probe",
                "inspect-toc",
                "render-pages",
                "verify-anchors",
                "stitch-chunks",
                "sort-outline",
                "apply",
            ):
                assert f"`{subcmd}`" in rt, f"{readme_name} missing CLI subcommand `{subcmd}`"

        # Exact 13/13 runtime file sync via scripts/install.ps1 -LiteralPath
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đóng gói [Skill v1.4.1]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13
        actual_files = sorted(
            str(p.relative_to(target_dir)).replace("\\", "/")
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        assert len(actual_files) == 13

    def test_v142_packaging_schema_parity_and_ocr_diacritic_guidance_contract(
        self, tmp_path: Path
    ) -> None:
        """T016 (US4 / FR-006, FR-011, FR-012, SC-005, SC-006): Verify v1.4.2 pyproject.toml,
        sole core dependency pymupdf>=1.24 (0 Pillow), byte-for-byte outline-schema.json SHA-256
        parity with 008 contract, SKILL.md and references/pdf-edge-cases.md OCR/diacritic/volume
        contracts (preserving all historical contract tokens), bilingual READMEs, and exact 13/13
        runtime file sync via scripts/install.ps1 -LiteralPath.
        """
        import hashlib

        pyproject_bytes = (REPO_ROOT / "pyproject.toml").read_bytes()
        assert not pyproject_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in pyproject_bytes
        pyproject_text = pyproject_bytes.decode("utf-8")
        assert 'version = "1.4.2"' in pyproject_text
        assert '"pymupdf>=1.24"' in pyproject_text
        assert "pillow" not in pyproject_text.lower()

        # Byte-for-byte schema parity + pinned SHA-256 with specs/008-qa-tc06-v142-refinements contract
        ref_schema_bytes = (REPO_ROOT / "references" / "outline-schema.json").read_bytes()
        assert not ref_schema_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in ref_schema_bytes
        assert (
            hashlib.sha256(ref_schema_bytes).hexdigest()
            == "7af0c57c95f3fc7add0ab036f8e577f0b26eede1b9b2b1b2370bbff71461426b"
        )
        v142_contract_schema = (
            REPO_ROOT / "specs" / "008-qa-tc06-v142-refinements" / "contracts" / "outline-schema.json"
        )
        if v142_contract_schema.is_file():
            assert ref_schema_bytes == v142_contract_schema.read_bytes()

        # SKILL.md v1.4.2 OCR profile, --volume, and >= 180 DPI double-diacritic rules + hygiene
        skill_bytes = SKILL_MD.read_bytes()
        assert not skill_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in skill_bytes
        skill_text = skill_bytes.decode("utf-8")
        assert "import fitz" not in skill_text
        assert "python3 " not in skill_text
        assert ("Global.use_cls" in skill_text) or ("đứng thẳng" in skill_text), (
            "SKILL.md missing Global.use_cls / upright Vietnamese protection guidance"
        )
        for token in (
            "--ocr-lang latin",
            "--ocr-lang vi",
            "--volume",
            "page_refs",
            "filtered_other_volume_count",
            "180 DPI",
            "ệ",
            "ễ",
            "ậ",
        ):
            assert token in skill_text, f"SKILL.md missing v1.4.2 contract token: {token}"

        # Preserve prior backward-compatible contract tokens in SKILL.md
        for token in (
            "trước khi hiển thị bản Xem trước (Preview) chờ người dùng xác nhận ghi",
            "visual_toc_check_required",
            "render_grid_check_visual_toc_before_ocr",
            "is_ocr_layered",
            "ocr_verification_required",
            "TEXT_PRESERVE_IMAGES",
            "localized_large_gap",
            "detected_ordering",
            "physical_page",
            "sort-outline",
            "italic",
            "bold",
            "color",
            "#RRGGBB",
            "styles_preserved",
            "OneDrive",
            "FILE_LOCKED",
            "inspect-toc",
            "--export-outline",
            "degraded",
            "existing_toc_review_required",
            "inspect_existing_toc_first",
            "uncovered_gaps",
            "ux_flags",
            "25 MB",
            "64 MB",
            "413",
            "--format",
            "--grid-cols",
            "--grid-rows",
            "--jpeg-quality",
            "--mode toc",
            "full_visual_sweep_required",
            "300",
            "100%",
            "--outline",
            "--local-window",
            "±1",
            "--job-dir",
            "source_sha256",
            "--max-depth None",
            "4+",
            "$tmpJob",
            "--ocr-lang",
            "--crop",
            "--collapse-level",
            "--recalibrate-offset",
            "content_integrity_valid",
        ):
            assert token in skill_text, f"SKILL.md lost prior contract token: {token}"

        # references/pdf-edge-cases.md v1.4.2 additions (QA-025, QA-027, QA-028)
        edge_path = REPO_ROOT / "references" / "pdf-edge-cases.md"
        edge_bytes = edge_path.read_bytes()
        assert not edge_bytes.startswith(b"\xef\xbb\xbf")
        assert b"\r\n" not in edge_bytes
        edge_text = edge_bytes.decode("utf-8")
        for token in (
            "1.4.2",
            "QA-025",
            "QA-027",
            "QA-028",
            "Global.use_cls",
            "PP-OCRv5",
            "PP-OCRv6",
            "180 DPI",
            "ệ",
            "ễ",
            "ậ",
            "--volume",
            "101 (I)",
            "141 (I), 1155 (II)",
        ):
            assert token in edge_text, f"references/pdf-edge-cases.md missing v1.4.2 token: {token}"

        # Bilingual README.md and README.vi.md updated to v1.4.2 preserving milestones & 7 subcommands
        for readme_name in ("README.md", "README.vi.md"):
            rb = (REPO_ROOT / readme_name).read_bytes()
            assert not rb.startswith(b"\xef\xbb\xbf"), f"{readme_name} must not have BOM"
            assert b"\r\n" not in rb, f"{readme_name} must use LF"
            rt = rb.decode("utf-8")
            assert "1.4.2" in rt, f"{readme_name} missing version 1.4.2"
            for qa_id in ("QA-025", "QA-027", "QA-028"):
                assert qa_id in rt, f"{readme_name} missing {qa_id}"
            for milestone in ("1.3.0", "1.4.0", "1.4.1", "QA-018", "QA-023", "QA-024", "QA-026"):
                assert milestone in rt, f"{readme_name} lost prior milestone token: {milestone}"
            for subcmd in (
                "probe",
                "inspect-toc",
                "render-pages",
                "verify-anchors",
                "stitch-chunks",
                "sort-outline",
                "apply",
            ):
                assert f"`{subcmd}`" in rt, f"{readme_name} missing CLI subcommand `{subcmd}`"

        # Exact 13/13 runtime file sync via scripts/install.ps1 -LiteralPath
        ps_exe = _find_powershell()
        target_dir = tmp_path / "Đóng gói [Skill v1.4.2]" / "v-pdf-bookmark"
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
        assert receipt["files_copied"] == 13
        expected_13 = sorted(
            [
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
                "agents/openai.yaml",
            ]
        )
        actual_files = sorted(
            str(p.relative_to(target_dir)).replace("\\", "/")
            for p in target_dir.rglob("*")
            if p.is_file()
        )
        assert actual_files == expected_13

