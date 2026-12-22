"""Generic parser that recognizes common statement totals without guessing transactions."""

import re
from decimal import Decimal, InvalidOperation

from twbill.banks.base import StatementParser
from twbill.models import PDFDocument, Statement


class GenericParser(StatementParser):
    bank_id = "generic"

    def detect(self, document: PDFDocument) -> bool:
        return bool(re.search(r"(?i)(statement|帳單|應繳)", document.text))

    def parse(self, document: PDFDocument) -> Statement:
        match = re.search(
            r"(?im)(?:total due|本期應繳)\s*[:：]?\s*([\d,]+(?:\.\d{1,2})?)", document.text
        )
        if not match:
            raise ValueError("total_due_not_found")
        try:
            total = Decimal(match.group(1).replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError("invalid_total_due") from exc
        return Statement(
            bank_id=self.bank_id,
            statement_date=None,
            billing_period_start=None,
            billing_period_end=None,
            payment_due_date=None,
            total_due=total,
            minimum_due=None,
            currency="TWD",
            card_last4=None,
            parser_version=self.version,
        )
