"""Desktop PDF reader for :mod:`twbill.ocr_flow`: pymupdf supplies text, positions and pixels.

The Android counterpart is ``AndroidPdfReader.kt`` (PDFBox and PdfRenderer). Both answer the same
questions; what is read, how it is recognised and what it means is decided by the shared core.
"""

import pymupdf

from twbill.ocr_engine import Recognizer
from twbill.ocr_port_onnx import OnnxPort

MAX_RENDER_PIXELS = 8_000_000
MAX_IMAGES_PER_PAGE = 1000


class PymupdfReader:
    def __init__(self, document: pymupdf.Document):
        self._d = document
        self.page_count = document.page_count
        self._info = {}

    def text(self, page):
        return self._d[page].get_text("text")

    def words(self, page):
        return self._d[page].get_text("words")

    def size(self, page):
        rect = self._d[page].rect
        return rect.width, rect.height

    def render(self, page, clip, dpi):
        """``(width, height, RGB bytes)`` of a region of a page."""
        rect = pymupdf.Rect(clip) & self._d[page].rect
        scale = dpi / 72
        if rect.is_empty or rect.width * rect.height * scale**2 > MAX_RENDER_PIXELS:
            raise ValueError("ocr_pixel_limit_exceeded")
        pixmap = self._d[page].get_pixmap(
            matrix=pymupdf.Matrix(scale, scale), clip=rect, alpha=False, colorspace=pymupdf.csRGB
        )
        return pixmap.width, pixmap.height, pixmap.samples

    def _images(self, page):
        if page not in self._info:
            self._info[page] = self._d[page].get_image_info(xrefs=True)[:MAX_IMAGES_PER_PAGE]
        return self._info[page]

    def merchant_images(self, page):
        """Every image on the page: its box, size and whether it is an intact one-bit stencil."""
        found = []
        for item in self._images(page):
            a, b, c, d, _, _ = item["transform"]
            simple = abs(b) < 0.001 and abs(c) < 0.001 and a > 0 and d != 0
            found.append(
                dict(
                    bbox=[round(v, 3) for v in item["bbox"]],
                    width=item["width"],
                    height=item["height"],
                    usable=bool(simple and item.get("bpc") == 1 and item.get("xref")),
                )
            )
        return found

    def image_pixels(self, page, index):
        """``(width, height, gray bytes)`` of one stencil image: dark text on white."""
        pixmap = pymupdf.Pixmap(self._d, self._images(page)[index]["xref"])
        if pixmap.n != 1 or pixmap.width * pixmap.height > 1_000_000:
            raise ValueError("unsupported_merchant_image")
        # A stencil mask is stored as coverage (255 where the text is painted); the shared pipeline,
        # like the Android reader, expects dark text on white.
        return pixmap.width, pixmap.height, bytes(255 - value for value in pixmap.samples)


def make_recognizer(reader):
    """The OCR engine for desktop runs: shared pipeline, onnxruntime for Python as the port."""
    return Recognizer(reader, OnnxPort())
