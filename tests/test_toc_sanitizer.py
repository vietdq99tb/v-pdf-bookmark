"""Unit tests for scripts/_toc_sanitizer.py (T008).

Covers stack-preserving hierarchy normalization ([1,3,3,2] -> [1,2,2,2]), 1-based
page bounds validation, NFC/control-character sanitization, consecutive duplicate
removal, and BookmarkOutlineDocument schema validation.
"""

from __future__ import annotations

import unicodedata

import pytest

from _toc_sanitizer import (
    normalize_levels_stack,
    sanitize_entries,
    validate_outline_document,
)


class TestStackPreservingLevelNormalizer:
    def test_preserves_siblings_across_skipped_level(self) -> None:
        # Critical Challenger invariant: [1, 3, 3, 2] -> [1, 2, 2, 2]
        # Naive min(lvl, prev + 1) would produce [1, 2, 3, 2], corrupting sibling Điều 2!
        assert normalize_levels_stack([1, 3, 3, 2]) == [1, 2, 2, 2]

    def test_first_entry_forced_to_level_1(self) -> None:
        assert normalize_levels_stack([3, 3, 4, 2, 3]) == [1, 1, 2, 1, 2]

    def test_complex_multi_skip_tree(self) -> None:
        # Chương(1) -> Điều 1(4) -> Khoản 1(6) -> Điều 2(4) -> Mục 1(2) -> Điều 3(4)
        raw = [1, 4, 6, 4, 2, 4]
        norm = normalize_levels_stack(raw)
        assert norm == [1, 2, 3, 2, 2, 3]
        # Every step must satisfy PyMuPDF set_toc invariant: norm[i] <= norm[i-1] + 1
        assert norm[0] == 1
        for prev, curr in zip(norm, norm[1:]):
            assert curr <= prev + 1
            assert curr >= 1

    def test_already_valid_hierarchy_unchanged(self) -> None:
        raw = [1, 2, 3, 3, 2, 1, 2]
        assert normalize_levels_stack(raw) == raw

    def test_empty_list(self) -> None:
        assert normalize_levels_stack([]) == []


class TestSanitizeEntries:
    def test_sanitizes_nfc_control_chars_bounds_and_duplicates(self) -> None:
        nfd_title = unicodedata.normalize("NFD", "Chương 1:\x00 Tổng\r\nquan .... 5")
        entries = [
            {"level": 1, "title": nfd_title, "page": 5},
            {"level": 1, "title": "Chương 1: Tổng quan", "page": 5},  # duplicate
            {"level": 3, "title": "Điều 1: Phạm vi", "page": 6},
            {"level": 3, "title": "Điều 2: Đối tượng", "page": 7},
            {"level": 2, "title": "   \t  ", "page": 8},  # empty title -> drop
            {"level": 2, "title": "Out of bounds high", "page": 999},  # clamp/drop
            {"level": 2, "title": "Out of bounds low", "page": 0},  # drop
        ]
        cleaned, stats = sanitize_entries(entries, page_count=20)
        assert len(cleaned) == 3
        assert [e["level"] for e in cleaned] == [1, 2, 2]
        assert cleaned[0]["title"] == "Chương 1: Tổng quan"
        assert unicodedata.is_normalized("NFC", cleaned[0]["title"])
        assert all(1 <= e["page"] <= 20 for e in cleaned)
        assert stats["adjustments"] >= 4

    def test_raises_or_empty_when_all_invalid(self) -> None:
        entries = [{"level": 1, "title": "   ", "page": 1}]
        cleaned, _ = sanitize_entries(entries, page_count=5)
        assert cleaned == []


class TestValidateOutlineDocument:
    def test_valid_outline_document_passes(self) -> None:
        doc = {
            "schema_version": "1.0",
            "source_pdf": r"C:\docs\sample.pdf",
            "source_sha256": "a" * 64,
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "legal_budget_capped": False,
            "one_shot_eligible": True,
            "entries": [
                {
                    "level": 1,
                    "title": "Chương 1: Tổng quan",
                    "page": 5,
                    "printed_page": "1",
                    "anchor_verified": True,
                    "warning": None,
                }
            ],
        }
        errors = validate_outline_document(doc, page_count=20)
        assert errors == []

    def test_invalid_schema_version_and_extra_fields_rejected(self) -> None:
        bad_doc = {
            "schema_version": "2.0",
            "source_pdf": "",
            "extraction_tier": "bogus_tier",
            "chunked": "yes",
            "confidence": "super",
            "unknown_key": 123,
            "entries": [],
        }
        errors = validate_outline_document(bad_doc, page_count=10)
        assert len(errors) >= 5

    def test_invalid_node_bounds_rejected(self) -> None:
        bad_doc = {
            "schema_version": "1.0",
            "source_pdf": "sample.pdf",
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "entries": [
                {"level": 0, "title": "", "page": 99},
            ],
        }
        errors = validate_outline_document(bad_doc, page_count=10)
        assert any("level" in e for e in errors)
        assert any("title" in e for e in errors)
        assert any("page" in e for e in errors)

    def test_rejects_one_shot_eligible_true_when_chunked(self) -> None:
        bad_doc = {
            "schema_version": "1.0",
            "source_pdf": "sample.pdf",
            "extraction_tier": "printed_toc",
            "chunked": True,
            "confidence": "high",
            "one_shot_eligible": True,
            "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
        }
        errors = validate_outline_document(bad_doc, page_count=10)
        assert any("one_shot_eligible" in e and "chunked" in e for e in errors)

    @pytest.mark.parametrize("tier", ["body_headings", "scanned_short", "opt_in_ocr"])
    def test_rejects_one_shot_eligible_true_for_non_oneshot_tiers(self, tier: str) -> None:
        bad_doc = {
            "schema_version": "1.0",
            "source_pdf": "sample.pdf",
            "extraction_tier": tier,
            "chunked": False,
            "confidence": "medium",
            "one_shot_eligible": True,
            "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
        }
        errors = validate_outline_document(bad_doc, page_count=10)
        assert any("one_shot_eligible" in e and tier in e for e in errors)

    @pytest.mark.parametrize("ose_val", [False, None])
    def test_allows_one_shot_eligible_false_or_null_for_chunked_body_headings(
        self, ose_val: bool | None
    ) -> None:
        ok_doc = {
            "schema_version": "1.0",
            "source_pdf": "sample.pdf",
            "extraction_tier": "body_headings",
            "chunked": True,
            "confidence": "medium",
            "one_shot_eligible": ose_val,
            "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
        }
        assert validate_outline_document(ok_doc, page_count=10) == []

    def test_t047_rejects_explicit_null_chunks_processed_and_legal_budget_capped(self) -> None:
        """T047: Optional non-nullable fields chunks_processed (array) and legal_budget_capped (boolean)
        MUST reject explicit null values while still allowing omission."""
        base = {
            "schema_version": "1.0",
            "source_pdf": "sample.pdf",
            "extraction_tier": "printed_toc",
            "chunked": False,
            "confidence": "high",
            "entries": [{"level": 1, "title": "Chương 1", "page": 1}],
        }
        # Omitted optional fields remain valid
        assert validate_outline_document(dict(base), page_count=10) == []

        # Explicit null for chunks_processed MUST fail
        bad_chunks = dict(base, chunks_processed=None)
        errs_chunks = validate_outline_document(bad_chunks, page_count=10)
        assert any("chunks_processed" in e for e in errs_chunks)

        # Explicit null for legal_budget_capped MUST fail
        bad_lbc = dict(base, legal_budget_capped=None)
        errs_lbc = validate_outline_document(bad_lbc, page_count=10)
        assert any("legal_budget_capped" in e for e in errs_lbc)

        # Nullable optional fields remain valid when explicitly null
        ok_nullables = dict(
            base,
            source_sha256=None,
            one_shot_eligible=None,
            entries=[
                {
                    "level": 1,
                    "title": "Chương 1",
                    "page": 1,
                    "printed_page": None,
                    "anchor_verified": None,
                    "warning": None,
                }
            ],
        )
        assert validate_outline_document(ok_nullables, page_count=10) == []


class TestLegalAdaptiveBudgetAndMaxDepth:
    def test_thong_tu_30_articles_without_chapters_retains_all_dieu(self) -> None:
        entries = [
            {"level": 1, "title": f"Điều {i}. Quy định thứ {i}", "page": i}
            for i in range(1, 31)
        ]
        cleaned, stats = sanitize_entries(entries, page_count=40, legal_budget=250)
        assert len(cleaned) == 30
        assert stats["legal_budget_capped"] is False
        assert stats["omitted_articles"] == 0

    def test_flat_300_articles_without_higher_tiers_never_empties_tree(self) -> None:
        entries = [
            {"level": 1, "title": f"Điều {i}. Quy định chi tiết", "page": min(i, 100)}
            for i in range(1, 301)
        ]
        cleaned, stats = sanitize_entries(entries, page_count=100, legal_budget=250)
        assert len(cleaned) == 300
        assert stats["legal_budget_capped"] is False
        assert stats["omitted_articles"] == 0

    def test_bo_luat_over_250_nodes_caps_above_dieu_with_flag(self) -> None:
        entries: list[dict] = []
        page = 1
        for ch in range(1, 11):
            entries.append({"level": 1, "title": f"Chương {ch}: Quy định chung phần {ch}", "page": page})
            for sec in range(1, 3):
                entries.append({"level": 2, "title": f"Mục {sec}. Nội dung cụ thể", "page": page})
                for art in range(1, 15):
                    art_num = (ch - 1) * 28 + (sec - 1) * 14 + art
                    entries.append({"level": 3, "title": f"Điều {art_num}. Chi tiết điều khoản", "page": page})
                page += 1
        # Total = 10 chapters + 20 sections + 280 articles = 310 > 250
        assert len(entries) == 310
        cleaned, stats = sanitize_entries(entries, page_count=100, legal_budget=250)
        assert stats["legal_budget_capped"] is True
        assert stats["omitted_articles"] == 280
        assert len(cleaned) == 30
        assert not any(e["title"].startswith("Điều ") for e in cleaned)
        assert cleaned[0]["level"] == 1
        assert max(e["level"] for e in cleaned) == 2

    def test_bo_luat_override_keeps_all_articles(self) -> None:
        entries = [{"level": 1, "title": "Chương 1: Quy định chung", "page": 1}]
        entries.extend(
            {"level": 2, "title": f"Điều {i}. Nội dung", "page": (i % 50) + 1}
            for i in range(1, 270)
        )
        cleaned, stats = sanitize_entries(
            entries, page_count=60, legal_budget=250, force_include_articles=True
        )
        assert stats["legal_budget_capped"] is False
        assert len(cleaned) == 270

    def test_max_depth_truncation_preserves_hierarchy_invariants(self) -> None:
        entries = [
            {"level": 1, "title": "Phần I", "page": 1},
            {"level": 2, "title": "Chương 1", "page": 2},
            {"level": 3, "title": "1.1 Mục nhỏ", "page": 3},
            {"level": 4, "title": "1.1.1 Chi tiết sâu", "page": 4},
            {"level": 2, "title": "Chương 2", "page": 6},
            {"level": 3, "title": "2.1 Mục nhỏ hai", "page": 7},
        ]
        cleaned, stats = sanitize_entries(entries, page_count=20, max_depth=2)
        assert [e["title"] for e in cleaned] == ["Phần I", "Chương 1", "Chương 2"]
        assert [e["level"] for e in cleaned] == [1, 2, 2]
        assert stats["dropped_depth"] == 3


class TestHierarchyOrderingWarningsV110:
    def test_child_before_parent_emits_non_blocking_warning(self) -> None:
        entries = [
            {"level": 1, "title": "Chương 1: Tổng quan", "page": 10},
            {"level": 2, "title": "1.1 Mục con trước trang cha", "page": 8},
            {"level": 2, "title": "1.2 Mục con hợp lệ", "page": 12},
        ]
        cleaned, stats = sanitize_entries(entries, page_count=30)
        # Non-blocking: all 3 entries are retained
        assert len(cleaned) == 3
        assert [e["page"] for e in cleaned] == [10, 8, 12]
        h_warns = stats["hierarchy_warnings"]
        assert len(h_warns) >= 1
        assert any("1.1 Mục con trước trang cha" in w and "8" in w and "10" in w for w in h_warns)
        assert cleaned[1].get("warning") is not None
        assert cleaned[0].get("warning") is None

    def test_backward_sibling_emits_non_blocking_warning(self) -> None:
        entries = [
            {"level": 1, "title": "Chương 1", "page": 5},
            {"level": 2, "title": "1.1 Phần đầu", "page": 8},
            {"level": 2, "title": "1.2 Phần lùi trang", "page": 6},
            {"level": 1, "title": "Chương 2", "page": 4},
        ]
        cleaned, stats = sanitize_entries(entries, page_count=30)
        assert len(cleaned) == 4
        h_warns = stats["hierarchy_warnings"]
        assert any("1.2 Phần lùi trang" in w for w in h_warns)
        assert any("Chương 2" in w for w in h_warns)
        assert cleaned[2].get("warning") is not None
        assert cleaned[3].get("warning") is not None

    def test_monotonic_tree_emits_zero_hierarchy_warnings(self) -> None:
        entries = [
            {"level": 1, "title": "Chương 1", "page": 1},
            {"level": 2, "title": "1.1 Mục A", "page": 1},
            {"level": 2, "title": "1.2 Mục B", "page": 3},
            {"level": 1, "title": "Chương 2", "page": 5},
            {"level": 2, "title": "2.1 Mục C", "page": 5},
        ]
        cleaned, stats = sanitize_entries(entries, page_count=20)
        assert len(cleaned) == 5
        assert stats["hierarchy_warnings"] == []
        assert all(not e.get("warning") for e in cleaned)

    def test_empty_input_includes_empty_hierarchy_warnings(self) -> None:
        cleaned, stats = sanitize_entries([], page_count=10)
        assert cleaned == []
        assert stats["hierarchy_warnings"] == []


class TestValidateVerificationReceiptV110:
    def _base_receipt(self) -> dict:
        return {
            "status": "PASS",
            "source_pdf": r"C:\docs\book.pdf",
            "output_pdf": r"C:\docs\book_bookmarked.pdf",
            "backup_pdf": None,
            "source_untouched": True,
            "page_count_before": 20,
            "page_count_after": 20,
            "expected_bookmark_count": 30,
            "actual_bookmark_count": 30,
            "max_depth": 2,
            "sanitizer_adjustments": 0,
            "page_mode_applied": "UseOutlines",
            "nfc_clean": True,
            "bounds_valid": True,
            "zoom_inherit_valid": True,
            "content_integrity_valid": True,
            "integrity_status": "RECOMPRESSED",
            "collapse_level_applied": 1,
            "hierarchy_warnings": [],
            "warnings": [],
        }

    def test_valid_v110_receipt_passes(self) -> None:
        from _toc_sanitizer import validate_verification_receipt

        rcpt = self._base_receipt()
        assert validate_verification_receipt(rcpt) == []

        # Optional collapse_level_applied=None and omitted optional keys remain valid
        rcpt_null_collapse = dict(rcpt, collapse_level_applied=None, integrity_status="IDENTICAL")
        assert validate_verification_receipt(rcpt_null_collapse) == []

        rcpt_minimal = {
            k: v
            for k, v in rcpt.items()
            if k not in ("backup_pdf", "sanitizer_adjustments", "collapse_level_applied", "hierarchy_warnings", "warnings")
        }
        assert validate_verification_receipt(rcpt_minimal) == []

    def test_valid_fail_content_diff_receipt_passes_schema(self) -> None:
        from _toc_sanitizer import validate_verification_receipt

        rcpt = self._base_receipt()
        rcpt["status"] = "FAIL"
        rcpt["content_integrity_valid"] = False
        rcpt["integrity_status"] = "CONTENT_DIFF"
        rcpt["warnings"] = ["Phát hiện sai khác luồng nội dung trang."]
        assert validate_verification_receipt(rcpt) == []

    def test_rejects_missing_required_extra_keys_and_bad_values(self) -> None:
        from _toc_sanitizer import validate_verification_receipt

        # Missing required fields
        missing_integrity = self._base_receipt()
        del missing_integrity["content_integrity_valid"]
        del missing_integrity["integrity_status"]
        errs = validate_verification_receipt(missing_integrity)
        assert any("content_integrity_valid" in e for e in errs)
        assert any("integrity_status" in e for e in errs)

        # Extra unexpected key (additionalProperties: false)
        extra = dict(self._base_receipt(), bogus_field=123)
        errs_extra = validate_verification_receipt(extra)
        assert any("bogus_field" in e for e in errs_extra)

        # Invalid integrity_status enum
        bad_enum = dict(self._base_receipt(), integrity_status="UNKNOWN")
        assert any("integrity_status" in e for e in validate_verification_receipt(bad_enum))

        # Invalid collapse_level_applied out of 0..10 range or bool
        bad_col_hi = dict(self._base_receipt(), collapse_level_applied=11)
        assert any("collapse_level_applied" in e for e in validate_verification_receipt(bad_col_hi))
        bad_col_neg = dict(self._base_receipt(), collapse_level_applied=-1)
        assert any("collapse_level_applied" in e for e in validate_verification_receipt(bad_col_neg))
        bad_col_bool = dict(self._base_receipt(), collapse_level_applied=True)
        assert any("collapse_level_applied" in e for e in validate_verification_receipt(bad_col_bool))

        # Invalid hierarchy_warnings explicit null or non-string items
        bad_hw_null = dict(self._base_receipt(), hierarchy_warnings=None)
        assert any("hierarchy_warnings" in e for e in validate_verification_receipt(bad_hw_null))
        bad_hw_elem = dict(self._base_receipt(), hierarchy_warnings=[123])
        assert any("hierarchy_warnings" in e for e in validate_verification_receipt(bad_hw_elem))

        # PASS receipt contradicting CONTENT_DIFF or zoom_inherit_valid=False
        bad_pass = dict(self._base_receipt(), status="PASS", content_integrity_valid=False, integrity_status="CONTENT_DIFF")
        assert validate_verification_receipt(bad_pass) != []
        bad_zoom = dict(self._base_receipt(), status="PASS", zoom_inherit_valid=False)
        assert validate_verification_receipt(bad_zoom) != []

