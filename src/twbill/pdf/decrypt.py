"""PDF decryption entry point."""

from twbill.models import PDFDocument
from twbill.pdf.extract import extract_pdf


def decrypt_and_extract(
    data: bytes,
    password: str = "",
    max_pages: int = 30,
    timeout_seconds: int = 20,
    *,
    esun_ocr_enabled: bool = False,
    hsbc_ocr_enabled: bool = False,
    ctbc_ocr_enabled: bool = False,
) -> PDFDocument:
    return extract_pdf(
        data,
        password,
        max_pages,
        timeout_seconds,
        esun_ocr_enabled=esun_ocr_enabled,
        hsbc_ocr_enabled=hsbc_ocr_enabled,
        ctbc_ocr_enabled=ctbc_ocr_enabled,
    )
