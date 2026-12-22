"""Typed domain models for statements and processing results."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class OCRTransactionRow:
    transaction_date: str
    posting_date: str
    merchant: str
    amount: Decimal
    source_page: int
    confidence: float
    card_last4: str | None = None
    card_unconfirmed: bool = False


@dataclass(frozen=True)
class PDFDocument:
    text: str
    pages: int
    sha256: str
    page_text: tuple[str, ...] = ()
    ocr_rows: tuple[OCRTransactionRow, ...] = ()
    ocr_statement_card: str | None = None
    # One screenshot per OCR row: dicts of transaction_index, confidence and image_png.
    ocr_evidence: tuple[dict, ...] = ()


@dataclass(frozen=True)
class Transaction:
    transaction_date: date | None
    posting_date: date | None
    merchant: str
    amount: Decimal
    currency: str = "TWD"
    installment_info: str | None = None
    card_last4: str | None = None
    description: str | None = None
    source_page: int | None = None


@dataclass(frozen=True)
class Statement:
    bank_id: str
    statement_date: date | None
    billing_period_start: date | None
    billing_period_end: date | None
    payment_due_date: date | None
    total_due: Decimal
    minimum_due: Decimal | None
    currency: str
    card_last4: str | None
    transactions: tuple[Transaction, ...] = field(default_factory=tuple)
    parse_status: str = "parsed"
    parser_version: str = "1"
    reconciliation_status: str = "not_checked"
    points_earned: int | None = None
    points_balance: int | None = None
    points_expired: int | None = None
    cashback_previous_balance: int | None = None
    cashback_earned: int | None = None
    cashback_used: int | None = None
    cashback_balance: int | None = None
    cashback_expiring_points: int | None = None
    account_balance: Decimal | None = None


@dataclass(frozen=True)
class EmailMessage:
    uid: int
    uidvalidity: int
    message_id: str | None
    sender: str
    recipients: tuple[str, ...]
    subject: str
    received_at: str | None
    raw: bytes
    authentication_passed: bool | None = None
    processing_error: str | None = None
    gmail_message_id: str | None = None


@dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str
    data: bytes
