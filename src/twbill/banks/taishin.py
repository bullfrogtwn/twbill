"""Taishin Richart text statement parser with prior-balance reconciliation."""

import re
from datetime import date
from decimal import Decimal

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields, reconciliation_outcome
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import FULL_DATE, ledger_cells, page_lines, summary_fields
from twbill.models import PDFDocument, Statement, Transaction

_DATE = re.compile(r"(\d{3,4})/(\d{1,2})/(\d{1,2})")
_AMOUNT = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?")
_CARD = re.compile(r"卡號末四碼\s*[:：]\s*(\d{4})(?!\d)")


def _date(value: str) -> date:
    match = _DATE.fullmatch(value)
    if not match:
        raise ValueError("taishin_date_invalid")
    year, month, day = map(int, match.groups())
    try:
        return date(year + 1911 if year < 1911 else year, month, day)
    except ValueError as exc:
        raise ValueError("taishin_date_invalid") from exc


def _redact(value: str) -> str:
    return re.sub(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)", "[REDACTED]", value)


class TaishinParser(StatementParser):
    """Support the verified Richart layout; malformed ledger rows fail as a whole."""

    bank_id = "taishin"
    version = "3"
    mail_filter_terms = ("台新", "臺新", "Taishin")

    def detect(self, document: PDFDocument) -> bool:
        text = document.page_text[0] if document.page_text else document.text
        return (
            any(name in text.lower() for name in ("台新", "臺新", "taishinbank"))
            and "信用卡電子帳單" in text
            and "本期累計應繳金額" in text
        )

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        pages = document.page_text or (document.text,)
        summary = summary_fields(
            [line.strip() for line in pages[0].splitlines() if line.strip()],
            (
                "帳單結帳日",
                "繳款截止日",
                "上期應繳總額",
                "已繳退款總額",
                "前期餘額",
                "本期新增款項",
                "本期累計應繳金額",
                "本期最低應繳金額",
            ),
        )
        closing = _date(self._summary_value(summary, "帳單結帳日", _DATE))
        due = _date(self._summary_value(summary, "繳款截止日", _DATE))
        if due < closing:
            raise ValueError("taishin_due_before_closing")
        total = self._summary_amount(summary, "本期累計應繳金額")
        minimum = self._summary_amount(summary, "本期最低應繳金額")
        prior_due = self._summary_amount(summary, "上期應繳總額")
        prior_paid = self._summary_amount(summary, "已繳退款總額")
        prior_balance = self._summary_amount(summary, "前期餘額")
        added = self._summary_amount(summary, "本期新增款項")
        if minimum < 0:
            raise ValueError("taishin_minimum_due_invalid")
        transactions = self._transactions(pages, closing)
        if not transactions:
            raise ValueError("transactions_not_found")
        ledger_total = sum((tx.amount for tx in transactions), Decimal(0))
        reconciled = (
            prior_due - prior_paid == prior_balance
            and prior_balance + added == total
            and prior_due + ledger_total == total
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
                **reconciliation_outcome(reconciled),
            ),
            document,
        )

    @staticmethod
    def _summary_value(lines: list[str], label: str, pattern: re.Pattern[str]) -> str:
        for index, line in enumerate(lines):
            match = re.fullmatch(rf"[=+\-]?\s*{re.escape(label)}\s*[:：]?\s*(.*)", line)
            if not match:
                continue
            value = match.group(1).strip()
            if not value and index + 1 < len(lines):
                value = lines[index + 1]
            if pattern.fullmatch(value):
                return value
            raise ValueError("taishin_summary_value_invalid")
        raise ValueError("taishin_summary_field_missing")

    @classmethod
    def _summary_amount(cls, lines: list[str], label: str) -> Decimal:
        return Decimal(cls._summary_value(lines, label, _AMOUNT).replace(",", ""))

    @staticmethod
    def _ledger_lines(raw: list[str]) -> list[str]:
        """Normalize PDFBox wrapped descriptions without guessing merchant digits as amounts."""
        country = r"(?:[A-Z]{2}|TWD|NTD)"
        money_country = re.compile(rf"({_AMOUNT.pattern})(?:\s+({country}))?")
        suffix = re.compile(rf"(.+?)\s+({_AMOUNT.pattern})(?:\s+({country}))?")
        pair = re.compile(rf"({FULL_DATE})\s+({FULL_DATE})(?:\s+(.+))?")

        def boundary(line: str) -> bool:
            return (
                not line
                or bool(re.match(rf"^{FULL_DATE}(?:\s|$)", line))
                or bool(_CARD.search(line))
                or line.startswith(("【", "台端依循環", "合計", "總計"))
                or bool(re.fullmatch(country, line))
            )

        result = []
        for index, original in enumerate(raw):
            line = original.strip()
            following = raw[index + 1].strip() if index + 1 < len(raw) else ""
            match = pair.fullmatch(line)
            if match:
                result.extend((match[1], match[2]))
                rest = (match[3] or "").strip()
                if not rest:
                    continue
                # A separate next-line amount means trailing merchant digits are text.
                candidate = suffix.fullmatch(rest)
                separate_amount = bool(money_country.fullmatch(following))
                if candidate and not separate_amount and (candidate[3] or boundary(following)):
                    result.extend((candidate[1], candidate[2]))
                    if candidate[3]:
                        result.append(candidate[3])
                else:
                    result.append(rest)
                continue
            candidate = suffix.fullmatch(line)
            if (
                candidate
                and not money_country.fullmatch(following)
                and (candidate[3] or boundary(following))
                and not _CARD.search(line)
            ):
                result.extend((candidate[1], candidate[2]))
                if candidate[3]:
                    result.append(candidate[3])
                continue
            # A wrapped amount/country cell can use other ISO country codes.
            money = money_country.fullmatch(line)
            if money:
                result.append(money[1])
                if money[2]:
                    result.append(money[2])
            else:
                result.extend(ledger_cells(line, FULL_DATE, country=True))
        return result

    @staticmethod
    def _transactions(pages: tuple[str, ...], closing: date) -> list[Transaction]:
        result: list[Transaction] = []
        active_card: str | None = None
        for page_number, page in enumerate(pages, 1):
            lines = TaishinParser._ledger_lines(page_lines(page, page_number, len(pages)))
            # Some engines put each column header on a separate line.
            for i in range(len(lines) - 2):
                if lines[i : i + 3] == ["消費日", "入帳起息日", "消費明細"]:
                    lines[i : i + 3] = ["消費日入帳起息日消費明細"]
                    break
            start = next(
                (
                    i
                    for i, line in enumerate(lines)
                    if re.search(r"消費日\s*入帳起息日\s*消費明細", line)
                ),
                None,
            )
            if start is None:
                continue
            index = start + 1
            while index < len(lines):
                line = lines[index]
                if line.startswith("【") or line.startswith("台端依循環"):
                    break
                card = _CARD.search(line)
                if card:
                    active_card = card[1]
                    index += 1
                    continue
                if not _DATE.fullmatch(line):
                    index += 1
                    continue
                if index + 1 >= len(lines) or not _DATE.fullmatch(lines[index + 1]):
                    raise ValueError("taishin_transaction_date_pair_incomplete")
                transaction_date, posting_date = _date(line), _date(lines[index + 1])
                if transaction_date > closing or posting_date > closing:
                    raise ValueError("taishin_transaction_after_closing")
                cursor = index + 2
                merchant_lines: list[str] = []
                while cursor < len(lines) and not _AMOUNT.fullmatch(lines[cursor]):
                    if (
                        _DATE.fullmatch(lines[cursor])
                        or _CARD.search(lines[cursor])
                        or lines[cursor].startswith("【")
                    ):
                        raise ValueError("taishin_transaction_row_incomplete")
                    merchant_lines.append(lines[cursor])
                    cursor += 1
                if (
                    cursor >= len(lines)
                    or not merchant_lines
                    or all(re.fullmatch(r"(?:[A-Z]{2}|TWD|NTD)", item) for item in merchant_lines)
                ):
                    raise ValueError("taishin_transaction_row_incomplete")
                merchant = _redact(" ".join(merchant_lines))
                installment = re.search(r"分\s*(\d+)期.*?第\s*(\d+)期", merchant)
                result.append(
                    Transaction(
                        transaction_date=transaction_date,
                        posting_date=posting_date,
                        merchant=merchant[:300],
                        amount=Decimal(lines[cursor].replace(",", "")),
                        currency="TWD",
                        installment_info=f"{installment[1]}期第{installment[2]}期"
                        if installment
                        else None,
                        card_last4=active_card,
                        source_page=page_number,
                    )
                )
                index = cursor + 1
        return result
