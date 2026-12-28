"""Stack-preserving outline hierarchy sanitizer, legal adaptive node-budget capper,
and BookmarkOutlineDocument schema validator.

Implements BookmarkOutlineDocument and BookmarkNode constraints per
specs/001-auto-pdf-bookmark/data-model.md and contracts/outline-schema.json.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any, Sequence

from _vn_encoding import (
    VIETNAMESE_BUCKET_ORDER,
    clean_title,
    vietnamese_letter_bucket,
    vietnamese_sort_key,
)

VALID_EXTRACTION_TIERS = frozenset(
    {
        "link_goto",
        "printed_toc",
        "vision_toc",
        "body_headings",
        "scanned_short",
        "opt_in_ocr",
        "custom",
    }
)
NON_ONE_SHOT_TIERS = frozenset({"body_headings", "scanned_short", "opt_in_ocr"})
VALID_CONFIDENCES = frozenset({"high", "medium", "low"})
VALID_ORDERINGS = frozenset({"physical_page", "alphabetical", "custom"})
DOC_ALLOWED_KEYS = frozenset(
    {
        "schema_version",
        "source_pdf",
        "source_sha256",
        "extraction_tier",
        "chunked",
        "chunks_processed",
        "confidence",
        "legal_budget_capped",
        "one_shot_eligible",
        "ordering",
        "entries",
    }
)
NODE_ALLOWED_KEYS = frozenset(
    {
        "level",
        "title",
        "page",
        "printed_page",
        "anchor_verified",
        "warning",
        "italic",
        "bold",
        "color",
    }
)
VALID_RECEIPT_STATUSES = frozenset({"PASS", "FAIL"})
VALID_INTEGRITY_STATUSES = frozenset({"IDENTICAL", "RECOMPRESSED", "CONTENT_DIFF"})
RECEIPT_REQUIRED_KEYS = frozenset(
    {
        "status",
        "source_pdf",
        "output_pdf",
        "source_untouched",
        "page_count_before",
        "page_count_after",
        "expected_bookmark_count",
        "actual_bookmark_count",
        "max_depth",
        "page_mode_applied",
        "nfc_clean",
        "bounds_valid",
        "zoom_inherit_valid",
        "content_integrity_valid",
        "integrity_status",
    }
)
RECEIPT_ALLOWED_KEYS = RECEIPT_REQUIRED_KEYS | frozenset(
    {
        "backup_pdf",
        "sanitizer_adjustments",
        "styles_preserved",
        "styled_bookmark_count",
        "collapse_level_applied",
        "hierarchy_warnings",
        "warnings",
    }
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_LETTER_BUCKET_HEADER_RE = re.compile(
    r"^\s*(?:vần\s+[a-zA-ZăĂâÂđĐêÊôÔơƠưƯ#]|[a-zA-ZăĂâÂđĐêÊôÔơƠưƯ])\s*$",
    re.IGNORECASE,
)
_LEGAL_ARTICLE_RE = re.compile(r"^\s*điều\s+\d+\b", re.IGNORECASE)
_LEGAL_HIGHER_TIER_RE = re.compile(
    r"^\s*(?:phần\s+(?:thứ\s+\S+|[ivxlcdm]+|\d+)|chương\s+(?:[ivxlcdm]+|\d+)|mục\s+(?:[ivxlcdm]+|\d+))\b",
    re.IGNORECASE,
)


def normalize_bookmark_color(value: Any) -> list[float] | None:
    """Normalize optional BookmarkNode.color ('#RRGGBB' or 3-element RGB in [0.0, 1.0])
    into a 3-float list rounded to 4 decimals, or None when absent.

    Raises ValueError for invalid hex syntax, non-3-element arrays, booleans,
    non-finite floats, or out-of-range channel values.
    """
    if value is None:
        return None
    if isinstance(value, str):
        if not _HEX_COLOR_RE.fullmatch(value):
            raise ValueError(
                f"Mã màu hex không hợp lệ ({value!r}); yêu cầu định dạng 6 chữ số thập lục phân '#RRGGBB'."
            )
        return [
            round(int(value[1:3], 16) / 255.0, 4),
            round(int(value[3:5], 16) / 255.0, 4),
            round(int(value[5:7], 16) / 255.0, 4),
        ]
    if isinstance(value, (list, tuple)):
        if len(value) != 3:
            raise ValueError(
                f"Mảng màu RGB phải có đúng 3 thành phần [r, g, b] (nhận được {len(value)} phần tử)."
            )
        out: list[float] = []
        for idx, ch in enumerate(value):
            if isinstance(ch, bool) or not isinstance(ch, (int, float)):
                raise ValueError(
                    f"Thành phần màu color[{idx}] phải là số thực hữu hạn trong [0.0, 1.0] (không phải boolean)."
                )
            fval = float(ch)
            if not math.isfinite(fval) or not (0.0 <= fval <= 1.0):
                raise ValueError(
                    f"Thành phần màu color[{idx}]={fval!r} nằm ngoài đoạn hợp lệ [0.0, 1.0]."
                )
            out.append(round(fval, 4))
        return out
    raise ValueError(
        f"Thuộc tính 'color' phải là null, chuỗi '#RRGGBB' hoặc mảng 3 số thực [r, g, b] trong [0.0, 1.0] (nhận được {type(value).__name__})."
    )


def is_non_default_bookmark_color(color: Any, *, tol: float = 1e-3) -> bool:
    """Return True iff color is a valid 3-channel RGB sequence differing from default black (0, 0, 0)."""
    if color is None or not isinstance(color, (list, tuple)) or len(color) != 3:
        return False
    try:
        vals = [float(c) for c in color]
    except (TypeError, ValueError):
        return False
    if any(not math.isfinite(v) for v in vals):
        return False
    return any(abs(v) > tol for v in vals)


def normalize_levels_stack(raw_levels: Sequence[int]) -> list[int]:
    """Normalize bookmark levels using a stack that preserves sibling relationships.

    Guarantees:
    - result[0] == 1
    - 1 <= result[i] <= min(10, result[i - 1] + 1)
    - Siblings after skipped levels stay siblings: [1, 3, 3, 2] -> [1, 2, 2, 2].
    """
    if not raw_levels:
        return []

    stack: list[tuple[int, int]] = []  # (raw_level, normalized_level)
    result: list[int] = []

    for raw in raw_levels:
        raw_int = max(1, int(raw))
        if not stack:
            stack.append((raw_int, 1))
            result.append(1)
            continue

        if raw_int > stack[-1][0]:
            out_lvl = min(10, stack[-1][1] + 1)
            stack.append((raw_int, out_lvl))
            result.append(out_lvl)
        else:
            while len(stack) > 1 and raw_int < stack[-1][0]:
                stack.pop()
            if raw_int == stack[-1][0]:
                result.append(stack[-1][1])
            elif raw_int > stack[-1][0]:
                out_lvl = min(10, stack[-1][1] + 1)
                stack.append((raw_int, out_lvl))
                result.append(out_lvl)
            else:
                stack = [(raw_int, 1)]
                result.append(1)

    return result


def apply_legal_node_budget(
    entries: list[dict[str, Any]],
    *,
    legal_budget: int = 250,
    force_include_articles: bool = False,
) -> tuple[list[dict[str, Any]], bool, int]:
    """Apply Vietnamese legal document adaptive ~250-node budget (FR-011).

    - Keeps all 'Điều' entries if force_include_articles is True, OR total entries
      <= legal_budget, OR the document has NO higher legal tiers (Phần/Chương/Mục).
    - Drops 'Điều' entries ONLY when higher tiers exist AND len(entries) > legal_budget.
    """
    if force_include_articles or legal_budget <= 0 or len(entries) <= legal_budget:
        return entries, False, 0

    has_articles = any(_LEGAL_ARTICLE_RE.match(e.get("title", "")) for e in entries)
    has_higher = any(_LEGAL_HIGHER_TIER_RE.match(e.get("title", "")) for e in entries)

    if not (has_articles and has_higher):
        return entries, False, 0

    kept: list[dict[str, Any]] = []
    omitted = 0
    for entry in entries:
        if _LEGAL_ARTICLE_RE.match(entry.get("title", "")):
            omitted += 1
        else:
            kept.append(entry)

    if not kept:
        # Safety net: never empty out the tree
        return entries, False, 0

    return kept, omitted > 0, omitted


def sanitize_entries(
    entries: Sequence[dict[str, Any]],
    page_count: int,
    *,
    max_depth: int | None = None,
    legal_budget: int | None = None,
    force_include_articles: bool = False,
    ordering: str = "physical_page",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Sanitize BookmarkNode list for PyMuPDF set_toc() safety and NFC hygiene.

    Returns (cleaned_entries, stats_dict).
    """
    adjustments = 0
    dropped_empty = 0
    dropped_bounds = 0
    dropped_duplicates = 0
    dropped_depth = 0
    level_changes = 0
    legal_capped = False
    omitted_articles = 0

    prelim: list[dict[str, Any]] = []
    for item in entries:
        if not isinstance(item, dict):
            adjustments += 1
            continue

        raw_title = str(item.get("title", ""))
        cleaned_title = clean_title(raw_title)
        if not cleaned_title:
            dropped_empty += 1
            adjustments += 1
            continue
        if cleaned_title != raw_title:
            adjustments += 1

        try:
            page = int(item.get("page", 0))
        except (TypeError, ValueError):
            dropped_bounds += 1
            adjustments += 1
            continue

        if page < 1 or page > page_count:
            dropped_bounds += 1
            adjustments += 1
            continue

        try:
            raw_level = int(item.get("level", 1))
        except (TypeError, ValueError):
            raw_level = 1
            adjustments += 1

        node: dict[str, Any] = {
            "level": max(1, raw_level),
            "title": cleaned_title,
            "page": page,
        }
        if "printed_page" in item:
            node["printed_page"] = item["printed_page"]
        if "anchor_verified" in item:
            node["anchor_verified"] = item["anchor_verified"]
        if "warning" in item:
            node["warning"] = item["warning"]
        if item.get("italic") is True:
            node["italic"] = True
        if item.get("bold") is True:
            node["bold"] = True
        if item.get("color") is not None:
            try:
                norm_color = normalize_bookmark_color(item["color"])
            except ValueError:
                adjustments += 1
                norm_color = None
            if norm_color is not None:
                node["color"] = norm_color
        prelim.append(node)

    if not prelim:
        return [], {
            "adjustments": adjustments,
            "dropped_empty": dropped_empty,
            "dropped_bounds": dropped_bounds,
            "dropped_duplicates": dropped_duplicates,
            "dropped_depth": dropped_depth,
            "level_changes": level_changes,
            "legal_budget_capped": False,
            "omitted_articles": 0,
            "hierarchy_warnings": [],
        }

    # Optional Vietnamese legal adaptive node budget before final level normalization
    if legal_budget is not None:
        prelim, legal_capped, omitted_articles = apply_legal_node_budget(
            prelim,
            legal_budget=legal_budget,
            force_include_articles=force_include_articles,
        )
        if omitted_articles > 0:
            adjustments += omitted_articles

    # Normalize hierarchy via stack-preserving algorithm
    raw_levels = [e["level"] for e in prelim]
    norm_levels = normalize_levels_stack(raw_levels)
    for node, raw_l, norm_l in zip(prelim, raw_levels, norm_levels):
        if norm_l != raw_l:
            level_changes += 1
            adjustments += 1
        node["level"] = norm_l

    # Optional --max-depth filter (re-normalize cleanly afterward)
    if max_depth is not None and max_depth >= 1:
        filtered = [e for e in prelim if e["level"] <= max_depth]
        dropped_depth = len(prelim) - len(filtered)
        if dropped_depth > 0:
            adjustments += dropped_depth
            prelim = filtered
            if prelim:
                renorm = normalize_levels_stack([e["level"] for e in prelim])
                for node, nl in zip(prelim, renorm):
                    node["level"] = nl

    # Remove consecutive duplicate (level, title, page)
    deduped: list[dict[str, Any]] = []
    for node in prelim:
        if deduped:
            prev = deduped[-1]
            if (
                prev["level"] == node["level"]
                and prev["title"] == node["title"]
                and prev["page"] == node["page"]
            ):
                dropped_duplicates += 1
                adjustments += 1
                continue
        deduped.append(node)

    # Final stack pass in case deduplication created any edge adjustment
    if deduped:
        final_levels = normalize_levels_stack([e["level"] for e in deduped])
        for node, fl in zip(deduped, final_levels):
            node["level"] = fl

    # Non-blocking hierarchy ordering warnings (FR-012 / U12, suppressed for explicit alphabetical/custom ordering — FR-006):
    # - child pointing earlier than its active parent (page < parent.page)
    # - sibling stepping backward relative to previous same-level sibling or preceding higher/equal node
    hierarchy_warnings: list[str] = []
    if ordering not in ("alphabetical", "custom"):
        active_by_level: dict[int, tuple[str, int]] = {}
        prev_node: dict[str, Any] | None = None
        for node in deduped:
            lvl = int(node["level"])
            pg = int(node["page"])
            title = str(node["title"])
            node_warns: list[str] = []

            if lvl > 1 and (lvl - 1) in active_by_level:
                parent_title, parent_page = active_by_level[lvl - 1]
                if pg < parent_page:
                    node_warns.append(
                        f"Mục con '{title}' (tr. {pg}) trỏ trước mục cha '{parent_title}' (tr. {parent_page})."
                    )

            prev_sib = active_by_level.get(lvl)
            if prev_sib is not None and pg < prev_sib[1]:
                node_warns.append(
                    f"Mục '{title}' (tr. {pg}) lùi trang so với mục anh em trước đó '{prev_sib[0]}' (tr. {prev_sib[1]})."
                )
            elif prev_node is not None and lvl <= int(prev_node["level"]) and pg < int(prev_node["page"]):
                node_warns.append(
                    f"Mục '{title}' (tr. {pg}) lùi trang so với mục đứng trước '{prev_node['title']}' (tr. {prev_node['page']})."
                )

            if node_warns:
                hierarchy_warnings.extend(node_warns)
                if not node.get("warning"):
                    node["warning"] = "; ".join(node_warns)

            active_by_level = {k: v for k, v in active_by_level.items() if k < lvl}
            active_by_level[lvl] = (title, pg)
            prev_node = node

    return deduped, {
        "adjustments": adjustments,
        "dropped_empty": dropped_empty,
        "dropped_bounds": dropped_bounds,
        "dropped_duplicates": dropped_duplicates,
        "dropped_depth": dropped_depth,
        "level_changes": level_changes,
        "legal_budget_capped": legal_capped,
        "omitted_articles": omitted_articles,
        "hierarchy_warnings": hierarchy_warnings,
    }


def validate_outline_document(
    doc: Any,
    page_count: int | None = None,
) -> list[str]:
    """Validate a BookmarkOutlineDocument dict against contracts/outline-schema.json."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["Outline document must be a JSON object."]

    extra_keys = set(doc.keys()) - DOC_ALLOWED_KEYS
    if extra_keys:
        errors.append(f"Unexpected top-level properties: {sorted(extra_keys)}")

    if doc.get("schema_version") != "1.0":
        errors.append("Field 'schema_version' must be '1.0'.")

    source_pdf = doc.get("source_pdf")
    if not isinstance(source_pdf, str) or not source_pdf.strip():
        errors.append("Field 'source_pdf' must be a non-empty string.")

    sha = doc.get("source_sha256")
    if sha is not None:
        if not isinstance(sha, str) or not _SHA256_RE.match(sha):
            errors.append("Field 'source_sha256' must be null or a 64-char hex string.")

    tier = doc.get("extraction_tier")
    if tier not in VALID_EXTRACTION_TIERS:
        errors.append(f"Field 'extraction_tier' invalid: {tier!r}.")

    chunked = doc.get("chunked")
    if not isinstance(chunked, bool):
        errors.append("Field 'chunked' must be a boolean.")

    if "chunks_processed" in doc:
        chunks_proc = doc["chunks_processed"]
        if not isinstance(chunks_proc, list):
            errors.append("Field 'chunks_processed' must be a list of [start, end] pairs.")
        else:
            for idx, pair in enumerate(chunks_proc):
                if (
                    not isinstance(pair, list)
                    or len(pair) != 2
                    or not all(isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in pair)
                ):
                    errors.append(f"chunks_processed[{idx}] must be [int>=1, int>=1].")

    conf = doc.get("confidence")
    if conf not in VALID_CONFIDENCES:
        errors.append(f"Field 'confidence' invalid: {conf!r}.")

    if "legal_budget_capped" in doc:
        lbc = doc["legal_budget_capped"]
        if not isinstance(lbc, bool):
            errors.append("Field 'legal_budget_capped' must be a boolean.")

    if "ordering" in doc:
        ord_val = doc["ordering"]
        if not isinstance(ord_val, str) or ord_val not in VALID_ORDERINGS:
            errors.append(
                f"Field 'ordering' must be one of {sorted(VALID_ORDERINGS)}, got {ord_val!r}."
            )

    ose = doc.get("one_shot_eligible")
    if ose is not None and not isinstance(ose, bool):
        errors.append("Field 'one_shot_eligible' must be a boolean or null.")
    elif ose is True:
        if chunked is True:
            errors.append("Field 'one_shot_eligible' cannot be true when 'chunked' is true.")
        if tier in NON_ONE_SHOT_TIERS:
            errors.append(
                f"Field 'one_shot_eligible' cannot be true when 'extraction_tier' is {tier!r}."
            )

    entries = doc.get("entries")
    if not isinstance(entries, list) or len(entries) < 1:
        errors.append("Field 'entries' must be a non-empty array of BookmarkNode objects.")
        return errors

    for i, node in enumerate(entries):
        if not isinstance(node, dict):
            errors.append(f"entries[{i}] must be an object.")
            continue
        node_extra = set(node.keys()) - NODE_ALLOWED_KEYS
        if node_extra:
            errors.append(f"entries[{i}] has unexpected properties: {sorted(node_extra)}")

        lvl = node.get("level")
        if not isinstance(lvl, int) or isinstance(lvl, bool) or not (1 <= lvl <= 10):
            errors.append(f"entries[{i}].level must be an integer in 1..10.")

        title = node.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"entries[{i}].title must be a non-empty string.")

        page = node.get("page")
        if not isinstance(page, int) or isinstance(page, bool) or page < 1:
            errors.append(f"entries[{i}].page must be an integer >= 1.")
        elif page_count is not None and page > page_count:
            errors.append(f"entries[{i}].page ({page}) exceeds page_count ({page_count}).")

        pp = node.get("printed_page")
        if pp is not None and not isinstance(pp, str):
            errors.append(f"entries[{i}].printed_page must be string or null.")

        av = node.get("anchor_verified")
        if av is not None and not isinstance(av, bool):
            errors.append(f"entries[{i}].anchor_verified must be boolean or null.")

        warn = node.get("warning")
        if warn is not None and not isinstance(warn, str):
            errors.append(f"entries[{i}].warning must be string or null.")

        italic = node.get("italic")
        if italic is not None and not isinstance(italic, bool):
            errors.append(f"entries[{i}].italic must be boolean or null.")

        bold = node.get("bold")
        if bold is not None and not isinstance(bold, bool):
            errors.append(f"entries[{i}].bold must be boolean or null.")

        if "color" in node:
            raw_color = node["color"]
            if raw_color is not None:
                if not isinstance(raw_color, (str, list)):
                    errors.append(
                        f"entries[{i}].color must be null, '#RRGGBB', or a 3-element numeric array [r, g, b]."
                    )
                else:
                    try:
                        normalize_bookmark_color(raw_color)
                    except ValueError as exc:
                        errors.append(f"entries[{i}].color invalid: {exc}")

    return errors


def validate_verification_receipt(receipt: Any) -> list[str]:
    """Validate a VerificationReceipt dict against references/outline-schema.json ($defs.VerificationReceipt)."""
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return ["VerificationReceipt must be a JSON object."]

    extra_keys = set(receipt.keys()) - RECEIPT_ALLOWED_KEYS
    if extra_keys:
        errors.append(f"Unexpected VerificationReceipt properties: {sorted(extra_keys)}")

    missing_keys = RECEIPT_REQUIRED_KEYS - set(receipt.keys())
    if missing_keys:
        errors.append(f"Missing required VerificationReceipt properties: {sorted(missing_keys)}")

    status = receipt.get("status")
    if status not in VALID_RECEIPT_STATUSES:
        errors.append(f"Field 'status' must be one of {sorted(VALID_RECEIPT_STATUSES)}, got {status!r}.")

    for str_field in ("source_pdf", "output_pdf"):
        val = receipt.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"Field '{str_field}' must be a non-empty string.")

    if "backup_pdf" in receipt:
        bp = receipt["backup_pdf"]
        if bp is not None and not isinstance(bp, str):
            errors.append("Field 'backup_pdf' must be a string or null.")

    for bool_field in (
        "source_untouched",
        "nfc_clean",
        "bounds_valid",
        "zoom_inherit_valid",
        "content_integrity_valid",
    ):
        val = receipt.get(bool_field)
        if not isinstance(val, bool):
            errors.append(f"Field '{bool_field}' must be a boolean.")

    for min1_field in ("page_count_before", "page_count_after"):
        val = receipt.get(min1_field)
        if not isinstance(val, int) or isinstance(val, bool) or val < 1:
            errors.append(f"Field '{min1_field}' must be an integer >= 1.")

    for min0_field in ("expected_bookmark_count", "actual_bookmark_count", "max_depth"):
        val = receipt.get(min0_field)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            errors.append(f"Field '{min0_field}' must be an integer >= 0.")

    if "sanitizer_adjustments" in receipt:
        sa = receipt["sanitizer_adjustments"]
        if not isinstance(sa, int) or isinstance(sa, bool) or sa < 0:
            errors.append("Field 'sanitizer_adjustments' must be an integer >= 0.")

    if "styles_preserved" in receipt:
        sp = receipt["styles_preserved"]
        if not isinstance(sp, bool):
            errors.append("Field 'styles_preserved' must be a boolean.")

    if "styled_bookmark_count" in receipt:
        sbc = receipt["styled_bookmark_count"]
        if not isinstance(sbc, int) or isinstance(sbc, bool) or sbc < 0:
            errors.append("Field 'styled_bookmark_count' must be an integer >= 0.")
        else:
            abc = receipt.get("actual_bookmark_count")
            if isinstance(abc, int) and not isinstance(abc, bool) and abc >= 0 and sbc > abc:
                errors.append(
                    f"Field 'styled_bookmark_count' ({sbc}) cannot exceed 'actual_bookmark_count' ({abc})."
                )

    pm = receipt.get("page_mode_applied")
    if not isinstance(pm, str):
        errors.append("Field 'page_mode_applied' must be a string.")

    int_status = receipt.get("integrity_status")
    if int_status not in VALID_INTEGRITY_STATUSES:
        errors.append(
            f"Field 'integrity_status' must be one of {sorted(VALID_INTEGRITY_STATUSES)}, got {int_status!r}."
        )

    if "collapse_level_applied" in receipt:
        cla = receipt["collapse_level_applied"]
        if cla is not None:
            if not isinstance(cla, int) or isinstance(cla, bool) or not (0 <= cla <= 10):
                errors.append("Field 'collapse_level_applied' must be an integer in 0..10 or null.")

    for list_field in ("hierarchy_warnings", "warnings"):
        if list_field in receipt:
            arr = receipt[list_field]
            if not isinstance(arr, list) or not all(isinstance(item, str) for item in arr):
                errors.append(f"Field '{list_field}' must be an array of strings.")

    # Cross-field consistency invariants per data-model.md
    if status == "PASS":
        if receipt.get("content_integrity_valid") is not True:
            errors.append("PASS receipt requires 'content_integrity_valid' to be true.")
        if int_status == "CONTENT_DIFF":
            errors.append("PASS receipt cannot have 'integrity_status' == 'CONTENT_DIFF'.")
        if receipt.get("zoom_inherit_valid") is not True:
            errors.append("PASS receipt requires 'zoom_inherit_valid' to be true.")
        if receipt.get("styles_preserved") is False:
            errors.append("PASS receipt requires 'styles_preserved' to be true.")

    return errors


def _normalize_sorted_node_dict(entry: dict[str, Any]) -> dict[str, Any]:
    """Copy a BookmarkNode preserving optional metadata and compactly normalized styles."""
    node: dict[str, Any] = {
        "level": int(entry["level"]),
        "title": clean_title(str(entry["title"])),
        "page": int(entry["page"]),
    }
    if "printed_page" in entry:
        node["printed_page"] = entry["printed_page"]
    if "anchor_verified" in entry:
        node["anchor_verified"] = entry["anchor_verified"]
    if "warning" in entry:
        node["warning"] = entry["warning"]
    if entry.get("italic") is True:
        node["italic"] = True
    if entry.get("bold") is True:
        node["bold"] = True
    if entry.get("color") is not None:
        norm_col = normalize_bookmark_color(entry["color"])
        if norm_col is not None:
            node["color"] = norm_col
    return node


def _shift_tree_levels(node: dict[str, Any], delta: int) -> None:
    node["data"]["level"] = min(10, max(1, int(node["data"]["level"]) + delta))
    for child in node["children"]:
        _shift_tree_levels(child, delta)


def _sort_and_group_sibling_nodes(
    nodes: list[dict[str, Any]],
    *,
    base_level: int,
    group_by_letter: bool,
    letter_prefix: str,
) -> tuple[list[dict[str, Any]], int]:
    sorted_nodes = sorted(nodes, key=lambda n: vietnamese_sort_key(n["data"]["title"]))
    if not group_by_letter:
        return sorted_nodes, 0

    buckets: dict[str, list[dict[str, Any]]] = {}
    for node in sorted_nodes:
        b = vietnamese_letter_bucket(node["data"]["title"])
        buckets.setdefault(b, []).append(node)

    ordered_keys = sorted(buckets.keys(), key=lambda b: (VIETNAMESE_BUCKET_ORDER.get(b, 999), b))
    grouped_nodes: list[dict[str, Any]] = []
    for b in ordered_keys:
        children = buckets[b]
        for child in children:
            _shift_tree_levels(child, 1)
        header_title = f"{letter_prefix}{b}"
        first_page = int(children[0]["data"]["page"])
        grouped_nodes.append(
            {
                "data": {
                    "level": base_level,
                    "title": header_title,
                    "page": first_page,
                },
                "children": children,
            }
        )
    return grouped_nodes, len(grouped_nodes)


def sort_outline_document_vietnamese(
    outline_doc: dict[str, Any],
    *,
    group_by_letter: bool = False,
    target_level: int | None = None,
    parent_title: str | None = None,
    letter_prefix: str = "Vần ",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deterministically sort target sibling groups in a BookmarkOutlineDocument using
    Vietnamese dictionary collation (FR-007), optionally grouping under letter buckets
    (e.g. 'Vần A..Y') pointing to each bucket's first sorted child page while preserving
    100% of subtrees and italic/bold/color styling.

    Returns (sorted_outline_doc, sort_stats_dict).
    """
    schema_errors = validate_outline_document(outline_doc)
    if schema_errors:
        raise ValueError(f"Tài liệu outline.json không hợp lệ: {'; '.join(schema_errors)}")

    if target_level is not None:
        if isinstance(target_level, bool) or not isinstance(target_level, int) or not (1 <= target_level <= 10):
            raise ValueError(f"Tham số --target-level phải là số nguyên trong đoạn 1..10 (nhận được {target_level!r}).")

    raw_entries = outline_doc["entries"]
    input_count = len(raw_entries)

    # 1. Build hierarchy tree preserving exact subtrees and attributes
    roots: list[dict[str, Any]] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    for raw in raw_entries:
        nd = {"data": _normalize_sorted_node_dict(raw), "children": []}
        lvl = int(nd["data"]["level"])
        while stack and stack[-1][0] >= lvl:
            stack.pop()
        if stack:
            stack[-1][1]["children"].append(nd)
        else:
            roots.append(nd)
        stack.append((lvl, nd))

    groups_sorted = 0
    letter_buckets_created = 0
    prefix_str = str(letter_prefix)

    def _apply_to_children_at_level(node: dict[str, Any], wanted_level: int) -> None:
        nonlocal groups_sorted, letter_buckets_created
        if node["children"]:
            if any(int(c["data"]["level"]) == wanted_level for c in node["children"]):
                node["children"], created = _sort_and_group_sibling_nodes(
                    node["children"],
                    base_level=wanted_level,
                    group_by_letter=group_by_letter,
                    letter_prefix=prefix_str,
                )
                groups_sorted += 1
                letter_buckets_created += created
                if _LETTER_BUCKET_HEADER_RE.match(node["data"]["title"]) and node["children"]:
                    node["data"]["page"] = int(node["children"][0]["data"]["page"])
                return
            for child in node["children"]:
                _apply_to_children_at_level(child, wanted_level)

    needle = clean_title(str(parent_title)).casefold() if (parent_title is not None and str(parent_title).strip()) else ""

    if needle:
        def _walk_parent_title(nodes: list[dict[str, Any]]) -> None:
            nonlocal groups_sorted, letter_buckets_created
            for node in nodes:
                if needle in clean_title(node["data"]["title"]).casefold():
                    if target_level is None:
                        if node["children"]:
                            base_lvl = min(10, int(node["data"]["level"]) + 1)
                            node["children"], created = _sort_and_group_sibling_nodes(
                                node["children"],
                                base_level=base_lvl,
                                group_by_letter=group_by_letter,
                                letter_prefix=prefix_str,
                            )
                            groups_sorted += 1
                            letter_buckets_created += created
                            if _LETTER_BUCKET_HEADER_RE.match(node["data"]["title"]) and node["children"]:
                                node["data"]["page"] = int(node["children"][0]["data"]["page"])
                    else:
                        _apply_to_children_at_level(node, target_level)
                else:
                    _walk_parent_title(node["children"])

        _walk_parent_title(roots)
    elif target_level is not None:
        if target_level == 1:
            if roots:
                roots, created = _sort_and_group_sibling_nodes(
                    roots,
                    base_level=1,
                    group_by_letter=group_by_letter,
                    letter_prefix=prefix_str,
                )
                groups_sorted += 1
                letter_buckets_created += created
        else:
            for r in roots:
                _apply_to_children_at_level(r, target_level)
    else:
        if len(roots) == 1 and roots[0]["children"]:
            base_lvl = min(10, int(roots[0]["data"]["level"]) + 1)
            roots[0]["children"], created = _sort_and_group_sibling_nodes(
                roots[0]["children"],
                base_level=base_lvl,
                group_by_letter=group_by_letter,
                letter_prefix=prefix_str,
            )
            groups_sorted += 1
            letter_buckets_created += created
            if _LETTER_BUCKET_HEADER_RE.match(roots[0]["data"]["title"]) and roots[0]["children"]:
                roots[0]["data"]["page"] = int(roots[0]["children"][0]["data"]["page"])
        elif roots:
            roots, created = _sort_and_group_sibling_nodes(
                roots,
                base_level=1,
                group_by_letter=group_by_letter,
                letter_prefix=prefix_str,
            )
            groups_sorted += 1
            letter_buckets_created += created

    # 2. Flatten pre-order & normalize levels via stack algorithm
    flat: list[dict[str, Any]] = []

    def _flatten(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            flat.append(node["data"])
            _flatten(node["children"])

    _flatten(roots)
    if flat:
        norm_lvls = normalize_levels_stack([int(e["level"]) for e in flat])
        for entry, nl in zip(flat, norm_lvls):
            entry["level"] = nl

    styled_entry_count = sum(
        1
        for e in flat
        if e.get("italic") is True
        or e.get("bold") is True
        or is_non_default_bookmark_color(e.get("color"))
    )

    sorted_doc = copy.deepcopy(outline_doc)
    sorted_doc["ordering"] = "alphabetical"
    sorted_doc["entries"] = flat

    stats = {
        "ordering": "alphabetical",
        "group_by_letter": bool(group_by_letter),
        "input_entry_count": input_count,
        "output_entry_count": len(flat),
        "groups_sorted": groups_sorted,
        "letter_buckets_created": letter_buckets_created,
        "styled_entry_count": styled_entry_count,
    }
    return sorted_doc, stats
