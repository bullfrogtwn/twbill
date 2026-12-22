"""Synthetic native-cell/OCR boundaries for the verified CTBC statement layout."""

from copy import deepcopy
from decimal import Decimal

import pytest

from twbill.banks.registry import default_registry
from twbill.ctbc_layout import finish_plan, native_plan
from twbill.models import OCRTransactionRow, PDFDocument


def word(x, y, text):
    return (x, y - 3, x + 10, y + 3, text)


def fixture(credit=False):
    amounts = (
        ["0", "0", "0", "0", "200", "-200"]
        if credit
        else ["1000", "800", "0", "1000", "200", "600"]
    )
    first = [word(260, 250, amounts[-1]), word(280, 281, "0" if credit else "100")]
    second = [word(20, 53, "115/09/30"), word(220, 165, "http://ctbc.tw/example")]
    for x, amount in zip((121, 207, 291, 376, 454, 537), amounts, strict=True):
        second.append(word(x, 53, amount))
    for index, amount in enumerate(["-200"] if credit else ["800", "-1000", "-200"]):
        y = 86 + index * 14
        second.extend(
            [
                word(13, y, "115/09/01"),
                word(64, y, "115/09/02"),
                word(279, y, amount),
                word(323, y, "1234"),
            ]
        )
    return [first, second], [[595, 1008], [595, 1008]]


def recognized(plan, credit=False):
    header = "帳單結帳日上期帳單金額本期帳款循環利息已繳款金額調整/退款本期應繳總金額"
    observations = []
    for request in plan["requests"]:
        text = (
            header
            if request["role"] == "headers"
            else "請不用繳款"
            if credit
            else "繳款截止日115/10/15"
        )
        if request["role"] == "merchants":
            observations.append(
                [
                    dict(text="SYNTHETIC SHOP", x=120, y=row["y"], confidence=95)
                    for row in plan["rows"]
                    if row["source_page"] == request["page"]
                ]
            )
        else:
            observations.append([dict(text=text, x=20, y=36, confidence=95)])
    return observations


def parsed(credit=False):
    pages, sizes = fixture(credit)
    plan = native_plan(pages, sizes)
    result = finish_plan(plan, recognized(plan, credit))
    rows = tuple(
        OCRTransactionRow(
            row["transaction_date"],
            row["posting_date"],
            row["merchant"],
            Decimal(row["amount"]),
            row["source_page"],
            row["confidence"],
            row["card_last4"],
        )
        for row in result["rows"]
    )
    doc = PDFDocument(result["text"], 2, "synthetic", (result["text"], ""), rows)
    return default_registry().find(doc).parse(doc)


def test_positive_balance_reconciles_prior_balance_and_keeps_all_rows():
    result = parsed()
    assert result.bank_id == "ctbc" and result.parser_version == "1"
    assert result.total_due == Decimal("600")
    assert sum(row.amount for row in result.transactions) == Decimal("-400")
    assert len(result.transactions) == 3 and result.card_last4 == "1234"
    assert result.statement_date.isoformat() == "2026-09-30"
    assert result.payment_due_date.isoformat() == "2026-10-15"
    assert result.reconciliation_status == "passed"
    assert result.parse_status == "parsed"


def test_credit_balance_can_explicitly_require_no_payment():
    result = parsed(True)
    assert result.total_due == Decimal("-200") and result.minimum_due == 0
    assert result.payment_due_date is None
    assert result.reconciliation_status == "passed"
    assert result.transactions[0].amount == Decimal("-200")


def test_missing_native_amount_stops_instead_of_silently_dropping_transaction():
    pages, sizes = fixture()
    pages[1] = [word for word in pages[1] if not (word[0] == 279 and word[1] == 83)]
    with pytest.raises(ValueError, match="native_cell"):
        native_plan(pages, sizes)


def test_missing_native_posting_date_stops_import():
    pages, sizes = fixture()
    pages[1] = [word for word in pages[1] if not (word[0] == 64 and word[1] == 83)]
    with pytest.raises(ValueError, match="date_pair_incomplete"):
        native_plan(pages, sizes)


def test_summary_totals_on_different_pages_must_agree():
    pages, sizes = fixture()
    pages[0][0] = word(260, 250, "601")
    with pytest.raises(ValueError, match="totals_disagree"):
        native_plan(pages, sizes)


def test_unconfirmed_table_headers_do_not_turn_deposit_statement_into_card_bill():
    plan = native_plan(*fixture())
    observations = recognized(plan)
    observations[0][0]["text"] = "綜合存款對帳單"
    with pytest.raises(ValueError, match="header_unconfirmed"):
        finish_plan(plan, observations)


def test_header_grid_ocr_noise_requires_all_other_accounting_labels():
    plan = native_plan(*fixture())
    observations = recognized(plan)
    observations[0][0]["text"] = observations[0][0]["text"].replace("退款", "BR")
    assert len(finish_plan(plan, observations)["rows"]) == 3
    observations[0][0]["text"] = observations[0][0]["text"].replace("上期帳單金額", "Lees")
    with pytest.raises(ValueError, match="header_unconfirmed"):
        finish_plan(plan, observations)


def test_missing_merchant_ocr_preserves_native_transaction():
    plan = native_plan(*fixture())
    observations = recognized(plan)
    observations[-1] = []
    result = finish_plan(plan, observations)
    assert len(result["rows"]) == 3
    assert result["rows"][0]["amount"] == "800"
    assert "未辨識" in result["rows"][0]["merchant"]


def test_payment_date_cannot_be_invented_for_positive_balance():
    plan = native_plan(*fixture())
    observations = recognized(plan)
    observations[1][0]["text"] = "日期未辨識"
    with pytest.raises(ValueError, match="due_date_unconfirmed"):
        finish_plan(plan, observations)


def test_reconciliation_failure_is_retained_as_manual_review():
    from twbill.banks.ctbc import CtbcParser

    plan = native_plan(*fixture())
    result = finish_plan(plan, recognized(plan))
    rows = tuple(
        OCRTransactionRow(
            row["transaction_date"],
            row["posting_date"],
            row["merchant"],
            Decimal(row["amount"]) + 1,
            row["source_page"],
            row["confidence"],
            row["card_last4"],
        )
        for row in result["rows"]
    )
    statement = CtbcParser().parse(PDFDocument(result["text"], 2, "synthetic", (), rows))
    assert statement.reconciliation_status == "failed"
    assert statement.parse_status == "manual_review"


def test_invalid_native_date_is_rejected():
    pages, sizes = deepcopy(fixture())
    pages[1][0] = word(20, 53, "115/02/30")
    with pytest.raises(ValueError):
        native_plan(pages, sizes)






def test_a_bank_side_payment_row_with_one_date_and_no_card_is_kept():
    # The first section of the ledger holds the bank's own entries: one date (in the second date
    # column), an amount, and no card number.
    pages, sizes = fixture()
    pages[1].extend([word(64, 150, "115/09/20"), word(279, 150, "-300")])
    plan = native_plan(pages, sizes)
    bank = [row for row in plan["rows"] if row["card_last4"] is None]
    assert len(bank) == 1
    assert (bank[0]["transaction_date"], bank[0]["posting_date"]) == ("115/09/20", "115/09/20")
    assert bank[0]["amount"] == "-300"
    assert len(plan["rows"]) == 4
    # Its label is read from the same merchant crop as the card rows.
    merchants = [request for request in plan["requests"] if request["role"] == "merchants"]
    assert merchants[0]["clip"][3] >= 150
