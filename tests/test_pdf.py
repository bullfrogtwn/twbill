import pytest

pytest.importorskip("fitz")

from twbill.pdf.extract import extract_pdf


def test_plain_pdf_extracts_text(demo_pdf: bytes) -> None:
    document = extract_pdf(demo_pdf)
    assert "DEMO BANK STATEMENT" in document.text
    assert document.pages == 1
    assert len(document.sha256) == 64


def test_encrypted_pdf_requires_password(encrypted_pdf: bytes) -> None:
    with pytest.raises(PermissionError, match="pdf_password_invalid"):
        extract_pdf(encrypted_pdf)
    assert "DEMO BANK" in extract_pdf(encrypted_pdf, "secret").text


def test_pdf_page_limit(demo_pdf: bytes) -> None:
    with pytest.raises(ValueError, match="page_limit"):
        extract_pdf(demo_pdf, max_pages=0)


def test_corrupt_pdf() -> None:
    with pytest.raises(ValueError, match="invalid_pdf"):
        extract_pdf(b"not a pdf")


def test_blank_pdf_is_unsupported_scan() -> None:
    import fitz

    doc = fitz.open()
    doc.new_page()
    with pytest.raises(LookupError, match="unsupported_scan"):
        extract_pdf(doc.tobytes())
