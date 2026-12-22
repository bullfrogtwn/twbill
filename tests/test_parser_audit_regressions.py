"""Fictional regressions distilled from the private multi-bank PDF audit."""

import json
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest
from ocr_fakes import FakeEngine

from twbill.banks.cathay import CathayParser
from twbill.banks.esun import EsunParser
from twbill.banks.first import FirstParser
from twbill.banks.hsbc import HsbcParser
from twbill.core import parse_document, review_reasons
from twbill.models import OCRTransactionRow, PDFDocument
from twbill.ocr import OCRWord, assign_cards, card_event, page_plan
from twbill.ocr_flow import hsbc_rows
from twbill.pdf.pymupdf_ocr import PymupdfReader

ROOT = Path(__file__).parents[1]


def document(text):
    return PDFDocument(text, 1, "fictional", (text,))


@pytest.mark.parametrize(
    "text,expected",
    [
        ("卡 號：123456******5678", "5678"),
        ("1234-XXXX-XXXX-4321", "4321"),
        ("卡號: S23456******5678", None),
        ("卡號: 123456******56789", None),
        ("卡號：未辨識", None),
    ],
)
def test_card_heading_keeps_only_last_four_without_correcting_ocr_digits(text, expected):
    events = card_event([OCRWord(text, 150, 30, 95)])
    assert len(events) == 1
    assert events[0]["card_last4"] == expected
    assert "123456" not in json.dumps(events)


def test_bare_four_digits_or_merchant_number_never_becomes_card():
    assert card_event([OCRWord("SHOP 5678", 150, 30, 95)]) == []
    assert card_event([OCRWord("5678", 150, 30, 95)]) == []
    assert card_event([OCRWord("卡號123456******5678", 150, 30, 50)])[0]["card_last4"] is None


def test_card_scope_switches_carries_over_pages_and_clears_after_unreadable_heading():
    rows = [{"y": 20}, {"y": 40}, {"y": 60}, {"y": 80}]
    events = [
        {"y": 30, "card_last4": "5678"},
        {"y": 50, "card_last4": "4321"},
        {"y": 70, "card_last4": None},
    ]
    result = assign_cards(rows, events)
    assert [r["card_last4"] for r in result["rows"]] == [None, "5678", "4321", None]
    continuation = assign_cards(rows[:1], [], "4321")
    assert continuation["rows"][0]["card_last4"] == "4321"
    assert continuation["active_card"] == "4321"
    native = [{"y": 31, "card_last4": "5678"}]
    assert (
        assign_cards(rows[:2], [{"y": 30, "card_last4": None}], None, native)["active_card"]
        == "5678"
    )


def test_card_heading_after_last_row_carries_next_page_card_suffix():
    words = [
        [40, 95, 65, 105, "09/29"],
        [90, 95, 115, 105, "10/02"],
        [550, 95, 580, 105, "788"],
    ]
    plan = page_plan(words, 600, 2)
    tail = plan["card_requests"][-1]
    assert tail["clip"][1] > plan["rows"][-1]["y"]
    assert tail["clip"][3] - tail["clip"][1] <= 30
    assert tail["psm"] == 7
    assert (tail["verification"]["clip"][1], tail["verification"]["clip"][3]) == (
        tail["clip"][1],
        tail["clip"][3],
    )
    heading_y = sum(tail["clip"][1::2]) / 2
    words = [
        OCRWord("HE:", 135, heading_y, 39),
        OCRWord("S45787******", 170, heading_y, 52),
        OCRWord("2468", 274, heading_y, 87),
    ]
    event = card_event(words, [OCRWord("*2468", 275, heading_y, 89)])
    previous_page = assign_cards(plan["rows"], event)
    next_page = assign_cards([{"y": 108}], [], previous_page["active_card"])
    assert previous_page["rows"][0]["card_last4"] is None
    assert next_page["rows"][0]["card_last4"] == "2468"


def test_three_card_sections_assign_the_tail_heading_to_next_page():
    rows = [{"y": 20}, {"y": 40}, {"y": 60}]
    events = [
        {"y": 30, "card_last4": "5794"},
        {"y": 50, "card_last4": "9290"},
        {"y": 70, "card_last4": "2468"},
    ]
    current_page = assign_cards(rows, events)
    next_page = assign_cards([{"y": 10}], [], current_page["active_card"])
    assert [row["card_last4"] for row in current_page["rows"]] == [None, "5794", "9290"]
    assert next_page["rows"][0]["card_last4"] == "2468"


def test_independent_last_four_crop_must_agree_with_card_heading():
    words = [OCRWord("卡號123456******5678", 150, 30, 40)]
    assert card_event(words, [OCRWord("5678", 275, 30, 95)])[0]["card_last4"] == "5678"
    assert card_event(words, [OCRWord("4321", 275, 30, 95)])[0]["card_last4"] is None
    assert card_event(words, [OCRWord("5678", 275, 30, 40)])[0]["card_last4"] is None
    damaged_bin = [OCRWord("卡號S23456******5678", 150, 30, 40)]
    assert card_event(damaged_bin, [OCRWord("5678", 275, 30, 95)])[0]["card_last4"] == "5678"
    ambiguous = [OCRWord("卡號123456******5678 卡號123456******4321", 150, 30, 95)]
    assert card_event(ambiguous)[0]["card_last4"] is None


def test_verified_suffix_recovers_card_when_wide_ocr_drops_masked_number():
    heading = [OCRWord("卡號：", 150, 30, 0)]
    suffix = [OCRWord("2468", 275, 30, 0)]
    assert card_event(heading, suffix)[0]["card_last4"] == "2468"
    assert card_event(heading)[0]["card_last4"] is None
    # The real HSBC page-bottom crop can OCR an extra BIN digit and collapse
    # six mask glyphs to three, while the isolated suffix crop remains exact.
    collapsed = [OCRWord("1234567***2468", 150, 30, 0)]
    assert card_event(collapsed, suffix)[0]["card_last4"] == "2468"
    assert card_event(collapsed, [OCRWord("9290", 275, 30, 0)])[0]["card_last4"] is None


def test_hsbc_card_suffix_survives_ocr_label_and_mask_fragmentation():
    # On the October HSBC PDF, OCR rendered 卡號 as "EE:" and split the mask
    # across tokens into nine stars. Require the isolated suffix to agree.
    observed = [OCRWord("EE:545787******929O|", 150, 30, 0)]
    assert card_event(observed, [OCRWord("*9290", 275, 30, 0)])[0]["card_last4"] == "9290"
    assert card_event(observed, [OCRWord("*2468", 275, 30, 0)])[0]["card_last4"] is None

    # OCR token boxes from this same crop differ by just over four points.
    split_boxes = [
        OCRWord("EGE:", 132, 148.8, 25),
        OCRWord("S45", 166, 150.32, 0),
        OCRWord("787*****", 192, 147.92, 0),
        OCRWord("*", 265, 146.16, 0),
        OCRWord("5794", 274, 147.92, 0),
        OCRWord("|", 336, 148.8, 95),
    ]
    assert card_event(split_boxes, [OCRWord("*5794", 265, 147.92, 81)])[0][
        "card_last4"
    ] == "5794"


def test_first_page_ledger_and_two_cards_are_not_skipped(monkeypatch):
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=840)
        for y, amount in ((100, "30"), (150, "20")):
            for x, text in ((40, "09/01"), (95, "09/02"), (550, amount)):
                page.insert_text((x, y), text, fontsize=8)
        plan = page_plan(page.get_text("words"), 600, 1)
        row_y = [r["y"] for r in plan["rows"]]

        def recognize(page, clip, dpi):
            if dpi == 450:
                card = "5678" if clip.y1 < row_y[0] else "4321"
                if clip.width < 100:
                    return [OCRWord(card, 275, clip.y1 - 5, 95)]
                return [OCRWord("卡號123456******" + card, 150, clip.y1 - 5, 95)]
            return [OCRWord("SYNTHETIC SHOP", 150, y, 95) for y in row_y]

        rows = hsbc_rows(PymupdfReader(pdf), FakeEngine(pdf, recognize))
    assert [r.source_page for r in rows] == [1, 1]
    assert [r.card_last4 for r in rows] == ["5678", "4321"]
    assert [r.amount for r in rows] == [30, 20]


def test_zero_payable_keeps_account_balance_reconciliation_and_requires_review():
    summary = (
        "HSBC Cashback Credit Card\n2026/10/27\n2026/10/09\n390000\n195000\n100\n-100\n0\n50\n0\n0"
    )
    row = OCRTransactionRow("10/01", "10/02", "SYNTHETIC SHOP", Decimal(50), 1, 95, "5678")
    payment = OCRTransactionRow("10/01", "10/01", "PAYMENT", Decimal(-100), 1, 95)
    statement, payload = parse_document(
        PDFDocument(summary, 1, "fictional", (summary,), (payment, row))
    )
    assert statement.total_due == 0
    assert statement.reconciliation_status == "passed"
    assert statement.parse_status == "manual_review"
    assert any("本期應繳為零" in reason for reason in payload["review_reasons"])
    wrong = OCRTransactionRow("10/01", "10/02", "SYNTHETIC SHOP", Decimal(49), 1, 95, "5678")
    assert (
        HsbcParser()
        .parse(PDFDocument(summary, 1, "fictional", (summary,), (payment, wrong)))
        .reconciliation_status
        == "failed"
    )
    assert not HsbcParser._layout_summary(summary.replace("\n-100\n", "\n-99\n")).consistent
    refund = OCRTransactionRow("10/01", "10/02", "SYNTHETIC REFUND", Decimal(-50), 1, 95, "5678")
    live_summary = summary.replace("Cashback", "Live+")
    credit, credit_payload = parse_document(
        PDFDocument(live_summary, 1, "fictional", (live_summary,), (payment, refund))
    )
    assert credit.reconciliation_status == "passed"
    assert credit.parse_status == "manual_review"
    assert credit.transactions[-1].amount == -50
    assert any("正值列示退款" in reason for reason in credit_payload["review_reasons"])
    bad_refund = OCRTransactionRow("10/01", "10/02", "REFUND", Decimal(-49), 1, 95, "5678")
    assert (
        HsbcParser()
        .parse(PDFDocument(live_summary, 1, "fictional", (live_summary,), (payment, bad_refund)))
        .reconciliation_status
        == "failed"
    )


def test_statement_card_name_is_kept_in_import_payload():
    summary = (
        "HSBC Cashback Credit Card\n2026/10/27\n2026/10/09\n390000\n195000\n100\n-100\n0\n50\n0\n0"
    )
    payment = OCRTransactionRow("10/01", "10/01", "PAYMENT", Decimal(-100), 1, 95)
    purchase = OCRTransactionRow("10/01", "10/02", "SHOP", Decimal(50), 1, 95, "2468")
    _, payload = parse_document(
        PDFDocument(summary, 1, "fictional", (summary,), (payment, purchase)),
        "HSBC Live+ Credit Card Statement",
    )
    assert payload["card_name"] == "Live+"


def test_native_card_sections_are_not_merchant_text_or_statement_wide_card():
    text = (
        "HSBC信用卡\n繳款截止日：2026/10/27\n本期應繳總額：50\n最低應繳：10\n"
        "交易說明\n卡號：123456******5678\n10/01\n10/02\nSHOP A\n30\n"
        "卡號：123456******4321\n10/03\n10/04\nSHOP B\n20\n"
    )
    result = HsbcParser().parse(document(text))
    assert [t.card_last4 for t in result.transactions] == ["5678", "4321"]
    assert [t.merchant for t in result.transactions] == ["SHOP A", "SHOP B"]
    assert result.card_last4 is None
    assert not any("尚未取得可確認的卡號" in reason for reason in review_reasons(result))
    unclear = HsbcParser().parse(document(text.replace("卡號：123456******4321", "卡號：未辨識")))
    assert [tx.card_last4 for tx in unclear.transactions] == ["5678", None]
    assert unclear.card_last4 is None  # Export/UI must not fall back to the first card.
    assert unclear.parse_status == "manual_review"
    assert any("停止沿用上一張卡" in reason for reason in review_reasons(unclear))


@pytest.mark.parametrize("bank,parser", [("first", FirstParser), ("cathay", CathayParser)])
def test_horizontal_ledger_preserves_all_fields_and_strict_subtotals(bank, parser):
    original = (ROOT / f"tests/fixtures/{bank}-statement.txt").read_text()
    horizontal = original
    if bank == "first":
        horizontal = horizontal.replace("最低應繳金額\n290", "最低應繳金額 290")
        horizontal = horizontal.replace(
            "09/20 感謝您本行自動扣繳已收到\n-100", "09/20 感謝您本行自動扣繳已收到 -100"
        )
        horizontal = horizontal.replace(
            "09/21\n09/23 合成商店\n300\n5678", "09/21 09/23 合成商店 300 5678"
        )
        horizontal = horizontal.replace(
            "10/05\n10/05 合成回饋\n-10\n5678", "10/05 10/05 合成回饋 -10 5678"
        )
        horizontal = horizontal.replace("小計\n290", "小計 290").replace(
            "您的本期金額總計\n290", "您的本期金額總計 290"
        )
    else:
        horizontal = horizontal.replace("上期帳單總額\n100", "上期帳單總額 100")
        horizontal = horizontal.replace(
            "08/14\n08/18\n本行自動扣繳\n-100", "08/14 08/18 本行自動扣繳 -100"
        )
        horizontal = horizontal.replace(
            "09/03\n09/04\n合成商店\n300\n5678\nTW\nTWD", "09/03 09/04 合成商店 300 5678 TW TWD"
        )
        horizontal = horizontal.replace(
            "09/05\n09/05\n合成退款\n-10\n5678\nTW\nTWD", "09/05 09/05 合成退款 -10 5678 TW TWD"
        )
        for label, value in (
            ("繳款小計", "-100"),
            ("正卡本期消費", "290"),
            ("本期應繳總額", "290"),
        ):
            horizontal = horizontal.replace(label + "\n" + value, label + " " + value)
    assert parser().parse(document(horizontal)) == parser().parse(document(original))
    subtotal = "小計 290" if bank == "first" else "繳款小計 -100"
    with pytest.raises(ValueError, match="ledger_subtotal"):
        parser().parse(document(horizontal.replace(subtotal, "")))


def test_esun_fee_rewards_before_purchase_section_are_kept_and_reconciled():
    summary = (
        "玉山信用卡帳單\n繳款截止日：115/10/08\n"
        "繳款幣別 上期未繳餘額 本期新增款項 本期應繳總金額 本期最低應繳金額\n"
        "TWD 0 90 90 10\n消費日 入帳日\n"
        "上期應繳金額： TWD 200\n09/01 感謝您辦理自動轉帳繳款 TWD -200\n"
        "本期費用明細：\n09/02 09/03 合成現金回饋 TWD -10\n"
        "本期消費明細：\n卡號：1234-XXXX-XXXX-5678\n"
        "09/05 09/06 SYNTHETIC SHOP 24 TWD 100\n本期合計： TWD 90\n"
    )
    result = EsunParser().parse(document(summary))
    assert [tx.amount for tx in result.transactions] == [-10, 100]
    assert [tx.card_last4 for tx in result.transactions] == [None, "5678"]
    assert result.reconciliation_status == "passed"
    assert (
        EsunParser().parse(document(summary.replace("TWD 100", "TWD 99"))).reconciliation_status
        == "failed"
    )
    unchecked = EsunParser().parse(document(summary.replace("本期合計： TWD 90", "")))
    assert unchecked.reconciliation_status == "not_checked"




def test_collapsed_card_mask_needs_independent_agreeing_suffix():
    words = [OCRWord("木號:654321*", 135, 148, 0), OCRWord("1234", 274, 148, 0)]
    suffix = [OCRWord("*123", 264, 148, 0), OCRWord("4", 303, 148, 0)]
    assert card_event(words, suffix)[0]["card_last4"] == "1234"
    assert card_event(words)[0]["card_last4"] is None
    assert card_event(words, [OCRWord("5678", 274, 148, 0)])[0]["card_last4"] is None
    assert card_event([OCRWord("SHOP654321*1234", 135, 148, 0)], suffix) == []
    assert card_event([OCRWord("654321*1234", 135, 148, 0)], suffix) == []
