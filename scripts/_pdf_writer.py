"""Atomic PDF bookmark writer, safe /PageMode setter, backup handler,
WinError 32 guard, and mandatory PyMuPDF round-trip verifier.

Implements VerificationReceipt per specs/001-auto-pdf-bookmark/data-model.md
and contracts/outline-schema.json.
"""

from __future__ import annotations

import copy
import hashlib
import math
import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Sequence

import pymupdf

from _pdf_probe import audit_signatures, get_page_labels_safe, get_page_mode, parse_roman
from _toc_sanitizer import (
    VALID_ORDERINGS,
    is_non_default_bookmark_color,
    normalize_bookmark_color,
    sanitize_entries,
    validate_outline_document,
)
from _vn_encoding import (
    _is_transient_file_lock_error,
    atomic_replace_with_retry,
    unlink_with_retry,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _paths_same_file(a: Path, b: Path) -> bool:
    """Case-insensitive (on Windows) resolved path identity comparison."""
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def _is_pdf_encrypted_file(pdf_path: Path) -> bool:
    """Return True if a saved PDF file on disk retains PDF encryption (/Encrypt or needs_pass)."""
    try:
        with pymupdf.open(str(pdf_path)) as chk:
            has_enc_xref = False
            try:
                has_enc_xref = chk.xref_get_key(-1, "Encrypt")[0] != "null"
            except Exception:
                has_enc_xref = False
            meta_enc = bool((chk.metadata or {}).get("encryption"))
            return bool(chk.is_encrypted or chk.needs_pass or has_enc_xref or meta_enc)
    except Exception:
        return False


def resolve_collapse_level(
    collapse_level: str | int | None,
    toc_list: Sequence[Sequence[Any]],
) -> int:
    """Resolve effective PyMuPDF set_toc(collapse=...) level (0=expanded all, 1..10=collapse depth).

    Under 'auto' (default): returns 1 iff len(toc_list) > 25 and max_depth >= 2, else 0 (FR-004).
    """
    if collapse_level is None or (isinstance(collapse_level, str) and collapse_level.strip().lower() == "auto"):
        max_depth = max((int(item[0]) for item in toc_list), default=0)
        return 1 if (len(toc_list) > 25 and max_depth >= 2) else 0

    if isinstance(collapse_level, bool):
        raise ValueError("Tham số --collapse-level phải là 'auto' hoặc số nguyên từ 0 đến 10.")

    try:
        parsed = int(str(collapse_level).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Tham số --collapse-level không hợp lệ ({collapse_level!r}); cần 'auto' hoặc số nguyên 0..10."
        ) from exc

    if not (0 <= parsed <= 10):
        raise ValueError(
            f"Tham số --collapse-level phải nằm trong đoạn 0..10 (nhận được {parsed})."
        )
    return parsed


_RECAL_BARE_DELTA_RE = re.compile(r"^([+-]?\d+)$")
_RECAL_SEG_DELTA_RE = re.compile(r"^(arabic|roman|all):([+-]?\d+)$", re.IGNORECASE)
_RECAL_SEG_AT_RE = re.compile(r"^(arabic|roman)=@([+-]?\d+)$", re.IGNORECASE)


def recalibrate_outline_pages(
    outline_doc: dict[str, Any],
    spec: str,
    page_count: int,
) -> dict[str, Any]:
    """Recalculate physical pages in 1 turn by segment without mutating titles or levels (FR-015).

    Supported comma-separated tokens:
    - Bare delta (`+2`, `-3`): shifts Arabic `printed_page` entries when any `printed_page`
      exists, or shifts all entries when none carry `printed_page`.
    - Segment delta (`arabic:+2`, `roman:-1`, `all:+3`): shifts matching segment.
    - Direct printed-page offset (`arabic=@4`, `roman=@0`): recomputes `page = parsed_printed + N`
      directly from `BookmarkNode.printed_page`.
    """
    if not isinstance(outline_doc, dict) or not isinstance(outline_doc.get("entries"), list) or not outline_doc["entries"]:
        raise ValueError("Tài liệu outline.json không hợp lệ để dịch lại độ lệch trang.")
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("Tham số --recalibrate-offset không được rỗng.")

    for idx, entry in enumerate(outline_doc["entries"]):
        if not isinstance(entry, dict):
            raise ValueError(f"Mục entries[{idx}] trong outline.json phải là đối tượng JSON hợp lệ.")
        page_val = entry.get("page")
        if isinstance(page_val, bool) or not isinstance(page_val, int) or page_val < 1:
            raise ValueError(
                f"Mục entries[{idx}].page trong outline.json phải là số nguyên >= 1 (không phải boolean)."
            )
        title_val = entry.get("title")
        if not isinstance(title_val, str) or not title_val.strip():
            raise ValueError(f"Mục entries[{idx}].title trong outline.json phải là chuỗi không rỗng.")
        level_val = entry.get("level")
        if isinstance(level_val, bool) or not isinstance(level_val, int) or not (1 <= level_val <= 10):
            raise ValueError(
                f"Mục entries[{idx}].level trong outline.json phải là số nguyên trong đoạn 1..10 (không phải boolean)."
            )
        pp_val = entry.get("printed_page")
        if pp_val is not None and not isinstance(pp_val, str):
            raise ValueError(f"Mục entries[{idx}].printed_page trong outline.json phải là chuỗi hoặc null.")

    raw_tokens = [t.strip() for t in spec.split(",")]
    if any(not t for t in raw_tokens):
        raise ValueError(f"Tham số --recalibrate-offset chứa phần tử rỗng không hợp lệ: {spec!r}")

    rules: list[tuple[str, str | None, int]] = []
    for tok in raw_tokens:
        m_bare = _RECAL_BARE_DELTA_RE.fullmatch(tok)
        if m_bare:
            rules.append(("bare_delta", None, int(m_bare.group(1))))
            continue
        m_seg = _RECAL_SEG_DELTA_RE.fullmatch(tok)
        if m_seg:
            rules.append(("seg_delta", m_seg.group(1).lower(), int(m_seg.group(2))))
            continue
        m_at = _RECAL_SEG_AT_RE.fullmatch(tok)
        if m_at:
            rules.append(("seg_at", m_at.group(1).lower(), int(m_at.group(2))))
            continue
        raise ValueError(
            f"Cú pháp --recalibrate-offset không hợp lệ ({tok!r}). "
            "Hỗ trợ: '±N', '(arabic|roman|all):±N', hoặc '(arabic|roman)=@N'."
        )

    updated = copy.deepcopy(outline_doc)
    entries = updated["entries"]
    has_any_printed = any(
        isinstance(e, dict) and isinstance(e.get("printed_page"), str) and e["printed_page"].strip()
        for e in entries
    )

    for rule_kind, seg, val in rules:
        matched_count = 0
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            pp_raw = entry.get("printed_page")
            pp = str(pp_raw).strip() if isinstance(pp_raw, str) else ""
            is_arabic = pp.isdigit()
            arabic_num = int(pp) if is_arabic else None
            roman_num = parse_roman(pp) if (pp and not is_arabic) else None

            if rule_kind == "bare_delta":
                if (not has_any_printed) or is_arabic:
                    entry["page"] = int(entry["page"]) + val
                    matched_count += 1
            elif rule_kind == "seg_delta":
                if seg == "all":
                    entry["page"] = int(entry["page"]) + val
                    matched_count += 1
                elif seg == "arabic" and is_arabic:
                    entry["page"] = int(entry["page"]) + val
                    matched_count += 1
                elif seg == "roman" and roman_num is not None:
                    entry["page"] = int(entry["page"]) + val
                    matched_count += 1
            elif rule_kind == "seg_at":
                if seg == "arabic" and arabic_num is not None:
                    entry["page"] = arabic_num + val
                    matched_count += 1
                elif seg == "roman" and roman_num is not None:
                    entry["page"] = roman_num + val
                    matched_count += 1

        if rule_kind == "seg_at" and matched_count == 0:
            raise ValueError(
                f"Không tìm thấy mục nào có printed_page thuộc phân đoạn '{seg}' để tính lại độ lệch (@{val})."
            )

    for orig, entry in zip(outline_doc["entries"], entries):
        if not isinstance(entry, dict):
            continue
        new_pg = int(entry["page"])
        if not (1 <= new_pg <= page_count):
            raise ValueError(
                f"Mục '{entry.get('title', '')}' sau khi dịch độ lệch có trang vật lý {new_pg} "
                f"nằm ngoài phạm vi hợp lệ 1..{page_count}."
            )
        # Invariant: recalibration NEVER alters title or level
        entry["title"] = orig["title"]
        entry["level"] = orig["level"]

    return updated


def _capture_document_integrity_snapshot(doc: pymupdf.Document) -> dict[str, Any]:
    """Capture 100% all-pages decoded content-stream and structural facet snapshot (FR-005)."""
    page_labels = get_page_labels_safe(doc)

    embfiles: dict[str, str] = {}
    try:
        for name in sorted(doc.embfile_names()):
            data = doc.embfile_get(name)
            embfiles[str(name)] = hashlib.sha256(data or b"").hexdigest()
    except Exception:
        embfiles = {}

    has_enc_xref = False
    try:
        has_enc_xref = doc.xref_get_key(-1, "Encrypt")[0] != "null"
    except Exception:
        has_enc_xref = False
    meta_enc = bool((doc.metadata or {}).get("encryption"))
    # NEVER access doc.needs_pass on an already-authenticated document: in PyMuPDF 2.3
    # pdf_needs_password() clobbers the active AES-256 crypt state before PDF_ENCRYPT_KEEP save.
    encrypted = bool(doc.is_encrypted or has_enc_xref or meta_enc)

    pages: list[dict[str, Any]] = []
    for idx in range(doc.page_count):
        page = doc[idx]
        dec_bytes = page.read_contents() or b""
        stream_dec_sha256 = hashlib.sha256(dec_bytes).hexdigest()

        raw_hashes: list[str] = []
        for cxref in page.get_contents() or []:
            try:
                raw_bytes = doc.xref_stream_raw(cxref) or b""
            except Exception:
                raw_bytes = b""
            raw_hashes.append(hashlib.sha256(raw_bytes).hexdigest())

        geom = (
            tuple(round(float(v), 2) for v in page.rect),
            tuple(round(float(v), 2) for v in page.mediabox),
            tuple(round(float(v), 2) for v in page.cropbox),
            int(page.rotation),
        )

        links_sig: list[tuple[Any, ...]] = []
        try:
            for lk in page.get_links() or []:
                rect_obj = lk.get("from")
                rect_t = tuple(round(float(v), 2) for v in rect_obj) if rect_obj is not None else ()
                pg_val = int(lk["page"]) if isinstance(lk.get("page"), int) else -1
                links_sig.append(
                    (
                        int(lk.get("kind", 0)),
                        pg_val,
                        str(lk.get("uri") or ""),
                        rect_t,
                    )
                )
        except Exception:
            pass
        links_sig.sort()

        widgets_sig: list[tuple[str, int]] = []
        try:
            for w in page.widgets() or []:
                widgets_sig.append(
                    (
                        str(getattr(w, "field_name", "") or ""),
                        int(getattr(w, "field_type", 0) or 0),
                    )
                )
        except Exception:
            pass
        widgets_sig.sort()

        pages.append(
            {
                "stream_dec_sha256": stream_dec_sha256,
                "stream_raw_sha256s": tuple(raw_hashes),
                "geom": geom,
                "links": links_sig,
                "widgets": widgets_sig,
            }
        )

    return {
        "page_count": doc.page_count,
        "page_labels": page_labels,
        "embfiles": embfiles,
        "encrypted": encrypted,
        "pages": pages,
    }


def _compare_integrity_snapshots(
    pre: dict[str, Any],
    post: dict[str, Any],
    *,
    expect_encrypted: bool,
) -> tuple[bool, str, list[str]]:
    """Compare pre-save vs post-save 100% all-pages snapshots.

    Returns (content_integrity_valid, integrity_status, diff_messages).
    """
    diffs: list[str] = []
    if pre["page_count"] != post["page_count"]:
        diffs.append(f"Số trang thay đổi ({pre['page_count']} -> {post['page_count']}).")
    if pre["page_labels"] != post["page_labels"]:
        diffs.append("Nhãn đánh số trang (/PageLabels) thay đổi sau khi ghi.")
    if pre["embfiles"] != post["embfiles"]:
        diffs.append("Tệp đính kèm nhúng (embfiles) thay đổi sau khi ghi.")
    if bool(post["encrypted"]) != bool(expect_encrypted):
        diffs.append(
            f"Trạng thái mã hóa không khớp kỳ vọng (kỳ vọng encrypted={expect_encrypted}, thực tế {post['encrypted']})."
        )

    all_raw_identical = True
    n_pages = min(len(pre["pages"]), len(post["pages"]))
    for idx in range(n_pages):
        p_pre = pre["pages"][idx]
        p_post = post["pages"][idx]
        pnum = idx + 1
        if p_pre["stream_dec_sha256"] != p_post["stream_dec_sha256"]:
            diffs.append(f"Luồng nội dung giải nén (stream_dec) trang {pnum} bị sai khác.")
        if p_pre["geom"] != p_post["geom"]:
            diffs.append(f"Khung hình học/góc xoay trang {pnum} bị sai khác.")
        if p_pre["links"] != p_post["links"]:
            diffs.append(f"Liên kết nội bộ/ngoài trên trang {pnum} bị sai khác.")
        if p_pre["widgets"] != p_post["widgets"]:
            diffs.append(f"Trường biểu mẫu (widgets) trên trang {pnum} bị sai khác.")
        if p_pre["stream_raw_sha256s"] != p_post["stream_raw_sha256s"]:
            all_raw_identical = False

    if diffs:
        return False, "CONTENT_DIFF", diffs
    return True, ("IDENTICAL" if all_raw_identical else "RECOMPRESSED"), []


def resolve_output_path(
    source_pdf: Path,
    *,
    out_arg: str | None,
    in_place: bool,
    if_exists: str,
    protected_paths: Sequence[Path] = (),
) -> tuple[Path | None, str | None]:
    """Compute target output PDF path honoring --out, --in-place, --if-exists, and protected_paths."""
    if in_place:
        return source_pdf, None

    if out_arg:
        candidate = Path(out_arg)
        if _paths_same_file(candidate, source_pdf):
            return (
                None,
                "Đường dẫn --out trùng với tệp nguồn --pdf khi không truyền --in-place. "
                "Bắt buộc dùng --in-place (tự động tạo bản sao lưu kiểm chứng .bak.pdf) nếu muốn ghi đè tệp gốc.",
            )
    else:
        candidate = source_pdf.with_name(f"{source_pdf.stem}_bookmarked.pdf")

    for prot in protected_paths:
        if _paths_same_file(candidate, Path(prot)):
            return (
                None,
                f"Đường dẫn đầu ra '{candidate}' trùng với tệp được bảo vệ '{Path(prot).name}' (outline/sao lưu). "
                "Vui lòng chọn đường dẫn đầu ra khác.",
            )

    if not candidate.exists():
        return candidate, None

    if if_exists == "overwrite":
        return candidate, None
    if if_exists == "error":
        return None, f"Tệp đích đã tồn tại (chế độ --if-exists error): {candidate}"

    # Default 'suffix': non-clobbering <stem>_bookmarked_2.pdf, _3.pdf, ...
    base_stem = candidate.stem
    suffix_ext = candidate.suffix or ".pdf"
    idx = 2
    while True:
        alt = candidate.with_name(f"{base_stem}_{idx}{suffix_ext}")
        if not alt.exists() and not any(_paths_same_file(alt, Path(p)) for p in protected_paths):
            return alt, None
        idx += 1


def _extract_toc_entry_styles(dest: dict[str, Any]) -> dict[str, Any]:
    """Extract compact non-default italic/bold/color styling from a PyMuPDF TOC dest dict."""
    styles: dict[str, Any] = {}
    if dest.get("italic") is True:
        styles["italic"] = True
    if dest.get("bold") is True:
        styles["bold"] = True
    raw_color = dest.get("color")
    if is_non_default_bookmark_color(raw_color):
        styles["color"] = [round(float(c), 4) for c in raw_color]
    return styles


def _colors_equivalent(actual_color: Any, expected_color: Any, *, tol: float = 1e-3) -> bool:
    """Compare read-back vs expected bookmark RGB color within tol, treating absent and black as equal."""

    def _to_rgb(val: Any) -> tuple[float, float, float] | None:
        if val is None:
            return (0.0, 0.0, 0.0)
        if isinstance(val, str):
            try:
                norm = normalize_bookmark_color(val)
            except ValueError:
                return None
            return (norm[0], norm[1], norm[2]) if norm is not None else (0.0, 0.0, 0.0)
        if isinstance(val, (list, tuple)) and len(val) == 3:
            try:
                vals = (float(val[0]), float(val[1]), float(val[2]))
            except (TypeError, ValueError):
                return None
            if any(not math.isfinite(v) for v in vals):
                return None
            return vals
        return None

    act_rgb = _to_rgb(actual_color)
    exp_rgb = _to_rgb(expected_color)
    if act_rgb is None or exp_rgb is None:
        return False
    return all(abs(a - e) <= tol for a, e in zip(act_rgb, exp_rgb))


def _merge_outline_entries(
    existing_toc: list[list[Any]],
    new_entries: list[dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    """Combine existing outline with new entries per --mode replace|merge|append,
    preserving pre-existing italic, bold, and non-default color styling.
    """
    if mode == "replace" or not existing_toc:
        return new_entries

    existing_nodes: list[dict[str, Any]] = []
    for item in existing_toc:
        node: dict[str, Any] = {
            "level": int(item[0]),
            "title": str(item[1]),
            "page": int(item[2]),
        }
        if len(item) >= 4 and isinstance(item[3], dict):
            node.update(_extract_toc_entry_styles(item[3]))
        existing_nodes.append(node)

    if mode == "append":
        return existing_nodes + new_entries

    # mode == "merge": interleave by physical page ascending, deduplicating same (title, page)
    combined = list(existing_nodes)
    seen = {(n["title"].strip().lower(), n["page"]) for n in combined}
    for n in new_entries:
        key = (n["title"].strip().lower(), n["page"])
        if key not in seen:
            combined.append(n)
            seen.add(key)
    combined.sort(key=lambda n: (n["page"], n["level"]))
    return combined


def verify_written_pdf(
    output_pdf: Path,
    *,
    source_pdf: Path,
    source_sha256_before: str,
    in_place: bool,
    backup_pdf: Path | None,
    page_count_before: int,
    expected_toc: list[list[Any]],
    sanitizer_adjustments: int,
    warnings: list[str],
    password: str | None = None,
    expect_encrypted: bool = False,
    pre_snapshot: dict[str, Any] | None = None,
    collapse_level_applied: int | None = None,
    hierarchy_warnings: Sequence[str] = (),
) -> tuple[dict[str, Any], bool]:
    """Perform mandatory immediate round-trip verification via pymupdf.open(), including
    100% all-pages decoded content-stream and structural facet preservation (FR-005).
    """
    source_untouched = (not in_place) and (_sha256_file(source_pdf) == source_sha256_before)

    def _unreadable_error(message: str) -> tuple[dict[str, Any], bool]:
        return (
            {
                "status": "ERROR",
                "error_code": "VERIFICATION_FAILED",
                "exit_code": 6,
                "message": message,
                "details": {
                    "source_pdf": str(source_pdf.resolve()),
                    "output_pdf": str(output_pdf.resolve()),
                    "backup_pdf": str(backup_pdf.resolve()) if backup_pdf else None,
                    "source_untouched": source_untouched,
                    "page_count_before": page_count_before,
                    "expected_bookmark_count": len(expected_toc),
                    "warnings": list(warnings),
                },
            },
            False,
        )

    # Fallback lazy pre-snapshot when verify_written_pdf is called standalone in unit tests
    baseline_snapshot = pre_snapshot
    if baseline_snapshot is None and source_pdf.is_file() and not in_place:
        try:
            with pymupdf.open(str(source_pdf)) as sdoc:
                if sdoc.needs_pass and password is not None:
                    sdoc.authenticate(password)
                baseline_snapshot = _capture_document_integrity_snapshot(sdoc)
        except Exception:
            baseline_snapshot = None

    try:
        out_doc = pymupdf.open(str(output_pdf))
    except Exception as exc:
        return _unreadable_error(f"Không thể mở lại tệp đầu ra để kiểm chứng: {exc}")

    try:
        has_enc_xref = False
        try:
            has_enc_xref = out_doc.xref_get_key(-1, "Encrypt")[0] != "null"
        except Exception:
            has_enc_xref = False
        meta_enc = bool((out_doc.metadata or {}).get("encryption"))
        out_is_encrypted = bool(out_doc.is_encrypted or out_doc.needs_pass or has_enc_xref or meta_enc)

        if out_doc.needs_pass:
            if password is None or not bool(out_doc.authenticate(password)):
                return _unreadable_error(
                    "Không thể xác thực lại tệp PDF đầu ra đã mã hóa trong bước kiểm chứng đọc lại."
                )

        page_count_after = out_doc.page_count
        if page_count_after < 1:
            return _unreadable_error(
                f"Tệp PDF đầu ra không có trang hợp lệ sau khi ghi (page_count_after={page_count_after})."
            )
        readback_full = out_doc.get_toc(simple=False) or []
        page_mode_applied = get_page_mode(out_doc)
        post_snapshot = _capture_document_integrity_snapshot(out_doc)
    except Exception as exc:
        return _unreadable_error(f"Lỗi đọc cấu trúc tệp đầu ra trong bước kiểm chứng: {exc}")
    finally:
        out_doc.close()

    actual_count = len(readback_full)
    expected_count = len(expected_toc)
    max_depth = max((int(item[0]) for item in readback_full), default=0)

    nfc_clean = True
    bounds_valid = True
    zoom_inherit_valid = True
    exact_match = actual_count == expected_count
    styles_preserved = actual_count == expected_count
    styled_bookmark_count = 0

    for idx, item in enumerate(readback_full):
        lvl = int(item[0])
        title = str(item[1])
        pg = int(item[2])
        dest = item[3] if len(item) >= 4 and isinstance(item[3], dict) else {}

        if not unicodedata.is_normalized("NFC", title):
            nfc_clean = False
        if not (1 <= pg <= page_count_after):
            bounds_valid = False
        if float(dest.get("zoom", 0.0)) != 0.0:
            zoom_inherit_valid = False

        act_italic = bool(dest.get("italic", False))
        act_bold = bool(dest.get("bold", False))
        act_color = dest.get("color")
        if act_italic or act_bold or is_non_default_bookmark_color(act_color):
            styled_bookmark_count += 1

        if idx < expected_count:
            exp_item = expected_toc[idx]
            exp_lvl, exp_title, exp_pg = int(exp_item[0]), str(exp_item[1]), int(exp_item[2])
            if (lvl, title, pg) != (exp_lvl, exp_title, exp_pg):
                exact_match = False
            exp_dest = exp_item[3] if len(exp_item) >= 4 and isinstance(exp_item[3], dict) else {}
            exp_italic = bool(exp_dest.get("italic", False))
            exp_bold = bool(exp_dest.get("bold", False))
            exp_color = exp_dest.get("color")
            if (
                act_italic != exp_italic
                or act_bold != exp_bold
                or not _colors_equivalent(act_color, exp_color, tol=1e-3)
            ):
                styles_preserved = False

    encryption_preserved = (not expect_encrypted) or out_is_encrypted
    if baseline_snapshot is not None:
        content_integrity_valid, integrity_status, integrity_diffs = _compare_integrity_snapshots(
            baseline_snapshot,
            post_snapshot,
            expect_encrypted=expect_encrypted,
        )
    else:
        content_integrity_valid = False
        integrity_status = "CONTENT_DIFF"
        integrity_diffs = ["Thiếu ảnh chụp đối chiếu toàn vẹn nội dung trước khi ghi."]

    passed = (
        page_count_after == page_count_before
        and exact_match
        and nfc_clean
        and bounds_valid
        and zoom_inherit_valid
        and styles_preserved
        and encryption_preserved
        and content_integrity_valid
        and integrity_status in ("IDENTICAL", "RECOMPRESSED")
        and (source_untouched or in_place)
    )

    h_warns = list(hierarchy_warnings)
    out_warnings = list(warnings)
    for hw in h_warns:
        if hw not in out_warnings:
            out_warnings.append(hw)
    if not passed:
        if page_count_after != page_count_before:
            out_warnings.append(f"Số trang thay đổi sau ghi ({page_count_before} -> {page_count_after}).")
        if not exact_match:
            out_warnings.append(f"Cây bookmark đọc lại không khớp (kỳ vọng {expected_count}, thực tế {actual_count}).")
        if not nfc_clean:
            out_warnings.append("Phát hiện tiêu đề bookmark đọc lại không đạt chuẩn Unicode NFC.")
        if not bounds_valid:
            out_warnings.append("Phát hiện đích trang ngoài phạm vi hợp lệ.")
        if not zoom_inherit_valid:
            out_warnings.append("Phát hiện đích trang không có zoom == 0.")
        if not styles_preserved:
            out_warnings.append("Phát hiện sai lệch hoặc thất thoát thuộc tính kiểu chữ/màu sắc bookmark sau khi ghi.")
        if not encryption_preserved:
            out_warnings.append("Phát hiện tệp đầu ra bị mất lớp mã hóa dù đang ở chế độ bảo toàn mã hóa.")
        for diff_msg in integrity_diffs[:10]:
            out_warnings.append(diff_msg)

    receipt = {
        "status": "PASS" if passed else "FAIL",
        "source_pdf": str(source_pdf.resolve()),
        "output_pdf": str(output_pdf.resolve()),
        "backup_pdf": str(backup_pdf.resolve()) if backup_pdf else None,
        "source_untouched": source_untouched,
        "page_count_before": page_count_before,
        "page_count_after": page_count_after,
        "expected_bookmark_count": expected_count,
        "actual_bookmark_count": actual_count,
        "max_depth": max_depth,
        "sanitizer_adjustments": sanitizer_adjustments,
        "page_mode_applied": page_mode_applied,
        "nfc_clean": nfc_clean,
        "bounds_valid": bounds_valid,
        "zoom_inherit_valid": zoom_inherit_valid,
        "styles_preserved": styles_preserved,
        "styled_bookmark_count": styled_bookmark_count,
        "content_integrity_valid": content_integrity_valid,
        "integrity_status": integrity_status,
        "collapse_level_applied": collapse_level_applied,
        "hierarchy_warnings": h_warns,
        "warnings": out_warnings,
    }
    return receipt, passed


def apply_outline_to_pdf(
    doc: pymupdf.Document,
    *,
    source_pdf: Path,
    source_sha256_before: str,
    outline_doc: dict[str, Any],
    encryption_audit: dict[str, Any],
    out_arg: str | None = None,
    if_exists: str = "suffix",
    in_place: bool = False,
    mode: str = "replace",
    max_depth: int | None = None,
    legal_budget: int = 250,
    no_open_panel: bool = False,
    allow_signed: bool = False,
    allow_unlock_copy: bool = False,
    password: str | None = None,
    collapse_level: str | int = "auto",
    protected_paths: Sequence[Path] = (),
    cleaned_entries_out: list[dict[str, Any]] | None = None,
    ordering: str | None = None,
) -> tuple[int, dict[str, Any]]:
    """Sanitize outline, enforce all safety gates, write atomically, and round-trip verify.

    Guarantees doc.close() runs across all return/exception paths.
    Returns (exit_code, json_payload).
    """
    try:
        return _apply_outline_to_pdf_impl(
            doc,
            source_pdf=source_pdf,
            source_sha256_before=source_sha256_before,
            outline_doc=outline_doc,
            encryption_audit=encryption_audit,
            out_arg=out_arg,
            if_exists=if_exists,
            in_place=in_place,
            mode=mode,
            max_depth=max_depth,
            legal_budget=legal_budget,
            no_open_panel=no_open_panel,
            allow_signed=allow_signed,
            allow_unlock_copy=allow_unlock_copy,
            password=password,
            collapse_level=collapse_level,
            protected_paths=protected_paths,
            cleaned_entries_out=cleaned_entries_out,
            ordering=ordering,
        )
    finally:
        if not getattr(doc, "is_closed", False):
            doc.close()


def _apply_outline_to_pdf_impl(
    doc: pymupdf.Document,
    *,
    source_pdf: Path,
    source_sha256_before: str,
    outline_doc: dict[str, Any],
    encryption_audit: dict[str, Any],
    out_arg: str | None = None,
    if_exists: str = "suffix",
    in_place: bool = False,
    mode: str = "replace",
    max_depth: int | None = None,
    legal_budget: int = 250,
    no_open_panel: bool = False,
    allow_signed: bool = False,
    allow_unlock_copy: bool = False,
    password: str | None = None,
    collapse_level: str | int = "auto",
    protected_paths: Sequence[Path] = (),
    cleaned_entries_out: list[dict[str, Any]] | None = None,
    ordering: str | None = None,
) -> tuple[int, dict[str, Any]]:
    warnings: list[str] = []

    # 1. Validate outline document schema and source binding (T040)
    schema_errors = validate_outline_document(outline_doc)
    if schema_errors:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Tệp outline.json không hợp lệ theo lược đồ.",
            "details": {"errors": schema_errors},
        }

    outline_source_pdf = str(outline_doc.get("source_pdf", ""))
    if not _paths_same_file(Path(outline_source_pdf), source_pdf):
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Trường 'source_pdf' trong outline.json không khớp với tệp --pdf đầu vào.",
            "details": {
                "outline_source_pdf": outline_source_pdf,
                "target_pdf": str(source_pdf.resolve()),
            },
        }

    outline_sha = outline_doc.get("source_sha256")
    if outline_sha is not None and str(outline_sha).lower() != source_sha256_before.lower():
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Trường 'source_sha256' trong outline.json không khớp với mã băm SHA-256 của tệp PDF gốc.",
            "details": {
                "outline_source_sha256": str(outline_sha),
                "actual_source_sha256": source_sha256_before,
            },
        }

    out_targets_source = bool((not in_place) and out_arg and _paths_same_file(Path(out_arg), source_pdf))

    # 2. Enforce 3-layer digital signature hard-stop (Exit Code 4)
    sig_audit = audit_signatures(doc)
    if sig_audit["has_signature"]:
        if in_place or out_targets_source:
            return 4, {
                "status": "ERROR",
                "error_code": "SIGNATURE_CONSENT_REQUIRED",
                "exit_code": 4,
                "message": "Cấm tuyệt đối ghi đè trực tiếp tệp PDF có chữ ký số (--in-place hoặc --out trùng --pdf).",
                "details": sig_audit,
            }
        if not allow_signed:
            return 4, {
                "status": "ERROR",
                "error_code": "SIGNATURE_CONSENT_REQUIRED",
                "exit_code": 4,
                "message": "Tệp PDF chứa chữ ký số. Gắn bookmark lên bản sao sẽ làm mất hiệu lực chữ ký số trên bản sao.",
                "details": sig_audit,
            }
        warnings.append("Đã tạo bản sao từ tệp có chữ ký số theo đồng thuận tường minh (--allow-signed); chữ ký số trên bản sao không còn hiệu lực.")

    # 3. Enforce encryption & permission gates without silent decryption (T037 — Exit Code 3)
    is_encrypted = bool(encryption_audit.get("is_encrypted"))
    can_modify = bool(encryption_audit.get("can_modify", True))
    save_encryption: int | None = None
    preserve_encryption = False

    if is_encrypted:
        if not can_modify:
            if in_place or not allow_unlock_copy:
                return 3, {
                    "status": "ERROR",
                    "error_code": "AUTH_OR_PERMISSION_BLOCKED",
                    "exit_code": 3,
                    "message": "Tệp PDF bị hạn chế quyền chỉnh sửa (PDF_PERM_MODIFY == 0). Cần xác nhận người dùng (--allow-unlock-copy) để xuất bản sao không khóa.",
                    "details": encryption_audit,
                }
            save_encryption = pymupdf.PDF_ENCRYPT_NONE
            warnings.append("Đã tạo bản sao không mã hóa từ tệp bị hạn chế quyền chỉnh sửa theo xác nhận tường minh (--allow-unlock-copy); tệp gốc vẫn giữ nguyên.")
        else:
            if in_place and allow_unlock_copy:
                return 3, {
                    "status": "ERROR",
                    "error_code": "AUTH_OR_PERMISSION_BLOCKED",
                    "exit_code": 3,
                    "message": "Cấm tuyệt đối gỡ mã hóa/mật khẩu trực tiếp trên tệp gốc (--in-place không được kết hợp --allow-unlock-copy).",
                    "details": encryption_audit,
                }
            if allow_unlock_copy:
                save_encryption = pymupdf.PDF_ENCRYPT_NONE
                warnings.append("Đã tạo bản sao không mã hóa (đã gỡ bảo vệ mật khẩu trên bản sao) theo xác nhận tường minh (--allow-unlock-copy); tệp gốc vẫn giữ nguyên.")
            else:
                save_encryption = pymupdf.PDF_ENCRYPT_KEEP
                preserve_encryption = True

    # 4. Resolve output path safely (rejects --out == --pdf when not --in-place and protected paths — FR-015)
    all_protected = list(protected_paths) + [source_pdf.with_name(f"{source_pdf.stem}.bak.pdf")]
    out_path, path_err = resolve_output_path(
        source_pdf,
        out_arg=out_arg,
        in_place=in_place,
        if_exists=if_exists,
        protected_paths=all_protected,
    )
    if path_err or out_path is None:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": path_err or "Không xác định được tệp đầu ra.",
            "details": {},
        }
    if not in_place and _paths_same_file(out_path, source_pdf):
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Đường dẫn đầu ra trùng với tệp nguồn --pdf khi không truyền --in-place.",
            "details": {},
        }

    # 5. Sanitize entries + handle merge/append + legal budget & max_depth + ordering
    effective_ordering = ordering if ordering is not None else str(outline_doc.get("ordering") or "physical_page")
    if effective_ordering not in VALID_ORDERINGS:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": f"Chế độ thứ tự --ordering không hợp lệ ({effective_ordering!r}); cần một trong {sorted(VALID_ORDERINGS)}.",
            "details": {"ordering": effective_ordering},
        }

    page_count_before = doc.page_count
    existing_toc = doc.get_toc(simple=False) or []
    raw_entries = list(outline_doc.get("entries", []))

    merged_entries = _merge_outline_entries(existing_toc, raw_entries, mode)
    budget_param = legal_budget if legal_budget and legal_budget > 0 else None
    cleaned_entries, san_stats = sanitize_entries(
        merged_entries,
        page_count=page_count_before,
        max_depth=max_depth,
        legal_budget=budget_param,
        ordering=effective_ordering,
    )
    if not cleaned_entries:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Không còn mục bookmark hợp lệ nào sau khi chuẩn hóa.",
            "details": san_stats,
        }

    if cleaned_entries_out is not None:
        cleaned_entries_out[:] = copy.deepcopy(cleaned_entries)

    if existing_toc and mode == "replace":
        warnings.append(f"Đã thay thế cây bookmark cũ ({len(existing_toc)} mục) bằng cây mới.")
    if san_stats.get("legal_budget_capped"):
        warnings.append(
            f"Đã rút gọn ở cấp trên Điều do vượt ngân sách nút pháp luật (bỏ qua {san_stats['omitted_articles']} Điều)."
        )

    toc_list: list[list[Any]] = []
    for e in cleaned_entries:
        lvl = int(e["level"])
        title = str(e["title"])
        pg = int(e["page"])
        is_italic = e.get("italic") is True
        is_bold = e.get("bold") is True
        raw_col = e.get("color")
        has_color = is_non_default_bookmark_color(raw_col)
        if is_italic or is_bold or has_color:
            dest_dict: dict[str, Any] = {
                "kind": pymupdf.LINK_GOTO,
                "page": pg - 1,
                "zoom": 0.0,
            }
            if is_italic:
                dest_dict["italic"] = True
            if is_bold:
                dest_dict["bold"] = True
            if has_color:
                dest_dict["color"] = tuple(float(c) for c in raw_col)
            toc_list.append([lvl, title, pg, dest_dict])
        else:
            toc_list.append([lvl, title, pg])
    try:
        effective_collapse = resolve_collapse_level(collapse_level, toc_list)
    except ValueError as exc:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": str(exc),
            "details": {"collapse_level": collapse_level},
        }

    # Capture 100% all-pages pre-save integrity snapshot BEFORE mutating doc (FR-005)
    pre_snapshot = _capture_document_integrity_snapshot(doc)

    # Always pass collapse explicitly (PyMuPDF defaults collapse=1 when omitted!)
    doc.set_toc(toc_list, collapse=effective_collapse)

    # 6. Safe /PageMode /UseOutlines setter (preserves FullScreen, UseAttachments, etc.)
    current_mode = get_page_mode(doc)
    if len(toc_list) > 0 and not no_open_panel and current_mode in ("", "UseNone"):
        doc.set_pagemode("UseOutlines")

    # 7. Atomic save (<out>.tmp.<pid> -> os.replace) + verified .bak.pdf for --in-place
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(f"{out_path.name}.tmp.{os.getpid()}")
    backup_pdf: Path | None = None

    save_kwargs: dict[str, Any] = {"garbage": 3, "deflate": True}
    if save_encryption is not None:
        save_kwargs["encryption"] = save_encryption

    try:
        doc.save(str(tmp_out), **save_kwargs)
    except Exception as exc:
        if tmp_out.exists():
            unlink_with_retry(tmp_out)
        if preserve_encryption:
            return 3, {
                "status": "ERROR",
                "error_code": "AUTH_OR_PERMISSION_BLOCKED",
                "exit_code": 3,
                "message": (
                    f"Không thể bảo toàn lớp mã hóa khi ghi tệp PDF ({exc}). "
                    "Từ chối giải mã âm thầm; dùng --allow-unlock-copy để xuất bản sao không mã hóa (cấm với --in-place)."
                ),
                "details": encryption_audit,
            }
        return 6, {
            "status": "ERROR",
            "error_code": "VERIFICATION_FAILED",
            "exit_code": 6,
            "message": f"Lỗi khi ghi tệp PDF tạm: {exc}",
            "details": {},
        }
    finally:
        if not getattr(doc, "is_closed", False):
            doc.close()

    # Guard against silent encryption stripping before replacing target/source file (T037)
    if preserve_encryption and not _is_pdf_encrypted_file(tmp_out):
        if tmp_out.exists():
            unlink_with_retry(tmp_out)
        return 3, {
            "status": "ERROR",
            "error_code": "AUTH_OR_PERMISSION_BLOCKED",
            "exit_code": 3,
            "message": (
                "Không thể bảo toàn lớp mã hóa/mật khẩu trên tệp PDF đầu ra. "
                "Từ chối ghi bản giải mã âm thầm; cần xác nhận tường minh --allow-unlock-copy để xuất bản sao không mã hóa (không áp dụng cho --in-place)."
            ),
            "details": encryption_audit,
        }

    if in_place:
        backup_pdf = source_pdf.with_name(f"{source_pdf.stem}.bak.pdf")
        try:
            shutil.copy2(str(source_pdf), str(backup_pdf))
            if not backup_pdf.exists() or _sha256_file(backup_pdf) != source_sha256_before:
                raise OSError("Xác thực SHA-256 tệp sao lưu .bak.pdf thất bại.")
        except Exception as exc:
            if tmp_out.exists():
                unlink_with_retry(tmp_out)
            return 5, {
                "status": "ERROR",
                "error_code": "FILE_LOCKED",
                "exit_code": 5,
                "message": f"Không thể tạo bản sao lưu kiểm chứng {backup_pdf.name}: {exc}",
                "details": {"backup_pdf": str(backup_pdf)},
            }

    try:
        atomic_replace_with_retry(tmp_out, out_path)
    except OSError as exc:
        if tmp_out.exists():
            unlink_with_retry(tmp_out)
        if _is_transient_file_lock_error(exc):
            return 5, {
                "status": "ERROR",
                "error_code": "FILE_LOCKED",
                "exit_code": 5,
                "message": f"Tệp đích '{out_path.name}' đang bị khóa ghi (có thể đang mở trên trình đọc PDF). Vui lòng đóng tệp rồi thử lại hoặc đổi tên đầu ra.",
                "details": {"output_pdf": str(out_path), "os_error": str(exc)},
            }
        raise

    # 8. Mandatory 100% all-pages round-trip verification
    receipt, passed = verify_written_pdf(
        out_path,
        source_pdf=source_pdf,
        source_sha256_before=source_sha256_before,
        in_place=in_place,
        backup_pdf=backup_pdf,
        page_count_before=page_count_before,
        expected_toc=toc_list,
        sanitizer_adjustments=san_stats["adjustments"],
        warnings=warnings,
        password=password,
        expect_encrypted=preserve_encryption,
        pre_snapshot=pre_snapshot,
        collapse_level_applied=effective_collapse,
        hierarchy_warnings=san_stats.get("hierarchy_warnings", []),
    )
    if not passed:
        return 6, receipt
    return 0, receipt
