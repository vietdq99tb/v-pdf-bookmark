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
- **Tier 2 — Front & Back Printed / Visual ToC**: Automatically scans both front and back pages, disambiguating true ToCs from Indexes; handles 2-column layouts, wrapped multi-line titles, and year ranges (`2025 - 2030`) without mis-splitting years as page numbers. For image-only or garbled-OCR PDFs, `probe` emits explicit `visual_toc_check_required` / `next_action` signals routing through dual-end `96 DPI` grid discovery (`1–12` and `N-11..N`) and `>= 180 DPI` single-page visual reading before ever prompting for OCR, automatically supplementing 1 verified Level-1 node per omitted Front/Back Matter section while preserving verbatim source spelling.
- **Tier 3 — TOC-less Body Heading Detection**: Strips running headers/footers via 10–14 page sliding windows (including recto/verso parity), filters rotated watermarks (`abs(dir[1]) > 0.05`), captions (`Hình`/`Bảng`/`Figure`/`Table`), and small-delta unbolded body prose, and calibrates modal body font sizes locally per sub-document reset span.
- **Tier 4 — Scanned PDF Triage & Opt-In Local OCR**: Short scanned PDFs (`<= 30` pages) use visual sampling; heavy TOC-less scanned PDFs (`> 30` pages) hard-stop with an explicit 3-option consent prompt (zero silent downloads). When approved, `scripts/ocr_chunk_worker.py` runs in an isolated Python `3.12` PEP 723 environment (`uv run --python 3.12`) with SHA-256 caching under `%LOCALAPPDATA%\v-pdf-bookmark\cache\`.

### 2. Multi-Anchor Page Offset Calibration & Recognition-Only Chunking
- Solves **Roman front-matter (`roman`)**, **constant offsets (`constant`)**, **2-up spreads (`spread_2up`, `scale=0.5`)**, and **mid-book drift / concatenated page resets (`piecewise_reset`)** using distributed anchor verification.
- Automatically splits `> 80`-page TOC-less PDFs (`60p + 3p` overlap) and `<= 80`-page concatenated reset-to-1 PDFs (boundary-aware overlapping windows) for **recognition only**, reconciles tiers globally via `stitch-chunks` (deduplicating overlap windows and promoting reset boundaries to Level 1), and applies the final outline **once atomically** onto the intact source PDF — never physically splitting or merging user PDFs.

### 3. Vietnamese Typography Fidelity & Adaptive Legal Budget
- **Per-span legacy font decoding**: Decodes `TCVN3` (`.Vn*`, `.Vn*H` all-caps) and `VNI-Windows` (`VNI-*`) per text span while preserving co-located Unicode spans and uppercase acronyms (`UBND`, `HĐQT`, `CNTT`).
- **Unicode NFC & clean titles**: Strips dot leaders, stray trailing page numbers, and control characters; normalizes all titles to Unicode NFC.
- **Stack-preserving hierarchy normalizer**: Guarantees root Level 1, max `+1` depth step, and sibling preservation (`[1, 3, 3, 2] -> [1, 2, 2, 2]`).
- **Adaptive ~250-node Vietnamese legal budget**: Keeps every `Điều` when no higher tiers (`Phần`/`Chương`/`Mục`) exist or total nodes `<= 250`; caps above `Điều` only when higher tiers exist and total nodes `> 250` (overridable via `--legal-budget 0` or `--max-depth`).

### 4. Non-Destructive PDF Safety Gates & Round-Trip Verification
- **Atomic default output**: Writes `<stem>_bookmarked.pdf` via `<out>.tmp.<pid>` + `os.replace`, leaving the original PDF byte-for-byte untouched. Supports `--if-exists suffix|overwrite|error` and forbids `--out == --pdf` unless `--in-place` is passed (which creates a SHA-256 verified `<stem>.bak.pdf`).
- **3-Layer Digital Signature (`/Sig`) Guard**: Detects AcroForm signatures, `/Sig` widgets, and `/ByteRange` markers (Exit Code `4`); forbids `--in-place` even when `--allow-signed` is used for a copy.
- **Password & Permission Gate**: Authenticates via `--password-env` with zero password logging (Exit Code `3`), preserves existing encryption by default via `PDF_ENCRYPT_KEEP`, and requires explicit `--allow-unlock-copy` (with a visible warning) if writing an unencrypted copy.
- **Reader-Safe Destinations & Post-Write Verification**: Writes page-level destinations (`zoom == 0` verified across `0°/90°/180°/270°` rotated and cropped pages), sets `/PageMode /UseOutlines` only when unset/`UseNone` (preserving `/FullScreen`, etc.), catches `WinError 32` open-file locks (Exit Code `5`), and runs mandatory PyMuPDF round-trip verification (`VerificationReceipt`, Exit Code `6` on mismatch).
- **1-Turn Refinement & Bounded Temp Cleanup**: Persists `%TEMP%\v-pdf-bookmark\<sha256_8>\outline.json` (overridable via `VPDF_TEMP_DIR`) for instant follow-up edits from the untouched source PDF, cleans temporary PNGs/chunks after `PASS`, prunes stale sibling sessions (`<= 20` LRU, `<= 14` days TTL) while protecting concurrent `< 1h` `job_*` directories, and leaves zero clutter in user PDF directories.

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
*(Installs runtime files into `$HOME\.gemini\config\skills\v-pdf-bookmark\`.)*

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
| `probe` | Audits metadata, `/Sig`, encryption/permissions, existing TOC, `TextLayerHealth`, Tier 1/2/3 candidates, and `chunk_plan` (supports `--pages` for chunked passes & `--password-env`). |
| `render-pages` | Renders contact-sheet `grid` (`96 DPI`) or high-clarity `single` (`>= 180 DPI`) PNGs into `%TEMP%\v-pdf-bookmark\` for visual ToC / visual anchor inspection. |
| `verify-anchors` | Calibrates printed-to-PDF page offsets (`roman`, `constant`, `spread_2up`, `piecewise_reset`) and detects anomalies across distributed anchors. |
| `stitch-chunks` | Merges overlapping `RecognitionChunk` JSONs, deduplicates overlap zones, reconciles global heading tiers, promotes reset boundaries to L1, and outputs a sanitized `BookmarkOutlineDocument` (supports `--password-env`). |
| `apply` | Validates outline schema & source SHA-256 binding, enforces `/Sig` & encryption gates, writes atomically, sets safe `/PageMode /UseOutlines`, runs mandatory round-trip verification, and cleans temp files after `PASS`. |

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
├── SKILL.md                       # Antigravity agent skill runbook & interaction contract
├── pyproject.toml                 # Core & dev dependency configuration
├── scripts/
│   ├── vpdf_bookmark.py           # Unified PEP 723 CLI entrypoint
│   ├── _vn_encoding.py            # Per-span TCVN3/VNI decoder, NFC cleaner & TextLayerHealth
│   ├── _toc_sanitizer.py          # Stack normalizer, ~250 legal budget & JSON schema validator
│   ├── _pdf_probe.py              # Security/sig audit, Tier 1/2/3 extractors & chunk planner
│   ├── _chunk_stitcher.py         # Multi-anchor offset solver & global chunk stitcher
│   ├── _pdf_writer.py             # Atomic PDF outline writer & round-trip verifier
│   ├── ocr_chunk_worker.py        # Isolated opt-in Python 3.12 RapidOCR chunk worker
│   └── install.ps1                # -LiteralPath-hardened Windows PowerShell global installer
├── references/
│   ├── outline-schema.json        # Canonical JSON Schema (Draft 2020-12)
│   ├── vietnamese-patterns.md     # Vietnamese legal/academic heading & budget patterns
│   └── pdf-edge-cases.md          # Edge-case playbook (offsets, scans, locks, signatures)
└── tests/                         # 110 synthetic pytest tests + pypdf cross-reader checks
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
