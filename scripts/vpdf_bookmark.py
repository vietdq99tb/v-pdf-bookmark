# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.24"]
# ///
"""Unified CLI entrypoint for V-PDF Bookmark (vpdf_bookmark.py).

Subcommands: probe, render-pages, verify-anchors, stitch-chunks, apply.
Follows contracts/cli-contract.md and data-model.md strictly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def configure_utf8_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 (no BOM) safely on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


try:
    import pymupdf
except ModuleNotFoundError:
    configure_utf8_stdio()
    sys.stdout.write(
        json.dumps(
            {
                "status": "ERROR",
                "error_code": "INVALID_INPUT",
                "exit_code": 2,
                "message": "Thiếu thư viện lõi 'pymupdf' (cần pymupdf>=1.24).",
                "details": {
                    "missing_package": "pymupdf",
                    "recovery_hint": "uv run --with pymupdf python scripts/vpdf_bookmark.py <subcommand> ...",
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )
    sys.stdout.flush()
    raise SystemExit(2)

# Ensure sibling helper modules under scripts/ are importable regardless of CWD
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from _chunk_stitcher import stitch_chunks, verify_anchors
from _pdf_probe import build_probe_manifest, render_pages
from _pdf_writer import apply_outline_to_pdf, recalibrate_outline_pages

# Standard CLI exit codes per contracts/cli-contract.md
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_AUTH_OR_PERMISSION_BLOCKED = 3
EXIT_SIGNATURE_CONSENT_REQUIRED = 4
EXIT_FILE_LOCKED = 5
EXIT_VERIFICATION_FAILED = 6

# Bounded temporary session store policy per data-model.md (TempSessionStorePolicy / QA-003)
MAX_RETAINED_SESSIONS = 20
SESSION_TTL_SECONDS = 14 * 86400  # 1,209,600 seconds (14 days)
CONCURRENT_JOB_GRACE_SECONDS = 3600  # 1 hour grace window for concurrent job_* dirs
_SESSION_DIR_RE = re.compile(r"^[0-9a-f]{8}$")


def read_json_utf8(path: Path | str) -> Any:
    """Read JSON accepting optional UTF-8 BOM (utf-8-sig)."""
    with open(Path(path), "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json_utf8(path: Path | str, payload: Any) -> None:
    """Write formatted UTF-8 JSON without BOM atomically via temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.tmp.{os.getpid()}")
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_path, target)


def sha256_file(path: Path | str) -> str:
    """Compute SHA-256 hex digest of a file without modifying it."""
    h = hashlib.sha256()
    with open(Path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def get_temp_root() -> Path:
    """Return root directory for V-PDF Bookmark temporary session workspaces.

    Honors optional VPDF_TEMP_DIR environment variable (when non-empty after strip),
    falling back to %TEMP%\\v-pdf-bookmark.
    """
    override = os.environ.get("VPDF_TEMP_DIR", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "v-pdf-bookmark"


def get_session_temp_dir(source_sha256: str) -> Path:
    """Return isolated <temp_root>\\<sha256_8> directory."""
    base = get_temp_root() / source_sha256[:8]
    base.mkdir(parents=True, exist_ok=True)
    return base


def _is_within_dir(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _session_activity_mtime(sess_path: Path) -> float | None:
    """Return activity mtime for a <sha256_8> session dir (outline.json mtime if present, else dir mtime)."""
    outline_file = sess_path / "outline.json"
    try:
        if outline_file.is_file():
            return outline_file.stat().st_mtime
    except OSError:
        pass
    try:
        return sess_path.stat().st_mtime
    except OSError:
        return None


def _dir_latest_mtime(dir_path: Path) -> float | None:
    """Return latest mtime across a directory and all nested files/subdirs, or None if unreadable."""
    try:
        latest = dir_path.stat().st_mtime
    except OSError:
        return None
    try:
        for root, dirs, files in os.walk(dir_path):
            root_path = Path(root)
            for name in dirs:
                try:
                    m = (root_path / name).stat().st_mtime
                    if m > latest:
                        latest = m
                except OSError:
                    pass
            for name in files:
                try:
                    m = (root_path / name).stat().st_mtime
                    if m > latest:
                        latest = m
                except OSError:
                    pass
    except OSError:
        pass
    return latest


def cleanup_session_temp_files(
    source_sha256: str,
    *,
    outline_path: Path | None = None,
    keep_outline: bool = True,
    max_sessions: int = MAX_RETAINED_SESSIONS,
    max_age_seconds: int = SESSION_TTL_SECONDS,
    job_grace_seconds: int = CONCURRENT_JOB_GRACE_SECONDS,
    now: float | None = None,
) -> dict[str, int]:
    """Remove rendered PNGs and temporary job files under <temp_root> after apply PASS,
    preserve <temp_root>\\<sha256_8>\\outline.json for 1-turn follow-up edits (FR-020),
    and enforce bounded TTL (<=14d) + LRU (<=20 sessions) + stale job_* (>1h) pruning (FR-007).
    """
    now_ts = time.time() if now is None else float(now)
    temp_root = get_temp_root().resolve()
    sess_dir = (temp_root / source_sha256[:8]).resolve()
    preserved_outline = (sess_dir / "outline.json").resolve()
    removed_files = 0
    removed_dirs = 0
    pruned_session_dirs = 0
    pruned_stale_job_dirs = 0
    current_top_job_dir: Path | None = None

    # Step (a): Clean intermediates inside active session dir & current job_* dir
    if sess_dir.is_dir():
        for item in list(sess_dir.iterdir()):
            try:
                if keep_outline and item.resolve() == preserved_outline:
                    continue
                if item.is_dir():
                    shutil.rmtree(item)
                    removed_dirs += 1
                else:
                    item.unlink(missing_ok=True)
                    removed_files += 1
            except OSError:
                pass

    if outline_path is not None:
        try:
            resolved_outline = outline_path.resolve()
            if _is_within_dir(resolved_outline, temp_root):
                rel = resolved_outline.relative_to(temp_root)
                if len(rel.parts) >= 2:
                    top_job_dir = (temp_root / rel.parts[0]).resolve()
                    if top_job_dir != sess_dir and top_job_dir.name.startswith("job_"):
                        current_top_job_dir = top_job_dir
                        if top_job_dir.is_dir():
                            shutil.rmtree(top_job_dir)
                            removed_dirs += 1
        except OSError:
            pass

    if temp_root.is_dir():
        # Step (b): Prune sibling <sha256_8> session dirs older than TTL (> max_age_seconds)
        surviving_siblings: list[tuple[float, str, Path]] = []
        for item in list(temp_root.iterdir()):
            try:
                if not item.is_dir():
                    continue
                resolved = item.resolve()
                if resolved == sess_dir:
                    continue
                if _SESSION_DIR_RE.fullmatch(item.name):
                    mtime = _session_activity_mtime(item)
                    if mtime is None:
                        continue
                    if max_age_seconds >= 0 and (now_ts - mtime) > max_age_seconds:
                        shutil.rmtree(item)
                        pruned_session_dirs += 1
                    else:
                        surviving_siblings.append((mtime, item.name, item))
            except OSError:
                pass

        # Step (c): Prune oldest surviving sibling <sha256_8> dirs (LRU) to enforce <= max_sessions
        active_count = 1 if sess_dir.is_dir() else 0
        effective_max = max(1, int(max_sessions))
        allowed_siblings = max(0, effective_max - active_count)
        if len(surviving_siblings) > allowed_siblings:
            surviving_siblings.sort(key=lambda entry: (entry[0], entry[1]))
            overflow = len(surviving_siblings) - allowed_siblings
            for _mtime, _name, old_dir in surviving_siblings[:overflow]:
                try:
                    shutil.rmtree(old_dir)
                    pruned_session_dirs += 1
                except OSError:
                    pass

        # Step (d): Prune abandoned sibling job_* dirs older than concurrent grace window (> 1h)
        for item in list(temp_root.iterdir()):
            try:
                if not item.is_dir() or not item.name.startswith("job_"):
                    continue
                resolved = item.resolve()
                if resolved == sess_dir or (current_top_job_dir is not None and resolved == current_top_job_dir):
                    continue
                latest_mtime = _dir_latest_mtime(item)
                if latest_mtime is None:
                    continue
                if (now_ts - latest_mtime) > job_grace_seconds:
                    shutil.rmtree(item)
                    pruned_stale_job_dirs += 1
            except OSError:
                pass

    return {
        "removed_files": removed_files,
        "removed_dirs": removed_dirs,
        "pruned_session_dirs": pruned_session_dirs,
        "pruned_stale_job_dirs": pruned_stale_job_dirs,
    }


def emit_json(payload: dict[str, Any]) -> None:
    """Print pure UTF-8 JSON to stdout."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def emit_error(
    error_code: str,
    exit_code: int,
    message: str,
    details: dict[str, Any] | None = None,
) -> int:
    """Emit standard structured JSON error envelope to stdout and return exit_code."""
    emit_json(
        {
            "status": "ERROR",
            "error_code": error_code,
            "exit_code": exit_code,
            "message": message,
            "details": details or {},
        }
    )
    return exit_code


def preflight_pdf(pdf_path: Path) -> tuple[bool, str]:
    """Validate that input PDF exists, is non-empty, and contains a %PDF- header."""
    if not pdf_path.exists():
        return False, f"Không tìm thấy tệp PDF: {pdf_path}"
    if not pdf_path.is_file():
        return False, f"Đường dẫn không phải tệp hợp lệ: {pdf_path}"
    size = pdf_path.stat().st_size
    if size <= 0:
        return False, f"Tệp PDF rỗng (0 byte): {pdf_path}"
    try:
        with open(pdf_path, "rb") as fh:
            header = fh.read(1024)
    except PermissionError:
        return False, f"Không có quyền đọc tệp PDF: {pdf_path}"
    except OSError as exc:
        return False, f"Lỗi đọc tệp PDF ({exc}): {pdf_path}"

    if b"%PDF-" not in header:
        return False, f"Tệp không có phần đầu %PDF- hợp lệ: {pdf_path}"
    return True, ""


def resolve_password(password_env: str | None) -> str | None:
    """Read optional password strictly from environment variable (never logged)."""
    if not password_env:
        return None
    val = os.environ.get(password_env)
    return val if val else None


def open_and_authenticate_pdf(
    pdf_path: Path,
    password: str | None = None,
) -> tuple[pymupdf.Document | None, dict[str, Any], int | None, str]:
    """Open PDF, run authentication safely (never trusting sticky needs_pass), return audit.

    Returns (doc, encryption_audit, error_exit_code, error_message).
    """
    ok, msg = preflight_pdf(pdf_path)
    if not ok:
        return None, {}, EXIT_INVALID_INPUT, msg

    try:
        doc = pymupdf.open(str(pdf_path))
    except Exception as exc:
        return None, {}, EXIT_INVALID_INPUT, f"Không thể mở tệp PDF (tệp có thể bị hỏng): {exc}"

    if doc.page_count < 1:
        doc.close()
        return None, {}, EXIT_INVALID_INPUT, "Tệp PDF không có trang nào (page_count < 1)."

    needs_pass = bool(doc.needs_pass)
    authenticated = not needs_pass
    if needs_pass and password is not None:
        # PyMuPDF keeps doc.needs_pass == True after authenticate(); track auth_ok explicitly
        authenticated = bool(doc.authenticate(password))

    has_encrypt_trailer = False
    try:
        has_encrypt_trailer = doc.xref_get_key(-1, "Encrypt")[0] != "null"
    except Exception:
        has_encrypt_trailer = False

    meta_enc = bool((doc.metadata or {}).get("encryption"))
    is_encrypted = bool(doc.is_encrypted or meta_enc or has_encrypt_trailer or needs_pass)

    if needs_pass and not authenticated:
        can_modify = False
    else:
        can_modify = bool(doc.permissions & pymupdf.PDF_PERM_MODIFY)

    enc_audit = {
        "is_encrypted": is_encrypted,
        "needs_pass": needs_pass,
        "authenticated": authenticated,
        "can_modify": can_modify,
    }

    if needs_pass and not authenticated:
        doc.close()
        return (
            None,
            enc_audit,
            EXIT_AUTH_OR_PERMISSION_BLOCKED,
            "Tệp PDF yêu cầu mật khẩu mở tệp. Vui lòng cung cấp mật khẩu qua biến môi trường tạm (--password-env).",
        )

    return doc, enc_audit, None, ""


def _handle_probe(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    pw = resolve_password(args.password_env)
    doc, enc_audit, err_code, err_msg = open_and_authenticate_pdf(pdf_path, pw)
    if err_code is not None or doc is None:
        code_name = "AUTH_OR_PERMISSION_BLOCKED" if err_code == EXIT_AUTH_OR_PERMISSION_BLOCKED else "INVALID_INPUT"
        return emit_error(code_name, err_code or EXIT_INVALID_INPUT, err_msg, enc_audit)

    try:
        src_sha = sha256_file(pdf_path)
        manifest = build_probe_manifest(
            doc,
            source_pdf=pdf_path,
            source_sha256=src_sha,
            encryption_audit=enc_audit,
            pages_spec=args.pages,
            chunk_size=args.chunk_size,
            chunk_overlap=args.chunk_overlap,
            max_candidates=args.max_candidates,
        )
    except ValueError as exc:
        return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, f"Tham số --pages không hợp lệ: {exc}")
    finally:
        doc.close()

    write_json_utf8(args.out, manifest)

    chunk_plan = manifest.get("chunk_plan") or []
    emit_json(
        {
            "status": "OK",
            "out_file": str(Path(args.out).resolve()),
            "recommended_tier": manifest["recommended_tier"],
            "visual_toc_check_required": manifest["visual_toc_check_required"],
            "next_action": manifest["next_action"],
            "one_shot_eligible": manifest["one_shot_eligible"],
            "page_count": manifest["page_count"],
            "signature_audit": manifest["signature_audit"],
            "encryption_audit": manifest["encryption_audit"],
            "existing_toc": {
                "status": manifest["existing_toc"]["status"],
                "count": manifest["existing_toc"]["count"],
                "quality_flags": manifest["existing_toc"].get("quality_flags", []),
            },
            "text_health": {
                "classification": manifest["text_health"]["classification"],
            },
            "chunk_plan_count": len(chunk_plan),
        }
    )
    return EXIT_OK


def _handle_render_pages(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    pw = resolve_password(args.password_env)
    doc, enc_audit, err_code, err_msg = open_and_authenticate_pdf(pdf_path, pw)
    if err_code is not None or doc is None:
        code_name = "AUTH_OR_PERMISSION_BLOCKED" if err_code == EXIT_AUTH_OR_PERMISSION_BLOCKED else "INVALID_INPUT"
        return emit_error(code_name, err_code or EXIT_INVALID_INPUT, err_msg, enc_audit)

    try:
        result = render_pages(
            doc,
            args.pages,
            args.out_dir,
            mode=args.mode,
            dpi=args.dpi,
            crop=args.crop,
        )
    except ValueError as exc:
        return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, f"Tham số render-pages không hợp lệ: {exc}")
    finally:
        doc.close()

    emit_json(result)
    return EXIT_OK


def _handle_verify_anchors(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    pw = resolve_password(args.password_env)
    doc, enc_audit, err_code, err_msg = open_and_authenticate_pdf(pdf_path, pw)
    if err_code is not None or doc is None:
        code_name = "AUTH_OR_PERMISSION_BLOCKED" if err_code == EXIT_AUTH_OR_PERMISSION_BLOCKED else "INVALID_INPUT"
        return emit_error(code_name, err_code or EXIT_INVALID_INPUT, err_msg, enc_audit)

    try:
        anchors_data = read_json_utf8(args.anchors)
        if not isinstance(anchors_data, list) or not anchors_data:
            return emit_error(
                "INVALID_INPUT",
                EXIT_INVALID_INPUT,
                "Tệp anchors.json phải là một mảng JSON không rỗng.",
            )
        calib = verify_anchors(
            doc,
            anchors_data,
            source_pdf=pdf_path,
            window=args.window,
        )
    except (OSError, json.JSONDecodeError) as exc:
        return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, f"Lỗi đọc tệp anchors.json: {exc}")
    finally:
        doc.close()

    write_json_utf8(args.out, calib)
    emit_json(
        {
            "status": "OK",
            "out_file": str(Path(args.out).resolve()),
            "anchors_checked": calib["anchors_checked"],
            "anchors_matched": calib["anchors_matched"],
            "verified_rate": calib["verified_rate"],
            "monotonic_rate": calib["monotonic_rate"],
            "segments": calib["segments"],
            "anomalies": calib["anomalies"],
        }
    )
    return EXIT_OK


def _handle_stitch_chunks(args: argparse.Namespace) -> int:
    pdf_path = Path(args.source_pdf)
    pw = resolve_password(args.password_env)
    doc, enc_audit, err_code, err_msg = open_and_authenticate_pdf(pdf_path, pw)
    if err_code is not None or doc is None:
        code_name = (
            "AUTH_OR_PERMISSION_BLOCKED"
            if err_code == EXIT_AUTH_OR_PERMISSION_BLOCKED
            else "INVALID_INPUT"
        )
        return emit_error(code_name, err_code or EXIT_INVALID_INPUT, err_msg, enc_audit)

    try:
        page_count = doc.page_count
    finally:
        doc.close()

    chunk_payloads: list[dict[str, Any]] = []
    for chunk_file in args.chunks:
        try:
            data = read_json_utf8(chunk_file)
            if not isinstance(data, dict):
                return emit_error(
                    "INVALID_INPUT",
                    EXIT_INVALID_INPUT,
                    f"Tệp phân đoạn không phải đối tượng JSON hợp lệ: {chunk_file}",
                )
            chunk_payloads.append(data)
        except (OSError, json.JSONDecodeError) as exc:
            return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, f"Lỗi đọc tệp phân đoạn '{chunk_file}': {exc}")

    src_sha = sha256_file(pdf_path)
    outline_doc, stitch_summary = stitch_chunks(
        chunk_payloads,
        source_pdf=pdf_path,
        source_sha256=src_sha,
        page_count=page_count,
        max_depth=args.max_depth,
        legal_budget=args.legal_budget,
    )

    if not outline_doc["entries"]:
        return emit_error(
            "INVALID_INPUT",
            EXIT_INVALID_INPUT,
            "Không tìm thấy ứng viên tiêu đề hợp lệ nào sau khi hợp nhất các phân đoạn.",
            {"total_chunks": stitch_summary["total_chunks"]},
        )

    write_json_utf8(args.out, outline_doc)
    emit_json(
        {
            "status": "OK",
            "out_file": str(Path(args.out).resolve()),
            "total_chunks": stitch_summary["total_chunks"],
            "overlap_dedup_count": stitch_summary["overlap_dedup_count"],
            "document_boundaries": stitch_summary["document_boundaries"],
            "global_tier_mapping": stitch_summary["global_tier_mapping"],
            "entry_count": len(outline_doc["entries"]),
            "one_shot_eligible": False,
        }
    )
    return EXIT_OK


def _handle_apply(args: argparse.Namespace) -> int:
    pdf_path = Path(args.pdf)
    pw = resolve_password(args.password_env)
    doc, enc_audit, err_code, err_msg = open_and_authenticate_pdf(pdf_path, pw)
    if err_code is not None or doc is None:
        code_name = "AUTH_OR_PERMISSION_BLOCKED" if err_code == EXIT_AUTH_OR_PERMISSION_BLOCKED else "INVALID_INPUT"
        return emit_error(code_name, err_code or EXIT_INVALID_INPUT, err_msg, enc_audit)

    try:
        outline_doc = read_json_utf8(args.outline)
    except (OSError, json.JSONDecodeError) as exc:
        doc.close()
        return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, f"Lỗi đọc tệp outline.json: {exc}")

    if args.recalibrate_offset is not None:
        try:
            outline_doc = recalibrate_outline_pages(
                outline_doc,
                args.recalibrate_offset,
                doc.page_count,
            )
        except ValueError as exc:
            doc.close()
            return emit_error("INVALID_INPUT", EXIT_INVALID_INPUT, str(exc))

    src_sha = sha256_file(pdf_path)
    exit_code, payload = apply_outline_to_pdf(
        doc,
        source_pdf=pdf_path,
        source_sha256_before=src_sha,
        outline_doc=outline_doc,
        encryption_audit=enc_audit,
        out_arg=args.out,
        if_exists=args.if_exists,
        in_place=args.in_place,
        mode=args.mode,
        max_depth=args.max_depth,
        legal_budget=args.legal_budget,
        no_open_panel=args.no_open_panel,
        allow_signed=args.allow_signed,
        allow_unlock_copy=args.allow_unlock_copy,
        password=pw,
        collapse_level=args.collapse_level,
        protected_paths=[Path(args.outline)],
    )

    if exit_code == EXIT_OK:
        if not args.in_place:
            # Persist active outline into %TEMP%\v-pdf-bookmark\<sha256_8>\outline.json for 1-turn edits
            try:
                sess_dir = get_session_temp_dir(src_sha)
                write_json_utf8(sess_dir / "outline.json", outline_doc)
            except OSError:
                pass
        # Post-PASS cleanup of rendered PNGs and temporary job files under %TEMP%\v-pdf-bookmark\
        # while preserving %TEMP%\v-pdf-bookmark\<sha256_8>\outline.json
        try:
            cleanup_session_temp_files(
                src_sha,
                outline_path=Path(args.outline),
                keep_outline=True,
            )
        except OSError:
            pass

    emit_json(payload)
    return exit_code


def _cmd_not_implemented(name: str) -> int:
    return emit_error(
        "NOT_IMPLEMENTED",
        EXIT_INVALID_INPUT,
        f"Subcommand '{name}' chưa được gắn module xử lý.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vpdf_bookmark",
        description="V-PDF Bookmark: Deterministic PDF structure probe, calibration, chunk stitcher, and atomic bookmark writer.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 2.1 probe
    p_probe = sub.add_parser("probe", help="Khảo sát cấu trúc, bảo mật & trích xuất ứng viên")
    p_probe.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    p_probe.add_argument("--out", required=True, help="Đường dẫn tệp JSON đầu ra (probe.json)")
    p_probe.add_argument("--pages", default=None, help="Dải trang cục bộ, ví dụ 1-60")
    p_probe.add_argument("--chunk-size", type=int, default=60, help="Số trang mỗi chặng nhận diện")
    p_probe.add_argument("--chunk-overlap", type=int, default=3, help="Số trang gối biên giữa các chặng")
    p_probe.add_argument("--max-candidates", type=int, default=400, help="Giới hạn ứng viên thân bài")
    p_probe.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")

    # 2.2 render-pages
    p_render = sub.add_parser("render-pages", help="Kết xuất ảnh trang mục tiêu cho AI Vision")
    p_render.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    p_render.add_argument("--pages", required=True, help="Danh sách trang/dải trang, ví dụ 1-12,240-250")
    p_render.add_argument("--out-dir", required=True, help="Thư mục đầu ra cho ảnh PNG")
    p_render.add_argument("--mode", choices=["grid", "single"], default="single", help="Chế độ kết xuất")
    p_render.add_argument("--dpi", type=int, default=None, help="Độ phân giải DPI (mặc định 96 cho grid, 180 cho single)")
    p_render.add_argument("--crop", default=None, help="Khung cắt tỷ lệ chuẩn hóa left,top,width,height trong [0,1]")
    p_render.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")

    # 2.3 verify-anchors
    p_anchors = sub.add_parser("verify-anchors", help="Hiệu chuẩn độ lệch số trang đa điểm mốc")
    p_anchors.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    p_anchors.add_argument("--anchors", required=True, help="Đường dẫn tệp JSON danh sách điểm mốc")
    p_anchors.add_argument("--out", required=True, help="Đường dẫn tệp JSON đầu ra (calibration.json)")
    p_anchors.add_argument("--window", type=int, default=25, help="Bán kính cửa sổ tìm kiếm trang mốc")
    p_anchors.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")

    # 2.4 stitch-chunks
    p_stitch = sub.add_parser("stitch-chunks", help="Hợp nhất phân đoạn nhận diện & khử trùng lặp ranh giới")
    p_stitch.add_argument("--chunks", nargs="+", required=True, help="Danh sách tệp JSON phân đoạn")
    p_stitch.add_argument("--source-pdf", required=True, help="Đường dẫn tệp PDF nguồn hoàn chỉnh")
    p_stitch.add_argument("--out", required=True, help="Đường dẫn tệp JSON outline hợp nhất")
    p_stitch.add_argument("--max-depth", type=int, default=None, help="Giới hạn độ sâu tối đa")
    p_stitch.add_argument("--legal-budget", type=int, default=250, help="Ngân sách nút văn bản pháp luật")
    p_stitch.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")

    # 2.5 apply
    p_apply = sub.add_parser("apply", help="Chuẩn hóa cây, ghi nguyên tử & tự kiểm chứng đọc lại")
    p_apply.add_argument("--pdf", required=True, help="Đường dẫn tệp PDF nguồn")
    p_apply.add_argument("--outline", required=True, help="Đường dẫn tệp outline.json")
    p_apply.add_argument("--out", default=None, help="Đường dẫn tệp PDF đầu ra")
    p_apply.add_argument(
        "--if-exists",
        choices=["suffix", "overwrite", "error"],
        default="suffix",
        help="Chính sách khi tệp đích đã tồn tại",
    )
    p_apply.add_argument("--in-place", action="store_true", help="Ghi đè trực tiếp tệp gốc (bắt buộc tạo .bak.pdf; cấm trên tệp ký số)")
    p_apply.add_argument("--mode", choices=["replace", "merge", "append"], default="replace", help="Chế độ ghép với bookmark cũ")
    p_apply.add_argument("--max-depth", type=int, default=None, help="Giới hạn độ sâu tối đa")
    p_apply.add_argument("--legal-budget", type=int, default=250, help="Ngân sách nút văn bản pháp luật (0 để tắt)")
    p_apply.add_argument("--no-open-panel", action="store_true", help="Không tự thiết lập /PageMode /UseOutlines")
    p_apply.add_argument(
        "--collapse-level",
        default="auto",
        help="Mức thu gọn nhánh con mặc định: 'auto' (mở hết khi <=25 mục hoặc 1 cấp; thu gọn cấp 2+ khi >25 mục & >=2 cấp) hoặc 0..10",
    )
    p_apply.add_argument(
        "--recalibrate-offset",
        default=None,
        help="Dịch lại độ lệch trang theo phân đoạn trong 1 lượt từ printed_page (vd: '+2', 'arabic:+2,roman:-1', 'roman=@0,arabic=@4')",
    )
    p_apply.add_argument("--allow-signed", action="store_true", help="Cho phép xuất bản sao từ tệp có chữ ký số (đã được người dùng đồng ý)")
    p_apply.add_argument("--allow-unlock-copy", action="store_true", help="Cho phép xuất bản sao từ tệp khóa quyền chỉnh sửa")
    p_apply.add_argument("--password-env", default=None, help="Tên biến môi trường chứa mật khẩu PDF")

    return parser


_VALUE_OPTS_ALLOWING_LEADING_DASH = frozenset({"--pages", "--crop", "--recalibrate-offset"})
_KNOWN_CLI_FLAGS = frozenset(
    {
        "-h",
        "--help",
        "--pdf",
        "--out",
        "--pages",
        "--chunk-size",
        "--chunk-overlap",
        "--max-candidates",
        "--password-env",
        "--out-dir",
        "--mode",
        "--dpi",
        "--crop",
        "--anchors",
        "--window",
        "--chunks",
        "--source-pdf",
        "--max-depth",
        "--legal-budget",
        "--outline",
        "--if-exists",
        "--in-place",
        "--no-open-panel",
        "--allow-signed",
        "--allow-unlock-copy",
        "--collapse-level",
        "--recalibrate-offset",
    }
)


def _normalize_negative_option_values(argv: list[str]) -> list[str]:
    """Attach leading-dash values (e.g. '-2', '--1', '-0.1,0,0.5,0.5', '-3') to their option via '='
    so argparse passes them to our structured Exit 2 JSON validators instead of raw stderr usage errors.
    """
    out: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        tok = argv[i]
        if (
            tok in _VALUE_OPTS_ALLOWING_LEADING_DASH
            and i + 1 < n
            and argv[i + 1].startswith("-")
            and argv[i + 1] not in _KNOWN_CLI_FLAGS
        ):
            out.append(f"{tok}={argv[i + 1]}")
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(_normalize_negative_option_values(raw_argv))

    if args.command == "probe":
        return _handle_probe(args)
    if args.command == "render-pages":
        return _handle_render_pages(args)
    if args.command == "verify-anchors":
        return _handle_verify_anchors(args)
    if args.command == "stitch-chunks":
        return _handle_stitch_chunks(args)
    if args.command == "apply":
        return _handle_apply(args)
    return _cmd_not_implemented(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
