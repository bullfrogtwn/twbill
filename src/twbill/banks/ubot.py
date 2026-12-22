"""Parser for text-based Union Bank of Taiwan (UBOT) card statements."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import SHORT_DATE, ledger_cells, numeric_cells, page_lines
from twbill.models import PDFDocument, Statement, Transaction

_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})$")
_DATE_WITH_TEXT = re.compile(r"^(\d{1,2})/(\d{1,2})(?:\s+(.+))?$")
_ROC_DATE = re.compile(r"(?<!\d)(\d{2,4})/(\d{1,2})/(\d{1,2})(?!\d)")
_AMOUNT = re.compile(r"^[+-]?[\d,]+(?:\.\d{1,2})?$")


class UbotParser(StatementParser):
    """Parse UBOT text statements and reconcile the current total with prior balance."""

    bank_id = "ubot"
    version = "2"
    mail_filter_terms = ("聯邦", "Union Bank", "UBOT")

    def detect(self, document: PDFDocument) -> bool:
        return "聯邦銀行" in document.text and "信用卡消費帳單" in document.text

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")

        pages = document.page_text or (document.text,)
        all_text = "\n".join(pages)
        summary_page = pages[0]
        summary_lines = []
        for line in summary_page.splitlines():
            line = line.strip()
            if not line:
                continue
            title = re.fullmatch(r"(.*信用卡消費帳單[:：]?)\s+(.+)", line)
            if title and len(numeric_cells(title[2])) >= 2:
                summary_lines.append(title[1])
                summary_lines.extend(numeric_cells(title[2]))
            else:
                summary_lines.extend(numeric_cells(line))
        summary_start = next(
            (index for index, line in enumerate(summary_lines) if "信用卡消費帳單" in line),
            None,
        )
        if summary_start is None or summary_start + 2 >= len(summary_lines):
            raise ValueError("statement_totals_not_found")
        try:
            total_due = Decimal(summary_lines[summary_start + 1].replace(",", ""))
            minimum_due = Decimal(summary_lines[summary_start + 2].replace(",", ""))
        except InvalidOperation as exc:
            raise ValueError("invalid_statement_totals") from exc

        due_date = self._due_date("\n".join(summary_lines[summary_start + 3 :]), 0)
        year = due_date.year if due_date else self._statement_year(all_text)
        reference_month = due_date.month if due_date else 12
        transactions, page_numbers = self._transactions(pages, year, reference_month)
        if not transactions:
            raise ValueError("transactions_not_found")

        prior_balance, prior_payment = self._prior_balance_and_payment(pages)
        reconciled_total = (
            prior_balance
            + prior_payment
            + sum((item.amount for item in transactions), start=Decimal(0))
        )
        reconciliation = "passed" if reconciled_total == total_due else "failed"
        cards = {tx.card_last4 for tx in transactions if tx.card_last4}
        return complete_fields(
            Statement(
                bank_id=self.bank_id,
                statement_date=None,
                billing_period_start=None,
                billing_period_end=None,
                payment_due_date=due_date,
                total_due=total_due,
                minimum_due=minimum_due,
                currency="TWD",
                card_last4=next(iter(cards)) if len(cards) == 1 else None,
                transactions=tuple(
                    Transaction(
                        transaction_date=transaction.transaction_date,
                        posting_date=transaction.posting_date,
                        merchant=transaction.merchant,
                        amount=transaction.amount,
                        currency=transaction.currency,
                        installment_info=transaction.installment_info,
                        card_last4=transaction.card_last4,
                        source_page=page_number,
                    )
                    for transaction, page_number in zip(transactions, page_numbers, strict=True)
                ),
                parser_version=self.version,
                reconciliation_status=reconciliation,
            ),
            document,
        )

    @staticmethod
    def _due_date(page: str, start: int) -> date | None:
        match = _ROC_DATE.search(page, start)
        if not match:
            return None
        year, month, day = (int(part) for part in match.groups())
        return date(year + 1911 if year < 1911 else year, month, day)

    @staticmethod
    def _statement_year(text: str) -> int:
        match = _ROC_DATE.search(text)
        if match:
            year = int(match.group(1))
            return year + 1911 if year < 1911 else year
        match = re.search(r"\b(20\d{2})\b", text)
        if match:
            return int(match.group(1))
        raise ValueError("statement_year_not_found")

    @classmethod
    def _prior_balance_and_payment(cls, pages: tuple[str, ...]) -> tuple[Decimal, Decimal]:
        lines = [line.strip() for page in pages for line in page.splitlines() if line.strip()]
        balance = cls._amount_after_label(lines, "上期金額")
        payment = cls._amount_after_label(lines, "上期付款金額")
        return balance or Decimal(0), payment or Decimal(0)

    @staticmethod
    def _amount_after_label(lines: list[str], label: str) -> Decimal | None:
        for index, line in enumerate(lines):
            if label in line:
                inline = re.search(r"(?:^|\s)([+-]?[\d,]+(?:\.\d{1,2})?)$", line)
                if inline:
                    return Decimal(inline[1].replace(",", ""))
                for candidate in lines[index + 1 : index + 4]:
                    if _AMOUNT.fullmatch(candidate):
                        return Decimal(candidate.replace(",", ""))
        return None

    @classmethod
    def _transactions(
        cls, pages: tuple[str, ...], year: int, reference_month: int
    ) -> tuple[list[Transaction], list[int]]:
        transactions: list[Transaction] = []
        page_numbers: list[int] = []
        active_card = None
        for page_number, page in enumerate(pages, 1):
            lines = [
                cell
                for line in page_lines(page, page_number, len(pages))
                for cell in ledger_cells(line.strip(), SHORT_DATE, country=True)
            ]
            start = next((i for i, line in enumerate(lines) if "消費明細" in line), None)
            if start is None:
                continue
            index = start + 1
            while index < len(lines):
                card = re.search(r"(?:正|附)卡\s*(\d{4})(?!\d)", lines[index])
                if card:
                    active_card = card[1]
                    index += 1
                    continue
                if lines[index].startswith("總計"):
                    break
                posting_match = _DATE.fullmatch(lines[index])
                transaction_match = (
                    _DATE_WITH_TEXT.fullmatch(lines[index + 1]) if index + 1 < len(lines) else None
                )
                if posting_match and not transaction_match:
                    raise ValueError("transaction_row_incomplete")
                if not posting_match:
                    index += 1
                    continue

                merchant_parts = [transaction_match.group(3)] if transaction_match.group(3) else []
                cursor = index + 2
                amount: Decimal | None = None
                while cursor < len(lines):
                    if lines[cursor].startswith("總計") or _DATE.fullmatch(lines[cursor]):
                        break
                    if lines[cursor].upper() in {"TW", "TWD", "NTD"}:
                        cursor += 1
                        continue
                    if _AMOUNT.fullmatch(lines[cursor]):
                        amount = Decimal(lines[cursor].replace(",", ""))
                        cursor += 1
                        break
                    merchant_parts.append(lines[cursor])
                    cursor += 1

                merchant = " ".join(part for part in merchant_parts if part).strip()
                if not merchant or amount is None:
                    raise ValueError("transaction_row_incomplete")
                posting_month, posting_day = (int(part) for part in posting_match.groups())
                transaction_month, transaction_day = (
                    int(part) for part in transaction_match.groups()[:2]
                )
                posting_year = year - 1 if posting_month > reference_month else year
                transaction_year = year - 1 if transaction_month > reference_month else year
                installment_match = re.search(r"分\s*(\d+)期之第\s*(\d+)期", merchant)
                merchant = re.sub(r"(?<!\d)\d{6,}(?!\d)", "[REDACTED]", merchant)[:300]
                transactions.append(
                    Transaction(
                        transaction_date=date(transaction_year, transaction_month, transaction_day),
                        posting_date=date(posting_year, posting_month, posting_day),
                        merchant=merchant,
                        amount=amount,
                        currency="TWD",
                        installment_info=(
                            f"{installment_match.group(1)}期第{installment_match.group(2)}期"
                            if installment_match
                            else None
                        ),
                        source_page=page_number,
                        card_last4=active_card,
                    )
                )
                page_numbers.append(page_number)
                index = cursor
        return transactions, page_numbers
