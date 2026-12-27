"""Stack-preserving outline hierarchy sanitizer, legal adaptive node-budget capper,
and BookmarkOutlineDocument schema validator.

Implements BookmarkOutlineDocument and BookmarkNode constraints per
specs/001-auto-pdf-bookmark/data-model.md and contracts/outline-schema.json.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from _vn_encoding import clean_title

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
    }
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_LEGAL_ARTICLE_RE = re.compile(r"^\s*điều\s+\d+\b", re.IGNORECASE)
_LEGAL_HIGHER_TIER_RE = re.compile(
    r"^\s*(?:phần\s+(?:thứ\s+\S+|[ivxlcdm]+|\d+)|chương\s+(?:[ivxlcdm]+|\d+)|mục\s+(?:[ivxlcdm]+|\d+))\b",
    re.IGNORECASE,
)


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

    return deduped, {
        "adjustments": adjustments,
        "dropped_empty": dropped_empty,
        "dropped_bounds": dropped_bounds,
        "dropped_duplicates": dropped_duplicates,
        "dropped_depth": dropped_depth,
        "level_changes": level_changes,
        "legal_budget_capped": legal_capped,
        "omitted_articles": omitted_articles,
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

    return errors
