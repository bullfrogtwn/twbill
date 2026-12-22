"""Conservative attachment classification and zero-activity summary regressions."""

from decimal import Decimal

import pytest

from twbill.banks.documents import assess_document
from twbill.banks.hsbc import HsbcParser
from twbill.core import requires_review, review_reasons
from twbill.models import PDFDocument

ZERO_SUMMARY = """HSBC Cashback Business Titanium Credit Card
2026/10/20
2026/10/01
400,000
200,000
9.68%
0
-100
-100
0
0
0
"""


def doc(text=ZERO_SUMMARY, extra=""):
    return PDFDocument(text + "\n" + extra, 2, "synthetic", (text, extra))


def test_hsbc_zero_new_amount_summary_is_kept_without_needing_review():
    document = doc()
    assert assess_document(document).kind == "statement_summary_only"
    result = HsbcParser().parse(document)
    assert result.transactions == ()
    assert result.total_due == Decimal(0)
    # A zero-activity card is a card without a ledger, not a statement to double-check.
    assert result.parse_status == "parsed"
    assert result.reconciliation_status == "passed"
    assert review_reasons(result) == []
    # The Android side reads this with getBoolean; anything but a real bool crashes it.
    assert requires_review(result) is False


@pytest.mark.parametrize(
    "extra", ["09/01\n09/02", "09/01 09/02 SHOP 20", "交易說明", "posting date"]
)
def test_missing_ledger_with_date_or_table_evidence_is_not_summary_only(extra):
    assert not HsbcParser.summary_only(doc(extra=extra))


def test_nonzero_or_inconsistent_summary_is_not_empty_success():
    for text in [
        ZERO_SUMMARY.replace("-100\n-100", "-90\n-100"),
        ZERO_SUMMARY.replace("-100\n0\n0\n0", "-100\n200\n100\n10"),
    ]:
        assert not HsbcParser.summary_only(doc(text))
        with pytest.raises(ValueError):
            HsbcParser().parse(doc(text))


def test_known_payment_slip_attachment_is_skipped_without_review():
    unknown = doc("unrecognized document")
    assert assess_document(unknown, "HSBC.pdf").kind == "unknown"
    hint = assess_document(unknown, "TSB_PaymentSlip_202609.pdf")
    assert hint.kind == "payment_slip"
    assert hint.reason == "supplementary_document"


def test_explicit_payment_slip_content_can_be_classified():
    result = assess_document(doc("台新信用卡繳款單\n繳款帳號\n應繳金額"))
    assert result.kind == "payment_slip"






def test_known_statement_uses_its_main_attachment_name():
    text = "DEMO BANK STATEMENT\nTOTAL: 10\nDUE DATE: 2026-10-20"
    assert assess_document(doc(text), "TSB_Statement_202609.pdf").kind == "statement"


def test_zero_summary_does_not_invoke_transaction_ocr(monkeypatch):
    import pymupdf

    from twbill.pdf.extract import extract_pdf

    def unexpected_ocr(*args, **kwargs):
        raise AssertionError("Summary-only PDF must not request transaction OCR")

    monkeypatch.setattr("twbill.ocr_flow.hsbc_rows", unexpected_ocr)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((50, 50), ZERO_SUMMARY, fontsize=8)
        pdf.new_page()
        data = pdf.tobytes()
    extracted = extract_pdf(data, hsbc_ocr_enabled=True)
    result = HsbcParser().parse(extracted)
    assert result.parse_status == "parsed"
    assert result.transactions == ()




@pytest.mark.parametrize(
    "filename",
    [
        "statement.pdf",
        "TSB_PaymentSlip_202609.pdf.exe",
        "TSB_PaymentSlip.pdf",
        "other_PaymentSlip_202609.pdf",
    ],
)
def test_unknown_attachment_names_are_not_automatically_skipped(filename):
    assert assess_document(doc(""), filename).kind == "unknown"


