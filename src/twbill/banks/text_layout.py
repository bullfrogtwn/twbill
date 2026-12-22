"""Conservative normalization of PDF engines' horizontal table cells.

Only dated ledger rows and explicitly numeric summary rows are split. Merchant
numbers and ordinary prose must never be globally tokenized as financial cells.
"""

import re

AMOUNT_CELL = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?"
SHORT_DATE = r"\d{1,2}/\d{1,2}"
FULL_DATE = r"\d{2,4}/\d{1,2}/\d{1,2}"


def numeric_cells(line: str) -> list[str]:
    cells = line.split()
    if cells and all(
        re.fullmatch(rf"(?:{FULL_DATE}|{AMOUNT_CELL}|\d+(?:\.\d+)?%)", cell) for cell in cells
    ):
        return cells
    return [line]


def ledger_cells(line: str, date_pattern: str, *, country: bool = False) -> list[str]:
    pair = re.match(rf"^({date_pattern})\s+({date_pattern})(?:\s+(.*))?$", line)
    if not pair:
        # Preserve a date on its own so malformed pairs fail in the bank parser.
        first = re.match(rf"^({date_pattern})\s+(.+)$", line)
        if first:
            return [first[1], first[2]]
        if country:
            cells = re.fullmatch(rf"(TW|TWD|NTD)\s+({AMOUNT_CELL})", line)
            if cells:
                return list(cells.groups())
            cells = re.fullmatch(rf"({AMOUNT_CELL})\s+(TW|TWD|NTD)", line)
            if cells:
                return list(cells.groups())
        return [line]
    result = [pair[1], pair[2]]
    rest = (pair[3] or "").strip()
    tail = r"(?:\s+(TW|TWD|NTD))?" if country else ""
    cells = re.fullmatch(rf"(.+?)\s+({AMOUNT_CELL}){tail}", rest)
    if cells:
        merchant = cells[1]
        if country:
            merchant = re.sub(r"\s+(?:TW|TWD|NTD)$", "", merchant)
        if merchant.upper() in {"TW", "TWD", "NTD"}:
            # A country/currency cell alone is not a transaction description.
            result.append(cells[2])
        else:
            result.extend((merchant, cells[2]))
        if country and cells[3]:
            result.append(cells[3])
    elif rest:
        result.append(rest)
    return result


def summary_fields(lines: list[str], labels: tuple[str, ...]) -> list[str]:
    """Separate explicit labels, pairing a header row only with equal cell counts."""
    pattern = re.compile(
        r"(?:^|(?<=\s))([=+\-]?\s*(?:" + "|".join(map(re.escape, labels)) + r")(?:\s*[:：])?)", re.I
    )
    result: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        matches = list(pattern.finditer(line))
        if len(matches) < 2:
            result.append(line)
            index += 1
            continue
        parts = [
            line[
                m.start(1) : matches[i + 1].start(1) if i + 1 < len(matches) else len(line)
            ].strip()
            for i, m in enumerate(matches)
        ]
        if matches[0].start(1) > 0:
            result.append(line[: matches[0].start(1)].strip())
        headers_only = all(pattern.fullmatch(part) for part in parts)
        values = numeric_cells(lines[index + 1]) if index + 1 < len(lines) else []
        if headers_only and len(values) == len(parts) and len(values) > 1:
            result.extend(f"{label} {value}" for label, value in zip(parts, values, strict=True))
            index += 2
        else:
            result.extend(parts)
            index += 1
    return result


def page_lines(page: str, page_number: int, page_count: int) -> list[str]:
    """Remove explicit continuation footers; their page counters resemble dates."""
    lines = [line.strip() for line in page.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        if re.fullmatch(r"--\s*續下頁\s*--", line):
            end = index
            counter = (
                re.fullmatch(rf"{page_number}\s*/\s*(\d+)", lines[index - 1]) if index else None
            )
            if counter and int(counter[1]) >= page_number:
                end -= 1
            return lines[:end]
    return lines
