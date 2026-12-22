"""Synthetic test helpers."""

import pytest


@pytest.fixture
def demo_pdf() -> bytes:
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    page = document.new_page()
    page.insert_text(
        (72, 72),
        "DEMO BANK STATEMENT\nSTATEMENT DATE: 2026-09-30\nDUE DATE: 2026-10-20\n"
        "TOTAL: 18520\nTX|2026-09-01|SYNTHETIC SHOP|1200|TWD",
    )
    return document.tobytes()


@pytest.fixture
def encrypted_pdf() -> bytes:
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    document.new_page().insert_text((72, 72), "DEMO BANK STATEMENT\nTOTAL: 100")
    return document.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="secret")


@pytest.fixture
def encrypted_ubot_pdf() -> bytes:
    fitz = pytest.importorskip("fitz")
    document = fitz.open()
    first = document.new_page()
    first.insert_text(
        (72, 72),
        "聯邦銀行\n以下為您09月份之信用卡消費帳單：\n2,068\n1,000\n115/10/12\n115/09/27",
        fontname="china-t",
        fontsize=10,
    )
    second = document.new_page()
    second.insert_text(
        (72, 72),
        "入帳日\n消費日\n消費明細\n上期金額\n0\n上期付款金額已收到，謝謝！\n0\n"
        "聯邦綠卡虛擬御璽卡－正卡 1357\n09/27\n09/25 SYNTHETIC SHOP\nTW\n2,068\n"
        "總計\n2,068",
        fontname="china-t",
        fontsize=10,
    )
    return document.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="secret")
