"""Platform-independent JSON boundary for exact statement values."""

import json
from dataclasses import asdict, fields
from datetime import date
from decimal import Decimal

from twbill.models import Statement, Transaction


def encode(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("invalid_amount")
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def dumps(value):
    return json.dumps(value, default=encode, ensure_ascii=False)


def statement_from_data(raw):
    rows = []
    for item in raw.get("transactions", []):
        values = {f.name: item[f.name] for f in fields(Transaction) if f.name in item}
        for key in ("transaction_date", "posting_date"):
            values[key] = date.fromisoformat(item[key]) if item.get(key) else None
        values["amount"] = Decimal(str(item["amount"]))
        if not values["amount"].is_finite():
            raise ValueError("invalid_amount")
        rows.append(Transaction(**values))
    values = {
        f.name: raw[f.name] for f in fields(Statement) if f.name in raw and f.name != "transactions"
    }
    for key in ("statement_date", "billing_period_start", "billing_period_end", "payment_due_date"):
        values[key] = date.fromisoformat(raw[key]) if raw.get(key) else None
    values["total_due"] = Decimal(str(raw["total_due"]))
    values["minimum_due"] = (
        Decimal(str(raw["minimum_due"])) if raw.get("minimum_due") is not None else None
    )
    if not values["total_due"].is_finite() or (
        values["minimum_due"] is not None and not values["minimum_due"].is_finite()
    ):
        raise ValueError("invalid_amount")
    if raw.get("account_balance") is not None:
        values["account_balance"] = Decimal(str(raw["account_balance"]))
        if not values["account_balance"].is_finite():
            raise ValueError("invalid_amount")
    return Statement(**values, transactions=tuple(rows))


def statement_data(statement, digest):
    raw = asdict(statement)
    raw["source_sha256"] = digest
    return json.loads(dumps(raw))
