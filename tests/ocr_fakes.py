"""Stand-ins for the OCR engine: the test says which words an image region contains."""

import pymupdf

from twbill.ocr import OCRWord
from twbill.ocr import native_rows as shared_native_rows

__all__ = ["FakeEngine", "OCRWord", "native_rows", "patch_engine"]


def native_rows(page):
    return shared_native_rows(page.get_text("words"), page.rect.width)


class FakeEngine:
    """``words(page, clip, dpi)`` gets a pymupdf page, a Rect and the DPI, and returns OCRWords."""

    def __init__(self, document, words):
        self._document = document
        self._words = words
        self.evidence = []

    def read(self, page, clip, dpi, role):
        found = self._words(self._document[page], pymupdf.Rect(clip), dpi)
        return [dict(text=w.text, x=w.x, y=w.y, confidence=w.confidence) for w in found]

    def read_image(self, page, index):
        return None

    def confidence_available(self, words):
        return True

    def step(self, name):
        pass

    def row_done(self, *args):
        pass

    def page_done(self, *args):
        pass


def patch_engine(monkeypatch, words):
    """Make every PDF the desktop reader opens use ``words`` instead of the OCR models."""
    monkeypatch.setattr(
        "twbill.pdf.pymupdf_ocr.make_recognizer", lambda reader: FakeEngine(reader._d, words)
    )
