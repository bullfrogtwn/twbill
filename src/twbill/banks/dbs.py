"""Verified DBS native-text ledger; summary headings are embedded artwork."""

import re
from datetime import date
from decimal import Decimal

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields, reconciliation_outcome
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import AMOUNT_CELL, FULL_DATE, ledger_cells
from twbill.models import PDFDocument, Statement, Transaction
from twbill.redaction import redact

_DATE = re.compile(FULL_DATE)
_AMOUNT = re.compile(AMOUNT_CELL)
_SUMMARY = re.compile(
    rf"^({FULL_DATE})\s+(無需繳款|{FULL_DATE})\s+"
    rf"{AMOUNT_CELL}\s+{AMOUNT_CELL}/{AMOUNT_CELL}\s+"
    rf"({FULL_DATE})\s*-\s*({FULL_DATE})\s+"
    rf"\d+(?:\.\d+)?%[^\n]{{0,40}}\n\s*"
    rf"({AMOUNT_CELL})\s+({AMOUNT_CELL})\s+({AMOUNT_CELL})\s+"
    rf"({AMOUNT_CELL})([\[（(<【〈＜［﹝]?溢繳(?:款|金額|餘額)?[\]）)>】〉＞］﹞]?)?\s+({AMOUNT_CELL})(?=\s|$)",
    re.M,
)
_END = re.compile(r"^(?:說明|注意事項|備註|提醒|註|貼心提醒|重要提醒)[:：]|^※")
_HEADER = re.compile(r"消費日\s*入帳起息日\s*消費明細[^\n]{0,30}\s+.{0,120}?新台幣金額", re.S)
_CARD = re.compile(
    rf".*(?:正|附)卡[^\n]*?卡號[^\n]*?(\d{{4}})(?!\d)[^\d\n]*小計[^\d\n]*?"
    rf"(?:({AMOUNT_CELL}))?"
)


def _date(value: str) -> date:
    year, month, day = map(int, value.split("/"))
    return date(year + 1911 if year < 1911 else year, month, day)


def _amount(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


class DbsParser(StatementParser):
    """Fail closed when the verified summary or dated ledger is incomplete."""

    bank_id = "dbs"
    version = "1"
    mail_filter_terms = ("星展", "DBS")

    def detect(self, document: PDFDocument) -> bool:
        return (
            bool(
                re.search(
                    r"https?://(?:[\w-]+\.)?dbs\.(?:com(?:\.tw)?|tw)(?=[/\s?#]|$)",
                    document.text,
                    re.I,
                )
            )
            and "信用卡" in document.text
            and "消費明細" in document.text
            and "新台幣金額" in document.text
        )

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        pages = document.page_text or (document.text,)
        matches = list(_SUMMARY.finditer(pages[0]))
        if len(matches) != 1:
            raise ValueError("dbs_summary_missing_or_ambiguous")
        closing_text, due_text, start_text, end_text, prior, paid, added, total, credit, minimum = (
            matches[0].groups()
        )
        closing, start, end = map(_date, (closing_text, start_text, end_text))
        due = None if due_text == "無需繳款" else _date(due_text)
        prior, paid, added, total, minimum = map(_amount, (prior, paid, added, total, minimum))
        if not start <= end <= closing or (closing - start).days > 62:
            raise ValueError("dbs_billing_period_invalid")
        if (due is None and total > 0) or (due is not None and not 0 <= (due - closing).days <= 60):
            raise ValueError("dbs_payment_due_date_invalid")
        if minimum < 0 or minimum > max(total, Decimal(0)) or (credit and total >= 0):
            raise ValueError("dbs_summary_amount_invalid")
        transactions, subtotals_passed = self._transactions(pages, start, closing)
        if not transactions:
            raise ValueError("transactions_not_found")
        reconciled = (
            prior - paid + added == total
            and prior + sum((tx.amount for tx in transactions), Decimal(0)) == total
            and subtotals_passed
        )
        cards = {tx.card_last4 for tx in transactions if tx.card_last4}
        return complete_fields(
            Statement(
                bank_id=self.bank_id,
                statement_date=closing,
                billing_period_start=start,
                billing_period_end=end,
                payment_due_date=due,
                total_due=total,
                minimum_due=minimum,
                currency="TWD",
                card_last4=next(iter(cards)) if len(cards) == 1 else None,
                transactions=tuple(transactions),
                parser_version=self.version,
                **reconciliation_outcome(reconciled),
            ),
            document,
        )

    @staticmethod
    def _transactions(
        pages: tuple[str, ...], start: date, closing: date
    ) -> tuple[list[Transaction], bool]:
        result: list[Transaction] = []
        groups: list[tuple[Decimal, list[Transaction]]] = []
        active_card = None
        active_rows: list[Transaction] | None = None
        for page_number, page in enumerate(pages, 1):
            header = _HEADER.search(page)
            if not header:
                # A page containing dated financial rows must have a recognized table.
                if page_number > 1 and re.search(rf"{FULL_DATE}\s+{FULL_DATE}", page):
                    raise ValueError("dbs_ledger_header_missing")
                continue
            raw_lines = [line.strip() for line in page[header.end() :].splitlines() if line.strip()]
            lines: list[str] = []
            for i, line in enumerate(raw_lines):
                pair = re.fullmatch(rf"({FULL_DATE})\s+({FULL_DATE})\s+(.+)", line)
                if pair and i + 1 < len(raw_lines) and _AMOUNT.fullmatch(raw_lines[i + 1]):
                    # The next line is the amount; a merchant's trailing digits are text.
                    lines.extend(pair.groups())
                else:
                    lines.extend(ledger_cells(line, FULL_DATE))
            index = 0
            finished = False
            while index < len(lines):
                line = lines[index]
                card = _CARD.fullmatch(line)
                if card and not finished:
                    active_card = card[1]
                    subtotal = card[2]
                    if subtotal is None:
                        index += 1
                        subtotal = lines[index] if index < len(lines) else ""
                    if not _AMOUNT.fullmatch(subtotal):
                        raise ValueError("dbs_card_subtotal_missing")
                    active_rows = []
                    groups.append((_amount(subtotal), active_rows))
                    index += 1
                    continue
                if not _DATE.fullmatch(line):
                    if _AMOUNT.fullmatch(line) and not finished:
                        raise ValueError("dbs_unexpected_ledger_amount")
                    if not finished and not _END.match(line):
                        raise ValueError("dbs_unrecognized_ledger_row")
                    finished = True
                    index += 1
                    continue
                if finished or active_rows is None or index + 2 >= len(lines):
                    raise ValueError("dbs_transaction_row_incomplete")
                if not _DATE.fullmatch(lines[index + 1]):
                    raise ValueError("dbs_transaction_date_pair_incomplete")
                tx_date, posting = _date(line), _date(lines[index + 1])
                if tx_date > closing or not start <= posting <= closing:
                    raise ValueError("dbs_transaction_date_outside_period")
                cursor = index + 2
                merchant_lines = []
                while cursor < len(lines) and not _AMOUNT.fullmatch(lines[cursor]):
                    if _DATE.search(lines[cursor]) or _CARD.fullmatch(lines[cursor]):
                        raise ValueError("dbs_transaction_row_incomplete")
                    merchant_lines.append(lines[cursor])
                    cursor += 1
                if cursor >= len(lines) or not merchant_lines:
                    raise ValueError("dbs_transaction_row_incomplete")
                merchant = redact(" ".join(merchant_lines))[:300]
                installment = re.search(r"分\s*(\d+)期.*?第\s*(\d+)期", merchant)
                tx = Transaction(
                    transaction_date=tx_date,
                    posting_date=posting,
                    merchant=merchant,
                    amount=_amount(lines[cursor]),
                    currency="TWD",
                    installment_info=f"{installment[1]}期第{installment[2]}期"
                    if installment
                    else None,
                    card_last4=active_card,
                    source_page=page_number,
                )
                result.append(tx)
                active_rows.append(tx)
                index = cursor + 1
        return result, bool(groups) and all(
            rows and sum((tx.amount for tx in rows), Decimal(0)) == subtotal
            for subtotal, rows in groups
        )
