# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = [
#   "pymupdf>=1.24",
#   "rapidocr-onnxruntime>=1.3",
#   "pillow>=10.0",
# ]
# ///
"""Opt-in isolated Python 3.12 heading/top-band OCR chunk worker for heavy TOC-less
scanned PDFs (> 30 pages).

Invoked ONLY after explicit user consent via:
    uv run --python 3.12 scripts/ocr_chunk_worker.py --pdf <pdf> --pages 1-60 --out <chunk.json>

Caches chunk OCR results by SHA-256 + page range under %LOCALAPPDATA%\\v-pdf-bookmark\\cache
and emits RecognitionChunk JSON directly compatible with vpdf_bookmark.py stitch-chunks.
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

from _pdf_probe import classify_heading_pattern, parse_page_spec
from _vn_encoding import clean_title, strip_vietnamese_diacritics

# Type for pluggable OCR callable: (png_bytes, band_name, page_num) -> [(text, box_h, y0, confidence)]
OcrBandFn = Callable[[bytes, str, int], list[tuple[str, float, float, float]]]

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


def _build_rapidocr_callable() -> OcrBandFn:
    """Lazily initialize RapidOCR inside the isolated Python 3.12 uv runtime."""
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()

    def _run(img_bytes: bytes, _band: str, _page_num: int) -> list[tuple[str, float, float, float]]:
        img = Image.open(io.BytesIO(img_bytes))
        result, _ = engine(img)
        if not result:
            return []
        lines: list[tuple[str, float, float, float]] = []
        for entry in result:
            box, text, score = entry[0], str(entry[1]), float(entry[2])
            ys = [float(pt[1]) for pt in box]
            y0 = min(ys)
            box_h = max(1.0, max(ys) - y0)
            lines.append((text, box_h, y0, score))
        return lines

    return _run


def _chrome_key(text: str) -> str:
    folded = strip_vietnamese_diacritics(text)
    normalized = re.sub(r"\d+", "#", folded)
    normalized = re.sub(r"[^a-z#\s]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def run_ocr_chunk(
    *,
    pdf_path: Path | str,
    pages_spec: str,
    out_path: Path | str,
    top_band_ratio: float = 0.35,
    dpi: int = 150,
    cache_dir: Path | str | None = None,
    password: str | None = None,
    chunk_index: int = 0,
    ocr_fn: OcrBandFn | None = None,
) -> dict[str, Any]:
    """Run targeted top-band heading + bottom-band page-number OCR with %LOCALAPPDATA% caching."""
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

        cache_key = f"{src_sha[:16]}_p{start_page}-{end_page}_tb{int(round(ratio_clamped * 100))}_d{dpi}.json"
        cache_file = c_dir / cache_key
        if cache_file.exists():
            with open(cache_file, "r", encoding="utf-8-sig") as fh:
                cached_chunk = json.load(fh)
            _write_json_atomic(out_file, cached_chunk)
            return cached_chunk

        engine_fn = ocr_fn if ocr_fn is not None else _build_rapidocr_callable()

        raw_top_items: list[dict[str, Any]] = []
        all_heights: list[float] = []
        printed_by_page: list[tuple[int, int]] = []

        for pnum in target_pages:
            page = doc[pnum - 1]
            rect = page.rect
            top_clip = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * ratio_clamped)
            bot_clip = pymupdf.Rect(rect.x0, rect.y1 - rect.height * 0.12, rect.x1, rect.y1)

            top_png = page.get_pixmap(dpi=dpi, clip=top_clip).tobytes("png")
            for raw_txt, box_h, y0, conf in engine_fn(top_png, "top", pnum):
                cleaned = clean_title(raw_txt)
                if not cleaned or len(cleaned) < 2:
                    continue
                all_heights.append(float(box_h))
                raw_top_items.append(
                    {
                        "page": pnum,
                        "y0": round(float(y0), 2),
                        "title": cleaned,
                        "box_h": float(box_h),
                        "confidence": round(float(conf), 4),
                    }
                )

            bot_png = page.get_pixmap(dpi=dpi, clip=bot_clip).tobytes("png")
            margin_nums: list[int] = []
            for raw_txt, _bh, _y0, _conf in engine_fn(bot_png, "bottom", pnum):
                m = _PAGE_NUM_RE.match(raw_txt.strip())
                if m:
                    margin_nums.append(int(m.group(1)))
            if margin_nums:
                printed_by_page.append((pnum, margin_nums[-1]))
    finally:
        doc.close()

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
        "local_modal_font_size": round(median_h, 2),
        "stripped_header_patterns": sorted(stripped_patterns),
        "detected_page_resets": detected_resets,
        "candidates": candidates,
    }

    _write_json_atomic(cache_file, chunk_payload)
    _write_json_atomic(out_file, chunk_payload)
    return chunk_payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ocr_chunk_worker",
        description="Opt-in isolated Python 3.12 heading/top-band OCR chunk worker for heavy TOC-less scanned PDFs.",
    )
    parser.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    parser.add_argument("--pages", required=True, help="Dải trang của phân đoạn, ví dụ 1-60")
    parser.add_argument("--out", required=True, help="Đường dẫn tệp JSON RecognitionChunk đầu ra")
    parser.add_argument("--top-band-ratio", type=float, default=0.35, help="Tỷ lệ dải đầu trang cần quét OCR")
    parser.add_argument("--dpi", type=int, default=150, help="Độ phân giải ảnh đầu vào OCR")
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
                "candidate_count": len(chunk["candidates"]),
                "detected_page_resets": chunk["detected_page_resets"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
