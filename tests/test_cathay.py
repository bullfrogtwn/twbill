"""Fictional cathay statements for the bank's independent parser module."""

from decimal import Decimal
from pathlib import Path

import pytest

from twbill.banks.cathay import CathayParser
from twbill.banks.registry import default_registry
from twbill.models import PDFDocument

CATHAY = (Path(__file__).parent / "fixtures/cathay-statement.txt").read_text()


def doc(text):
    return PDFDocument(text, 1, "synthetic", (text,))


def test_verified_native_layout():
    parser, text = CathayParser(), CATHAY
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
    parser, text = CathayParser(), CATHAY
    with pytest.raises(ValueError, match="transaction_card_missing"):
        parser.parse(doc(text.replace("\n5678\n", "\n")))


def test_malformed_row_fails():
    parser, text = CathayParser(), CATHAY
    with pytest.raises(ValueError):
        parser.parse(doc(text.replace("300\n5678", "unknown\n5678")))


def test_mismatch_is_reviewed():
    parser, text = CathayParser(), CATHAY
    s = parser.parse(doc(text.replace("300\n5678", "301\n5678")))
    assert s.parse_status == "manual_review"
    assert s.reconciliation_status == "failed"


def test_cathay_foreign_rows_rejected():
    with pytest.raises(ValueError, match="unsupported_foreign_currency_row"):
        CathayParser().parse(doc(CATHAY.replace("TW\nTWD", "US\nUSD")))


def test_missing_summary_rejected():
    parser, text = CathayParser(), CATHAY
    with pytest.raises(ValueError):
        parser.parse(doc(text.replace("新臺幣\n", "")))


@pytest.mark.parametrize("subtotal", ["", "繳款小計\n-100\n繳款小計\n-100\n"])
def test_missing_or_duplicate_payment_subtotal_is_rejected(subtotal):
    with pytest.raises(ValueError, match="ledger_subtotal"):
        CathayParser().parse(doc(CATHAY.replace("繳款小計\n-100\n", subtotal)))


def test_printed_prior_balance_must_agree_with_summary():
    statement = CathayParser().parse(doc(CATHAY.replace("上期帳單總額\n100", "上期帳單總額\n999")))
    assert statement.parse_status == "manual_review"
    assert statement.reconciliation_status == "failed"


def test_cathay_cross_year_dates():
    text = CATHAY.replace("115/09/17", "115/01/17").replace("115/10/05", "115/02/05")
    text = text.replace("08/14", "12/14").replace("08/18", "12/18")
    text = text.replace("09/03", "01/03").replace("09/04", "01/04").replace("09/05", "01/05")
    assert CathayParser().parse(doc(text)).transactions[1].transaction_date.year == 2025
