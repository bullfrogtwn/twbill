"""Synthetic regression cases for PDFBox rows, continuations and billed installments."""

from decimal import Decimal

import pytest

from twbill.banks.esun import EsunParser
from twbill.models import PDFDocument

SUMMARY = (
    "玉山信用卡帳單\n"
    "繳款截止日：115/10/08\n"
    "繳款幣別 上期未繳餘額 本期新增款項 本期應繳總金額 本期最低應繳金額\n"
    "TWD 0 122 122 100\n"
    "消費日 入帳日\n"
    "本期消費明細：\n"
    "卡號：1234-XXXX-XXXX-5678\n"
)


def parse(*pages):
    return EsunParser().parse(PDFDocument("\n".join(pages), len(pages), "synthetic", pages))


def test_pdfbox_rows_include_refunds_billed_installment_and_continuation():
    first = SUMMARY + (
        "09/01 09/02 示範商店 TWD 100\n"
        "09/03 09/04 示範退款 退貨 TWD -10\n"
        "09/05 09/06 示範分12期之第01期 TWD 240 TWD 20\n"
        "09/05 09/06 (未到期金額220元 應付總費用年百分率0%)"
    )
    second = (
        "繳款資訊\n"
        "消費日 入帳日 消費明細 幣別 金額 繳款幣別 金額\n"
        "09/07 09/08 下一頁商店 TWD 12\n"
        "本期合計： TWD 122\n"
        "本期應繳總金額： TWD 122"
    )
    statement = parse(first, second)
    assert [t.amount for t in statement.transactions] == list(map(Decimal, [100, -10, 20, 12]))
    assert statement.transactions[-1].source_page == 2
    assert statement.transactions[2].installment_info == "12期第01期"
    assert statement.transactions[0].merchant == "示範商店"
    assert statement.total_due == 122
    assert statement.reconciliation_status == "passed"


@pytest.mark.parametrize(
    "row",
    [
        "09/01 09/02",
        "09/01 09/02 商店 TWD",
        "09/01 09/02 商店",
        "09/01 09/02 TWD 100",
        "09/01 09/02 商店 TWD 100 TWD",
    ],
)
def test_incomplete_pdfbox_row_is_rejected(row):
    with pytest.raises(ValueError, match="transaction_row_incomplete"):
        parse(SUMMARY + row)


def test_vertical_continuation_and_disclosure_do_not_create_extra_transaction():
    first = (
        SUMMARY
        + "09/01\n09/02\n示範分12期之第01期\nTWD\n240\nTWD\n20\n09/01\n09/02\n(未到期金額220元)"
    )
    second = "消費日\n入帳日\n09/07\n09/08\n下一頁商店\nTWD\n12\n本期合計：\nTWD\n32"
    assert [t.amount for t in parse(first, second).transactions] == [20, 12]


def test_missing_continuation_header_is_rejected():
    with pytest.raises(ValueError, match="transaction_continuation_missing"):
        parse(SUMMARY + "09/01 09/02 商店 TWD 100", "unrecognized next page")
