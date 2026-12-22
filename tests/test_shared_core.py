"""Cross-platform business behavior and transactional legacy migrations."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from twbill.core import billing_period, review_reasons
from twbill.models import Statement, Transaction


def statement():
    return Statement(
        "hsbc",
        date(2026, 10, 9),
        None,
        None,
        date(2026, 10, 27),
        Decimal("0.30"),
        Decimal("0.10"),
        "TWD",
        "0042",
        (Transaction(date(2026, 10, 1), date(2026, 10, 2), "測試商店", Decimal("0.30")),),
        reconciliation_status="passed",
    )






def test_period_priority_and_year_rollover_are_shared():
    full = statement()
    assert billing_period(full, "以下為您9月份", "114年08月").value == "2026-10"
    missing = replace(full, statement_date=None, payment_due_date=date(2026, 1, 20))
    assert billing_period(missing, "以下為您12月份", "115年01月").value == "2025-12"
    from_subject = billing_period(missing, "", "115年01月信用卡帳單")
    assert from_subject.value == "2026-01" and from_subject.needs_review
    assert billing_period(missing, "", "115年01月與115年02月").value is None


def test_review_reasons_explain_all_review_conditions():
    parsed = statement()
    assert review_reasons(parsed) == []
    assert review_reasons(replace(parsed, reconciliation_status="failed")) == [
        "帳單金額與交易明細核對不符"
    ]
    assert review_reasons(replace(parsed, reconciliation_status="not_checked")) == [
        "此帳單格式尚未自動核對金額，請對照原始帳單"
    ]
    assert review_reasons(parsed, period_review=True) == ["帳期由郵件主旨推定，需確認"]
    low_ocr = replace(
        parsed,
        transactions=(
            replace(
                parsed.transactions[0],
                description="merchant_source=local_ocr;confidence=50.0",
            ),
        ),
        parse_status="manual_review",
    )
    assert review_reasons(low_ocr) == []
    missing_ocr = replace(
        low_ocr,
        transactions=(replace(low_ocr.transactions[0], merchant="商店名稱未辨識（請人工確認）"),),
    )
    assert review_reasons(missing_ocr) == []
    assert review_reasons(replace(parsed, parse_status="manual_review")) == ["解析結果需人工確認"]




















def test_shared_redaction_keeps_codes_and_masks_credentials_and_cards():
    from twbill.redaction import redact

    text = "status=8 access_token=private-token owner@example.invalid 4111111111111111"
    result = redact(text)
    assert "status=8" in result
    assert all(
        v not in result for v in ["private-token", "owner@example.invalid", "4111111111111111"]
    )
    assert redact(result) == result








def test_redaction_preserves_logcat_time_pid_tid_and_masks_grouped_cards():
    from twbill.redaction import redact

    prefix = "10-14 17:21:57.123 13877 13916 I SDK: "
    text = prefix + "access_token=private card=4111 1111 1111 1111 amex=3782-822463-10005"
    result = redact(text)
    assert result.startswith(prefix)
    assert "private" not in result
    assert "4111" not in result and "3782" not in result


def test_hsbc_ocr_layout_and_names():
    from twbill import ocr

    words = [[40, 95, 65, 105, "10/01"], [90, 95, 115, 105, "10/02"], [520, 95, 550, 105, "100"]]
    plan = ocr.page_plan(words, 600, 2)
    row = plan["rows"][0]
    detected = [
        dict(text="測試", x=155, y=100, confidence=0),
        dict(text="商店", x=185, y=100, confidence=0),
    ]
    name = ocr.recognize_row(row, [ocr.OCRWord(**w) for w in detected])
    assert name["merchant"] == "測試商店" and not name["missing"]
    assert name == ocr.recognize_row(row, [ocr.OCRWord(**w) for w in detected])
    missing = ocr.recognize_row(row, [])
    assert ocr.choose_result(missing, name) == name
    assert not ocr.needs_retry(name, 8)
    final = ocr.transaction_result(row, ocr.choose_result(missing, name))
    assert final["amount"] == "100" and final["merchant"] == "測試商店"








