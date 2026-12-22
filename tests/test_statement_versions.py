"""Issue #1: keep ledger data/provenance without conflating distinct card accounts."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from twbill.codec import statement_data
from twbill.models import Statement, Transaction


def record(source, *, summary=False, card="1234", account="owner@example.invalid", **changes):
    statement = Statement(
        bank_id="hsbc",
        statement_date=date(2026, 10, 9),
        billing_period_start=None,
        billing_period_end=None,
        payment_due_date=date(2026, 10, 27),
        total_due=Decimal(0 if summary else 46),
        minimum_due=Decimal(0 if summary else 10),
        currency="TWD",
        card_last4=card,
        transactions=()
        if summary
        else tuple(
            Transaction(date(2026, 10, 1), date(2026, 10, 2), f"測試商店 {i}", Decimal(1))
            for i in range(46)
        ),
        parse_status="manual_review",
        reconciliation_status="not_checked",
    )
    payload = statement_data(replace(statement, **changes), source)
    return dict(
        payload=payload,
        mail=dict(provider="gmail_api", account=account, external_id=source),
        filename="eStatement_202610.pdf",
        size=100,
    )
























@pytest.mark.parametrize("cards,expected", [(["1234"], "1234"), (["1234", "5678"], None)])
def test_hsbc_parser_does_not_choose_first_card_when_account_is_ambiguous(cards, expected):
    from twbill.banks.hsbc import HsbcParser
    from twbill.models import OCRTransactionRow, PDFDocument

    text = (
        "HSBC Credit Card Statement\nPayment due date 2026/10/27\n"
        "Total amount due 46\nMinimum payment 10\n"
        + "\n".join(f"Card number ****{card}" for card in cards)
    )
    result = HsbcParser().parse(
        PDFDocument(
            text,
            1,
            "synthetic",
            (text,),
            (OCRTransactionRow("10/01", "10/02", "測試商店", Decimal(46), 1, 95),),
        )
    )
    assert result.card_last4 == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("信用卡號碼：****-****-****-1234", "1234"),
        ("卡片號碼\nXXXX XXXX XXXX 5678", "5678"),
        ("卡號\n4321\n****\n****\n5678", "5678"),
        ("＊＊＊＊ ＊＊＊＊ ＊＊＊＊ １２３４", "1234"),
        ("•••• •••• •••• 5678", "5678"),
        ("Card No.: xxxx xxxx xxxx 5678", "5678"),
        ("卡號末四碼：1234", "1234"),
        ("Card last 4 digits: 5678", "5678"),
        ("卡號：****1234", "1234"),
        ("卡號 1234", "1234"),
        ("商店編號 1234\n帳單日期 2026/10/09", None),
        ("**** **** **** 1234\n**** **** **** 5678", None),
    ],
)
def test_hsbc_native_card_layouts_and_no_guessing(text, expected):
    from twbill.banks.hsbc import HsbcParser

    assert HsbcParser._card_last4(text) == expected


def test_missing_card_identity_is_visible_even_when_amounts_reconcile():
    from twbill.codec import statement_from_data
    from twbill.core import requires_review, review_reasons

    parsed = statement_from_data(
        record("ledger", card=None, parse_status="parsed", reconciliation_status="passed")[
            "payload"
        ]
    )
    assert requires_review(parsed)
    assert any("卡號" in reason for reason in review_reasons(parsed))




















