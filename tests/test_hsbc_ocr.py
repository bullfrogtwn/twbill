"""Synthetic OCR alignment tests; no real mail, statements or OCR service."""

from decimal import Decimal

import pymupdf
import pytest
from ocr_fakes import FakeEngine, OCRWord, native_rows

from twbill.banks.hsbc import HsbcParser
from twbill.models import OCRTransactionRow, PDFDocument
from twbill.ocr_flow import hsbc_rows
from twbill.pdf.pymupdf_ocr import PymupdfReader

SUMMARY = """HSBC Cashback Business Titanium Credit Card
2026/01/27
2026/01/09
390,000
195,000
09.680%
100
-100
0
50
50
10
"""


def synthetic_document() -> pymupdf.Document:
    doc = pymupdf.open()
    doc.new_page(width=601.2, height=1008)
    page = doc.new_page(width=601.2, height=1008)
    for y, tx, posting, amount in [(80, "12/30", "01/02", "-100"), (105, "01/03", "01/05", "150")]:
        page.insert_text((45.4, y), tx, fontname="cour", fontsize=8)
        page.insert_text((96.5, y), posting, fontname="cour", fontsize=8)
        page.insert_text((548, y), amount, fontname="cour", fontsize=8)
    # The foreign amount is in a separate column and must not be stored as TWD.
    page.insert_text((355, 105), "USD 999.99", fontname="cour", fontsize=8)
    return doc


def test_ocr_aligns_each_merchant_to_native_row_and_excludes_foreign_amount(monkeypatch):
    with synthetic_document() as doc:
        rows = native_rows(doc[1])

        def fake_words(*args, **kwargs):
            return [
                OCRWord("PAYMENT", 140, rows[0].y, 95),
                OCRWord("SHOP", 140, rows[1].y, 95),
                OCRWord("Summary", 140, rows[1].y + 12, 99),
            ]

        result = hsbc_rows(PymupdfReader(doc), FakeEngine(doc, fake_words))
        assert [r.merchant for r in result] == ["PAYMENT", "SHOP"]
        assert [r.amount for r in result] == [Decimal(-100), Decimal(150)]
        assert all(r.source_page == 2 for r in result)


def test_missing_ocr_merchant_cannot_silently_drop_transaction(monkeypatch):
    with synthetic_document() as doc:
        rows = hsbc_rows(PymupdfReader(doc), FakeEngine(doc, lambda *a: []))
        assert len(rows) == 2
        assert all(row.merchant == "商店名稱未辨識（請人工確認）" for row in rows)
        assert all(row.confidence == 0 for row in rows)


def test_native_row_missing_posting_date_is_rejected():
    with synthetic_document() as doc:
        doc[1].add_redact_annot(pymupdf.Rect(90, 65, 125, 82))
        doc[1].apply_redactions()
        with pytest.raises(ValueError, match="native_row_incomplete"):
            native_rows(doc[1])


@pytest.mark.parametrize("confidence,status", [(95, "parsed"), (50, "parsed")])
def test_ledger_reconciliation_and_year_rollover(confidence, status):
    rows = (
        OCRTransactionRow("12/30", "01/02", "PAYMENT", Decimal(-100), 2, 95),
        OCRTransactionRow("01/03", "01/05", "SHOP", Decimal(50), 2, confidence),
    )
    parsed = HsbcParser().parse(PDFDocument(SUMMARY, 2, "synthetic", (SUMMARY, ""), rows))
    assert parsed.reconciliation_status == "passed"
    assert parsed.parse_status == status
    assert parsed.transactions[0].transaction_date.isoformat() == "2025-12-30"
    assert parsed.transactions[0].posting_date.isoformat() == "2026-01-02"
    assert "merchant_source=local_ocr" in parsed.transactions[1].description


def test_ocr_reconciliation_mismatch_requires_review():
    row = OCRTransactionRow("01/03", "01/05", "SHOP", Decimal(49), 2, 95)
    parsed = HsbcParser().parse(PDFDocument(SUMMARY, 2, "synthetic", (SUMMARY, ""), (row,)))
    assert parsed.reconciliation_status == "failed"
    assert parsed.parse_status == "manual_review"








