"""The command line and library entry points on the synthetic layout PDFs."""

import csv
import io
import json
from pathlib import Path

import pytest

from twbill import StatementError, parse_pdf, parse_pdf_bytes, supported_banks
from twbill.cli import main

LAYOUTS = Path(__file__).parent / "fixtures/pdf-layouts"


def test_supported_banks_lists_every_dedicated_parser():
    assert set(supported_banks()) == {
        "cathay",
        "ctbc",
        "dbs",
        "esun",
        "first",
        "hsbc",
        "taishin",
        "ubot",
    }


@pytest.mark.parametrize("bank", ["cathay", "esun", "first", "hsbc", "taishin", "ubot"])
def test_layout_pdfs_parse_through_the_public_api(bank):
    result = parse_pdf(LAYOUTS / f"{bank}.pdf", ocr=False)
    assert result.statement.bank_id == bank
    assert result.data["bank_name"] == supported_banks()[bank]
    assert result.statement.transactions
    assert "ocr_evidence" not in result.data


def test_json_output_for_one_file(capsys):
    assert main(["parse", str(LAYOUTS / "ubot.pdf"), "--no-ocr"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["bank_id"] == "ubot" and data["total_due"] == "124"
    assert [tx["amount"] for tx in data["transactions"]][-1] == "34"


def test_csv_output_has_one_row_per_transaction(tmp_path):
    out = tmp_path / "tx.csv"
    files = [str(LAYOUTS / "ubot.pdf"), str(LAYOUTS / "esun.pdf")]
    assert main(["parse", *files, "--no-ocr", "-f", "csv", "-o", str(out)]) == 0
    rows = list(csv.DictReader(io.StringIO(out.read_text())))
    assert {r["bank_id"] for r in rows} == {"ubot", "esun"}
    assert all(r["amount"] and r["file"] for r in rows)


def test_table_output_is_readable(capsys):
    assert main(["parse", str(LAYOUTS / "taishin.pdf"), "--no-ocr", "-f", "table"]) == 0
    out = capsys.readouterr().out
    assert "台新銀行" in out and "應繳 TWD 300" in out


def test_password_errors_are_distinguished(encrypted_pdf, tmp_path, capsys):
    with pytest.raises(StatementError) as missing:
        parse_pdf_bytes(encrypted_pdf)
    assert missing.value.code == "pdf_password_missing"
    with pytest.raises(StatementError) as wrong:
        parse_pdf_bytes(encrypted_pdf, ["nope"])
    assert wrong.value.code == "pdf_password_user_invalid"
    path = tmp_path / "locked.pdf"
    path.write_bytes(encrypted_pdf)
    assert main(["parse", str(path), "-p", "nope"]) == 1
    assert "pdf_password_user_invalid" in capsys.readouterr().err


def test_correct_password_among_several_opens_the_pdf(encrypted_pdf):
    result = parse_pdf_bytes(encrypted_pdf, ["wrong", "secret"])
    assert result.statement.total_due is not None


def test_not_a_pdf_is_reported(tmp_path, capsys):
    path = tmp_path / "x.pdf"
    path.write_text("hello")
    assert main(["parse", str(path)]) == 1
    assert "invalid_pdf" in capsys.readouterr().err


def test_detect_names_the_bank(capsys):
    assert main(["detect", str(LAYOUTS / "first.pdf")]) == 0
    assert "\tfirst\t第一銀行" in capsys.readouterr().out


def test_parser_modules_import_without_the_pdf_api():
    # Embedders may ship twbill.banks without twbill.api and twbill.pdf.
    import subprocess
    import sys

    code = (
        "import sys; sys.modules['twbill.api'] = None; sys.modules['twbill.pdf'] = None\n"
        "import twbill.banks.registry, twbill.models, twbill.core, twbill.ocr_flow\n"
        "assert twbill.__version__"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
