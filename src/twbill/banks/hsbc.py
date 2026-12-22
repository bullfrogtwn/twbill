"""Conservative text parser for HSBC Taiwan credit card statements."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from twbill.banks.base import StatementParser
from twbill.banks.fields import complete_fields
from twbill.banks.statement_pages import statement_document
from twbill.banks.text_layout import (
    AMOUNT_CELL,
    SHORT_DATE,
    ledger_cells,
    numeric_cells,
    page_lines,
    summary_fields,
)
from twbill.models import PDFDocument, Statement, Transaction

_DATE = re.compile(r"^(\d{1,2})/(\d{1,2})$")
_TABLE_END = re.compile(r"^(?:本期合計|交易合計|本期應繳|最低應繳|總計|total\b|【)", re.I)
_AMOUNT = re.compile(r"^[+-]?[\d,]+(?:\.\d{1,2})?$")
_POINT_COUNT = re.compile(r"^\d[\d,]*$")
_POINT_LABELS = {
    "points_earned": (
        "本期新增紅利點數",
        "本期新增點數",
        "本期獲得紅利點數",
        "本期獲得點數",
        "points earned this statement",
        "points earned this period",
        "points earned",
    ),
    "points_balance": (
        "紅利點數餘額",
        "紅利點數結餘",
        "目前紅利點數",
        "可用紅利點數",
        "紅利積點餘額",
        "reward points balance",
        "available points balance",
        "available points",
        "points balance",
    ),
    "points_expired": (
        "本期到期紅利點數",
        "本期到期點數",
        "最近到期紅利點數",
        "最近到期點數",
        "近期到期紅利點數",
        "近期到期點數",
        "points expired this statement",
        "points expired this period",
        "points expired",
        "expired points",
    ),
}


@dataclass(frozen=True)
class HsbcSummary:
    due_date: date
    statement_date: date
    prior_amount: Decimal
    total: Decimal
    minimum: Decimal
    new_amount: Decimal
    signed_balance: Decimal
    cashback_previous_balance: int | None = None
    cashback_earned: int | None = None
    cashback_used: int | None = None
    cashback_balance: int | None = None
    cashback_expiring_points: int | None = None
    consistent: bool = True


class HsbcParser(StatementParser):
    """Parse text statements when HSBC labels and transaction rows are unambiguous.

    OCR-ledger reconciliation includes the prior amount and every dated movement,
    including payments and adjustments. Labeled text formats remain unchecked.
    """

    bank_id = "hsbc"
    version = "8"
    mail_filter_terms = ("滙豐", "匯豐", "HSBC")

    def detect(self, document: PDFDocument) -> bool:
        text = re.sub(r"\s+", " ", document.text.lower()).strip()
        return "hsbc" in text and any(
            term in text for term in ("credit card", "信用卡", "信用卡帳單")
        )

    def parse(self, document: PDFDocument) -> Statement:
        document = statement_document(document)
        if not self.detect(document):
            raise ValueError("unsupported_bank")
        pages = document.page_text or (document.text,)
        text = "\n".join(
            summary_fields(
                [line.strip() for page in pages for line in page.splitlines() if line.strip()],
                (
                    "繳款截止日",
                    "繳款期限",
                    "繳費期限",
                    "payment due date",
                    "本期應繳總額",
                    "本期應繳金額",
                    "應繳總額",
                    "total amount due",
                    "total due",
                    "最低應繳金額",
                    "最低應繳",
                    "minimum payment",
                ),
            )
        )
        layout = None
        due_date = self._date_near_label(
            text, ("繳款截止日", "繳款期限", "繳費期限", "payment due date")
        )
        try:
            total = self._amount_near_label(
                text,
                ("本期應繳總額", "本期應繳金額", "應繳總額", "total amount due", "total due"),
                "statement_total_not_found",
            )
            minimum = self._amount_near_label(
                text,
                ("最低應繳金額", "最低應繳", "minimum payment"),
                "minimum_payment_not_found",
                required=False,
            )
            statement_date = None
        except ValueError:
            total = None
            minimum = None
            statement_date = None
        if due_date is None or total is None:
            layout = self._layout_summary(pages[0])
            due_date, statement_date = layout.due_date, layout.statement_date
            total, minimum = layout.total, layout.minimum
        if due_date is None:
            raise ValueError("payment_due_date_not_found")
        assert total is not None
        has_cashback_plan = bool(
            re.search(r"cash\s*back|cashback|live\s*\+|現金回饋", pages[0], re.I)
        )
        points = self._reward_points(pages)
        year = due_date.year
        parse_status = "parsed"
        reconciliation = "not_checked"
        if document.ocr_rows:
            transactions = []
            reference = statement_date or due_date
            ledger_total = (
                layout.prior_amount + sum((row.amount for row in document.ocr_rows), Decimal(0))
                if layout is not None
                else None
            )
            # Verified Live+ refund-only statements print the refund magnitude as
            # positive "new amount", while the ledger correctly prints credits.
            # Check the entire signed ledger and magnitude; never flip a row sign.
            unsigned_refund = bool(
                layout is not None
                and "hsbclive+creditcard" in re.sub(r"\s+", "", pages[0]).lower()
                and layout.total == layout.minimum == 0
                and layout.signed_balance == layout.new_amount > 0
                and ledger_total == -layout.new_amount
                and all(row.amount <= 0 for row in document.ocr_rows)
            )
            for row in document.ocr_rows:
                tx_month, tx_day = map(int, row.transaction_date.split("/"))
                post_month, post_day = map(int, row.posting_date.split("/"))
                transactions.append(
                    Transaction(
                        transaction_date=date(
                            reference.year - (tx_month > reference.month), tx_month, tx_day
                        ),
                        posting_date=date(
                            reference.year - (post_month > reference.month), post_month, post_day
                        ),
                        merchant=row.merchant,
                        amount=row.amount,
                        source_page=row.source_page,
                        card_last4=row.card_last4,
                        description=f"merchant_source=local_ocr;confidence={row.confidence:.1f}"
                        + (";unsigned_refund_summary" if unsigned_refund else "")
                        + (
                            ";payable_differs_from_balance"
                            if layout is not None
                            and layout.signed_balance > 0
                            and layout.total == 0
                            and not unsigned_refund
                            else ""
                        )
                        + (";card_unconfirmed" if row.card_unconfirmed else ""),
                    )
                )
            if any(row.card_unconfirmed for row in document.ocr_rows):
                parse_status = "manual_review"
            if layout is not None:
                reconciliation = (
                    "passed"
                    if ledger_total == layout.signed_balance or unsigned_refund
                    else "failed"
                )
                if reconciliation == "failed":
                    parse_status = "manual_review"
                if layout.signed_balance > 0 and layout.total == 0:
                    # Keep the printed payable separate from the account balance.
                    # We have not established the bank's deferral policy.
                    parse_status = "manual_review"
        else:
            transactions = self._transactions(pages, year, due_date.month)
            if any("card_unconfirmed" in (tx.description or "") for tx in transactions):
                parse_status = "manual_review"
        if layout is not None and not layout.consistent:
            # Keep the ledger and printed due amount available, but never claim
            # that an arithmetically inconsistent summary reconciles.
            parse_status = "manual_review"
            reconciliation = "failed"
        if not transactions and self.summary_only(document):
            # A verified zero-activity summary (nothing new, nothing payable, arithmetic consistent)
            # is a card with no ledger, not a failed parse: there is nothing to reconcile or review.
            parse_status = "parsed"
            reconciliation = "passed"
        elif not transactions:
            if any(
                _DATE.fullmatch(line.strip()) for page in pages[1:] for line in page.splitlines()
            ):
                raise ValueError("transaction_descriptions_unavailable")
            raise ValueError("transactions_not_found")
        return complete_fields(
            Statement(
                bank_id=self.bank_id,
                statement_date=statement_date,
                billing_period_start=None,
                billing_period_end=None,
                payment_due_date=due_date,
                total_due=total,
                account_balance=layout.signed_balance if layout is not None else None,
                minimum_due=minimum,
                currency="TWD",
                card_last4=self._statement_card(transactions, pages)
                or (
                    document.ocr_statement_card
                    if not transactions
                    and self.summary_only(document)
                    and re.fullmatch(r"[0-9]{4}", document.ocr_statement_card or "")
                    else None
                ),
                transactions=tuple(transactions),
                parse_status=parse_status,
                parser_version=self.version,
                reconciliation_status=reconciliation,
                points_earned=points["points_earned"],
                points_balance=points["points_balance"],
                points_expired=points["points_expired"],
                cashback_previous_balance=(
                    layout.cashback_previous_balance
                    if layout is not None and has_cashback_plan
                    else None
                ),
                cashback_earned=(
                    layout.cashback_earned if layout is not None and has_cashback_plan else None
                ),
                cashback_used=(
                    layout.cashback_used if layout is not None and has_cashback_plan else None
                ),
                cashback_balance=(
                    layout.cashback_balance if layout is not None and has_cashback_plan else None
                ),
                cashback_expiring_points=(
                    layout.cashback_expiring_points
                    if layout is not None and has_cashback_plan
                    else None
                ),
            ),
            document,
        )

    @classmethod
    def _statement_card(cls, transactions, pages):
        if any("card_unconfirmed" in (tx.description or "") for tx in transactions):
            return None
        cards = {tx.card_last4 for tx in transactions if tx.card_last4}
        if cards:
            return next(iter(cards)) if len(cards) == 1 else None
        return cls._card_last4("\n".join(pages))

    @staticmethod
    def _card_last4(text: str) -> str | None:
        """Read explicit native card text, including masked/split PDF text runs.

        Never infer a card from a merchant number, date, account name or bare
        unlabeled four-digit number. Multiple distinct cards remain ambiguous.
        """
        text = unicodedata.normalize("NFKC", text).replace("–", "-").replace("—", "-")
        masks = r"Xx*•●×"
        cell = rf"[0-9{masks}]"
        candidates, short = set(), set()
        # Four grouped text runs may be separated by PDF newlines, without a label.
        pattern = (
            rf"(?<!{cell})({cell}{{4}})[\s-]*({cell}{{4}})[\s-]*"
            rf"({cell}{{4}})[\s-]*([0-9]{{4}})(?!{cell})"
        )
        for match in re.finditer(pattern, text):
            number = "".join(match.groups())
            if sum(char in masks for char in number[:-4]) >= 4:
                candidates.add(number[-4:])
        labels = (
            r"(?:信用卡號碼?|卡片號碼|卡號碼?|card\s*(?:number|no\.?))"
            r"(?:[ \t]*(?:末[四4]碼|last[ \t]*4[ \t]*digits))?"
            r"|(?:卡片)?末[四4]碼|card[ \t]*last[ \t]*4[ \t]*digits"
        )
        pattern = (
            rf"(?:{labels})[ \t]*[:：]?[ \t]*(?:\r?\n[ \t]*)?"
            rf"((?:{cell}[ \t-]*){{4,19}})[ \t]*(?=\r?$)"
        )
        for match in re.finditer(pattern, text, re.I | re.M):
            number = re.sub(r"[ \t-]", "", match[1])
            if not re.fullmatch(r"[0-9]{4}", number[-4:]):
                continue
            if len(number) >= 8 or re.search(r"末[四4]碼|last[ \t]*4", match[0], re.I):
                candidates.add(number[-4:])
            elif len(number) == 4:
                short.add(number)
        # Generic label + first four digits on a split card must not override a
        # complete masked number. Explicit "last four" labels are strong evidence.
        candidates = candidates or short
        return next(iter(candidates)) if len(candidates) == 1 else None

    @classmethod
    def summary_only(cls, document: PDFDocument) -> bool:
        """Recognize a zero-new-amount summary, never infer it from filename or page count."""
        if not cls().detect(document):
            return False
        pages = document.page_text or (document.text,)
        try:
            summary = cls._layout_summary(pages[0])
        except ValueError:
            return False
        if (
            not summary.consistent
            or summary.new_amount != 0
            or summary.total != 0
            or summary.minimum != 0
        ):
            return False
        # The statement's auto-debit schedule and reward notices may contain dates
        # outside the ledger. Only actual rows in HSBC's transaction table count.
        if document.ocr_rows:
            return False
        # HSBC's zero-activity table can be rendered as vector artwork and omit
        # its header from the text layer. Full-year dates in an auto-debit notice
        # are not ledger entries; short MM/DD cells and explicit ledger labels are.
        short_date = re.compile(r"(?<![\d/])\d{1,2}/\d{1,2}(?![/\d])")
        ledger_labels = (
            "交易說明",
            "簽帳日期",
            "入帳日期",
            "transaction date",
            "posting date",
        )
        for page in pages:
            if short_date.search(page) or any(label in page.lower() for label in ledger_labels):
                return False
        return True

    @staticmethod
    def _reward_points(pages: tuple[str, ...]) -> dict[str, int | None]:
        """Read only explicitly labeled HSBC points; never infer points from amounts."""
        result: dict[str, int | None] = {key: None for key in _POINT_LABELS}
        aliases = sorted(
            ((label, key) for key, labels in _POINT_LABELS.items() for label in labels),
            key=lambda item: len(item[0]),
            reverse=True,
        )
        key_by_label = {label.casefold(): key for label, key in aliases}
        label_pattern = re.compile(
            r"(?i)(?<![\w])(" + "|".join(re.escape(label) for label, _ in aliases) + r")(?![\w])"
        )
        for page in pages:
            lines = [line.strip() for line in page.splitlines() if line.strip()]
            for index, line in enumerate(lines):
                matches = list(label_pattern.finditer(line))
                if not matches:
                    continue
                # Handle a printed row of two labels followed by two aligned values.
                if (
                    len(matches) > 1
                    and all(
                        not line[
                            match.end() : matches[pos + 1].start()
                            if pos + 1 < len(matches)
                            else None
                        ].strip(" :：")
                        for pos, match in enumerate(matches)
                    )
                    and index + 1 < len(lines)
                ):
                    values = lines[index + 1].split()
                    if len(values) == len(matches) and all(
                        _POINT_COUNT.fullmatch(value) for value in values
                    ):
                        for match, value in zip(matches, values, strict=True):
                            key = key_by_label[match[1].casefold()]
                            result[key] = int(value.replace(",", ""))
                        continue
                for match_index, match in enumerate(matches):
                    next_label = (
                        matches[match_index + 1].start()
                        if match_index + 1 < len(matches)
                        else len(line)
                    )
                    remainder = line[match.end() : next_label].strip(" :：")
                    value_match = re.match(r"(\d[\d,]*)(?![\d,])", remainder)
                    value = value_match.group(1) if value_match else None
                    if value is None and not remainder and index + 1 < len(lines):
                        next_line = lines[index + 1]
                        if _POINT_COUNT.fullmatch(next_line):
                            value = next_line
                    if value is None or not _POINT_COUNT.fullmatch(value):
                        continue
                    key = key_by_label[match[1].casefold()]
                    result[key] = int(value.replace(",", ""))
        return result

    @staticmethod
    def _summary_from_layout(page: str) -> tuple[date, date, Decimal, Decimal]:
        summary = HsbcParser._layout_summary(page)
        return summary.due_date, summary.statement_date, summary.total, summary.minimum

    @staticmethod
    def _layout_summary(page: str) -> HsbcSummary:
        """Read HSBC's image-labeled summary row sequence with arithmetic checks."""
        lines = [
            cell
            for line in page.splitlines()
            if line.strip()
            for cell in numeric_cells(line.strip())
        ]
        title = next(
            (
                index
                for index, line in enumerate(lines)
                if "hsbc" in re.sub(r"\s+", " ", line.lower())
                and "credit card" in re.sub(r"\s+", " ", line.lower())
            ),
            None,
        )
        if title is None:
            raise ValueError("statement_total_not_found")
        date_indices: list[int] = []
        dates: list[date] = []
        for index in range(title + 1, min(title + 10, len(lines))):
            match = re.fullmatch(r"(20\d{2})/(\d{1,2})/(\d{1,2})", lines[index])
            if match:
                date_indices.append(index)
                dates.append(date(*(int(part) for part in match.groups())))
            if len(dates) == 2:
                break
        if len(dates) != 2:
            raise ValueError("statement_dates_not_found")
        amount_values: list[Decimal] = []
        for line in lines[date_indices[-1] + 1 :]:
            if re.fullmatch(r"[+-]?[\d,]+", line):
                amount_values.append(Decimal(line.replace(",", "")))
            if len(amount_values) == 13:
                break
        # The first two entries are the displayed credit limits. The next six
        # are prior amount, payment/adjustment, prior balance, new amount,
        # current amount due and minimum payment.
        if len(amount_values) < 8:
            raise ValueError("statement_total_not_found")
        previous_amount, payments, previous_balance, new_amount, total, minimum = amount_values[2:8]
        previous_balance_consistent = previous_amount + payments == previous_balance
        signed_balance = previous_balance + new_amount
        # The verified no-activity layout prints zero payable for a credit balance.
        credit_payable = signed_balance < 0 and total == 0 and minimum == 0 and new_amount == 0
        zero_payable = total == 0 and minimum == 0 and signed_balance > 0
        payable_consistent = signed_balance == total or credit_payable or zero_payable
        cashback = [int(value) for value in amount_values[8:13]] if len(amount_values) >= 13 else []
        if cashback and (
            any(value < 0 for value in (cashback[0], cashback[2], cashback[3], cashback[4]))
            or cashback[0] + cashback[1] - cashback[2] != cashback[3]
        ):
            # The reward panel is supplemental; an unclear row must not block
            # an otherwise valid bill summary.
            cashback = []
        if minimum < 0 or minimum > max(total, Decimal(0)):
            raise ValueError("statement_minimum_invalid")
        if not 0 <= (dates[0] - dates[1]).days <= 60:
            raise ValueError("statement_dates_invalid")
        return HsbcSummary(
            dates[0],
            dates[1],
            previous_amount,
            total,
            minimum,
            new_amount,
            signed_balance,
            cashback[0] if cashback else None,
            cashback[1] if cashback else None,
            cashback[2] if cashback else None,
            cashback[3] if cashback else None,
            cashback[4] if cashback else None,
            previous_balance_consistent and payable_consistent,
        )

    @staticmethod
    def _amount_near_label(
        text: str, labels: tuple[str, ...], error: str, required: bool = True
    ) -> Decimal | None:
        for label in labels:
            match = re.search(
                rf"(?im){re.escape(label)}\s*[:：]?\s*(?:(?:NT\$|TWD|NTD|\$|元)\s*)?"
                rf"({AMOUNT_CELL})(?![\d.,])",
                text,
            )
            if match:
                try:
                    return Decimal(match.group(1).replace(",", ""))
                except InvalidOperation as exc:
                    raise ValueError("invalid_statement_amount") from exc
        if required:
            raise ValueError(error)
        return None

    @staticmethod
    def _date_near_label(text: str, labels: tuple[str, ...]) -> date | None:
        for label in labels:
            match = re.search(
                rf"(?i){re.escape(label)}\s*[:：]?\s*(\d{{2,4}}/\d{{1,2}}/\d{{1,2}})", text
            )
            if match:
                parts = [int(part) for part in match.group(1).split("/")]
                year = parts[0] + 1911 if parts[0] < 1911 else parts[0]
                return date(year, parts[1], parts[2])
        return None

    @classmethod
    def _transactions(
        cls, pages: tuple[str, ...], year: int, reference_month: int
    ) -> list[Transaction]:
        result: list[Transaction] = []
        active_card = None
        card_unconfirmed = False
        for page_number, page in enumerate(pages, 1):
            lines = [
                cell
                for line in page_lines(page, page_number, len(pages))
                for cell in ledger_cells(line.strip(), SHORT_DATE)
            ]
            start = next((i for i, line in enumerate(lines) if "交易說明" in line), None)
            if start is None:
                continue
            index = start + 1
            while index < len(lines):
                if _TABLE_END.search(lines[index]):
                    break
                first = _DATE.fullmatch(lines[index])
                second = (
                    _DATE.fullmatch(lines[index + 1]) if first and index + 1 < len(lines) else None
                )
                if first and not second:
                    raise ValueError("transaction_row_incomplete")
                if not first:
                    card = cls._card_last4(lines[index])
                    if card or cls._card_heading(lines[index]):
                        active_card = card
                        card_unconfirmed = card is None
                    index += 1
                    continue
                merchant_parts: list[str] = []
                amounts: list[Decimal] = []
                cursor = index + 2
                while cursor < len(lines):
                    if cls._card_last4(lines[cursor]) or cls._card_heading(lines[cursor]):
                        break
                    if _TABLE_END.search(lines[cursor]):
                        break
                    if (
                        _DATE.fullmatch(lines[cursor])
                        and cursor + 1 < len(lines)
                        and _DATE.fullmatch(lines[cursor + 1])
                    ):
                        break
                    if _AMOUNT.fullmatch(lines[cursor]):
                        amounts.append(Decimal(lines[cursor].replace(",", "")))
                        cursor += 1
                        continue
                    if not any(
                        label in lines[cursor] for label in ("簽帳日期", "交易說明", "新台幣金額")
                    ):
                        merchant_parts.append(lines[cursor])
                    cursor += 1
                merchant = " ".join(merchant_parts).strip()
                # When a foreign currency amount is printed, the converted TWD
                # column follows it. Store the last numeric cell in the row.
                amount = amounts[-1] if amounts else None
                if not merchant or amount is None:
                    raise ValueError("transaction_row_incomplete")
                tx_month, tx_day = map(int, first.groups())
                post_month, post_day = map(int, second.groups())
                tx_year = year - (1 if tx_month > reference_month else 0)
                post_year = year - (1 if post_month > reference_month else 0)
                result.append(
                    Transaction(
                        transaction_date=date(tx_year, tx_month, tx_day),
                        posting_date=date(post_year, post_month, post_day),
                        merchant=merchant,
                        amount=amount,
                        currency="TWD",
                        source_page=page_number,
                        card_last4=active_card,
                        description="card_unconfirmed" if card_unconfirmed else None,
                    )
                )
                index = cursor
        return result

    @staticmethod
    def _card_heading(text):
        text = unicodedata.normalize("NFKC", text)
        return bool(re.match(r"^(?:信用卡號碼?|卡片號碼|卡號碼?|card\s*(?:number|no))", text, re.I))
