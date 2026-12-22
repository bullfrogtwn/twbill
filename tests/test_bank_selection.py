"""Bank selection gates OCR and detail parsers while preserving explicit empty selection."""


import pytest

from twbill.banks.selection import (
    bank_settings_catalog,
    ensure_selected,
    import_bank_decision,
    selected_bank_ids,
)
from twbill.models import PDFDocument


def test_catalog_contains_only_registered_parsers_as_available_and_keeps_pending_password():
    catalog = {row["bank_id"]: row for row in bank_settings_catalog()}
    assert {bank for bank, row in catalog.items() if row["available"]} == {
        "esun",
        "ubot",
        "hsbc",
        "taishin",
        "ctbc",
        "dbs",
        "first",
        "cathay",
    }
    assert catalog["dbs"]["available"]
    assert catalog["ctbc"]["password_env"] == "BANK_CTBC_PDF_PASSWORD"
    assert catalog["dbs"]["password_env"] == "BANK_DBS_PDF_PASSWORD"
    assert "demo" not in catalog and "generic" not in catalog


def test_missing_setting_preserves_existing_all_supported_behavior_but_empty_selects_none():
    assert selected_bank_ids(None) == frozenset(
        {"esun", "ubot", "hsbc", "taishin", "ctbc", "dbs", "first", "cathay"}
    )
    assert selected_bank_ids("") == frozenset()
    assert selected_bank_ids("  HSBC , ctbc,hsbc ") == frozenset({"hsbc", "ctbc"})


@pytest.mark.parametrize("value", ["imaginary", "demo", "hsbc,unknown"])
def test_pending_or_unknown_banks_cannot_be_enabled(value):
    with pytest.raises(ValueError, match="enabled_banks_invalid"):
        selected_bank_ids(value)




def test_ctbc_is_gated_before_missing_unicode_labels_need_ocr():
    pages = ("unmapped glyphs", "http://ctbc.tw/example")
    assert import_bank_decision(pages, "hsbc")["reason"] == "bank_not_selected"
    assert import_bank_decision(pages, "ctbc")["allowed"]


def test_unknown_pdf_is_not_assumed_to_belong_to_a_selected_bank():
    result = import_bank_decision(("Unknown financial PDF",), "hsbc")
    assert not result["allowed"] and result["reason"] == "unsupported_bank"


def test_explicit_empty_selection_blocks_even_recognized_pdf():
    result = import_bank_decision(("玉山信用卡帳單",), "")
    assert not result["allowed"] and result["reason"] == "bank_not_selected"
    with pytest.raises(ValueError, match="bank_not_selected"):
        ensure_selected(PDFDocument("玉山信用卡帳單", 1, "synthetic"), "")










def test_catalog_and_password_fields_expand_with_the_registry(monkeypatch):
    from twbill.banks.registry import ParserRegistry

    class FutureParser:
        bank_id = "futurebank"

    registry = ParserRegistry()
    registry.register(FutureParser())
    monkeypatch.setattr("twbill.banks.selection.default_registry", lambda: registry)
    assert selected_bank_ids("futurebank") == frozenset({"futurebank"})
    row = next(row for row in bank_settings_catalog() if row["bank_id"] == "futurebank")
    assert row["available"] and row["password_env"] == "BANK_FUTUREBANK_PDF_PASSWORD"






