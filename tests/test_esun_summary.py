"""Synthetic checks for image labels matched against native PDF dates."""

import pymupdf
import pytest
from ocr_fakes import FakeEngine, OCRWord

from twbill.ocr_flow import esun_summary
from twbill.pdf.pymupdf_ocr import PymupdfReader


@pytest.mark.parametrize(
    "native_date,confidence,expected",
    [
        ("115/09/21", 90, "帳單結帳日：115/09/21"),
        ("2026/10/21", 90, "帳單結帳日：2026/10/21"),
        ("115/09/20", 90, ""),
        ("115/09/21", 40, ""),
    ],
)
def test_summary_date_needs_confident_label_and_matching_native_row(
    native_date, confidence, expected
):
    with pymupdf.open() as document:
        page = document.new_page(width=600, height=840)
        page.insert_text((220, 350), native_date, fontsize=10)
        native = page.get_text("words")[0]
        y = (native[1] + native[3]) / 2
        shown = native_date if expected else "115/09/21"
        words = [OCRWord("帳單結帳日", 30, y, 90), OCRWord(shown, 220, y, confidence)]
        engine = FakeEngine(document, lambda *args: words)
        assert esun_summary(PymupdfReader(document), engine) == expected
