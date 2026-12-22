"""Parser for synthetic DemoBank fixture statements."""

import re
from datetime import date
from decimal import Decimal

from twbill.banks.base import StatementParser
from twbill.models import PDFDocument, Statement, Transaction


class DemoBankParser(StatementParser):
    bank_id = "demo"

    def detect(self, document: PDFDocument) -> bool:
        return "DEMO BANK STATEMENT" in document.text.upper()

    def parse(self, document: PDFDocument) -> Statement:
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        total_match = re.search(r"(?im)^TOTAL\s*:\s*([+-]?[\d,]+(?:\.\d{1,2})?)", document.text)
        due_match = re.search(r"(?im)^DUE DATE\s*:\s*(\d{4}-\d{2}-\d{2})", document.text)
        statement_match = re.search(
            r"(?im)^STATEMENT DATE\s*:\s*(\d{4}-\d{2}-\d{2})", document.text
        )
        if not total_match:
            raise ValueError("total_due_not_found")
        transactions: list[Transaction] = []
        for line in document.text.splitlines():
            match = re.match(
                r"^TX\|([^|]+)\|([^|]+)\|([+-]?[\d,]+(?:\.\d{1,2})?)\|([A-Z]{3})$", line.strip()
            )
            if match:
                transactions.append(
                    Transaction(
                        transaction_date=date.fromisoformat(match.group(1)),
                        posting_date=None,
                        merchant=match.group(2)[:300],
                        amount=Decimal(match.group(3).replace(",", "")),
                        currency=match.group(4),
                        source_page=1,
                    )
                )
        statement_date = date.fromisoformat(statement_match.group(1)) if statement_match else None
        due_date = date.fromisoformat(due_match.group(1)) if due_match else None
        return Statement(
            bank_id=self.bank_id,
            statement_date=statement_date,
            billing_period_start=None,
            billing_period_end=None,
            payment_due_date=due_date,
            total_due=Decimal(total_match.group(1).replace(",", "")),
            minimum_due=None,
            currency="TWD",
            card_last4=None,
            transactions=tuple(transactions),
            parser_version=self.version,
            reconciliation_status="not_checked",
        )
