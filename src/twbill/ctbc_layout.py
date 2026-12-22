"""Shared CTBC Type3 layout planning; dates and amounts always come from native cells."""

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from twbill.redaction import redact

_DATE = re.compile(r"\d{3,4}/\d{1,2}/\d{1,2}")
_AMOUNT = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?")


def statement_date(text: str) -> date:
    if not _DATE.fullmatch(text):
        raise ValueError("ctbc_date_invalid")
    year, month, day = map(int, text.split("/"))
    return date(year + 1911 if year < 1911 else year, month, day)


def _cell(
    words: Sequence[Sequence[Any]], left: float, right: float, pattern: re.Pattern[str]
) -> str:
    matches = [word[4] for word in words if left <= word[0] < right and pattern.fullmatch(word[4])]
    if len(matches) != 1:
        raise ValueError("ctbc_native_cell_missing_or_ambiguous")
    return matches[0]


def native_plan(
    pages: Sequence[Sequence[Sequence[Any]]], sizes: Sequence[Sequence[float]]
) -> dict[str, Any]:
    """Plan only the verified long-page CTBC credit card layout, rejecting other products."""
    if len(pages) < 2 or len(pages) != len(sizes):
        raise ValueError("ctbc_layout_unsupported")
    if not any("ctbc.tw" in word[4].lower() for words in pages for word in words):
        raise ValueError("ctbc_layout_unsupported")
    summaries = []
    rows = []
    requests = []
    for page_number, (words, (width, height)) in enumerate(zip(pages, sizes, strict=True), 1):
        scale_y = height / 1008
        if width < 100 or height < 100:
            raise ValueError("ctbc_layout_unsupported")
        dates = [word for word in words if word[0] < width * 0.085 and _DATE.fullmatch(word[4])]
        page_rows = []
        for first in dates:
            y = (first[1] + first[3]) / 2
            same_row = [word for word in words if abs((word[1] + word[3]) / 2 - y) < 3]
            second_dates = [
                word
                for word in same_row
                if width * 0.085 <= word[0] < width * 0.19 and _DATE.fullmatch(word[4])
            ]
            if not second_dates and y < 65 * scale_y and page_number > 1:
                values = [
                    _cell(same_row, width * left, width * right, _AMOUNT)
                    for left, right in (
                        (0.14, 0.285),
                        (0.285, 0.43),
                        (0.43, 0.57),
                        (0.57, 0.71),
                        (0.71, 0.855),
                        (0.855, 1),
                    )
                ]
                summaries.append((page_number, first[4], values))
                continue
            if y < 79 * scale_y or y > height * 0.9:
                continue
            if len(second_dates) != 1:
                raise ValueError("ctbc_transaction_date_pair_incomplete")
            amount = _cell(same_row, width * 0.43, width * 0.51, _AMOUNT)
            card = _cell(same_row, width * 0.52, width * 0.61, re.compile(r"\d{4}"))
            row = dict(
                transaction_date=first[4],
                posting_date=second_dates[0][4],
                amount=amount.replace(",", ""),
                card_last4=card,
                source_page=page_number,
                y=y,
            )
            page_rows.append(row)
        # Bank-side entries (a payment) have no card and one date, in the second date column.
        entry_dates = [
            word
            for word in words
            if width * 0.085 <= word[0] < width * 0.19
            and _DATE.fullmatch(word[4])
            and not any(row["y"] == (word[1] + word[3]) / 2 for row in page_rows)
            and not any(
                other[0] < width * 0.085
                and _DATE.fullmatch(other[4])
                and abs((other[1] + other[3]) / 2 - (word[1] + word[3]) / 2) < 3
                for other in words
            )
        ]
        for entry in entry_dates:
            y = (entry[1] + entry[3]) / 2
            if y < 79 * scale_y or y > height * 0.9:
                continue
            same_row = [word for word in words if abs((word[1] + word[3]) / 2 - y) < 3]
            page_rows.append(
                dict(
                    transaction_date=entry[4],
                    posting_date=entry[4],
                    amount=_cell(same_row, width * 0.43, width * 0.51, _AMOUNT).replace(",", ""),
                    card_last4=None,
                    source_page=page_number,
                    y=y,
                )
            )
        page_rows.sort(key=lambda row: row["y"])
        if page_rows:
            rows.extend(page_rows)
            requests.append(
                dict(
                    role="merchants",
                    page=page_number,
                    clip=[
                        width * 0.18,
                        min(row["y"] for row in page_rows) - 6,
                        width * 0.43,
                        max(row["y"] for row in page_rows) + 6,
                    ],
                    dpi=300,
                )
            )
    if len(summaries) != 1 or not rows:
        raise ValueError("ctbc_layout_unsupported")
    summary_page, closing, values = summaries[0]
    closing_date = statement_date(closing)
    for row in rows:
        if (
            statement_date(row["transaction_date"]) > closing_date
            or statement_date(row["posting_date"]) > closing_date
        ):
            raise ValueError("ctbc_transaction_after_closing")
    width, height = sizes[0]
    total_words = [
        word for word in pages[0] if 0.23 * height < (word[1] + word[3]) / 2 < 0.265 * height
    ]
    min_words = [
        word for word in pages[0] if 0.265 * height < (word[1] + word[3]) / 2 < 0.295 * height
    ]
    first_total = _cell(total_words, 0.4 * width, 0.51 * width, _AMOUNT)
    minimum = _cell(min_words, 0.4 * width, 0.51 * width, _AMOUNT)
    if Decimal(first_total.replace(",", "")) != Decimal(values[-1].replace(",", "")):
        raise ValueError("ctbc_summary_totals_disagree")
    header_width, header_height = sizes[summary_page - 1]
    requests.insert(
        0,
        dict(
            role="headers",
            page=summary_page,
            clip=[0, 25 * header_height / 1008, header_width, 46 * header_height / 1008],
            dpi=300,
            cells=[
                dict(
                    clip=[
                        header_width * left + 2,
                        27 * header_height / 1008,
                        header_width * right - 2,
                        44 * header_height / 1008,
                    ],
                    dpi=450,
                )
                for left, right in (
                    (0, 0.14),
                    (0.14, 0.285),
                    (0.285, 0.43),
                    (0.43, 0.57),
                    (0.57, 0.71),
                    (0.71, 0.855),
                    (0.855, 1),
                )
            ],
        ),
    )
    requests.insert(
        1,
        dict(
            role="due",
            page=1,
            clip=[0.035 * width, 0.205 * height, 0.505 * width, 0.234 * height],
            dpi=300,
        ),
    )
    return dict(
        closing=closing_date.isoformat(),
        values=[value.replace(",", "") for value in values],
        minimum=minimum.replace(",", ""),
        rows=rows,
        requests=requests,
    )


def finish_plan(
    plan: dict[str, Any], observations: Sequence[Sequence[dict[str, Any]]]
) -> dict[str, Any]:
    """Validate OCR labels, retaining native financial cells even when merchant OCR fails."""
    if len(observations) != len(plan["requests"]):
        raise ValueError("ctbc_ocr_observations_incomplete")
    header = "".join(word["text"] for word in sorted(observations[0], key=lambda word: word["x"]))
    header = re.sub(r"\s+", "", header)
    if not all(
        term in header
        for term in (
            "帳單結帳日",
            "上期帳單金額",
            "本期帳款",
            "循環利息",
            "已繳款金額",
            "本期應繳總金額",
        )
    ) or not any(term in header for term in ("調整", "退款")):
        raise ValueError("ctbc_ocr_header_unconfirmed")
    total = Decimal(plan["values"][-1])
    due_words = observations[1]
    due_text = "".join(word["text"] for word in sorted(due_words, key=lambda word: word["x"]))
    due_text = re.sub(r"\s+", "", due_text)
    due = None
    if total <= 0 and any(term in due_text for term in ("不用繳款", "無需繳款", "不需繳款")):
        pass
    else:
        dates = re.findall(r"(?<!\d)(\d{3,4})[/年](\d{1,2})[/月](\d{1,2})(?:日)?(?!\d)", due_text)
        if len(dates) != 1:
            raise ValueError("ctbc_payment_due_date_unconfirmed")
        due = statement_date("/".join(dates[0]))
        closing = date.fromisoformat(plan["closing"])
        if not 0 <= (due - closing).days <= 60:
            raise ValueError("ctbc_payment_due_date_invalid")
    labels = ("上期帳單金額", "本期帳款", "循環利息", "已繳款金額", "調整退款", "本期應繳總金額")
    text = "中國信託信用卡帳單\nCTBC_LOCAL_OCR_LAYOUT_V1\n帳單結帳日：" + plan["closing"]
    text += "\n繳款截止日：" + (due.isoformat() if due else "無需繳款")
    text += "\n最低應繳總金額：" + plan["minimum"]
    for label, value in zip(labels, plan["values"], strict=True):
        text += "\n" + label + "：" + value
    result_rows = []
    for row in plan["rows"]:
        words = [
            word
            for request, observed in zip(plan["requests"], observations, strict=True)
            if request["role"] == "merchants" and request["page"] == row["source_page"]
            for word in observed
            if abs(word["y"] - row["y"]) < 4
        ]
        words.sort(key=lambda word: word["x"])
        merchant = redact("".join(word["text"] for word in words)).strip()
        confidence = min((word["confidence"] for word in words), default=0)
        if not any(char.isalpha() for char in merchant):
            merchant = "商店名稱未辨識（請人工確認）"
            confidence = 0
        result_rows.append(dict(**row, merchant=merchant[:300], confidence=confidence))
    return dict(text=text, rows=result_rows)
