"""Statement-level rules shared by every parser: review, billing period, card names, limits."""

import re
import unicodedata
from dataclasses import dataclass

from twbill.banks.registry import default_registry
from twbill.codec import statement_data

BANK_NAMES = {
    "esun": "玉山銀行",
    "ubot": "聯邦銀行",
    "hsbc": "HSBC 滙豐",
    "taishin": "台新銀行",
    "ctbc": "中國信託",
    "dbs": "星展銀行",
    "first": "第一銀行",
    "cathay": "國泰世華銀行",
    "demo": "Demo Bank",
}


MISSING_MERCHANT = "商店名稱未辨識（請人工確認）"


@dataclass(frozen=True)
class BillingPeriod:
    value: str | None
    source: str | None
    needs_review: bool = False


def billing_period(statement, pdf_text="", subject=""):
    if statement.statement_date:
        return BillingPeriod(statement.statement_date.strftime("%Y-%m"), "parser")
    months = {int(m) for m in re.findall(r"以下為您\s*(\d{1,2})月份", pdf_text)}
    if len(months) == 1 and statement.payment_due_date:
        month = months.pop()
        if 1 <= month <= 12:
            year = statement.payment_due_date.year - (month > statement.payment_due_date.month)
            return BillingPeriod(f"{year:04d}-{month:02d}", "pdf_statement_month")
    periods = set()
    for year, month in re.findall(r"(\d{2,4})年\s*(\d{1,2})月", subject):
        year, month = int(year), int(month)
        year += 1911 if year < 1911 else 0
        if 1 <= month <= 12 and 1 <= year <= 9999:
            periods.add(f"{year:04d}-{month:02d}")
    if len(periods) == 1:
        return BillingPeriod(periods.pop(), "email_statement_month", True)
    return BillingPeriod(None, None, bool(months or periods))


_CARD_ISSUERS = {
    "esun": r"玉山商業銀行|玉山銀行|玉山|ESUN",
    "ubot": r"聯邦商業銀行|聯邦銀行|聯邦|UBOT",
    "hsbc": r"香港上海匯豐銀行|滙豐銀行|匯豐銀行|滙豐|匯豐|HSBC",
    "taishin": r"台新國際商業銀行|台新銀行|台新|TAISHIN",
    "ctbc": r"中國信託商業銀行|中國信託|中信銀行|中信|CTBC",
    "first": r"第一商業銀行|第一銀行|第一|FIRST\s*BANK",
    "cathay": r"國泰世華商業銀行|國泰世華銀行|國泰世華|CATHAY",
    "dbs": r"星展銀行|星展|DBS",
}
_CARD_GENERIC = re.compile(
    r"(?i)電子帳單|電子對帳單|信用卡帳單|信用卡明細|信用卡|卡片|帳單|statement|e-?statement|"
    r"credit\s*card|credit|card|bank|銀行|通知|月結|繳款通知|持卡人"
)


# Words and shapes of statement headings, field labels and footnotes. A heading that merely
# mentions a statement ("結帳日 115 11 12", "消費明細", "需開啟預借現金功能方可預借現金") is not the
# card's product name.
_NOT_A_CARD_NAME = re.compile(
    r"[•●■□◆◇※△▲▪，。；！？,;!?:：]|\d{3,}|\d+\s+\d+|https?|www|[\w.-]+@[\w-]+\.|"
    r"需|須|請|應|方可|可以|不得|功能|注意|說明|備註|提醒|如欲|若|預借現金|循環|利率|手續費|逾期|"
    r"客服|電話|網站|結帳日|繳款|月份|消費|明細|額度|餘額|最低|對帳|以下為您|截止|年度|日期|金額|"
    r"總計|合計|statement|summary|payment|balance|due|date|detail",
    re.I,
)


def is_plausible_card_name(name):
    """True for a short product name; False for headings, field labels and footnote text."""
    text = unicodedata.normalize("NFKC", name or "").strip()
    return 2 <= len(text) <= 30 and not _NOT_A_CARD_NAME.search(text)


def _card_name_candidate(text, bank_id):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"^(?:\s*(?:Fwd?|Fw|轉寄)\s*[:：]\s*)+", "", text, flags=re.I)
    if not re.search(r"信用卡|credit\s*card|statement|電子帳單|帳單", text, re.I):
        return None
    if re.search(r"(?:與|及|和|、|,|&|\band\b)", text, re.I):
        return None
    if any(
        other_bank != bank_id and re.search(pattern, text, re.I)
        for other_bank, pattern in _CARD_ISSUERS.items()
    ):
        return None
    text = re.sub(
        r"(?:20\d{2}|(?:民國\s*)?\d{2,3})年\s*\d{1,2}月(?:\s*\d{1,2}日)?",
        " ",
        text,
    )
    text = re.sub(r"(?<!\d)\d{3}(?:0[1-9]|1[0-2])(?!\d)", " ", text)
    issuer = _CARD_ISSUERS.get(bank_id)
    if issuer:
        text = re.sub(issuer, " ", text, flags=re.I)
    text = _CARD_GENERIC.sub(" ", text)
    text = re.sub(r"\b([A-Za-z][A-Za-z0-9+.-]*)\s*卡\b", r"\1", text)
    text = re.sub(r"[^\w\u3400-\u9fff+.-]+", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip(" .-_／/：:")
    if not 2 <= len(text) <= 60 or not re.search(r"[A-Za-z\u3400-\u9fff]", text):
        return None
    if text.casefold() in {"信用卡", "statement", "credit", "card", "帳單", "電子帳單"}:
        return None
    if not is_plausible_card_name(text):
        return None
    return text


# Where a bank prints a card's product name on the line that opens that card's transactions, next
# to its last four digits. Each pattern captures the name and the last four. Only banks whose
# layout is known are listed. Taishin: "Richart卡(原@GoGoicash御璽) (卡號末四碼:1234)". E.SUN:
# "卡號：1234-XXXX-XXXX-5678（UBear卡－正卡）". DBS: "示範卡 正卡卡號：1111-****-****-1234小計".
# First Bank: "卡號 1234 **** **** 5678 <product>".
_CARD_NAME_LINES = {
    "taishin": re.compile(
        r"^[ \t]*(?P<name>\S[^\n]*?)[ \t]*"
        r"\([ \t]*卡號末四碼[ \t]*[:：][ \t]*(?P<last4>\d{4})[ \t]*\)",
        re.M,
    ),
    "esun": re.compile(
        r"卡號[ \t]*[:：]?[ \t]*\d{4}-X{4}-X{4}-(?P<last4>\d{4})[ \t]*\((?P<name>[^)\n]+)\)",
        re.I,
    ),
    "dbs": re.compile(
        r"^[ \t]*(?P<name>\S[^\n]*?)[ \t]*(?:正|附)卡[ \t]*卡號[^\n]*?(?P<last4>\d{4})(?!\d)"
        r"[^\d\n]*小計",
        re.M,
    ),
    "first": re.compile(
        r"^卡號[ \t]+\d{4}[ \t]+\*{4}[ \t]+\*{4}[ \t]+(?P<last4>\d{4})[ \t]*(?P<name>\S[^\n]*)$",
        re.M,
    ),
    # United Bank: "<product>－正卡 1234" on its own line before that card's transactions.
    "ubot": re.compile(
        r"^[ \t]*(?P<name>\S[^\n]*?)[ \t]*[-—][ \t]*(?:正|附)卡[ \t]*(?P<last4>\d{4})(?!\d)",
        re.M,
    ),
}
# The note saying what a card used to be called, and the "main/supplementary card" suffix, are
# not part of the product name.
_FORMER_NAME = re.compile(r"[ \t]*\([ \t]*原[^)\n]*\)[ \t]*$")
_CARD_ROLE = re.compile(r"[ \t]*[-—][ \t]*(?:正|附)卡[ \t]*$")
_CARD_BRANDS = {"visa", "mastercard", "master", "jcb", "amex", "unionpay", "銀聯"}


def card_names_by_last4(bank_id, pages):
    """``{last4: product name}`` for the cards a statement names on their own ledger lines."""
    pattern = _CARD_NAME_LINES.get(bank_id)
    if pattern is None:
        return {}
    found = {}
    for page in pages:
        text = unicodedata.normalize("NFKC", page)
        for match in pattern.finditer(text):
            name = _CARD_ROLE.sub("", _FORMER_NAME.sub("", match.group("name"))).strip()
            # A bare card network is not a product name.
            if name.casefold() in _CARD_BRANDS:
                continue
            if is_plausible_card_name(name):
                found.setdefault(match.group("last4"), name)
    return found


def card_name_from_sources(bank_id, subject="", pdf_text=""):
    """Extract a card label only from clearly named bank statement headings."""
    candidates = []
    if subject:
        candidate = _card_name_candidate(subject, bank_id)
        if candidate:
            candidates.append(candidate)
    if pdf_text:
        for line in pdf_text.splitlines()[:12]:
            candidate = _card_name_candidate(line, bank_id)
            if candidate:
                candidates.append(candidate)
    if not candidates:
        return None
    # Prefer a short explicit mail-title name; ambiguous page headers do not
    # override it. A single unique candidate is otherwise required.
    if candidates[0] and subject and _card_name_candidate(subject, bank_id):
        return candidates[0]
    unique = list(dict.fromkeys(candidates))
    return unique[0] if len(unique) == 1 else None


def merchant_or_review(merchant, confidence=0.0):
    merchant = merchant.strip()
    if not any(c.isalpha() for c in merchant):
        merchant = ""
    return (merchant[:300], confidence) if merchant else (MISSING_MERCHANT, 0.0)


def requires_review(statement, period_review=False):
    return bool(
        period_review
        or (
            statement.parse_status == "manual_review"
            and not (
                statement.bank_id == "hsbc"
                and any(
                    "merchant_source=local_ocr" in (tx.description or "")
                    for tx in statement.transactions
                )
                and not any(
                    any(
                        flag in (tx.description or "")
                        for flag in (
                            "card_unconfirmed",
                            "payable_differs_from_balance",
                            "unsigned_refund_summary",
                        )
                    )
                    for tx in statement.transactions
                )
            )
        )
        or statement.reconciliation_status != "passed"
        or (
            statement.bank_id == "hsbc"
            and bool(statement.transactions)
            and not statement.card_last4
            and not any(tx.card_last4 for tx in statement.transactions)
        )
    )


def review_reasons(statement, period_review=False):
    """Return concise, shared explanations for every condition needing confirmation."""
    reasons = []
    if period_review:
        reasons.append("帳期由郵件主旨推定，需確認")
    if statement.reconciliation_status == "failed":
        reasons.append("帳單金額與交易明細核對不符")
    elif statement.reconciliation_status == "not_checked":
        reasons.append("此帳單格式尚未自動核對金額，請對照原始帳單")
    elif statement.reconciliation_status != "passed" and requires_review(statement, period_review):
        reasons.append("金額核對狀態需確認")
    if (
        statement.bank_id == "hsbc"
        and statement.transactions
        and not statement.card_last4
        and not any(tx.card_last4 for tx in statement.transactions)
    ):
        reasons.append("尚未取得可確認的卡號，帳戶身分需核對")
    if statement.bank_id == "hsbc" and any(
        "payable_differs_from_balance" in (tx.description or "") for tx in statement.transactions
    ):
        reasons.append("本期應繳為零但帳務仍有餘額，請對照銀行帳單")
    if statement.bank_id == "hsbc" and any(
        "unsigned_refund_summary" in (tx.description or "") for tx in statement.transactions
    ):
        reasons.append("摘要新增金額以正值列示退款，已依負數明細核對，請確認原始帳單")
    if statement.bank_id == "hsbc" and any(
        "card_unconfirmed" in (tx.description or "") for tx in statement.transactions
    ):
        reasons.append("部分交易的卡號分隔列未辨識，已停止沿用上一張卡，請人工確認")

    if (
        requires_review(statement, period_review)
        and statement.parse_status == "manual_review"
        and not reasons
    ):
        reasons.append("解析結果需人工確認")
    if requires_review(statement, period_review) and not reasons:
        reasons.append("帳單資料需確認")
    return reasons


def parse_document(document, subject="", registry=None):
    validate_pdf_resources(pages=document.pages, characters=len(document.text))
    from twbill.banks.statement_pages import statement_document

    document = statement_document(document)
    if not document.text.strip():
        raise ValueError("supplementary_document")
    parser = (registry or default_registry()).find(document)
    if parser.bank_id == "generic":
        raise LookupError("unsupported_bank")
    statement = parser.parse(document)
    period = billing_period(
        statement, document.page_text[0] if document.page_text else document.text, subject
    )
    payload = statement_data(statement, document.sha256)
    if document.ocr_evidence:
        payload["ocr_evidence"] = list(document.ocr_evidence)
    payload.update(
        period=period.value,
        period_source=period.source,
        period_review_required=period.needs_review,
        requires_review=requires_review(statement, period.needs_review),
        review_reasons=review_reasons(statement, period.needs_review),
    )
    card_name = card_name_from_sources(
        statement.bank_id,
        subject,
        document.page_text[0] if document.page_text else document.text,
    )
    if card_name:
        # This is a printed/source label, not a name inferred from card number
        # or merchant. It stays metadata until unambiguously linked to a card.
        payload["card_name"] = card_name
    names = card_names_by_last4(
        statement.bank_id, document.page_text or (document.text,)
    )
    if names:
        payload["card_names"] = names
        if len(names) == 1 and "card_name" not in payload:
            payload["card_name"] = next(iter(names.values()))
    return statement, payload


MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 30
MAX_TEXT_CHARACTERS = 2_000_000


def validate_pdf_resources(size=None, pages=None, characters=None):
    if (
        (size is not None and size > MAX_PDF_BYTES)
        or (pages is not None and not 0 < pages <= MAX_PDF_PAGES)
        or (characters is not None and characters > MAX_TEXT_CHARACTERS)
    ):
        raise ValueError("pdf_resource_limit")
