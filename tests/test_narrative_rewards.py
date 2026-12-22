from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from twbill.banks.fields import _narrative_rewards
from twbill.models import Statement, Transaction


def _statement() -> Statement:
    return Statement(
        "demo", date(2026, 9, 30), None, None, date(2026, 10, 20), Decimal("100"), None, "TWD",
        None, (Transaction(date(2026, 9, 1), None, "SHOP", Decimal("100")),),
    )


FIRST = (
    "●【一卡通聯名卡現金回饋】上期帳單回饋金餘額為4元，已於本期帳單抵用4元，\n"
    "本期新增回饋金1元(限抵用次期帳單一般消費)，合計結餘回饋金共 1元，"
    "回饋金抵用期限至116年05月帳單。"
)
TAISHIN = (
    "【示範卡(切換刷方案)本期消費回饋】切換刷方案累計9,024元，獲台新POINT 242點；"
    "保費累計0元，獲0點；一般消費累計1,288元，獲3點；合計本期共獲245點。回饋點數採逐筆消費計算。"
)


def rewards(bank, text, **fields):
    return _narrative_rewards(replace(_statement(), bank_id=bank, **fields), text)


def test_first_bank_cashback_sentence():
    assert rewards("first", FIRST) == {
        "cashback_previous_balance": 4,
        "cashback_used": 4,
        "cashback_earned": 1,
        "cashback_balance": 1,
    }


def test_taishin_points_sentence():
    assert rewards("taishin", TAISHIN) == {"points_earned": 245}


@pytest.mark.parametrize("bank", ["esun", "ubot", "cathay", "hsbc"])
def test_other_banks_are_not_read_with_these_sentences(bank):
    assert rewards(bank, FIRST + TAISHIN) == {}


def test_two_different_sentences_are_ambiguous_and_ignored():
    assert rewards("taishin", TAISHIN + TAISHIN.replace("245", "300")) == {}


def test_an_already_parsed_value_is_not_overwritten():
    assert rewards("taishin", TAISHIN, points_earned=7) == {}


def test_first_bank_statement_carries_its_cashback():
    from test_first import FIRST as TEXT
    from test_first import doc

    from twbill.banks.first import FirstParser

    statement = FirstParser().parse(doc(TEXT + "\n" + FIRST))
    got = (statement.cashback_previous_balance, statement.cashback_used)
    assert got + (statement.cashback_earned, statement.cashback_balance) == (4, 4, 1, 1)
