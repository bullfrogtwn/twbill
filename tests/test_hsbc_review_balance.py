"""Signed account balances and card/name recovery must preserve printed financial values."""

from dataclasses import replace
from decimal import Decimal

from test_hsbc_ocr import SUMMARY

from twbill.banks.hsbc import HsbcParser
from twbill.models import PDFDocument


def test_verified_summary_card_does_not_create_transactions():
    text = SUMMARY.replace("100\n-100\n0\n50\n50\n10", "0\n-125\n-125\n0\n0\n0")
    doc = PDFDocument(text, 1, "credit", (text,), ocr_statement_card="1234")
    parsed = HsbcParser().parse(doc)
    assert parsed.card_last4 == "1234"
    assert parsed.account_balance == Decimal("-125")
    assert parsed.transactions == ()
    assert HsbcParser().parse(replace(doc, ocr_statement_card="O123")).card_last4 is None




def test_summary_card_plan_uses_only_gaps_in_native_amount_column():
    from twbill.ocr import summary_card_requests

    words = [(550, 480, 580, 484, "-125"), (550, 503, 580, 507, "0"), (40, 480, 60, 484, "1234")]
    requests = summary_card_requests(words, 600)
    assert len(requests) == 1
    assert requests[0]["clip"][1:4:2] == [487, 500]
    assert summary_card_requests(words[:1], 600) == []
