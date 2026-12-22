"""Check every production parser through the JSON/storage boundary, using fake data."""

import json
from dataclasses import fields, replace
from decimal import Decimal
from pathlib import Path

import pytest

# Reuse the existing synthetic layout builders, never private research samples.
from test_ctbc import fixture, recognized
from test_dbs import document as dbs_document

from twbill.banks.documents import assess_document
from twbill.banks.registry import default_registry
from twbill.banks.statement_pages import statement_document
from twbill.core import parse_document
from twbill.ctbc_layout import finish_plan, native_plan
from twbill.models import OCRTransactionRow, PDFDocument

ROOT = Path(__file__).parents[1]
FIRST = (ROOT / "tests/fixtures/first-statement.txt").read_text()
CATHAY = (ROOT / "tests/fixtures/cathay-statement.txt").read_text()
CASES = json.loads((ROOT / "tests/fixtures/pdf-layouts/cases.json").read_text())
SLIP = """信用卡繳款聯
繳款帳號 ****1234
□新臺幣應繳總額
$99999元
□新臺幣最低應繳
$9999元
帳單結帳日：115/01/01
本期新增點數：9999
"""


def documents():
    result = []
    for case in CASES:
        pages = tuple(case["pages"])
        result.append(PDFDocument("\n".join(pages), len(pages), "synthetic", pages))
    for text in (FIRST, CATHAY):
        result.append(PDFDocument(text, 1, "synthetic", (text,)))
    result.append(dbs_document())
    native, sizes = fixture()
    plan = native_plan(native, sizes)
    normalized = finish_plan(plan, recognized(plan))
    rows = tuple(
        OCRTransactionRow(
            **{
                f.name: (Decimal(row[f.name]) if f.name == "amount" else row[f.name])
                for f in fields(OCRTransactionRow)
                if f.name in row
            }
        )
        for row in normalized["rows"]
    )
    result.append(PDFDocument(normalized["text"], 2, "synthetic", (normalized["text"], ""), rows))
    return result


DOCUMENTS = documents()
IDS = [default_registry().find(d).bank_id for d in DOCUMENTS]


def test_contract_covers_every_registered_bank():
    assert set(IDS) == default_registry().supported_bank_ids


@pytest.mark.parametrize("document", DOCUMENTS, ids=IDS)
def test_slip_is_never_needed_and_cannot_change_statement_fields(document):
    before, _ = parse_document(document)
    pages = (*document.page_text, SLIP)
    after, _ = parse_document(
        replace(document, text="\n".join(pages), pages=len(pages), page_text=pages)
    )
    assert before == after
    assert statement_document(replace(document, text=SLIP, page_text=(SLIP,))).text == ""






def test_standalone_slip_is_skipped_for_any_bank():
    for name in ("玉山", "聯邦", "滙豐", "台新", "中國信託", "星展", "第一銀行", "國泰世華"):
        text = name + "\n" + SLIP
        assert assess_document(PDFDocument(text, 1, "synthetic")).kind == "payment_slip"


def test_cathay_does_not_require_or_read_its_embedded_slip():
    parser = default_registry()
    text = CATHAY.split("□")[0]
    document = PDFDocument(text, 1, "synthetic", (text,))
    baseline, _ = parse_document(document, registry=parser)
    corrupt_slip = "\n□ 新臺幣應繳總額\n$999999元\n□ 新臺幣最低應繳\n$9999元"
    modified, _ = parse_document(
        replace(document, text=text + corrupt_slip, page_text=(text + corrupt_slip,))
    )
    assert baseline == modified
    assert baseline.reconciliation_status == "passed"


def test_native_page_numbers_survive_excluded_slip_between_summary_and_ledger():
    first, ledger = FIRST.split("消費日\n", 1)
    pages = (first, SLIP, "消費日\n" + ledger)
    statement, _ = parse_document(PDFDocument("\n".join(pages), 3, "synthetic", pages))
    assert all(tx.source_page == 3 for tx in statement.transactions)


@pytest.mark.parametrize("bank", ["esun", "ubot"])
def test_each_card_keeps_its_own_transactions(bank):
    original = DOCUMENTS[IDS.index(bank)]
    pages = list(original.page_text)
    if bank == "esun":
        pages[2] = pages[2].replace("09/07", "卡號：1234-XXXX-XXXX-4321\n09/07")
        first_card = "5678"
    else:
        pages[2] = pages[2].replace("10/04", "聯邦卡－附卡 4321\n10/04")
        first_card = "1357"
    document = replace(original, text="\n".join(pages), page_text=tuple(pages))
    statement, _ = parse_document(document)
    assert statement.card_last4 is None
    assert statement.transactions[0].card_last4 == first_card
    assert statement.transactions[-1].card_last4 == "4321"


@pytest.mark.parametrize(
    "text",
    [
        "本期新增點數：70\n本期新增點數：71",
        "帳單結帳日：115/09/30\n帳單結帳日：115/09/29",
    ],
)
def test_ambiguous_optional_values_fail_instead_of_overwriting(text):
    document = DOCUMENTS[IDS.index("first")]
    pages = (document.text + "\n" + text,)
    with pytest.raises(ValueError, match="ambiguous|disagree"):
        parse_document(replace(document, text=pages[0], page_text=pages))


def test_statement_with_own_payment_form_is_not_skipped():
    from test_import_document_kinds import ZERO_SUMMARY

    text = ZERO_SUMMARY + SLIP
    assert assess_document(PDFDocument(text, 1, "synthetic")).kind != "payment_slip"


