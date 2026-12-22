"""Library entry points: open a statement PDF, pick the bank parser, return the statement."""

from dataclasses import dataclass
from pathlib import Path

from twbill.banks.registry import default_registry
from twbill.core import BANK_NAMES, parse_document
from twbill.errors import describe
from twbill.models import Statement


class StatementError(Exception):
    """A statement could not be parsed; ``code`` is stable, ``message`` is for people."""

    def __init__(self, code: str, message: str, cause: BaseException | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.__cause__ = cause


@dataclass(frozen=True)
class ParseResult:
    statement: Statement
    # JSON-ready statement with review status, billing period and printed card names.
    data: dict

    @property
    def requires_review(self) -> bool:
        return bool(self.data.get("requires_review"))

    @property
    def review_reasons(self) -> list[str]:
        return list(self.data.get("review_reasons", []))


def supported_banks() -> dict[str, str]:
    """Bank id → display name for every bank with a dedicated parser."""
    return {
        bank: BANK_NAMES.get(bank, bank) for bank in sorted(default_registry().supported_bank_ids)
    }


def _open(data: bytes, password: str, ocr: bool, max_pages: int, timeout_seconds: int):
    from twbill.pdf.decrypt import decrypt_and_extract

    return decrypt_and_extract(
        data,
        password,
        max_pages,
        timeout_seconds,
        esun_ocr_enabled=ocr,
        hsbc_ocr_enabled=ocr,
        ctbc_ocr_enabled=ocr,
    )


def parse_pdf_bytes(
    data: bytes,
    passwords: list[str] | tuple[str, ...] = (),
    *,
    ocr: bool = True,
    subject: str = "",
    max_pages: int = 30,
    timeout_seconds: int = 60,
) -> ParseResult:
    """Parse one statement. Each password is tried in turn (an unencrypted PDF needs none)."""
    candidates = list(dict.fromkeys(["", *passwords]))
    document = None
    for password in candidates:
        try:
            document = _open(data, password, ocr, max_pages, timeout_seconds)
            break
        except PermissionError:
            continue
        except Exception as error:
            info = describe(error)
            raise StatementError(info.code, info.message, error) from error
    if document is None:
        code = "pdf_password_user_invalid" if passwords else "pdf_password_missing"
        info = describe(code)
        raise StatementError(info.code, info.message)
    try:
        statement, payload = parse_document(document, subject)
    except Exception as error:
        info = describe(error)
        raise StatementError(info.code, info.message, error) from error
    payload["bank_name"] = BANK_NAMES.get(statement.bank_id, statement.bank_id)
    # Merchant screenshots are useful to apps that show evidence, not to a JSON export.
    payload.pop("ocr_evidence", None)
    return ParseResult(statement, payload)


def parse_pdf(
    path: str | Path, passwords: list[str] | tuple[str, ...] = (), **options
) -> ParseResult:
    return parse_pdf_bytes(Path(path).read_bytes(), passwords, **options)
