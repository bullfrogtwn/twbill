"""Exercise horizontal PDF cells through the shared parsers and desktop PDF engine."""

import json
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from twbill.banks.registry import default_registry
from twbill.models import PDFDocument

ROOT = Path(__file__).parents[1] / "tests/fixtures/pdf-layouts"
CASES = json.loads((ROOT / "cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["bank"])
@pytest.mark.parametrize("extract_pdf", [False, True], ids=["horizontal-text", "pymupdf"])
def test_bank_layouts_preserve_amounts_dates_and_continued_pages(case, extract_pdf):
    if extract_pdf:
        with pymupdf.open(ROOT / f"{case['bank']}.pdf") as pdf:
            pages = tuple(page.get_text(sort=False) for page in pdf)
    else:
        pages = tuple(case["pages"])
    document = PDFDocument("\n".join(pages), len(pages), "synthetic", pages)
    statement = default_registry().find(document).parse(document)
    assert statement.bank_id == case["bank"]
    assert statement.total_due == Decimal(case["total"])
    assert statement.minimum_due == Decimal(case["minimum"])
    assert statement.payment_due_date.isoformat() == case["due"]
    assert [tx.amount for tx in statement.transactions] == list(map(Decimal, case["amounts"]))
    assert statement.transactions[-1].source_page == 3
    assert statement.reconciliation_status == case["reconciliation"]
    assert any("SHOP 24" in tx.merchant for tx in statement.transactions)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["bank"])
def test_a_broken_last_row_is_not_silently_omitted(case):
    pages = list(case["pages"])
    row = "115/10/07 115/10/08 BROKEN" if case["bank"] == "taishin" else "10/07 10/08 BROKEN"
    pages[-1] = pages[-1].split("\n")[:1][0] + "\n" + row
    # Taishin needs the combined header when replacing the whole final page.
    if case["bank"] == "taishin":
        pages[-1] = "消費日入帳起息日消費明細\n" + row
    document = PDFDocument("\n".join(pages), len(pages), "synthetic", tuple(pages))
    with pytest.raises(ValueError, match="incomplete"):
        default_registry().find(document).parse(document)


def test_hsbc_merged_unlabelled_summary_preserves_arithmetic_checks():
    from twbill.banks.hsbc import HsbcParser

    summary = (
        "HSBC Cashback Credit Card\n2026/10/27 2026/10/09\n390000 195000 9.68%\n"
        "41233 -51233 -10000 20391 10391 1048\n5222 372 5000 594 0"
    )
    result = HsbcParser._layout_summary(summary)
    assert result.total == 10391 and result.minimum == 1048
    assert (
        result.cashback_previous_balance,
        result.cashback_earned,
        result.cashback_used,
        result.cashback_balance,
        result.cashback_expiring_points,
    ) == (5222, 372, 5000, 594, 0)
    # The optional reward panel never blocks a valid financial summary.
    changed_panel = summary.replace("5222 372 5000 594 0", "5222 372 5000 595 0")
    without_reward = HsbcParser._layout_summary(changed_panel)
    assert without_reward.total == 10391 and without_reward.cashback_balance is None
    assert not HsbcParser._layout_summary(summary.replace("20391", "20390")).consistent


def test_taishin_unequal_summary_columns_are_rejected():
    case = next(case for case in CASES if case["bank"] == "taishin")
    pages = list(case["pages"])
    pages[0] = pages[0].replace("100 100 0", "100 100")
    document = PDFDocument("\n".join(pages), len(pages), "synthetic", tuple(pages))
    with pytest.raises(ValueError, match="summary_value_invalid"):
        default_registry().find(document).parse(document)


def test_hsbc_labels_on_one_header_row_are_paired_with_exact_value_columns():
    case = next(case for case in CASES if case["bank"] == "hsbc")
    pages = list(case["pages"])
    pages[0] = pages[0].replace(
        "Total Amount Due Minimum Payment\n321 32", "本期應繳總額 最低應繳金額\n321 32"
    )
    document = PDFDocument("\n".join(pages), len(pages), "synthetic", tuple(pages))
    statement = default_registry().find(document).parse(document)
    assert statement.total_due == 321 and statement.minimum_due == 32


def test_hsbc_missing_total_cannot_borrow_the_minimum_payment():
    from twbill.banks.hsbc import HsbcParser

    with pytest.raises(ValueError, match="statement_total_not_found"):
        HsbcParser._amount_near_label(
            "本期應繳總額\n最低應繳金額 32", ("本期應繳總額",), "statement_total_not_found"
        )


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["bank"])
def test_a_currency_cell_is_not_a_missing_merchant_description(case):
    pages = list(case["pages"])
    if case["bank"] == "taishin":
        pages[-1] = "消費日入帳起息日消費明細\n115/10/07 115/10/08 TWD 10"
    else:
        pages[-1] = pages[-1].splitlines()[0] + "\n10/07 10/08 TWD 10"
    document = PDFDocument("\n".join(pages), len(pages), "synthetic", tuple(pages))
    with pytest.raises(ValueError, match="incomplete"):
        default_registry().find(document).parse(document)
