"""Supplement optional system fields only when the main statement labels them."""

import re
from dataclasses import replace
from datetime import date

from twbill.banks.statement_pages import statement_document
from twbill.models import PDFDocument, Statement

DATE_LABELS = {
    "statement_date": ("帳單結帳日", "帳單結帳日期", "本期結帳日", "結帳日期", "statement date"),
    "billing_period_start": ("帳款起日", "帳款期間起日", "billing period start"),
    "billing_period_end": ("帳款迄日", "帳款期間迄日", "billing period end"),
}
POINT_LABELS = {
    "points_earned": ("本期新增紅利點數", "本期新增點數", "本期獲得點數", "points earned"),
    "points_balance": ("紅利點數餘額", "紅利點數結餘", "可用紅利點數", "points balance"),
    # Future expiry and actual expired points are different; do not conflate them.
    "points_expired": ("本期到期紅利點數", "本期到期點數", "points expired"),
}


def reconciliation_outcome(passed: bool) -> dict[str, str]:
    """One rule for every bank: arithmetic that reconciles is parsed, otherwise it needs review."""
    return dict(
        parse_status="parsed" if passed else "manual_review",
        reconciliation_status="passed" if passed else "failed",
    )


def labeled_values(text, labels, pattern):
    names = "|".join(re.escape(label) for label in sorted(labels, key=len, reverse=True))
    return re.findall(
        rf"^(?:{names})[ \t]*[:：]?[ \t]*(?:\n[ \t]*)?({pattern})[ \t]*$", text, re.M | re.I
    )


# Reward summaries some banks print only as a sentence in the notes. Each pattern is matched against
# the statement text with all whitespace removed, and only for the bank whose wording it is.
# First Bank: "上期帳單回饋金餘額為4元，已於本期帳單抵用4元，本期新增回饋金1元(…)，
# 合計結餘回饋金共1元".
# Taishin: "…合計本期共獲245點。".
_NARRATIVE_REWARDS = {
    "first": (
        re.compile(
            r"上期帳單回饋金餘額為(?P<cashback_previous_balance>\d[\d,]*)元"
            r"[^。]{0,20}?抵用(?P<cashback_used>\d[\d,]*)元[，,]"
            r"本期新增回饋金(?P<cashback_earned>\d[\d,]*)元"
            r"[^。]{0,40}?合計結餘回饋金共(?P<cashback_balance>\d[\d,]*)元"
        ),
    ),
    "taishin": (re.compile(r"合計本期共獲(?P<points_earned>\d[\d,]*)點"),),
}


def _narrative_rewards(statement: Statement, text: str) -> dict[str, int]:
    compact = re.sub(r"\s+", "", text)
    found = {}
    for pattern in _NARRATIVE_REWARDS.get(statement.bank_id, ()):
        matches = {tuple(m.groupdict().items()) for m in pattern.finditer(compact)}
        if len(matches) == 1:  # Two different sentences would be ambiguous; take neither.
            found.update({k: int(v.replace(",", "")) for k, v in matches.pop()})
    return {k: v for k, v in found.items() if getattr(statement, k) is None}


def complete_fields(statement: Statement, document: PDFDocument) -> Statement:
    text = statement_document(document).text
    updates = {}
    for field, labels in DATE_LABELS.items():
        values = set(labeled_values(text, labels, r"\d{2,4}/\d{1,2}/\d{1,2}"))
        if len(values) > 1:
            raise ValueError("statement_date_field_ambiguous")
        if not values:
            continue
        y, m, d = map(int, values.pop().split("/"))
        value = date(y + 1911 if y < 1911 else y, m, d)
        existing = getattr(statement, field)
        if existing is not None and existing != value:
            raise ValueError("statement_dates_disagree")
        updates[field] = value
    for field, labels in POINT_LABELS.items():
        values = {int(v.replace(",", "")) for v in labeled_values(text, labels, r"\d[\d,]*")}
        if len(values) > 1:
            raise ValueError("statement_points_field_ambiguous")
        if values:
            value = values.pop()
            existing = getattr(statement, field)
            if existing is not None and existing != value:
                raise ValueError("statement_points_disagree")
            updates[field] = value
    updates.update(_narrative_rewards(statement, text))
    transactions = []
    for tx in statement.transactions:
        installment = re.search(r"(?:分)?(\d+)期.*?第\s*(\d+)期", tx.merchant)
        transactions.append(
            replace(tx, installment_info=f"{installment[1]}期第{installment[2]}期")
            if installment and tx.installment_info is None
            else tx
        )
    result = replace(statement, transactions=tuple(transactions), **updates)
    if result.billing_period_start and result.billing_period_end:
        if result.billing_period_start > result.billing_period_end:
            raise ValueError("statement_billing_period_invalid")
    return result
