"""E.SUN prints its two summary dates without text labels (the labels are pictures)."""

from datetime import date

import pytest

from twbill.banks.esun import EsunParser
from twbill.models import PDFDocument

NOTE = (
    "※提醒您，信用卡扣繳保險費，當指定扣繳信用卡卡號相符但卡片有效期限與保險公司授權書不同時。\n"
    "※2026/10/17起，紙本帳單當期臺幣應繳總金額為「無需繳款」或「1,500元（含）以下」，將以「郵簡專函」寄送。\n"
)


def first_page(due, closing, note=NOTE):
    # The order the text layer really has: the notes first, then amount, deadline, minimum,
    # closing date. The labels themselves are images, so they are not in the text.
    return (
        note
        + "親愛的 某某 您好：\n這是您 115年08月 信用卡帳單，感謝您使用電子帳單。\n1/3\n"
        "4,738 元\n4,738 元\n" + due + "\n1,000 元\n" + closing + "\n320,000 元\n7.88%\n"
        "32,000 / 320,000 元\n至 115/09\n0 點\n0 點\n"
    )


LEDGER = (
    "玉山信用卡帳單\n"
    "繳款幣別\n上期未繳餘額\n本期新增款項\n本期應繳總金額\n本期最低應繳金額\n"
    "TWD\n0\n4,738\n4,738\n1,000\n"
    "消費日 入帳日 消費明細 幣別 金額\n"
    "本期消費明細：\n卡號：1234-XXXX-XXXX-5678（示範卡－正卡）\n"
    "08/21 08/26 示範商店 TWD 4,738\n"
    "本期合計： TWD 4,738\n本期應繳總金額： TWD 4,738\n"
)


def parse(first):
    pages = (first, LEDGER)
    return EsunParser().parse(PDFDocument("\n".join(pages), 2, "synthetic", pages))


@pytest.mark.parametrize(
    ("due", "closing", "expected_due", "expected_closing"),
    [
        # ROC form (115/..) and Gregorian form (2026/..) both occur, month by month.
        ("115/10/08", "115/09/21", date(2026, 10, 8), date(2026, 9, 21)),
        ("115/09/07", "115/08/21", date(2026, 9, 7), date(2026, 8, 21)),
        ("2026/11/06", "2026/10/21", date(2026, 11, 6), date(2026, 10, 21)),
    ],
)
def test_the_two_summary_dates_give_the_closing_and_due_dates(
    due, closing, expected_due, expected_closing
):
    statement = parse(first_page(due, closing))
    assert statement.statement_date == expected_closing
    assert statement.payment_due_date == expected_due
    assert statement.billing_period_end == expected_closing


def test_a_footnote_date_is_never_taken_as_the_due_date():
    # Before this, the first date in the text, the footnote's 2026/10/17, became the deadline.
    statement = parse(first_page("115/10/08", "115/09/21"))
    assert statement.payment_due_date != date(2026, 10, 17)


@pytest.mark.parametrize(
    "page",
    [
        # Three dates: not the summary box alone, so nothing is guessed from position.
        first_page("115/10/08", "115/09/21").replace("0 點\n0 點\n", "115/05/01\n"),
        # Dates only a day apart cannot be a closing date and its deadline.
        first_page("115/09/22", "115/09/21"),
    ],
)
def test_an_ambiguous_summary_falls_back_to_the_old_behavior(page):
    statement = parse(page)
    assert statement.statement_date is None


def test_a_label_in_the_text_still_wins():
    text = first_page("115/10/08", "115/09/21") + "帳單結帳日：115/09/20\n繳款截止日：115/10/07\n"
    statement = parse(text)
    assert statement.statement_date == date(2026, 9, 20)
    assert statement.payment_due_date == date(2026, 10, 7)


def test_the_reward_section_titled_with_a_slash_is_part_of_the_ledger():
    # From the 2026/09 statement: "本期回饋／費用明細" replaced "本期費用明細", and the reward
    # under it (-3) was skipped, so the ledger summed to 3 more than the bill.
    ledger = (
        "玉山信用卡帳單\n繳款幣別\n上期未繳餘額\n本期新增款項\n本期應繳總金額\n本期最低應繳金額\n"
        "TWD\n0\n97\n97\n97\n"
        "消費日 入帳日 消費明細 幣別 金額\n"
        "上期應繳金額： TWD 500\n10/12 感謝您辦理自動轉帳繳款！ TWD -500\n"
        "本期回饋／費用明細：\n10/21 10/21 ＵＢｅａｒ卡網購加碼２％現金回饋 TWD -3\n"
        "本期消費明細：\n卡號：1234-XXXX-XXXX-5678（示範卡－正卡）\n"
        "09/09 09/10 示範商店 TWD 100\n"
        "本期合計： TWD 97\n本期應繳總金額： TWD 97\n"
    )
    pages = (first_page("115/10/08", "115/09/21"), ledger)
    statement = EsunParser().parse(PDFDocument("\n".join(pages), 2, "synthetic", pages))
    assert [t.amount for t in statement.transactions] == [-3, 100]
    assert statement.reconciliation_status == "passed"
