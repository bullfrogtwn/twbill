"""Verified CTBC credit card layout with native ledger and prior-balance reconciliation."""

import re
from datetime import date
from decimal import Decimal

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields, reconciliation_outcome
from twbill.banks.statement_pages import statement_document
from twbill.ctbc_layout import statement_date
from twbill.models import PDFDocument, Statement, Transaction
from twbill.redaction import redact


class CtbcParser(StatementParser):
    bank_id = "ctbc"
    version = "1"
    mail_filter_terms = ("中國信託", "中信", "CTBC", "CTCBank")

    def detect(self, document: PDFDocument) -> bool:
        return all(term in document.text for term in ("中國信託", "信用卡", "本期應繳總金額"))

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        if "CTBC_LOCAL_OCR_LAYOUT_V1" not in document.text:
            raise ValueError("ctbc_layout_unsupported")
        closing = date.fromisoformat(self._field(document, "帳單結帳日"))
        due_text = self._field(document, "繳款截止日")
        due = None if due_text == "無需繳款" else date.fromisoformat(due_text)
        amounts = {
            label: Decimal(self._field(document, label))
            for label in (
                "上期帳單金額",
                "本期帳款",
                "循環利息",
                "已繳款金額",
                "調整退款",
                "本期應繳總金額",
                "最低應繳總金額",
            )
        }
        if not all(amount.is_finite() for amount in amounts.values()):
            raise ValueError("ctbc_amount_invalid")
        total = amounts["本期應繳總金額"]
        minimum = amounts["最低應繳總金額"]
        if minimum < 0 or minimum > max(total, Decimal(0)):
            raise ValueError("ctbc_minimum_due_invalid")
        if due is None and total > 0 or due is not None and not 0 <= (due - closing).days <= 60:
            raise ValueError("ctbc_payment_due_date_invalid")
        transactions = []
        for row in document.ocr_rows:
            tx_date = statement_date(row.transaction_date)
            posting = statement_date(row.posting_date)
            if tx_date > closing or posting > closing:
                raise ValueError("ctbc_transaction_after_closing")
            if not row.amount.is_finite() or not 1 <= row.source_page <= document.pages:
                raise ValueError("ctbc_transaction_invalid")
            merchant = redact(row.merchant)
            installment = re.search(r"(?:分)?(\d+)期.*?第(\d+)期", merchant)
            transactions.append(
                Transaction(
                    transaction_date=tx_date,
                    posting_date=posting,
                    merchant=merchant,
                    amount=row.amount,
                    currency="TWD",
                    card_last4=row.card_last4,
                    installment_info=f"{installment[1]}期第{installment[2]}期"
                    if installment
                    else None,
                    description=f"merchant_source=local_ocr;confidence={row.confidence:.2f}",
                    source_page=row.source_page,
                )
            )
        if not transactions:
            raise ValueError("transactions_not_found")
        prior = amounts["上期帳單金額"]
        summary_total = (
            prior
            + amounts["本期帳款"]
            + amounts["循環利息"]
            - amounts["已繳款金額"]
            - amounts["調整退款"]
        )
        ledger_total = prior + sum((tx.amount for tx in transactions), Decimal(0))
        passed = summary_total == total == ledger_total
        cards = {tx.card_last4 for tx in transactions if tx.card_last4}
        return complete_fields(
            Statement(
                bank_id=self.bank_id,
                statement_date=closing,
                billing_period_start=None,
                billing_period_end=closing,
                payment_due_date=due,
                total_due=total,
                minimum_due=minimum,
                currency="TWD",
                card_last4=next(iter(cards)) if len(cards) == 1 else None,
                transactions=tuple(transactions),
                parser_version=self.version,
                **reconciliation_outcome(passed),
            ),
            document,
        )

    @staticmethod
    def _field(document: PDFDocument, label: str) -> str:
        values = re.findall(rf"^{re.escape(label)}：([^\n]+)$", document.text, re.M)
        if len(values) != 1:
            raise ValueError("ctbc_summary_field_missing_or_ambiguous")
        return values[0].strip()
