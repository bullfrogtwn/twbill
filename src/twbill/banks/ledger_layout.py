"""Normalize verified PDFBox horizontal cells without splitting merchant names."""

import re

from twbill.banks.text_layout import AMOUNT_CELL


def native_ledger_page(page: str, bank: str) -> str:
    labels = (
        ("最低應繳金額", "小計", "您的本期金額總計")
        if bank == "first"
        else ("上期帳單總額", "繳款小計", "正卡本期消費", "本期應繳總額")
    )
    output = []
    for line in page.splitlines():
        line = line.strip()
        labeled = re.fullmatch(rf"({'|'.join(map(re.escape, labels))})[ \t]+({AMOUNT_CELL})", line)
        if labeled:
            output.extend(labeled.groups())
            continue
        row = re.fullmatch(
            rf"(\d{{2}}/\d{{2}})[ \t]+(\d{{2}}/\d{{2}})[ \t]+(.+?)[ \t]+"
            rf"({AMOUNT_CELL})(?:[ \t]+(\d{{4}})(?:[ \t]+([A-Z]{{2}})[ \t]+([A-Z]{{3}}))?)?",
            line,
        )
        if row:
            tx, posted, merchant, value, card, country, currency = row.groups()
            output.extend(
                [tx, posted + " " + merchant, value]
                if bank == "first"
                else [tx, posted, merchant, value]
            )
            output.extend(value for value in (card, country, currency) if value is not None)
            continue
        if bank == "first":
            payment = re.fullmatch(
                rf"(\d{{2}}/\d{{2}} 感謝您本行自動扣繳已收到)[ \t]+({AMOUNT_CELL})", line
            )
            if payment:
                output.extend(payment.groups())
                continue
        output.append(line)
    return "\n".join(output)
