# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pymupdf>=1.24",
#   "rapidocr>=3.0",
#   "pillow>=10.0",
# ]
# ///
"""Opt-in isolated heading/top-band OCR chunk worker for heavy TOC-less
scanned PDFs (> 30 pages).

Invoked ONLY after explicit user consent via:
    uv run --python 3.12 scripts/ocr_chunk_worker.py --pdf <pdf> --pages 1-60 --ocr-lang latin --out <chunk.json>

Features (v1.1.0):
- Default Latin recognition profile (`--ocr-lang latin`) tailored for Vietnamese/English,
  with bounded ONNX CPU threads (`--max-threads`).
- Opaque RGB band rendering (`alpha=False`) and automatic `native_dpi` upscaling on
  small-dimension scanned pages (`width < 480` or `height < 650`).
- Atomic resumable `.partial.json` checkpointing every N pages (`--checkpoint-interval 10`)
  under `%LOCALAPPDATA%\\v-pdf-bookmark\\cache`.
- Automatic 180-degree orientation retry when top-band mean confidence is low (`< 0.65`).
- Running-header inline printed page-number reset detection (`detected_page_resets`).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Callable

import pymupdf

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from _pdf_probe import (
    _CURRENCY_PREFIX_END_RE,
    _DECIMAL_PREFIX_END_RE,
    _LEADER_PAGE_SPLIT_RE,
    _PAGE_TOKEN_RE,
    _PERCENT_OR_CURRENCY_TOK_RE,
    _SPACED_PAGE_SPLIT_RE,
    _STANDALONE_LETTER_HEADER_RE,
    _TOC_HEADER_RE,
    _YEAR_RANGE_RE,
    _is_new_numbered_or_structural_item,
    classify_heading_pattern,
    extract_inline_margin_page_number,
    parse_page_spec,
    parse_roman,
)
from _vn_encoding import (
    atomic_replace_with_retry,
    clean_title,
    strip_vietnamese_diacritics,
    unlink_with_retry,
)

# Type for pluggable OCR callables:
# - OcrBandFn (--mode headings): (png_bytes, band_name, page_num) -> [(text, box_h, y0, confidence)]
# - OcrBoxFn  (--mode toc):      (png_bytes, band_name, page_num) -> [(text, x0, y0, x1, y1, confidence)]
OcrBandFn = Callable[[bytes, str, int], list[tuple[str, float, float, float]]]
OcrBoxFn = Callable[[bytes, str, int], list[tuple[str, float, float, float, float, float]]]

VALID_OCR_LANGS = ("latin", "vi", "en", "ch")
VALID_OCR_MODES = ("headings", "toc")
DEFAULT_MAX_THREADS = min(4, max(1, os.cpu_count() or 2))

_PAGE_NUM_RE = re.compile(r"^\s*(?:trang|page|tr\.?|p\.?)?\s*(\d{1,4})\s*$", re.IGNORECASE)
_CAPTION_RE = re.compile(
    r"^\s*(?:h[iì]nh|b[aả]ng|s[oơ]\s+[đd][oồ]|bi[eể]u\s+[đd][oồ]|[aả]nh|figure|fig\.?|table|chart)\s*(?:\d|[ivxlcdm]+[:.\-\s])",
    re.IGNORECASE,
)
_SINGLE_SPACE_ARABIC_PAGE_RE = re.compile(r"^(.*?\S)\s+(\d{1,4})\s*$")
_SINGLE_SPACE_ROMAN_PAGE_RE = re.compile(r"^(.*?\S)\s+([ivxlcdm]{1,6})\s*$")
_YEAR_CONTEXT_END_RE = re.compile(r"(?:n[aă]m|giai\s+[đd]o[aạ]n|t[uừ]|[đd][eế]n|period|year|[-–—])\s*$", re.IGNORECASE)

_ROMAN_VOLUMES_1_TO_20 = (
    "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX",
)
_VALID_ROMAN_VOLUMES = frozenset(_ROMAN_VOLUMES_1_TO_20)
_ARABIC_TO_ROMAN_VOLUME = {str(i + 1): r for i, r in enumerate(_ROMAN_VOLUMES_1_TO_20)}
_VOLUME_PREFIX_RE = re.compile(r"^(?:t[aậạ]p|quy[eểẻ]n|vol\.?|volume)\s*[:.\-]?\s*(.+)$", re.IGNORECASE)
_TOC_REF_ITEM_RE = re.compile(
    r"^\s*[.,·]*(\d{1,5}|[ivxlcdmIVXLCDM]{1,6})(?:\s*(?:\(([^()]+)\)|\[([^\[\]]+)\]))?\s*$"
)
_STANDALONE_BRACKETED_VOL_RE = re.compile(r"^\s*(?:\(([^()]+)\)|\[([^\[\]]+)\])\s*$")
_LEADER_MULTI_REF_SPLIT_RE = re.compile(
    r"^(.*?)(?:\s*(?:[.·•]{2,}|\u2026+|(?:\.\s+){2,}\.?|[-–—]{4,}|_{3,})\s*)(.+?)\s*$"
)
_SPACED_MULTI_REF_SPLIT_RE = re.compile(r"^(.*?\S)\s{3,}(.+?)\s*$")
_ENDS_WITH_PAGE_OR_VOL_HINT_RE = re.compile(
    r"(?:\b\d{1,5}\s*[\(\[][^\)\]]+[\)\]]|[\(\[]\s*(?:[IVXLCDM]{1,6}|\d{1,3}|[1l|]{1,3})\s*[\)\]])\s*$",
    re.IGNORECASE,
)


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def default_cache_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app) / "v-pdf-bookmark" / "cache"
    return Path.home() / ".cache" / "v-pdf-bookmark"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        atomic_replace_with_retry(tmp, path)
    except Exception:
        if tmp.exists():
            unlink_with_retry(tmp)
        raise


def _validate_worker_config(ocr_lang: str, max_threads: int, checkpoint_interval: int) -> tuple[str, int, int]:
    lang = str(ocr_lang or "latin").strip().lower()
    if lang not in VALID_OCR_LANGS:
        raise ValueError(f"Tham số --ocr-lang không hợp lệ ({ocr_lang!r}); cần một trong {VALID_OCR_LANGS}.")
    threads = int(max_threads)
    if not (1 <= threads <= 16):
        raise ValueError(f"Tham số --max-threads phải nằm trong 1..16 (nhận được {threads}).")
    interval = int(checkpoint_interval)
    if interval < 1:
        raise ValueError(f"Tham số --checkpoint-interval phải >= 1 (nhận được {interval}).")
    return lang, threads, interval


def _parse_rapidocr_result(raw_out: Any) -> list[tuple[str, float, float, float]]:
    """Normalize both rapidocr>=3.0 output objects and rapidocr_onnxruntime v1.x tuples
    using explicit is None / len(...) == 0 checks (ndarray-safe, FR-003).
    """
    lines: list[tuple[str, float, float, float]] = []
    if raw_out is None:
        return lines

    # rapidocr>=3.0 RapidOCROutput object (.boxes, .txts, .scores)
    if hasattr(raw_out, "boxes") and hasattr(raw_out, "txts") and hasattr(raw_out, "scores"):
        raw_boxes = getattr(raw_out, "boxes", None)
        raw_txts = getattr(raw_out, "txts", None)
        raw_scores = getattr(raw_out, "scores", None)
        if raw_boxes is None or raw_txts is None or raw_scores is None:
            return lines
        boxes = list(raw_boxes)
        txts = list(raw_txts)
        scores = list(raw_scores)
        if len(boxes) == 0 or len(txts) == 0 or len(scores) == 0:
            return lines
        for box, text, score in zip(boxes, txts, scores):
            ys = [float(pt[1]) for pt in box]
            y0 = min(ys)
            box_h = max(1.0, max(ys) - y0)
            lines.append((str(text), box_h, y0, float(score)))
        return lines

    # rapidocr_onnxruntime v1.x (result_list, elapse) tuple
    result = raw_out[0] if isinstance(raw_out, tuple) and len(raw_out) >= 1 else raw_out
    if result is None:
        return lines
    result_items = list(result)
    if len(result_items) == 0:
        return lines
    for entry in result_items:
        box, text, score = entry[0], str(entry[1]), float(entry[2])
        ys = [float(pt[1]) for pt in box]
        y0 = min(ys)
        box_h = max(1.0, max(ys) - y0)
        lines.append((text, box_h, y0, score))
    return lines


def _init_rapidocr_engine(ocr_lang: str = "latin", max_threads: int = DEFAULT_MAX_THREADS) -> Any:
    """Initialize RapidOCR across rapidocr>=3.0 (PP-OCRv5/PP-OCRv6) and v1.x fallback,
    always disabling line-level angle classification (Global.use_cls=False) and preserving
    bounded ONNX CPU thread caps across every attempt and fallback (FR-004, FR-005).
    """
    lang, threads, _ = _validate_worker_config(ocr_lang, max_threads, 10)

    try:
        import rapidocr as _rapidocr_mod
        from rapidocr import RapidOCR
    except ImportError:
        from rapidocr_onnxruntime import RapidOCR as RapidOCRLegacy

        for legacy_kwargs in (
            {"use_angle_cls": False, "intra_op_num_threads": threads, "inter_op_num_threads": 1},
            {"intra_op_num_threads": threads, "inter_op_num_threads": 1},
            {},
        ):
            try:
                return RapidOCRLegacy(**legacy_kwargs)
            except TypeError:
                continue
        return RapidOCRLegacy()

    LangRec = getattr(_rapidocr_mod, "LangRec", None)
    OCRVersion = getattr(_rapidocr_mod, "OCRVersion", None)
    ModelType = getattr(_rapidocr_mod, "ModelType", None)

    base_params: dict[str, Any] = {
        "Global.use_cls": False,
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }

    v5 = getattr(OCRVersion, "PPOCRV5", None) if OCRVersion is not None else None
    v6 = getattr(OCRVersion, "PPOCRV6", None) if OCRVersion is not None else None
    m_mobile = getattr(ModelType, "MOBILE", None) if ModelType is not None else None
    m_medium = getattr(ModelType, "MEDIUM", None) if ModelType is not None else None
    l_latin = getattr(LangRec, "LATIN", None) if LangRec is not None else None
    l_vi = getattr(LangRec, "VI", None) if LangRec is not None else None
    l_en = getattr(LangRec, "EN", None) if LangRec is not None else None
    l_ch = getattr(LangRec, "CH", None) if LangRec is not None else None

    def _latin_v5_params() -> dict[str, Any]:
        p = dict(base_params)
        if v5 is not None:
            p["Det.ocr_version"] = v5
            p["Rec.ocr_version"] = v5
        if m_mobile is not None:
            p["Det.model_type"] = m_mobile
            p["Rec.model_type"] = m_mobile
        if l_latin is not None:
            p["Rec.lang_type"] = l_latin
        return p

    attempts: list[dict[str, Any]] = []
    if lang == "latin":
        attempts.append(_latin_v5_params())
        if l_latin is not None:
            attempts.append({**base_params, "Rec.lang_type": l_latin})
        attempts.append(dict(base_params))
    elif lang == "vi":
        if v6 is not None:
            p_vi = dict(base_params)
            p_vi["Rec.ocr_version"] = v6
            p_vi["Rec.lang_type"] = l_vi if l_vi is not None else "vi"
            if m_medium is not None:
                p_vi["Rec.model_type"] = m_medium
            attempts.append(p_vi)
        attempts.append(_latin_v5_params())
        attempts.append(dict(base_params))
    elif lang == "en":
        p_en = dict(base_params)
        if v5 is not None:
            p_en["Det.ocr_version"] = v5
            p_en["Rec.ocr_version"] = v5
        if m_mobile is not None:
            p_en["Det.model_type"] = m_mobile
            p_en["Rec.model_type"] = m_mobile
        if l_en is not None:
            p_en["Rec.lang_type"] = l_en
        attempts.append(p_en)
        if l_en is not None:
            attempts.append({**base_params, "Rec.lang_type": l_en})
        attempts.append(dict(base_params))
    elif lang == "ch":
        if l_ch is not None:
            attempts.append({**base_params, "Rec.lang_type": l_ch})
        attempts.append(dict(base_params))

    unique_attempts: list[dict[str, Any]] = []
    for att in attempts:
        if att not in unique_attempts:
            unique_attempts.append(att)

    last_exc: Exception | None = None
    for att in unique_attempts:
        try:
            return RapidOCR(params=att)
        except TypeError as exc:
            last_exc = exc
            if "params" in str(exc):
                return RapidOCR()
            continue
        except Exception as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        raise last_exc
    return RapidOCR(params=dict(base_params))


def _build_rapidocr_callable(
    *,
    ocr_lang: str = "latin",
    max_threads: int = DEFAULT_MAX_THREADS,
) -> OcrBandFn:
    """Lazily initialize RapidOCR inside the isolated uv runtime (rapidocr>=3.0 with v1.x fallback)."""
    from PIL import Image

    engine = _init_rapidocr_engine(ocr_lang, max_threads)

    def _run(img_bytes: bytes, _band: str, _page_num: int) -> list[tuple[str, float, float, float]]:
        img = Image.open(io.BytesIO(img_bytes))
        raw_out = engine(img)
        return _parse_rapidocr_result(raw_out)

    return _run


def _chrome_key(text: str) -> str:
    folded = strip_vietnamese_diacritics(text)
    normalized = re.sub(r"\d+", "#", folded)
    normalized = re.sub(r"[^a-z#\s]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _page_has_full_image(page: pymupdf.Page) -> bool:
    page_area = abs(float(page.rect.width) * float(page.rect.height))
    if page_area <= 0:
        return False
    try:
        infos = page.get_image_info(xrefs=False) or []
    except Exception:
        return False
    for info in infos:
        bbox = info.get("bbox")
        if not bbox:
            continue
        inter = pymupdf.Rect(bbox) & page.rect
        if not inter.is_empty and (abs(inter.width * inter.height) / page_area) >= 0.80:
            return True
    return False


def _compute_effective_dpi(page: pymupdf.Page, base_dpi: int) -> int:
    """Upscale render DPI up to 300 on small-dimension scanned pages when native image DPI exceeds base_dpi."""
    rect = page.rect
    if float(rect.width) >= 480.0 and float(rect.height) >= 650.0:
        return base_dpi
    max_native = 0.0
    try:
        infos = page.get_image_info(xrefs=False) or []
    except Exception:
        infos = []
    for info in infos:
        for k in ("xres", "yres"):
            val = info.get(k)
            if isinstance(val, (int, float)) and val > max_native:
                max_native = float(val)
        bbox = info.get("bbox")
        pw = info.get("width")
        ph = info.get("height")
        if bbox and isinstance(pw, (int, float)) and isinstance(ph, (int, float)):
            br = pymupdf.Rect(bbox)
            if br.width > 1.0 and br.height > 1.0:
                calc_x = float(pw) * 72.0 / float(br.width)
                calc_y = float(ph) * 72.0 / float(br.height)
                max_native = max(max_native, calc_x, calc_y)
    if max_native > base_dpi:
        return min(300, max(base_dpi, int(round(max_native))))
    return base_dpi


def _mean_confidence(lines: list[tuple[str, float, float, float]]) -> float:
    if not lines:
        return 0.0
    return sum(float(item[3]) for item in lines) / len(lines)


def _extract_page_printed_num(
    bottom_lines: list[tuple[str, float, float, float]],
    top_lines: list[tuple[str, float, float, float]],
) -> int | None:
    """Extract printed page number from bottom band or top running header (FR-012, FR-013)."""
    margin_nums: list[int] = []
    for raw_txt, _bh, _y0, _conf in bottom_lines:
        num = extract_inline_margin_page_number(raw_txt)
        if num is not None:
            margin_nums.append(num)
    if margin_nums:
        return margin_nums[-1]

    # Fallback: top running-header inline prefix/suffix printed page number
    top_sorted = sorted(top_lines, key=lambda x: float(x[2]))
    for raw_txt, _bh, _y0, _conf in top_sorted[:3]:
        num = extract_inline_margin_page_number(raw_txt)
        if num is not None:
            return num
    return None


def run_ocr_chunk(
    *,
    pdf_path: Path | str,
    pages_spec: str,
    out_path: Path | str,
    top_band_ratio: float = 0.35,
    dpi: int = 150,
    ocr_lang: str = "latin",
    max_threads: int = DEFAULT_MAX_THREADS,
    checkpoint_interval: int = 10,
    cache_dir: Path | str | None = None,
    password: str | None = None,
    chunk_index: int = 0,
    ocr_fn: OcrBandFn | None = None,
) -> dict[str, Any]:
    """Run targeted top-band heading + bottom-band page-number OCR with %LOCALAPPDATA% caching,
    resumable atomic `.partial.json` checkpoints, and 180-degree low-confidence orientation retry.
    """
    lang, threads, interval = _validate_worker_config(ocr_lang, max_threads, checkpoint_interval)

    src_pdf = Path(pdf_path)
    out_file = Path(out_path)
    c_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
    c_dir.mkdir(parents=True, exist_ok=True)

    ratio_clamped = max(0.15, min(0.85, float(top_band_ratio)))
    src_sha = _sha256_file(src_pdf)

    doc = pymupdf.open(str(src_pdf))
    try:
        if doc.needs_pass:
            if not password or not bool(doc.authenticate(password)):
                raise PermissionError("Tệp PDF yêu cầu mật khẩu hợp lệ để chạy OCR.")
        target_pages = parse_page_spec(pages_spec, doc.page_count)
        if not target_pages:
            raise ValueError(f"Dải trang không hợp lệ hoặc rỗng: {pages_spec}")
        start_page = target_pages[0]
        end_page = target_pages[-1]

        cache_stem = f"{src_sha[:16]}_p{start_page}-{end_page}_tb{int(round(ratio_clamped * 100))}_d{dpi}_l{lang}"
        cache_file = c_dir / f"{cache_stem}.json"
        partial_file = c_dir / f"{cache_stem}.partial.json"

        if cache_file.exists():
            with open(cache_file, "r", encoding="utf-8-sig") as fh:
                cached_chunk = json.load(fh)
            _write_json_atomic(out_file, cached_chunk)
            return cached_chunk

        # Resume previously completed pages from atomic .partial.json checkpoint if present
        completed_pages: dict[str, dict[str, Any]] = {}
        if partial_file.exists():
            try:
                with open(partial_file, "r", encoding="utf-8-sig") as fh:
                    partial_data = json.load(fh)
                if isinstance(partial_data, dict) and isinstance(partial_data.get("completed_pages"), dict):
                    completed_pages = dict(partial_data["completed_pages"])
            except (OSError, json.JSONDecodeError):
                completed_pages = {}

        engine_fn = (
            ocr_fn
            if ocr_fn is not None
            else _build_rapidocr_callable(ocr_lang=lang, max_threads=threads)
        )

        newly_processed = 0
        for pnum in target_pages:
            pkey = str(pnum)
            if pkey in completed_pages:
                continue

            page = doc[pnum - 1]
            rect = page.rect
            eff_dpi = _compute_effective_dpi(page, dpi)
            top_clip = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * ratio_clamped)
            bot_clip = pymupdf.Rect(rect.x0, rect.y1 - rect.height * 0.12, rect.x1, rect.y1)

            top_png = page.get_pixmap(dpi=eff_dpi, clip=top_clip, alpha=False).tobytes("png")
            top_lines = engine_fn(top_png, "top", pnum) or []
            upright_mean = _mean_confidence(top_lines)

            rotated_180 = False
            needs_180_retry = (len(top_lines) > 0 and upright_mean < 0.65) or (
                len(top_lines) == 0 and _page_has_full_image(page)
            )
            if needs_180_retry:
                mat_180 = pymupdf.Matrix(eff_dpi / 72.0, eff_dpi / 72.0).prerotate(180)
                rot180_png = page.get_pixmap(matrix=mat_180, clip=top_clip, alpha=False).tobytes("png")
                rot_lines = engine_fn(rot180_png, "top_180", pnum) or []
                rot_mean = _mean_confidence(rot_lines)
                if rot_lines and rot_mean >= 0.65 and (rot_mean - upright_mean) >= 0.10:
                    top_lines = rot_lines
                    rotated_180 = True

            page_top_items: list[dict[str, Any]] = []
            for raw_txt, box_h, y0, conf in top_lines:
                cleaned = clean_title(raw_txt)
                if not cleaned or len(cleaned) < 2:
                    continue
                page_top_items.append(
                    {
                        "page": pnum,
                        "y0": round(float(y0), 2),
                        "title": cleaned,
                        "box_h": float(box_h),
                        "confidence": round(float(conf), 4),
                    }
                )

            bot_png = page.get_pixmap(dpi=eff_dpi, clip=bot_clip, alpha=False).tobytes("png")
            bot_lines = engine_fn(bot_png, "bottom", pnum) or []
            printed_num = _extract_page_printed_num(bot_lines, top_lines)

            completed_pages[pkey] = {
                "raw_top_items": page_top_items,
                "printed_num": printed_num,
                "rotated_180": rotated_180,
            }
            newly_processed += 1

            if newly_processed % interval == 0:
                _write_json_atomic(
                    partial_file,
                    {
                        "schema_version": "1.0",
                        "ocr_lang": lang,
                        "start_page": start_page,
                        "end_page": end_page,
                        "completed_pages": completed_pages,
                    },
                )
    finally:
        doc.close()

    # Reconstruct ordered items, printed page sequence, and rotated_180_pages
    raw_top_items: list[dict[str, Any]] = []
    all_heights: list[float] = []
    printed_by_page: list[tuple[int, int]] = []
    rotated_180_pages: list[int] = []

    for pnum in target_pages:
        pstate = completed_pages.get(str(pnum)) or {}
        if pstate.get("rotated_180"):
            rotated_180_pages.append(pnum)
        for item in pstate.get("raw_top_items") or []:
            raw_top_items.append(item)
            all_heights.append(float(item["box_h"]))
        pr_num = pstate.get("printed_num")
        if isinstance(pr_num, int) and pr_num >= 1:
            printed_by_page.append((pnum, pr_num))

    # Detect printed-page resets back to 1 (concatenated scanned documents)
    detected_resets: list[int] = []
    prev_pr: int | None = None
    for pnum, pr in printed_by_page:
        if prev_pr is not None and prev_pr >= 5 and pr in (1, 2) and pr < prev_pr - 3:
            detected_resets.append(pnum)
        prev_pr = pr

    # Sliding-window running header filter in OCR top band
    key_pages: dict[str, list[int]] = {}
    for item in raw_top_items:
        k = _chrome_key(item["title"])
        if k:
            key_pages.setdefault(k, []).append(item["page"])

    stripped_patterns: set[str] = set()
    for k, pages_list in key_pages.items():
        if len(pages_list) >= 3:
            for p in pages_list:
                if sum(1 for other in pages_list if abs(other - p) <= 9) >= 3:
                    stripped_patterns.add(k)
                    break

    median_h = float(statistics.median(all_heights)) if all_heights else 14.0
    if median_h <= 0:
        median_h = 14.0

    candidates: list[dict[str, Any]] = []
    for item in raw_top_items:
        title = item["title"]
        if _PAGE_NUM_RE.match(title) or _CAPTION_RE.match(title):
            continue
        k = _chrome_key(title)
        if k in stripped_patterns:
            continue

        size_ratio = round(item["box_h"] / median_h, 3)
        pattern = classify_heading_pattern(title)
        if size_ratio < 1.20 and pattern is None:
            continue

        candidates.append(
            {
                "page": item["page"],
                "y0": item["y0"],
                "title": title,
                "size_ratio": size_ratio,
                "is_bold": size_ratio >= 1.30,
                "pattern_family": pattern,
                "confidence": item["confidence"],
            }
        )

    candidates.sort(key=lambda c: (c["page"], c["y0"]))

    chunk_payload: dict[str, Any] = {
        "chunk_index": chunk_index,
        "start_page": start_page,
        "end_page": end_page,
        "overlap_start": 0 if start_page == 1 else start_page,
        "source_mode": "ocr_heading_bands",
        "ocr_lang": lang,
        "local_modal_font_size": round(median_h, 2),
        "stripped_header_patterns": sorted(stripped_patterns),
        "detected_page_resets": detected_resets,
        "rotated_180_pages": sorted(set(rotated_180_pages)),
        "candidates": candidates,
    }

    _write_json_atomic(cache_file, chunk_payload)
    _write_json_atomic(out_file, chunk_payload)
    unlink_with_retry(partial_file)
    return chunk_payload


def _parse_rapidocr_boxes(raw_out: Any) -> list[tuple[str, float, float, float, float, float]]:
    """Extract full (text, x0, y0, x1, y1, confidence) boxes from rapidocr>=3.0 or v1.x output
    using explicit is None / len(...) == 0 checks (ndarray-safe, FR-003).
    """
    boxes_out: list[tuple[str, float, float, float, float, float]] = []
    if raw_out is None:
        return boxes_out

    if hasattr(raw_out, "boxes") and hasattr(raw_out, "txts") and hasattr(raw_out, "scores"):
        raw_boxes = getattr(raw_out, "boxes", None)
        raw_txts = getattr(raw_out, "txts", None)
        raw_scores = getattr(raw_out, "scores", None)
        if raw_boxes is None or raw_txts is None or raw_scores is None:
            return boxes_out
        boxes = list(raw_boxes)
        txts = list(raw_txts)
        scores = list(raw_scores)
        if len(boxes) == 0 or len(txts) == 0 or len(scores) == 0:
            return boxes_out
        for box, text, score in zip(boxes, txts, scores):
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            boxes_out.append((str(text), min(xs), min(ys), max(xs), max(ys), float(score)))
        return boxes_out

    result = raw_out[0] if isinstance(raw_out, tuple) and len(raw_out) >= 1 else raw_out
    if result is None:
        return boxes_out
    result_items = list(result)
    if len(result_items) == 0:
        return boxes_out
    for entry in result_items:
        box, text, score = entry[0], str(entry[1]), float(entry[2])
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        boxes_out.append((text, min(xs), min(ys), max(xs), max(ys), score))
    return boxes_out


def _build_rapidocr_box_callable(
    *,
    ocr_lang: str = "latin",
    max_threads: int = DEFAULT_MAX_THREADS,
) -> OcrBoxFn:
    """Lazily initialize RapidOCR box callable for opt-in --mode toc extraction."""
    from PIL import Image

    engine = _init_rapidocr_engine(ocr_lang, max_threads)

    def _run(img_bytes: bytes, _band: str, _page_num: int) -> list[tuple[str, float, float, float, float, float]]:
        img = Image.open(io.BytesIO(img_bytes))
        raw_out = engine(img)
        return _parse_rapidocr_boxes(raw_out)

    return _run


def _mean_box_confidence(boxes: list[tuple[str, float, float, float, float, float]]) -> float:
    if not boxes:
        return 0.0
    return sum(float(item[5]) for item in boxes) / len(boxes)


def _normalize_volume_tag(
    raw_vol: str,
    *,
    allow_ocr_digits: bool = False,
    allow_arabic_vol: bool = False,
) -> str | None:
    """Normalize a volume tag (I..XX, Tập I, Vol. 2, or OCR vertical-stroke misreads
    1/l/| -> I, 11/ll/Il -> II, 111/lll/IIl -> III when allow_ocr_digits=True).
    """
    s = str(raw_vol or "").strip()
    if not s:
        return None
    if len(s) >= 2 and ((s[0] == "(" and s[-1] == ")") or (s[0] == "[" and s[-1] == "]")):
        s = s[1:-1].strip()
        if not s:
            return None

    has_explicit_prefix = False
    m_pref = _VOLUME_PREFIX_RE.match(s)
    if m_pref:
        has_explicit_prefix = True
        s = m_pref.group(1).strip()
        if not s:
            return None

    compact = re.sub(r"\s+", "", s)
    upper = compact.upper()
    if upper in _VALID_ROMAN_VOLUMES:
        return upper

    if (allow_arabic_vol or has_explicit_prefix) and compact in _ARABIC_TO_ROMAN_VOLUME:
        return _ARABIC_TO_ROMAN_VOLUME[compact]

    if allow_ocr_digits and len(compact) in (1, 2, 3) and all(ch in "1lI|" for ch in compact):
        return "I" * len(compact)

    return None


def _parse_toc_page_reference(raw_ref: str) -> list[dict[str, str | None]]:
    """Parse one or more comma/semicolon-separated ToC page/volume references
    (e.g. '155', '.454', '101 (I)', '127 (11)', '90, 99 (I)', '141 (I), 1155 (II)')
    with backward comma-group volume propagation. Returns [] if any segment is invalid.
    """
    s = str(raw_ref or "").strip()
    if not s:
        return []
    segments = re.split(r"(?<=\S)\s*[,;]\s*", s)
    refs: list[dict[str, str | None]] = []
    for seg in segments:
        seg_s = seg.strip()
        if not seg_s:
            return []
        m = _TOC_REF_ITEM_RE.match(seg_s)
        if not m:
            return []
        page_tok = m.group(1)
        if page_tok.isdigit():
            if int(page_tok) < 1:
                return []
        else:
            if parse_roman(page_tok) is None:
                return []
        raw_vol = m.group(2) if m.group(2) is not None else m.group(3)
        vol_norm: str | None = None
        if raw_vol is not None:
            vol_norm = _normalize_volume_tag(raw_vol, allow_ocr_digits=True, allow_arabic_vol=False)
            if vol_norm is None:
                return []
        refs.append({"page": page_tok, "volume": vol_norm})

    # Backward comma-group volume propagation: e.g. "90, 99 (I)" -> both carry volume "I"
    for idx in range(len(refs) - 1, -1, -1):
        vol = refs[idx]["volume"]
        if vol is not None:
            j = idx - 1
            while j >= 0 and refs[j]["volume"] is None:
                refs[j]["volume"] = vol
                j -= 1

    return refs


def _is_toc_page_ref_token(raw_tok: str) -> bool:
    """Return True if raw_tok is a standalone ToC page/volume reference (including trailing
    comma/semicolon on multi-box splits) or a standalone parenthesized/bracketed volume tag
    like '(I)', '(II)', '[III]', '(11)'.
    """
    tok = str(raw_tok or "").strip()
    if not tok:
        return False
    tok_clean = re.sub(r"[,;]+\s*$", "", tok).strip()
    if not tok_clean:
        return False
    if _parse_toc_page_reference(tok_clean):
        return True
    m_vol = _STANDALONE_BRACKETED_VOL_RE.match(tok_clean)
    if m_vol:
        inner = m_vol.group(1) if m_vol.group(1) is not None else m_vol.group(2)
        return _normalize_volume_tag(inner, allow_ocr_digits=True, allow_arabic_vol=False) is not None
    return False


def _split_toc_row_title_and_page_refs(
    row: list[dict[str, Any]],
) -> tuple[str, str | None, str, list[dict[str, str | None]]]:
    """Extract (clean_title, printed_page, raw_line, page_refs) from a baseline-grouped OCR row.
    Supports 1-box, 2-box, and 3+-box multi-volume/multi-page references while protecting
    botanical annotations ('Ba kích (rễ)'), year ranges ('2020 - 2025'), untagged 1900..2100
    years, decimals ('3.5'), percentages ('50%'), and currency tokens ('USD 50').
    """
    row_sorted = sorted(row, key=lambda b: b["x0"])
    non_empty = [b for b in row_sorted if str(b.get("text", "")).strip()]
    raw_line = " ".join(str(b["text"]).strip() for b in non_empty).strip()
    # 0. Guard full-row standalone page/volume references early (1-box or multi-box, e.g.
    #    "141 (I), 1155 (II)", "90; 99 (I)", "iv, 12") so _parse_toc_page_boxes hits the
    #    printed_page is None orphan drop guard and flushes pending cleanly, while standalone
    #    uppercase letter headers (I, V, X) still match _STANDALONE_LETTER_HEADER_RE first.
    if raw_line and _is_toc_page_ref_token(raw_line):
        return clean_title(raw_line), None, raw_line, []
    trailing_page: str | None = None
    page_refs: list[dict[str, str | None]] = []
    title_str = raw_line

    # 1. Multi-box suffix scan (2-box, 3-box, ..., k-box tail joined with space)
    if len(non_empty) >= 2:
        for split_idx in range(1, len(non_empty)):
            prev_box = non_empty[split_idx - 1]
            tail_first = non_empty[split_idx]
            gap = float(tail_first["x0"]) - float(prev_box["x1"])
            if gap < 6.0:
                continue
            tail_str = " ".join(str(b["text"]).strip() for b in non_empty[split_idx:]).strip()
            cand_refs = _parse_toc_page_reference(tail_str)
            if not cand_refs:
                continue
            cand_title = " ".join(str(b["text"]).strip() for b in non_empty[:split_idx]).strip()
            if not cand_title:
                continue
            prev_txt = str(prev_box["text"]).strip()
            first_tail_tok = str(tail_first["text"]).strip()
            has_vol = any(r["volume"] is not None for r in cand_refs)
            is_untagged_year = (
                not has_vol
                and len(cand_refs) == 1
                and cand_refs[0]["page"].isdigit()
                and 1900 <= int(cand_refs[0]["page"]) <= 2100
            )
            is_untagged_upper_roman = any(
                (not r["page"].isdigit()) and (not r["page"].islower()) and r["volume"] is None
                for r in cand_refs
            )
            is_spaced_decimal = first_tail_tok.startswith(".") and bool(re.search(r"\d\s*$", prev_txt))
            guarded = (
                bool(_CURRENCY_PREFIX_END_RE.search(prev_txt))
                or bool(_DECIMAL_PREFIX_END_RE.search(prev_txt))
                or bool(_PERCENT_OR_CURRENCY_TOK_RE.match(first_tail_tok))
                or bool(_YEAR_RANGE_RE.search(f"{prev_txt} {tail_str}"))
                or is_spaced_decimal
                or (is_untagged_upper_roman and gap < 24.0)
                or (is_untagged_year and (gap < 24.0 or bool(_YEAR_CONTEXT_END_RE.search(prev_txt))))
            )
            if not guarded:
                title_str = cand_title
                page_refs = cand_refs
                trailing_page = cand_refs[0]["page"]
                break

    # 2. Single-box / merged-line dot/dash leader or >=3-space split
    if trailing_page is None:
        m_lead = _LEADER_MULTI_REF_SPLIT_RE.match(title_str)
        if m_lead:
            cand_title = m_lead.group(1).strip()
            cand_ref = m_lead.group(2).strip()
            cand_refs = _parse_toc_page_reference(cand_ref)
            if cand_title and cand_refs:
                title_str = cand_title
                page_refs = cand_refs
                trailing_page = cand_refs[0]["page"]

    if trailing_page is None:
        m_sp = _SPACED_MULTI_REF_SPLIT_RE.match(title_str)
        if m_sp and not _YEAR_RANGE_RE.search(title_str):
            cand_title = m_sp.group(1).strip()
            cand_ref = m_sp.group(2).strip()
            cand_refs = _parse_toc_page_reference(cand_ref)
            if (
                cand_title
                and cand_refs
                and not _CURRENCY_PREFIX_END_RE.search(cand_title)
                and not _DECIMAL_PREFIX_END_RE.search(cand_title)
                and (
                    any(r["volume"] is not None for r in cand_refs)
                    or not _YEAR_CONTEXT_END_RE.search(cand_title)
                )
            ):
                title_str = cand_title
                page_refs = cand_refs
                trailing_page = cand_refs[0]["page"]

    # 3. Single-space trailing multi-volume/multi-page/single-page ref split (with strict guards)
    if trailing_page is None and not _YEAR_RANGE_RE.search(title_str):
        for m_ws in re.finditer(r"\s+", title_str):
            cand_title = title_str[: m_ws.start()].strip()
            cand_ref = title_str[m_ws.end() :].strip()
            if not cand_title or not cand_ref:
                continue
            cand_refs = _parse_toc_page_reference(cand_ref)
            if not cand_refs:
                continue
            # Protect uppercase standalone Roman numerals in headings like "Phần II", "Vần I", "Vitamin C"
            if any(
                (not r["page"].isdigit()) and (not r["page"].islower()) and r["volume"] is None
                for r in cand_refs
            ):
                continue
            has_vol = any(r["volume"] is not None for r in cand_refs)
            # Protect untagged 4-digit years 1900..2100 in single-space titles like "Lịch sử 1950"
            if (
                not has_vol
                and len(cand_refs) == 1
                and cand_refs[0]["page"].isdigit()
                and 1900 <= int(cand_refs[0]["page"]) <= 2100
            ):
                continue
            # Protect spaced decimals like "Hệ số 3 .5"
            if cand_ref.startswith(".") and re.search(r"\d\s*$", cand_title):
                continue
            if (
                _CURRENCY_PREFIX_END_RE.search(cand_title)
                or _DECIMAL_PREFIX_END_RE.search(cand_title)
                or (not has_vol and _YEAR_CONTEXT_END_RE.search(cand_title))
            ):
                continue
            title_str = cand_title
            page_refs = cand_refs
            trailing_page = cand_refs[0]["page"]
            break

    return clean_title(title_str), trailing_page, raw_line, page_refs


def _split_toc_row_title_and_page(row: list[dict[str, Any]]) -> tuple[str, str | None, str]:
    """Backward-compatible 3-tuple wrapper around _split_toc_row_title_and_page_refs."""
    title, printed_page, raw_line, _refs = _split_toc_row_title_and_page_refs(row)
    return title, printed_page, raw_line


def _parse_toc_page_boxes(
    raw_boxes: list[tuple[str, float, float, float, float, float]],
    *,
    page_num: int,
    img_width: float,
    img_height: float,
) -> tuple[list[dict[str, Any]], int]:
    """Cluster OCR boxes into 1..3 vertical columns using content-span coordinates
    (verso/recto margin-shift invariant), stitch wrapped lines with bounded <=2-line
    safety guards, and emit TocDraftLine records with structured page_refs.
    """
    items: list[dict[str, Any]] = []
    for raw_txt, x0, y0, x1, y1, conf in raw_boxes:
        txt = str(raw_txt).strip()
        if not txt:
            continue
        if _TOC_HEADER_RE.match(txt):
            continue
        if img_height > 0 and float(y0) > img_height * 0.90 and _PAGE_TOKEN_RE.match(txt):
            continue
        items.append(
            {
                "text": txt,
                "x0": float(x0),
                "y0": float(y0),
                "x1": float(x1),
                "y1": float(y1),
                "h": max(1.0, float(y1) - float(y0)),
                "conf": max(0.0, min(1.0, float(conf))),
                "is_page_tok": _is_toc_page_ref_token(txt),
            }
        )

    if not items:
        return [], 1

    # Two-phase content-span computation (FR-010): invariant to verso/recto binding margin shifts
    eff_w = max(float(img_width), max(b["x1"] for b in items), 1.0)
    body_items = [b for b in items if (b["x1"] - b["x0"]) <= eff_w * 0.65]
    if body_items:
        content_x0 = min(b["x0"] for b in body_items)
        content_x1 = max(b["x1"] for b in body_items)
        content_w = max(1.0, content_x1 - content_x0)
        refined_body = [b for b in body_items if (b["x1"] - b["x0"]) <= content_w * 0.65]
        if len(refined_body) >= 4:
            body_items = refined_body
            content_x0 = min(b["x0"] for b in body_items)
            content_x1 = max(b["x1"] for b in body_items)
            content_w = max(1.0, content_x1 - content_x0)
    else:
        content_x0 = min(b["x0"] for b in items)
        content_x1 = max(b["x1"] for b in items)
        content_w = max(1.0, content_x1 - content_x0)

    content_center = content_x0 + 0.5 * content_w

    # Detect valid vertical inter-column gutters via content-span x-interval sweep
    valid_gutters: list[tuple[int, float, float]] = []  # (crossings, width, mid_x)
    if len(body_items) >= 4:
        edge_lo = content_x0 + 0.14 * content_w
        edge_hi = content_x1 - 0.14 * content_w
        mid_lo = content_x0 + 0.16 * content_w
        mid_hi = content_x1 - 0.16 * content_w
        min_gutter_w = max(10.0, content_w * 0.015)

        x_edges = sorted({b["x1"] for b in body_items if edge_lo <= b["x1"] <= edge_hi})
        max_cross = max(1, int(0.10 * len(body_items)))
        for edge_x in x_edges:
            right_starts = [b["x0"] for b in body_items if b["x0"] >= edge_x - 2.0]
            if not right_starts:
                continue
            next_x = min(right_starts)
            gutter_w = next_x - edge_x
            if gutter_w < min_gutter_w:
                continue
            mid = (edge_x + next_x) * 0.5
            if not (mid_lo <= mid <= mid_hi):
                continue
            crossing = [b for b in body_items if b["x0"] < mid - 2.0 and b["x1"] > mid + 2.0]
            if len(crossing) > max_cross:
                continue
            left_b = [b for b in body_items if b["x1"] <= mid + 2.0]
            right_b = [b for b in body_items if b["x0"] >= mid - 2.0]
            left_text = [b for b in left_b if not b["is_page_tok"]]
            right_text = [b for b in right_b if not b["is_page_tok"]]
            if len(left_text) < 2 or len(right_text) < 2:
                continue
            # Reject within-column title-to-page-ref gaps on 1..3 column layouts:
            # immediate right cluster (both 0.12*content_w and tight 0.06*content_w) must not be >=70% page refs
            imm_right = [b for b in right_b if b["x0"] <= next_x + content_w * 0.12]
            tight_right = [b for b in right_b if b["x0"] <= next_x + content_w * 0.06]
            if (
                (imm_right and (sum(1 for b in imm_right if b["is_page_tok"]) / len(imm_right)) >= 0.70)
                or (tight_right and (sum(1 for b in tight_right if b["is_page_tok"]) / len(tight_right)) >= 0.70)
            ):
                continue
            l_lo, l_hi = min(b["y0"] for b in left_b), max(b["y1"] for b in left_b)
            r_lo, r_hi = min(b["y0"] for b in right_b), max(b["y1"] for b in right_b)
            if (min(l_hi, r_hi) - max(l_lo, r_lo)) > 10.0:
                valid_gutters.append((len(crossing), gutter_w, mid))

    # Deduplicate nearby gutters and pick up to 2 splits (1..3 columns)
    chosen_splits: list[float] = []
    if valid_gutters:
        # Sort by fewest crossings, widest gutter, closest to content-span center
        ranked = sorted(valid_gutters, key=lambda g: (g[0], -g[1], abs(g[2] - content_center)))
        first_mid = ranked[0][2]
        chosen_splits = [first_mid]
        for _cr, _gw, cand_mid in ranked[1:]:
            if abs(cand_mid - first_mid) >= content_w * 0.20:
                pair_splits = sorted([first_mid, cand_mid])
                # Confirm all 3 buckets have >= 2 non-page text boxes
                b0 = [b for b in body_items if not b["is_page_tok"] and b["x1"] <= pair_splits[0] + 2.0]
                b1 = [
                    b
                    for b in body_items
                    if not b["is_page_tok"]
                    and b["x0"] >= pair_splits[0] - 2.0
                    and b["x1"] <= pair_splits[1] + 2.0
                ]
                b2 = [b for b in body_items if not b["is_page_tok"] and b["x0"] >= pair_splits[1] - 2.0]
                if len(b0) >= 2 and len(b1) >= 2 and len(b2) >= 2:
                    chosen_splits = pair_splits
                    break

    col_count = len(chosen_splits) + 1
    columns: list[list[dict[str, Any]]] = [[] for _ in range(col_count)]
    for b in items:
        cx = (b["x0"] + b["x1"]) * 0.5
        if (b["x1"] - b["x0"]) > content_w * 0.65:
            columns[0].append(b)
            continue
        assigned = 0
        for s_idx, sp in enumerate(chosen_splits):
            if cx >= sp:
                assigned = s_idx + 1
        columns[assigned].append(b)

    toc_lines: list[dict[str, Any]] = []
    for col_idx, col_boxes in enumerate(columns):
        if not col_boxes:
            continue
        col_boxes.sort(key=lambda b: (round(b["y0"], 1), round(b["x0"], 1)))
        med_h = float(statistics.median([b["h"] for b in col_boxes])) if col_boxes else 18.0
        row_tol = max(6.0, 0.55 * med_h)

        rows: list[list[dict[str, Any]]] = []
        for box in col_boxes:
            if rows and abs(box["y0"] - rows[-1][0]["y0"]) <= row_tol:
                rows[-1].append(box)
            else:
                rows.append([box])

        parsed_rows: list[dict[str, Any]] = []
        for row in rows:
            title, printed_page, raw_line, page_refs = _split_toc_row_title_and_page_refs(row)
            if not title and printed_page is None:
                continue
            parsed_rows.append(
                {
                    "y0": round(min(b["y0"] for b in row), 2),
                    "y1": round(max(b["y1"] for b in row), 2),
                    "h": max(1.0, max(b["y1"] for b in row) - min(b["y0"] for b in row)),
                    "title": title,
                    "printed_page": printed_page,
                    "page_refs": list(page_refs) if printed_page is not None else [],
                    "raw_line": raw_line,
                    "conf": round(sum(b["conf"] for b in row) / len(row), 4),
                }
            )

        # Stitch wrapped multi-line titles within the column with bounded <=2-line safety guards (FR-009)
        pending: list[dict[str, Any]] = []
        wrap_gap_limit = max(28.0, 2.2 * med_h)

        def _emit_row(r_obj: dict[str, Any]) -> None:
            p_pg = r_obj["printed_page"]
            toc_lines.append(
                {
                    "source_page": page_num,
                    "column": col_idx,
                    "y0": r_obj["y0"],
                    "title": r_obj["title"],
                    "printed_page": p_pg,
                    "page_refs": list(r_obj["page_refs"]) if p_pg is not None else [],
                    "raw_line": r_obj["raw_line"],
                    "confidence": r_obj["conf"],
                }
            )

        def _flush_pending() -> None:
            for p_row in pending:
                _emit_row(p_row)
            pending.clear()

        for pr in parsed_rows:
            if pr["printed_page"] is None:
                # 1. Standalone letter header check FIRST (before orphan Roman page-ref check!)
                #    Protects A..Ư, Vần A..Ư including C, D, I, L, M, V, X
                if _STANDALONE_LETTER_HEADER_RE.match(pr["title"]):
                    if pending:
                        _flush_pending()
                    _emit_row(pr)
                    continue

                # 2. Bare orphan page/volume ref token -> flush pending and drop orphan token
                if _is_toc_page_ref_token(pr["raw_line"]):
                    if pending:
                        _flush_pending()
                    continue

                # 3. Row already ends with an unsplit page/volume hint -> flush pending & emit standalone
                if _ENDS_WITH_PAGE_OR_VOL_HINT_RE.search(pr["raw_line"]):
                    if pending:
                        _flush_pending()
                    _emit_row(pr)
                    continue

                # 4. New numbered/structural item flushes previous pending before buffering itself
                if _is_new_numbered_or_structural_item(pr["title"]):
                    if pending:
                        _flush_pending()
                    pending.append(pr)
                    continue

                # 5. Bounded <=2-line wrap guard: pending holds at most 1 line at all times
                if pending and (len(pending) >= 1 or (pr["y0"] - pending[-1]["y1"]) > wrap_gap_limit):
                    _flush_pending()
                pending.append(pr)
            else:
                can_stitch = (
                    len(pending) == 1
                    and (pr["y0"] - pending[-1]["y1"]) <= wrap_gap_limit
                    and not _is_new_numbered_or_structural_item(pr["title"])
                )
                if can_stitch:
                    merged_title = clean_title(
                        " ".join([p["title"] for p in pending if p["title"]] + ([pr["title"]] if pr["title"] else []))
                    )
                    merged_raw = " ".join(
                        [p["raw_line"] for p in pending if p["raw_line"]] + ([pr["raw_line"]] if pr["raw_line"] else [])
                    )
                    all_confs = [p["conf"] for p in pending] + [pr["conf"]]
                    toc_lines.append(
                        {
                            "source_page": page_num,
                            "column": col_idx,
                            "y0": pending[0]["y0"],
                            "title": merged_title,
                            "printed_page": pr["printed_page"],
                            "page_refs": list(pr["page_refs"]),
                            "raw_line": merged_raw,
                            "confidence": round(sum(all_confs) / len(all_confs), 4),
                        }
                    )
                    pending.clear()
                else:
                    if pending:
                        _flush_pending()
                    _emit_row(pr)
        if pending:
            _flush_pending()

    return toc_lines, col_count


def run_ocr_toc_draft(
    *,
    pdf_path: Path | str,
    pages_spec: str,
    out_path: Path | str,
    dpi: int = 180,
    ocr_lang: str = "latin",
    max_threads: int = DEFAULT_MAX_THREADS,
    checkpoint_interval: int = 10,
    cache_dir: Path | str | None = None,
    password: str | None = None,
    target_volume: str | None = None,
    ocr_box_fn: OcrBoxFn | None = None,
) -> dict[str, Any]:
    """Opt-in multi-column visual ToC draft OCR extractor with %LOCALAPPDATA% caching,
    resumable atomic `.partial.json` checkpoints, 180-degree low-confidence retry, and
    optional multi-volume target filtering (`--volume`, FR-008).
    """
    lang, threads, interval = _validate_worker_config(ocr_lang, max_threads, checkpoint_interval)
    dpi_int = int(dpi)
    if dpi_int < 72:
        raise ValueError(f"Tham số --dpi phải >= 72 cho chế độ --mode toc (nhận được {dpi_int}).")

    norm_vol: str | None = None
    if target_volume is not None:
        norm_vol = _normalize_volume_tag(
            str(target_volume),
            allow_ocr_digits=True,
            allow_arabic_vol=True,
        )
        if norm_vol is None:
            raise ValueError(
                f"Tham số --volume không hợp lệ ({target_volume!r}); "
                "cần ký hiệu tập La Mã (I..XX), số tập (1..20) hoặc dạng 'Tập I'/'Vol. 2'."
            )

    src_pdf = Path(pdf_path)
    out_file = Path(out_path)
    c_dir = Path(cache_dir) if cache_dir is not None else default_cache_dir()
    c_dir.mkdir(parents=True, exist_ok=True)
    src_sha = _sha256_file(src_pdf)

    doc = pymupdf.open(str(src_pdf))
    try:
        if doc.needs_pass:
            if not password or not bool(doc.authenticate(password)):
                raise PermissionError("Tệp PDF yêu cầu mật khẩu hợp lệ để chạy OCR.")
        target_pages = parse_page_spec(pages_spec, doc.page_count)
        if not target_pages:
            raise ValueError(f"Dải trang không hợp lệ hoặc rỗng: {pages_spec}")
        start_page = target_pages[0]
        end_page = target_pages[-1]

        vol_suffix = f"_v{norm_vol}" if norm_vol is not None else ""
        cache_stem = f"{src_sha[:16]}_toc_p{start_page}-{end_page}_d{dpi_int}_l{lang}{vol_suffix}"
        cache_file = c_dir / f"{cache_stem}.json"
        partial_file = c_dir / f"{cache_stem}.partial.json"

        if cache_file.exists():
            with open(cache_file, "r", encoding="utf-8-sig") as fh:
                cached_draft = json.load(fh)
            _write_json_atomic(out_file, cached_draft)
            return cached_draft

        completed_pages: dict[str, dict[str, Any]] = {}
        if partial_file.exists():
            try:
                with open(partial_file, "r", encoding="utf-8-sig") as fh:
                    partial_data = json.load(fh)
                if isinstance(partial_data, dict) and isinstance(partial_data.get("completed_pages"), dict):
                    completed_pages = dict(partial_data["completed_pages"])
            except (OSError, json.JSONDecodeError):
                completed_pages = {}

        engine_fn = (
            ocr_box_fn
            if ocr_box_fn is not None
            else _build_rapidocr_box_callable(ocr_lang=lang, max_threads=threads)
        )

        newly_processed = 0
        for pnum in target_pages:
            pkey = str(pnum)
            if pkey in completed_pages:
                continue

            page = doc[pnum - 1]
            eff_dpi = _compute_effective_dpi(page, dpi_int)
            pix = page.get_pixmap(dpi=eff_dpi, alpha=False)
            full_png = pix.tobytes("png")
            boxes = engine_fn(full_png, "full", pnum) or []
            upright_mean = _mean_box_confidence(boxes)

            rotated_180 = False
            needs_180_retry = (len(boxes) > 0 and upright_mean < 0.65) or (
                len(boxes) == 0 and _page_has_full_image(page)
            )
            if needs_180_retry:
                mat_180 = pymupdf.Matrix(eff_dpi / 72.0, eff_dpi / 72.0).prerotate(180)
                rot_pix = page.get_pixmap(matrix=mat_180, alpha=False)
                rot_boxes = engine_fn(rot_pix.tobytes("png"), "full_180", pnum) or []
                rot_mean = _mean_box_confidence(rot_boxes)
                if rot_boxes and rot_mean >= 0.65 and (rot_mean - upright_mean) >= 0.10:
                    boxes = rot_boxes
                    pix = rot_pix
                    rotated_180 = True

            page_lines, col_count = _parse_toc_page_boxes(
                boxes,
                page_num=pnum,
                img_width=float(pix.width),
                img_height=float(pix.height),
            )
            completed_pages[pkey] = {
                "column_count": col_count,
                "rotated_180": rotated_180,
                "lines": page_lines,
            }
            newly_processed += 1

            if newly_processed % interval == 0:
                _write_json_atomic(
                    partial_file,
                    {
                        "schema_version": "1.0",
                        "mode": "toc",
                        "ocr_lang": lang,
                        "dpi": dpi_int,
                        "start_page": start_page,
                        "end_page": end_page,
                        "completed_pages": completed_pages,
                    },
                )
    finally:
        doc.close()

    toc_draft_lines: list[dict[str, Any]] = []
    page_column_counts: dict[str, int] = {}
    rotated_180_pages: list[int] = []

    for pnum in target_pages:
        pkey = str(pnum)
        pstate = completed_pages.get(pkey) or {}
        page_column_counts[pkey] = int(pstate.get("column_count", 1))
        if pstate.get("rotated_180"):
            rotated_180_pages.append(pnum)
        toc_draft_lines.extend(pstate.get("lines") or [])

    filtered_other_volume_count = 0
    if norm_vol is not None:
        kept_lines: list[dict[str, Any]] = []
        for ln in toc_draft_lines:
            refs = ln.get("page_refs") or []
            vol_refs = [r for r in refs if r.get("volume") is not None]
            if vol_refs:
                matching_refs = [r for r in vol_refs if r.get("volume") == norm_vol]
                if matching_refs:
                    updated_ln = dict(ln)
                    updated_ln["printed_page"] = matching_refs[0]["page"]
                    updated_ln["page_refs"] = list(refs)
                    kept_lines.append(updated_ln)
                else:
                    filtered_other_volume_count += 1
            else:
                kept_lines.append(ln)
        toc_draft_lines = kept_lines

    toc_draft_lines.sort(key=lambda ln: (int(ln["source_page"]), int(ln["column"]), float(ln["y0"])))

    draft_payload: dict[str, Any] = {
        "schema_version": "1.0",
        "source_pdf": str(src_pdf.resolve()),
        "source_sha256": src_sha,
        "mode": "toc",
        "start_page": start_page,
        "end_page": end_page,
        "ocr_lang": lang,
        "dpi": dpi_int,
        "target_volume": norm_vol,
        "filtered_other_volume_count": filtered_other_volume_count,
        "rotated_180_pages": sorted(set(rotated_180_pages)),
        "page_column_counts": page_column_counts,
        "toc_draft_lines": toc_draft_lines,
        "line_count": len(toc_draft_lines),
    }

    _write_json_atomic(cache_file, draft_payload)
    _write_json_atomic(out_file, draft_payload)
    unlink_with_retry(partial_file)
    return draft_payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocr_chunk_worker",
        description="Opt-in isolated heading/top-band & columnar ToC OCR worker for scanned PDFs.",
    )
    parser.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    parser.add_argument("--pages", required=True, help="Dải trang của phân đoạn, ví dụ 1-60 hoặc 4-25")
    parser.add_argument("--out", required=True, help="Đường dẫn tệp JSON đầu ra (RecognitionChunk hoặc VisualTocOcrDraft)")
    parser.add_argument(
        "--mode",
        default="headings",
        help="Chế độ OCR: 'headings' (quét dải tiêu đề đầu trang, mặc định) hoặc 'toc' (trích nháp Mục lục nhiều cột tùy chọn)",
    )
    parser.add_argument("--top-band-ratio", type=float, default=0.35, help="Tỷ lệ dải đầu trang cần quét OCR (chế độ headings)")
    parser.add_argument(
        "--dpi",
        type=int,
        default=None,
        help="Độ phân giải ảnh đầu vào OCR (mặc định 150 cho headings, 180 cho toc)",
    )
    parser.add_argument(
        "--ocr-lang",
        choices=list(VALID_OCR_LANGS),
        default="latin",
        help="Hồ sơ nhận diện ngôn ngữ RapidOCR ('latin' mặc định PP-OCRv5 gọn nhẹ, 'vi' PP-OCRv6 MEDIUM, 'en', 'ch')",
    )
    parser.add_argument(
        "--max-threads",
        type=int,
        default=DEFAULT_MAX_THREADS,
        help="Giới hạn số luồng CPU ONNX (1..16)",
    )
    parser.add_argument(
        "--checkpoint-interval",
        type=int,
        default=10,
        help="Tần suất lưu điểm tiến độ .partial.json (mặc định mỗi 10 trang)",
    )
    parser.add_argument(
        "--volume",
        default=None,
        help="Lọc tập mục tiêu cho chế độ --mode toc trên sách tra cứu đa tập (vd. I, II, 1, 'Tập I')",
    )
    parser.add_argument("--cache-dir", default=None, help="Thư mục cache ngoài repo (mặc định %%LOCALAPPDATA%%\\v-pdf-bookmark\\cache)")
    parser.add_argument("--chunk-index", type=int, default=0, help="Chỉ số phân đoạn (0-based)")
    parser.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    args = build_parser().parse_args(argv)
    pw = os.environ.get(args.password_env) if args.password_env else None
    mode = str(args.mode or "headings").strip().lower()
    if mode not in VALID_OCR_MODES:
        sys.stdout.write(
            json.dumps(
                {
                    "status": "ERROR",
                    "error_code": "INVALID_INPUT",
                    "exit_code": 2,
                    "message": f"Tham số --mode không hợp lệ ({args.mode!r}); cần một trong {VALID_OCR_MODES}.",
                    "details": {"allowed_modes": list(VALID_OCR_MODES)},
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        return 2

    eff_dpi = int(args.dpi) if args.dpi is not None else (180 if mode == "toc" else 150)

    try:
        if mode == "toc":
            draft = run_ocr_toc_draft(
                pdf_path=args.pdf,
                pages_spec=args.pages,
                out_path=args.out,
                dpi=eff_dpi,
                ocr_lang=args.ocr_lang,
                max_threads=args.max_threads,
                checkpoint_interval=args.checkpoint_interval,
                cache_dir=args.cache_dir,
                password=pw,
                target_volume=args.volume,
            )
        else:
            chunk = run_ocr_chunk(
                pdf_path=args.pdf,
                pages_spec=args.pages,
                out_path=args.out,
                top_band_ratio=args.top_band_ratio,
                dpi=eff_dpi,
                ocr_lang=args.ocr_lang,
                max_threads=args.max_threads,
                checkpoint_interval=args.checkpoint_interval,
                cache_dir=args.cache_dir,
                password=pw,
                chunk_index=args.chunk_index,
            )
    except PermissionError as exc:
        sys.stdout.write(
            json.dumps(
                {
                    "status": "ERROR",
                    "error_code": "AUTH_OR_PERMISSION_BLOCKED",
                    "exit_code": 3,
                    "message": str(exc),
                    "details": {},
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        return 3
    except Exception as exc:
        sys.stdout.write(
            json.dumps(
                {
                    "status": "ERROR",
                    "error_code": "INVALID_INPUT",
                    "exit_code": 2,
                    "message": f"Lỗi OCR chunk worker: {exc}",
                    "details": {},
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
        return 2

    if mode == "toc":
        sys.stdout.write(
            json.dumps(
                {
                    "status": "OK",
                    "mode": "toc",
                    "out_file": str(Path(args.out).resolve()),
                    "start_page": draft["start_page"],
                    "end_page": draft["end_page"],
                    "ocr_lang": draft.get("ocr_lang", args.ocr_lang),
                    "dpi": draft.get("dpi", eff_dpi),
                    "target_volume": draft.get("target_volume"),
                    "filtered_other_volume_count": int(draft.get("filtered_other_volume_count", 0)),
                    "line_count": draft["line_count"],
                    "page_column_counts": draft["page_column_counts"],
                    "rotated_180_pages": draft.get("rotated_180_pages", []),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        sys.stdout.write(
            json.dumps(
                {
                    "status": "OK",
                    "out_file": str(Path(args.out).resolve()),
                    "start_page": chunk["start_page"],
                    "end_page": chunk["end_page"],
                    "ocr_lang": chunk.get("ocr_lang", args.ocr_lang),
                    "candidate_count": len(chunk["candidates"]),
                    "detected_page_resets": chunk["detected_page_resets"],
                    "rotated_180_pages": chunk.get("rotated_180_pages", []),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
