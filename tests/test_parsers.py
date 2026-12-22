import pytest

from twbill.banks.demo import DemoBankParser
from twbill.banks.esun import EsunParser
from twbill.banks.hsbc import HsbcParser
from twbill.banks.registry import default_registry
from twbill.banks.ubot import UbotParser
from twbill.models import PDFDocument


def test_demo_parser_parses_synthetic_document() -> None:
    document = PDFDocument(
        "DEMO BANK STATEMENT\nSTATEMENT DATE: 2026-09-30\nDUE DATE: 2026-10-20\nTOTAL: 18520\n"
        "TX|2026-09-01|SYNTHETIC SHOP|1200|TWD",
        1,
        "x",
    )
    result = DemoBankParser().parse(document)
    assert str(result.total_due) == "18520"
    assert len(result.transactions) == 1
    assert result.transactions[0].merchant == "SYNTHETIC SHOP"


def test_unknown_format_is_rejected() -> None:
    with pytest.raises(LookupError, match="unsupported_bank"):
        default_registry().find(PDFDocument("unrecognized", 1, "x"))


def test_demo_parser_rejects_non_demo() -> None:
    with pytest.raises(ValueError, match="unsupported_bank"):
        DemoBankParser().parse(PDFDocument("TOTAL: 10", 1, "x"))


def test_esun_parser_parses_synthetic_text_layout() -> None:
    page_one = "玉山信用卡帳單\n繳款截止日：115/10/08"
    page_two = """繳款幣別
上期未繳餘額
本期新增款項
本期應繳總金額
本期最低應繳金額
TWD
0
4,738
4,738
1,000
消費日
本期消費明細：
卡號：1234-XXXX-XXXX-5678
08/21
08/26
連加＊八方雲集
TWD
132
09/07
09/11
商店退款
退貨
TWD
-208
09/09
09/11
蝦皮分24期之第01期
TWD
2,151
TWD
104
(未到期金額2047元)
"""
    document = PDFDocument(f"{page_one}\n{page_two}", 2, "synthetic", (page_one, page_two))

    result = EsunParser().parse(document)

    assert result.bank_id == "esun"
    assert result.payment_due_date.isoformat() == "2026-10-08"
    assert str(result.total_due) == "4738"
    assert str(result.minimum_due) == "1000"
    assert result.card_last4 == "5678"
    assert len(result.transactions) == 3
    assert result.transactions[0].transaction_date.isoformat() == "2026-08-21"
    assert result.transactions[0].posting_date.isoformat() == "2026-08-26"
    assert result.transactions[1].amount == -208
    assert result.transactions[2].amount == 104
    assert result.transactions[2].installment_info == "24期第01期"
    assert result.reconciliation_status == "not_checked"


def test_esun_parser_rejects_missing_total() -> None:
    page = "玉山信用卡帳單\n本期消費明細\n08/01\n08/02\n商店\nTWD\n10"
    with pytest.raises(ValueError, match="statement_totals_not_found"):
        EsunParser().parse(PDFDocument(page, 1, "synthetic", (page,)))


def test_ubot_parser_parses_synthetic_text_layout_and_reconciles() -> None:
    page_one = """聯邦銀行
以下為您09月份之信用卡消費帳單：
2,068
1,000
115/10/12
115/09/27
"""
    page_two = """入帳日
消費日
消費明細
上期金額
1,749
上期付款金額已收到，謝謝！
-1,749
聯邦綠卡虛擬御璽卡－正卡 1357
08/28
08/25 Ｇｏｇｏｒｏ Network
TW
646
09/01
09/01 代扣－台電電費115/08-01234567890
TW
1,471
09/15
09/15 刷卡現金回饋
-13
09/15
09/15 刷卡現金回饋
-32
09/27
09/27 現金回饋
-4
總計
2,068
"""
    document = PDFDocument(f"{page_one}\n{page_two}", 2, "synthetic", (page_one, page_two))

    result = UbotParser().parse(document)

    assert result.bank_id == "ubot"
    assert result.payment_due_date.isoformat() == "2026-10-12"
    assert str(result.total_due) == "2068"
    assert str(result.minimum_due) == "1000"
    assert result.card_last4 == "1357"
    assert len(result.transactions) == 5
    assert result.transactions[0].transaction_date.isoformat() == "2026-08-25"
    assert result.transactions[0].posting_date.isoformat() == "2026-08-28"
    assert result.transactions[1].merchant.endswith("[REDACTED]")
    assert result.reconciliation_status == "passed"


def test_ubot_parser_marks_mismatch_for_review() -> None:
    page_one = "聯邦銀行\n以下為您09月份之信用卡消費帳單：\n99\n10\n115/10/12"
    page_two = """消費明細
上期金額
0
上期付款金額已收到
0
聯邦卡－正卡 1357
09/02
09/01 SHOP
TW
100
總計
100
"""
    statement = UbotParser().parse(
        PDFDocument(f"{page_one}\n{page_two}", 2, "synthetic", (page_one, page_two))
    )
    assert statement.reconciliation_status == "failed"


def test_hsbc_parser_parses_labeled_summary_and_transaction_rows() -> None:
    page_one = """HSBC Credit Card Statement
繳款截止日 115/10/27
本期應繳總額 10,391
最低應繳金額 1,048
卡號：**** **** **** 2468
本期新增紅利點數 1,250
紅利點數餘額 8,720
本期到期點數 300
"""
    page_two = """簽帳日期
入帳日期/起息日
交易說明
消費地及外幣金額
折算新台幣交易日期
新台幣金額
09/08
09/11
街口支付－CouponTAIPEITW
551
09/13
09/16
便利商店
-112
"""
    result = HsbcParser().parse(
        PDFDocument(f"{page_one}\n{page_two}", 2, "synthetic", (page_one, page_two))
    )
    assert result.bank_id == "hsbc"
    assert result.payment_due_date.isoformat() == "2026-10-27"
    assert result.total_due == 10391
    assert result.minimum_due == 1048
    assert result.card_last4 == "2468"
    assert len(result.transactions) == 2
    assert result.transactions[0].transaction_date.isoformat() == "2026-09-08"
    assert result.transactions[0].posting_date.isoformat() == "2026-09-11"
    assert result.transactions[1].amount == -112
    assert result.reconciliation_status == "not_checked"
    assert result.points_earned == 1250
    assert result.points_balance == 8720
    assert result.points_expired == 300


def test_hsbc_points_are_parsed_only_from_explicit_labels() -> None:
    assert HsbcParser._reward_points(("HSBC Credit Card Statement\n本期應繳總額 10391\n",)) == {
        "points_earned": None,
        "points_balance": None,
        "points_expired": None,
    }
    assert HsbcParser._reward_points(
        ("本期新增點數 紅利點數餘額 本期到期點數\n1,250 8,720 300\n",)
    ) == {"points_earned": 1250, "points_balance": 8720, "points_expired": 300}


def test_hsbc_extracts_image_labeled_summary_with_consistency_checks() -> None:
    page = """HSBC Cashback Business Titanium Credit Card
2026/10/27
2026/10/09
390,000
195,000
09.680%
(
)
/
41,233
-51,233
-10,000
20,391
10,391
1,048
"""
    due, statement_date, total, minimum = HsbcParser._summary_from_layout(page)
    assert due.isoformat() == "2026-10-27"
    assert statement_date.isoformat() == "2026-10-09"
    assert total == 10_391
    assert minimum == 1_048


def test_hsbc_marks_inconsistent_layout_summary_for_review() -> None:
    page = """HSBC Cashback Business Titanium Credit Card
2026/10/27
2026/10/09
390,000
195,000
09.680%
41,233
-51,233
-9,999
20,391
10,392
1,048
"""
    summary = HsbcParser._layout_summary(page)
    assert summary.total == 10_392
    assert not summary.consistent


def test_hsbc_zero_activity_summary_ignores_dated_autopay_notice() -> None:
    page_one = """HSBC Live+ Credit Card Statement
2026/02/27
2026/02/09
390,000
195,000
09.680%
0
0
0
0
0
0
2026/01/27
2026/02/03
2026/02/06
"""
    document = PDFDocument(page_one, 1, "synthetic-zero", (page_one,))
    assert HsbcParser.summary_only(document)
    statement = HsbcParser().parse(document)
    assert statement.transactions == ()
    assert statement.total_due == 0
    assert statement.parse_status == "parsed"


@pytest.mark.parametrize("label", ["帳單結帳日", "本期結帳日", "結帳日期"])
def test_esun_closing_date_requires_explicit_label(label):
    assert EsunParser._closing_date(f"{label}：115/09/21").isoformat() == "2026-09-21"
    assert EsunParser._closing_date("115年08月\n115/10/08\n115/09/21") is None
    assert EsunParser._closing_date(f"{label}：2026/09/21").isoformat() == "2026-09-21"
