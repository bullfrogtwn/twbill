"""Parser for text-based E.SUN Bank Taiwan credit card statements."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import page_lines
from twbill.models import PDFDocument, Statement, Transaction

_AMOUNT = re.compile(r"^[+-]?[\d,]+(?:\.\d{1,2})?$")
_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})$")
_ROC_DATE = re.compile(r"(?<!\d)(\d{2,4})/(\d{1,2})/(\d{1,2})(?!\d)")
# The ledger section is titled 本期消費明細, 本期費用明細 or (since the 2026/09 statement)
# 本期回饋／費用明細; the rewards listed under it belong to the bill.
_SECTION_TITLE = re.compile(r"本期(?:消費|費用|回饋[／/]費用)明細")
_CARD = re.compile(r"卡號\s*[:：]?\s*\d{4}-X{4}-X{4}-(\d{4})", re.I)


class EsunParser(StatementParser):
    """Parse the text layout of E.SUN Bank Taiwan card statements.

    Reconcile only the verified TWD summary and its printed ledger total. Payments
    against the previous bill are not current-period purchases or fees.
    """

    bank_id = "esun"
    version = "6"
    mail_filter_terms = ("玉山", "E.SUN", "ESUN")

    def detect(self, document: PDFDocument) -> bool:
        text = document.text
        return "玉山" in text and "信用卡帳單" in text

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")

        pages = document.page_text or (document.text,)
        all_text = "\n".join(pages)
        summary = self._summary_dates(pages)
        statement_date = self._closing_date(all_text) or (summary[1] if summary else None)
        due_date = self._due_date(all_text, summary[0] if summary else None)
        year = due_date.year if due_date else self._statement_year(all_text)
        total_due, minimum_due = self._totals(pages)
        transactions = self._transactions(pages, year, due_date.month if due_date else 12)
        if not transactions:
            raise ValueError("transactions_not_found")

        cards = {tx.card_last4 for tx in transactions if tx.card_last4}
        reconciliation = self._reconciliation(pages, transactions)
        return complete_fields(
            Statement(
                bank_id=self.bank_id,
                statement_date=statement_date,
                billing_period_start=None,
                billing_period_end=statement_date,
                payment_due_date=due_date,
                total_due=total_due,
                minimum_due=minimum_due,
                currency="TWD",
                card_last4=next(iter(cards)) if len(cards) == 1 else None,
                transactions=tuple(transactions),
                parser_version=self.version,
                reconciliation_status=reconciliation,
                parse_status="manual_review" if reconciliation == "failed" else "parsed",
            ),
            document,
        )

    @staticmethod
    def _closing_date(text: str) -> date | None:
        match = re.search(
            r"(?:帳單結帳日|本期結帳日|結帳日期)[^\d]{0,24}(\d{2,4}/\d{1,2}/\d{1,2})", text
        )
        if not match:
            return None
        value = match.group(1)
        year, month, day = map(int, value.split("/"))
        return date(year + 1911 if year < 1911 else year, month, day)

    @staticmethod
    def _dates_outside_notes(text: str) -> list[date]:
        """Full dates in reading order, leaving out ※ footnotes ("※2026/10/17起，紙本帳單…")."""
        found = []
        for line in text.splitlines():
            if line.lstrip().startswith("※"):
                continue
            for match in _ROC_DATE.finditer(line):
                if line[match.end() : match.end() + 1] == "起":
                    continue
                try:
                    found.append(EsunParser._convert_roc_date(match.group(0)))
                except ValueError:
                    continue
        return found

    @staticmethod
    def _summary_dates(pages: tuple[str, ...]) -> tuple[date, date] | None:
        """(payment deadline, closing date) from the first-page summary box.

        The box's labels are pictures, so only the two dates reach the text, as ROC
        (115/10/08) or Gregorian (2026/11/06) dates depending on the month. They are accepted
        only when exactly two distinct dates remain outside the footnotes and the deadline
        falls 5 to 40 days after the closing date.
        """
        if not pages:
            return None
        distinct = sorted(set(EsunParser._dates_outside_notes(pages[0])))
        if len(distinct) != 2:
            return None
        closing, due = distinct
        return (due, closing) if 5 <= (due - closing).days <= 40 else None

    @staticmethod
    def _due_date(text: str, summary_due: date | None = None) -> date | None:
        for label in ("繳款截止日", "繳款期限", "繳費期限"):
            match = re.search(rf"{label}[^\d]{{0,24}}(\d{{2,4}}/\d{{1,2}}/\d{{1,2}})", text)
            if match:
                return EsunParser._convert_roc_date(match.group(1))
        if summary_due:
            return summary_due
        # The due date is printed in the first-page summary before transaction dates.
        dates = EsunParser._dates_outside_notes(text)
        return dates[0] if dates else None

    @staticmethod
    def _convert_roc_date(value: str) -> date:
        match = _ROC_DATE.fullmatch(value)
        if not match:
            raise ValueError("invalid_due_date")
        year, month, day = (int(part) for part in match.groups())
        return date(year + 1911 if year < 1911 else year, month, day)

    @staticmethod
    def _statement_year(text: str) -> int:
        match = re.search(r"(\d{2,3})年\s*\d{1,2}月", text)
        if not match:
            return date.today().year
        year = int(match.group(1))
        return year + 1911 if year < 1911 else year

    @staticmethod
    def _totals(pages: tuple[str, ...]) -> tuple[Decimal, Decimal]:
        for page in pages:
            start = page.find("繳款幣別")
            end = page.find("消費日", start + 1) if start >= 0 else -1
            if start < 0 or end < 0:
                continue
            section = page[start:end]
            values = re.findall(r"(?<![\w/])[+-]?[\d,]+(?:\.\d{1,2})?(?![\w/])", section)
            if len(values) < 4:
                continue
            try:
                total_due = Decimal(values[-2].replace(",", ""))
                minimum_due = Decimal(values[-1].replace(",", ""))
                return total_due, minimum_due
            except InvalidOperation as exc:
                raise ValueError("invalid_statement_totals") from exc
        raise ValueError("statement_totals_not_found")

    @staticmethod
    def _reconciliation(pages, transactions):
        text = "\n".join(pages)
        summary = re.findall(
            r"繳款幣別\s+上期未繳餘額\s+本期新增款項\s+本期應繳總金額\s+本期最低應繳金額\s+"
            r"(?:TWD|NTD)\s+([+-]?[\d,]+)\s+([+-]?[\d,]+)\s+([+-]?[\d,]+)\s+([+-]?[\d,]+)(?![\d.])",
            text,
        )
        printed = re.findall(r"本期合計[：:]\s*(?:TWD|NTD)\s+([+-]?[\d,]+)(?![\d.])", text)
        if len(summary) != 1 or len(printed) != 1:
            return "not_checked"
        prior, added, total, minimum = (Decimal(v.replace(",", "")) for v in summary[0])
        ledger = sum((tx.amount for tx in transactions), Decimal(0))
        return (
            "passed"
            if (
                prior + added == total
                and ledger == added == Decimal(printed[0].replace(",", ""))
                and 0 <= minimum <= max(total, 0)
            )
            else "failed"
        )

    @staticmethod
    def _row_tokens(line: str) -> list[str]:
        """Normalize PDFBox's horizontal rows without splitting merchant names."""
        pair = re.match(r"^(\d{1,2}/\d{1,2})\s+(\d{1,2}/\d{1,2})(?:\s+(.*))?$", line)
        prefix = list(pair.groups()[:2]) if pair else []
        rest = (pair.group(3) or "") if pair else line
        parts = re.split(r"\b(TWD|NTD)\s+([+-]?[\d,]+(?:\.\d{1,2})?)(?![\d.])", rest)
        return prefix + [part.strip() for part in parts if part.strip()]

    @staticmethod
    def _transactions(pages: tuple[str, ...], year: int, reference_month: int) -> list[Transaction]:
        result: list[Transaction] = []
        continuing = False
        active_card = None
        for page_number, page in enumerate(pages, 1):
            if not page.strip():
                continue
            raw = page_lines(page, page_number, len(pages))
            start = next(
                (
                    i
                    for i, line in enumerate(raw)
                    if _SECTION_TITLE.search(line)
                ),
                None,
            )
            if start is not None:
                continuing = True
                raw = raw[start + 1 :]
            elif continuing:
                # Continued pages repeat the table header, not the section title.
                header = next((i for i, line in enumerate(raw) if line.startswith("消費日")), None)
                if header is None:
                    raise ValueError("transaction_continuation_missing")
                raw = raw[header + 1 :]
            else:
                continue
            end = next(
                (
                    i
                    for i, line in enumerate(raw)
                    if re.match(r"^(?:本期合計|本期應繳總金額)\s*[:：]", line)
                ),
                None,
            )
            if end is not None:
                raw = raw[:end]
                continuing = False
            lines = [token for line in raw for token in EsunParser._row_tokens(line)]
            index = 0
            while index < len(lines):
                card = _CARD.search(lines[index])
                if card:
                    active_card = card[1]
                    index += 1
                    continue
                transaction_match = _DATE.fullmatch(lines[index])
                posting_match = (
                    _DATE.fullmatch(lines[index + 1]) if index + 1 < len(lines) else None
                )
                if transaction_match and not posting_match:
                    raise ValueError("transaction_row_incomplete")
                if not transaction_match:
                    index += 1
                    continue
                cursor = index + 2
                while cursor < len(lines) and not _DATE.fullmatch(lines[cursor]):
                    if _CARD.search(lines[cursor]) or lines[cursor].startswith(
                        ("本期費用明細", "本期消費明細")
                    ):
                        break
                    cursor += 1
                body = lines[index + 2 : cursor]
                if any("未到期金額" in part or "應付總費用年百分率" in part for part in body[:1]):
                    index = cursor
                    continue
                currency_indices = [
                    i for i, part in enumerate(body) if part.upper() in {"TWD", "NTD"}
                ]
                if not currency_indices or any(
                    i + 1 >= len(body) or not _AMOUNT.fullmatch(body[i + 1])
                    for i in currency_indices
                ):
                    raise ValueError("transaction_row_incomplete")
                merchant = " ".join(
                    part for part in body[: currency_indices[0]] if part not in {"退貨", "退款"}
                ).strip()
                if not merchant:
                    raise ValueError("transaction_row_incomplete")
                # Installments show the purchase total first and this month's charge last.
                amount = Decimal(body[currency_indices[-1] + 1].replace(",", ""))
                tx_month, tx_day = map(int, transaction_match.groups())
                post_month, post_day = map(int, posting_match.groups())
                tx_year = year - 1 if tx_month > reference_month else year
                posting_year = year - 1 if post_month > reference_month else year
                installment = re.search(r"分\s*(\d+)期之第\s*(\d+)期", merchant)
                result.append(
                    Transaction(
                        transaction_date=date(tx_year, tx_month, tx_day),
                        posting_date=date(posting_year, post_month, post_day),
                        merchant=merchant[:300],
                        amount=amount,
                        currency="TWD",
                        installment_info=f"{installment.group(1)}期第{installment.group(2)}期"
                        if installment
                        else None,
                        source_page=page_number,
                        card_last4=active_card,
                    )
                )
                index = cursor
        return result
