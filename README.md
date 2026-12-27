# V-PDF Bookmark (`v-pdf-bookmark`)

[![CI](https://github.com/vietdq99tb/v-pdf-bookmark/actions/workflows/ci.yml/badge.svg)](https://github.com/vietdq99tb/v-pdf-bookmark/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vietdq99tb/v-pdf-bookmark)](https://github.com/vietdq99tb/v-pdf-bookmark/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)

> **Language / Ngôn ngữ:** **English** | [Tiếng Việt (README.vi.md)](./README.vi.md)

**V-PDF Bookmark** is a standalone Agent Skill for automated document structure detection and non-destructive hierarchical PDF bookmarking (PDF outlines), purpose-built for **Vietnamese and English** PDFs — spanning born-digital documents, front/back printed Tables of Contents, legacy `TCVN3`/`VNI-Windows` fonts, long or concatenated TOC-less PDFs, and scanned PDFs with visual ToCs or opt-in isolated local OCR.

---

## Key Capabilities

### 1. 4-Tier Extraction Cascade
- **Tier 1 — Clickable `LINK_GOTO` Extraction**: Reads internal ToC links directly while filtering out broken Word/WPS all-page-1 exports, self-pointing/non-monotonic links, and `CHỈ MỤC` / `INDEX` / `TÀI LIỆU THAM KHẢO` / `DANH MỤC HÌNH` / `BẢNG` pages.
- **Tier 2 — Front & Back Printed / Visual ToC**: Automatically scans both front and back pages, disambiguating true ToCs from Indexes (including mid-page splitting of shared `MỤC LỤC` + `DANH MỤC HÌNH`/`INDEX` pages, right-aligned folio rails, decimal/percentage/currency guards, contiguous ToC seed-cluster expansion, 2-column layouts, wrapped multi-line titles, and year ranges `2025 - 2030`). For scanned PDFs (detected reliably via middle-band `[0.15h, 0.85h]` anti-blurb sampling) or broken `/Identity-H` missing `/ToUnicode` / fake-OCR layers, `probe` emits explicit `visual_toc_check_required` / `next_action` signals routing through dual-end opaque RGB `96 DPI` grid discovery (`1–12` and `N-11..N`) and `>= 180 DPI` single-page visual reading (with optional `--crop left,top,width,height` zooming) before ever prompting for OCR, automatically supplementing 1 verified Level-1 node per omitted Front/Back Matter section while preserving verbatim source spelling.
- **Tier 3 — TOC-less Body Heading Detection**: Strips running headers/footers via 10–14 page sliding windows (including recto/verso parity), filters rotated watermarks (`abs(dir[1]) > 0.05`), captions (`Hình`/`Bảng`/`Figure`/`Table`), `> 36pt` decorative rules, same-baseline table cells, and small-delta unbolded body prose; deduplicates `<= 4pt` bold-shadow spans (preserving stacked Vietnamese diacritics & legacy fonts), merges inline sub/superscripts, joins compatible 2-line wrapped headings, extracts running-header inline page resets, and calibrates modal body font sizes locally per sub-document reset span.
- **Tier 4 — Scanned PDF Triage & Opt-In Local OCR**: Short scanned PDFs (`<= 30` pages) use visual sampling; heavy TOC-less scanned PDFs (`> 30` pages) hard-stop with an explicit 3-option consent prompt (zero silent downloads). When approved, `scripts/ocr_chunk_worker.py` runs in an isolated PEP 723 environment (`rapidocr>=3.0` with v1.x fallback, default `--ocr-lang latin` for Vietnamese/English, bounded `--max-threads`, opaque small-page `native_dpi` upscaling, atomic 10-page `.partial.json` crash-resume checkpoints, `180°` low-confidence rotation retry, and SHA-256 caching under `%LOCALAPPDATA%\v-pdf-bookmark\cache\`).

### 2. Multi-Anchor Page Offset Calibration & Recognition-Only Chunking
- Solves **Roman front-matter (`roman`)**, **constant offsets (`constant`)**, **2-up spreads (`spread_2up`, `scale=0.5`)**, and **mid-book drift / concatenated page resets (`piecewise_reset`)** using multi-signal distributed anchor verification (auxiliary viewer `/PageLabels` corroboration, 2–3 line wrapped heading joins, `displayHeading` boost, attribution/table/chrome penalties, similarity-weighted segment voting, per-entry `> 1` page drift warnings, and dense `>= 3`-hit leaderless ToC exclusion).
- Automatically splits `> 80`-page TOC-less PDFs (`60p + 3p` overlap) and `<= 80`-page concatenated reset-to-1 PDFs (boundary-aware overlapping windows) for **recognition only**, reconciles tiers globally via `stitch-chunks` (deduplicating overlap windows and promoting reset boundaries to Level 1), and applies the final outline **once atomically** onto the intact source PDF — never physically splitting or merging user PDFs.

### 3. Vietnamese Typography Fidelity & Adaptive Legal Budget
- **Per-span legacy font decoding**: Decodes `TCVN3` (`.Vn*`, `.Vn*H` all-caps) and `VNI-Windows` (`VNI-*`) per text span while preserving co-located Unicode spans and uppercase acronyms (`UBND`, `HĐQT`, `CNTT`).
- **Unicode NFC & clean titles**: Strips dot leaders, stray trailing page numbers, and control characters; normalizes all titles to Unicode NFC.
- **Stack-preserving hierarchy normalizer**: Guarantees root Level 1, max `+1` depth step, and sibling preservation (`[1, 3, 3, 2] -> [1, 2, 2, 2]`).
- **Adaptive ~250-node Vietnamese legal budget**: Keeps every `Điều` when no higher tiers (`Phần`/`Chương`/`Mục`) exist or total nodes `<= 250`; caps above `Điều` only when higher tiers exist and total nodes `> 250` (overridable via `--legal-budget 0` or `--max-depth`).

### 4. Non-Destructive PDF Safety Gates & 100% Full-Document Verification
- **Atomic default output & protected-path guard**: Writes `<stem>_bookmarked.pdf` via `<out>.tmp.<pid>` + `os.replace`, leaving the original PDF byte-for-byte untouched. Supports `--if-exists suffix|overwrite|error`, forbids `--out` colliding with `--pdf` (unless `--in-place`, which creates a SHA-256 verified `<stem>.bak.pdf`), `--outline`, or `<stem>.bak.pdf`.
- **7-Vector Digital Signature (`/Sig`) Guard**: Detects `/SigFlags`, signature widgets, `/Sig` xrefs, catalog `/Perms` locks, `/DocTimeStamp`, `/ByteRange` + `/Contents`, and cycle-safe recursive inherited `AcroForm.Fields` `/FT /Sig` (Exit Code `4`); forbids `--in-place` even when `--allow-signed` is used for a copy.
- **Indirect Prompt-Injection Defense & Missing-Dependency Guard**: Treats all PDF text, existing bookmark titles, metadata, links, and rendered images strictly as untrusted document data; emits structured `INVALID_INPUT` JSON (`Exit Code 2`) with a `uv run` recovery hint if `pymupdf` is missing.
- **Password & Permission Gate**: Authenticates via `--password-env` with zero password logging (Exit Code `3`), preserves existing encryption by default via `PDF_ENCRYPT_KEEP`, and requires explicit `--allow-unlock-copy` (with a visible warning) if writing an unencrypted copy.
- **Smart Subtree Collapsing & 100% All-Pages Content Integrity**: Supports `--collapse-level auto|0|1..10` (auto-collapsing Level 2+ under Level 1 when `> 25` entries and `>= 2` levels while preserving `zoom == 0` across `0°/90°/180°/270°` rotated and cropped pages), deep `existing_toc` quality auditing (zero false positives on valid page-level outlines), safe `/PageMode /UseOutlines`, `WinError 32` lock handling (Exit Code `5`), and mandatory **100% all-pages round-trip verification** (`VerificationReceipt` checking decoded content streams `stream_dec`, geometry/rotation, links, widgets, `/PageLabels`, embedded files, and encryption — distinguishing `IDENTICAL`/`RECOMPRESSED` from `CONTENT_DIFF` Exit Code `6`).
- **1-Turn Refinement, `--recalibrate-offset` & Bounded Temp Cleanup**: Persists `%TEMP%\v-pdf-bookmark\<sha256_8>\outline.json` (overridable via `VPDF_TEMP_DIR`) for instant follow-up edits or 1-turn segment-aware offset shifts (`--recalibrate-offset "roman=@0,arabic=@4"` / `"arabic:+2"` preserving 100% verbatim titles) from the untouched source PDF, cleans temporary PNGs/chunks after `PASS`, prunes stale sibling sessions (`<= 20` LRU, `<= 14` days TTL) while protecting concurrent `< 1h` `job_*` directories, and leaves zero clutter in user PDF directories.

---

## Quick Installation

### Option 1 — Agent Skills CLI (Recommended)
```bash
npx skills add vietdq99tb/v-pdf-bookmark
```

### Option 2 — Antigravity Global Sync on Windows PowerShell
Hardened with `-LiteralPath` (safe for folder names containing `[Skill]` brackets, spaces, and Vietnamese Unicode):
```powershell
git clone https://github.com/vietdq99tb/v-pdf-bookmark.git
cd v-pdf-bookmark
pwsh -NoProfile -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Clean
```
*(Installs all 13 runtime files — including `agents/openai.yaml` — into `$HOME\.gemini\config\skills\v-pdf-bookmark\`.)*

### Option 3 — Offline `.skill` Archive (GitHub Releases)
Download `v-pdf-bookmark.skill` from the [latest GitHub Release](https://github.com/vietdq99tb/v-pdf-bookmark/releases/latest) and extract into your skills directory:
```powershell
# Windows PowerShell
Copy-Item v-pdf-bookmark.skill v-pdf-bookmark.zip -Force
Expand-Archive v-pdf-bookmark.zip -DestinationPath "$env:USERPROFILE\.gemini\config\skills" -Force
```
```bash
# macOS / Linux
unzip v-pdf-bookmark.skill -d ~/.gemini/config/skills/
```

### Runtime Prerequisites
- **Core (default offline path)**: Python `3.11+` and `pymupdf>=1.24` (`pip install pymupdf` or `uv run --with pymupdf ...`).
- **Optional heavy scanned OCR (`> 30` pages, opt-in only)**: [`uv`](https://docs.astral.sh/uv/) (invoked only after explicit user consent via `scripts/ocr_chunk_worker.py` under Python `3.12`).

---

## CLI Reference (`scripts/vpdf_bookmark.py`)

All subcommands emit structured UTF-8 JSON to `stdout` and use deterministic exit codes:

| Subcommand | Purpose |
| :--- | :--- |
| `probe` | Audits metadata, 7-vector `/Sig`, encryption/permissions, deep `existing_toc` (`quality_flags`), `TextLayerHealth`, `page_sizes`, Tier 1/2/3 candidates, and `chunk_plan` (supports open-ended `--pages` & `--password-env`). |
| `render-pages` | Renders opaque RGB contact-sheet `grid` (`96 DPI`) or high-clarity `single` (`>= 180 DPI`) PNGs with optional normalized `--crop left,top,width,height` and open-ended `--pages` into `%TEMP%\v-pdf-bookmark\`. |
| `verify-anchors` | Calibrates printed-to-PDF page offsets (`roman`, `constant`, `spread_2up`, `piecewise_reset`) using multi-signal scoring + auxiliary `/PageLabels` corroboration and surfaces per-entry `> 1` page drift warnings. |
| `stitch-chunks` | Merges overlapping `RecognitionChunk` JSONs, deduplicates overlap zones, reconciles global heading tiers, promotes reset boundaries to L1, and outputs a sanitized `BookmarkOutlineDocument` (supports `--password-env`). |
| `apply` | Validates outline schema & source SHA-256 binding, supports `--collapse-level` and 1-turn `--recalibrate-offset`, enforces 7-vector `/Sig`, encryption & protected-path gates, writes atomically, sets safe `/PageMode /UseOutlines`, runs 100% all-pages integrity round-trip verification, and cleans temp files after `PASS`. |

### Deterministic Exit Codes
| Code | Meaning |
| :---: | :--- |
| `0` | Success (`PASS`) |
| `2` | Invalid input / schema / malformed `--pages` / source binding mismatch |
| `3` | Password or modify-permission blocked (`AUTH_OR_PERMISSION_BLOCKED`) |
| `4` | Digital signature `/Sig` consent required (`SIGNATURE_CONSENT_REQUIRED`) |
| `5` | Target file locked by another process (`FILE_LOCKED` / `WinError 32`) |
| `6` | Post-write round-trip verification failed (`VERIFICATION_FAILED`) |

---

## Repository Structure & Tests

```text
v-pdf-bookmark/
├── SKILL.md                       # Cross-agent skill runbook & prompt-injection safety contract
├── agents/
│   └── openai.yaml                # Cross-agent metadata manifest (13 runtime files total)
├── pyproject.toml                 # Core & dev dependency configuration (v1.1.0)
├── scripts/
│   ├── vpdf_bookmark.py           # Unified PEP 723 CLI entrypoint
│   ├── _vn_encoding.py            # Per-span TCVN3/VNI decoder, NFC cleaner & TextLayerHealth
│   ├── _toc_sanitizer.py          # Stack normalizer, hierarchy warnings, ~250 legal budget & schema validator
│   ├── _pdf_probe.py              # 7-vector /Sig & deep TOC audits, Tier 1/2/3 extractors, --crop & chunk planner
│   ├── _chunk_stitcher.py         # Multi-signal anchor offset solver & global chunk stitcher
│   ├── _pdf_writer.py             # Smart collapsing, 100% content-stream verifier & 1-turn recalibrator
│   ├── ocr_chunk_worker.py        # Isolated opt-in RapidOCR (LangRec.LATIN, resumable, 180° retry) worker
│   └── install.ps1                # -LiteralPath-hardened Windows PowerShell 13-file global installer
├── references/
│   ├── outline-schema.json        # Canonical JSON Schema (Draft 2020-12)
│   ├── vietnamese-patterns.md     # Vietnamese legal/academic heading & budget patterns
│   └── pdf-edge-cases.md          # Edge-case playbook (offsets, scans, locks, 7-vector signatures)
└── tests/                         # 164 synthetic pytest tests + pypdf cross-reader checks
```

Run the full synthetic test suite (zero copyrighted PDFs required; all fixtures are generated programmatically in `tmp_path`):

```powershell
# Windows PowerShell (with uv, zero workspace cache clutter)
$env:PYTHONDONTWRITEBYTECODE = '1'
uv run --no-project --with pytest --with pymupdf --with pypdf python -m pytest -o "cache_dir=$env:TEMP\vpdf-pytest-cache" tests/ -v
```

```bash
# macOS / Linux (core cross-platform suite)
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest tests/ --ignore=tests/test_install_ps1.py -v
```

---

## License

Released under the [MIT License](./LICENSE).
