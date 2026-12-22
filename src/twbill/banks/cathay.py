"""Cathay United Bank's verified native-text credit card statement layout."""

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


class CathayParser(StatementParser):
    bank_id = "cathay"
    version = "4"
    mail_filter_terms = ("國泰世華", "国泰世华", "Cathay United", "CathayBK")

    def detect(self, document: PDFDocument) -> bool:
        return (
            "www.cathaybk.com.tw" in document.text
            and "信用卡帳單" in document.text
            and "您本月消費明細如下：" in document.text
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
        cells = LedgerCells(
            unique(r"上期帳單總額\s*\n" + A + r"\s*\n([\s\S]*?)正卡本期消費\s*\n", text), pages
        )
        lines = cells.lines
        transactions = []
        card_total = Decimal(0)
        subtotals_ok = True
        payment_total = Decimal(0)
        payment_count = 0
        payment_subtotal_seen = False
        purchases_started = False
        i = 0
        while i < len(lines):
            line = lines[i]
            if line == "繳款小計":
                if payment_subtotal_seen or purchases_started or not payment_count:
                    raise ValueError("ledger_subtotal_ambiguous")
                if i + 1 >= len(lines) or not re.fullmatch(A, lines[i + 1]):
                    raise ValueError("ledger_subtotal_missing")
                subtotals_ok &= amount(lines[i + 1]) == payment_total
                payment_subtotal_seen = True
                i += 2
                continue
            if not re.fullmatch(S, line) or i + 3 >= len(lines):
                raise ValueError("unsupported_ledger_row")
            posting, merchant = lines[i + 1 : i + 3]
            if not re.fullmatch(S, posting) or not re.fullmatch(A, lines[i + 3]):
                raise ValueError("transaction_amount_or_date_missing")
            value = amount(lines[i + 3])
            j = i + 4
            card = None
            if merchant != "本行自動扣繳":
                if payment_count and not payment_subtotal_seen:
                    raise ValueError("ledger_subtotal_missing")
                purchases_started = True
                if j >= len(lines) or not re.fullmatch(r"\d{4}", lines[j]):
                    raise ValueError("transaction_card_missing")
                card = lines[j]
                j += 1
                if lines[j : j + 2] != ["TW", "TWD"]:
                    raise ValueError("unsupported_foreign_currency_row")
                j += 2
                card_total += value
            else:
                if purchases_started or payment_subtotal_seen:
                    raise ValueError("unsupported_ledger_row")
                payment_count += 1
                payment_total += value
            tx_date, posting_date = short_date(line, closing), short_date(posting, closing)
            if tx_date > posting_date:
                raise ValueError("transaction_dates_invalid")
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
            i = j
        if not transactions:
            raise ValueError("transactions_not_found")
        if payment_count and not payment_subtotal_seen:
            raise ValueError("ledger_subtotal_missing")
        printed = amount(unique(rf"^正卡本期消費\s*\n({A})\s*\n本期應繳總額\s*\n({A})", text)[1])
        return transactions, subtotals_ok and printed == card_total

    def summary(self, text: str) -> tuple:
        dates = unique(rf"^({D})\s*\n({D})\s*\n({A})\s*\n({A})\s*$", text)
        closing, due = full_date(dates[1]), full_date(dates[2])
        total, minimum = amount(dates[3]), amount(dates[4])
        summary = unique(
            rf"您本月消費明細如下：\s+新臺幣TWD\s+"
            rf"({A})\s+({A})\s+({A})\s+({A})\s+({A})\s+({A})\s+({A})\s+新臺幣",
            text,
        )
        prior, paid, added, adjustment, interest, fees, balance = map(amount, summary.groups())
        ledger_prior = amount(unique(rf"^上期帳單總額\s*\n({A})", text)[1])
        printed = amount(unique(rf"^本期應繳總額\s*\n({A})", text)[1])
        ok = (
            prior - paid + added + adjustment + interest + fees == balance == total
            and printed == total
            and ledger_prior == prior
        )
        return closing, due, total, minimum, prior, ok
