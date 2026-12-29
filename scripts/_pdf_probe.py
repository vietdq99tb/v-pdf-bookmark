"""PDF probe, security/signature/TOC audits, Tier 1 LINK_GOTO, Tier 2 front/back ToC
vs Index parser, Tier 3 body headings, and render-pages engine.

Implements PdfProbeManifest, Tier1LinkAudit, Tier2TocAudit, Tier3HeadingAudit,
ExistingTocAudit, SignatureAudit, and EncryptionAudit per data-model.md.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
import math
import re
import statistics
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

from _toc_sanitizer import is_non_default_bookmark_color, normalize_levels_stack
from _vn_encoding import (
    TEXT_DICT_NO_IMAGES_FLAGS,
    assess_text_layer_health,
    clean_title,
    decode_span_text,
    extract_page_decoded_text,
    needs_gap_space,
    normalize_nfc,
    strip_vietnamese_diacritics,
    vietnamese_sort_key,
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
_LEADING_DOT_FOLIO_RE = re.compile(r"^\s*[.,·]+\s*([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$")
_BARE_DIGIT_END_RE = re.compile(r"\d\s*$")
_LEADER_PAGE_SPLIT_RE = re.compile(
    r"^(.*?)(?:\s*(?:\.{2,}|\u2026+|(?:\.\s+){2,}\.?|-{4,}|_{3,})\s*)([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$"
)
_SPACED_PAGE_SPLIT_RE = re.compile(r"^(.*?)\s{3,}([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$")
_SINGLE_DOT_PAGE_SPLIT_RE = re.compile(
    r"^(.*?)(\s+)[.,·]+([ivxlcdmIVXLCDM]{1,7}|\d{1,5})\s*$"
)
_YEAR_RANGE_RE = re.compile(r"(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}\s*$")
_STANDALONE_LETTER_HEADER_RE = re.compile(
    r"^\s*(?:[A-ZĂÂĐÊÔƠƯ]|(?:[Vv][ầẦ][Nn]|VẦN)\s+[A-ZĂÂĐÊÔƠƯ](?:[\s,/\-]+[A-ZĂÂĐÊÔƠƯ])*)\s*$"
)
_NEW_NUMBERED_ITEM_RE = re.compile(
    r"^\s*(?:\d{1,4}\s*[-‐–—.)]\s+(?![0-9]{4}\b)\S|(?:Chương|Phần|Mục|Điều|Phụ\s+lục|Chapter|Part|Section|Appendix)\s+\S)",
    re.IGNORECASE,
)


def _extract_folio_token(raw_tok: str, *, allow_leading_dot: bool = False) -> str | None:
    """Return a clean Arabic/Roman page token, optionally stripping leading OCR dots/commas (FR-001)."""
    tok = str(raw_tok or "").strip()
    if not tok:
        return None
    if _PAGE_TOKEN_RE.match(tok):
        return tok
    if allow_leading_dot:
        m = _LEADING_DOT_FOLIO_RE.match(tok)
        if m:
            return m.group(1)
    return None


def _is_new_numbered_or_structural_item(text: str) -> bool:
    """Return True iff text starts an independent numbered or structural ToC item (excluding year ranges)."""
    s = str(text or "").strip()
    if not s or _YEAR_RANGE_RE.match(s):
        return False
    return bool(_NEW_NUMBERED_ITEM_RE.match(s))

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
    """Parse 1-based page specification like '1-12,240-250', '18-', or '-3' into sorted unique pages.

    Raises ValueError for empty, malformed, bare '-', non-positive, reversed, or completely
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
            if len(pieces) != 2:
                raise ValueError(f"Định dạng dải trang không hợp lệ: {part!r}")
            left_s, right_s = pieces[0].strip(), pieces[1].strip()
            if not left_s and not right_s:
                raise ValueError(f"Dải trang trần '-' không hợp lệ: {part!r}")
            if left_s and not right_s:
                raw_lo = int(left_s)
                if raw_lo < 1:
                    raise ValueError(f"Số trang phải lớn hơn hoặc bằng 1: {part!r}")
                raw_hi = page_count
            elif not left_s and right_s:
                raw_hi = int(right_s)
                if raw_hi < 1:
                    raise ValueError(f"Số trang phải lớn hơn hoặc bằng 1: {part!r}")
                raw_lo = 1
            else:
                raw_lo = int(left_s)
                raw_hi = int(right_s)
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


def parse_crop_spec(crop_spec: str) -> tuple[float, float, float, float]:
    """Parse normalized crop specification 'left,top,width,height' in [0.0, 1.0] (FR-006)."""
    if not isinstance(crop_spec, str) or not crop_spec.strip():
        raise ValueError("Tham số --crop không được rỗng.")
    parts = [p.strip() for p in crop_spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Tham số --crop phải gồm đúng 4 số thực left,top,width,height: {crop_spec!r}")
    try:
        left, top, width, height = (float(p) for p in parts)
    except ValueError as exc:
        raise ValueError(f"Tham số --crop chứa giá trị không phải số thực: {crop_spec!r}") from exc

    if not all(math.isfinite(v) for v in (left, top, width, height)):
        raise ValueError(f"Tham số --crop phải là số thực hữu hạn: {crop_spec!r}")
    if not (0.0 <= left < 1.0) or not (0.0 <= top < 1.0):
        raise ValueError(f"Tọa độ left/top phải nằm trong [0.0, 1.0): {crop_spec!r}")
    if not (0.0 < width <= 1.0) or not (0.0 < height <= 1.0):
        raise ValueError(f"Kích thước width/height phải nằm trong (0.0, 1.0]: {crop_spec!r}")
    if left + width > 1.0 + 1e-6 or top + height > 1.0 + 1e-6:
        raise ValueError(f"Khung cắt vượt quá biên [0.0, 1.0]: {crop_spec!r}")
    return (left, top, width, height)


def summarize_page_sizes(doc: pymupdf.Document) -> list[dict[str, Any]]:
    """Group page visual dimensions into PageSizeGroup records sorted by (-pages, first_page) (FR-014)."""
    groups: dict[tuple[float, float], list[int]] = {}
    for idx in range(doc.page_count):
        rect = doc[idx].rect
        key = (round(float(rect.width), 1), round(float(rect.height), 1))
        if key not in groups:
            groups[key] = [1, idx + 1]
        else:
            groups[key][0] += 1
    out = [
        {
            "width_pt": w,
            "height_pt": h,
            "pages": cnt,
            "first_page": fp,
        }
        for (w, h), (cnt, fp) in groups.items()
    ]
    out.sort(key=lambda g: (-g["pages"], g["first_page"]))
    return out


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
    """7-vector digital signature detector (SigFlags, signature widgets, /Sig xrefs,
    catalog /Perms, /DocTimeStamp, /ByteRange+/Contents, and recursive AcroForm.Fields /FT /Sig).
    """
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
    doctimestamp_count = 0
    byterange_sig_count = 0
    try:
        xref_len = doc.xref_length()
        for xref in range(1, xref_len):
            t_kind, t_val = doc.xref_get_key(xref, "Type")
            ft_kind, ft_val = doc.xref_get_key(xref, "FT")
            sf_kind, sf_val = doc.xref_get_key(xref, "SubFilter")
            br_kind, _br_val = doc.xref_get_key(xref, "ByteRange")
            ct_kind, _ct_val = doc.xref_get_key(xref, "Contents")
            if (t_kind == "name" and t_val == "/Sig") or (ft_kind == "name" and ft_val == "/Sig"):
                sig_xref_count += 1
            if (t_kind == "name" and t_val == "/DocTimeStamp") or (
                sf_kind == "name" and sf_val == "/ETSI.RFC3161"
            ):
                doctimestamp_count += 1
            if br_kind != "null" and ct_kind != "null":
                byterange_sig_count += 1
    except Exception:
        pass

    # Vector 4: Catalog /Perms lock dictionary (/DocMDP, /UR3, /UR)
    has_perms_lock = False
    try:
        cat_xref = doc.pdf_catalog()
        pk, pv = doc.xref_get_key(cat_xref, "Perms")
        if pk == "xref":
            perms_xref = int(str(pv).split()[0])
            for lock_key in ("DocMDP", "UR3", "UR"):
                lk, _lv = doc.xref_get_key(perms_xref, lock_key)
                if lk != "null":
                    has_perms_lock = True
                    break
        elif pk == "dict":
            for lock_key in ("DocMDP", "UR3", "UR"):
                lk, _lv = doc.xref_get_key(cat_xref, f"Perms/{lock_key}")
                if lk != "null":
                    has_perms_lock = True
                    break
    except Exception:
        has_perms_lock = False

    # Vector 7: Cycle-safe recursive AcroForm -> Fields -> Kids inheritable /FT /Sig
    inherited_acroform_sig_count = 0
    try:
        cat_xref = doc.pdf_catalog()
        af_k, af_v = doc.xref_get_key(cat_xref, "AcroForm")
        fields_refs: list[int] = []
        raw_af_obj = ""
        if af_k == "xref":
            af_xref = int(str(af_v).split()[0])
            raw_af_obj = doc.xref_object(af_xref, compressed=False)
            fk, fv = doc.xref_get_key(af_xref, "Fields")
            if fk == "array":
                fields_refs = [int(m.group(1)) for m in re.finditer(r"(\d+)\s+0\s+R", str(fv))]
            elif fk == "xref":
                arr_xref = int(str(fv).split()[0])
                fields_refs = [
                    int(m.group(1))
                    for m in re.finditer(r"(\d+)\s+0\s+R", doc.xref_object(arr_xref, compressed=False))
                ]
        elif af_k == "dict":
            raw_af_obj = str(af_v)
            fk, fv = doc.xref_get_key(cat_xref, "AcroForm/Fields")
            if fk == "array":
                fields_refs = [int(m.group(1)) for m in re.finditer(r"(\d+)\s+0\s+R", str(fv))]
            elif fk == "xref":
                arr_xref = int(str(fv).split()[0])
                fields_refs = [
                    int(m.group(1))
                    for m in re.finditer(r"(\d+)\s+0\s+R", doc.xref_object(arr_xref, compressed=False))
                ]

        visited: set[int] = set()

        def _walk_field(fxref: int, inherited_ft: str | None) -> None:
            nonlocal inherited_acroform_sig_count
            if fxref <= 0 or fxref in visited:
                return
            visited.add(fxref)
            ft_k, ft_v = doc.xref_get_key(fxref, "FT")
            own_ft = str(ft_v) if ft_k == "name" else None
            eff_ft = own_ft or inherited_ft
            kids_k, kids_v = doc.xref_get_key(fxref, "Kids")
            kid_refs: list[int] = []
            if kids_k == "array":
                kid_refs = [int(m.group(1)) for m in re.finditer(r"(\d+)\s+0\s+R", str(kids_v))]
            elif kids_k == "xref":
                k_arr_xref = int(str(kids_v).split()[0])
                kid_refs = [
                    int(m.group(1))
                    for m in re.finditer(r"(\d+)\s+0\s+R", doc.xref_object(k_arr_xref, compressed=False))
                ]
            if not kid_refs:
                if eff_ft == "/Sig" and inherited_ft == "/Sig" and own_ft is None:
                    inherited_acroform_sig_count += 1
            else:
                for kr in kid_refs:
                    _walk_field(kr, eff_ft)

        for fref in fields_refs:
            _walk_field(fref, None)

        if inherited_acroform_sig_count == 0 and not fields_refs and raw_af_obj:
            if re.search(r"/FT\s*/Sig\b", raw_af_obj) and re.search(r"/Kids\s*\[", raw_af_obj):
                inherited_acroform_sig_count = 1
    except Exception:
        pass

    has_signature = (
        (sigflags > 0)
        or (signed_widget_count > 0)
        or (sig_xref_count > 0)
        or has_perms_lock
        or (doctimestamp_count > 0)
        or (byterange_sig_count > 0)
        or (inherited_acroform_sig_count > 0)
    )
    return {
        "has_signature": has_signature,
        "sigflags": sigflags,
        "signed_widget_count": signed_widget_count,
        "sig_xref_count": sig_xref_count,
        "has_perms_lock": has_perms_lock,
        "doctimestamp_count": doctimestamp_count,
        "byterange_sig_count": byterange_sig_count,
        "inherited_acroform_sig_count": inherited_acroform_sig_count,
    }


_TOC_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_TOC_LITERAL_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})")
_TOC_SCANNER_BULLET_TRAIL_RE = re.compile(r"[\u2219\u00b7\u2022\u25cf\u25aa]\s*$")
_TOC_SCANNER_BULLET_RUN_RE = re.compile(r"[\u2219\u00b7\u2022\u25cf\u25aa]{2,}")
_TOC_LEADING_LIST_PAREN_RE = re.compile(
    r"^\s*(?:\d{1,3}|[a-zA-ZđĐ]|[ivxlcdmIVXLCDM]{1,6})\)\s+"
)
_TOC_APPENDIX_PREFIX_RE = re.compile(r"^\s*PL-\d+[A-Za-z0-9.\-]*\b", re.IGNORECASE)
_TOC_EMBEDDED_PAGE_REF_RE = re.compile(
    r"\(\s*(?:tr|trang|page|p)\.?\s*\d{1,5}\s*\)", re.IGNORECASE
)
_TOC_LEADER_PAGE_END_RE = re.compile(r"(?:\.{3,}|\u2026+)\s*\d{1,5}\s*$")
_TOC_RAW_SPLIT_COMBINING_RE = re.compile(r"\s+[\u0300-\u036f]")
_TOC_SPLIT_VN_DIPHTHONG_RE = re.compile(
    r"(?:iế|iề|iể|iễ|iệ|yế|yề|yể|yễ|yệ|uố|uồ|uổ|uỗ|uộ|ướ|ườ|ưở|ưỡ|ượ)\s+"
    r"(?:c|ch|i|m|n|ng|nh|o|p|t|u|y)\b",
    re.IGNORECASE,
)
_TOC_SPLIT_VN_HOA_RE = re.compile(r"\b(?:hó|hò|hỏ|hõ|họ)\s+a\b", re.IGNORECASE)
_TOC_SPLIT_VN_THUY_RE = re.compile(r"\b(?:thú|thù|thủ|thũ|thụ)\s+y\b", re.IGNORECASE)
_TOC_ORPHAN_PUNCT_RE = re.compile(r"^\s*[,.;:)\]]|\(\s*$")
_TOC_LOWER_LIST_MARKER_RE = re.compile(r"^(?:[a-zđ]|[ivxlcdm]{1,6})\s*[.)]\s+\S")
_TOC_LOWER_TECH_PREFIX_RE = re.compile(
    r"^(?:(?:pH|pK[ab]?|mRNA|tRNA|rRNA|cDNA|dNTP|miRNA|siRNA|dsDNA|ssDNA|"
    r"in\s+vitro|in\s+vivo)\b|"
    r"cis-|trans-|tert-|sec-|iso-|neo-|"
    r"all-rac-|rac-|dl-|meso-|endo-|exo-|syn-|anti-|ortho-|meta-|para-|"
    r"alpha-|beta-|gamma-|delta-|omega-|cyclo-|poly-|mono-|di-|tri-|tetra-|penta-|sn-|"
    r"e\.g\.|i\.e\.|[nompdl]-|[αβγδ]-)"
)
_TOC_HYPHENATED_TECH_STEM_RE = re.compile(r"^[a-z0-9,]+(?:-[a-z0-9,]+)*-[A-ZĐ]")
_TOC_MALFORMED_CORE_REASONS = frozenset(
    {
        "unbalanced_parens",
        "appendix_code_prefix",
        "embedded_page_ref",
        "split_vn_syllable",
        "orphan_fragment",
    }
)
_TOC_LETTER_GROUP_HEADING_RE = re.compile(
    r"^\s*(?:vần\s+[a-zA-ZăĂâÂđĐêÊôÔơƠưƯ#]|[a-zA-ZăĂâÂđĐêÊôÔơƠưƯ])\s*$",
    re.IGNORECASE,
)
_TOC_NUMBERED_STRUCTURAL_RE = re.compile(
    r"^\s*(?:(?:chương|chapter|phần|part|mục|tiểu\s+mục|section|subsection|điều|article|bài|phụ\s+lục|appendix)\s+(?:[ivxlcdm]+|\d+)|\d+(?:\.\d+)*[\s.):\-])",
    re.IGNORECASE,
)
_EXEMPT_LARGE_GAP_HEADING_RE = re.compile(
    r"^\s*(?:(?:[ivxlcdm]+|\d+)\.\s*)?(?:bảng\s+tra\b|chỉ\s+mục\b|index\b|tài\s+liệu\s+tham\s+khảo\b|references\b|bibliography\b|danh\s+mục\s+(?:hình|bảng|từ\s+viết\s+tắt|ký\s+hiệu|chữ\s+viết\s+tắt)\b|list\s+of\s+(?:figures|tables)\b|chuẩn\s+bị\s+phổ\b|phổ\s+(?:hấp\s+thụ|hồng\s+ngoại|đối\s+chiếu)\b)",
    re.IGNORECASE,
)


def _detect_outline_ordering(
    sibling_groups: dict[tuple[int, int], list[tuple[str, int, bool]]],
    sibling_backward_count: int,
    total_non_monotonic: int | None = None,
) -> str:
    """Detect intentional Vietnamese A-Z index outlines via Signal 1 (letter-group headers)
    or Signal 2 (multi-entry non-numbered sibling groups >= 5 with >= 2 backward jumps
    covering >= 50% of sibling_backward_count and >= 80% ascending Vietnamese sort order).

    Monotonic trees with 0 total non-monotonic jumps ALWAYS return 'physical_page' (FR-012).
    """
    eff_non_mono = sibling_backward_count if total_non_monotonic is None else total_non_monotonic
    if eff_non_mono == 0:
        return "physical_page"

    # Signal 1: explicit letter-group heading sequence (e.g., 'Vần A..Y' or 'A..Z')
    for grp in sibling_groups.values():
        letter_titles = [t for (t, _pg, _ok) in grp if _TOC_LETTER_GROUP_HEADING_RE.match(t)]
        if len(letter_titles) >= 3:
            keys = [vietnamese_sort_key(t) for t in letter_titles]
            asc_pairs = sum(1 for a, b in zip(keys, keys[1:]) if a <= b)
            if (asc_pairs / (len(keys) - 1)) >= 0.80:
                return "alphabetical"

    # Signal 2: direct A-Z sibling groups (>= 5 valid entries, >= 2 backward jumps, not numbered structural headings)
    if sibling_backward_count >= 2:
        qualifying_back_jumps = 0
        qualifying_pairs = 0
        qualifying_az_ok = 0
        for grp in sibling_groups.values():
            valid_nodes = [(t, pg) for (t, pg, ok) in grp if ok]
            if len(valid_nodes) < 5:
                continue
            numbered_count = sum(1 for (t, _pg) in valid_nodes if _TOC_NUMBERED_STRUCTURAL_RE.match(t))
            if (numbered_count / len(valid_nodes)) > 0.40:
                continue
            grp_back = sum(1 for (_, p1), (_, p2) in zip(valid_nodes, valid_nodes[1:]) if p2 < p1)
            if grp_back < 2:
                continue
            keys = [vietnamese_sort_key(t) for (t, _pg) in valid_nodes]
            az_ok = sum(1 for a, b in zip(keys, keys[1:]) if a <= b)
            qualifying_back_jumps += grp_back
            qualifying_pairs += len(keys) - 1
            qualifying_az_ok += az_ok

        if (
            qualifying_pairs > 0
            and qualifying_back_jumps >= 0.50 * sibling_backward_count
            and (qualifying_az_ok / qualifying_pairs) >= 0.80
        ):
            return "alphabetical"

    return "physical_page"


def _has_unbalanced_parens(text: str) -> bool:
    """Return True if parentheses in title are unbalanced, ignoring valid list prefixes like '1) ' or 'a) '."""
    stripped = _TOC_LEADING_LIST_PAREN_RE.sub("", text, count=1)
    depth = 0
    for ch in stripped:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return True
    return depth != 0


def _classify_malformed_title_reasons(raw_title: str, nfc_title: str) -> list[str]:
    """Return deterministic diagnostic reason codes for a bookmark title."""
    reasons: list[str] = []
    if _has_unbalanced_parens(nfc_title):
        reasons.append("unbalanced_parens")
    if _TOC_APPENDIX_PREFIX_RE.match(nfc_title):
        reasons.append("appendix_code_prefix")
    if _TOC_EMBEDDED_PAGE_REF_RE.search(nfc_title) or _TOC_LEADER_PAGE_END_RE.search(nfc_title):
        reasons.append("embedded_page_ref")
    if (
        _TOC_RAW_SPLIT_COMBINING_RE.search(raw_title)
        or _TOC_SPLIT_VN_DIPHTHONG_RE.search(nfc_title)
        or _TOC_SPLIT_VN_HOA_RE.search(nfc_title)
        or _TOC_SPLIT_VN_THUY_RE.search(nfc_title)
    ):
        reasons.append("split_vn_syllable")

    is_orphan = bool(_TOC_ORPHAN_PUNCT_RE.search(nfc_title))
    if not is_orphan and nfc_title and nfc_title[0].islower():
        if (
            not _TOC_LOWER_LIST_MARKER_RE.match(nfc_title)
            and not _TOC_LOWER_TECH_PREFIX_RE.match(nfc_title)
            and not _TOC_HYPHENATED_TECH_STEM_RE.match(nfc_title)
        ):
            is_orphan = True
    if is_orphan:
        reasons.append("orphan_fragment")

    if _TOC_SCANNER_BULLET_TRAIL_RE.search(raw_title) or _TOC_SCANNER_BULLET_RUN_RE.search(raw_title):
        reasons.append("scanner_bullet")
    if _TOC_CONTROL_CHAR_RE.search(raw_title) or _TOC_LITERAL_ESCAPE_RE.search(raw_title):
        reasons.append("control_or_escape")
    return reasons


def _empty_audit_counts() -> dict[str, int]:
    return {
        "non_nfc_count": 0,
        "backward_jump_count": 0,
        "sibling_backward_count": 0,
        "child_before_parent_count": 0,
        "malformed_title_count": 0,
        "large_gap_count": 0,
        "large_gap_span_total": 0,
        "exempt_gap_count": 0,
        "non_exempt_gap_count": 0,
        "non_exempt_gap_span_total": 0,
        "max_uncovered_gap": 0,
        "collapsed_parent_count": 0,
        "nonzero_zoom_count": 0,
        "italic_count": 0,
        "bold_count": 0,
        "colored_count": 0,
    }


def _analyze_existing_toc(
    doc: pymupdf.Document,
    *,
    page_mode: str | None = None,
) -> dict[str, Any]:
    """Full-tree (100% node) analyzer powering both audit_existing_toc and inspect_existing_toc."""
    raw_toc_full = doc.get_toc(simple=False) or []
    count = len(raw_toc_full)
    page_count = doc.page_count
    eff_page_mode = get_page_mode(doc) if page_mode is None else str(page_mode).lstrip("/")

    if count == 0:
        audit_counts = _empty_audit_counts()
        summary = {
            "status": "empty",
            "detected_ordering": "physical_page",
            "quality_flags": [],
            "ux_flags": [],
            "audit_counts": audit_counts,
            "count": 0,
            "max_depth": 0,
            "invalid_page_count": 0,
            "sample": [],
        }
        report = {
            "status": "empty",
            "detected_ordering": "physical_page",
            "count": 0,
            "max_depth": 0,
            "page_count": page_count,
            "page_mode": eff_page_mode,
            "quality_flags": [],
            "ux_flags": [],
            "audit_counts": dict(audit_counts),
            "level_counts": {},
            "invalid_page_entries": [],
            "non_nfc_entries": [],
            "backward_jumps": [],
            "malformed_entries": [],
            "uncovered_gaps": [],
            "top_gaps": [],
        }
        return {"summary": summary, "report": report, "raw_toc_full": raw_toc_full}

    max_depth = max(int(item[0]) for item in raw_toc_full)
    invalid_pages = 0
    unique_pages: set[int] = set()
    flags_set: set[str] = set()
    ux_flags_set: set[str] = set()
    scanner_bullet_hits = 0
    to_y_vals: list[float] = []
    valid_page_heights: list[float] = []

    level_counter: Counter[int] = Counter()
    invalid_page_entries: list[dict[str, Any]] = []
    non_nfc_entries: list[dict[str, Any]] = []
    backward_jumps: list[dict[str, Any]] = []
    malformed_entries: list[dict[str, Any]] = []

    non_nfc_count = 0
    backward_jump_count = 0
    sibling_backward_count = 0
    child_before_parent_count = 0
    malformed_title_count = 0
    collapsed_parent_count = 0
    nonzero_zoom_count = 0
    italic_count = 0
    bold_count = 0
    colored_count = 0

    active_by_level: dict[int, tuple[int, str, int]] = {}
    prev_valid: tuple[int, int, str, int] | None = None
    parent_stack: list[tuple[int, int]] = []
    sibling_groups: dict[tuple[int, int], list[tuple[str, int, bool]]] = {}
    titles_by_page: dict[int, list[str]] = {}

    for idx, item in enumerate(raw_toc_full):
        lvl = int(item[0])
        raw_title = str(item[1])
        nfc_title = normalize_nfc(raw_title).strip()
        pg = int(item[2])
        dest = item[3] if len(item) >= 4 and isinstance(item[3], dict) else {}
        kind = dest.get("kind", pymupdf.LINK_GOTO)
        level_counter[lvl] += 1

        is_valid_page = 1 <= pg <= page_count
        while parent_stack and parent_stack[-1][0] >= lvl:
            parent_stack.pop()
        parent_id = parent_stack[-1][1] if parent_stack else -1
        sibling_groups.setdefault((parent_id, lvl), []).append((nfc_title, pg, is_valid_page))
        parent_stack.append((lvl, idx))
        if is_valid_page:
            unique_pages.add(pg)
            titles_by_page.setdefault(pg, []).append(nfc_title)
        else:
            invalid_pages += 1
            invalid_page_entries.append(
                {
                    "index": idx,
                    "level": lvl,
                    "raw_title": raw_title,
                    "raw_page": pg,
                }
            )

        # 1. Dead or unresolved destination check
        if kind in (pymupdf.LINK_NONE, 0):
            flags_set.add("dead_dest")
        elif kind == pymupdf.LINK_NAMED:
            dest_pg = dest.get("page", -1)
            if not is_valid_page or (isinstance(dest_pg, int) and dest_pg < 0):
                flags_set.add("dead_dest")
        elif not is_valid_page:
            flags_set.add("dead_dest")

        # 2. Control/NUL characters or literal \u00xx/\x00 escapes in raw title
        if _TOC_CONTROL_CHAR_RE.search(raw_title):
            flags_set.add("nul_or_control_title")
        if _TOC_LITERAL_ESCAPE_RE.search(raw_title):
            flags_set.add("literal_escape_title")

        # 3. Scanner bullet noise in raw title
        if _TOC_SCANNER_BULLET_TRAIL_RE.search(raw_title) or _TOC_SCANNER_BULLET_RUN_RE.search(raw_title):
            scanner_bullet_hits += 1
            flags_set.add("scanner_bullet_title")

        # 4. Non-NFC Unicode check across 100% of nodes
        if not unicodedata.is_normalized("NFC", raw_title):
            non_nfc_count += 1
            flags_set.add("non_nfc_title")
            non_nfc_entries.append(
                {
                    "index": idx,
                    "level": lvl,
                    "page": pg,
                    "raw_title": raw_title,
                    "nfc_title": normalize_nfc(raw_title),
                }
            )

        # 5. Malformed / fragment / appendix-code / embedded-page / split-Vietnamese-syllable title check
        title_reasons = _classify_malformed_title_reasons(raw_title, nfc_title)
        if title_reasons:
            malformed_entries.append(
                {
                    "index": idx,
                    "level": lvl,
                    "page": pg,
                    "raw_title": raw_title,
                    "reasons": title_reasons,
                }
            )
            if set(title_reasons) & _TOC_MALFORMED_CORE_REASONS:
                malformed_title_count += 1
                flags_set.add("malformed_or_fragment_title")

        # 6. Monotonicity check across 100% of valid-page nodes
        if is_valid_page:
            emitted_ref_indices: set[int] = set()
            if lvl > 1:
                parent_lvl = max((k for k in active_by_level if k < lvl), default=None)
                if parent_lvl is not None:
                    p_idx, p_title, p_pg = active_by_level[parent_lvl]
                    if pg < p_pg:
                        child_before_parent_count += 1
                        emitted_ref_indices.add(p_idx)
                        backward_jumps.append(
                            {
                                "index": idx,
                                "kind": "child_before_parent",
                                "level": lvl,
                                "title": nfc_title,
                                "page": pg,
                                "ref_index": p_idx,
                                "ref_level": parent_lvl,
                                "ref_title": p_title,
                                "ref_page": p_pg,
                            }
                        )

            prev_sib = active_by_level.get(lvl)
            if prev_sib is not None and pg < prev_sib[2]:
                sibling_backward_count += 1
                emitted_ref_indices.add(prev_sib[0])
                backward_jumps.append(
                    {
                        "index": idx,
                        "kind": "sibling_backward",
                        "level": lvl,
                        "title": nfc_title,
                        "page": pg,
                        "ref_index": prev_sib[0],
                        "ref_level": lvl,
                        "ref_title": prev_sib[1],
                        "ref_page": prev_sib[2],
                    }
                )

            if prev_valid is not None and pg < prev_valid[3]:
                backward_jump_count += 1
                if prev_valid[0] not in emitted_ref_indices:
                    backward_jumps.append(
                        {
                            "index": idx,
                            "kind": "previous_entry_backward",
                            "level": lvl,
                            "title": nfc_title,
                            "page": pg,
                            "ref_index": prev_valid[0],
                            "ref_level": prev_valid[1],
                            "ref_title": prev_valid[2],
                            "ref_page": prev_valid[3],
                        }
                    )

            active_by_level = {k: v for k, v in active_by_level.items() if k < lvl}
            active_by_level[lvl] = (idx, nfc_title, pg)
            prev_valid = (idx, lvl, nfc_title, pg)

        # 7. Collect destination Y coordinate and nonzero zoom check
        if is_valid_page and kind == pymupdf.LINK_GOTO:
            to_pt = dest.get("to")
            if to_pt is not None:
                y_coord: float | None = None
                if hasattr(to_pt, "y"):
                    y_coord = float(to_pt.y)
                elif isinstance(to_pt, (tuple, list)) and len(to_pt) >= 2:
                    y_coord = float(to_pt[1])
                if y_coord is not None and math.isfinite(y_coord):
                    to_y_vals.append(round(y_coord, 1))
                    valid_page_heights.append(float(doc[pg - 1].rect.height))

            zoom_val = dest.get("zoom", 0.0)
            if zoom_val is not None:
                try:
                    zf = float(zoom_val)
                    if math.isfinite(zf) and round(zf, 3) != 0.0:
                        nonzero_zoom_count += 1
                except (TypeError, ValueError):
                    pass

        # 8. Collapsed parent count (for uncollapsed_large_outline UX check) & style counts (FR-004)
        is_parent = (idx + 1 < count) and (int(raw_toc_full[idx + 1][0]) > lvl)
        if is_parent and dest.get("collapse") is True:
            collapsed_parent_count += 1
        if dest.get("italic") is True:
            italic_count += 1
        if dest.get("bold") is True:
            bold_count += 1
        if is_non_default_bookmark_color(dest.get("color")):
            colored_count += 1

    total_non_monotonic = backward_jump_count + sibling_backward_count + child_before_parent_count
    detected_ordering = _detect_outline_ordering(
        sibling_groups,
        sibling_backward_count,
        total_non_monotonic=total_non_monotonic,
    )

    if detected_ordering != "alphabetical" and (
        backward_jump_count > 0 or sibling_backward_count > 0 or child_before_parent_count > 0
    ):
        flags_set.add("non_monotonic_outline")

    # Gate abnormal_fixed_y strictly on count >= 3, >= 80% identical Y, AND (y < 0.0 or y > 0.40 * page_h)
    # so valid PyMuPDF page-level zoom=0 outlines (to.y == 0.0 or 36.0) ALWAYS produce quality_flags == [].
    if count >= 3 and len(to_y_vals) >= 3 and valid_page_heights:
        top_y, freq = Counter(to_y_vals).most_common(1)[0]
        sorted_h = sorted(valid_page_heights)
        ref_page_height = sorted_h[len(sorted_h) // 2]
        if (freq / len(to_y_vals)) >= 0.80 and (top_y < 0.0 or top_y > ref_page_height * 0.40):
            flags_set.add("abnormal_fixed_y")

    # 9. Anomalous large uncovered page-gap check (4-condition zero-false-positive gate)
    sorted_pages = sorted(unique_pages)
    all_gaps: list[dict[str, int]] = []
    if sorted_pages:
        if sorted_pages[0] > 1:
            all_gaps.append({"start_page": 1, "end_page": sorted_pages[0], "span": sorted_pages[0] - 1})
        for a, b in zip(sorted_pages, sorted_pages[1:]):
            all_gaps.append({"start_page": a, "end_page": b, "span": b - a})
        if sorted_pages[-1] < page_count:
            all_gaps.append(
                {"start_page": sorted_pages[-1], "end_page": page_count, "span": page_count - sorted_pages[-1]}
            )

    consecutive_diffs = [b - a for a, b in zip(sorted_pages, sorted_pages[1:])]
    median_gap = float(statistics.median(consecutive_diffs)) if consecutive_diffs else 1.0
    max_uncovered_gap = max((g["span"] for g in all_gaps), default=0)

    uncovered_gaps: list[dict[str, int]] = []
    if page_count >= 100 and count >= 10:
        gap_threshold = max(50.0, 5.0 * max(1.0, median_gap))
        uncovered_gaps = [g for g in all_gaps if g["span"] >= gap_threshold]
        uncovered_gaps.sort(key=lambda g: (-g["span"], g["start_page"]))

    exempt_gaps: list[dict[str, int]] = []
    non_exempt_gaps: list[dict[str, int]] = []
    for g in uncovered_gaps:
        if any(_EXEMPT_LARGE_GAP_HEADING_RE.match(t) for t in titles_by_page.get(g["start_page"], ())):
            exempt_gaps.append(g)
        else:
            non_exempt_gaps.append(g)

    large_gap_count = len(uncovered_gaps)
    large_gap_span_total = sum(g["span"] for g in uncovered_gaps)
    exempt_gap_count = len(exempt_gaps)
    non_exempt_gap_count = len(non_exempt_gaps)
    non_exempt_gap_span_total = sum(g["span"] for g in non_exempt_gaps)
    non_exempt_max_gap = max((g["span"] for g in non_exempt_gaps), default=0)

    if large_gap_count > 0:
        single_gap_systemic_threshold = max(120, int(page_count * 0.35))
        is_systemic_gap = (
            (page_count > 0 and (non_exempt_gap_span_total / page_count) >= 0.25)
            or (
                non_exempt_gap_count >= 3
                and page_count > 0
                and (non_exempt_gap_span_total / page_count) >= 0.20
            )
            or non_exempt_max_gap >= single_gap_systemic_threshold
        )
        if is_systemic_gap:
            flags_set.add("large_uncovered_gap")
        else:
            ux_flags_set.add("localized_large_gap")

    top_gaps = sorted((g for g in all_gaps if g["span"] > 0), key=lambda g: (-g["span"], g["start_page"]))[:5]

    # 10. Separate UX suggestion flags (NEVER downgrade "healthy" to "degraded")
    if eff_page_mode in ("", "UseNone"):
        ux_flags_set.add("missing_page_mode_outlines")
    if count > 25 and max_depth >= 2 and collapsed_parent_count == 0:
        ux_flags_set.add("uncollapsed_large_outline")
    if nonzero_zoom_count > 0:
        ux_flags_set.add("nonzero_zoom_dest")

    quality_flags = sorted(flags_set)
    ux_flags = sorted(ux_flags_set)
    sample = [[int(i[0]), normalize_nfc(str(i[1])), int(i[2])] for i in raw_toc_full[:15]]
    audit_counts = {
        "non_nfc_count": non_nfc_count,
        "backward_jump_count": backward_jump_count,
        "sibling_backward_count": sibling_backward_count,
        "child_before_parent_count": child_before_parent_count,
        "malformed_title_count": malformed_title_count,
        "large_gap_count": large_gap_count,
        "large_gap_span_total": large_gap_span_total,
        "exempt_gap_count": exempt_gap_count,
        "non_exempt_gap_count": non_exempt_gap_count,
        "non_exempt_gap_span_total": non_exempt_gap_span_total,
        "max_uncovered_gap": max_uncovered_gap,
        "collapsed_parent_count": collapsed_parent_count,
        "nonzero_zoom_count": nonzero_zoom_count,
        "italic_count": italic_count,
        "bold_count": bold_count,
        "colored_count": colored_count,
    }

    # Status classification: broken > degraded > flat > healthy
    trivial_titles = {"cover", "untitled", "document", "page 1", "bìa", "trang bìa"}
    is_trivial_single = count == 1 and (
        str(raw_toc_full[0][1]).strip().lower() in trivial_titles
        or str(raw_toc_full[0][1]).strip().lower().endswith(".pdf")
        or str(raw_toc_full[0][1]).strip().lower().endswith(".docx")
    )
    has_severe_flag = bool(
        flags_set & {"dead_dest", "nul_or_control_title", "literal_escape_title", "abnormal_fixed_y"}
    ) or (scanner_bullet_hits / count >= 0.50)
    has_degraded_flag = bool(
        flags_set
        & {
            "non_nfc_title",
            "non_monotonic_outline",
            "malformed_or_fragment_title",
            "large_uncovered_gap",
        }
    ) or (0 < scanner_bullet_hits and (scanner_bullet_hits / count) < 0.50)

    if (
        count < 2
        or invalid_pages > 0
        or has_severe_flag
        or is_trivial_single
        or (count >= 3 and len(unique_pages) <= 1)
        or (count >= 2 and len(unique_pages) <= 1 and page_count >= 5)
    ):
        status = "broken"
    elif has_degraded_flag:
        status = "degraded"
    elif max_depth <= 1 and count >= 4:
        status = "flat"
    elif count >= 2:
        status = "healthy"
    else:
        status = "broken"

    level_counts = {str(k): int(level_counter[k]) for k in sorted(level_counter.keys())}

    summary = {
        "status": status,
        "detected_ordering": detected_ordering,
        "quality_flags": quality_flags,
        "ux_flags": ux_flags,
        "audit_counts": audit_counts,
        "count": count,
        "max_depth": max_depth,
        "invalid_page_count": invalid_pages,
        "sample": sample,
    }
    report = {
        "status": status,
        "detected_ordering": detected_ordering,
        "count": count,
        "max_depth": max_depth,
        "page_count": page_count,
        "page_mode": eff_page_mode,
        "quality_flags": quality_flags,
        "ux_flags": ux_flags,
        "audit_counts": dict(audit_counts),
        "level_counts": level_counts,
        "invalid_page_entries": invalid_page_entries,
        "non_nfc_entries": non_nfc_entries,
        "backward_jumps": backward_jumps,
        "malformed_entries": malformed_entries,
        "uncovered_gaps": uncovered_gaps,
        "top_gaps": top_gaps,
    }
    return {"summary": summary, "report": report, "raw_toc_full": raw_toc_full}


def audit_existing_toc(doc: pymupdf.Document, *, page_mode: str | None = None) -> dict[str, Any]:
    """Deeply audit 100% of pre-existing outline nodes into empty | healthy | degraded | flat | broken
    with quality_flags, separated ux_flags, and quantitative audit_counts (FR-001..FR-003).
    """
    return _analyze_existing_toc(doc, page_mode=page_mode)["summary"]


def inspect_existing_toc(
    doc: pymupdf.Document,
    *,
    source_pdf: Path,
    source_sha256: str,
) -> dict[str, Any]:
    """Export 100% of existing outline nodes as a schema-valid BookmarkOutlineDocument
    alongside a complete ExistingTocInspectionReport (FR-005).
    """
    analyzed = _analyze_existing_toc(doc)
    report = analyzed["report"]
    raw_toc_full = analyzed["raw_toc_full"]
    count = len(raw_toc_full)
    page_count = doc.page_count

    outline_document: dict[str, Any] | None = None
    if count >= 1:
        norm_levels = normalize_levels_stack([max(1, min(10, int(item[0]))) for item in raw_toc_full])
        invalid_by_idx = {e["index"]: e for e in report["invalid_page_entries"]}
        non_nfc_indices = {e["index"] for e in report["non_nfc_entries"]}
        malformed_by_idx = {e["index"]: e["reasons"] for e in report["malformed_entries"]}
        jumps_by_idx: dict[int, list[str]] = {}
        for j in report["backward_jumps"]:
            jumps_by_idx.setdefault(j["index"], []).append(str(j["kind"]))

        entries: list[dict[str, Any]] = []
        for idx, (item, norm_lvl) in enumerate(zip(raw_toc_full, norm_levels)):
            raw_title = str(item[1])
            raw_pg = int(item[2])
            cleaned = clean_title(raw_title)
            node_warns: list[str] = []

            if not cleaned:
                cleaned = f"Mục {idx + 1}"
                node_warns.append("Tiêu đề gốc rỗng sau khi làm sạch ký tự điều khiển.")

            if 1 <= raw_pg <= page_count:
                clamped_pg = raw_pg
            else:
                clamped_pg = max(1, min(page_count, raw_pg))
                node_warns.append(f"Đích trang gốc ngoài biên ({raw_pg}), đã kẹp về trang {clamped_pg}.")

            if idx in non_nfc_indices:
                node_warns.append("Tiêu đề gốc chưa chuẩn hóa Unicode NFC (đã chuyển sang NFC).")
            if idx in malformed_by_idx:
                node_warns.append(f"Tiêu đề cần rà soát ({', '.join(malformed_by_idx[idx])}).")
            if idx in jumps_by_idx and report.get("detected_ordering") != "alphabetical":
                node_warns.append(f"Bước nhảy trang không đơn điệu ({', '.join(jumps_by_idx[idx])}).")
            if idx in invalid_by_idx and not any("ngoài biên" in w for w in node_warns):
                node_warns.append(f"Đích trang gốc không hợp lệ ({raw_pg}).")

            dest = item[3] if len(item) >= 4 and isinstance(item[3], dict) else {}
            node_obj: dict[str, Any] = {
                "level": int(norm_lvl),
                "title": cleaned,
                "page": int(clamped_pg),
                "printed_page": None,
                "anchor_verified": None,
                "warning": "; ".join(node_warns) if node_warns else None,
            }
            if dest.get("italic") is True:
                node_obj["italic"] = True
            if dest.get("bold") is True:
                node_obj["bold"] = True
            raw_color = dest.get("color")
            if is_non_default_bookmark_color(raw_color):
                node_obj["color"] = [round(float(c), 4) for c in raw_color]
            entries.append(node_obj)

        status = report["status"]
        confidence = "high" if status == "healthy" else ("medium" if status in ("degraded", "flat") else "low")
        outline_document = {
            "schema_version": "1.0",
            "source_pdf": str(source_pdf.resolve()),
            "source_sha256": source_sha256,
            "extraction_tier": "custom",
            "chunked": False,
            "confidence": confidence,
            "one_shot_eligible": False,
            "ordering": report.get("detected_ordering", "physical_page"),
            "entries": entries,
        }

    return {
        "status": "OK",
        "source_pdf": str(source_pdf.resolve()),
        "source_sha256": source_sha256,
        "audit_report": report,
        "outline_document": outline_document,
    }


def _extract_decoded_fragments(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Extract line-level decoded text fragments with geometry, style metadata,
    page-proportional decorative-rule filtering (max(36, 4.5% page_h), never dropping
    whitespace-only spans), horizontal word-gap space synthesis, cross-gutter line
    splitting, 4pt bold-shadow deduplication (preserving stacked Vietnamese diacritics
    & legacy spans), and inline sub/superscript merging (FR-001..FR-003, FR-011).
    """
    raw_fragments: list[dict[str, Any]] = []
    page_h = float(page.rect.height)
    deco_h_thresh = max(36.0, page_h * 0.045)
    text_dict = page.get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans:
                continue
            direction = line.get("dir", (1.0, 0.0))
            dir_tuple = (float(direction[0]), float(direction[1]))
            is_horiz = abs(dir_tuple[1]) <= 0.05
            line_bbox = line.get("bbox", (0.0, 0.0, 0.0, 0.0))

            if is_horiz and len(spans) > 1:
                spans_ordered = [
                    sp
                    for _i, sp in sorted(
                        enumerate(spans),
                        key=lambda pair: (float((pair[1].get("bbox") or line_bbox)[0]), pair[0]),
                    )
                ]
            else:
                spans_ordered = list(spans)

            parts: list[str] = []
            sizes: list[float] = []
            bold_chars = 0
            total_chars = 0
            prev_sp_sig: tuple[str, float, float] | None = None
            prev_nonws_x1: float | None = None
            prev_nonws_size: float = 11.0
            line_x0 = float("inf")
            line_y0 = float("inf")
            line_x1 = float("-inf")
            line_y1 = float("-inf")

            def _flush_fragment() -> None:
                nonlocal parts, sizes, bold_chars, total_chars
                nonlocal line_x0, line_y0, line_x1, line_y1
                nonlocal prev_sp_sig, prev_nonws_x1, prev_nonws_size
                merged = normalize_nfc("".join(parts)).strip()
                if merged:
                    fx0, fy0, fx1, fy1 = (
                        (line_x0, line_y0, line_x1, line_y1)
                        if line_x0 != float("inf")
                        else (float(line_bbox[0]), float(line_bbox[1]), float(line_bbox[2]), float(line_bbox[3]))
                    )
                    raw_fragments.append(
                        {
                            "x0": fx0,
                            "y0": fy0,
                            "x1": fx1,
                            "y1": fy1,
                            "text": merged,
                            "font_size": round(max(sizes) if sizes else 11.0, 2),
                            "is_bold": bold_chars > 0 and bold_chars >= total_chars * 0.5,
                            "dir": dir_tuple,
                        }
                    )
                parts = []
                sizes = []
                bold_chars = 0
                total_chars = 0
                prev_sp_sig = None
                prev_nonws_x1 = None
                prev_nonws_size = 11.0
                line_x0 = float("inf")
                line_y0 = float("inf")
                line_x1 = float("-inf")
                line_y1 = float("-inf")

            for sp in spans_ordered:
                txt = decode_span_text(sp.get("text", ""), sp.get("font", ""))
                if not txt:
                    continue
                sp_stripped = txt.strip()
                sp_bbox = sp.get("bbox") or line_bbox
                sp_x0, sp_y0, sp_x1, sp_y1 = (float(sp_bbox[0]), float(sp_bbox[1]), float(sp_bbox[2]), float(sp_bbox[3]))
                sp_size = float(sp.get("size", 11.0))
                sp_h = max(sp_y1 - sp_y0, sp_size)

                # Never drop whitespace-only spans; scale decorative glyph height threshold to page height
                if (
                    sp_stripped
                    and sp_h > deco_h_thresh
                    and (not any(ch.isalnum() for ch in sp_stripped) or (len(sp_stripped) <= 2 and not sp_stripped.isalnum()))
                ):
                    continue

                # Span-level 4pt bold-shadow deduplication (len >= 2 + exact decoded NFC text protects stacked VN diacritics)
                if (
                    prev_sp_sig is not None
                    and len(sp_stripped) >= 2
                    and sp_stripped == prev_sp_sig[0]
                    and abs(sp_y0 - prev_sp_sig[2]) <= 2.0
                    and abs(sp_x0 - prev_sp_sig[1]) <= 4.0
                ):
                    bold_chars += len(sp_stripped)
                    continue

                # Cross-gutter horizontal split on wide blank column gaps
                if is_horiz and sp_stripped and prev_nonws_x1 is not None:
                    gap_x = sp_x0 - prev_nonws_x1
                    gutter_thresh = max(24.0, 1.65 * max(sp_size, prev_nonws_size))
                    if gap_x >= gutter_thresh:
                        _flush_fragment()

                if is_horiz and sp_stripped and prev_nonws_x1 is not None and parts:
                    if needs_gap_space(parts[-1], txt, sp_x0 - prev_nonws_x1, prev_nonws_size, sp_size):
                        parts.append(" ")

                if sp_stripped:
                    prev_sp_sig = (sp_stripped, sp_x0, sp_y0)

                parts.append(txt)
                if sp_stripped:
                    n_ch = len(sp_stripped)
                    total_chars += n_ch
                    sizes.append(sp_size)
                    line_x0 = min(line_x0, sp_x0)
                    line_y0 = min(line_y0, sp_y0)
                    line_x1 = max(line_x1, sp_x1)
                    line_y1 = max(line_y1, sp_y1)
                    prev_nonws_x1 = sp_x1
                    prev_nonws_size = sp_size
                    flags = int(sp.get("flags", 0))
                    font_low = str(sp.get("font", "")).lower()
                    if (flags & 16) or ("bold" in font_low) or ("bd" in font_low) or font_low.endswith("b"):
                        bold_chars += n_ch

            _flush_fragment()

    if len(raw_fragments) <= 1:
        return raw_fragments

    # Line-level 4pt bold-shadow deduplication (horizontal lines, len >= 2, exact decoded NFC match)
    raw_fragments.sort(key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))
    deduped: list[dict[str, Any]] = []
    for frag in raw_fragments:
        ftxt = frag["text"].strip()
        is_shadow = False
        if len(ftxt) >= 2 and abs(frag["dir"][1]) <= 0.05:
            for prev in reversed(deduped):
                if frag["y0"] - prev["y0"] > 3.0:
                    break
                if (
                    abs(frag["y0"] - prev["y0"]) <= 2.0
                    and abs(frag["x0"] - prev["x0"]) <= 4.0
                    and prev["text"].strip() == ftxt
                ):
                    prev["is_bold"] = True
                    prev["x1"] = max(prev["x1"], frag["x1"])
                    is_shadow = True
                    break
        if not is_shadow:
            deduped.append(frag)

    # Merge short inline raised superscript and lowered subscript fragments (len <= 3,
    # font_size <= host["font_size"] - 1.5) against all non-consumed horizontal hosts
    # regardless of y0 sort order (raised superscripts have sup.y0 < host.y0) (FR-011).
    consumed: set[int] = set()
    cand_order = sorted(
        range(len(deduped)),
        key=lambda idx: (round(deduped[idx]["x0"], 1), round(deduped[idx]["y0"], 1)),
    )
    for i in cand_order:
        if i in consumed:
            continue
        frag = deduped[i]
        ftxt = frag["text"].strip()
        if len(ftxt) > 3 or abs(frag["dir"][1]) > 0.05:
            continue
        f_mid_y = (frag["y0"] + frag["y1"]) * 0.5
        best_host_idx: int | None = None
        best_score: tuple[float, float] | None = None
        for j, host in enumerate(deduped):
            if j == i or j in consumed:
                continue
            if abs(host["dir"][1]) > 0.05:
                continue
            if frag["font_size"] > host["font_size"] - 1.5:
                continue
            dx = frag["x0"] - host["x1"]
            max_dx = max(4.5, min(6.0, host["font_size"] * 0.35))
            if not (-2.0 <= dx <= max_dx):
                continue
            h_mid_y = (host["y0"] + host["y1"]) * 0.5
            v_tol = max(6.0, host["font_size"] * 0.70)
            v_pad = max(2.0, host["font_size"] * 0.20)
            vert_overlap = (frag["y1"] >= host["y0"] - v_pad) and (frag["y0"] <= host["y1"] + v_pad)
            if vert_overlap and abs(f_mid_y - h_mid_y) <= v_tol:
                score = (abs(dx), abs(f_mid_y - h_mid_y))
                if best_score is None or score < best_score:
                    best_score = score
                    best_host_idx = j
        if best_host_idx is not None:
            host = deduped[best_host_idx]
            host["text"] = normalize_nfc(host["text"] + ftxt)
            host["x1"] = max(host["x1"], frag["x1"])
            consumed.add(i)

    merged_frags = [frag for idx, frag in enumerate(deduped) if idx not in consumed]
    return merged_frags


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
    text_dict = page.get_text("dict", clip=padded, flags=TEXT_DICT_NO_IMAGES_FLAGS)
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            direction = line.get("dir", (1.0, 0.0))
            is_horiz = abs(float(direction[1])) <= 0.05
            line_parts: list[str] = []
            prev_x1: float | None = None
            prev_size: float = 0.0
            for sp in line.get("spans", []):
                decoded = decode_span_text(sp.get("text", ""), sp.get("font", ""))
                if not decoded:
                    continue
                sp_bbox = sp.get("bbox")
                sp_size = float(sp.get("size", 11.0))
                if (
                    is_horiz
                    and prev_x1 is not None
                    and sp_bbox is not None
                    and line_parts
                    and needs_gap_space(line_parts[-1], decoded, float(sp_bbox[0]) - prev_x1, prev_size, sp_size)
                ):
                    line_parts.append(" ")
                line_parts.append(decoded)
                if sp_bbox is not None and decoded.strip():
                    prev_x1 = float(sp_bbox[2])
                    prev_size = sp_size
            line_str = normalize_nfc("".join(line_parts)).strip()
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


_CURRENCY_PREFIX_END_RE = re.compile(r"(?:[$€£¥₫]|(?:us\$|usd|vnd|vnđ|eur))\s*$", re.IGNORECASE)
_DECIMAL_PREFIX_END_RE = re.compile(r"\d[.,]\s*$")
_PERCENT_OR_CURRENCY_TOK_RE = re.compile(r"^(?:%|đ|₫|vnd|vnđ|usd|eur|đồng)$", re.IGNORECASE)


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


def _split_toc_before_auxiliary(
    fragments: list[dict[str, Any]],
    page_num: int,
    page_height: float,
) -> tuple[list[dict[str, Any]], bool]:
    """Split a shared page containing main ToC lines above an auxiliary header
    (DANH MỤC HÌNH / DANH MỤC BẢNG / CHỈ MỤC / INDEX) so main ToC entries are kept (FR-010).
    """
    if not fragments:
        return fragments, False
    ordered = sorted(fragments, key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))
    aux_y0: float | None = None
    for f in ordered:
        if _INDEX_HEADER_RE.match(f["text"]):
            aux_y0 = float(f["y0"])
            break
    if aux_y0 is None:
        return fragments, False

    above = [f for f in fragments if float(f["y0"]) < aux_y0 - 2.0]
    if not above:
        return fragments, False

    has_toc_hdr_above = any(_TOC_HEADER_RE.match(f["text"]) for f in above)
    parsed_above = _parse_column_toc_lines(above, page_num, page_height)
    toc_lines_above = [ln for ln in parsed_above if ln.get("trailing_page") is not None]
    if (has_toc_hdr_above and len(toc_lines_above) >= 1) or len(toc_lines_above) >= 2:
        return above, True
    return fragments, False


def _split_column_fragments(
    fragments: list[dict[str, Any]],
    page_width: float,
) -> list[list[dict[str, Any]]]:
    """Detect 2-column layout via dynamic vertical gutter scan in [0.32W..0.68W]
    and reject 1-column right-aligned page-number layouts (right_page_token_ratio >= 0.70).
    """
    if len(fragments) < 6 or page_width <= 0:
        return [fragments]

    # Exclude full-width header lines when detecting column split
    body_frags = [f for f in fragments if not _TOC_HEADER_RE.match(f["text"])]
    if len(body_frags) < 6:
        return [fragments]

    lo_x = page_width * 0.32
    hi_x = page_width * 0.68
    center_x = page_width * 0.50
    max_span = max(1, int(0.15 * len(body_frags)))

    # Build candidate gutter positions: 2% width grid + midpoints of horizontal fragment gaps in [0.32W..0.68W]
    cand_xs: set[float] = {round(page_width * (0.32 + 0.02 * k), 2) for k in range(19)}
    x1s = sorted({float(f["x1"]) for f in body_frags if lo_x * 0.5 <= float(f["x1"]) <= hi_x})
    x0s = sorted({float(f["x0"]) for f in body_frags if lo_x <= float(f["x0"]) <= min(page_width, hi_x * 1.25)})
    for e_x in x1s:
        for s_x in x0s:
            if s_x > e_x + 4.0:
                gx = round((e_x + s_x) * 0.5, 2)
                if lo_x <= gx <= hi_x:
                    cand_xs.add(gx)
                break

    best_score: tuple[int, int, float] | None = None
    best_split: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None

    for gx in sorted(cand_xs):
        left = [f for f in body_frags if float(f["x1"]) <= gx + 8.0]
        left_ids = {id(f) for f in left}
        right = [f for f in body_frags if float(f["x0"]) >= gx - 8.0 and id(f) not in left_ids]
        spanning = [f for f in body_frags if float(f["x0"]) < gx - 10.0 and float(f["x1"]) > gx + 10.0]

        if len(left) < 3 or len(right) < 3 or len(spanning) > max_span:
            continue

        l_ys = [float(f["y0"]) for f in left]
        r_ys = [float(f["y0"]) for f in right]
        overlap_lo = max(min(l_ys), min(r_ys))
        overlap_hi = min(max(l_ys), max(r_ys))
        if overlap_hi <= overlap_lo + 10.0:
            continue

        # Reject 1-column right-aligned page-number rails AND within-column title->folio gaps
        right_page_token_ratio = (
            sum(1 for f in right if _extract_folio_token(f["text"], allow_leading_dot=True) is not None)
            / len(right)
        )
        min_r_x0 = min(float(f["x0"]) for f in right)
        imm_right = [f for f in right if float(f["x0"]) <= min_r_x0 + page_width * 0.12]
        imm_right_page_ratio = (
            sum(1 for f in imm_right if _extract_folio_token(f["text"], allow_leading_dot=True) is not None)
            / len(imm_right)
            if imm_right
            else 0.0
        )
        if right_page_token_ratio >= 0.70 or imm_right_page_ratio >= 0.70:
            continue

        score = (len(spanning), -min(len(left), len(right)), abs(gx - center_x))
        if best_score is None or score < best_score:
            best_score = score
            best_split = (left, right)

    if best_split is None:
        return [fragments]

    left_best, right_best = best_split
    return [left_best, right_best]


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
    if not filtered:
        return []
    filtered.sort(key=lambda f: (round(f["y0"], 1), round(f["x0"], 1)))

    col_min_x0 = min(float(f["x0"]) for f in filtered)
    col_max_x1 = max(float(f["x1"]) for f in filtered)
    col_span = max(1.0, col_max_x1 - col_min_x0)
    median_font_size = float(statistics.median([float(f["font_size"]) for f in filtered]))
    rail_tol = max(12.0, 0.55 * median_font_size)

    # Cluster into visual rows with font-scaled baseline tolerance
    rows: list[list[dict[str, Any]]] = []
    for frag in filtered:
        if rows:
            row_tol = max(4.5, min(float(frag["font_size"]), float(rows[-1][0]["font_size"])) * 0.28)
            if abs(frag["y0"] - rows[-1][0]["y0"]) <= row_tol:
                rows[-1].append(frag)
                continue
        rows.append([frag])

    # Detect right-aligned folio X rail across both multi-fragment rows AND right-half standalone folios (FR-001, FR-002)
    folio_x1s: list[float] = []
    for row in rows:
        if len(row) >= 2:
            row_sorted = sorted(row, key=lambda f: f["x0"])
            last = row_sorted[-1]
            prev = row_sorted[-2]
            tok = last["text"].strip()
            cleaned_tok = _extract_folio_token(tok, allow_leading_dot=True)
            has_leading_dot = cleaned_tok is not None and cleaned_tok != tok
            gap_r = float(last["x0"]) - float(prev["x1"])
            if (
                cleaned_tok is not None
                and gap_r >= 8.0
                and not _CURRENCY_PREFIX_END_RE.search(prev["text"])
                and not _DECIMAL_PREFIX_END_RE.search(prev["text"])
                and not _PERCENT_OR_CURRENCY_TOK_RE.match(tok)
                and not (has_leading_dot and gap_r < 20.0 and _BARE_DIGIT_END_RE.search(prev["text"]))
                and not _YEAR_RANGE_RE.search(f"{prev['text']} {cleaned_tok}")
            ):
                folio_x1s.append(round(float(last["x1"]), 1))
        elif len(row) == 1:
            only = row[0]
            if (
                float(only["x0"]) >= col_min_x0 + 0.45 * col_span
                and not _STANDALONE_LETTER_HEADER_RE.match(only["text"])
                and _extract_folio_token(only["text"], allow_leading_dot=True) is not None
            ):
                folio_x1s.append(round(float(only["x1"]), 1))

    rail_x1: float | None = None
    if len(folio_x1s) >= 2:
        best_cluster_x = max(folio_x1s, key=lambda x: sum(1 for o in folio_x1s if abs(o - x) <= rail_tol))
        cluster_hits = sum(1 for o in folio_x1s if abs(o - best_cluster_x) <= rail_tol)
        if cluster_hits >= 2:
            rail_x1 = best_cluster_x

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
            prev_txt = prev["text"].strip()
            cleaned_last_folio = _extract_folio_token(last_tok, allow_leading_dot=True)
            has_leading_dot = cleaned_last_folio is not None and cleaned_last_folio != last_tok
            on_rail = rail_x1 is not None and abs(float(last["x1"]) - rail_x1) <= rail_tol
            min_gap = 8.0 if on_rail else 14.0
            is_guarded_currency_or_decimal = (
                bool(_CURRENCY_PREFIX_END_RE.search(prev_txt))
                or bool(_DECIMAL_PREFIX_END_RE.search(prev_txt))
                or bool(_PERCENT_OR_CURRENCY_TOK_RE.match(last_tok))
                or (has_leading_dot and not on_rail and gap < 20.0 and bool(_BARE_DIGIT_END_RE.search(prev_txt)))
            )
            if (
                gap >= min_gap
                and cleaned_last_folio is not None
                and not is_guarded_currency_or_decimal
                and not _YEAR_RANGE_RE.search(f"{prev_txt} {last_tok}")
                and not _YEAR_RANGE_RE.search(f"{prev_txt} {cleaned_last_folio}")
            ):
                trailing_page = cleaned_last_folio
                title_parts = [f["text"] for f in row[:-1]]
            else:
                title_parts = [f["text"] for f in row]
        else:
            title_parts = [row[0]["text"]]

        joined = " ".join(title_parts).strip()

        # If trailing_page not already separated by column gap, check dot leaders / wide spaces / single-dot folio
        if trailing_page is None:
            m_lead = _LEADER_PAGE_SPLIT_RE.match(joined)
            if m_lead:
                cand_title = m_lead.group(1).strip()
                cand_page = m_lead.group(2).strip()
                if cand_title:
                    joined = cand_title
                    trailing_page = cand_page
            else:
                # Guard against bare year-range wrap lines and trailing currency/decimal tokens
                m_sp = _SPACED_PAGE_SPLIT_RE.match(joined)
                if m_sp and not _YEAR_RANGE_RE.search(joined):
                    cand_title = m_sp.group(1).strip()
                    cand_page = m_sp.group(2).strip()
                    if (
                        cand_title
                        and not _CURRENCY_PREFIX_END_RE.search(cand_title)
                        and not _DECIMAL_PREFIX_END_RE.search(cand_title)
                    ):
                        joined = cand_title
                        trailing_page = cand_page
                else:
                    m_dot = _SINGLE_DOT_PAGE_SPLIT_RE.match(joined)
                    if m_dot and not _YEAR_RANGE_RE.search(joined):
                        cand_title = m_dot.group(1).strip()
                        ws = m_dot.group(2)
                        cand_page = m_dot.group(3).strip()
                        narrow_ws_ok = (len(ws) >= 3) or (
                            cand_page.isdigit() and not _BARE_DIGIT_END_RE.search(cand_title)
                        )
                        if (
                            cand_title
                            and narrow_ws_ok
                            and not _CURRENCY_PREFIX_END_RE.search(cand_title)
                            and not _DECIMAL_PREFIX_END_RE.search(cand_title)
                        ):
                            joined = cand_title
                            trailing_page = cand_page

        cleaned = clean_title(joined)
        if not cleaned and trailing_page is None:
            if _extract_folio_token(joined, allow_leading_dot=True) is None:
                continue
            cleaned = joined.strip()

        row_x1 = max(float(f["x1"]) for f in row)
        row_min_y0 = min(float(f["y0"]) for f in row)
        row_max_y1 = max(float(f["y1"]) for f in row)
        raw_lines.append(
            {
                "page": page_num,
                "x0": round(row[0]["x0"], 2),
                "y0": round(row[0]["y0"], 2),
                "text": cleaned,
                "trailing_page": trailing_page,
                "font_size": row[0]["font_size"],
                "is_bold": row[0]["is_bold"],
                "_x1": round(row_x1, 2),
                "_y1": round(row_max_y1, 2),
                "_mid_y": 0.5 * (row_min_y0 + row_max_y1),
                "_single_frag": len(row) == 1,
            }
        )

    # Tilt-tolerant 1-to-1 greedy pairing of right-rail orphan folios with nearest unpaired title row (FR-002)
    orphan_folio_indices: dict[int, str] = {}
    for idx, ln in enumerate(raw_lines):
        if ln["trailing_page"] is not None or not ln["_single_frag"]:
            continue
        cleaned_folio = _extract_folio_token(ln["text"], allow_leading_dot=True)
        if cleaned_folio is None:
            continue
        f_sz = float(ln["font_size"])
        in_rail = (
            (abs(float(ln["_x1"]) - rail_x1) <= max(16.0, 0.65 * f_sz))
            if rail_x1 is not None
            else (float(ln["x0"]) >= col_min_x0 + 0.55 * col_span)
        )
        if in_rail and not (rail_x1 is None and _STANDALONE_LETTER_HEADER_RE.match(ln["text"])):
            orphan_folio_indices[idx] = cleaned_folio

    consumed_folio_indices: set[int] = set()
    if orphan_folio_indices:
        # Candidate tuples: (mid_y_delta, title_row_index, folio_row_index, cleaned_folio)
        pair_candidates: list[tuple[float, int, int, str]] = []
        for t_idx, t_ln in enumerate(raw_lines):
            if (
                t_ln["trailing_page"] is not None
                or t_idx in orphan_folio_indices
                or not t_ln["text"]
                or _STANDALONE_LETTER_HEADER_RE.match(t_ln["text"])
            ):
                continue
            t_x0 = float(t_ln["x0"])
            t_x1 = float(t_ln["_x1"])
            t_mid_y = float(t_ln["_mid_y"])
            t_sz = float(t_ln["font_size"])
            for f_idx, cleaned_folio in orphan_folio_indices.items():
                if f_idx == t_idx:
                    continue
                f_ln = raw_lines[f_idx]
                f_x0 = float(f_ln["x0"])
                if not (t_x1 <= f_x0 - 4.0 or t_x0 < f_x0 - 20.0):
                    continue
                f_mid_y = float(f_ln["_mid_y"])
                f_sz = float(f_ln["font_size"])
                tilt_tol = max(9.0, 0.55 * max(f_sz, t_sz))
                mid_y_delta = abs(f_mid_y - t_mid_y)
                if mid_y_delta <= tilt_tol:
                    pair_candidates.append((mid_y_delta, t_idx, f_idx, cleaned_folio))

        pair_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
        paired_titles: set[int] = set()
        for _delta, t_idx, f_idx, cleaned_folio in pair_candidates:
            if t_idx in paired_titles or f_idx in consumed_folio_indices:
                continue
            raw_lines[t_idx]["trailing_page"] = cleaned_folio
            paired_titles.add(t_idx)
            consumed_folio_indices.add(f_idx)

    paired_raw_lines = [ln for idx, ln in enumerate(raw_lines) if idx not in consumed_folio_indices]

    def _public_line(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "page": item["page"],
            "x0": item["x0"],
            "y0": item["y0"],
            "text": item["text"],
            "trailing_page": item["trailing_page"],
            "font_size": item["font_size"],
            "is_bold": item["is_bold"],
        }

    # Stitch wrapped multi-line titles with safe WrapStitchLineState guards (FR-003)
    stitched: list[dict[str, Any]] = []
    pending_buf: list[dict[str, Any]] = []

    for ln in paired_raw_lines:
        wrap_tol = max(28.0, float(ln["font_size"]) * 1.65)
        cleaned_orphan_tok = (
            _extract_folio_token(ln["text"], allow_leading_dot=True)
            if ln["trailing_page"] is None
            else None
        )
        f_sz = float(ln["font_size"])
        is_right_rail_folio_tok = (
            cleaned_orphan_tok is not None
            and ln["_single_frag"]
            and rail_x1 is not None
            and abs(float(ln["_x1"]) - rail_x1) <= max(16.0, 0.65 * f_sz)
        )
        is_standalone_letter_header = (
            ln["trailing_page"] is None
            and bool(_STANDALONE_LETTER_HEADER_RE.match(ln["text"]))
            and not is_right_rail_folio_tok
        )
        is_orphan_folio = (
            cleaned_orphan_tok is not None
            and not is_standalone_letter_header
        )
        starts_numbered_or_structural_item = _is_new_numbered_or_structural_item(ln["text"])

        if is_standalone_letter_header:
            if pending_buf:
                stitched.extend(_public_line(p) for p in pending_buf)
                pending_buf = []
            stitched.append(_public_line(ln))
            continue

        if is_orphan_folio:
            if pending_buf:
                stitched.extend(_public_line(p) for p in pending_buf)
                pending_buf = []
            continue

        if ln["trailing_page"] is None:
            # Flush pending_buf when distant OR when starting an independent numbered/structural item
            if pending_buf and (
                (ln["y0"] - pending_buf[-1]["y0"]) > wrap_tol
                or starts_numbered_or_structural_item
            ):
                stitched.extend(_public_line(p) for p in pending_buf)
                pending_buf = []
            pending_buf.append(ln)
        else:
            if pending_buf and starts_numbered_or_structural_item:
                stitched.extend(_public_line(p) for p in pending_buf)
                pending_buf = []
            if pending_buf and (ln["y0"] - pending_buf[-1]["y0"]) <= wrap_tol:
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
                    stitched.extend(_public_line(p) for p in pending_buf)
                    pending_buf = []
                stitched.append(_public_line(ln))

    if pending_buf:
        stitched.extend(_public_line(p) for p in pending_buf)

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
    """Tier 2: Scan front & back windows for printed ToC with mixed ToC+Index boundary
    splitting and contiguous seed-cluster expansion while excluding Index/References (FR-010).
    """
    page_count = doc.page_count
    front, back = _front_and_back_windows(page_count)
    scan_pages = sorted(set(front + back))
    midpoint = page_count / 2.0

    lines_by_page: dict[int, list[dict[str, Any]]] = {}
    excluded_index_pages: set[int] = set()

    def _inspect_toc_page(pnum: int) -> tuple[bool, bool, list[dict[str, Any]], int]:
        """Return (is_index_only, has_toc_header, lines_with_page, total_page_lines)."""
        page = doc[pnum - 1]
        frags = _extract_decoded_fragments(page)
        if not frags:
            return False, False, [], 0
        # Split shared ToC + auxiliary page (retaining main ToC lines above DANH MỤC HÌNH/INDEX)
        frags, was_split = _split_toc_before_auxiliary(frags, pnum, float(page.rect.height))
        if not was_split and _is_index_page(frags):
            return True, False, [], 0
        top_frags = sorted(frags, key=lambda f: f["y0"])[:6]
        has_toc_header = any(_TOC_HEADER_RE.match(f["text"]) for f in top_frags)
        columns = _split_column_fragments(frags, float(page.rect.width))
        page_lines: list[dict[str, Any]] = []
        for col in columns:
            page_lines.extend(_parse_column_toc_lines(col, pnum, float(page.rect.height)))
        lines_with_page = [ln for ln in page_lines if ln.get("trailing_page") is not None]
        return False, has_toc_header, lines_with_page, len(page_lines)

    in_toc_continuation = False
    last_toc_page = -1

    for pnum in scan_pages:
        if last_toc_page != -1 and pnum > last_toc_page + 1:
            in_toc_continuation = False

        is_idx, has_toc_header, lines_with_page, total_lines = _inspect_toc_page(pnum)
        if is_idx:
            excluded_index_pages.add(pnum)
            in_toc_continuation = False
            continue
        if total_lines == 0:
            in_toc_continuation = False
            continue

        is_toc = False
        if has_toc_header and len(lines_with_page) >= 1:
            is_toc = True
        elif in_toc_continuation and len(lines_with_page) >= 1 and _trailing_pages_look_monotonic(lines_with_page):
            is_toc = True
        elif len(lines_with_page) >= 4 and _trailing_pages_look_monotonic(lines_with_page):
            # Headerless ToC heuristic: majority of lines have trailing page numbers
            if len(lines_with_page) / max(1, total_lines) >= 0.55:
                is_toc = True

        if is_toc:
            lines_by_page[pnum] = lines_with_page
            in_toc_continuation = True
            last_toc_page = pnum
        else:
            in_toc_continuation = False

    # Contiguous ToC seed-cluster expansion (±1 adjacent pages around verified ToC pages)
    frontier = list(sorted(lines_by_page.keys()))
    checked_adj: set[int] = set(lines_by_page.keys()) | excluded_index_pages
    while frontier:
        seed = frontier.pop(0)
        for adj in (seed - 1, seed + 1):
            if adj < 1 or adj > page_count or adj in checked_adj:
                continue
            checked_adj.add(adj)
            is_idx, has_hdr, adj_lines, adj_total = _inspect_toc_page(adj)
            if is_idx:
                excluded_index_pages.add(adj)
                continue
            if (
                (has_hdr and len(adj_lines) >= 1)
                or (
                    len(adj_lines) >= 2
                    and _trailing_pages_look_monotonic(adj_lines)
                    and (len(adj_lines) / max(1, adj_total) >= 0.50)
                )
            ):
                lines_by_page[adj] = adj_lines
                frontier.append(adj)

    candidate_pages = sorted(lines_by_page.keys())
    all_lines: list[dict[str, Any]] = []
    for pnum in candidate_pages:
        all_lines.extend(lines_by_page[pnum])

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
        "excluded_index_pages": sorted(excluded_index_pages),
        "lines": all_lines,
    }


def _compute_crop_rect(page: pymupdf.Page, crop_box: tuple[float, float, float, float]) -> pymupdf.Rect:
    left, top, width, height = crop_box
    r = page.rect
    return pymupdf.Rect(
        r.x0 + left * r.width,
        r.y0 + top * r.height,
        min(r.x1, r.x0 + (left + width) * r.width),
        min(r.y1, r.y0 + (top + height) * r.height),
    )


def render_pages(
    doc: pymupdf.Document,
    pages_spec: str,
    out_dir: Path | str,
    *,
    mode: str = "single",
    dpi: int | None = None,
    crop: str | tuple[float, float, float, float] | None = None,
    fmt: str = "auto",
    jpeg_quality: int = 78,
    grid_cols: int = 2,
    grid_rows: int = 2,
) -> dict[str, Any]:
    """Render target PDF pages as opaque RGB dynamic grid contact sheets or single pages
    with native PyMuPDF JPEG/PNG encoding (0 Pillow dependency) and total_bytes reporting (FR-007, FR-008).
    """
    if mode not in ("single", "grid"):
        raise ValueError(f"Tham số --mode không hợp lệ ({mode!r}); cần 'single' hoặc 'grid'.")

    norm_fmt = str(fmt if fmt is not None else "auto").strip().lower()
    if norm_fmt == "jpg":
        norm_fmt = "jpeg"
    if norm_fmt not in ("auto", "jpeg", "png"):
        raise ValueError(f"Tham số --format không hợp lệ ({fmt!r}); cần 'auto', 'jpeg', 'jpg' hoặc 'png'.")

    if isinstance(jpeg_quality, bool) or not isinstance(jpeg_quality, int) or not (30 <= jpeg_quality <= 95):
        raise ValueError(f"Tham số --jpeg-quality phải là số nguyên trong đoạn 30..95 (nhận được {jpeg_quality!r}).")
    if isinstance(grid_cols, bool) or not isinstance(grid_cols, int) or not (1 <= grid_cols <= 4):
        raise ValueError(f"Tham số --grid-cols phải là số nguyên trong đoạn 1..4 (nhận được {grid_cols!r}).")
    if isinstance(grid_rows, bool) or not isinstance(grid_rows, int) or not (1 <= grid_rows <= 4):
        raise ValueError(f"Tham số --grid-rows phải là số nguyên trong đoạn 1..4 (nhận được {grid_rows!r}).")
    if dpi is not None and (isinstance(dpi, bool) or not isinstance(dpi, int) or not (36 <= dpi <= 600)):
        raise ValueError(f"Tham số --dpi phải là số nguyên trong đoạn 36..600 (nhận được {dpi!r}).")

    target_pages = parse_page_spec(pages_spec, doc.page_count)
    crop_box: tuple[float, float, float, float] | None = None
    if isinstance(crop, str):
        crop_box = parse_crop_spec(crop)
    elif crop is not None:
        crop_box = parse_crop_spec(",".join(str(v) for v in crop))

    if norm_fmt == "auto":
        resolved_fmt = "png" if (mode == "single" and len(target_pages) <= 6) else "jpeg"
    else:
        resolved_fmt = norm_fmt
    ext = ".jpg" if resolved_fmt == "jpeg" else ".png"

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    resolved_dpi = dpi if dpi is not None else (96 if mode == "grid" else 180)
    files_out: list[dict[str, Any]] = []
    total_bytes = 0

    def _encode_pixmap(pix: pymupdf.Pixmap) -> bytes:
        if resolved_fmt == "jpeg":
            return bytes(pix.tobytes("jpeg", jpg_quality=jpeg_quality))
        return bytes(pix.tobytes("png"))

    if mode == "single":
        for pnum in target_pages:
            page = doc[pnum - 1]
            clip_rect = _compute_crop_rect(page, crop_box) if crop_box is not None else None
            if clip_rect is not None:
                pix = page.get_pixmap(dpi=resolved_dpi, clip=clip_rect, alpha=False)
            else:
                pix = page.get_pixmap(dpi=resolved_dpi, alpha=False)
            raw_bytes = _encode_pixmap(pix)
            img_file = out_path / f"page_{pnum:04d}{ext}"
            img_file.write_bytes(raw_bytes)
            nbytes = len(raw_bytes)
            total_bytes += nbytes
            files_out.append(
                {
                    "path": str(img_file),
                    "pages": [pnum],
                    "dpi": resolved_dpi,
                    "width": pix.width,
                    "height": pix.height,
                    "format": resolved_fmt,
                    "bytes": nbytes,
                }
            )
    else:
        # Dynamic grid_cols x grid_rows contact sheet via PyMuPDF vector composition (0 Pillow dependency)
        batch_size = grid_cols * grid_rows
        for grid_idx in range(0, len(target_pages), batch_size):
            batch = target_pages[grid_idx : grid_idx + batch_size]
            ref_page = doc[batch[0] - 1]
            ref_rect = _compute_crop_rect(ref_page, crop_box) if crop_box is not None else ref_page.rect
            cell_w = ref_rect.width
            cell_h = ref_rect.height
            sheet_doc = pymupdf.open()
            try:
                sheet_page = sheet_doc.new_page(width=cell_w * grid_cols, height=cell_h * grid_rows)
                for slot_idx, pnum in enumerate(batch):
                    row = slot_idx // grid_cols
                    col = slot_idx % grid_cols
                    slot_rect = pymupdf.Rect(
                        col * cell_w,
                        row * cell_h,
                        (col + 1) * cell_w,
                        (row + 1) * cell_h,
                    )
                    if crop_box is not None:
                        p_clip = _compute_crop_rect(doc[pnum - 1], crop_box)
                        sheet_page.show_pdf_page(slot_rect, doc, pnum - 1, clip=p_clip)
                    else:
                        sheet_page.show_pdf_page(slot_rect, doc, pnum - 1)
                pix = sheet_page.get_pixmap(dpi=resolved_dpi, alpha=False)
            finally:
                sheet_doc.close()
            raw_bytes = _encode_pixmap(pix)
            sheet_num = (grid_idx // batch_size) + 1
            img_file = out_path / f"grid_{sheet_num:03d}_p{batch[0]:04d}-{batch[-1]:04d}{ext}"
            img_file.write_bytes(raw_bytes)
            nbytes = len(raw_bytes)
            total_bytes += nbytes
            files_out.append(
                {
                    "path": str(img_file),
                    "pages": batch,
                    "dpi": resolved_dpi,
                    "width": pix.width,
                    "height": pix.height,
                    "format": resolved_fmt,
                    "bytes": nbytes,
                }
            )

    return {
        "status": "OK",
        "mode": mode,
        "format": resolved_fmt,
        "jpeg_quality": jpeg_quality if resolved_fmt == "jpeg" else None,
        "grid_cols": grid_cols if mode == "grid" else None,
        "grid_rows": grid_rows if mode == "grid" else None,
        "dpi": resolved_dpi,
        "crop": list(crop_box) if crop_box is not None else None,
        "total_bytes": total_bytes,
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
        even_pages = [p for p in pages_only if (p & 1) == 0]
        odd_pages = [p for p in pages_only if (p & 1) == 1]
        for pnum, f_idx in occ_list:
            # 10-page sliding window via bisect (>= 3 occurrences within [pnum-9, pnum+9])
            in_10 = bisect_right(pages_only, pnum + 9) - bisect_left(pages_only, pnum - 9)
            # 14-page alternating parity window (recto/verso running headers)
            parity_pages = even_pages if (pnum & 1) == 0 else odd_pages
            in_14_parity = bisect_right(parity_pages, pnum + 13) - bisect_left(parity_pages, pnum - 13)
            if in_10 >= 3 or in_14_parity >= 3:
                to_strip.add((pnum, f_idx))
                stripped_patterns.add(key)

    return to_strip, stripped_patterns


_INLINE_PREFIX_PAGE_RE = re.compile(r"^\s*(\d{1,4})(?:\s*[|\-–—·•:]\s+|\s{2,})\S")
_INLINE_SUFFIX_PAGE_RE = re.compile(
    r"\S(?:\s*[|\-–—·•:]\s+|\s{2,})(?:(?:trang|page|tr\.?|p\.?)\s+)?(\d{1,4})\s*$",
    re.IGNORECASE,
)


def extract_inline_margin_page_number(text: str) -> int | None:
    """Extract a printed page number from a standalone or running-header prefix/suffix margin line,
    guarding against decimals (2.0) and 4-digit years (1900..2100) (FR-012).
    """
    s = (text or "").strip()
    if not s:
        return None

    m_stand = re.fullmatch(r"(?:(trang|page|tr\.?|p\.?)\s*)?(\d{1,4})", s, re.IGNORECASE)
    if m_stand:
        has_label = bool(m_stand.group(1))
        n = int(m_stand.group(2))
        if n < 1:
            return None
        if not has_label and 1900 <= n <= 2100:
            return None
        return n

    if not re.match(r"^\s*\d+[.,]\d+", s):
        m_pre = _INLINE_PREFIX_PAGE_RE.match(s)
        if m_pre:
            n = int(m_pre.group(1))
            if 1 <= n <= 9999 and not (1900 <= n <= 2100):
                return n

    if not re.search(r"\d+[.,]\d+\s*$", s) and not _YEAR_RANGE_RE.search(s):
        m_suf = _INLINE_SUFFIX_PAGE_RE.search(s)
        if m_suf:
            n = int(m_suf.group(1))
            if 1 <= n <= 9999 and not (1900 <= n <= 2100):
                return n

    return None


def _detect_printed_page_resets(
    page_frags: dict[int, tuple[float, list[dict[str, Any]]]],
) -> list[int]:
    """Detect physical pages where standalone or running-header inline printed page numbers
    reset back to 1 (concatenated docs) (FR-012).
    """
    printed_by_page: list[tuple[int, int]] = []
    for pnum in sorted(page_frags.keys()):
        page_h, frags = page_frags[pnum]
        top_cut = page_h * 0.12
        bot_cut = page_h * 0.88
        standalone_nums: list[int] = []
        inline_nums: list[int] = []
        for frag in frags:
            if frag["y0"] <= top_cut or frag["y1"] >= bot_cut:
                txt = frag["text"].strip()
                m = re.fullmatch(r"\s*(?:(trang|page|tr\.?|p\.?)\s*)?(\d{1,4})\s*", txt, re.IGNORECASE)
                if m:
                    has_label = bool(m.group(1))
                    val = int(m.group(2))
                    if val >= 1 and (has_label or not (1900 <= val <= 2100)):
                        standalone_nums.append(val)
                else:
                    inl = extract_inline_margin_page_number(txt)
                    if inl is not None:
                        inline_nums.append(inl)
        if standalone_nums:
            printed_by_page.append((pnum, standalone_nums[-1]))
        elif inline_nums:
            printed_by_page.append((pnum, inline_nums[-1]))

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
        non_chrome_horiz = [
            (fi, fr)
            for fi, fr in indexed
            if (pnum, fi) not in chrome_positions and abs(fr["dir"][1]) <= 0.05
        ]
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

            # Same-baseline multi-column table peer count & em-based vertical whitespace (FR-011)
            peer_count = sum(
                1
                for oi, ofr in non_chrome_horiz
                if oi != f_idx
                and abs(ofr["y0"] - frag["y0"]) <= 3.0
                and max(frag["x0"] - ofr["x1"], ofr["x0"] - frag["x1"]) >= 18.0
            )
            if peer_count >= 2 and pattern is None and size_ratio < 1.45:
                continue

            prev_ys = [ofr["y1"] for oi, ofr in non_chrome_horiz if oi != f_idx and ofr["y1"] <= frag["y0"] + 1.0]
            prev_y1 = max(prev_ys) if prev_ys else 0.0
            before_em = (frag["y0"] - prev_y1) / max(1.0, fsize) if prev_y1 > 0.0 else 2.0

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
                and (
                    pattern is not None
                    or fsize >= local_modal + 0.4
                    or (peer_count == 0 and before_em >= 0.45 and not is_sentence_prose and len(text) <= 80)
                )
            )
            if not (is_larger or is_bold_heading):
                continue

            # Reject trailing comma/semicolon prose fragments
            if text.endswith((",", ";")):
                continue

            cand_obj = {
                "page": pnum,
                "y0": round(frag["y0"], 2),
                "y1": round(frag["y1"], 2),
                "text": text,
                "font_size": round(fsize, 1),
                "is_bold": is_bold,
                "size_ratio": size_ratio,
                "pattern_hint": pattern,
                "_joined_2line": False,
            }

            # Join compatible 2-line wrapped body headings on the same page (FR-011)
            if raw_candidates:
                prev_c = raw_candidates[-1]
                dy_gap = cand_obj["y0"] - prev_c["y1"]
                if (
                    prev_c["page"] == cand_obj["page"]
                    and not prev_c["_joined_2line"]
                    and -2.0 <= dy_gap <= 1.2 * prev_c["font_size"]
                    and abs(prev_c["font_size"] - cand_obj["font_size"]) <= 0.5
                    and prev_c["is_bold"] == cand_obj["is_bold"]
                    and cand_obj["pattern_hint"] is None
                    and not prev_c["text"].endswith((".", "!", "?"))
                    and len(prev_c["text"]) + 1 + len(cand_obj["text"]) <= 180
                ):
                    prev_c["text"] = clean_title(f"{prev_c['text']} {cand_obj['text']}")
                    prev_c["y1"] = cand_obj["y1"]
                    prev_c["_joined_2line"] = True
                    continue

            raw_candidates.append(cand_obj)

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
    existing_toc = audit_existing_toc(doc, page_mode=page_mode)
    existing_toc_review_required = bool(
        existing_toc["count"] > 0
        and (
            existing_toc["status"] in ("degraded", "flat")
            or len(existing_toc.get("ux_flags", [])) > 0
        )
    )
    existing_toc_action = (
        "inspect_existing_toc_first"
        if (existing_toc["count"] > 0 and existing_toc["status"] in ("healthy", "degraded", "flat"))
        else "none"
    )
    text_health = assess_text_layer_health(doc)
    page_labels = get_page_labels_safe(doc)
    page_sizes = summarize_page_sizes(doc)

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
            "page_sizes": page_sizes,
            "toc_links_tier1": toc_links_tier1,
            "printed_toc_tier2": printed_toc_tier2,
            "body_headings_tier3": body_headings_tier3,
            "chunk_plan": None,
            "recommended_tier": recommended_tier,
            "visual_toc_check_required": False,
            "next_action": "follow_recommended_tier",
            "existing_toc_review_required": existing_toc_review_required,
            "existing_toc_action": existing_toc_action,
            "full_visual_sweep_required": False,
            "ocr_verification_required": bool(text_health.get("is_ocr_layered", False)),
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
    full_visual_sweep_required = bool(
        classification in ("scanned_image_only", "hybrid_fake_ocr") and page_count > 300
    )
    next_action = (
        "render_grid_check_visual_toc_before_ocr"
        if visual_toc_check_required
        else "follow_recommended_tier"
    )

    ocr_verification_required = bool(text_health.get("is_ocr_layered", False))

    # Strict 1-shot eligibility at probe time (NEVER true for body_headings/chunked/scanned/ocr_layered)
    one_shot_eligible = bool(
        recommended_tier in ("link_goto", "printed_toc")
        and chunk_plan is None
        and not signature_audit["has_signature"]
        and encryption_audit.get("can_modify", False)
        and existing_toc["status"] in ("empty", "broken")
        and not ocr_verification_required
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
        "page_sizes": page_sizes,
        "toc_links_tier1": toc_links_tier1,
        "printed_toc_tier2": printed_toc_tier2,
        "body_headings_tier3": body_headings_tier3,
        "chunk_plan": chunk_plan,
        "recommended_tier": recommended_tier,
        "visual_toc_check_required": visual_toc_check_required,
        "next_action": next_action,
        "existing_toc_review_required": existing_toc_review_required,
        "existing_toc_action": existing_toc_action,
        "full_visual_sweep_required": full_visual_sweep_required,
        "ocr_verification_required": ocr_verification_required,
        "one_shot_eligible": one_shot_eligible,
    }
