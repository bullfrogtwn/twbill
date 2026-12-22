"""The desktop reader and the Android app must differ only in the OCR engine and the PDF library.

If they differ anywhere else, an edit broke it. These checks pin the places that drifted before:
which OCR steps a document gets, the features each side has, and the settings that switch them on.
"""

import re
from pathlib import Path

import pytest

from twbill.esun_layout import summary_finish, summary_plan
from twbill.ocr import OCR_STEPS, ocr_steps

ROOT = Path(__file__).resolve().parents[1]
FLOW = (ROOT / "src/twbill/ocr_flow.py").read_text("utf-8")
EXTRACT = (ROOT / "src/twbill/pdf/extract.py").read_text("utf-8")

HSBC = "HSBC Credit Card Statement"


@pytest.mark.parametrize(
    ("text", "flags", "expected"),
    [
        ("玉山銀行信用卡帳單", dict(esun=True, ctbc=True, hsbc=True), ["esun_summary"]),
        ("玉山銀行信用卡帳單", dict(esun=False, ctbc=True, hsbc=True), []),
        ("www.ctbc.tw 信用卡", dict(esun=True, ctbc=True, hsbc=True), ["ctbc"]),
        ("www.ctbc.tw 中國信託", dict(esun=True, ctbc=True, hsbc=True), []),
        (HSBC, dict(esun=True, ctbc=True, hsbc=True), ["hsbc"]),
        (HSBC, dict(esun=True, ctbc=True, hsbc=False), []),
        # HSBC's other products are not credit card statements and get no OCR.
        ("HSBC Premier Statement", dict(esun=True, ctbc=True, hsbc=True), []),
        ("hsbc  CREDIT\nCARD", dict(esun=True, ctbc=True, hsbc=True), ["hsbc"]),
        ("某銀行信用卡帳單", dict(esun=True, ctbc=True, hsbc=True), []),
    ],
)
def test_the_shared_core_decides_which_ocr_steps_a_document_gets(text, flags, expected):
    assert ocr_steps(text, **flags) == expected
    assert set(expected) <= set(OCR_STEPS)








def test_ocr_orchestration_exists_only_in_the_shared_flow():
    for path in (ROOT / "src/twbill").rglob("*.py"):
        if path.name in ("ocr.py", "ocr_flow.py"):
            continue
        source = path.read_text("utf-8")
        for call in ("page_plan(", "assign_cards(", "recognize_row(", "choose_result("):
            assert call not in source, f"{path.name} orchestrates OCR itself via {call}"


def _methods(kind):
    start = FLOW.index(f"class Json{kind}")
    end = FLOW.find("\nclass ", start + 1)
    return set(re.findall(r"self\._t\.(\w+)\(", FLOW[start : end if end > 0 else None]))






def test_one_flow_gives_the_same_rows_through_either_adapter():
    import base64
    import json as _json
    import struct

    import pymupdf

    from twbill.ocr_flow import run_ocr, run_ocr_json
    from twbill.pdf.pymupdf_ocr import PymupdfReader, make_recognizer

    with pymupdf.open() as document:
        header = document.new_page(width=601.2, height=1008)
        header.insert_text((40, 40), HSBC + "\n2026/01/27 2026/01/09", fontsize=10)
        page = document.new_page(width=601.2, height=1008)
        for y, tx, posting, amount, name in [
            (80, "12/30", "01/02", "-100", "PAYMENT THANK YOU"),
            (105, "01/03", "01/05", "150", "SYNTHETIC SHOP"),
        ]:
            page.insert_text((45.4, y), tx, fontname="cour", fontsize=8)
            page.insert_text((96.5, y), posting, fontname="cour", fontsize=8)
            page.insert_text((548, y), amount, fontname="cour", fontsize=8)
            page.insert_text((140, y), name, fontsize=9)
        reader = PymupdfReader(document)
        desktop = run_ocr(reader, make_recognizer(reader), hsbc=True)

        class JavaReader:
            """What the Kotlin reader exposes: JSON strings and byte arrays only."""

            pageCount = lambda self: reader.page_count  # noqa: E731
            text = lambda self, p: reader.text(p)  # noqa: E731
            wordsJson = lambda self, p: _json.dumps(reader.words(p))  # noqa: E731
            sizeJson = lambda self, p: _json.dumps(reader.size(p))  # noqa: E731
            merchantImagesJson = lambda self, p: _json.dumps(reader.merchant_images(p))  # noqa: E731

            def render(self, p, clip, dpi):
                width, height, data = reader.render(p, _json.loads(clip), dpi)
                return base64.b64encode(struct.pack(">II", width, height) + data).decode()

            def imagePixels(self, p, index):
                width, height, data = reader.image_pixels(p, index)
                return base64.b64encode(struct.pack(">II", width, height) + data).decode()

        class JavaPort:
            def __init__(self):
                from twbill.ocr_port_onnx import OnnxPort

                self._port, self._shape = OnnxPort(), []

            def load(self, name, model):
                assert model

            def run(self, name, image, shape, size):
                output, self._shape = self._port.run(
                    name, bytes(image), _json.loads(shape), _json.loads(size)
                )
                return base64.b64encode(output).decode()

            def outputShape(self):  # noqa: N802
                return _json.dumps(self._shape)

        class Sink:
            def note(self, message, level):
                pass

        android = _json.loads(run_ocr_json(JavaReader(), JavaPort(), Sink(), True))
    assert desktop.rows
    assert android["pages"] == list(desktop.pages)
    assert [r["merchant"] for r in android["rows"]] == [r.merchant for r in desktop.rows]
    assert [r["amount"] for r in android["rows"]] == [str(r.amount) for r in desktop.rows]
    assert len(android["evidence"]) == len(desktop.evidence) == len(desktop.rows)






def test_the_esun_summary_logic_is_the_same_function_on_both_sides():
    plan = summary_plan(600, 840)
    clip = plan["clip"]
    assert plan["dpi"] == 300 and clip[0] < clip[2] and clip[1] < clip[3]
    y = (clip[1] + clip[3]) / 2
    native = [[220, y - 5, 260, y + 5, "115/09/21"]]
    words = [
        {"text": "帳單結帳日", "x": 30, "y": y, "confidence": 90},
        {"text": "115/09/21", "x": 220, "y": y, "confidence": 90},
    ]
    assert summary_finish(words, native, clip) == "帳單結帳日：115/09/21"
    # Not on the PDF's own text row, or read with low confidence: nothing.
    assert summary_finish(words, [[220, y + 50, 260, y + 60, "115/09/21"]], clip) == ""
    assert summary_finish([dict(words[0]), dict(words[1], confidence=40)], native, clip) == ""




def _imports(path):
    import ast

    found = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
    return {name for name in found if name.split(".")[0] == "twbill"}




