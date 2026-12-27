"""Atomic PDF bookmark writer, safe /PageMode setter, backup handler,
WinError 32 guard, and mandatory PyMuPDF round-trip verifier.

Implements VerificationReceipt per specs/001-auto-pdf-bookmark/data-model.md
and contracts/outline-schema.json.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import unicodedata
from pathlib import Path
from typing import Any

import pymupdf

from _pdf_probe import audit_signatures, get_page_mode
from _toc_sanitizer import sanitize_entries, validate_outline_document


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


def resolve_output_path(
    source_pdf: Path,
    *,
    out_arg: str | None,
    in_place: bool,
    if_exists: str,
) -> tuple[Path | None, str | None]:
    """Compute target output PDF path honoring --out, --in-place, and --if-exists."""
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
        if not alt.exists():
            return alt, None
        idx += 1


def _merge_outline_entries(
    existing_toc: list[list[Any]],
    new_entries: list[dict[str, Any]],
    mode: str,
) -> list[dict[str, Any]]:
    """Combine existing outline with new entries per --mode replace|merge|append."""
    if mode == "replace" or not existing_toc:
        return new_entries

    existing_nodes = [
        {"level": int(lvl), "title": str(title), "page": int(pg)}
        for lvl, title, pg in existing_toc
    ]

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
) -> tuple[dict[str, Any], bool]:
    """Perform mandatory immediate round-trip verification via pymupdf.open()."""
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

        if idx < expected_count:
            exp_lvl, exp_title, exp_pg = expected_toc[idx]
            if (lvl, title, pg) != (int(exp_lvl), str(exp_title), int(exp_pg)):
                exact_match = False

    encryption_preserved = (not expect_encrypted) or out_is_encrypted
    passed = (
        page_count_after == page_count_before
        and exact_match
        and nfc_clean
        and bounds_valid
        and zoom_inherit_valid
        and encryption_preserved
        and (source_untouched or in_place)
    )

    out_warnings = list(warnings)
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
        if not encryption_preserved:
            out_warnings.append("Phát hiện tệp đầu ra bị mất lớp mã hóa dù đang ở chế độ bảo toàn mã hóa.")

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

    # 4. Resolve output path safely (rejects --out == --pdf when not --in-place — T038)
    out_path, path_err = resolve_output_path(
        source_pdf,
        out_arg=out_arg,
        in_place=in_place,
        if_exists=if_exists,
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

    # 5. Sanitize entries + handle merge/append + legal budget & max_depth
    page_count_before = doc.page_count
    existing_toc = doc.get_toc(simple=True) or []
    raw_entries = list(outline_doc.get("entries", []))

    merged_entries = _merge_outline_entries(existing_toc, raw_entries, mode)
    budget_param = legal_budget if legal_budget and legal_budget > 0 else None
    cleaned_entries, san_stats = sanitize_entries(
        merged_entries,
        page_count=page_count_before,
        max_depth=max_depth,
        legal_budget=budget_param,
    )
    if not cleaned_entries:
        return 2, {
            "status": "ERROR",
            "error_code": "INVALID_INPUT",
            "exit_code": 2,
            "message": "Không còn mục bookmark hợp lệ nào sau khi chuẩn hóa.",
            "details": san_stats,
        }

    if existing_toc and mode == "replace":
        warnings.append(f"Đã thay thế cây bookmark cũ ({len(existing_toc)} mục) bằng cây mới.")
    if san_stats.get("legal_budget_capped"):
        warnings.append(
            f"Đã rút gọn ở cấp trên Điều do vượt ngân sách nút pháp luật (bỏ qua {san_stats['omitted_articles']} Điều)."
        )

    toc_list = [[e["level"], e["title"], e["page"]] for e in cleaned_entries]
    doc.set_toc(toc_list)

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
            try:
                tmp_out.unlink()
            except OSError:
                pass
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
            try:
                tmp_out.unlink()
            except OSError:
                pass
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
                try:
                    tmp_out.unlink()
                except OSError:
                    pass
            return 5, {
                "status": "ERROR",
                "error_code": "FILE_LOCKED",
                "exit_code": 5,
                "message": f"Không thể tạo bản sao lưu kiểm chứng {backup_pdf.name}: {exc}",
                "details": {"backup_pdf": str(backup_pdf)},
            }

    try:
        os.replace(str(tmp_out), str(out_path))
    except PermissionError as exc:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except OSError:
                pass
        return 5, {
            "status": "ERROR",
            "error_code": "FILE_LOCKED",
            "exit_code": 5,
            "message": f"Tệp đích '{out_path.name}' đang bị khóa ghi (có thể đang mở trên trình đọc PDF). Vui lòng đóng tệp rồi thử lại hoặc đổi tên đầu ra.",
            "details": {"output_pdf": str(out_path), "os_error": str(exc)},
        }

    # 8. Mandatory round-trip verification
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
    )
    if not passed:
        return 6, receipt
    return 0, receipt
