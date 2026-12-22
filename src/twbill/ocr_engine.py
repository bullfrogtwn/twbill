"""The OCR engine the shared flow uses, identical on every platform.

It asks the platform's *reader* for pixels (a rendered crop of a page, or one embedded image), runs the
shared PP-OCRv5 pipeline (:mod:`twbill.ppocr`) on them, and turns the result into the words, evidence
screenshots and notes the flow needs. The only platform-specific parts are the reader (PDF library) and
the port (model runner); nothing here knows which they are.
"""

import base64
import hashlib
import time

from twbill.ppocr import PpOcr, pad_gray, png

MAX_SCREENSHOT_BYTES = 1_000_000
EVIDENCE_DPI = 300
EVIDENCE_HALF_HEIGHT = 6.0  # points above and below a row's centre; rows are about 12 points apart
IMAGE_PADDING = 20
# Reads of merchant names and card numbers may fail without losing the dates and amounts; labels and
# financial cells are required, so their failures stop the import.
OPTIONAL_ROLES = ("merchant", "merchant-retry", "card")
STENCIL_ROLES = ("merchant", "merchant-retry")


class Recognizer:
    def __init__(self, reader, port, note=None):
        self.reader = reader
        self.ocr = PpOcr(port)
        self._note = note or (lambda message, level="資訊": None)
        self.evidence = []
        self._failed = False
        self._original = None
        self._cache = {}
        self._counts = dict(original=0, cached=0)

    def note(self, message, level="資訊"):
        self._note(message, level)

    def step(self, name):
        self.note(
            {
                "esun_summary": "開始辨識玉山帳單摘要的日期。",
                "ctbc": "開始辨識中信帳單欄位與交易說明。",
            }.get(name, "開始執行本機中文文字辨識。")
        )

    # -- reading ---------------------------------------------------------------------------------

    def _clamp(self, page, clip):
        width, height = self.reader.size(page)
        left, top = min(max(clip[0], 0.0), width), min(max(clip[1], 0.0), height)
        return [left, top, min(max(clip[2], left), width), min(max(clip[3], top), height)]

    def read(self, page, clip, dpi, role):
        """Words found in one crop of a page: ``[{text, x, y, confidence}]`` in page coordinates."""
        optional = role in OPTIONAL_ROLES
        if optional and self._failed:
            return []
        try:
            clip = self._clamp(page, clip)
            started = time.perf_counter()
            width, height, data = self.reader.render(page, clip, dpi)
            self.ocr._clock("render", started)
            scale_x = width / max(clip[2] - clip[0], 1e-6)
            scale_y = height / max(clip[3] - clip[1], 1e-6)
            words = [
                dict(
                    text=line["text"],
                    x=clip[0] + line["x0"] / scale_x,
                    y=clip[1] + (line["y0"] + line["y1"]) / 2 / scale_y,
                    # A glyph score says nothing about which card a heading names, so card
                    # headings are confirmed by agreeing crops, never by confidence.
                    confidence=0.0 if role == "card" else line["confidence"],
                )
                for line in self.ocr.lines(data, width, height, stencil=role in STENCIL_ROLES)
                # A box that read as nothing carries no text; its zero confidence must not lower the row's.
                if line["text"].strip()
            ]
            self.note(
                f"辨識診斷：第 {page + 1} 頁（{role}），{dpi} DPI，文字行 {len(words)} 個。", "偵錯"
            )
            return words
        except Exception as error:
            if not optional:
                raise
            self._failed = True
            self.note(
                f"商店名稱 OCR 未完成；已保留原生日期與金額（{type(error).__name__}: {str(error)[:400]}）",
                "偵錯",
            )
            return []

    def read_image(self, page, index):
        """The words of one intact PDF image cell, or ``None`` to fall back to a rendered crop."""
        self._original = None
        if self._failed:
            return None
        try:
            width, height, data = self.reader.image_pixels(page, index)
            fingerprint = hashlib.sha256(f"{width}x{height}".encode() + data).hexdigest()
            words = self._cache.get(fingerprint)
            if words is None:
                text, confidence = self.ocr.stencil_line(data, width, height)
                if not text.strip():
                    return None
                words = [dict(text=text, x=0, y=0, confidence=confidence)]
                if len(self._cache) < 128:
                    self._cache[fingerprint] = words
            else:
                self._counts["cached"] += 1
            self._counts["original"] += 1
            self._original = (page, index)
            return [dict(word) for word in words]
        except Exception as error:
            self.note(
                f"原始交易圖片辨識未完成；改用 PDF 裁切辨識（{type(error).__name__}: {str(error)[:400]}）",
                "偵錯",
            )
            return None

    def confidence_available(self, words):
        return any(word.get("confidence", 0) > 0 for word in words)

    # -- evidence and notes ------------------------------------------------------------------------

    def row_done(self, index, page, plan, row, image_index, result):
        """Every row keeps the image its name was read from, so the result can be checked by eye."""
        original = self._original == (page, image_index)
        self._original = None
        try:
            if original:
                width, height, data = self.reader.image_pixels(page, image_index)
                width, height, data = pad_gray(data, width, height, IMAGE_PADDING)
                encoded = png(data, width, height, 1)
            else:
                left, _, right, _ = plan["clip"]
                clip = self._clamp(
                    page,
                    [left, row["y"] - EVIDENCE_HALF_HEIGHT, right, row["y"] + EVIDENCE_HALF_HEIGHT],
                )
                width, height, data = self.reader.render(page, clip, EVIDENCE_DPI)
                encoded = png(data, width, height, 3)
            if len(encoded) > MAX_SCREENSHOT_BYTES:
                raise ValueError("ocr_screenshot_too_large")
            self.evidence.append(
                dict(
                    transaction_index=index,
                    confidence=float(result["confidence"]),
                    image_png=base64.b64encode(encoded).decode("ascii"),
                )
            )
        except Exception as error:
            self.note(f"交易名稱截圖未保存；帳單仍可匯入（{type(error).__name__}）", "偵錯")
        if result["missing"]:
            self.note(
                f"第 {page + 1} 頁有交易未辨識到商店名稱；已保留日期與金額，請人工確認。", "警告"
            )

    def finish(self):
        """Seconds per stage and how many times each ran (see PpOcr.stats)."""
        stats = self.ocr.stats
        parts = [
            f"{name} {seconds:.1f}s×{int(stats.get(name + '#', 0))}"
            for name, seconds in stats.items()
            if not name.endswith("#")
        ]
        self.note("OCR 各階段耗時：" + "，".join(parts), "偵錯")

    def page_done(self, page, rows, missing):
        self.note(
            f"交易說明影像來源：累計原始圖片 {self._counts['original']} 筆，原圖快取命中 "
            f"{self._counts['cached']} 筆。",
            "偵錯",
        )
        self.note(
            f"商店名稱辨識：第 {page + 1} 頁共 {rows} 筆，辨識到 {rows - missing} 筆，缺漏 {missing} 筆。"
        )
