"""The one OCR flow, for every platform.

Which pages are read, where, in what order, how rows are matched to cards, when a read is retried and
how the result becomes transaction rows is decided here and nowhere else. The desktop reader and the
Android app both call :func:`run_ocr`. They differ only in two adapters, and nothing else:

``reader``  the PDF library (pymupdf on the desktop, PDFBox and PdfRenderer on Android):
    ``page_count``; ``text(page)``; ``words(page)`` as ``[x0, y0, x1, y1, text]``; ``size(page)``;
    ``render(page, clip, dpi)`` -> ``(width, height, RGB bytes)``; ``merchant_images(page)`` ->
    ``[{bbox, width, height, usable}]``; ``image_pixels(page, index)`` -> ``(width, height, gray bytes)``.

``port``    the model runner (onnxruntime for Python, or onnxruntime-mobile):
    ``run(name, data, shape)`` -> ``(data, shape)``. See :mod:`twbill.ppocr`.

Cropping, image processing, text-line detection, recognition and evidence screenshots are shared
(:mod:`twbill.ocr_engine`, :mod:`twbill.ppocr`); the platform only reads pixels and runs a model.
``tests/test_ocr_parity.py`` and the structure of ``PdfImporter.kt`` keep it that way.
"""

import base64
import json
from dataclasses import asdict, dataclass
from decimal import Decimal

from twbill.banks.statement_pages import is_payment_slip
from twbill.models import OCRTransactionRow, PDFDocument
from twbill.ocr import (
    OCRWord,
    assign_cards,
    card_event,
    choose_result,
    needs_retry,
    ocr_steps,
    page_plan,
    recognize_row,
    retry_plan,
    source_image_plan,
    summary_card_requests,
    unique_verified_card,
)
from twbill.ppocr import model_bytes, png

# What a crop is for. An engine may treat them differently (scale, how it reports confidence).
ROLE_MERCHANT = "merchant"
ROLE_MERCHANT_RETRY = "merchant-retry"
ROLE_CARD = "card"
ROLE_CELL = "cell"
ROLE_SUMMARY = "summary"


@dataclass(frozen=True)
class OcrOutcome:
    text: str
    pages: tuple
    rows: tuple
    statement_card: str | None
    evidence: tuple = ()


def _words(items):
    return [OCRWord(item["text"], item["x"], item["y"], item["confidence"]) for item in items]


def _skipped(reader, page):
    """A page that is not part of the statement: a payment slip, or blanked by the platform."""
    text = reader.text(page)
    return not text.strip() or is_payment_slip(text)


def _read(engine, page, clip, dpi, role):
    return _words(engine.read(page, list(clip), dpi, role))


# -- the steps --


def esun_summary(reader, engine):
    """Dated lines for E.SUN's first-page summary box, whose labels are pictures."""
    from twbill.esun_layout import summary_finish, summary_plan

    plan = summary_plan(*reader.size(0))
    words = engine.read(0, list(plan["clip"]), plan["dpi"], ROLE_SUMMARY)
    return summary_finish(words, reader.words(0), plan["clip"])


def ctbc_layout(reader, engine):
    """The text and transaction rows of a CTBC statement, read from its financial cells."""
    from twbill.ctbc_layout import finish_plan, native_plan

    count = reader.page_count
    plan = native_plan(
        [[] if _skipped(reader, page) else reader.words(page) for page in range(count)],
        [list(reader.size(page)) for page in range(count)],
    )
    observations = []
    for request in plan["requests"]:
        words = []
        for crop in request.get("cells", [request]):
            page = request["page"] - 1
            words.extend(
                asdict(w) for w in _read(engine, page, crop["clip"], crop["dpi"], ROLE_CELL)
            )
        observations.append(words)
    result = finish_plan(plan, observations)
    rows = tuple(
        OCRTransactionRow(
            row["transaction_date"],
            row["posting_date"],
            row["merchant"],
            Decimal(row["amount"]),
            row["source_page"],
            row["confidence"],
            row["card_last4"],
        )
        for row in result["rows"]
    )
    return result["text"], rows


def hsbc_summary_card(reader, engine):
    """The card a zero-activity HSBC statement belongs to, when exactly one can be read."""
    page = 0
    events = []
    for request in summary_card_requests(reader.words(page), reader.size(page)[0]):
        words = _read(engine, page, request["clip"], request["dpi"], ROLE_CARD)
        verify = request["verification"]
        suffix = _read(engine, page, verify["clip"], verify["dpi"], ROLE_CARD)
        events.extend(card_event(words, suffix))
    return unique_verified_card(events)


def hsbc_rows(reader, engine):
    """Merchant names for the native transaction rows of an HSBC statement."""
    result = []
    retries = 0
    active_card = None
    for page in range(reader.page_count):
        if _skipped(reader, page):
            continue
        plan = page_plan(reader.words(page), reader.size(page)[0], page + 1)
        if not plan["rows"]:
            continue
        events = []
        for request in plan["card_requests"]:
            card_words = _read(engine, page, request["clip"], request["dpi"], ROLE_CARD)
            verification = request["verification"]
            suffix_words = _read(engine, page, verification["clip"], verification["dpi"], ROLE_CARD)
            events.extend(card_event(card_words, suffix_words))
        assigned = assign_cards(plan["rows"], events, active_card, plan["card_events"])
        active_card = assigned["active_card"]
        images = reader.merchant_images(page)
        page_words = None
        missing = 0
        for row in assigned["rows"]:
            selected = source_image_plan(plan, row, images)
            image_index = selected["index"] if selected else None
            words = engine.read_image(page, image_index) if image_index is not None else None
            if words is not None:
                # One intact image belongs to exactly one row: put its words on that row.
                words = [dict(w, y=row["y"]) for w in words]
            else:
                if page_words is None:
                    page_words = engine.read(page, list(plan["clip"]), plan["dpi"], ROLE_MERCHANT)
                words = page_words
            name = recognize_row(row, _words(words))
            original = image_index is not None and words is not page_words
            name["image_source"] = "original" if original else "rendered"
            name["confidence_available"] = engine.confidence_available(words)
            if needs_retry(name, retries):
                retries += 1
                retry = retry_plan(plan, row)
                retry_words = engine.read(
                    page, list(retry["clip"]), retry["dpi"], ROLE_MERCHANT_RETRY
                )
                name = choose_result(name, recognize_row(row, _words(retry_words)))
            engine.row_done(len(result), page, plan, row, image_index, name)
            missing += bool(name["missing"])
            result.append(
                OCRTransactionRow(
                    row["transaction_date"],
                    row["posting_date"],
                    name["merchant"],
                    Decimal(row["amount"]),
                    row["source_page"],
                    name["confidence"],
                    row["card_last4"],
                    row["card_unconfirmed"],
                )
            )
        engine.page_done(page, len(assigned["rows"]), missing)
    if not result:
        raise ValueError("hsbc_native_rows_not_found")
    return tuple(result)


# -- the flow --


def run_ocr(reader, engine, *, esun=False, ctbc=False, hsbc=False):
    """Run the OCR steps this document needs. Returns an :class:`OcrOutcome`."""
    count = reader.page_count
    pages = tuple(reader.text(page) for page in range(count))
    text = "\n".join(pages).strip()
    rows = ()
    statement_card = None
    steps = ocr_steps(text, esun=esun, ctbc=ctbc, hsbc=hsbc)
    if "esun_summary" in steps:
        engine.step("esun_summary")
        summary = esun_summary(reader, engine)
        if summary:
            pages = (pages[0] + "\n" + summary, *pages[1:])
            text = "\n".join(pages).strip()
    if "ctbc" in steps:
        engine.step("ctbc")
        text, rows = ctbc_layout(reader, engine)
        pages = (text, *("" for _ in range(count - 1)))
    if "hsbc" in steps:
        from twbill.banks.hsbc import HsbcParser

        engine.step("hsbc")
        native = PDFDocument(text, count, "", pages)
        if HsbcParser.summary_only(native):
            try:
                statement_card = hsbc_summary_card(reader, engine)
            except (RuntimeError, ValueError, TimeoutError):
                pass  # Optional identity OCR must not discard a valid credit balance.
        else:
            rows = hsbc_rows(reader, engine)
    getattr(engine, "finish", lambda: None)()
    return OcrOutcome(text, pages, rows, statement_card, tuple(engine.evidence))


# -- screenshots of whole pages ------------------------------------------------------------------------

# A page is shown once however many rows need it; gray at this resolution keeps one under ~400 KB.
PAGE_EVIDENCE_DPI = 100
MAX_PAGE_PNG_BYTES = 4_000_000


def page_evidence(reader, transactions, captured, needs_evidence):
    """Whole-page screenshots for rows that have no crop of their own.

    ``transactions`` are the parsed payload's rows, ``captured`` the transaction indexes that already have
    a screenshot, and ``needs_evidence(merchant)`` tells whether nobody recognises that merchant. A row is
    shown on its page when OCR read it (a CTBC cell has no row position of its own) or its merchant is
    unknown. Returns ``[{transaction_index, confidence, image_png}]``; the storage layer keeps each
    distinct page image once.
    """
    pages = {}
    found = []
    for index, transaction in enumerate(transactions):
        page = int(transaction.get("source_page") or 0)
        if index in captured or not 1 <= page <= reader.page_count:
            continue
        read_by_ocr = "local_ocr" in (transaction.get("description") or "")
        if not (read_by_ocr or needs_evidence(transaction.get("merchant", ""))):
            continue
        if page not in pages:
            width, height = reader.size(page - 1)
            w, h, data = reader.render(page - 1, [0, 0, width, height], PAGE_EVIDENCE_DPI)
            encoded = png(data[1::3], w, h, 1)  # the green channel carries most of the brightness
            if len(encoded) > MAX_PAGE_PNG_BYTES:
                raise ValueError("ocr_screenshot_too_large")
            pages[page] = base64.b64encode(encoded).decode("ascii")
        found.append(dict(transaction_index=index, confidence=100.0, image_png=pages[page]))
    return found


# -- adapters for the Android objects: JSON strings and byte arrays cross the language boundary ---------


def _bytes(value):
    """Bytes from the Base64 text Kotlin returns. (A Java byte[] would be converted one JNI call per
    byte, which took minutes for a single crop on a slow device; a string crosses in one piece.)"""
    return base64.b64decode(str(value))


def _sized(value):
    """``(width, height, payload)`` from bytes that start with two big-endian 32-bit integers."""
    data = _bytes(value)
    return int.from_bytes(data[:4], "big"), int.from_bytes(data[4:8], "big"), data[8:]


class JsonReader:
    """Wraps the Kotlin PDF reader."""

    def __init__(self, target):
        self._t = target
        self.page_count = int(target.pageCount())

    def text(self, page):
        return str(self._t.text(page))

    def words(self, page):
        return json.loads(str(self._t.wordsJson(page)))

    def size(self, page):
        width, height = json.loads(str(self._t.sizeJson(page)))
        return width, height

    def merchant_images(self, page):
        return json.loads(str(self._t.merchantImagesJson(page)))

    def render(self, page, clip, dpi):
        return _sized(self._t.render(page, json.dumps(clip), dpi))

    def image_pixels(self, page, index):
        return _sized(self._t.imagePixels(page, index))


class JsonPort:
    """Wraps the Kotlin model runner (onnxruntime-mobile)."""

    def __init__(self, target):
        self._t = target
        self._loaded = set()

    def run(self, name, image, shape, size):
        if name not in self._loaded:
            self._t.load(name, model_bytes(f"{name}.ort"))
            self._loaded.add(name)
        output = _bytes(self._t.run(name, image, json.dumps(shape), json.dumps(size)))
        return output, json.loads(str(self._t.outputShape()))


class JsonSink:
    def __init__(self, target):
        self._t = target

    def __call__(self, message, level="資訊"):
        self._t.note(message, level)


def run_ocr_json(reader, port, sink, enabled):
    """Entry point for Android: Kotlin objects in, one JSON document out."""
    from twbill.ocr_engine import Recognizer

    reader = JsonReader(reader)
    engine = Recognizer(reader, JsonPort(port), JsonSink(sink))
    outcome = run_ocr(reader, engine, esun=bool(enabled), ctbc=bool(enabled), hsbc=bool(enabled))
    rows = [dict(asdict(row), amount=str(row.amount)) for row in outcome.rows]
    return json.dumps(
        dict(
            pages=list(outcome.pages),
            rows=rows,
            statement_card=outcome.statement_card,
            evidence=list(outcome.evidence),
        ),
        ensure_ascii=False,
    )


__all__ = ["page_evidence", "run_ocr", "run_ocr_json", "OcrOutcome"]
