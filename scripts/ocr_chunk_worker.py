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
    classify_heading_pattern,
    extract_inline_margin_page_number,
    parse_page_spec,
)
from _vn_encoding import clean_title, strip_vietnamese_diacritics

# Type for pluggable OCR callable: (png_bytes, band_name, page_num) -> [(text, box_h, y0, confidence)]
OcrBandFn = Callable[[bytes, str, int], list[tuple[str, float, float, float]]]

VALID_OCR_LANGS = ("latin", "en", "ch")
DEFAULT_MAX_THREADS = min(4, max(1, os.cpu_count() or 2))

_PAGE_NUM_RE = re.compile(r"^\s*(?:trang|page|tr\.?|p\.?)?\s*(\d{1,4})\s*$", re.IGNORECASE)
_CAPTION_RE = re.compile(
    r"^\s*(?:h[iì]nh|b[aả]ng|s[oơ]\s+[đd][oồ]|bi[eể]u\s+[đd][oồ]|[aả]nh|figure|fig\.?|table|chart)\s*(?:\d|[ivxlcdm]+[:.\-\s])",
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
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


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
    """Normalize both rapidocr>=3.0 output objects and rapidocr_onnxruntime v1.x tuples."""
    lines: list[tuple[str, float, float, float]] = []
    if raw_out is None:
        return lines

    # rapidocr>=3.0 RapidOCROutput object (.boxes, .txts, .scores)
    if hasattr(raw_out, "boxes") and hasattr(raw_out, "txts") and hasattr(raw_out, "scores"):
        boxes = getattr(raw_out, "boxes") or []
        txts = getattr(raw_out, "txts") or []
        scores = getattr(raw_out, "scores") or []
        for box, text, score in zip(boxes, txts, scores):
            ys = [float(pt[1]) for pt in box]
            y0 = min(ys)
            box_h = max(1.0, max(ys) - y0)
            lines.append((str(text), box_h, y0, float(score)))
        return lines

    # rapidocr_onnxruntime v1.x (result_list, elapse) tuple
    result = raw_out[0] if isinstance(raw_out, tuple) and len(raw_out) >= 1 else raw_out
    if not result:
        return lines
    for entry in result:
        box, text, score = entry[0], str(entry[1]), float(entry[2])
        ys = [float(pt[1]) for pt in box]
        y0 = min(ys)
        box_h = max(1.0, max(ys) - y0)
        lines.append((text, box_h, y0, score))
    return lines


def _build_rapidocr_callable(
    *,
    ocr_lang: str = "latin",
    max_threads: int = DEFAULT_MAX_THREADS,
) -> OcrBandFn:
    """Lazily initialize RapidOCR inside the isolated uv runtime (rapidocr>=3.0 with v1.x fallback)."""
    from PIL import Image

    lang, threads, _ = _validate_worker_config(ocr_lang, max_threads, 10)
    engine: Any = None

    try:
        from rapidocr import LangRec, RapidOCR

        lang_map = {
            "latin": getattr(LangRec, "LATIN", None),
            "en": getattr(LangRec, "EN", None),
            "ch": getattr(LangRec, "CH", None),
        }
        params: dict[str, Any] = {
            "EngineConfig.onnxruntime.intra_op_num_threads": threads,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        if lang_map.get(lang) is not None:
            params["Rec.lang_type"] = lang_map[lang]
        try:
            engine = RapidOCR(params=params)
        except Exception:
            engine = RapidOCR()
    except ImportError:
        from rapidocr_onnxruntime import RapidOCR as RapidOCRLegacy

        try:
            engine = RapidOCRLegacy(intra_op_num_threads=threads, inter_op_num_threads=1)
        except Exception:
            engine = RapidOCRLegacy()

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
    try:
        partial_file.unlink(missing_ok=True)
    except OSError:
        pass
    return chunk_payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocr_chunk_worker",
        description="Opt-in isolated heading/top-band OCR chunk worker for heavy TOC-less scanned PDFs.",
    )
    parser.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    parser.add_argument("--pages", required=True, help="Dải trang của phân đoạn, ví dụ 1-60")
    parser.add_argument("--out", required=True, help="Đường dẫn tệp JSON RecognitionChunk đầu ra")
    parser.add_argument("--top-band-ratio", type=float, default=0.35, help="Tỷ lệ dải đầu trang cần quét OCR")
    parser.add_argument("--dpi", type=int, default=150, help="Độ phân giải ảnh đầu vào OCR")
    parser.add_argument(
        "--ocr-lang",
        choices=list(VALID_OCR_LANGS),
        default="latin",
        help="Hồ sơ nhận diện ngôn ngữ RapidOCR (mặc định 'latin' cho tiếng Việt/Anh)",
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
    parser.add_argument("--cache-dir", default=None, help="Thư mục cache ngoài repo (mặc định %%LOCALAPPDATA%%\\v-pdf-bookmark\\cache)")
    parser.add_argument("--chunk-index", type=int, default=0, help="Chỉ số phân đoạn (0-based)")
    parser.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    args = build_parser().parse_args(argv)
    pw = os.environ.get(args.password_env) if args.password_env else None
    try:
        chunk = run_ocr_chunk(
            pdf_path=args.pdf,
            pages_spec=args.pages,
            out_path=args.out,
            top_band_ratio=args.top_band_ratio,
            dpi=args.dpi,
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
