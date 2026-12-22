"""Synthetic Taishin Richart statements; no real card or merchant data."""

from datetime import date
from decimal import Decimal

import pytest

from twbill.banks.registry import default_registry
from twbill.banks.taishin import TaishinParser
from twbill.models import PDFDocument

SUMMARY = """台新銀行 taishinbank
115年09月 信用卡電子帳單
帳單結帳日
115/09/13
繳款截止日
115/09/29
上期應繳總額
100
-已繳退款總額
100
=前期餘額
0
+本期新增款項
300
=本期累計應繳金額
300
本期最低應繳金額
30
"""
LEDGER = """消費日入帳起息日消費明細
新臺幣金額外幣折算日
消費地
幣別
外幣金額
115/08/27
115/08/27
台新銀行帳戶自動轉帳扣繳台新信用
卡款
-100
Richart卡 (卡號末四碼:1111)
115/08/13
115/08/14
SYNTHETIC SHOP
TAIPEI
200
TW
115/08/13
115/08/17
信用卡消費折抵
-20
115/08/14
115/08/18
SYNTHETIC 手續費
20
TW
115/08/15
115/08/19
SYNTHETIC 分12期之第02期
100
TW
【Richart卡本期消費回饋】
Synthetic rewards disclosure 999
"""


def document(summary=SUMMARY, ledger=LEDGER):
    return PDFDocument(summary + "\n" + ledger, 2, "synthetic", (summary, ledger))


def test_taishin_summary_ledger_and_prior_payment_reconcile():
    result = TaishinParser().parse(document())
    assert result.statement_date == date(2026, 9, 13)
    assert result.payment_due_date == date(2026, 9, 29)
    assert result.billing_period_end == result.statement_date
    assert result.total_due == Decimal("300")
    assert result.minimum_due == Decimal("30")
    assert result.currency == "TWD"
    assert len(result.transactions) == 5
    assert sum(tx.amount for tx in result.transactions) == Decimal("200")
    assert result.reconciliation_status == "passed" and result.parse_status == "parsed"
    assert result.card_last4 == "1111"
    assert result.transactions[0].card_last4 is None
    assert result.transactions[1].merchant == "SYNTHETIC SHOP TAIPEI"
    assert result.transactions[-1].installment_info == "12期第02期"
    assert result.transactions[0].source_page == 2
    assert default_registry().find(document()).bank_id == "taishin"


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.replace("=本期累計應繳金額\n300", "=本期累計應繳金額\n301"),
        lambda s: s.replace("-已繳退款總額\n100", "-已繳退款總額\n99"),
    ],
)
def test_summary_mismatch_preserves_values_and_requires_review(change):
    result = TaishinParser().parse(document(summary=change(SUMMARY)))
    assert result.reconciliation_status == "failed"
    assert result.parse_status == "manual_review"
    assert len(result.transactions) == 5


def test_missing_ledger_charge_causes_reconciliation_failure():
    ledger = LEDGER.replace("115/08/14\n115/08/18\nSYNTHETIC 手續費\n20\nTW\n", "")
    result = TaishinParser().parse(document(ledger=ledger))
    assert result.reconciliation_status == "failed"


@pytest.mark.parametrize(
    "ledger",
    [
        LEDGER.replace("115/08/27\n115/08/27", "115/08/27\nINVALID"),
        LEDGER.replace("卡款\n-100", "卡款"),
        LEDGER.replace("SYNTHETIC SHOP\nTAIPEI\n200", "200"),
        LEDGER.replace("115/08/14", "115/09/30"),
        LEDGER.replace("115/08/27", "115/02/30"),
    ],
)
def test_incomplete_or_invalid_rows_are_not_silently_omitted(ledger):
    with pytest.raises(ValueError):
        TaishinParser().parse(document(ledger=ledger))


def test_missing_summary_field_or_unsupported_bank_rejected():
    with pytest.raises(ValueError, match="summary_field_missing"):
        TaishinParser().parse(document(summary=SUMMARY.replace("本期最低應繳金額\n30", "")))
    with pytest.raises(ValueError, match="unsupported_bank"):
        TaishinParser().parse(
            document(summary=SUMMARY.replace("台新銀行 taishinbank", "Other Bank"))
        )


def test_multiple_cards_and_pages_preserve_row_ownership():
    first = LEDGER.split("115/08/15")[0]
    second = (
        "消費日入帳起息日消費明細\nRichart卡 (卡號末四碼:2222)\n115/08/15\n115/08/19\nSHOP\n100\n"
    )
    doc = PDFDocument(SUMMARY + first + second, 3, "synthetic", (SUMMARY, first, second))
    result = TaishinParser().parse(doc)
    assert result.reconciliation_status == "passed"
    assert result.card_last4 is None
    assert result.transactions[1].card_last4 == "1111"
    assert result.transactions[-1].card_last4 == "2222"
    assert result.transactions[-1].source_page == 3


def test_dates_use_explicit_roc_year_including_year_boundary():
    assert TaishinParser._transactions(
        ("消費日入帳起息日消費明細\n114/12/30\n115/01/02\nSHOP\n10\n",),
        date(2026, 1, 13),
    )[0].transaction_date == date(2025, 12, 30)


def test_full_card_number_redacted_in_transaction_text():
    result = TaishinParser().parse(
        document(ledger=LEDGER.replace("SYNTHETIC SHOP", "SHOP 4111111111111111"))
    )
    assert "[REDACTED]" in result.transactions[1].merchant
    assert "4111111111111111" not in result.transactions[1].merchant












@pytest.mark.parametrize("country", ["", " TW", " JP"])
def test_pdfbox_wrapped_merchant_and_amount(country):
    ledger = LEDGER.replace(
        "115/08/27\n115/08/27\n台新銀行帳戶自動轉帳扣繳台新信用\n卡款\n-100",
        "115/08/27 115/08/27 台新銀行帳戶自動轉帳扣繳台新信用\n卡款 -100" + country,
    )
    result = TaishinParser().parse(document(ledger=ledger))
    assert len(result.transactions) == 5
    assert result.transactions[0].amount == Decimal(-100)
    assert result.transactions[0].merchant.endswith("卡款")
    assert result.reconciliation_status == "passed"


def test_merchant_trailing_number_is_not_consumed_as_amount():
    ledger = LEDGER.replace("SYNTHETIC SHOP\nTAIPEI\n200", "SYNTHETIC SHOP 123\n200")
    result = TaishinParser().parse(document(ledger=ledger))
    assert result.transactions[1].merchant == "SYNTHETIC SHOP 123"
    assert result.transactions[1].amount == Decimal(200)
