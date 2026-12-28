"""Per-span legacy Vietnamese encoding decoder (TCVN3 / VNI-Windows),
Unicode NFC normalizer, title hygiene cleaner, and TextLayerHealth scorer.

Implements TextLayerHealth fields per specs/001-auto-pdf-bookmark/data-model.md.
"""

from __future__ import annotations

import errno
import os
import re
import statistics
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Sequence

import pymupdf

# Disable background image decoding/copying on every page.get_text('dict', ...) call
TEXT_DICT_NO_IMAGES_FLAGS: int = int(pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)

# Standard TCVN3 (ABC / TCVN 5712:1993) single-byte mapping to Unicode NFC
_TCVN3_MAP: dict[str, str] = {
    "\xa1": "Ă",
    "\xa2": "Â",
    "\xa3": "Ê",
    "\xa4": "Ô",
    "\xa5": "Ơ",
    "\xa6": "Ư",
    "\xa7": "Đ",
    "\xa8": "ă",
    "\xa9": "â",
    "\xaa": "ê",
    "\xab": "ô",
    "\xac": "ơ",
    "\xad": "ư",
    "\xae": "đ",
    # a
    "\xb5": "à",
    "\xb6": "ả",
    "\xb7": "ã",
    "\xb8": "á",
    "\xb9": "ạ",
    # ă
    "\xbb": "ằ",
    "\xbc": "ẳ",
    "\xbd": "ẵ",
    "\xbe": "ắ",
    "\xc6": "ặ",
    # â
    "\xc7": "ầ",
    "\xc8": "ẩ",
    "\xc9": "ẫ",
    "\xca": "ấ",
    "\xcb": "ậ",
    # e
    "\xcc": "è",
    "\xce": "ẻ",
    "\xcf": "ẽ",
    "\xd0": "é",
    "\xd1": "ẹ",
    # ê
    "\xd2": "ề",
    "\xd3": "ể",
    "\xd4": "ễ",
    "\xd5": "ế",
    "\xd6": "ệ",
    # i
    "\xd7": "ì",
    "\xd8": "ỉ",
    "\xdc": "ĩ",
    "\xdd": "í",
    "\xde": "ị",
    # o
    "\xdf": "ò",
    "\xe1": "ỏ",
    "\xe2": "õ",
    "\xe3": "ó",
    "\xe4": "ọ",
    # ô
    "\xe5": "ồ",
    "\xe6": "ổ",
    "\xe7": "ỗ",
    "\xe8": "ố",
    "\xe9": "ộ",
    # ơ
    "\xea": "ờ",
    "\xeb": "ở",
    "\xec": "ỡ",
    "\xed": "ớ",
    "\xee": "ợ",
    # u
    "\xef": "ù",
    "\xf1": "ủ",
    "\xf2": "ũ",
    "\xf3": "ú",
    "\xf4": "ụ",
    # ư
    "\xf5": "ừ",
    "\xf6": "ử",
    "\xf7": "ữ",
    "\xf8": "ứ",
    "\xf9": "ự",
    # y
    "\xfa": "ỳ",
    "\xfb": "ỷ",
    "\xfc": "ỹ",
    "\xfd": "ý",
    "\xfe": "ỵ",
}

# VNI-Windows 2-character vowel + diacritic combinations
_VNI_TWO_CHAR: dict[str, str] = {}

def _register_vni_pair(base: str, marks: dict[str, str]) -> None:
    for suffix, out in marks.items():
        _VNI_TWO_CHAR[base + suffix] = out
        # Support mixed-case suffix (e.g. Title Case 'A' + lowercase mark or uppercase mark)
        if base.isupper():
            _VNI_TWO_CHAR[base + suffix.lower()] = out.upper()
            _VNI_TWO_CHAR[base + suffix.upper()] = out.upper()


# Plain vowels: a, e, o, u, y + tones (ù=sắc, ø=huyền, û=hỏi, õ=ngã, ï=nặng)
_register_vni_pair("a", {"\xf9": "á", "\xf8": "à", "\xfb": "ả", "\xf5": "ã", "\xef": "ạ"})
_register_vni_pair("A", {"\xd9": "Á", "\xd8": "À", "\xdb": "Ả", "\xd5": "Ã", "\xcf": "Ạ"})
_register_vni_pair("e", {"\xf9": "é", "\xf8": "è", "\xfb": "ẻ", "\xf5": "ẽ", "\xef": "ẹ"})
_register_vni_pair("E", {"\xd9": "É", "\xd8": "È", "\xdb": "Ẻ", "\xd5": "Ẽ", "\xcf": "Ẹ"})
_register_vni_pair("o", {"\xf9": "ó", "\xf8": "ò", "\xfb": "ỏ", "\xf5": "õ", "\xef": "ọ"})
_register_vni_pair("O", {"\xd9": "Ó", "\xd8": "Ò", "\xdb": "Ỏ", "\xd5": "Õ", "\xcf": "Ọ"})
_register_vni_pair("u", {"\xf9": "ú", "\xf8": "ù", "\xfb": "ủ", "\xf5": "ũ", "\xef": "ụ"})
_register_vni_pair("U", {"\xd9": "Ú", "\xd8": "Ù", "\xdb": "Ủ", "\xd5": "Ũ", "\xcf": "Ụ"})
_register_vni_pair("y", {"\xf9": "ý", "\xf8": "ỳ", "\xfb": "ỷ", "\xf5": "ỹ", "\xef": "ỵ"})
_register_vni_pair("Y", {"\xd9": "Ý", "\xd8": "Ỳ", "\xdb": "Ỷ", "\xd5": "Ỹ", "\xcf": "Ỵ"})

# Circumflex vowels: â, ê, ô (â=bare, á=sắc, à=huyền, å=hỏi, ã=ngã, ä=nặng)
_register_vni_pair("a", {"\xe2": "â", "\xe1": "ấ", "\xe0": "ầ", "\xe5": "ẩ", "\xe3": "ẫ", "\xe4": "ậ"})
_register_vni_pair("A", {"\xc2": "Â", "\xc1": "Ấ", "\xc0": "Ầ", "\xc5": "Ẩ", "\xc3": "Ẫ", "\xc4": "Ậ"})
_register_vni_pair("e", {"\xe2": "ê", "\xe1": "ế", "\xe0": "ề", "\xe5": "ể", "\xe3": "ễ", "\xe4": "ệ"})
_register_vni_pair("E", {"\xc2": "Ê", "\xc1": "Ế", "\xc0": "Ề", "\xc5": "Ể", "\xc3": "Ễ", "\xc4": "Ệ"})
_register_vni_pair("o", {"\xe2": "ô", "\xe1": "ố", "\xe0": "ồ", "\xe5": "ổ", "\xe3": "ỗ", "\xe4": "ộ"})
_register_vni_pair("O", {"\xc2": "Ô", "\xc1": "Ố", "\xc0": "Ồ", "\xc5": "Ổ", "\xc3": "Ỗ", "\xc4": "Ộ"})

# Breve vowel: ă (ê=bare, é=sắc, è=huyền, ú=hỏi, ü=ngã, ë=nặng)
_register_vni_pair("a", {"\xea": "ă", "\xe9": "ắ", "\xe8": "ằ", "\xfa": "ẳ", "\xfc": "ẵ", "\xeb": "ặ"})
_register_vni_pair("A", {"\xca": "Ă", "\xc9": "Ắ", "\xc8": "Ằ", "\xda": "Ẳ", "\xdc": "Ẵ", "\xcb": "Ặ"})

# Horn vowels: ơ (\xf4/\xd4) and ư (\xf6/\xd6) + tones
_register_vni_pair("\xf4", {"\xf9": "ớ", "\xf8": "ờ", "\xfb": "ở", "\xf5": "ỡ", "\xef": "ợ"})
_register_vni_pair("\xd4", {"\xd9": "Ớ", "\xd8": "Ờ", "\xdb": "Ở", "\xd5": "Ỡ", "\xcf": "Ợ"})
_register_vni_pair("\xf6", {"\xf9": "ứ", "\xf8": "ừ", "\xfb": "ử", "\xf5": "ữ", "\xef": "ự"})
_register_vni_pair("\xd6", {"\xd9": "Ứ", "\xd8": "Ừ", "\xdb": "Ử", "\xd5": "Ữ", "\xcf": "Ự"})

# VNI-Windows single-character letters
_VNI_ONE_CHAR: dict[str, str] = {
    "\xf1": "đ",
    "\xd1": "Đ",
    "\xf4": "ơ",
    "\xd4": "Ơ",
    "\xf6": "ư",
    "\xd6": "Ư",
    "\xed": "í",
    "\xcd": "Í",
    "\xec": "ì",
    "\xcc": "Ì",
    "\xe6": "ỉ",
    "\xc6": "Ỉ",
    "\xf3": "ĩ",
    "\xd3": "Ĩ",
    "\xf2": "ị",
    "\xd2": "Ị",
    "\xee": "ỵ",
    "\xce": "Ỵ",
}

_FONT_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")
_UNICODE_WS_RE = re.compile(r"[\u00a0\u1680\u2000-\u200b\u202f\u205f\u3000\ufeff]")
_CONTROL_WS_RE = re.compile(r"[\r\n\t]+")
_CONTROL_STRIP_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_LITERAL_ESCAPE_RE = re.compile(r"\\(?:u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2})")
_SCANNER_BULLET_CHARS = "\u2219\u00b7\u2022\u25cf\u25aa"
_SCANNER_BULLET_TRAIL_RE = re.compile(rf"\s*[{_SCANNER_BULLET_CHARS}]+\s*$")
_SCANNER_BULLET_INTERIOR_RUN_RE = re.compile(rf"\s*[{_SCANNER_BULLET_CHARS}]{{2,}}\s*")
# Dot / scanner-bullet leaders & trailing page numbers (Arabic or Roman) after leaders or >=2 spaces
_LEADER_AND_PAGE_RE = re.compile(
    rf"(?:\s*(?:\.{{2,}}|\u2026+|(?:\.\s+){{2,}}\.?|[{_SCANNER_BULLET_CHARS}]{{2,}}|(?:[{_SCANNER_BULLET_CHARS}]\s+){{2,}}[{_SCANNER_BULLET_CHARS}]?|-{{4,}}|_{{3,}})\s*(?:[ivxlcdmIVXLCDM]{{1,7}}|\d{{1,5}})?\s*)$"
)
_SPACED_TRAILING_PAGE_RE = re.compile(r"\s{2,}(?:[ivxlcdmIVXLCDM]{1,6}|\d{1,4})\s*$")
_YEAR_RANGE_END_RE = re.compile(r"(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}\s*$")
_BROKEN_OCR_TOKEN_RE = re.compile(
    r"(?:[A-Za-zÀ-ỹ]+['`^~][A-Za-zÀ-ỹ]+|[A-Za-z]{2,}\d[A-Za-z]{1,})"
)
_OCR_PRODUCER_RE = re.compile(r"abbyy|finereader|tesseract|ocrmypdf|omnipage|readiris|paper\s+capture|\bocr\b", re.IGNORECASE)


def _strip_subset_prefix(font_name: str) -> str:
    return _FONT_SUBSET_PREFIX_RE.sub("", (font_name or "").strip())


def detect_legacy_font(font_name: str | None) -> str | None:
    """Identify whether a PDF span font name belongs to TCVN3 or VNI-Windows."""
    if not font_name:
        return None
    base = _strip_subset_prefix(font_name)
    low = base.lower()
    if low.startswith(".vn"):
        return "TCVN3"
    if low.startswith("vni-") or low.startswith("vni_") or low.startswith("vni "):
        return "VNI-Windows"
    return None


def is_tcvn3_all_caps_font(font_name: str | None) -> bool:
    """Return True for all-caps TCVN3 fonts such as .VnTimeH, .VnArialH."""
    if not font_name:
        return False
    base = _strip_subset_prefix(font_name)
    return bool(re.match(r"^\.vn[a-z0-9_-]*h$", base, flags=re.IGNORECASE))


def normalize_nfc(text: str) -> str:
    """Normalize whitespace variants, Arial soft-hyphen artifacts, and convert to Unicode NFC."""
    if not text:
        return ""
    cleaned = _UNICODE_WS_RE.sub(" ", text).replace("\u00ad", "-")
    return unicodedata.normalize("NFC", cleaned)


def needs_gap_space(
    acc_text: str,
    next_text: str,
    dx: float,
    prev_size: float,
    cur_size: float,
) -> bool:
    """Return True when a horizontal word-gap space should be synthesized between adjacent spans.

    Never inserts a space when boundary whitespace already exists, when next_text starts with
    a combining diacritical mark (protecting stacked Vietnamese diacritics), or when dx does not
    exceed max(1.5, min(prev_size, cur_size) * 0.15).
    """
    if not acc_text or not next_text:
        return False
    if acc_text[-1].isspace() or next_text[0].isspace():
        return False
    if unicodedata.category(next_text[0]) in ("Mn", "Mc"):
        return False
    min_sz = min(float(prev_size), float(cur_size))
    return float(dx) > max(1.5, min_sz * 0.15)


def decode_tcvn3(text: str, *, all_caps: bool = False) -> str:
    """Decode a TCVN3 (ABC) encoded string to clean Unicode NFC."""
    if not text:
        return ""
    out_chars = [_TCVN3_MAP.get(ch, ch) for ch in text]
    decoded = "".join(out_chars)
    if all_caps:
        decoded = decoded.upper()
    return normalize_nfc(decoded)


def decode_vni(text: str) -> str:
    """Decode a VNI-Windows encoded string to clean Unicode NFC."""
    if not text:
        return ""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if i + 1 < n:
            pair = text[i : i + 2]
            mapped = _VNI_TWO_CHAR.get(pair)
            if mapped is not None:
                out.append(mapped)
                i += 2
                continue
        ch = text[i]
        out.append(_VNI_ONE_CHAR.get(ch, ch))
        i += 1
    return normalize_nfc("".join(out))


def decode_span_text(text: str, font_name: str | None) -> str:
    """Decode a single PDF span based on its font, leaving Unicode spans untouched."""
    if not text:
        return ""
    encoding = detect_legacy_font(font_name)
    if encoding == "TCVN3":
        return decode_tcvn3(text, all_caps=is_tcvn3_all_caps_font(font_name))
    if encoding == "VNI-Windows":
        return decode_vni(text)
    return normalize_nfc(text)


def strip_vietnamese_diacritics(text: str) -> str:
    """Convert Vietnamese text to ASCII-folded lowercase for fuzzy anchor matching."""
    if not text:
        return ""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", replaced)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return stripped.lower()


def clean_title(text: str) -> str:
    """Clean a bookmark/ToC title while preserving NFC, verbatim spelling, and acronyms (UBND/HĐQT)."""
    if not text:
        return ""
    s = _UNICODE_WS_RE.sub(" ", text)
    s = _CONTROL_WS_RE.sub(" ", s)
    s = _LITERAL_ESCAPE_RE.sub("", s)
    s = _CONTROL_STRIP_RE.sub("", s)
    s = unicodedata.normalize("NFC", s).strip()

    # Repeatedly strip dot/scanner-bullet leaders + trailing page labels (preserving year ranges)
    while True:
        new_s = _LEADER_AND_PAGE_RE.sub("", s).strip()
        if new_s != s:
            s = new_s
            continue
        new_sb = _SCANNER_BULLET_TRAIL_RE.sub("", s).strip()
        if new_sb != s:
            s = new_sb
            continue
        if not _YEAR_RANGE_END_RE.search(s):
            new_s2 = _SPACED_TRAILING_PAGE_RE.sub("", s).strip()
            if new_s2 != s:
                s = new_s2
                continue
        break

    # Remove consecutive interior scanner-bullet runs (e.g., "Chương 4 ∙∙ Phân tích")
    s = _SCANNER_BULLET_INTERIOR_RUN_RE.sub(" ", s)
    # Collapse interior multi-spaces and strip lingering trailing separator dots/bullets
    s = re.sub(r"\s{2,}", " ", s).strip()
    s = re.sub(rf"\s*(?:\.{{2,}}|\u2026+|[{_SCANNER_BULLET_CHARS}]+)\s*$", "", s).strip()
    return unicodedata.normalize("NFC", s)


# Deterministic Vietnamese dictionary collation tables (FR-007)
_VN_PRIMARY_SEQUENCE = (
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "a", "ă", "â", "b", "c", "d", "đ", "e", "ê", "f",
    "g", "h", "i", "j", "k", "l", "m", "n", "o", "ô",
    "ơ", "p", "q", "r", "s", "t", "u", "ư", "v", "w",
    "x", "y", "z",
)
_VN_PRIMARY_RANK: dict[str, int] = {ch: idx for idx, ch in enumerate(_VN_PRIMARY_SEQUENCE)}

_VN_VOWEL_TONES: dict[str, tuple[str, ...]] = {
    "a": ("a", "à", "ả", "ã", "á", "ạ"),
    "ă": ("ă", "ằ", "ẳ", "ẵ", "ắ", "ặ"),
    "â": ("â", "ầ", "ẩ", "ẫ", "ấ", "ậ"),
    "e": ("e", "è", "ẻ", "ẽ", "é", "ẹ"),
    "ê": ("ê", "ề", "ể", "ễ", "ế", "ệ"),
    "i": ("i", "ì", "ỉ", "ĩ", "í", "ị"),
    "o": ("o", "ò", "ỏ", "õ", "ó", "ọ"),
    "ô": ("ô", "ồ", "ổ", "ỗ", "ố", "ộ"),
    "ơ": ("ơ", "ờ", "ở", "ỡ", "ớ", "ợ"),
    "u": ("u", "ù", "ủ", "ũ", "ú", "ụ"),
    "ư": ("ư", "ừ", "ử", "ữ", "ứ", "ự"),
    "y": ("y", "ỳ", "ỷ", "ỹ", "ý", "ỵ"),
}

# Maps lowercase NFC char -> (primary_rank, tone_rank, uppercase_bucket)
_VN_CHAR_COLLATE: dict[str, tuple[int, int, str]] = {}
for _ch, _rank in _VN_PRIMARY_RANK.items():
    _bucket = "#" if _ch.isdigit() else _ch.upper()
    _VN_CHAR_COLLATE[_ch] = (_rank, 0, _bucket)
for _base, _forms in _VN_VOWEL_TONES.items():
    _base_rank = _VN_PRIMARY_RANK[_base]
    _base_bucket = _base.upper()
    for _tone_rank, _form in enumerate(_forms):
        _VN_CHAR_COLLATE[_form] = (_base_rank, _tone_rank, _base_bucket)

VIETNAMESE_BUCKET_ORDER: dict[str, int] = {
    ch.upper(): idx for idx, ch in enumerate(_VN_PRIMARY_SEQUENCE[10:])
}
VIETNAMESE_BUCKET_ORDER["#"] = len(VIETNAMESE_BUCKET_ORDER)

_VN_WORD_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _split_headword_qualifier(cleaned_nfc: str) -> tuple[str, str]:
    """Split a clean NFC title into (primary_headword, parenthetical_qualifier) at the first '('
    that follows at least one alphanumeric character so base headwords with '(rễ)' sort before compounds.
    """
    for idx, ch in enumerate(cleaned_nfc):
        if ch == "(" and any(c.isalnum() for c in cleaned_nfc[:idx]):
            return cleaned_nfc[:idx].strip(), cleaned_nfc[idx + 1 :].strip()
    return cleaned_nfc, ""


def _encode_vn_words(segment: str) -> tuple[tuple[tuple[int, ...], tuple[int, ...]], ...]:
    words = _VN_WORD_TOKEN_RE.findall(segment.lower())
    encoded: list[tuple[tuple[int, ...], tuple[int, ...]]] = []
    for word in words:
        prim: list[int] = []
        tones: list[int] = []
        for ch in word:
            entry = _VN_CHAR_COLLATE.get(ch)
            if entry is not None:
                prim.append(entry[0])
                tones.append(entry[1])
            else:
                prim.append(1000 + ord(ch))
                tones.append(0)
        encoded.append((tuple(prim), tuple(tones)))
    return tuple(encoded)


def vietnamese_sort_key(
    title: str,
) -> tuple[
    tuple[tuple[tuple[int, ...], tuple[int, ...]], ...],
    tuple[tuple[tuple[int, ...], tuple[int, ...]], ...],
    str,
]:
    """Deterministic Vietnamese dictionary collation key (FR-007).

    Normalizes to NFC, splits primary headword before parenthetical qualifiers '(',
    and compares word-by-word using Vietnamese alphabet order (0..9 < a < ă < â ... d < đ ... u < ư ... z)
    and tone hierarchy (ngang < huyền < hỏi < ngã < sắc < nặng).
    """
    cleaned = clean_title(str(title or ""))
    headword, qualifier = _split_headword_qualifier(cleaned)
    return (
        _encode_vn_words(headword),
        _encode_vn_words(qualifier),
        cleaned.casefold(),
    )


def vietnamese_letter_bucket(title: str) -> str:
    """Return the Vietnamese primary letter bucket ('A', 'Ă', 'Â', ..., 'D', 'Đ', ..., 'Z', or '#')
    derived from the first alphanumeric character of the title's headword (stripping tone marks
    while preserving diacritic letters Ă, Â, Đ, Ê, Ô, Ơ, Ư).
    """
    cleaned = clean_title(str(title or ""))
    headword, _ = _split_headword_qualifier(cleaned)
    for ch in headword:
        if ch.isalnum():
            low = ch.lower()
            entry = _VN_CHAR_COLLATE.get(low)
            if entry is not None:
                return entry[2]
            return ch.upper() if ch.isalpha() else "#"
    return "#"


# Bounded transient Windows cloud-sync/antivirus file-lock retry policy (FR-010 / data-model.md)
DEFAULT_REPLACE_RETRY_DELAYS: tuple[float, ...] = (0.15, 0.30, 0.60, 1.00, 1.50)
DEFAULT_UNLINK_RETRY_DELAYS: tuple[float, ...] = (0.10, 0.25, 0.50)
RETRYABLE_LOCK_WINERRORS: frozenset[int] = frozenset({5, 32})
RETRYABLE_LOCK_ERRNOS: frozenset[int] = frozenset({errno.EACCES, errno.EBUSY})


def _is_transient_file_lock_error(exc: OSError) -> bool:
    """Return True iff exc represents a transient Windows/POSIX sharing or access-denied lock."""
    if isinstance(exc, PermissionError):
        return True
    if getattr(exc, "winerror", None) in RETRYABLE_LOCK_WINERRORS:
        return True
    if getattr(exc, "errno", None) in RETRYABLE_LOCK_ERRNOS:
        return True
    return False


def atomic_replace_with_retry(
    src: Path | str,
    dst: Path | str,
    *,
    delays: Sequence[float] = DEFAULT_REPLACE_RETRY_DELAYS,
    sleep_fn: Callable[[float], None] | None = None,
) -> int:
    """Atomically replace dst with src via os.replace, retrying bounded transient lock errors.

    Invokes os.replace via module attribute lookup (never `from os import replace`)
    so monkeypatch.setattr(os, "replace", ...) works cleanly. Adds 0 sleeps on unlocked paths.
    Returns the number of retries performed.
    """
    src_str = str(src)
    dst_str = str(dst)
    retries = 0
    for delay in delays:
        try:
            os.replace(src_str, dst_str)
            return retries
        except OSError as exc:
            if not _is_transient_file_lock_error(exc):
                raise
            retries += 1
            (sleep_fn if sleep_fn is not None else time.sleep)(delay)
    os.replace(src_str, dst_str)
    return retries


def unlink_with_retry(
    path: Path | str,
    *,
    delays: Sequence[float] = DEFAULT_UNLINK_RETRY_DELAYS,
    sleep_fn: Callable[[float], None] | None = None,
) -> bool:
    """Delete a temporary file via os.unlink with bounded retry for transient AV/cloud locks.

    Treats FileNotFoundError as already cleaned (returns True). Returns False without
    raising if the file remains locked or encounters a non-lock OSError.
    """
    path_str = str(path)
    for delay in delays:
        try:
            os.unlink(path_str)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            if not _is_transient_file_lock_error(exc):
                return False
            (sleep_fn if sleep_fn is not None else time.sleep)(delay)
    try:
        os.unlink(path_str)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _is_safe_script_char(ch: str) -> bool:
    """Return True if ch belongs to standard Latin/Vietnamese, punctuation, math, symbol, or CJK blocks."""
    cp = ord(ch)
    return (
        (0x0020 <= cp <= 0x024F)  # Basic Latin, Latin-1 Supplement, Latin Extended-A/B
        or (0x02B0 <= cp <= 0x036F)  # Spacing Modifier Letters, Combining Diacritical Marks
        or (0x1E00 <= cp <= 0x1EFF)  # Latin Extended Additional (Vietnamese precomposed)
        or (0x2000 <= cp <= 0x20CF)  # General Punctuation, Super/Subscripts, Currency
        or (0x2100 <= cp <= 0x23FF)  # Letterlike, Number Forms, Arrows, Math, Misc Technical
        or (0x2460 <= cp <= 0x26FF)  # Enclosed Alphanumerics, Box Drawing, Geometric, Symbols
        or (0x2C60 <= cp <= 0x2C7F)  # Latin Extended-C
        or (0x3000 <= cp <= 0x303F)  # CJK Symbols and Punctuation
        or (0x4E00 <= cp <= 0x9FFF)  # CJK Unified Ideographs
        or (0xA720 <= cp <= 0xA7FF)  # Latin Extended-D
        or (0xFB00 <= cp <= 0xFB06)  # Latin Presentation Ligatures (fi, fl, ...)
        or (0xFF00 <= cp <= 0xFFEF)  # Halfwidth and Fullwidth Forms
    )


def score_exotic_script(text: str) -> float:
    """Compute proportion [0.0, 1.0] of non-whitespace chars outside safe Latin/VN/CJK/symbol blocks."""
    if not text:
        return 0.0
    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return 0.0
    exotic = sum(1 for ch in non_ws if not _is_safe_script_char(ch))
    return round(exotic / len(non_ws), 4)


def score_mojibake(text: str) -> float:
    """Score the proportion [0.0, 1.0] of mojibake, PUA, replacement, or fake-OCR tokens."""
    if not text:
        return 0.0
    non_ws = [ch for ch in text if not ch.isspace()]
    if not non_ws:
        return 0.0

    bad_chars = 0
    for ch in non_ws:
        cp = ord(ch)
        if ch == "\ufffd" or (0xE000 <= cp <= 0xF8FF) or cp < 0x20 or (0x7F <= cp <= 0x9F):
            bad_chars += 1

    char_ratio = bad_chars / len(non_ws)

    tokens = re.findall(r"\S+", text)
    broken_tokens = 0
    for tok in tokens:
        if "\ufffd" in tok or any(0xE000 <= ord(c) <= 0xF8FF for c in tok):
            broken_tokens += 1
        elif _BROKEN_OCR_TOKEN_RE.search(tok):
            # Ignore common short technical tags like v1, 3D, H2O
            if not re.match(r"^(?:v\d+|3d|2d|h2o|co2|b2b|b2c|p\d+)$", tok, re.IGNORECASE):
                broken_tokens += 1

    token_ratio = (broken_tokens / len(tokens)) if tokens else 0.0
    return round(min(1.0, max(char_ratio, token_ratio * 0.85)), 4)


def _sample_page_indices(page_count: int, max_samples: int = 30) -> list[int]:
    if page_count <= max_samples:
        return list(range(page_count))
    indices: set[int] = set()
    # Always inspect first 6 and last 6 pages (front/back ToC & legacy fonts)
    for i in range(min(6, page_count)):
        indices.add(i)
    for i in range(max(0, page_count - 6), page_count):
        indices.add(i)
    # Evenly sample across the remainder
    remaining = max_samples - len(indices)
    if remaining > 0:
        step = page_count / (remaining + 1)
        for k in range(1, remaining + 1):
            indices.add(min(page_count - 1, int(round(k * step))))
    return sorted(indices)


def _page_full_image_coverage(page: pymupdf.Page) -> float:
    """Compute the largest single-image coverage ratio relative to page area."""
    page_area = abs(page.rect.width * page.rect.height)
    if page_area <= 0:
        return 0.0
    max_cov = 0.0
    try:
        img_infos = page.get_image_info(xrefs=False)
    except Exception:
        return 0.0
    for info in img_infos:
        bbox = info.get("bbox")
        if not bbox:
            continue
        rect = pymupdf.Rect(bbox) & page.rect
        if rect.is_empty:
            continue
        cov = abs(rect.width * rect.height) / page_area
        if cov > max_cov:
            max_cov = cov
    return min(1.0, max_cov)


def extract_page_decoded_text(page: pymupdf.Page) -> tuple[str, set[str]]:
    """Extract page text decoded per-span for legacy VN fonts, returning (text, legacy_fonts)."""
    legacy_found: set[str] = set()
    lines_out: list[str] = []
    text_dict = page.get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            direction = line.get("dir", (1.0, 0.0))
            is_horiz = abs(float(direction[1])) <= 0.05
            parts: list[str] = []
            prev_x1: float | None = None
            prev_size: float = 0.0
            for span in line.get("spans", []):
                font = span.get("font", "")
                enc = detect_legacy_font(font)
                if enc:
                    legacy_found.add(enc)
                raw = span.get("text", "")
                if not raw:
                    continue
                decoded = decode_span_text(raw, font)
                if not decoded:
                    continue
                sp_bbox = span.get("bbox")
                sp_size = float(span.get("size", 11.0))
                if (
                    is_horiz
                    and prev_x1 is not None
                    and sp_bbox is not None
                    and parts
                    and needs_gap_space(parts[-1], decoded, float(sp_bbox[0]) - prev_x1, prev_size, sp_size)
                ):
                    parts.append(" ")
                parts.append(decoded)
                if sp_bbox is not None and decoded.strip():
                    prev_x1 = float(sp_bbox[2])
                    prev_size = sp_size
            line_text = normalize_nfc("".join(parts)).strip()
            if line_text:
                lines_out.append(line_text)
    return "\n".join(lines_out), legacy_found


def _sample_health_page_indices(page_count: int, max_samples: int = 30) -> list[int]:
    """Sample page indices for TextLayerHealth excluding final 2 pages when page_count >= 5 (FR-001)."""
    effective_count = page_count - 2 if page_count >= 5 else page_count
    if effective_count <= 0:
        return []
    if effective_count <= max_samples:
        return list(range(effective_count))
    indices: set[int] = set()
    for i in range(min(6, effective_count)):
        indices.add(i)
    for i in range(max(0, effective_count - 6), effective_count):
        indices.add(i)
    remaining = max_samples - len(indices)
    if remaining > 0:
        step = effective_count / (remaining + 1)
        for k in range(1, remaining + 1):
            indices.add(min(effective_count - 1, int(round(k * step))))
    return sorted(indices)


def _extract_middle_band_text(
    page: pymupdf.Page,
    *,
    y_lo_ratio: float = 0.15,
    y_hi_ratio: float = 0.85,
) -> str:
    """Extract decoded text strictly inside the vertical middle band [y_lo_ratio*h, y_hi_ratio*h]."""
    rect = page.rect
    h = float(rect.height)
    if h <= 0:
        return ""
    y_lo = float(rect.y0) + h * y_lo_ratio
    y_hi = float(rect.y0) + h * y_hi_ratio
    lines_out: list[str] = []
    text_dict = page.get_text("dict", flags=TEXT_DICT_NO_IMAGES_FLAGS)
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            lbbox = line.get("bbox")
            if lbbox:
                mid_y = (float(lbbox[1]) + float(lbbox[3])) * 0.5
                if mid_y < y_lo or mid_y > y_hi:
                    continue
            direction = line.get("dir", (1.0, 0.0))
            is_horiz = abs(float(direction[1])) <= 0.05
            parts: list[str] = []
            prev_x1: float | None = None
            prev_size: float = 0.0
            for span in line.get("spans", []):
                raw = span.get("text", "")
                if not raw:
                    continue
                decoded = decode_span_text(raw, span.get("font", ""))
                if not decoded:
                    continue
                sp_bbox = span.get("bbox")
                sp_size = float(span.get("size", 11.0))
                if (
                    is_horiz
                    and prev_x1 is not None
                    and sp_bbox is not None
                    and parts
                    and needs_gap_space(parts[-1], decoded, float(sp_bbox[0]) - prev_x1, prev_size, sp_size)
                ):
                    parts.append(" ")
                parts.append(decoded)
                if sp_bbox is not None and decoded.strip():
                    prev_x1 = float(sp_bbox[2])
                    prev_size = sp_size
            line_text = normalize_nfc("".join(parts)).strip()
            if line_text:
                lines_out.append(line_text)
    return "\n".join(lines_out)


def _count_missing_tounicode_identity_fonts(
    doc: pymupdf.Document,
    indices: list[int],
) -> int:
    """Count distinct /Identity-H or /Identity-V fonts lacking /ToUnicode across sampled pages (FR-002)."""
    missing_xrefs: set[int] = set()
    checked_xrefs: set[int] = set()
    for idx in indices:
        if idx < 0 or idx >= doc.page_count:
            continue
        page = doc[idx]
        try:
            fonts = page.get_fonts(full=True) or []
        except Exception:
            continue
        for f_info in fonts:
            if not f_info:
                continue
            xref = int(f_info[0]) if len(f_info) > 0 else 0
            if xref <= 0 or xref in checked_xrefs:
                continue
            checked_xrefs.add(xref)
            enc = str(f_info[5] or "").lstrip("/") if len(f_info) > 5 else ""
            if not enc:
                try:
                    ek, ev = doc.xref_get_key(xref, "Encoding")
                    if ek == "name":
                        enc = str(ev).lstrip("/")
                except Exception:
                    pass
            if enc not in ("Identity-H", "Identity-V"):
                continue
            try:
                tk, _tv = doc.xref_get_key(xref, "ToUnicode")
            except Exception:
                continue
            if tk != "null":
                continue
            # Also verify descendant CIDFonts do not carry /ToUnicode
            has_desc_tounicode = False
            try:
                dk, dv = doc.xref_get_key(xref, "DescendantFonts")
                if dk in ("array", "xref") and isinstance(dv, str):
                    for m in re.finditer(r"(\d+)\s+0\s+R", dv):
                        dxref = int(m.group(1))
                        dtk, _dtv = doc.xref_get_key(dxref, "ToUnicode")
                        if dtk != "null":
                            has_desc_tounicode = True
                            break
            except Exception:
                pass
            if not has_desc_tounicode:
                missing_xrefs.add(xref)
    return len(missing_xrefs)


def assess_text_layer_health(
    doc: pymupdf.Document,
    sample_pages: list[int] | None = None,
) -> dict[str, Any]:
    """Assess PDF text layer health per TextLayerHealth schema in data-model.md."""
    page_count = doc.page_count
    if page_count <= 0:
        return {
            "classification": "scanned_image_only",
            "avg_chars_per_page": 0.0,
            "median_middle_chars": 0.0,
            "missing_tounicode_font_count": 0,
            "exotic_script_ratio": 0.0,
            "legacy_fonts_detected": [],
            "mojibake_ratio": 0.0,
            "full_page_image_ratio": 0.0,
            "is_ocr_layered": False,
            "pdf_producer": "",
        }

    indices = sample_pages if sample_pages is not None else _sample_health_page_indices(page_count)
    total_chars = 0
    middle_char_counts: list[int] = []
    full_img_pages = 0
    legacy_fonts: set[str] = set()
    decoded_chunks: list[str] = []

    for idx in indices:
        if idx < 0 or idx >= page_count:
            continue
        page = doc[idx]
        text, page_legacy = extract_page_decoded_text(page)
        legacy_fonts.update(page_legacy)
        char_count = len(re.sub(r"\s+", "", text))
        total_chars += char_count
        if text:
            decoded_chunks.append(text)

        mid_text = _extract_middle_band_text(page)
        middle_char_counts.append(len(re.sub(r"\s+", "", mid_text)))

        if _page_full_image_coverage(page) >= 0.85:
            full_img_pages += 1

    # Also scan final 2 pages for legacy VN fonts so back-of-book TCVN3/VNI ToCs remain detected
    if sample_pages is None and page_count >= 5:
        for tail_idx in (page_count - 2, page_count - 1):
            if tail_idx not in indices:
                _, tail_legacy = extract_page_decoded_text(doc[tail_idx])
                legacy_fonts.update(tail_legacy)

    sampled_n = max(1, len(middle_char_counts))
    avg_chars = round(total_chars / sampled_n, 2)
    median_middle_chars = round(float(statistics.median(middle_char_counts)) if middle_char_counts else 0.0, 2)
    full_img_ratio = round(full_img_pages / sampled_n, 4)
    combined_text = "\n".join(decoded_chunks)
    mojibake = score_mojibake(combined_text)
    missing_tounicode_font_count = _count_missing_tounicode_identity_fonts(doc, indices)
    exotic_script_ratio = score_exotic_script(combined_text)

    if (
        (full_img_ratio >= 0.85 and mojibake >= 0.15)
        or mojibake >= 0.30
        or (missing_tounicode_font_count > 0 and exotic_script_ratio > 0.15)
    ):
        classification = "hybrid_fake_ocr"
    elif median_middle_chars < 15.0 and (
        full_img_ratio >= 0.5 or (avg_chars < 5.0 and median_middle_chars < 5.0)
    ):
        classification = "scanned_image_only"
    elif legacy_fonts:
        classification = "digital_legacy_vn"
    else:
        classification = "digital_clean"

    meta = doc.metadata or {}
    pdf_producer = clean_title(str(meta.get("producer") or ""))[:200]
    raw_creator = clean_title(str(meta.get("creator") or ""))
    has_ocr_producer = bool(
        _OCR_PRODUCER_RE.search(pdf_producer) or _OCR_PRODUCER_RE.search(raw_creator)
    )
    is_ocr_layered = bool(
        classification in ("digital_clean", "digital_legacy_vn")
        and (full_img_ratio >= 0.85 or (full_img_ratio >= 0.50 and has_ocr_producer))
    )

    return {
        "classification": classification,
        "avg_chars_per_page": avg_chars,
        "median_middle_chars": median_middle_chars,
        "missing_tounicode_font_count": missing_tounicode_font_count,
        "exotic_script_ratio": exotic_script_ratio,
        "legacy_fonts_detected": sorted(legacy_fonts),
        "mojibake_ratio": mojibake,
        "full_page_image_ratio": full_img_ratio,
        "is_ocr_layered": is_ocr_layered,
        "pdf_producer": pdf_producer,
    }
