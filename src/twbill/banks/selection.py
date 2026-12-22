"""Explicit import selection, checked before OCR and before transaction parsing."""

from twbill.banks.registry import default_registry
from twbill.models import PDFDocument


def selected_bank_ids(value: str | None) -> frozenset[str]:
    supported = default_registry().supported_bank_ids
    if value is None:
        return supported
    selected = frozenset(part.strip().casefold() for part in value.split(",") if part.strip())
    if not selected <= supported:
        raise ValueError("enabled_banks_invalid")
    return selected


def bank_settings_catalog() -> list[dict[str, object]]:
    from twbill.core import BANK_NAMES

    supported = default_registry().supported_bank_ids
    return [
        dict(
            bank_id=bank,
            name=BANK_NAMES.get(bank, bank),
            available=bank in supported,
            password_env=f"BANK_{bank.upper()}_PDF_PASSWORD",
        )
        for bank in sorted(supported | {"dbs"})
    ]


def import_bank_decision(pages: tuple[str, ...], selection: str | None) -> dict[str, object]:
    selected = selected_bank_ids(selection)
    if not selected:
        return dict(bank_id=None, allowed=False, reason="bank_not_selected")
    document = PDFDocument("\n".join(pages), len(pages), "identification", pages)
    try:
        bank = default_registry().find(document).bank_id
    except LookupError:
        # Type3 CTBC labels have no Unicode mapping; OCR validates the layout later.
        bank = "ctbc" if "ctbc.tw" in document.text.casefold() else None
    if bank is None:
        return dict(bank_id=None, allowed=False, reason="unsupported_bank")
    allowed = bank in selected
    return dict(bank_id=bank, allowed=allowed, reason="" if allowed else "bank_not_selected")


def ensure_selected(document: PDFDocument, selection: str) -> None:
    """Recheck the actual normalized PDF bank before its parser reads any details."""
    selected = selected_bank_ids(selection)
    if not selected:
        raise ValueError("bank_not_selected")
    parser = default_registry().find(document)
    if parser.bank_id not in selected:
        raise ValueError("bank_not_selected")
