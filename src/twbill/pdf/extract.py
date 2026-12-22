"""Bounded PDF text extraction using PyMuPDF."""

import signal
import threading

from twbill.models import PDFDocument
from twbill.utils.hashing import sha256


def extract_pdf(
    data: bytes,
    password: str = "",
    max_pages: int = 30,
    timeout_seconds: int = 20,
    *,
    esun_ocr_enabled: bool = False,
    hsbc_ocr_enabled: bool = False,
    ctbc_ocr_enabled: bool = False,
) -> PDFDocument:
    from twbill.core import validate_pdf_resources

    validate_pdf_resources(size=len(data))
    try:
        import pymupdf as fitz
    except ImportError as exc:
        raise RuntimeError("PyMuPDF is required for PDF processing") from exc
    can_limit = threading.current_thread() is threading.main_thread() and hasattr(
        signal, "setitimer"
    )
    previous_handler = signal.signal(signal.SIGALRM, _pdf_timeout) if can_limit else None
    previous_timer = signal.setitimer(signal.ITIMER_REAL, timeout_seconds) if can_limit else None
    try:
        try:
            document = fitz.open(stream=data, filetype="pdf")
        except TimeoutError:
            raise
        except Exception as exc:
            raise ValueError("invalid_pdf") from exc
        try:
            if (
                document.needs_pass
                and not document.authenticate("")
                and not document.authenticate(password)
            ):
                raise PermissionError("pdf_password_invalid")
            validate_pdf_resources(pages=document.page_count)
            if document.page_count > max_pages:
                raise ValueError("pdf_page_limit_exceeded")
            pages = tuple(page.get_text("text") for page in document)
            text = "\n".join(pages).strip()
            validate_pdf_resources(characters=len(text))
            if not text:
                raise LookupError("unsupported_scan")
            from twbill.ocr_flow import run_ocr
            from twbill.pdf.pymupdf_ocr import PymupdfReader, make_recognizer

            reader = PymupdfReader(document)
            outcome = run_ocr(
                reader,
                make_recognizer(reader),
                esun=esun_ocr_enabled,
                ctbc=ctbc_ocr_enabled,
                hsbc=hsbc_ocr_enabled,
            )
            text, pages = outcome.text, outcome.pages
            ocr_rows, statement_card = outcome.rows, outcome.statement_card
            evidence = outcome.evidence
            return PDFDocument(
                text=text,
                pages=document.page_count,
                sha256=sha256(data),
                page_text=pages,
                ocr_rows=ocr_rows,
                ocr_statement_card=statement_card,
                ocr_evidence=evidence,
            )
        finally:
            document.close()
    finally:
        if can_limit and previous_handler is not None:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)
            if previous_timer and previous_timer[0] > 0:
                signal.setitimer(signal.ITIMER_REAL, previous_timer[0], previous_timer[1])


def _pdf_timeout(_signum: int, _frame: object) -> None:
    raise TimeoutError("pdf_processing_timeout")
