"""Exclude content-confirmed payment slips without changing original page numbers."""

import re
from dataclasses import replace

from twbill.models import PDFDocument


def is_payment_slip(text: str) -> bool:
    compact = re.sub(r"\s+", "", text).casefold()
    if re.search(
        r"creditcard(?:e-)?statement|hsbc.{0,80}creditcard|信用卡(?:電子)?(?:對)?帳單", compact
    ):
        return False
    # A statement may contain a payment form on the same page as its ledger.
    if any(
        label in compact
        for label in (
            "消費日",
            "簽帳日期",
            "交易說明",
            "消費明細",
            "上期帳單總額",
            "上期應繳金額",
            "前期餘額",
            "正卡本期消費",
            "您的本期金額總計",
            "transactiondate",
            "postingdate",
        )
    ):
        return False
    explicit = any(
        title in compact for title in ("繳款單", "繳款通知單", "繳款聯", "paymentslip")
    ) and any(label in compact for label in ("繳款帳號", "繳款金額", "應繳金額", "應繳總額"))
    # First and Cathay's verified standalone slips have these two checkbox labels.
    checkboxes = bool(re.search(r"□(?:新臺幣)?應繳總額", compact)) and bool(
        re.search(r"□(?:新臺幣)?最低應繳", compact)
    )
    return explicit or checkboxes


def statement_document(document: PDFDocument) -> PDFDocument:
    """Blank standalone slips and their OCR rows, retaining source-page identities."""
    pages = document.page_text or (document.text,)
    excluded = {i for i, page in enumerate(pages, 1) if is_payment_slip(page)}
    if not excluded:
        return document
    kept = tuple("" if i in excluded else page for i, page in enumerate(pages, 1))
    return replace(
        document,
        text="\n".join(kept),
        page_text=kept,
        ocr_rows=tuple(row for row in document.ocr_rows if row.source_page not in excluded),
    )
