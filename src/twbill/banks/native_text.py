"""Bank-independent native-text conversions and original-page cell locations.

This module contains no bank detection, summary labels, ledger rules, or parsers.
"""

import re
from datetime import date
from decimal import Decimal


def installment_info(merchant: str) -> str | None:
    match = re.search(r"(?:分)?(\d+)期.*?第(\d+)期", merchant)
    return f"{match[1]}期第{match[2]}期" if match else None


def amount(value: str) -> Decimal:
    return Decimal(value.replace(",", ""))


def full_date(value: str) -> date:
    y, m, d = map(int, value.split("/"))
    return date(y + 1911 if y < 1911 else y, m, d)


def short_date(value: str, closing: date) -> date:
    m, d = map(int, value.split("/"))
    result = date(closing.year, m, d)
    if result > closing:
        result = date(closing.year - 1, m, d)
    if (closing - result).days > 100:
        raise ValueError("transaction_date_outside_verified_window")
    return result


def unique(pattern: str, text: str) -> re.Match:
    matches = list(re.finditer(pattern, text, re.M))
    if len(matches) != 1:
        raise ValueError("statement_field_missing_or_ambiguous")
    return matches[0]


class LedgerCells:
    """Nonempty lines in a bank-selected block, mapped to physical PDF pages."""

    def __init__(self, block: re.Match, pages: tuple[str, ...]) -> None:
        self.cells = [cell for cell in re.finditer(r"[^\n]+", block[1]) if cell[0].strip()]
        self.lines = [cell[0].strip() for cell in self.cells]
        self.start = block.start(1)
        self.boundaries = []
        offset = 0
        for page in pages:
            offset += len(page) + 1
            self.boundaries.append(offset)

    def source_page(self, index: int) -> int:
        position = self.start + self.cells[index].start()
        return next(i for i, end in enumerate(self.boundaries, 1) if position < end)
