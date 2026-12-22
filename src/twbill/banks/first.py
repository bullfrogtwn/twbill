"""First Bank's verified native-text credit card statement layout."""

import re
from datetime import date
from decimal import Decimal

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields, reconciliation_outcome
from twbill.banks.ledger_layout import native_ledger_page
from twbill.banks.native_text import (
    LedgerCells,
    amount,
    full_date,
    installment_info,
    short_date,
    unique,
)
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import AMOUNT_CELL, FULL_DATE
from twbill.models import PDFDocument, Statement, Transaction
from twbill.redaction import redact

A = AMOUNT_CELL
D = FULL_DATE
S = r"\d{2}/\d{2}"


class FirstParser(StatementParser):
    bank_id = "first"
    version = "4"
    mail_filter_terms = ("第一銀行", "第一商業銀行", "FirstBank", "First Bank")

    def detect(self, document: PDFDocument) -> bool:
        return (
            "www.firstbank.com.tw" in document.text
            and "信用卡消費明細" in document.text
            and "您的本期金額總計" in document.text
        )

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        pages = tuple(
            native_ledger_page(page, self.bank_id)
            for page in (document.page_text or (document.text,))
        )
        text = "\n".join(pages)
        closing, due, total, minimum, prior, summary_ok = self.summary(text)
        if not 0 <= (due - closing).days <= 60 or not 0 <= minimum <= max(total, 0):
            raise ValueError("statement_summary_invalid")
        transactions, subtotals_ok = self._transactions(text, pages, closing)
        passed = (
            summary_ok
            and subtotals_ok
            and prior + sum((tx.amount for tx in transactions), Decimal(0)) == total
        )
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
    def _transactions(
        text: str, pages: tuple[str, ...], closing: date
    ) -> tuple[list[Transaction], bool]:
        cells = LedgerCells(unique(r"折算日\s*\n([\s\S]*?)您的本期金額總計\s*\n", text), pages)
        lines = cells.lines
        transactions = []
        card = None
        subtotal_seen = False
        card_total = Decimal(0)
        subtotals_ok = True
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.startswith("本期將於 "):
                i += 1
                continue
            if line.startswith("卡號 "):
                if card is not None and not subtotal_seen:
                    raise ValueError("ledger_subtotal_missing")
                card = unique(r"^卡號 \d{4} \*{4} \*{4} (\d{4})[^\n]+$", line)[1]
                subtotal_seen = False
                card_total = Decimal(0)
                i += 1
                continue
            if line == "小計":
                if card is None or subtotal_seen:
                    raise ValueError("ledger_subtotal_ambiguous")
                if i + 1 >= len(lines) or not re.fullmatch(A, lines[i + 1]):
                    raise ValueError("ledger_subtotal_missing")
                subtotals_ok &= amount(lines[i + 1]) == card_total
                subtotal_seen = True
                i += 2
                continue
            payment = re.fullmatch(rf"({S}) (感謝您本行自動扣繳已收到)", line)
            if payment:
                if i + 1 >= len(lines) or not re.fullmatch(A, lines[i + 1]):
                    raise ValueError("payment_amount_missing")
                transactions.append(
                    Transaction(
                        None,
                        short_date(payment[1], closing),
                        payment[2],
                        amount(lines[i + 1]),
                        source_page=cells.source_page(i),
                    )
                )
                i += 2
                continue
            if not re.fullmatch(S, line) or i + 3 >= len(lines):
                raise ValueError("unsupported_ledger_row")
            if subtotal_seen:
                raise ValueError("transaction_after_card_subtotal")
            posted = re.fullmatch(rf"({S}) (.+)", lines[i + 1])
            if not posted:
                raise ValueError("transaction_posting_date_missing")
            posting, merchant = posted.groups()
            if not re.fullmatch(A, lines[i + 2]):
                raise ValueError("transaction_amount_or_date_missing")
            if not re.fullmatch(r"\d{4}", lines[i + 3]):
                raise ValueError("transaction_card_missing")
            if lines[i + 3] != card:
                raise ValueError("transaction_card_mismatch")
            tx_date, posting_date = short_date(line, closing), short_date(posting, closing)
            if tx_date > posting_date:
                raise ValueError("transaction_dates_invalid")
            value = amount(lines[i + 2])
            card_total += value
            transactions.append(
                Transaction(
                    tx_date,
                    posting_date,
                    redact(merchant),
                    value,
                    card_last4=card,
                    source_page=cells.source_page(i),
                    installment_info=installment_info(merchant),
                )
            )
            i += 4
        if not transactions:
            raise ValueError("transactions_not_found")
        if card is None or not subtotal_seen:
            raise ValueError("ledger_subtotal_missing")
        return transactions, subtotals_ok

    def summary(self, text: str) -> tuple:
        summary = unique(
            rf"幣別\s+上期應繳金額\s+－已繳金額\s+＋本期新增金額\s+＋回饋及調整\s+"
            rf"＝本期應繳金額\s+帳單結帳日期\s+新臺幣\s+({A})\s+({A})\s+({A})\s+"
            rf"({A})\s+({A})\s+({D})",
            text,
        )
        prior, paid, added, adjustment, total = map(amount, summary.groups()[:5])
        closing = full_date(summary[6])
        dates = unique(rf"^({D})\s*\n({D})\s*\n{A}\s*\n{A}/{A}\s*\n新臺幣", text)
        if full_date(dates[1]) != closing:
            raise ValueError("statement_dates_disagree")
        minimum = amount(unique(rf"^最低應繳金額\s*\n({A})\s*$", text)[1])
        printed = amount(unique(rf"^您的本期金額總計\s*\n({A})", text)[1])
        return (
            closing,
            full_date(dates[2]),
            total,
            minimum,
            prior,
            (prior - paid + added + adjustment == total and printed == total),
        )
