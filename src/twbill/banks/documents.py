"""Shared exclusion of standalone payment slips before statement parsing."""

import re
from dataclasses import asdict, dataclass

from twbill.banks.hsbc import HsbcParser
from twbill.banks.registry import default_registry
from twbill.banks.statement_pages import is_payment_slip
from twbill.models import PDFDocument


@dataclass(frozen=True)
class DocumentAssessment:
    kind: str
    bank_id: str | None = None
    reason: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def is_payment_slip_attachment(filename: str) -> bool:
    """Known standalone bank attachments which twbill does not need to open."""
    return bool(re.fullmatch(r"TSB_PaymentSlip_\d{6}\.pdf", filename, re.I))


def assess_document(document: PDFDocument, filename: str = "") -> DocumentAssessment:
    """Exclude known slip attachments or explicit slip content, never by page count."""
    if is_payment_slip_attachment(filename):
        return DocumentAssessment("payment_slip", "taishin", "supplementary_document")
    pages = document.page_text or (document.text,)
    if any(page.strip() for page in pages) and all(
        not page.strip() or is_payment_slip(page) for page in pages
    ):
        return DocumentAssessment("payment_slip", reason="supplementary_document")
    if HsbcParser.summary_only(document):
        return DocumentAssessment("statement_summary_only", "hsbc", "hsbc_summary_only")
    text = document.text
    compact = re.sub(r"\s+", "", text)
    # Statements often contain payment instructions and terms on their final pages.
    try:
        recognized = default_registry().find(document).bank_id != "generic"
    except LookupError:
        recognized = False
    statement_evidence = (
        recognized
        or bool(re.search(r"hsbc[^\n]{0,160}credit\s+card[^\n]{0,50}statement", text, re.I))
        or any(label in compact for label in ("消費日入帳起息日", "簽帳日期", "交易說明"))
    )
    if statement_evidence:
        return DocumentAssessment("statement")
    if (
        any(bank in compact.lower() for bank in ("台新", "臺新", "taishin"))
        and "信用卡" in compact
        and any(label in compact for label in ("繳款單", "繳款通知單"))
        and any(label in compact for label in ("繳款帳號", "繳款金額", "應繳金額"))
    ):
        return DocumentAssessment("payment_slip", "taishin", "supplementary_document")
    return DocumentAssessment("unknown")
