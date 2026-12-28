"""Distributed multi-anchor page offset calibration and recognition-only chunk stitching.

Implements AnchorCalibrationMap, RecognitionChunk, and ChunkStitchResult per
specs/001-auto-pdf-bookmark/data-model.md.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import pymupdf

from _pdf_probe import (
    _detect_sliding_window_chrome,
    _extract_decoded_fragments,
    classify_heading_pattern,
    get_page_labels_safe,
    parse_roman,
)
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
_ATTRIBUTION_RE = re.compile(
    r"(?:\([^()]{2,50}(?:19|20)\d{2}[^()]*\)|\s+\([^()]{3,50}\)\s*$)"
)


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


def _identify_toc_like_pages(
    page_texts: dict[int, list[str]],
    anchor_titles: Sequence[str] | None = None,
) -> set[int]:
    """Identify pages that are likely ToC or Index pages (including dense >=3-hit
    leaderless ToC pages) to avoid false self-matching (FR-010).
    """
    toc_pages: set[int] = set()
    clean_anchors = [clean_title(t) for t in (anchor_titles or []) if len(clean_title(t)) >= 4]
    distinct_anchors: list[str] = []
    seen_folds: set[str] = set()
    for a in clean_anchors:
        f = strip_vietnamese_diacritics(a)
        if f and f not in seen_folds:
            seen_folds.add(f)
            distinct_anchors.append(a)

    for pnum, lines in page_texts.items():
        if any(_TOC_HEADER_RE.match(ln) for ln in lines[:4]):
            toc_pages.add(pnum)
            continue
        leader_count = sum(1 for ln in lines if _DOT_LEADER_RE.search(ln))
        if len(lines) >= 4 and leader_count >= 3:
            toc_pages.add(pnum)
            continue
        if len(distinct_anchors) >= 3 and len(lines) >= 3:
            top_lines = lines[:40]
            matched_anchors = 0
            for atitle in distinct_anchors:
                if any(_line_similarity(atitle, ln) >= 0.80 for ln in top_lines):
                    matched_anchors += 1
                    if matched_anchors >= 3:
                        toc_pages.add(pnum)
                        break
    return toc_pages


def _weighted_mode_offset(items: Sequence[dict[str, Any]], val_key: str) -> int:
    """Similarity-weighted offset voting across matched anchors (FR-009)."""
    weights: dict[int, float] = {}
    counts: dict[int, int] = {}
    for item in items:
        off = int(item["matched_page"]) - int(item[val_key])
        weights[off] = weights.get(off, 0.0) + max(0.05, float(item.get("similarity", 1.0)))
        counts[off] = counts.get(off, 0) + 1
    return max(weights.keys(), key=lambda off: (round(weights[off], 6), counts[off], -abs(off)))


def _best_page_match(
    title: str,
    page_texts: dict[int, list[str]],
    toc_pages: set[int],
    candidate_pages: Sequence[int],
    *,
    preferred_page: int | None = None,
    printed_raw: str = "",
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]] | None = None,
    chrome_positions: set[tuple[int, int]] | None = None,
    modal_body_size: float = 11.0,
    page_labels_map: dict[int, str] | None = None,
) -> tuple[int | None, float, bool]:
    """Find the best matching body page using multi-signal scoring (2-3 line wraps,
    displayHeading boost, auxiliary /PageLabels corroboration, attribution/table/chrome penalties).
    """
    best_page: int | None = None
    best_rank = 0.0
    best_sim = 0.0
    best_label_corr = False
    best_dist = 10**9

    query_has_parens = clean_title(title).endswith(")")
    chrome_set = chrome_positions or set()
    labels_map = page_labels_map or {}
    printed_norm = printed_raw.strip().lower()

    for pnum in candidate_pages:
        if pnum in toc_pages:
            continue

        p_label_corr = bool(printed_norm and labels_map.get(pnum, "").strip().lower() == printed_norm)
        page_best_rank = 0.0
        page_best_sim = 0.0

        if page_frags is not None and pnum in page_frags:
            _h, frags = page_frags[pnum]
            if not frags:
                continue
            indexed = sorted(enumerate(frags), key=lambda pair: (round(pair[1]["y0"], 1), round(pair[1]["x0"], 1)))
            top_indexed = indexed[:30]
            # Precompute horizontal table-row peer counts on this page
            peer_counts: dict[int, int] = {}
            for fi, fr in top_indexed:
                peer_counts[fi] = sum(
                    1
                    for oi, ofr in indexed
                    if oi != fi
                    and abs(ofr["y0"] - fr["y0"]) <= 3.0
                    and max(fr["x0"] - ofr["x1"], ofr["x0"] - fr["x1"]) >= 18.0
                )

            # Build single-line + 2-line + 3-line wrapped candidates
            cands: list[tuple[str, int, float, bool, bool, int]] = []
            n_top = len(top_indexed)
            for pos in range(n_top):
                fi, fr = top_indexed[pos]
                is_ch = (pnum, fi) in chrome_set
                cands.append((fr["text"], pos, float(fr["font_size"]), bool(fr["is_bold"]), is_ch, peer_counts[fi]))
                if pos + 1 < n_top:
                    fi2, fr2 = top_indexed[pos + 1]
                    dy12 = fr2["y0"] - fr["y1"]
                    if -4.0 <= dy12 <= 28.0:
                        txt12 = f"{fr['text']} {fr2['text']}"
                        ch12 = is_ch and ((pnum, fi2) in chrome_set)
                        cands.append(
                            (
                                txt12,
                                pos,
                                max(float(fr["font_size"]), float(fr2["font_size"])),
                                bool(fr["is_bold"] or fr2["is_bold"]),
                                ch12,
                                min(peer_counts[fi], peer_counts[fi2]),
                            )
                        )
                        if pos + 2 < n_top:
                            fi3, fr3 = top_indexed[pos + 2]
                            dy23 = fr3["y0"] - fr2["y1"]
                            if -4.0 <= dy23 <= 28.0:
                                txt123 = f"{txt12} {fr3['text']}"
                                ch123 = ch12 and ((pnum, fi3) in chrome_set)
                                cands.append(
                                    (
                                        txt123,
                                        pos,
                                        max(float(fr["font_size"]), float(fr2["font_size"]), float(fr3["font_size"])),
                                        bool(fr["is_bold"] or fr2["is_bold"] or fr3["is_bold"]),
                                        ch123,
                                        min(peer_counts[fi], peer_counts[fi2], peer_counts[fi3]),
                                    )
                                )

            for cand_txt, pos_idx, max_sz, is_bld, is_ch, p_cnt in cands:
                base_sim = _line_similarity(title, cand_txt)
                if base_sim < 0.65:
                    continue
                rank = base_sim
                if pos_idx < 5:
                    rank += 0.03
                if (max_sz >= 1.35 * modal_body_size) or (is_bld and max_sz >= 1.15 * modal_body_size):
                    rank += 0.08
                if p_label_corr:
                    rank += 0.06
                if not query_has_parens and _ATTRIBUTION_RE.search(cand_txt):
                    rank -= 0.12
                if p_cnt >= 2:
                    rank -= 0.15
                if is_ch:
                    rank -= 0.20

                if rank >= 0.55 and rank > page_best_rank:
                    page_best_rank = rank
                    page_best_sim = min(1.0, max(0.0, rank))
        else:
            lines = page_texts.get(pnum, [])
            if not lines:
                continue
            for idx, ln in enumerate(lines[:25]):
                base_sim = _line_similarity(title, ln)
                if base_sim < 0.65:
                    continue
                rank = base_sim + (0.03 if idx < 5 else 0.0) + (0.06 if p_label_corr else 0.0)
                if rank > page_best_rank:
                    page_best_rank = rank
                    page_best_sim = min(1.0, max(0.0, rank))

        if page_best_rank < 0.55:
            continue

        dist = abs(pnum - preferred_page) if preferred_page is not None else 0
        if (page_best_rank > best_rank + 0.02) or (
            abs(page_best_rank - best_rank) <= 0.02 and dist < best_dist
        ):
            best_rank = page_best_rank
            best_sim = page_best_sim
            best_page = pnum
            best_label_corr = p_label_corr
            best_dist = dist

    return best_page, round(best_sim, 4), best_label_corr


def verify_anchors(
    doc: pymupdf.Document,
    anchors: Sequence[dict[str, Any]],
    *,
    source_pdf: Path | str,
    window: int = 25,
) -> dict[str, Any]:
    """Verify multi-anchor printed->physical mappings using lazy two-pass window-first
    extraction, multi-signal scoring, auxiliary /PageLabels corroboration, dense ToC
    exclusion, and weighted segment voting.
    """
    page_count = doc.page_count
    page_texts: dict[int, list[str]] = {}
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]] = {}
    has_page_labels = bool(get_page_labels_safe(doc))
    page_labels_map: dict[int, str] = {}

    def _ensure_pages(pnums: Sequence[int]) -> None:
        for pnum in pnums:
            if pnum < 1 or pnum > page_count or pnum in page_texts:
                continue
            pg = doc[pnum - 1]
            frags = _extract_decoded_fragments(pg)
            page_frags[pnum] = (float(pg.rect.height), frags)
            if frags:
                ordered = sorted(frags, key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))
                page_texts[pnum] = [f["text"] for f in ordered if f["text"]]
            else:
                txt, _ = extract_page_decoded_text(pg)
                page_texts[pnum] = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            if has_page_labels:
                try:
                    page_labels_map[pnum] = str(pg.get_label() or "")
                except Exception:
                    page_labels_map[pnum] = ""

    def _compute_stats() -> tuple[set[tuple[int, int]], float, set[int]]:
        ch_pos, _ = _detect_sliding_window_chrome(page_frags)
        size_weights: Counter[float] = Counter()
        for pnum, (_h, frags) in page_frags.items():
            for f_idx, frag in enumerate(frags):
                if (pnum, f_idx) in ch_pos or abs(frag["dir"][1]) > 0.05:
                    continue
                txt = frag["text"].strip()
                if len(txt) < 3:
                    continue
                bucket = round(float(frag["font_size"]) * 2.0) / 2.0
                size_weights[bucket] += len(txt)
        m_size = size_weights.most_common(1)[0][0] if size_weights else 11.0
        t_pages = _identify_toc_like_pages(page_texts, anchor_titles=anchor_titles)
        return ch_pos, m_size, t_pages

    parsed_anchors: list[tuple[str, str, int | None, int | None]] = []
    anchor_titles: list[str] = []
    pass1_pages: set[int] = set()
    chrome_pad = min(10, max(3, int(window)))
    has_unnumbered_anchor = False

    for item in anchors:
        title = clean_title(str(item.get("title", "")))
        printed_raw = str(item.get("printed_page", "")).strip()
        roman_val = parse_roman(printed_raw)
        arabic_val = int(printed_raw) if printed_raw.isdigit() else None
        parsed_anchors.append((title, printed_raw, roman_val, arabic_val))
        anchor_titles.append(title)
        if arabic_val is not None:
            lo = max(1, arabic_val - window - chrome_pad)
            hi = min(page_count, arabic_val + window + chrome_pad)
            pass1_pages.update(range(lo, hi + 1))
        elif roman_val is not None:
            hi = min(page_count, max(30, roman_val + window) + chrome_pad)
            pass1_pages.update(range(1, hi + 1))
        else:
            has_unnumbered_anchor = True

    # Pass 1: lazy window-first extraction around numbered anchors
    _ensure_pages(sorted(pass1_pages))
    chrome_positions, modal_body_size, toc_pages = _compute_stats()
    all_pages = list(range(1, page_count + 1))

    prelim: list[dict[str, Any]] = []
    needs_fallback = has_unnumbered_anchor
    for title, printed_raw, roman_val, arabic_val in parsed_anchors:
        match_kw = {
            "printed_raw": printed_raw,
            "page_frags": page_frags,
            "chrome_positions": chrome_positions,
            "modal_body_size": modal_body_size,
            "page_labels_map": page_labels_map,
        }
        if arabic_val is not None:
            lo = max(1, arabic_val - window)
            hi = min(page_count, arabic_val + window)
            near_pages = [p for p in range(lo, hi + 1) if p in page_texts]
            matched_page, sim, label_corr = _best_page_match(
                title, page_texts, toc_pages, near_pages, preferred_page=arabic_val, **match_kw
            )
            if matched_page is None or sim < 0.72:
                needs_fallback = True
        elif roman_val is not None:
            front_pages = [p for p in range(1, min(page_count, max(30, roman_val + window)) + 1) if p in page_texts]
            matched_page, sim, label_corr = _best_page_match(
                title, page_texts, toc_pages, front_pages, preferred_page=roman_val, **match_kw
            )
            if matched_page is None or sim < 0.72:
                needs_fallback = True
        else:
            matched_page, sim, label_corr = None, 0.0, False

        prelim.append(
            {
                "title": title,
                "printed_page": printed_raw,
                "roman_val": roman_val,
                "arabic_val": arabic_val,
                "matched_page": matched_page,
                "similarity": sim,
                "matched": matched_page is not None,
                "page_label_corroborated": label_corr,
            }
        )

    # Pass 2: expand to full book ONLY when an anchor lacks printed_page or misses/is weak in Pass 1
    lazy_fallback_triggered = False
    if needs_fallback and len(page_texts) < page_count:
        lazy_fallback_triggered = True
        _ensure_pages(all_pages)
        chrome_positions, modal_body_size, toc_pages = _compute_stats()
        prelim = []
        for title, printed_raw, roman_val, arabic_val in parsed_anchors:
            match_kw = {
                "printed_raw": printed_raw,
                "page_frags": page_frags,
                "chrome_positions": chrome_positions,
                "modal_body_size": modal_body_size,
                "page_labels_map": page_labels_map,
            }
            if arabic_val is not None:
                lo = max(1, arabic_val - window)
                hi = min(page_count, arabic_val + window)
                near_pages = list(range(lo, hi + 1))
                matched_page, sim, label_corr = _best_page_match(
                    title, page_texts, toc_pages, near_pages, preferred_page=arabic_val, **match_kw
                )
                if matched_page is None or sim < 0.72:
                    all_page, all_sim, all_lc = _best_page_match(
                        title, page_texts, toc_pages, all_pages, preferred_page=arabic_val, **match_kw
                    )
                    if all_page is not None and (matched_page is None or all_sim > sim):
                        matched_page, sim, label_corr = all_page, all_sim, all_lc
            elif roman_val is not None:
                front_pages = list(range(1, min(page_count, max(30, roman_val + window)) + 1))
                matched_page, sim, label_corr = _best_page_match(
                    title, page_texts, toc_pages, front_pages, preferred_page=roman_val, **match_kw
                )
                if matched_page is None or sim < 0.72:
                    all_page, all_sim, all_lc = _best_page_match(
                        title, page_texts, toc_pages, all_pages, preferred_page=roman_val, **match_kw
                    )
                    if all_page is not None and (matched_page is None or all_sim > sim):
                        matched_page, sim, label_corr = all_page, all_sim, all_lc
            else:
                matched_page, sim, label_corr = _best_page_match(
                    title, page_texts, toc_pages, all_pages, **match_kw
                )
            prelim.append(
                {
                    "title": title,
                    "printed_page": printed_raw,
                    "roman_val": roman_val,
                    "arabic_val": arabic_val,
                    "matched_page": matched_page,
                    "similarity": sim,
                    "matched": matched_page is not None,
                    "page_label_corroborated": label_corr,
                }
            )
    elif needs_fallback:
        # All pages were already extracted in Pass 1 (e.g. small book); run global fallback search
        lazy_fallback_triggered = True
        for idx, (title, printed_raw, roman_val, arabic_val) in enumerate(parsed_anchors):
            if prelim[idx]["matched"] and prelim[idx]["similarity"] >= 0.72:
                continue
            match_kw = {
                "printed_raw": printed_raw,
                "page_frags": page_frags,
                "chrome_positions": chrome_positions,
                "modal_body_size": modal_body_size,
                "page_labels_map": page_labels_map,
            }
            if arabic_val is not None:
                mp, sim, lc = _best_page_match(
                    title, page_texts, toc_pages, all_pages, preferred_page=arabic_val, **match_kw
                )
                if mp is not None and (not prelim[idx]["matched"] or sim > prelim[idx]["similarity"]):
                    prelim[idx].update({"matched_page": mp, "similarity": sim, "matched": True, "page_label_corroborated": lc})
            elif roman_val is not None:
                mp, sim, lc = _best_page_match(
                    title, page_texts, toc_pages, all_pages, preferred_page=roman_val, **match_kw
                )
                if mp is not None and (not prelim[idx]["matched"] or sim > prelim[idx]["similarity"]):
                    prelim[idx].update({"matched_page": mp, "similarity": sim, "matched": True, "page_label_corroborated": lc})
            else:
                mp, sim, lc = _best_page_match(title, page_texts, toc_pages, all_pages, **match_kw)
                if mp is not None:
                    prelim[idx].update({"matched_page": mp, "similarity": sim, "matched": True, "page_label_corroborated": lc})

    segments: list[dict[str, Any]] = []
    anomalies: list[str] = []

    # 1. Solve Roman front-matter segment (similarity-weighted voting)
    roman_matched = [r for r in prelim if r["roman_val"] is not None and r["matched"]]
    roman_offset = 0
    if roman_matched:
        roman_offset = _weighted_mode_offset(roman_matched, "roman_val")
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
        has_reset = any(
            b["arabic_val"] < a["arabic_val"]
            for a, b in zip(arabic_matched, arabic_matched[1:])
        )

        is_2up = False
        spread_offset = 0.0
        if not has_reset and len(arabic_matched) >= 3:
            first_a, last_a = arabic_matched[0], arabic_matched[-1]
            dp = last_a["arabic_val"] - first_a["arabic_val"]
            dm = last_a["matched_page"] - first_a["matched_page"]
            if dp >= 4:
                slope = dm / dp
                if 0.42 <= slope <= 0.58:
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
            groups: list[list[dict[str, Any]]] = [[arabic_matched[0]]]
            for item in arabic_matched[1:]:
                if item["arabic_val"] < groups[-1][-1]["arabic_val"]:
                    groups.append([item])
                else:
                    groups[-1].append(item)
            for grp in groups:
                mode_off = _weighted_mode_offset(grp, "arabic_val")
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
            mode_off = _weighted_mode_offset(arabic_matched, "arabic_val")
            inliers = [abs(o - mode_off) <= 1 for o in offs]
            # Detect whether mismatches are isolated outliers (keep single constant segment -> emit drift warnings!)
            # vs sustained mid-book offset shift (2+ consecutive anchors sharing a new offset).
            has_sustained_shift = any(
                (not inliers[i]) and (not inliers[i + 1]) and abs(offs[i] - offs[i + 1]) <= 1
                for i in range(len(offs) - 1)
            )
            if (max(unique_offs) - min(unique_offs) <= 1) or (
                not has_sustained_shift and (sum(inliers) / len(inliers) >= 0.60)
            ):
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
                curr_grp: list[dict[str, Any]] = [arabic_matched[0]]
                curr_off = offs[0]
                for r, off in zip(arabic_matched[1:], offs[1:]):
                    if abs(off - curr_off) > 1:
                        segments.append(
                            {
                                "start_printed": curr_grp[0]["printed_page"],
                                "end_printed": curr_grp[-1]["printed_page"],
                                "mode": "piecewise_reset",
                                "offset": _weighted_mode_offset(curr_grp, "arabic_val"),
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
                        "offset": _weighted_mode_offset(curr_grp, "arabic_val"),
                        "scale": 1.0,
                    }
                )
                anomalies.append(
                    f"Độ lệch số trang thay đổi giữa tài liệu (các mức lệch quan sát được: {unique_offs})."
                )

    # 3. Compute predicted_page, drift, and per-entry warning for every anchor (FR-009)
    arabic_segs = [s for s in segments if s["mode"] != "roman"]
    anchor_results: list[dict[str, Any]] = []
    arabic_idx_cursor = 0
    for r in prelim:
        predicted: int | None = None
        if r["roman_val"] is not None:
            predicted = r["roman_val"] + roman_offset
        elif r["arabic_val"] is not None and arabic_segs:
            chosen_seg = arabic_segs[min(arabic_idx_cursor, len(arabic_segs) - 1)]
            if len(arabic_segs) > 1 and r["matched"]:
                chosen_seg = min(
                    arabic_segs,
                    key=lambda seg: abs(
                        r["matched_page"] - round(seg["offset"] + seg["scale"] * r["arabic_val"])
                    ),
                )
            predicted = int(round(chosen_seg["offset"] + chosen_seg["scale"] * r["arabic_val"]))

        drift: int | None = None
        entry_warning: str | None = None
        if r["matched"] and predicted is not None:
            drift = int(r["matched_page"]) - predicted
            if abs(drift) > 1:
                entry_warning = (
                    f"Mốc '{r['title']}' (tr. in {r['printed_page']}) lệch {drift:+d} trang so với dự đoán "
                    f"(dự đoán {predicted}, khớp {r['matched_page']})."
                )
                anomalies.append(entry_warning)
        elif not r["matched"]:
            entry_warning = (
                f"Không tìm thấy mốc '{r['title']}' (tr. in {r['printed_page']}) trong nội dung tài liệu."
            )
            anomalies.append(entry_warning)

        anchor_results.append(
            {
                "title": r["title"],
                "printed_page": r["printed_page"],
                "predicted_page": predicted,
                "matched_page": r["matched_page"],
                "similarity": r["similarity"],
                "matched": r["matched"],
                "drift": drift,
                "page_label_corroborated": bool(r["page_label_corroborated"]),
                "warning": entry_warning,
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
        "pages_extracted": len(page_texts),
        "lazy_fallback_triggered": lazy_fallback_triggered,
        "segments": segments,
        "anchor_results": anchor_results,
        "anomalies": anomalies,
    }


def _identify_outline_toc_pages(
    page_texts: dict[int, list[str]],
    entries: Sequence[dict[str, Any]],
    *,
    local_window: int = 2,
) -> set[int]:
    """Identify ToC/Index pages during full-tree outline verification with an
    anti-self-exclusion guard protecting multi-heading body pages (FR-012 / research.md R5).

    A leaderless page is marked as a ToC page ONLY when it matches >= 3 distinct outline
    entries whose expected_page is far from that page: abs(expected_page - pnum) > max(3, local_window).
    """
    toc_pages: set[int] = set()
    far_margin = max(3, int(local_window))

    # Precompute distinct normalized entries + inverted token index + covering 4-gram
    # substring index for O(page_tokens + page_4grams) exact parity with _line_similarity.
    distinct_entries: list[tuple[str, int, int, str]] = []
    token_to_entries: dict[str, list[int]] = {}
    substr_4gram_to_entries: dict[str, list[int]] = {}
    seen_folds: set[str] = set()
    for entry in entries:
        ct = clean_title(str(entry.get("title", "")))
        if len(ct) < 4:
            continue
        fold = strip_vietnamese_diacritics(ct)
        if not fold or fold in seen_folds:
            continue
        seen_folds.add(fold)
        toks = set(_normalize_match_tokens(ct))
        e_idx = len(distinct_entries)
        min_hits = max(1, int(math.ceil(0.6 * len(toks)))) if toks else 10**9
        distinct_entries.append((ct, int(entry.get("page", 1)), min_hits, fold))
        for tok in toks:
            token_to_entries.setdefault(tok, []).append(e_idx)
        q_len = len(fold)
        if q_len >= 4:
            # Any substring of `fold` of length >= m = max(4, ceil(0.55 * q_len))
            # (and `fold` itself as a substring of a longer line) MUST contain at least
            # one of these greedy covering 4-grams.
            min_sub = max(4, int(math.ceil(0.55 * q_len)))
            p = 0
            max_p = q_len - min_sub
            while p <= max_p:
                j = min(q_len - 4, p + min_sub - 4)
                substr_4gram_to_entries.setdefault(fold[j : j + 4], []).append(e_idx)
                p = j + 1

    for pnum, lines in page_texts.items():
        if any(_TOC_HEADER_RE.match(ln) for ln in lines[:4]):
            toc_pages.add(pnum)
            continue
        leader_count = sum(1 for ln in lines if _DOT_LEADER_RE.search(ln))
        if len(lines) >= 4 and leader_count >= 3:
            toc_pages.add(pnum)
            continue
        if len(distinct_entries) >= 3 and len(lines) >= 3:
            top_lines = lines[:40]
            page_tokens: set[str] = set()
            page_4grams: set[str] = set()
            folded_non_leader: list[str] = []
            for ln in top_lines:
                page_tokens.update(_normalize_match_tokens(ln))
                if not _DOT_LEADER_RE.search(ln):
                    cf = strip_vietnamese_diacritics(clean_title(ln))
                    if len(cf) >= 4:
                        folded_non_leader.append(cf)
                        for k in range(len(cf) - 3):
                            page_4grams.add(cf[k : k + 4])
            hit_counts: Counter[int] = Counter()
            for tok in page_tokens:
                idx_list = token_to_entries.get(tok)
                if idx_list:
                    hit_counts.update(idx_list)
            candidate_ids: set[int] = {
                e_idx for e_idx, cnt in hit_counts.items() if cnt >= distinct_entries[e_idx][2]
            }
            if folded_non_leader:
                substr_candidates: set[int] = set()
                for g in page_4grams:
                    idx_list = substr_4gram_to_entries.get(g)
                    if not idx_list:
                        continue
                    for e_idx in idx_list:
                        if e_idx not in candidate_ids and e_idx not in substr_candidates:
                            substr_candidates.add(e_idx)
                for e_idx in substr_candidates:
                    _atitle, exp_pg, _min_hits, q_fold = distinct_entries[e_idx]
                    if abs(exp_pg - pnum) <= far_margin:
                        continue
                    q_len = len(q_fold)
                    for cf in folded_non_leader:
                        c_len = len(cf)
                        shorter = q_len if q_len < c_len else c_len
                        longer = c_len if q_len < c_len else q_len
                        if shorter >= 4 and shorter / longer >= 0.55 and (q_fold in cf or cf in q_fold):
                            candidate_ids.add(e_idx)
                            break
            matched_far = 0
            for e_idx in candidate_ids:
                atitle, exp_pg, _min_hits, _q_fold = distinct_entries[e_idx]
                if abs(exp_pg - pnum) <= far_margin:
                    continue
                if any(_line_similarity(atitle, ln) >= 0.80 for ln in top_lines):
                    matched_far += 1
                    if matched_far >= 3:
                        toc_pages.add(pnum)
                        break
    return toc_pages


def verify_outline_entries(
    doc: pymupdf.Document,
    outline_doc: dict[str, Any],
    *,
    source_pdf: Path | str,
    local_window: int = 2,
    wide_window: int = 25,
) -> dict[str, Any]:
    """Deterministically verify 100% of entries in a BookmarkOutlineDocument against body text
    on digital PDFs without mutating outline_doc or any original title (FR-012).
    """
    loc_w = int(local_window)
    wide_w = int(wide_window)
    if loc_w < 0:
        raise ValueError(f"Tham số --local-window phải >= 0 (nhận được {loc_w}).")
    if wide_w < 1:
        raise ValueError(f"Tham số --window phải >= 1 (nhận được {wide_w}).")

    entries = outline_doc.get("entries") or []
    if not isinstance(entries, list) or not entries:
        raise ValueError("Danh sách entries trong outline.json không được rỗng.")

    page_count = doc.page_count
    page_texts: dict[int, list[str]] = {}
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]] = {}
    has_page_labels = bool(get_page_labels_safe(doc))
    page_labels_map: dict[int, str] = {}

    for idx in range(page_count):
        pg = doc[idx]
        pnum = idx + 1
        frags = _extract_decoded_fragments(pg)
        page_frags[pnum] = (float(pg.rect.height), frags)
        if frags:
            ordered = sorted(frags, key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))
            page_texts[pnum] = [f["text"] for f in ordered if f["text"]]
        else:
            txt, _ = extract_page_decoded_text(pg)
            page_texts[pnum] = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        if has_page_labels:
            try:
                page_labels_map[pnum] = str(pg.get_label() or "")
            except Exception:
                page_labels_map[pnum] = ""

    chrome_positions, _ = _detect_sliding_window_chrome(page_frags)

    size_weights: Counter[float] = Counter()
    for pnum, (_h, frags) in page_frags.items():
        for f_idx, frag in enumerate(frags):
            if (pnum, f_idx) in chrome_positions or abs(frag["dir"][1]) > 0.05:
                continue
            txt = frag["text"].strip()
            if len(txt) < 3:
                continue
            bucket = round(float(frag["font_size"]) * 2.0) / 2.0
            size_weights[bucket] += len(txt)
    modal_body_size = size_weights.most_common(1)[0][0] if size_weights else 11.0

    toc_pages = _identify_outline_toc_pages(page_texts, entries, local_window=loc_w)
    all_pages = list(range(1, page_count + 1))

    entry_results: list[dict[str, Any]] = []
    anomalies: list[str] = []
    exact_count = 0
    shifted_count = 0
    misplaced_count = 0
    unmatched_count = 0

    for idx, entry in enumerate(entries):
        orig_title = str(entry["title"])
        lvl = int(entry["level"])
        expected_page = int(entry["page"])
        printed_page = entry.get("printed_page")
        printed_raw = str(printed_page).strip() if isinstance(printed_page, str) else ""

        # Allow explicit ToC/Index bookmark entries (e.g. "Mục lục") to match their own header page
        entry_toc_excl = set() if _TOC_HEADER_RE.match(clean_title(orig_title)) else toc_pages
        match_kw = {
            "printed_raw": printed_raw,
            "page_frags": page_frags,
            "chrome_positions": chrome_positions,
            "modal_body_size": modal_body_size,
            "page_labels_map": page_labels_map,
        }

        lo = max(1, expected_page - loc_w)
        hi = min(page_count, expected_page + loc_w)
        local_pages = list(range(lo, hi + 1))
        matched_page, sim, label_corr = _best_page_match(
            orig_title,
            page_texts,
            entry_toc_excl,
            local_pages,
            preferred_page=expected_page,
            **match_kw,
        )

        if matched_page is not None:
            drift = int(matched_page) - expected_page
            if drift == 0:
                status = "exact"
                exact_count += 1
                suggested_page = None
                warning = None
            else:
                status = "shifted"
                shifted_count += 1
                suggested_page = matched_page
                warning = (
                    f"Mục [{idx}] '{orig_title}' lệch cục bộ {drift:+d} trang "
                    f"(dự kiến tr. {expected_page}, khớp thân bài tại tr. {matched_page})."
                )
                anomalies.append(warning)
        else:
            local_set = set(local_pages)
            w_lo = max(1, expected_page - wide_w)
            w_hi = min(page_count, expected_page + wide_w)
            wide_pages = [p for p in range(w_lo, w_hi + 1) if p not in local_set]
            matched_page, sim, label_corr = _best_page_match(
                orig_title,
                page_texts,
                entry_toc_excl,
                wide_pages,
                preferred_page=expected_page,
                **match_kw,
            )
            if matched_page is None:
                searched_set = local_set | set(wide_pages)
                rest_pages = [p for p in all_pages if p not in searched_set]
                if rest_pages:
                    matched_page, sim, label_corr = _best_page_match(
                        orig_title,
                        page_texts,
                        entry_toc_excl,
                        rest_pages,
                        preferred_page=expected_page,
                        **match_kw,
                    )

            if matched_page is not None:
                drift = int(matched_page) - expected_page
                status = "misplaced"
                misplaced_count += 1
                suggested_page = matched_page
                warning = (
                    f"Mục [{idx}] '{orig_title}' đặt sai trang ({drift:+d} trang: "
                    f"dự kiến tr. {expected_page}, khớp thân bài tại tr. {matched_page})."
                )
                anomalies.append(warning)
            else:
                drift = None
                status = "unmatched"
                unmatched_count += 1
                suggested_page = None
                sim = 0.0
                label_corr = False
                warning = (
                    f"Không tìm thấy mục [{idx}] '{orig_title}' "
                    f"(dự kiến tr. {expected_page}) trong lớp chữ thân bài."
                )
                anomalies.append(warning)

        entry_results.append(
            {
                "index": idx,
                "level": lvl,
                "title": orig_title,
                "expected_page": expected_page,
                "printed_page": printed_page if isinstance(printed_page, str) else None,
                "status": status,
                "matched_page": matched_page,
                "suggested_page": suggested_page,
                "drift": drift,
                "similarity": round(float(sim), 4),
                "page_label_corroborated": bool(label_corr),
                "warning": warning,
            }
        )

    entries_checked = len(entry_results)
    verified_rate = round(exact_count / entries_checked, 4) if entries_checked > 0 else 0.0
    locatable_rate = (
        round((exact_count + shifted_count + misplaced_count) / entries_checked, 4)
        if entries_checked > 0
        else 0.0
    )

    return {
        "mode": "outline",
        "source_pdf": str(Path(source_pdf).resolve()),
        "entries_checked": entries_checked,
        "exact_count": exact_count,
        "shifted_count": shifted_count,
        "misplaced_count": misplaced_count,
        "unmatched_count": unmatched_count,
        "verified_rate": verified_rate,
        "locatable_rate": locatable_rate,
        "local_window": loc_w,
        "entry_results": entry_results,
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
