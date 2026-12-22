"""Fictional first statements for the bank's independent parser module."""

from decimal import Decimal
from pathlib import Path

import pytest

from twbill.banks.first import FirstParser
from twbill.banks.registry import default_registry
from twbill.models import PDFDocument

FIRST = (Path(__file__).parent / "fixtures/first-statement.txt").read_text()


def doc(text):
    return PDFDocument(text, 1, "synthetic", (text,))


def test_verified_native_layout():
    parser, text = FirstParser(), FIRST
    assert default_registry().find(doc(text)).bank_id == parser.bank_id
    s = parser.parse(doc(text))
    assert s.statement_date.year == 2026
    assert s.total_due == Decimal("290")
    assert s.card_last4 == "5678"
    assert len(s.transactions) == 3
    assert s.transactions[-1].amount == -10
    assert s.reconciliation_status == "passed"
    assert s.parse_status == "parsed"


def test_missing_card_fails():
    parser, text = FirstParser(), FIRST
    with pytest.raises(ValueError, match="transaction_card_missing"):
        parser.parse(doc(text.replace("\n5678\n", "\n")))


def test_malformed_row_fails():
    parser, text = FirstParser(), FIRST
    with pytest.raises(ValueError):
        parser.parse(doc(text.replace("300\n5678", "unknown\n5678")))


def test_mismatch_is_reviewed():
    parser, text = FirstParser(), FIRST
    s = parser.parse(doc(text.replace("300\n5678", "301\n5678")))
    assert s.parse_status == "manual_review"
    assert s.reconciliation_status == "failed"


def test_first_cross_year_dates():
    text = FIRST.replace("115/10/05", "115/01/05").replace("115/10/20", "115/01/20")
    text = text.replace("09/20", "12/20").replace("09/21", "12/21")
    text = text.replace("09/23", "12/23").replace("10/05", "01/05")
    assert FirstParser().parse(doc(text)).transactions[1].transaction_date.year == 2025


def test_missing_summary_rejected():
    parser, text = FirstParser(), FIRST
    with pytest.raises(ValueError):
        parser.parse(doc(text.replace("新臺幣\n", "")))


@pytest.mark.parametrize("subtotal", ["", "小計\n290\n小計\n290\n"])
def test_missing_or_duplicate_card_subtotal_is_rejected(subtotal):
    with pytest.raises(ValueError, match="ledger_subtotal"):
        FirstParser().parse(doc(FIRST.replace("小計\n290\n", subtotal)))


def test_transactions_cannot_follow_a_closed_card_section():
    text = FIRST.replace("小計\n290\n", "小計\n300\n").replace(
        "10/05\n10/05 合成回饋\n-10\n5678\n", ""
    )
    text = text.replace("您的本期金額總計", "10/05\n10/05 合成回饋\n-10\n5678\n您的本期金額總計")
    with pytest.raises(ValueError, match="transaction_after_card_subtotal"):
        FirstParser().parse(doc(text))


def test_multiple_cards_require_independent_subtotals():
    text = FIRST.replace(
        "10/05\n10/05 合成回饋\n-10\n5678\n小計\n290",
        "小計\n300\n卡號 1234 **** **** 4321VISA合成卡\n"
        "10/05\n10/05 合成回饋\n-10\n4321\n小計\n-10",
    )
    statement = FirstParser().parse(doc(text))
    assert statement.card_last4 is None
    assert [tx.card_last4 for tx in statement.transactions] == [None, "5678", "4321"]
    assert statement.reconciliation_status == "passed"
    with pytest.raises(ValueError, match="ledger_subtotal_missing"):
        FirstParser().parse(doc(text.replace("小計\n300\n", "")))
