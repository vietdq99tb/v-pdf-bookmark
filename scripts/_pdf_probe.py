"""PDF probe, security/signature/TOC audits, Tier 1 LINK_GOTO, Tier 2 front/back ToC
vs Index parser, Tier 3 body headings, and render-pages engine.

Implements PdfProbeManifest, Tier1LinkAudit, Tier2TocAudit, Tier3HeadingAudit,
ExistingTocAudit, SignatureAudit, and EncryptionAudit per data-model.md.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from _vn_encoding import (
    assess_text_layer_health,
    clean_title,
    decode_span_text,
    extract_page_decoded_text,
    normalize_nfc,
    strip_vietnamese_diacritics,
)

# Headings that identify a genuine Table of Contents page
_TOC_HEADER_RE = re.compile(
    r"^\s*(?:m[uụ]c\s+l[uụ]c|table\s+of\s+contents|contents|danh\s+m[uụ]c\s+n[oộ]i\s+dung)\s*[:\-–—]?\s*$",
    re.IGNORECASE,
)

# Headings that identify an Index / Reference / List of Figures/Tables (MUST exclude from Tier 1 & Tier 2)
_INDEX_HEADER_RE = re.compile(
    r"^\s*(?:ch[iỉ]\s+m[uụ]c(?:\s+t[uừ]\s+kh[oó]a)?|index|subject\s+index|author\s+index|"
    r"b[aả]ng\s+tra\s+c[uứ]u|danh\s+m[uụ]c\s+(?:c[aá]c\s+)?(?:h[iì]nh|b[aả]ng|s[oơ]\s+[đd][oồ]|bi[eể]u\s+[đd][oồ])|"
    r"list\s+of\s+(?:figures|tables)|t[aà]i\s+li[eệ]u\s+tham\s+kh[aả]o|references|bibliography)\b",
    re.IGNORECASE,
)

# Comma-separated multi-page entries characteristic of an alphabetical Index
_INDEX_MULTI_PAGE_RE = re.compile(r",\s*\d{1,4}\s*,\s*\d{1,4}")
_PAGE_TOKEN_RE = re.compile(r"^(?:[ivxlcdmIVXLCDM]{1,7}|\d{1,5})$")
_LEADER_PAGE_SPLIT_RE = re.compile(
    r"^(.*?)(?:\s*(?:\.{2,}|\u2026+|(?:\.\s+){2,}\.?|-{4,}|_{3,})\s*)([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$"
)
_SPACED_PAGE_SPLIT_RE = re.compile(r"^(.*?)\s{3,}([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$")
_YEAR_RANGE_RE = re.compile(r"(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}\s*$")

_ROMAN_VALS = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def parse_roman(token: str) -> int | None:
    """Parse a Roman numeral (i..mmm) into an integer, or None if invalid."""
    s = token.strip().lower()
    if not s or not re.fullmatch(r"[ivxlcdm]{1,7}", s):
        return None
    total = 0
    prev = 0
    for ch in reversed(s):
        val = _ROMAN_VALS[ch]
        if val < prev:
            total -= val
        else:
            total += val
            prev = val
    return total if total > 0 else None


def parse_page_spec(spec: str, page_count: int) -> list[int]:
    """Parse 1-based page specification like '1-12,240-250' into sorted unique pages.

    Raises ValueError for empty, malformed, non-positive, reversed, or completely
    out-of-range specifications.
    """
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("Dải trang không được rỗng.")

    pages: set[int] = set()
    parts = [p.strip() for p in spec.split(",")]
    if any(not p for p in parts):
        raise ValueError(f"Dải trang chứa phần tử rỗng không hợp lệ: {spec!r}")

    for part in parts:
        if "-" in part:
            pieces = part.split("-")
            if len(pieces) != 2 or not pieces[0].strip() or not pieces[1].strip():
                raise ValueError(f"Định dạng dải trang không hợp lệ: {part!r}")
            raw_lo = int(pieces[0].strip())
            raw_hi = int(pieces[1].strip())
            if raw_lo < 1 or raw_hi < 1:
                raise ValueError(f"Số trang phải lớn hơn hoặc bằng 1: {part!r}")
            if raw_lo > raw_hi:
                raise ValueError(f"Dải trang ngược không hợp lệ ({raw_lo} > {raw_hi}): {part!r}")
            lo = max(1, raw_lo)
            hi = min(page_count, raw_hi)
            if lo <= hi:
                pages.update(range(lo, hi + 1))
        else:
            p = int(part)
            if p < 1:
                raise ValueError(f"Số trang phải lớn hơn hoặc bằng 1: {part!r}")
            if 1 <= p <= page_count:
                pages.add(p)

    if not pages:
        raise ValueError(
            f"Không có trang nào thuộc phạm vi hợp lệ 1..{page_count} trong dải {spec!r}."
        )
    return sorted(pages)


def get_page_mode(doc: pymupdf.Document) -> str:
    """Read catalog /PageMode safely without leading slash."""
    try:
        kind, val = doc.xref_get_key(doc.pdf_catalog(), "PageMode")
        if kind == "name" and isinstance(val, str):
            return val.lstrip("/")
    except Exception:
        pass
    return ""


def get_page_labels_safe(doc: pymupdf.Document) -> list[dict[str, Any]]:
    try:
        labels = doc.get_page_labels()
        return list(labels) if labels else []
    except Exception:
        return []


def audit_signatures(doc: pymupdf.Document) -> dict[str, Any]:
    """3-layer digital signature detector (SigFlags, signature widgets, /Sig xrefs)."""
    sigflags = 0
    try:
        sf = doc.get_sigflags()
        sigflags = int(sf) if sf and sf > 0 else 0
    except Exception:
        sigflags = 0

    signed_widget_count = 0
    for page in doc:
        try:
            widgets = page.widgets()
        except Exception:
            widgets = None
        if not widgets:
            continue
        for w in widgets:
            is_sig_type = getattr(w, "field_type", None) == pymupdf.PDF_WIDGET_TYPE_SIGNATURE
            is_signed = bool(getattr(w, "is_signed", False))
            if is_sig_type or is_signed:
                signed_widget_count += 1

    sig_xref_count = 0
    try:
        xref_len = doc.xref_length()
        for xref in range(1, xref_len):
            t_kind, t_val = doc.xref_get_key(xref, "Type")
            ft_kind, ft_val = doc.xref_get_key(xref, "FT")
            if (t_kind == "name" and t_val == "/Sig") or (ft_kind == "name" and ft_val == "/Sig"):
                sig_xref_count += 1
    except Exception:
        pass

    has_signature = (sigflags > 0) or (signed_widget_count > 0) or (sig_xref_count > 0)
    return {
        "has_signature": has_signature,
        "sigflags": sigflags,
        "signed_widget_count": signed_widget_count,
        "sig_xref_count": sig_xref_count,
    }


def audit_existing_toc(doc: pymupdf.Document) -> dict[str, Any]:
    """Classify pre-existing outline into empty | healthy | flat | broken."""
    raw_toc = doc.get_toc(simple=True) or []
    count = len(raw_toc)
    if count == 0:
        return {
            "status": "empty",
            "count": 0,
            "max_depth": 0,
            "invalid_page_count": 0,
            "sample": [],
        }

    page_count = doc.page_count
    max_depth = max(int(item[0]) for item in raw_toc)
    invalid_pages = sum(1 for item in raw_toc if not (1 <= int(item[2]) <= page_count))
    unique_pages = len({int(item[2]) for item in raw_toc})
    sample = [[int(i[0]), normalize_nfc(str(i[1])), int(i[2])] for i in raw_toc[:15]]

    # Broken outline heuristics: trivially 1-2 placeholder nodes, invalid pages, or all pointing to p.1
    trivial_titles = {"cover", "untitled", "document", "page 1", "bìa", "trang bìa"}
    is_trivial_single = count == 1 and (
        str(raw_toc[0][1]).strip().lower() in trivial_titles
        or str(raw_toc[0][1]).strip().lower().endswith(".pdf")
        or str(raw_toc[0][1]).strip().lower().endswith(".docx")
    )

    if (
        invalid_pages > 0
        or is_trivial_single
        or (count >= 3 and unique_pages <= 1)
        or (count >= 2 and unique_pages <= 1 and page_count >= 5)
    ):
        status = "broken"
    elif max_depth <= 1 and count >= 4:
        status = "flat"
    elif count >= 2:
        status = "healthy"
    else:
        status = "broken"

    return {
        "status": status,
        "count": count,
        "max_depth": max_depth,
        "invalid_page_count": invalid_pages,
        "sample": sample,
    }


def _extract_decoded_fragments(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Extract line-level decoded text fragments with geometry and style metadata."""
    fragments: list[dict[str, Any]] = []
    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            direction = line.get("dir", (1.0, 0.0))
            parts: list[str] = []
            sizes: list[float] = []
            bold_chars = 0
            total_chars = 0
            for sp in spans:
                txt = decode_span_text(sp.get("text", ""), sp.get("font", ""))
                if not txt:
                    continue
                parts.append(txt)
                n_ch = len(txt.strip())
                total_chars += n_ch
                sizes.append(float(sp.get("size", 11.0)))
                flags = int(sp.get("flags", 0))
                font_low = str(sp.get("font", "")).lower()
                if (flags & 16) or ("bold" in font_low) or ("bd" in font_low) or font_low.endswith("b"):
                    bold_chars += n_ch
            merged = "".join(parts).strip()
            if not merged:
                continue
            bbox = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
            fragments.append(
                {
                    "x0": float(bbox[0]),
                    "y0": float(bbox[1]),
                    "x1": float(bbox[2]),
                    "y1": float(bbox[3]),
                    "text": normalize_nfc(merged),
                    "font_size": round(max(sizes) if sizes else 11.0, 2),
                    "is_bold": bold_chars > 0 and bold_chars >= total_chars * 0.5,
                    "dir": (float(direction[0]), float(direction[1])),
                }
            )
    return fragments


def _front_and_back_windows(page_count: int) -> tuple[list[int], list[int]]:
    """Return 1-based front and back candidate page windows."""
    span = min(25, max(5, math.ceil(0.15 * page_count)))
    front = list(range(1, min(page_count, span) + 1))
    back_start = max(1, page_count - span + 1)
    back = list(range(back_start, page_count + 1))
    return front, back


def _extract_text_in_rect(page: pymupdf.Page, rect: pymupdf.Rect) -> str:
    """Extract decoded text overlapping a link annotation rectangle."""
    padded = pymupdf.Rect(rect.x0 - 2, rect.y0 - 2, rect.x1 + 2, rect.y1 + 2)
    parts: list[str] = []
    text_dict = page.get_text("dict", clip=padded)
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            line_parts = [
                decode_span_text(sp.get("text", ""), sp.get("font", ""))
                for sp in line.get("spans", [])
            ]
            line_str = "".join(line_parts).strip()
            if line_str:
                parts.append(line_str)
    return clean_title(" ".join(parts))


def extract_tier1_links(doc: pymupdf.Document) -> dict[str, Any]:
    """Tier 1: Extract clickable LINK_GOTO ToC entries with Word/WPS broken-link gates."""
    page_count = doc.page_count
    front, back = _front_and_back_windows(page_count)
    scan_pages = sorted(set(front + back))

    toc_pages: list[int] = []
    entries: list[dict[str, Any]] = []

    for pnum in scan_pages:
        page = doc[pnum - 1]
        links = page.get_links() or []
        goto_links = [
            lk
            for lk in links
            if lk.get("kind") == pymupdf.LINK_GOTO
            and isinstance(lk.get("page"), int)
            and 0 <= lk["page"] < page_count
            and lk.get("from") is not None
        ]
        if not goto_links:
            continue

        # Exclude Index, References, and List of Figures/Tables pages from Tier 1 (FR-004)
        frags = _extract_decoded_fragments(page)
        if _is_index_page(frags):
            continue

        # Require either >=3 goto links on page OR an explicit ToC header on this page
        top_frags = sorted(frags, key=lambda f: f["y0"])[:6]
        has_toc_header = any(_TOC_HEADER_RE.match(f["text"]) for f in top_frags)
        if len(goto_links) < 3 and not has_toc_header:
            continue

        # Sort links top-to-bottom then left-to-right
        goto_links.sort(key=lambda lk: (round(lk["from"].y0, 1), round(lk["from"].x0, 1)))
        page_entries: list[dict[str, Any]] = []
        for lk in goto_links:
            rect = pymupdf.Rect(lk["from"])
            title = _extract_text_in_rect(page, rect)
            if not title:
                continue
            page_entries.append(
                {
                    "title": title,
                    "target_page": int(lk["page"]) + 1,  # 0-based -> 1-based physical
                    "source_page": pnum,
                    "x0": round(float(rect.x0), 2),
                }
            )

        if page_entries:
            toc_pages.append(pnum)
            entries.extend(page_entries)

    if not entries:
        return {
            "toc_pages": [],
            "valid": False,
            "rejection_reason": None,
            "entries": [],
        }

    # Word / WPS broken-link sanity gates (research.md R2)
    targets = [e["target_page"] for e in entries]
    unique_targets = len(set(targets))
    toc_page_set = set(toc_pages)

    if (len(entries) >= 4 and unique_targets <= 1) or (len(entries) >= 2 and unique_targets == 1):
        return {
            "toc_pages": toc_pages,
            "valid": False,
            "rejection_reason": "word_bug_all_links_same_target",
            "entries": entries,
        }

    self_pointing = sum(1 for t in targets if t in toc_page_set)
    if self_pointing / len(targets) >= 0.80:
        return {
            "toc_pages": toc_pages,
            "valid": False,
            "rejection_reason": "self_pointing_toc_links",
            "entries": entries,
        }

    if len(targets) >= 3:
        violations = sum(1 for a, b in zip(targets, targets[1:]) if b < a)
        if violations / (len(targets) - 1) > 0.20:
            return {
                "toc_pages": toc_pages,
                "valid": False,
                "rejection_reason": "non_monotonic_link_targets",
                "entries": entries,
            }

    return {
        "toc_pages": toc_pages,
        "valid": True,
        "rejection_reason": None,
        "entries": entries,
    }


def _is_index_page(fragments: list[dict[str, Any]]) -> bool:
    """Detect whether a page is an Index, List of Figures/Tables, or References page."""
    if not fragments:
        return False
    # Inspect top 5 lines for explicit Index/References header
    top_frags = sorted(fragments, key=lambda f: f["y0"])[:5]
    for f in top_frags:
        if _INDEX_HEADER_RE.match(f["text"]):
            return True

    # Structural check: high ratio of comma-separated multiple page numbers ("12, 45, 89")
    multi_page_hits = sum(1 for f in fragments if _INDEX_MULTI_PAGE_RE.search(f["text"]))
    if len(fragments) >= 4 and multi_page_hits / len(fragments) >= 0.40:
        return True
    return False


def _split_column_fragments(
    fragments: list[dict[str, Any]],
    page_width: float,
) -> list[list[dict[str, Any]]]:
    """Detect 2-column layout and return column buckets ordered left-to-right."""
    if len(fragments) < 6 or page_width <= 0:
        return [fragments]

    mid = page_width * 0.5
    # Exclude full-width header/footer lines when detecting column split
    body_frags = [f for f in fragments if not _TOC_HEADER_RE.match(f["text"])]
    left = [f for f in body_frags if f["x1"] <= mid + 8]
    right = [f for f in body_frags if f["x0"] >= mid - 8]
    spanning = [f for f in body_frags if f["x0"] < mid - 12 and f["x1"] > mid + 12]

    # Need clear left and right groups and very few spanning lines
    if len(left) >= 3 and len(right) >= 3 and len(spanning) <= max(1, int(0.15 * len(body_frags))):
        # Ensure left and right have overlapping Y ranges (true side-by-side columns)
        l_ys = [f["y0"] for f in left]
        r_ys = [f["y0"] for f in right]
        overlap_lo = max(min(l_ys), min(r_ys))
        overlap_hi = min(max(l_ys), max(r_ys))
        if overlap_hi > overlap_lo + 10:
            return [left, right]

    return [fragments]


def _parse_column_toc_lines(
    col_frags: list[dict[str, Any]],
    page_num: int,
    page_height: float,
) -> list[dict[str, Any]]:
    """Group fragments in one column into visual rows, extract trailing pages, stitch wraps."""
    if not col_frags:
        return []

    # Sort top-to-bottom then left-to-right, excluding standalone page-number footers
    filtered = [
        f
        for f in col_frags
        if not (
            f["y0"] > page_height * 0.90
            and _PAGE_TOKEN_RE.match(f["text"].strip())
        )
        and not _TOC_HEADER_RE.match(f["text"])
    ]
    filtered.sort(key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))

    # Cluster into visual rows with matching baseline (within 4.5pt)
    rows: list[list[dict[str, Any]]] = []
    for frag in filtered:
        if rows and abs(frag["y0"] - rows[-1][0]["y0"]) <= 4.5:
            rows[-1].append(frag)
        else:
            rows.append([frag])

    raw_lines: list[dict[str, Any]] = []
    for row in rows:
        row.sort(key=lambda f: f["x0"])
        trailing_page: str | None = None
        title_parts: list[str] = []

        if len(row) >= 2:
            last = row[-1]
            prev = row[-2]
            gap = last["x0"] - prev["x1"]
            last_tok = last["text"].strip()
            if (
                gap >= 14.0
                and _PAGE_TOKEN_RE.match(last_tok)
                and not _YEAR_RANGE_RE.search(f"{prev['text']} {last_tok}")
            ):
                trailing_page = last_tok
                title_parts = [f["text"] for f in row[:-1]]
            else:
                title_parts = [f["text"] for f in row]
        else:
            title_parts = [row[0]["text"]]

        joined = " ".join(title_parts).strip()

        # If trailing_page not already separated by column gap, check dot leaders / wide spaces
        if trailing_page is None:
            m_lead = _LEADER_PAGE_SPLIT_RE.match(joined)
            if m_lead:
                cand_title = m_lead.group(1).strip()
                cand_page = m_lead.group(2).strip()
                if cand_title:
                    joined = cand_title
                    trailing_page = cand_page
            else:
                # Guard against bare year-range wrap lines like "2025 -   2030"
                m_sp = _SPACED_PAGE_SPLIT_RE.match(joined)
                if m_sp and not _YEAR_RANGE_RE.search(joined):
                    cand_title = m_sp.group(1).strip()
                    cand_page = m_sp.group(2).strip()
                    if cand_title:
                        joined = cand_title
                        trailing_page = cand_page

        cleaned = clean_title(joined)
        if not cleaned and trailing_page is None:
            continue

        raw_lines.append(
            {
                "page": page_num,
                "x0": round(row[0]["x0"], 2),
                "y0": round(row[0]["y0"], 2),
                "text": cleaned,
                "trailing_page": trailing_page,
                "font_size": row[0]["font_size"],
                "is_bold": row[0]["is_bold"],
            }
        )

    # Stitch wrapped multi-line titles (line without trailing_page followed closely by line WITH trailing_page)
    stitched: list[dict[str, Any]] = []
    pending_buf: list[dict[str, Any]] = []

    for ln in raw_lines:
        if ln["trailing_page"] is None:
            # Avoid accumulating excessively distant unrelated lines
            if pending_buf and (ln["y0"] - pending_buf[-1]["y0"]) > 28.0:
                stitched.extend(pending_buf)
                pending_buf = []
            pending_buf.append(ln)
        else:
            if pending_buf and (ln["y0"] - pending_buf[-1]["y0"]) <= 28.0:
                combined_text = " ".join([p["text"] for p in pending_buf] + ([ln["text"]] if ln["text"] else []))
                first = pending_buf[0]
                stitched.append(
                    {
                        "page": page_num,
                        "x0": first["x0"],
                        "y0": first["y0"],
                        "text": clean_title(combined_text),
                        "trailing_page": ln["trailing_page"],
                        "font_size": first["font_size"],
                        "is_bold": first["is_bold"],
                    }
                )
                pending_buf = []
            else:
                if pending_buf:
                    stitched.extend(pending_buf)
                    pending_buf = []
                stitched.append(ln)

    if pending_buf:
        stitched.extend(pending_buf)

    return stitched


def _trailing_pages_look_monotonic(lines: list[dict[str, Any]]) -> bool:
    """Check whether numeric trailing page numbers look mostly monotonically increasing."""
    nums: list[int] = []
    for ln in lines:
        tp = ln.get("trailing_page")
        if tp and tp.isdigit():
            nums.append(int(tp))
    if len(nums) < 2:
        return True
    non_dec = sum(1 for a, b in zip(nums, nums[1:]) if b >= a)
    return (non_dec / (len(nums) - 1)) >= 0.75


def extract_tier2_printed_toc(doc: pymupdf.Document) -> dict[str, Any]:
    """Tier 2: Scan front & back windows for printed ToC while excluding Index/References."""
    page_count = doc.page_count
    front, back = _front_and_back_windows(page_count)
    scan_pages = sorted(set(front + back))
    midpoint = page_count / 2.0

    candidate_pages: list[int] = []
    excluded_index_pages: list[int] = []
    all_lines: list[dict[str, Any]] = []

    in_toc_continuation = False
    last_toc_page = -1

    for pnum in scan_pages:
        if last_toc_page != -1 and pnum > last_toc_page + 1:
            in_toc_continuation = False

        page = doc[pnum - 1]
        frags = _extract_decoded_fragments(page)
        if not frags:
            in_toc_continuation = False
            continue

        if _is_index_page(frags):
            excluded_index_pages.append(pnum)
            in_toc_continuation = False
            continue

        top_frags = sorted(frags, key=lambda f: f["y0"])[:6]
        has_toc_header = any(_TOC_HEADER_RE.match(f["text"]) for f in top_frags)

        columns = _split_column_fragments(frags, page.rect.width)
        page_lines: list[dict[str, Any]] = []
        for col in columns:
            page_lines.extend(_parse_column_toc_lines(col, pnum, page.rect.height))

        lines_with_page = [ln for ln in page_lines if ln.get("trailing_page") is not None]

        is_toc = False
        if has_toc_header and len(lines_with_page) >= 1:
            is_toc = True
        elif in_toc_continuation and len(lines_with_page) >= 1 and _trailing_pages_look_monotonic(lines_with_page):
            is_toc = True
        elif len(lines_with_page) >= 4 and _trailing_pages_look_monotonic(lines_with_page):
            # Headerless ToC heuristic: majority of lines have trailing page numbers
            if len(lines_with_page) / max(1, len(page_lines)) >= 0.55:
                is_toc = True

        if is_toc:
            candidate_pages.append(pnum)
            all_lines.extend(lines_with_page)
            in_toc_continuation = True
            last_toc_page = pnum
        else:
            in_toc_continuation = False

    if not candidate_pages:
        location = "none"
    else:
        has_front = any(p <= midpoint for p in candidate_pages)
        has_back = any(p > midpoint for p in candidate_pages)
        if has_front and has_back:
            location = "both"
        elif has_back:
            location = "back"
        else:
            location = "front"

    return {
        "location": location,
        "candidate_pages": candidate_pages,
        "excluded_index_pages": excluded_index_pages,
        "lines": all_lines,
    }


def render_pages(
    doc: pymupdf.Document,
    pages_spec: str,
    out_dir: Path | str,
    *,
    mode: str = "single",
    dpi: int | None = None,
) -> dict[str, Any]:
    """Render target PDF pages as 2x2 grid contact sheets (96 DPI) or single PNGs (>=180 DPI)."""
    target_pages = parse_page_spec(pages_spec, doc.page_count)
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    resolved_dpi = dpi if dpi is not None else (96 if mode == "grid" else 180)
    files_out: list[dict[str, Any]] = []

    if mode == "single":
        for pnum in target_pages:
            page = doc[pnum - 1]
            pix = page.get_pixmap(dpi=resolved_dpi)
            img_file = out_path / f"page_{pnum:04d}.png"
            pix.save(str(img_file))
            files_out.append(
                {
                    "path": str(img_file),
                    "pages": [pnum],
                    "dpi": resolved_dpi,
                    "width": pix.width,
                    "height": pix.height,
                }
            )
    else:
        # 2x2 grid contact sheet using PyMuPDF vector composition (0 Pillow dependency)
        for grid_idx in range(0, len(target_pages), 4):
            batch = target_pages[grid_idx : grid_idx + 4]
            ref_rect = doc[batch[0] - 1].rect
            cell_w = ref_rect.width
            cell_h = ref_rect.height
            sheet_doc = pymupdf.open()
            sheet_page = sheet_doc.new_page(width=cell_w * 2, height=cell_h * 2)
            slots = [
                pymupdf.Rect(0, 0, cell_w, cell_h),
                pymupdf.Rect(cell_w, 0, cell_w * 2, cell_h),
                pymupdf.Rect(0, cell_h, cell_w, cell_h * 2),
                pymupdf.Rect(cell_w, cell_h, cell_w * 2, cell_h * 2),
            ]
            for slot_rect, pnum in zip(slots, batch):
                sheet_page.show_pdf_page(slot_rect, doc, pnum - 1)
            pix = sheet_page.get_pixmap(dpi=resolved_dpi)
            sheet_doc.close()
            img_file = out_path / f"grid_{(grid_idx // 4) + 1:03d}_p{batch[0]:04d}-{batch[-1]:04d}.png"
            pix.save(str(img_file))
            files_out.append(
                {
                    "path": str(img_file),
                    "pages": batch,
                    "dpi": resolved_dpi,
                    "width": pix.width,
                    "height": pix.height,
                }
            )

    return {
        "status": "OK",
        "mode": mode,
        "dpi": resolved_dpi,
        "files": files_out,
    }


# Caption lines that MUST be excluded from Tier 3 body headings (FR-006)
_CAPTION_RE = re.compile(
    r"^\s*(?:h[iì]nh|b[aả]ng|s[oơ]\s+[đd][oồ]|bi[eể]u\s+[đd][oồ]|[aả]nh|"
    r"figure|fig\.?|table|chart|box)\s*(?:\d|[ivxlcdm]+[:.\-\s])",
    re.IGNORECASE,
)
_STANDALONE_PAGE_NUM_RE = re.compile(
    r"^\s*(?:trang|page|tr\.?|p\.?)?\s*(?:\d{1,5}|[ivxlcdm]{1,7})\s*$",
    re.IGNORECASE,
)

# Heading pattern families for Tier 3 & cross-chunk global hierarchy reconciliation
_PATTERN_FAMILIES: list[tuple[str, re.Pattern[str]]] = [
    ("phan", re.compile(r"^\s*(?:ph[aầ]n\s+(?:th[uứ]\s+\S+|[ivxlcdm]+|\d+)|part\s+(?:[ivxlcdm]+|\d+))\b", re.IGNORECASE)),
    ("chuong", re.compile(r"^\s*(?:ch[uư][oơ]ng|chapter|h[oồ]\s+s[oơ])\s*(?:[ivxlcdm]+|\d+)\b", re.IGNORECASE)),
    ("phu_luc", re.compile(r"^\s*(?:ph[uụ]\s+l[uụ]c|appendix)\b", re.IGNORECASE)),
    ("front_back", re.compile(r"^\s*(?:l[oờ]i\s+n[oó]i\s+[đd][aầ]u|m[oở]\s+[đd][aầ]u|k[eế]t\s+lu[aậ]n|t[aà]i\s+li[eệ]u\s+tham\s+kh[aả]o|preface|introduction|conclusion|references|bibliography)\b", re.IGNORECASE)),
    ("muc", re.compile(r"^\s*(?:m[uụ]c|section|b[aà]i|ch[uủ]\s+[đd][eề]|unit|module)\s*(?:[ivxlcdm]+|\d+)\b", re.IGNORECASE)),
    ("tieu_muc", re.compile(r"^\s*(?:ti[eể]u\s+m[uụ]c|subsection)\s*(?:[ivxlcdm]+|\d+)\b", re.IGNORECASE)),
    ("dieu", re.compile(r"^\s*(?:[đd]i[eề]u|article)\s+\d+\b", re.IGNORECASE)),
    ("num_4", re.compile(r"^\s*\d+\.\d+\.\d+\.\d+\b")),
    ("num_3", re.compile(r"^\s*\d+\.\d+\.\d+\b")),
    ("num_2", re.compile(r"^\s*\d+\.\d+\b")),
    ("num_1", re.compile(r"^\s*(?:\d+\.|[IVXLCDM]+\.)\s+\S")),
]


def classify_heading_pattern(text: str) -> str | None:
    """Return canonical heading pattern family hint or None."""
    for name, rx in _PATTERN_FAMILIES:
        if rx.match(text):
            return name
    return None


def build_chunk_plan(
    page_count: int,
    *,
    chunk_size: int = 60,
    chunk_overlap: int = 3,
) -> list[dict[str, int]]:
    """Build recognition-only overlapping page window plan (default 60p + 3p overlap)."""
    c_size = max(10, int(chunk_size))
    c_overlap = max(0, min(c_size // 4, int(chunk_overlap)))
    plan: list[dict[str, int]] = []
    start = 1
    idx = 0
    while start <= page_count:
        end = min(page_count, start + c_size - 1)
        overlap_start = 0 if idx == 0 else start
        plan.append(
            {
                "chunk_index": idx,
                "start_page": start,
                "end_page": end,
                "overlap_start": overlap_start,
            }
        )
        if end >= page_count:
            break
        start = max(start + 1, end - c_overlap + 1)
        idx += 1
    return plan


def build_boundary_chunk_plan(
    page_count: int,
    reset_pages: list[int],
    *,
    chunk_size: int = 60,
    chunk_overlap: int = 3,
) -> list[dict[str, int]]:
    """Build boundary-aware overlapping chunk plan splitting around printed-page resets.

    Each reset page begins a new sub-document core span while retaining `chunk_overlap`
    leading overlap pages from the preceding span so chunk probes preserve reset detection
    and local typography calibration across sub-document boundaries.
    """
    boundaries = sorted({int(r) for r in reset_pages if 2 <= int(r) <= page_count})
    if not boundaries:
        return build_chunk_plan(page_count, chunk_size=chunk_size, chunk_overlap=chunk_overlap)

    c_size = max(10, int(chunk_size))
    c_overlap = max(0, min(c_size // 4, int(chunk_overlap)))

    spans: list[tuple[int, int]] = []
    cur = 1
    for r in boundaries:
        if r > cur:
            spans.append((cur, r - 1))
        cur = r
    if cur <= page_count:
        spans.append((cur, page_count))

    plan: list[dict[str, int]] = []
    idx = 0
    for span_idx, (span_lo, span_hi) in enumerate(spans):
        win_start = span_lo if span_idx == 0 else max(1, span_lo - c_overlap)
        while win_start <= span_hi:
            win_end = min(span_hi, win_start + c_size - 1)
            if plan and win_end <= plan[-1]["end_page"]:
                break
            overlap_start = 0 if idx == 0 else win_start
            plan.append(
                {
                    "chunk_index": idx,
                    "start_page": win_start,
                    "end_page": win_end,
                    "overlap_start": overlap_start,
                }
            )
            idx += 1
            if win_end >= span_hi:
                break
            win_start = max(win_start + 1, win_end - c_overlap + 1)

    return plan


def _chrome_key(text: str) -> str:
    """Normalize top/bottom margin text for sliding-window running header/footer detection."""
    folded = strip_vietnamese_diacritics(text)
    normalized = re.sub(r"\d+", "#", folded)
    normalized = re.sub(r"[^a-z#\s]+", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def _detect_sliding_window_chrome(
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]],
) -> tuple[set[tuple[int, int]], set[str]]:
    """Identify running headers/footers in top/bottom 12% Y-band via 10-14p sliding window.

    Returns (set of (page_num, frag_index) to strip, set of stripped chrome key patterns).
    """
    occurrences: dict[tuple[str, str], list[tuple[int, int]]] = {}
    to_strip: set[tuple[int, int]] = set()
    stripped_patterns: set[str] = set()

    for pnum, (page_h, frags) in page_frags.items():
        top_cut = page_h * 0.12
        bot_cut = page_h * 0.88
        for f_idx, frag in enumerate(frags):
            in_top = frag["y0"] <= top_cut
            in_bot = frag["y1"] >= bot_cut
            if not (in_top or in_bot):
                continue
            txt = frag["text"].strip()
            if _STANDALONE_PAGE_NUM_RE.match(txt):
                to_strip.add((pnum, f_idx))
                stripped_patterns.add("#")
                continue
            band = "top" if in_top else "bottom"
            key = _chrome_key(txt)
            if not key:
                continue
            occurrences.setdefault((band, key), []).append((pnum, f_idx))

    for (_band, key), occ_list in occurrences.items():
        if len(occ_list) < 3:
            continue
        occ_list.sort(key=lambda pair: pair[0])
        pages_only = [p for p, _ in occ_list]
        for pos, (pnum, f_idx) in enumerate(occ_list):
            # 10-page sliding window (>= 3 occurrences within 10 consecutive pages)
            in_10 = sum(1 for p in pages_only if abs(p - pnum) <= 9)
            # 14-page alternating parity window (recto/verso running headers)
            in_14_parity = sum(1 for p in pages_only if abs(p - pnum) <= 13 and (p % 2 == pnum % 2))
            if in_10 >= 3 or in_14_parity >= 3:
                to_strip.add((pnum, f_idx))
                stripped_patterns.add(key)

    return to_strip, stripped_patterns


def _detect_printed_page_resets(
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]],
) -> list[int]:
    """Detect physical pages where standalone printed page numbers reset back to 1 (concatenated docs)."""
    printed_by_page: list[tuple[int, int]] = []
    for pnum in sorted(page_frags.keys()):
        page_h, frags = page_frags[pnum]
        top_cut = page_h * 0.12
        bot_cut = page_h * 0.88
        margin_nums: list[int] = []
        for frag in frags:
            if frag["y0"] <= top_cut or frag["y1"] >= bot_cut:
                m = re.fullmatch(r"\s*(?:trang|page)?\s*(\d{1,4})\s*", frag["text"].strip(), re.IGNORECASE)
                if m:
                    margin_nums.append(int(m.group(1)))
        if margin_nums:
            # Prefer bottom-most / last standalone margin number
            printed_by_page.append((pnum, margin_nums[-1]))

    resets: list[int] = []
    prev_printed: int | None = None
    for pnum, pr in printed_by_page:
        if prev_printed is not None and prev_printed >= 5 and pr in (1, 2) and pr < prev_printed - 3:
            resets.append(pnum)
        prev_printed = pr
    return resets


def extract_tier3_body_headings(
    doc: pymupdf.Document,
    *,
    start_page: int = 1,
    end_page: int | None = None,
    max_candidates: int = 400,
    exclude_pages: set[int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Tier 3: Extract modal-font body headings with 10-14p sliding-window chrome stripping.

    Returns (Tier3HeadingAudit dict, RecognitionChunk-compatible dict).
    """
    lo = max(1, start_page)
    hi = min(doc.page_count, end_page if end_page is not None else doc.page_count)
    excluded = exclude_pages or set()

    page_frags: dict[int, tuple[float, list[dict[str, Any]]]] = {}
    for pnum in range(lo, hi + 1):
        if pnum in excluded:
            continue
        page = doc[pnum - 1]
        page_frags[pnum] = (float(page.rect.height), _extract_decoded_fragments(page))

    chrome_positions, stripped_patterns = _detect_sliding_window_chrome(page_frags)
    detected_resets = _detect_printed_page_resets(page_frags)

    # Compute global modal body font size weighted by character count on non-chrome horizontal lines
    size_weights: Counter[float] = Counter()
    for pnum, (_h, frags) in page_frags.items():
        for f_idx, frag in enumerate(frags):
            if (pnum, f_idx) in chrome_positions:
                continue
            if abs(frag["dir"][1]) > 0.05:
                continue
            txt = frag["text"].strip()
            if len(txt) < 3:
                continue
            bucket_sz = round(frag["font_size"] * 2.0) / 2.0
            size_weights[bucket_sz] += len(txt)

    modal_body_size = size_weights.most_common(1)[0][0] if size_weights else 11.0

    # Calibrate modal_body_size locally per sub-document page span partitioned by detected_resets
    sorted_pages = sorted(page_frags.keys())
    reset_splits = sorted(r for r in detected_resets if lo < r <= hi)
    sub_spans: list[tuple[int, int]] = []
    cur_lo = lo
    for r in reset_splits:
        if r > cur_lo:
            sub_spans.append((cur_lo, r - 1))
        cur_lo = r
    if cur_lo <= hi:
        sub_spans.append((cur_lo, hi))

    page_modal_size: dict[int, float] = {}
    for span_lo, span_hi in sub_spans:
        span_weights: Counter[float] = Counter()
        for pnum in sorted_pages:
            if span_lo <= pnum <= span_hi:
                _h, frags = page_frags[pnum]
                for f_idx, frag in enumerate(frags):
                    if (pnum, f_idx) in chrome_positions:
                        continue
                    if abs(frag["dir"][1]) > 0.05:
                        continue
                    txt = frag["text"].strip()
                    if len(txt) < 3:
                        continue
                    bucket_sz = round(frag["font_size"] * 2.0) / 2.0
                    span_weights[bucket_sz] += len(txt)
        if span_weights and sum(span_weights.values()) >= 80:
            span_modal = span_weights.most_common(1)[0][0]
        else:
            span_modal = modal_body_size
        for pnum in sorted_pages:
            if span_lo <= pnum <= span_hi:
                page_modal_size[pnum] = span_modal

    raw_candidates: list[dict[str, Any]] = []
    for pnum in sorted_pages:
        _h, frags = page_frags[pnum]
        local_modal = page_modal_size.get(pnum, modal_body_size)
        # Sort top-to-bottom within page
        indexed = sorted(enumerate(frags), key=lambda pair: (round(pair[1]["y0"], 1), round(pair[1]["x0"], 1)))
        for f_idx, frag in indexed:
            if (pnum, f_idx) in chrome_positions:
                continue
            # Filter rotated watermarks
            if abs(frag["dir"][1]) > 0.05:
                continue
            text = clean_title(frag["text"])
            if not text or len(text) < 2 or len(text) > 180:
                continue
            if _STANDALONE_PAGE_NUM_RE.match(text):
                continue
            # Filter figure/table captions
            if _CAPTION_RE.match(text):
                continue

            fsize = float(frag["font_size"])
            is_bold = bool(frag["is_bold"])
            pattern = classify_heading_pattern(text)
            size_ratio = round(fsize / local_modal, 3) if local_modal > 0 else 1.0
            delta = fsize - local_modal

            is_sentence_prose = (
                text.endswith((".", "!", "?"))
                or len(text) > 75
                or len(text.split()) > 10
            )
            if is_bold or pattern is not None:
                is_larger = delta >= 1.0
            elif delta >= 2.0 or size_ratio >= 1.18:
                is_larger = not (text.endswith(".") and len(text.split()) > 12)
            elif delta >= 1.0:
                # Guard unbolded prose sentences at small +1.0..+1.9pt deltas when pattern is None
                is_larger = (not is_sentence_prose) and text.isupper() and len(text) <= 60
            else:
                is_larger = False

            is_bold_heading = (
                is_bold
                and fsize >= local_modal - 0.1
                and len(text) <= 120
                and (pattern is not None or fsize >= local_modal + 0.4)
            )
            if not (is_larger or is_bold_heading):
                continue

            # Reject trailing comma/semicolon prose fragments
            if text.endswith((",", ";")):
                continue

            raw_candidates.append(
                {
                    "page": pnum,
                    "y0": round(frag["y0"], 2),
                    "text": text,
                    "font_size": round(fsize, 1),
                    "is_bold": is_bold,
                    "size_ratio": size_ratio,
                    "pattern_hint": pattern,
                }
            )

    # Cluster styles by (font_size, is_bold) descending by prominence
    cluster_counts: Counter[tuple[float, bool]] = Counter(
        (c["font_size"], c["is_bold"]) for c in raw_candidates
    )
    sorted_keys = sorted(cluster_counts.keys(), key=lambda k: (-k[0], -int(k[1])))
    key_to_cid = {k: f"C{idx + 1}" for idx, k in enumerate(sorted_keys)}

    style_clusters = [
        {
            "cluster_id": key_to_cid[k],
            "font_size": k[0],
            "is_bold": k[1],
            "count": cluster_counts[k],
        }
        for k in sorted_keys
    ]

    for c in raw_candidates:
        c["cluster_id"] = key_to_cid[(c["font_size"], c["is_bold"])]

    # Style-tier stratified candidate budget with explicit truncation flags
    truncated = False
    omitted_candidates = 0
    omitted_by_cluster: dict[str, int] = {}
    kept_candidates = raw_candidates

    if max_candidates > 0 and len(raw_candidates) > max_candidates:
        truncated = True
        remaining_budget = max_candidates
        selected_indices: set[int] = set()
        for cl in style_clusters:
            cid = cl["cluster_id"]
            cl_indices = [i for i, c in enumerate(raw_candidates) if c["cluster_id"] == cid]
            if remaining_budget <= 0:
                omitted_by_cluster[cid] = len(cl_indices)
                continue
            if len(cl_indices) <= remaining_budget:
                selected_indices.update(cl_indices)
                remaining_budget -= len(cl_indices)
            else:
                # Evenly sample across the document so late chapters aren't dropped
                step = len(cl_indices) / remaining_budget
                picked = [cl_indices[min(len(cl_indices) - 1, int(i * step))] for i in range(remaining_budget)]
                selected_indices.update(picked)
                omitted_by_cluster[cid] = len(cl_indices) - len(set(picked))
                remaining_budget = 0

        kept_candidates = [raw_candidates[i] for i in sorted(selected_indices)]
        omitted_candidates = len(raw_candidates) - len(kept_candidates)

    t3_audit = {
        "page_range": [lo, hi],
        "modal_body_size": modal_body_size,
        "stripped_chrome_count": len(chrome_positions),
        "truncated": truncated,
        "omitted_candidates": omitted_candidates,
        "omitted_by_cluster": omitted_by_cluster,
        "style_clusters": style_clusters,
        "candidates": [
            {
                "page": c["page"],
                "y0": c["y0"],
                "text": c["text"],
                "cluster_id": c["cluster_id"],
                "pattern_hint": c["pattern_hint"],
            }
            for c in kept_candidates
        ],
    }

    recognition_chunk = {
        "chunk_index": 0,
        "start_page": lo,
        "end_page": hi,
        "overlap_start": 0 if lo == 1 else lo,
        "source_mode": "digital_headings",
        "local_modal_font_size": modal_body_size,
        "stripped_header_patterns": sorted(stripped_patterns),
        "detected_page_resets": detected_resets,
        "candidates": [
            {
                "page": c["page"],
                "y0": c["y0"],
                "title": c["text"],
                "size_ratio": c["size_ratio"],
                "is_bold": c["is_bold"],
                "pattern_family": c["pattern_hint"],
                "confidence": 0.9 if c["pattern_hint"] else 0.75,
            }
            for c in kept_candidates
        ],
    }

    return t3_audit, recognition_chunk


def build_probe_manifest(
    doc: pymupdf.Document,
    *,
    source_pdf: Path,
    source_sha256: str,
    encryption_audit: dict[str, Any],
    pages_spec: str | None = None,
    chunk_size: int = 60,
    chunk_overlap: int = 3,
    max_candidates: int = 400,
) -> dict[str, Any]:
    """Build full PdfProbeManifest per data-model.md."""
    page_count = doc.page_count
    file_size_mb = round(source_pdf.stat().st_size / (1024 * 1024), 4)
    page_mode = get_page_mode(doc)
    signature_audit = audit_signatures(doc)
    existing_toc = audit_existing_toc(doc)
    text_health = assess_text_layer_health(doc)
    page_labels = get_page_labels_safe(doc)

    classification = text_health["classification"]
    toc_links_tier1: dict[str, Any] = {
        "toc_pages": [],
        "valid": False,
        "rejection_reason": None,
        "entries": [],
    }
    printed_toc_tier2: dict[str, Any] = {
        "location": "none",
        "candidate_pages": [],
        "excluded_index_pages": [],
        "lines": [],
    }
    body_headings_tier3: dict[str, Any] | None = None
    recognition_chunk: dict[str, Any] | None = None
    chunk_plan: list[dict[str, int]] | None = None

    # Local chunk probe (--pages start-end)
    if pages_spec is not None:
        target_pages = parse_page_spec(pages_spec, page_count)
        lo = target_pages[0]
        hi = target_pages[-1]
        if classification in ("digital_clean", "digital_legacy_vn"):
            body_headings_tier3, recognition_chunk = extract_tier3_body_headings(
                doc,
                start_page=lo,
                end_page=hi,
                max_candidates=max_candidates,
            )
            recommended_tier = "body_headings" if body_headings_tier3["candidates"] else "unstructured"
        else:
            recommended_tier = "scanned_short" if page_count <= 30 else "scanned_heavy_opt_in_ocr"

        manifest: dict[str, Any] = {
            "schema_version": "1.0",
            "source_pdf": str(source_pdf.resolve()),
            "source_sha256": source_sha256,
            "page_count": page_count,
            "file_size_mb": file_size_mb,
            "page_mode": page_mode,
            "signature_audit": signature_audit,
            "encryption_audit": encryption_audit,
            "existing_toc": existing_toc,
            "text_health": text_health,
            "page_labels": page_labels,
            "toc_links_tier1": toc_links_tier1,
            "printed_toc_tier2": printed_toc_tier2,
            "body_headings_tier3": body_headings_tier3,
            "chunk_plan": None,
            "recommended_tier": recommended_tier,
            "visual_toc_check_required": False,
            "next_action": "follow_recommended_tier",
            "one_shot_eligible": False,
            "recognition_chunk": recognition_chunk,
        }
        return manifest

    if classification in ("digital_clean", "digital_legacy_vn"):
        toc_links_tier1 = extract_tier1_links(doc)
        printed_toc_tier2 = extract_tier2_printed_toc(doc)

        has_verified_toc = toc_links_tier1["valid"] or (
            printed_toc_tier2["location"] != "none" and len(printed_toc_tier2["lines"]) >= 2
        )
        if not has_verified_toc:
            if page_count > 80:
                chunk_plan = build_chunk_plan(
                    page_count,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                )
                # Probe first chunk window as preview baseline so manifest stays lightweight
                first_end = chunk_plan[0]["end_page"]
                body_headings_tier3, recognition_chunk = extract_tier3_body_headings(
                    doc,
                    start_page=1,
                    end_page=first_end,
                    max_candidates=max_candidates,
                    exclude_pages=set(printed_toc_tier2["excluded_index_pages"]),
                )
            else:
                body_headings_tier3, recognition_chunk = extract_tier3_body_headings(
                    doc,
                    start_page=1,
                    end_page=page_count,
                    max_candidates=max_candidates,
                    exclude_pages=set(printed_toc_tier2["excluded_index_pages"]),
                )
                detected_resets = (recognition_chunk or {}).get("detected_page_resets") or []
                if detected_resets and body_headings_tier3["candidates"]:
                    chunk_plan = build_boundary_chunk_plan(
                        page_count,
                        detected_resets,
                        chunk_size=chunk_size,
                        chunk_overlap=chunk_overlap,
                    )

    # Determine recommended_tier across all 4 tiers
    if toc_links_tier1["valid"]:
        recommended_tier = "link_goto"
    elif printed_toc_tier2["location"] != "none" and len(printed_toc_tier2["lines"]) >= 2:
        recommended_tier = "printed_toc"
    elif classification in ("scanned_image_only", "hybrid_fake_ocr"):
        if page_count <= 30:
            recommended_tier = "scanned_short"
        else:
            recommended_tier = "scanned_heavy_opt_in_ocr"
            chunk_plan = build_chunk_plan(
                page_count,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
    elif body_headings_tier3 and (
        len(body_headings_tier3["candidates"]) >= 1
        or (page_count > 80 and chunk_plan is not None)
    ):
        recommended_tier = "body_headings"
    else:
        recommended_tier = "unstructured"

    # Explicit backward-compatible visual-ToC pre-check routing hint (QA-004 / FR-002)
    visual_toc_check_required = bool(
        classification in ("scanned_image_only", "hybrid_fake_ocr")
    )
    next_action = (
        "render_grid_check_visual_toc_before_ocr"
        if visual_toc_check_required
        else "follow_recommended_tier"
    )

    # Strict 1-shot eligibility at probe time (NEVER true for body_headings/chunked/scanned)
    one_shot_eligible = bool(
        recommended_tier in ("link_goto", "printed_toc")
        and chunk_plan is None
        and not signature_audit["has_signature"]
        and encryption_audit.get("can_modify", False)
        and existing_toc["status"] in ("empty", "broken")
    )

    return {
        "schema_version": "1.0",
        "source_pdf": str(source_pdf.resolve()),
        "source_sha256": source_sha256,
        "page_count": page_count,
        "file_size_mb": file_size_mb,
        "page_mode": page_mode,
        "signature_audit": signature_audit,
        "encryption_audit": encryption_audit,
        "existing_toc": existing_toc,
        "text_health": text_health,
        "page_labels": page_labels,
        "toc_links_tier1": toc_links_tier1,
        "printed_toc_tier2": printed_toc_tier2,
        "body_headings_tier3": body_headings_tier3,
        "chunk_plan": chunk_plan,
        "recommended_tier": recommended_tier,
        "visual_toc_check_required": visual_toc_check_required,
        "next_action": next_action,
        "one_shot_eligible": one_shot_eligible,
    }
