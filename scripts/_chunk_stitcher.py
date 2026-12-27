"""Distributed multi-anchor page offset calibration and recognition-only chunk stitching.

Implements AnchorCalibrationMap, RecognitionChunk, and ChunkStitchResult per
specs/001-auto-pdf-bookmark/data-model.md.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import pymupdf

from _pdf_probe import classify_heading_pattern, parse_roman
from _toc_sanitizer import sanitize_entries
from _vn_encoding import (
    clean_title,
    extract_page_decoded_text,
    strip_vietnamese_diacritics,
)

_TOC_HEADER_RE = re.compile(
    r"^\s*(?:m[uụ]c\s+l[uụ]c|table\s+of\s+contents|contents|ch[iỉ]\s+m[uụ]c|index)\b",
    re.IGNORECASE,
)
_DOT_LEADER_RE = re.compile(r"(?:\.{3,}|\u2026+)")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _normalize_match_tokens(text: str) -> list[str]:
    folded = strip_vietnamese_diacritics(clean_title(text))
    return _TOKEN_RE.findall(folded)


def _line_similarity(query: str, candidate_line: str) -> float:
    """Diacritic-tolerant token similarity between an anchor title and a page line."""
    if _DOT_LEADER_RE.search(candidate_line):
        # Penalize ToC dot-leader lines so body headings always win
        return 0.0

    q_fold = strip_vietnamese_diacritics(clean_title(query))
    c_fold = strip_vietnamese_diacritics(clean_title(candidate_line))
    if not q_fold or not c_fold:
        return 0.0

    if q_fold in c_fold or c_fold in q_fold:
        shorter = min(len(q_fold), len(c_fold))
        longer = max(len(q_fold), len(c_fold))
        if shorter >= 4 and shorter / longer >= 0.55:
            return 1.0

    q_toks = _normalize_match_tokens(query)
    c_toks = _normalize_match_tokens(candidate_line)
    if not q_toks or not c_toks:
        return 0.0

    q_set = set(q_toks)
    c_set = set(c_toks)
    overlap = len(q_set & c_set)
    recall = overlap / len(q_set)
    precision = overlap / len(c_set)
    if recall == 0:
        return 0.0
    return round(0.70 * recall + 0.30 * precision, 4)


def _identify_toc_like_pages(page_texts: dict[int, list[str]]) -> set[int]:
    """Identify pages that are likely ToC or Index pages to avoid false self-matching."""
    toc_pages: set[int] = set()
    for pnum, lines in page_texts.items():
        if any(_TOC_HEADER_RE.match(ln) for ln in lines[:4]):
            toc_pages.add(pnum)
            continue
        leader_count = sum(1 for ln in lines if _DOT_LEADER_RE.search(ln))
        if len(lines) >= 4 and leader_count >= 3:
            toc_pages.add(pnum)
    return toc_pages


def _best_page_match(
    title: str,
    page_texts: dict[int, list[str]],
    toc_pages: set[int],
    candidate_pages: Sequence[int],
    *,
    preferred_page: int | None = None,
) -> tuple[int | None, float]:
    """Find the best matching body page for a given heading title."""
    best_page: int | None = None
    best_score = 0.0
    best_dist = 10**9

    for pnum in candidate_pages:
        if pnum in toc_pages:
            continue
        lines = page_texts.get(pnum, [])
        if not lines:
            continue
        page_best = 0.0
        for idx, ln in enumerate(lines[:25]):
            score = _line_similarity(title, ln)
            # Slight tie-break boost for headings near the top of the page
            if idx < 5 and score >= 0.65:
                score = min(1.0, score + 0.03)
            if score > page_best:
                page_best = score
        if page_best < 0.65:
            continue

        dist = abs(pnum - preferred_page) if preferred_page is not None else 0
        if (page_best > best_score + 0.02) or (
            abs(page_best - best_score) <= 0.02 and dist < best_dist
        ):
            best_score = page_best
            best_page = pnum
            best_dist = dist

    return best_page, round(best_score, 4)


def verify_anchors(
    doc: pymupdf.Document,
    anchors: Sequence[dict[str, Any]],
    *,
    source_pdf: Path | str,
    window: int = 25,
) -> dict[str, Any]:
    """Verify multi-anchor printed->physical mappings and solve offset segments."""
    page_count = doc.page_count
    page_texts: dict[int, list[str]] = {}
    for idx in range(page_count):
        txt, _ = extract_page_decoded_text(doc[idx])
        page_texts[idx + 1] = [ln.strip() for ln in txt.splitlines() if ln.strip()]

    toc_pages = _identify_toc_like_pages(page_texts)
    all_pages = list(range(1, page_count + 1))

    prelim: list[dict[str, Any]] = []
    for item in anchors:
        title = clean_title(str(item.get("title", "")))
        printed_raw = str(item.get("printed_page", "")).strip()
        roman_val = parse_roman(printed_raw)
        arabic_val = int(printed_raw) if printed_raw.isdigit() else None

        # Narrow search window around expected value first, then expand globally
        if arabic_val is not None:
            lo = max(1, arabic_val - window)
            hi = min(page_count, arabic_val + window)
            near_pages = list(range(lo, hi + 1))
            matched_page, sim = _best_page_match(
                title, page_texts, toc_pages, near_pages, preferred_page=arabic_val
            )
            if matched_page is None:
                matched_page, sim = _best_page_match(
                    title, page_texts, toc_pages, all_pages, preferred_page=arabic_val
                )
        elif roman_val is not None:
            front_pages = list(range(1, min(page_count, max(30, roman_val + window)) + 1))
            matched_page, sim = _best_page_match(
                title, page_texts, toc_pages, front_pages, preferred_page=roman_val
            )
        else:
            matched_page, sim = _best_page_match(title, page_texts, toc_pages, all_pages)

        prelim.append(
            {
                "title": title,
                "printed_page": printed_raw,
                "roman_val": roman_val,
                "arabic_val": arabic_val,
                "matched_page": matched_page,
                "similarity": sim,
                "matched": matched_page is not None,
            }
        )

    segments: list[dict[str, Any]] = []
    anomalies: list[str] = []

    # 1. Solve Roman front-matter segment
    roman_matched = [r for r in prelim if r["roman_val"] is not None and r["matched"]]
    roman_offset = 0
    if roman_matched:
        offsets = [r["matched_page"] - r["roman_val"] for r in roman_matched]
        roman_offset = Counter(offsets).most_common(1)[0][0]
        segments.append(
            {
                "start_printed": roman_matched[0]["printed_page"],
                "end_printed": roman_matched[-1]["printed_page"],
                "mode": "roman",
                "offset": roman_offset,
                "scale": 1.0,
            }
        )

    # 2. Solve Arabic segments (constant, spread_2up, or piecewise_reset)
    arabic_matched = [r for r in prelim if r["arabic_val"] is not None and r["matched"]]
    if arabic_matched:
        # Check for printed-page reset (concatenated multi-doc)
        has_reset = any(
            b["arabic_val"] < a["arabic_val"]
            for a, b in zip(arabic_matched, arabic_matched[1:])
        )

        # Check 2-up spread slope (~0.5 physical pages per printed page)
        is_2up = False
        spread_offset = 0.0
        if not has_reset and len(arabic_matched) >= 3:
            first_a, last_a = arabic_matched[0], arabic_matched[-1]
            dp = last_a["arabic_val"] - first_a["arabic_val"]
            dm = last_a["matched_page"] - first_a["matched_page"]
            if dp >= 4:
                slope = dm / dp
                if 0.42 <= slope <= 0.58:
                    # Verify every matched anchor fits ceil((printed + shift) / 2) within +-1
                    shifts = [r["matched_page"] - 0.5 * r["arabic_val"] for r in arabic_matched]
                    med_shift = sorted(shifts)[len(shifts) // 2]
                    residuals = [
                        abs(r["matched_page"] - round(med_shift + 0.5 * r["arabic_val"]))
                        for r in arabic_matched
                    ]
                    if max(residuals) <= 1:
                        is_2up = True
                        spread_offset = round(med_shift, 2)

        if is_2up:
            segments.append(
                {
                    "start_printed": arabic_matched[0]["printed_page"],
                    "end_printed": arabic_matched[-1]["printed_page"],
                    "mode": "spread_2up",
                    "offset": spread_offset,
                    "scale": 0.5,
                }
            )
        elif has_reset:
            # Partition into piecewise segments wherever printed page resets
            groups: list[list[dict[str, Any]]] = [[arabic_matched[0]]]
            for item in arabic_matched[1:]:
                if item["arabic_val"] < groups[-1][-1]["arabic_val"]:
                    groups.append([item])
                else:
                    groups[-1].append(item)
            for grp in groups:
                offs = [r["matched_page"] - r["arabic_val"] for r in grp]
                mode_off = Counter(offs).most_common(1)[0][0]
                segments.append(
                    {
                        "start_printed": grp[0]["printed_page"],
                        "end_printed": grp[-1]["printed_page"],
                        "mode": "piecewise_reset",
                        "offset": mode_off,
                        "scale": 1.0,
                    }
                )
            anomalies.append("Phát hiện số trang in đặt lại về đầu (tài liệu ghép nhiều phần).")
        else:
            offs = [r["matched_page"] - r["arabic_val"] for r in arabic_matched]
            unique_offs = sorted(set(offs))
            if max(unique_offs) - min(unique_offs) <= 1:
                mode_off = Counter(offs).most_common(1)[0][0]
                segments.append(
                    {
                        "start_printed": arabic_matched[0]["printed_page"],
                        "end_printed": arabic_matched[-1]["printed_page"],
                        "mode": "constant",
                        "offset": mode_off,
                        "scale": 1.0,
                    }
                )
            else:
                # Offset drifted mid-book (unnumbered plates / missing scan pages) -> piecewise segments
                curr_grp: list[dict[str, Any]] = [arabic_matched[0]]
                curr_off = offs[0]
                for r, off in zip(arabic_matched[1:], offs[1:]):
                    if abs(off - curr_off) > 1:
                        segments.append(
                            {
                                "start_printed": curr_grp[0]["printed_page"],
                                "end_printed": curr_grp[-1]["printed_page"],
                                "mode": "piecewise_reset",
                                "offset": Counter([x["matched_page"] - x["arabic_val"] for x in curr_grp]).most_common(1)[0][0],
                                "scale": 1.0,
                            }
                        )
                        curr_grp = [r]
                        curr_off = off
                    else:
                        curr_grp.append(r)
                segments.append(
                    {
                        "start_printed": curr_grp[0]["printed_page"],
                        "end_printed": curr_grp[-1]["printed_page"],
                        "mode": "piecewise_reset",
                        "offset": Counter([x["matched_page"] - x["arabic_val"] for x in curr_grp]).most_common(1)[0][0],
                        "scale": 1.0,
                    }
                )
                anomalies.append(
                    f"Độ lệch số trang thay đổi giữa tài liệu (các mức lệch quan sát được: {unique_offs})."
                )

    # 3. Compute predicted_page & drift for every anchor
    arabic_segs = [s for s in segments if s["mode"] != "roman"]
    anchor_results: list[dict[str, Any]] = []
    arabic_idx_cursor = 0
    for r in prelim:
        predicted: int | None = None
        if r["roman_val"] is not None:
            predicted = r["roman_val"] + roman_offset
        elif r["arabic_val"] is not None and arabic_segs:
            # Pick segment whose range matches (handles piecewise_reset by matching order/proximity)
            chosen_seg = arabic_segs[min(arabic_idx_cursor, len(arabic_segs) - 1)]
            if len(arabic_segs) > 1 and r["matched"]:
                # Choose segment minimizing prediction error for reset/piecewise docs
                chosen_seg = min(
                    arabic_segs,
                    key=lambda seg: abs(
                        r["matched_page"] - round(seg["offset"] + seg["scale"] * r["arabic_val"])
                    ),
                )
            predicted = int(round(chosen_seg["offset"] + chosen_seg["scale"] * r["arabic_val"]))

        drift: int | None = None
        if r["matched"] and predicted is not None:
            drift = int(r["matched_page"]) - predicted
            if abs(drift) > 1:
                anomalies.append(
                    f"Mốc '{r['title']}' (tr. in {r['printed_page']}) lệch {drift:+d} trang so với dự đoán (dự đoán {predicted}, khớp {r['matched_page']})."
                )
        elif not r["matched"]:
            anomalies.append(
                f"Không tìm thấy mốc '{r['title']}' (tr. in {r['printed_page']}) trong nội dung tài liệu."
            )

        anchor_results.append(
            {
                "title": r["title"],
                "printed_page": r["printed_page"],
                "predicted_page": predicted,
                "matched_page": r["matched_page"],
                "similarity": r["similarity"],
                "matched": r["matched"],
                "drift": drift,
            }
        )

    anchors_checked = len(anchor_results)
    anchors_matched = sum(1 for a in anchor_results if a["matched"])
    verified_rate = round(anchors_matched / anchors_checked, 4) if anchors_checked > 0 else 0.0

    matched_pages = [a["matched_page"] for a in anchor_results if a["matched_page"] is not None]
    if len(matched_pages) >= 2:
        mono_ok = sum(1 for a, b in zip(matched_pages, matched_pages[1:]) if b >= a)
        monotonic_rate = round(mono_ok / (len(matched_pages) - 1), 4)
    elif len(matched_pages) == 1:
        monotonic_rate = 1.0
    else:
        monotonic_rate = 0.0

    return {
        "source_pdf": str(Path(source_pdf).resolve()),
        "anchors_checked": anchors_checked,
        "anchors_matched": anchors_matched,
        "verified_rate": verified_rate,
        "monotonic_rate": monotonic_rate,
        "segments": segments,
        "anchor_results": anchor_results,
        "anomalies": anomalies,
    }


_PATTERN_RANK: dict[str, int] = {
    "phan": 10,
    "chuong": 20,
    "phu_luc": 20,
    "front_back": 20,
    "muc": 30,
    "num_1": 30,
    "tieu_muc": 40,
    "num_2": 40,
    "dieu": 50,
    "num_3": 50,
    "num_4": 60,
}


def _size_ratio_bucket(size_ratio: float, is_bold: bool) -> tuple[int, str]:
    """Quantize relative heading size ratio into cross-chunk invariant buckets."""
    if size_ratio >= 1.45:
        return (1, "SR_MAJOR_BOLD" if is_bold else "SR_MAJOR")
    if size_ratio >= 1.18:
        return (2, "SR_SUB_BOLD" if is_bold else "SR_SUB")
    if size_ratio >= 1.05:
        return (3, "SR_MINOR_BOLD" if is_bold else "SR_MINOR")
    return (4, "SR_BODY_BOLD" if is_bold else "SR_BODY")


def _extract_chunk_object(raw_obj: dict[str, Any], idx: int) -> dict[str, Any]:
    """Accept either a standalone RecognitionChunk dict or a probe --pages manifest."""
    if "recognition_chunk" in raw_obj and isinstance(raw_obj["recognition_chunk"], dict):
        chunk = dict(raw_obj["recognition_chunk"])
    else:
        chunk = dict(raw_obj)
    chunk.setdefault("chunk_index", idx)
    chunk.setdefault("start_page", 1)
    chunk.setdefault("end_page", 1)
    chunk.setdefault("overlap_start", 0)
    chunk.setdefault("source_mode", "digital_headings")
    chunk.setdefault("local_modal_font_size", None)
    chunk.setdefault("stripped_header_patterns", [])
    chunk.setdefault("detected_page_resets", [])
    chunk.setdefault("candidates", [])
    return chunk


def stitch_chunks(
    chunk_payloads: Sequence[dict[str, Any]],
    *,
    source_pdf: Path | str,
    source_sha256: str | None,
    page_count: int,
    max_depth: int | None = None,
    legal_budget: int = 250,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Reconcile global hierarchy across RecognitionChunks, deduplicate overlap zones,
    promote concatenated document boundaries to Level 1, and produce BookmarkOutlineDocument.

    Returns (BookmarkOutlineDocument, ChunkStitchResult summary).
    """
    chunks = [_extract_chunk_object(obj, i) for i, obj in enumerate(chunk_payloads)]
    chunks.sort(key=lambda c: (int(c["start_page"]), int(c["chunk_index"])))

    chunks_processed = [[int(c["start_page"]), int(c["end_page"])] for c in chunks]
    document_boundaries = sorted(
        {
            int(p)
            for c in chunks
            for p in (c.get("detected_page_resets") or [])
            if 1 <= int(p) <= page_count
        }
    )
    boundary_set = set(document_boundaries)
    any_ocr = any(c.get("source_mode") == "ocr_heading_bands" for c in chunks)

    # 1. Deduplicate candidates across chunk boundary overlap zones
    merged_candidates: list[dict[str, Any]] = []
    seen_exact: set[tuple[int, str]] = set()
    overlap_dedup_count = 0

    for c_idx, chunk in enumerate(chunks):
        for cand in chunk.get("candidates", []):
            title = clean_title(str(cand.get("title") or cand.get("text") or ""))
            if not title:
                continue
            page = int(cand.get("page", 0))
            if not (1 <= page <= page_count):
                continue
            y0 = float(cand.get("y0", 0.0))
            norm_key = strip_vietnamese_diacritics(title)

            is_dup = False
            if (page, norm_key) in seen_exact:
                is_dup = True
            else:
                for prev in merged_candidates:
                    if prev["page"] == page and abs(prev["y0"] - y0) <= 18.0:
                        if _line_similarity(title, prev["title"]) >= 0.85:
                            is_dup = True
                            break

            if is_dup:
                if c_idx > 0:
                    overlap_dedup_count += 1
                continue

            seen_exact.add((page, norm_key))
            pattern = cand.get("pattern_family") or classify_heading_pattern(title)
            size_ratio = float(cand.get("size_ratio", 1.2))
            is_bold = bool(cand.get("is_bold", False))
            conf = float(cand.get("confidence", 0.8))

            merged_candidates.append(
                {
                    "page": page,
                    "y0": y0,
                    "title": title,
                    "size_ratio": size_ratio,
                    "is_bold": is_bold,
                    "pattern_family": pattern,
                    "confidence": conf,
                }
            )

    merged_candidates.sort(key=lambda c: (c["page"], c["y0"]))

    # 2. Compute global style/pattern tier mapping across all chunks
    sig_scores: dict[str, tuple[int, int]] = {}
    for c in merged_candidates:
        sr_rank, sr_label = _size_ratio_bucket(c["size_ratio"], c["is_bold"])
        pf = c["pattern_family"]
        if pf and pf in _PATTERN_RANK:
            sig = f"{sr_label}:{pf}"
            rank_tuple = (sr_rank, _PATTERN_RANK[pf])
        else:
            sig = f"{sr_label}:generic"
            rank_tuple = (sr_rank, 25)
        c["_sig"] = sig
        sig_scores[sig] = rank_tuple

    # Assign global levels 1..4 ordered by prominence
    ordered_sigs = sorted(sig_scores.keys(), key=lambda s: sig_scores[s])
    # Group distinct rank_tuples so equivalent tiers share the exact same level
    unique_ranks = sorted(set(sig_scores.values()))
    rank_to_level = {rk: min(4, idx + 1) for idx, rk in enumerate(unique_ranks)}
    global_tier_mapping = {sig: rank_to_level[sig_scores[sig]] for sig in ordered_sigs}

    # 3. Build BookmarkNode entries, promoting document-reset boundary headings to Level 1
    promoted_pages: set[int] = set()
    raw_entries: list[dict[str, Any]] = []
    for c in merged_candidates:
        lvl = global_tier_mapping.get(c["_sig"], 2)
        warning: str | None = None
        if c["page"] in boundary_set and c["page"] not in promoted_pages:
            lvl = 1
            promoted_pages.add(c["page"])
        if c["confidence"] < 0.70:
            warning = "Độ tin cậy nhận diện tiêu đề chưa cao, cần kiểm tra trang."
        raw_entries.append(
            {
                "level": lvl,
                "title": c["title"],
                "page": c["page"],
                "printed_page": None,
                "anchor_verified": False,
                "warning": warning,
            }
        )

    budget_arg = legal_budget if legal_budget and legal_budget > 0 else None
    cleaned_entries, san_stats = sanitize_entries(
        raw_entries,
        page_count=page_count,
        max_depth=max_depth,
        legal_budget=budget_arg,
    )

    outline_doc: dict[str, Any] = {
        "schema_version": "1.0",
        "source_pdf": str(Path(source_pdf).resolve()),
        "source_sha256": source_sha256,
        "extraction_tier": "opt_in_ocr" if any_ocr else "body_headings",
        "chunked": True,
        "chunks_processed": chunks_processed,
        "confidence": "medium" if not any_ocr else "low",
        "legal_budget_capped": bool(san_stats.get("legal_budget_capped", False)),
        "one_shot_eligible": False,
        "entries": cleaned_entries,
    }

    stitch_result: dict[str, Any] = {
        "total_chunks": len(chunks),
        "overlap_dedup_count": overlap_dedup_count,
        "document_boundaries": document_boundaries,
        "global_tier_mapping": global_tier_mapping,
        "entries": cleaned_entries,
    }
    return outline_doc, stitch_result
