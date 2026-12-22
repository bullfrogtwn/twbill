"""Synthetic DBS native-text layouts with no personal bank data."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from twbill.banks.dbs import DbsParser
from twbill.banks.registry import default_registry
from twbill.models import PDFDocument


def document(credit=False):
    values = (
        ("無需繳款", "-50", "1,000", "1,000", "-50溢繳", "0", "0")
        if credit
        else ("2026/10/15", "1,000", "1,200", "800", "600", "100", "-400")
    )
    due, prior, paid, added, total, minimum, subtotal = values
    summary = f"""2026年09月信用卡帳單
https://www.dbs.com.tw/personal/
2026/09/30
{due}
100,000
10,000/100,000
2026/09/01
- 2026/09/30
11.11%適用至2026/09
{prior}
{paid}
{added}
{total}
{minimum}
"""
    rows = (
        "2026/09/03 2026/09/04 SYNTHETIC SHOP\n1,000\n"
        "2026/09/15 2026/09/16 信用卡自動扣款\n-1,000\n"
        if credit
        else "2026/09/03 2026/09/04 SYNTHETIC SHOP\n800\n"
        "2026/09/15 2026/09/16 信用卡自動扣款\n-1,000\n"
        "2026/09/20 2026/09/21 SYNTHETIC REFUND\n-200\n"
    )
    ledger = f"""消費明細
消費日
入帳起息日
消費明細及消費地
外幣
幣別金額/幣別
新台幣金額
測試卡 正卡卡號：1111-****-****-1234小計
{subtotal}
{rows}說明：
信用卡使用說明
"""
    return PDFDocument(summary + ledger, 2, "synthetic", (summary, ledger))


def changed(doc, old, new):
    pages = tuple(page.replace(old, new) for page in doc.page_text)
    return replace(doc, text="\n".join(pages), page_text=pages)


def test_native_statement_reconciles_previous_balance_and_all_ledger_rows():
    doc = document()
    parser = default_registry().find(doc)
    result = parser.parse(doc)
    assert parser.bank_id == "dbs"
    assert result.statement_date == date(2026, 9, 30)
    assert result.billing_period_start == date(2026, 9, 1)
    assert result.payment_due_date == date(2026, 10, 15)
    assert result.total_due == Decimal("600")
    assert result.minimum_due == Decimal("100")
    assert len(result.transactions) == 3
    assert sum(tx.amount for tx in result.transactions) == Decimal("-400")
    assert result.card_last4 == "1234"
    assert result.parse_status == "parsed" and result.reconciliation_status == "passed"
    assert result.transactions[-1].source_page == 2


def test_credit_balance_with_explicit_exemption_retains_negative_total():
    result = DbsParser().parse(document(True))
    assert result.total_due == -50 and result.minimum_due == 0
    assert result.payment_due_date is None
    assert len(result.transactions) == 2 and result.reconciliation_status == "passed"


@pytest.mark.parametrize(
    "old,new",
    [
        ("\n1,200\n", "\n1,100\n"),
        ("1234小計\n-400", "1234小計\n-300"),
        ("SYNTHETIC SHOP\n800", "SYNTHETIC SHOP\n900"),
    ],
)
def test_summary_ledger_and_card_subtotals_each_require_review_on_mismatch(old, new):
    result = DbsParser().parse(changed(document(), old, new))
    assert result.parse_status == "manual_review" and result.reconciliation_status == "failed"


@pytest.mark.parametrize(
    "old,new",
    [
        ("2026/10/15", "無需繳款"),
        ("2026/10/15", "2026/09/15"),
        ("\n100\n", "\n700\n"),
        ("2026/09/01\n-", "2026/10/01\n-"),
        ("2026/09/03 2026/09/04", "2026/09/03 unknown"),
        ("SYNTHETIC SHOP\n800\n", "SYNTHETIC SHOP\n"),
        ("1234小計\n-400", "1234小計\nmissing"),
        ("2026/09/20 2026/09/21", "2026/10/20 2026/10/21"),
    ],
)
def test_incomplete_or_invalid_financial_data_fails_closed(old, new):
    with pytest.raises(ValueError):
        DbsParser().parse(changed(document(), old, new))


def test_marketing_pdf_is_not_a_statement():
    doc = PDFDocument("https://www.dbs.com.tw/ 信用卡優惠", 1, "synthetic")
    assert not DbsParser().detect(doc)
    with pytest.raises(LookupError, match="unsupported_bank"):
        default_registry().find(doc)


def test_ambiguous_summary_is_rejected():
    doc = document()
    with pytest.raises(ValueError, match="summary_missing_or_ambiguous"):
        DbsParser().parse(replace(doc, page_text=(doc.page_text[0] * 2, doc.page_text[1])))


def test_horizontal_native_cells_are_supported():
    doc = document()
    ledger = doc.page_text[1].replace("SYNTHETIC SHOP\n800", "SYNTHETIC SHOP 800")
    result = DbsParser().parse(replace(doc, page_text=(doc.page_text[0], ledger)))
    assert result.reconciliation_status == "passed"


def test_full_card_numbers_are_redacted_from_descriptions():
    doc = changed(document(), "SYNTHETIC SHOP", "TEST 4111111111111111")
    result = DbsParser().parse(doc)
    assert "4111111111111111" not in result.transactions[0].merchant




def test_native_credit_annotations_and_intervening_card_labels():
    doc = changed(document(True), "-50溢繳", "-50〈溢繳〉")
    doc = changed(doc, "正卡卡號", "正卡持有人卡號末4碼")
    result = DbsParser().parse(doc)
    assert result.card_last4 == "1234" and result.reconciliation_status == "passed"


def test_unrecognized_row_cannot_silently_end_the_ledger():
    doc = changed(document(), "2026/09/20 2026/09/21", "MALFORMED ROW")
    with pytest.raises(ValueError, match="dbs_unrecognized_ledger_row"):
        DbsParser().parse(doc)




def test_bank_url_must_have_an_exact_dbs_domain():
    assert not DbsParser().detect(changed(document(), "www.dbs.com.tw/", "www.dbs.com.tw.invalid/"))
