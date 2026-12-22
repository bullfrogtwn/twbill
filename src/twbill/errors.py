"""Turn parser error codes into an explanation a person can act on."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    message: str


# (substring of the error text, stable code, message). First match wins.
_RULES = (
    ("pdf_password_user_invalid", "pdf_password_user_invalid", "你提供的 PDF 密碼不正確，請核對後再試。"),
    ("pdf_password_missing", "pdf_password_missing", "此 PDF 有加密，請用 --password 提供開啟密碼（通常是身分證字號或生日）。"),
    ("password", "pdf_password_invalid", "此 PDF 的密碼無法驗證，請提供正確的帳單密碼。"),
    ("invalid_pdf", "invalid_pdf", "這不是可讀取的 PDF 檔，可能已損壞或不是 PDF。"),
    ("supplementary_document", "supplementary_document", "這份文件是繳款單或補充文件，不是帳單本體。"),
    ("unsupported_bank", "unsupported_bank", "尚未支援這家銀行或這種帳單版面。"),
    ("unsupported_scan", "unsupported_scan", "此 PDF 沒有可讀取的文字（可能是掃描圖檔）。"),
    ("transaction_descriptions_unavailable", "ocr_required", "這家銀行的交易說明是圖片，需要本機 OCR；請不要加 --no-ocr。"),
    ("hsbc_native_rows_not_found", "layout_unsupported", "此滙豐 PDF 找不到可辨識的交易列，可能是不同版面或其他文件。"),
    ("ledger_subtotal", "statement_layout_invalid", "帳單明細的小計缺漏、重複或位置不符，請確認是完整的帳單。"),
    ("transaction_after_card_subtotal", "statement_layout_invalid", "帳單明細的小計位置不符，請確認是完整的帳單。"),
    ("transactions_not_found", "transactions_not_found", "找不到完整的交易明細。"),
    ("incomplete", "native_row_incomplete", "有交易欄位讀取不完整，請核對帳單版面。"),
    ("summary_consistency_failed", "summary_consistency_failed", "帳單摘要金額無法核對。"),
    ("pdf_page_limit_exceeded", "pdf_resource_limit", "PDF 頁數超過上限。"),
    ("pdf_resource_limit", "pdf_resource_limit", "PDF 超過大小、頁數或文字量上限。"),
    ("timeout", "processing_timeout", "處理逾時。"),
)


def describe(error: BaseException | str) -> ErrorInfo:
    text = str(error)
    for needle, code, message in _RULES:
        if needle in text:
            return ErrorInfo(code, message)
    return ErrorInfo("parse_failed", f"無法解析：{text or type(error).__name__}")
