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
- **Tier 2 — Front & Back Printed / Visual ToC**: Automatically scans both front and back pages, disambiguating true ToCs from Indexes (including mid-page splitting of shared `MỤC LỤC` + `DANH MỤC HÌNH`/`INDEX` pages, right-aligned folio rails, decimal/percentage/currency guards, contiguous ToC seed-cluster expansion, 2-column layouts, wrapped multi-line titles, and year ranges `2025 - 2030`). For scanned PDFs (detected reliably via middle-band `[0.15h, 0.85h]` anti-blurb sampling) or broken `/Identity-H` missing `/ToUnicode` / fake-OCR layers, `probe` emits explicit `visual_toc_check_required` / `next_action` signals routing through dual-end opaque RGB grid discovery (`1–12` and `N-11..N`) and high-clarity visual reading (with native `pymupdf` JPEG `--format auto|jpeg|png`, configurable `--grid-cols` × `--grid-rows` `1..4`, `--jpeg-quality` `30..95`, optional `--crop left,top,width,height`, and `<= 25 MB` session visual payload budgeting to stay well below `64 MB` HTTP 413 limits) before ever prompting for OCR, automatically supplementing 1 verified Level-1 node per omitted Front/Back Matter section while preserving verbatim source spelling and strict physical top-to-bottom shared-page reading order. For scanned PDFs exceeding `300` pages (`full_visual_sweep_required: true`), 3-anchor 1-shot is disabled in favor of a mandatory batched 100% body/monograph compact-JPEG-grid sweep (`3×2`) catching localized `±1` publisher page shifts.
- **Tier 3 — TOC-less Body Heading Detection**: Strips running headers/footers via 10–14 page sliding windows (including recto/verso parity), filters rotated watermarks (`abs(dir[1]) > 0.05`), captions (`Hình`/`Bảng`/`Figure`/`Table`), `max(36 pt, 4.5% page_h)` decorative glyphs/rules, same-baseline table cells, and small-delta unbolded body prose; deduplicates `<= 4pt` bold-shadow spans (preserving stacked Vietnamese diacritics & legacy fonts), merges inline sub/superscripts, joins compatible 2-line wrapped headings, extracts running-header inline page resets, and calibrates modal body font sizes locally per sub-document reset span.
- **Tier 4 — Scanned PDF Triage & Opt-In Local OCR**: Short scanned PDFs (`<= 30` pages) use visual sampling; heavy TOC-less scanned PDFs (`> 30` pages) hard-stop with an explicit 3-option consent prompt (zero silent downloads). When approved, `scripts/ocr_chunk_worker.py` runs in an isolated PEP 723 environment (`rapidocr>=3.0` array-safe with v1.x fallback, `Global.use_cls=False` preventing upright Vietnamese flips while keeping page-level `180°` retry, `--ocr-lang latin` `PP-OCRv5` `~12 MB` default and `--ocr-lang vi` `PP-OCRv6` `MEDIUM` with safe fallback, bounded `--max-threads`, opaque small-page `native_dpi` upscaling, atomic 10-page `.partial.json` crash-resume checkpoints, SHA-256 caching under `%LOCALAPPDATA%\v-pdf-bookmark\cache\`, and opt-in `--mode toc` multi-column/multi-volume visual ToC draft extraction with `--volume` filtering and mandatory `>= 180 DPI` visual double-diacritic cross-check alongside default `--mode headings`).

### 2. Multi-Anchor Page Offset Calibration, Full-Tree Verification & Recognition-Only Chunking
- Solves **Roman front-matter (`roman`)**, **constant offsets (`constant`)**, **2-up spreads (`spread_2up`, `scale=0.5`)**, and **mid-book drift / concatenated page resets (`piecewise_reset`)** using multi-signal distributed anchor verification (auxiliary viewer `/PageLabels` corroboration, 2–3 line wrapped heading joins, `displayHeading` boost, attribution/table/chrome penalties, similarity-weighted segment voting, per-entry `> 1` page drift warnings, and dense `>= 3`-hit leaderless ToC exclusion).
- Supports deterministic **100%-entry full-tree outline verification** on digital PDFs via `verify-anchors --outline <outline.json> [--local-window 2]` (with an anti-self-exclusion guard for multi-heading body pages) to classify every node as `exact`, `shifted` (`±1`/`±2` with `suggested_page`), `misplaced` (digit-swap typos), or `unmatched` without mutating original titles.
- Automatically splits `> 80`-page TOC-less PDFs (`60p + 3p` overlap) and `<= 80`-page concatenated reset-to-1 PDFs (boundary-aware overlapping windows) for **recognition only**, reconciles tiers globally via `stitch-chunks` (deduplicating overlap windows and promoting reset boundaries to Level 1), and applies the final outline **once atomically** onto the intact source PDF — never physically splitting or merging user PDFs.

### 3. Vietnamese Typography Fidelity, Bookmark Styling, Deterministic A–Z Collation & Adaptive Legal Budget
- **End-to-end bookmark typography (`italic`, `bold`, `color`)**: Supports optional ISO 32000-1 bookmark styling (`"italic": true`, `"bold": true`, `"color": [r, g, b]` in `[0, 1]` or `"#RRGGBB"`) across `outline.json`, sanitization, 4-tuple PyMuPDF writing (`zoom=0.0`, preserving `--collapse-level`), `--mode merge`/`append`, compact non-default `inspect-toc` export + style counts (`italic_count`, `bold_count`, `colored_count`), 1-turn session cache persistence (`<sha256_8>/outline.json`), and mandatory round-trip verification (`styles_preserved`, `styled_bookmark_count`, `1e-3` RGB tolerance, `Exit Code 6` on style loss).
- **Explicit ordering modes & deterministic Vietnamese A–Z collation (`sort-outline`)**: Preserves physical top-to-bottom shared-page reading order by default (`"ordering": "physical_page"`), while supporting explicit `"alphabetical"` / `"custom"` modes (`apply --ordering`) that suppress false backward-page warnings and a deterministic Vietnamese dictionary sorter (`vpdf_bookmark.py sort-outline [--group-by-letter] [--target-level N] [--parent-title "..."] [--letter-prefix "Vần "]`) that splits primary headwords before parenthetical qualifiers (*Ba kích (rễ)* before *Ba kích nhục*), honors Vietnamese alphabet (`A < Ă < Â ... D < Đ ... U < Ư`) and tone hierarchy, points `Vần X` buckets to their first sorted child page, and preserves 100% of bookmark styles.
- **Per-span legacy font decoding**: Decodes `TCVN3` (`.Vn*`, `.Vn*H` all-caps) and `VNI-Windows` (`VNI-*`) per text span while preserving co-located Unicode spans and uppercase acronyms (`UBND`, `HĐQT`, `CNTT`).
- **Unicode NFC & clean titles**: Strips dot leaders, stray trailing page numbers, and control characters; normalizes all titles to Unicode NFC.
- **Stack-preserving hierarchy normalizer**: Guarantees root Level 1, max `+1` depth step, and sibling preservation (`[1, 3, 3, 2] -> [1, 2, 2, 2]`).
- **Adaptive ~250-node Vietnamese legal budget**: Keeps every `Điều` when no higher tiers (`Phần`/`Chương`/`Mục`) exist or total nodes `<= 250`; caps above `Điều` only when higher tiers exist and total nodes `> 250` (overridable via `--legal-budget 0` or `--max-depth`).

### 4. Non-Destructive PDF Safety Gates & 100% Full-Document Verification
- **Atomic default output, Windows cloud-sync transient lock resilience & protected-path guard**: Writes `<stem>_bookmarked.pdf` via `<out>.tmp.<pid>` + bounded exponential-backoff `atomic_replace_with_retry` (~`3.55s` for transient `OneDrive` / `Google DriveFS` / `Defender` `WinError 5/32` locks, `0 ms` overhead when unlocked, `unlink_with_retry` temp cleanup before `Exit Code 5 / FILE_LOCKED` on persistent reader locks), leaving the original PDF byte-for-byte untouched. Supports `--if-exists suffix|overwrite|error`, forbids `--out` colliding with `--pdf` (unless `--in-place`, which creates a SHA-256 verified `<stem>.bak.pdf`), `--outline`, or `<stem>.bak.pdf`.
- **7-Vector Digital Signature (`/Sig`) Guard**: Detects `/SigFlags`, signature widgets, `/Sig` xrefs, catalog `/Perms` locks, `/DocTimeStamp`, `/ByteRange` + `/Contents`, and cycle-safe recursive inherited `AcroForm.Fields` `/FT /Sig` (Exit Code `4`); forbids `--in-place` even when `--allow-signed` is used for a copy.
- **Indirect Prompt-Injection Defense & Missing-Dependency Guard**: Treats all PDF text, existing bookmark titles, metadata, links, and rendered images strictly as untrusted document data; emits structured `INVALID_INPUT` JSON (`Exit Code 2`) with a `uv run` recovery hint if `pymupdf` is missing.
- **Password & Permission Gate**: Authenticates via `--password-env` with zero password logging (Exit Code `3`), preserves existing encryption by default via `PDF_ENCRYPT_KEEP`, and requires explicit `--allow-unlock-copy` (with a visible warning) if writing an unencrypted copy.
- **Full-Tree Existing-TOC Deep Auditing, A–Z Index Recognition, Scientific IUPAC Filtering, Smart Subtree Collapsing & 100% All-Pages Content Integrity**: Audits 100% of existing outline nodes (no 15-item truncation) into `empty | healthy | degraded | flat | broken` with `detected_ordering` (`physical_page | alphabetical`, recognizing intentional `Vần A..Y` and direct A–Z sibling indexes without weakening random backward-jump detection on page-ordered outlines), scientific/IUPAC lowercase prefix exemptions (`all-rac-`, `rac-`, `meso-`, `ortho-/meta-/para-`, `alpha-..omega-`, `sn-`), separated `quality_flags` (`non_nfc_title`, `non_monotonic_outline`, `malformed_or_fragment_title`, systemic `large_uncovered_gap` gated on non-exempt body gaps: `non_exempt_gap_span_total / page_count >= 25%` / `non_exempt_gap_count >= 3` with `>= 20%` total pages / `non_exempt_max_gap >= max(120, 35%)`), `ux_flags` (`missing_page_mode_outlines`, `uncollapsed_large_outline`, `nonzero_zoom_dest`, advisory `localized_large_gap` for 1–2 localized plate/reagent spans), and `audit_counts` (including `italic_count`, `bold_count`, `colored_count`, `large_gap_span_total`) — blocking blind 1-shot overwrites on `"degraded"` trees; exports 100% of existing nodes (including compact non-default `italic`/`bold`/`color` and `ordering`) via `inspect-toc`; preserves all hierarchy levels by default (`--max-depth None`, supporting Level-4+ technical appendices); supports `--collapse-level auto|0|1..10`, safe `/PageMode /UseOutlines`, bounded transient lock retry before `WinError 32` (`Exit Code 5`), and mandatory **100% all-pages & typography round-trip verification** (`VerificationReceipt` checking decoded content streams `stream_dec`, geometry/rotation, links, widgets, `/PageLabels`, embedded files, encryption, and `styles_preserved` — distinguishing `IDENTICAL`/`RECOMPRESSED` from `CONTENT_DIFF` Exit Code `6`).
- **1-Turn Refinement, `--recalibrate-offset` & Same-Source Multi-File Temp Cleanup**: Persists `%TEMP%\v-pdf-bookmark\<sha256_8>\outline.json` (overridable via `VPDF_TEMP_DIR`) for instant follow-up edits or 1-turn segment-aware offset shifts (`--recalibrate-offset "roman=@0,arabic=@4"` / `"arabic:+2"` preserving 100% verbatim titles) from the untouched source PDF; immediately cleans temporary renders, `--job-dir`, and `< 1h` sibling `job_*` directories exclusively matching the completed PDF's `source_sha256` after `PASS` while protecting concurrent `< 1h` `job_*` directories of other PDFs, pruning stale sibling sessions (`<= 20` LRU, `<= 14` days TTL) and leaving zero clutter in user PDF directories.

---

## What's New in `v1.4.2` (`QA-025`, `QA-027`, `QA-028`, additive to `v1.4.1`)
- **Line-by-Line Dense-Prose Full-Tree Verification `< 5s` (`QA-025`)**: Replaces whole-page prose bag-of-words aggregation in `_identify_outline_toc_pages` with strict line-by-line inverted-index matching and adds one-time folded candidate caching (`_build_page_folded_candidates_cache`) in `verify_outline_entries`, cutting dense-prose full-tree verification from ~18.8 minutes to `< 5s` in-memory with `100%` mathematical parity and zero false ToC-page flags.
- **`rapidocr>=3.0` Array Safety, Upright Vietnamese Protection & Mandatory `>= 180 DPI` Double-Diacritic Visual Cross-Check (`QA-027`)**: Fixes multi-element numpy-array truth-value crashes (`is None` / `len == 0`, zero `numpy` core dependency) across `--mode headings` and `--mode toc`; disables per-line auto-rotation (`Global.use_cls=False` / `use_angle_cls=False`) so upright Vietnamese lines are never flipped upside-down while preserving page-level `180°` low-confidence retry; supports `--ocr-lang latin` (`PP-OCRv5` `~12 MB` default) and `--ocr-lang vi` (`PP-OCRv6` `MEDIUM` with safe `latin` fallback); and mandates `>= 180 DPI` visual cross-checking of local OCR drafts to restore Vietnamese double-diacritic vowels (`ệ`, `ễ`, `ậ`).
- **Multi-Volume / Multi-Page `--mode toc`, `--volume` Filter, Bounded `<= 2`-Line Wrap Guards & Verso/Recto 3-Column Gutters (`QA-028`)**: Parses multi-volume and multi-page index references (`101 (I)`, `127 (II)`, `90, 99 (I)`, `141 (I), 1155 (II)`) into structured `page_refs` while protecting botanical parentheticals (`Ba kích (rễ)`), decimals, currencies, and year ranges; adds `--volume <VOL>` filtering (`filtered_other_volume_count`, volume-scoped cache key); bounds consecutive wrap-stitching to `<= 2` lines while preserving standalone letter headers (`A`, `I`, `V`, `Vần A`); and switches `1–3` column gutter detection to the actual page content span `[min_x..max_x]` for verso/recto margin invariance.

## What's New in `v1.4.1` (`QA-024`..`QA-026`, additive to `v1.4.0`)
- **Tilt-Tolerant 2-Column ToC, Single-Dot Folios & Safe Wrap-Stitching (`QA-024`)**: Normalizes single leading-dot right-rail/trailing folios (`.46`, `.450`, `.454`) in `_extract_folio_token` and `_split_column_fragments` while preserving decimal (`3.5`, `Hệ số 3 .5`), currency (`USD .50`), initial (`.L`), and year-range (`2025 - 2030`) guards; adds greedy `1-to-1` vertical-midpoint pairing (`max(9 pt, 55% font_size)`) for tilted right-rail orphan folios; and guards `pending_buf` wrap-stitching against bare folios, standalone letter headers (`Y`, `Vần Y`), and consecutive numbered/structural items without breaking legitimate multi-line wraps.
- **Instant Global Inverted-Index Full-Tree Verification (`QA-025`)**: Precomputes per-page heading candidates once (`_build_page_candidates_cache` with font-scaled `max(28 pt, 1.65 * max_sz)` wrap tolerance), indexes non-chrome/non-leader pages into a one-time diacritic-folded token + covering 4-gram inverted index capping `rest_pages` at `top-25` candidates (`<= 40p` empty-index safety fallback) so thousand-page full-tree checks finish in seconds (`< 25 ms`/miss) while keeping `100%` recall on distant misplaced entries (`305 -> 1305`); skips global sweeps for synthetic structural wrappers (*Trang bìa*, *Vần A..Z*); and adds catalog-prefix core-title fallback in `local_window` with heading corroboration for `<= 3`-char folded core titles (`1. Và`, `145. Mí`, rejecting prose `"và"`).
- **Consistent OCR-Layered Preview Gate (`QA-026`)**: Aligns `SKILL.md` §3 Step 1 with §4 Condition 3 and Constitution `v1.4.0` Principle III so OCR-layered scanned PDFs always lock 1-shot and complete full-tree `verify-anchors --outline` review before showing Preview for user write confirmation, keeping `100%` schema compatibility and exact `13/13` runtime files.

## What's New in `v1.4.0` (`QA-018`..`QA-023`, additive to `v1.3.0`)
- **High-DPI Whitespace Preservation & Dynamic 2-Column ToC (`QA-018`, `QA-019`)**: Never drops whitespace-only spans, scales decorative glyph filtering to `max(36 pt, 4.5% page_h)`, synthesizes horizontal word-gap spaces via `needs_gap_space` (protecting stacked Vietnamese diacritics), splits cross-gutter lines (`gap_x >= max(24 pt, 1.65 * max_size)`), dynamically detects off-center `[0.32W..0.68W]` vertical gutters with font-scaled wrap tolerances, and guards 1-column right-aligned folio rails (`right_page_token_ratio >= 0.70`).
- **23x+ Zero-Image-Copy Extraction, Lazy `verify-anchors` & Indexed Full-Tree Verify (`QA-020`)**: Disables `TEXT_PRESERVE_IMAGES` on every `page.get_text("dict", ...)` call (`TEXT_DICT_NO_IMAGES_FLAGS`), adds lazy two-pass window-first extraction (`pages_extracted`, `lazy_fallback_triggered`) in `verify-anchors --anchors`, optimizes `_detect_sliding_window_chrome` with `bisect` (`O(N log N)`), and indexes `_identify_outline_toc_pages` via an inverted token map for fast `verify-anchors --outline`.
- **OCR-Layered Scanned PDF Gate (`QA-021`)**: Detects full-page scanned PDFs carrying embedded OCR text layers (`text_health.is_ocr_layered`, NFC `text_health.pdf_producer`, `ocr_verification_required`) while keeping `classification` backward-compatible, locking `one_shot_eligible: false`, and requiring full-tree `verify-anchors --outline` + OCR page-number/heading anomaly checks.
- **Exempt Back-Matter Gaps & Monotonic Ordering Guard (`QA-022`, `QA-023`)**: Exempts non-expandable back-matter reference/index/table/spectral-plate gaps (`exempt_gap_count`, `non_exempt_gap_count`, `non_exempt_gap_span_total`) from systemic `large_uncovered_gap` downgrades (body-gap 3+ rule now requires `>= 20%` total pages), and forces `detected_ordering: "physical_page"` whenever total non-monotonic jumps equal `0` (even on `Vần A..L` dictionary trees).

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
| `probe` | Audits metadata, 7-vector `/Sig`, encryption/permissions, full-tree `existing_toc` (`degraded` status, `detected_ordering`, IUPAC & systemic/localized gap checks, `quality_flags`, `ux_flags`, `audit_counts` incl. style counts, `existing_toc_review_required`, `existing_toc_action`), `full_visual_sweep_required` (`> 300p` scans), `TextLayerHealth`, `page_sizes`, Tier 1/2/3 candidates, and `chunk_plan` (supports open-ended `--pages` & `--password-env`). |
| `inspect-toc` | Exports 100% of pre-existing outline nodes (no 15-item truncation) including compact non-default `italic`/`bold`/`color` and `detected_ordering`, with a full diagnostic report (`non_nfc_entries`, `backward_jumps`, `malformed_entries`, `uncovered_gaps`, `level_counts`, style counts) and optional `--export-outline <outline.json>` ready for refinement & `apply` (supports `--password-env`). |
| `render-pages` | Renders opaque RGB dynamic contact-sheet grids (`--grid-cols` × `--grid-rows` `1..4`, default `2×2` at `96 DPI`) or high-clarity `single` (`>= 180 DPI`) images with native `pymupdf` JPEG/PNG (`--format auto|jpeg|png`, `--jpeg-quality` `30..95`, 0 Pillow dependency), `total_bytes` budget reporting, optional `--crop left,top,width,height`, and open-ended `--pages` into `%TEMP%\v-pdf-bookmark\`. |
| `verify-anchors` | Calibrates printed-to-PDF page offsets (`--anchors`, solving `roman`, `constant`, `spread_2up`, `piecewise_reset` with multi-signal scoring + `/PageLabels` corroboration) OR runs deterministic 100%-entry full-tree body verification (`--outline <outline.json> [--local-window 2]`) detecting `exact`, `shifted`, `misplaced`, and `unmatched` entries without mutating titles. |
| `stitch-chunks` | Merges overlapping `RecognitionChunk` JSONs, deduplicates overlap zones, reconciles global heading tiers, promotes reset boundaries to L1, and outputs a sanitized `BookmarkOutlineDocument` (supports `--password-env`). |
| `sort-outline` | Deterministically sorts target sibling groups in an `outline.json` using Vietnamese dictionary collation (headword before parentheses, `A Ă Â..D Đ..U Ư` & tone ranks), optionally groups into letter buckets (`--group-by-letter`, `--letter-prefix "Vần "`, `--target-level`, `--parent-title`) pointing to each bucket's first sorted child page, sets `"ordering": "alphabetical"`, and preserves 100% of bookmark styles. |
| `apply` | Validates outline schema (including `italic`/`bold`/`color` & `ordering`) & source SHA-256 binding, preserves all hierarchy levels by default (`--max-depth None`), supports `--ordering`, `--collapse-level`, `--recalibrate-offset`, `--mode replace|merge|append` (preserving existing styles), and `--job-dir`, enforces 7-vector `/Sig`, encryption & protected-path gates, writes atomically with bounded transient lock retry, sets safe `/PageMode /UseOutlines`, runs 100% all-pages & typography round-trip verification, persists styles/ordering to session cache, and cleans same-source `< 1h` `job_*` temp dirs after `PASS`. |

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
├── pyproject.toml                 # Core & dev dependency configuration (v1.4.2)
├── scripts/
│   ├── vpdf_bookmark.py           # Unified PEP 723 CLI entrypoint (probe, inspect-toc, render-pages, verify-anchors, stitch-chunks, sort-outline, apply)
│   ├── _vn_encoding.py            # Per-span TCVN3/VNI decoder, NFC cleaner, Vietnamese dictionary collation, transient lock retry & TextLayerHealth
│   ├── _toc_sanitizer.py          # Stack normalizer, styling/ordering validator, deterministic Vietnamese A-Z sorter, ~250 legal budget & schema validator
│   ├── _pdf_probe.py              # 7-vector /Sig & 100%-node TOC audits/export (A-Z recognition, IUPAC & systemic gap gating), Tier 1/2/3 extractors, native JPEG/grid render & chunk planner
│   ├── _chunk_stitcher.py         # Multi-signal anchor offset solver, 100%-entry outline verifier & global chunk stitcher
│   ├── _pdf_writer.py             # 4-tuple typography writer, smart collapsing, transient lock retry, 100% content/style verifier & 1-turn recalibrator
│   ├── ocr_chunk_worker.py        # Isolated opt-in RapidOCR (rapidocr>=3.0 array-safe, Global.use_cls=False, --ocr-lang latin|vi, --mode headings|toc, --volume, resumable, 180° retry) worker
│   └── install.ps1                # -LiteralPath-hardened Windows PowerShell 13-file global installer
├── references/
│   ├── outline-schema.json        # Canonical JSON Schema (Draft 2020-12)
│   ├── vietnamese-patterns.md     # Vietnamese legal/academic heading, Level-4+ & shared-page reading-order patterns
│   └── pdf-edge-cases.md          # Edge-case playbook (offsets, >300p ±1 shifts, <=25 MB visual budget, locks, 7-vector signatures)
└── tests/                         # Full synthetic pytest suite + pypdf cross-reader checks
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
