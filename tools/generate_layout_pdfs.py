"""Build synthetic Chinese PDFs with embedded fonts and explicit Unicode mappings.

Run from the repository with: .venv/bin/python tools/generate_layout_pdfs.py
These are test assets with made-up content, never real customer statements.
"""

import argparse
import json
from pathlib import Path

import pymupdf


def apply_unicode_mapping(document, typeface, text):
    # Emit explicit mappings so fixtures are portable across PDF engines,
    # including readers that do not support MuPDF's compact CMap ranges.
    for page in document:
        font_xref = page.get_fonts()[0][0]
        mapping_xref = int(document.xref_get_key(font_xref, "ToUnicode")[1].split()[0])
        entries = sorted(
            {
                f"<{typeface.has_glyph(ord(char)):04X}> <{char.encode('utf-16-be').hex().upper()}>"
                for char in text
                if char != "\n"
            }
        )
        cmap = "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        cmap += "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        cmap += "/CMapName /SyntheticUnicode def\n/CMapType 2 def\n"
        cmap += "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        for offset in range(0, len(entries), 100):
            group = entries[offset : offset + 100]
            cmap += f"{len(group)} beginbfchar\n" + "\n".join(group) + "\nendbfchar\n"
        cmap += "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
        document.update_stream(mapping_xref, cmap.encode("ascii"))


root = Path(__file__).resolve().parents[1] / "tests/fixtures/pdf-layouts"
arguments = argparse.ArgumentParser(description=__doc__)
arguments.add_argument("--bank", action="append", help="Regenerate only the selected bank assets")
selected = arguments.parse_args().bank
typeface = pymupdf.Font("cjk")
font = typeface.buffer
cases = json.loads((root / "cases.json").read_text())
cases += json.loads((root / "native-bank-cases.json").read_text())
for case in cases:
    if selected and case["bank"] not in selected:
        continue
    with pymupdf.open() as document:
        for text in case["pages"]:
            page = document.new_page()
            page.insert_font(fontname="embeddedCjk", fontbuffer=font)
            page.insert_text((40, 50), text, fontsize=8, fontname="embeddedCjk")
        document.subset_fonts()
        apply_unicode_mapping(document, typeface, "\n".join(case["pages"]))
        document.save(root / f"{case['bank']}.pdf", garbage=4, deflate=True)

if selected and "hsbc" not in selected:
    raise SystemExit(0)

# Positioned ledger columns exercise the exact PDFBox → bundled Chinese OCR path.
summary = "HSBC Credit Card Statement\n繳款截止日 115/10/27\n本期應繳總額 100\n最低應繳金額 10"
with pymupdf.open() as document:
    page = document.new_page()
    page.insert_font(fontname="embeddedCjk", fontbuffer=font)
    page.insert_text((40, 50), summary, fontsize=10, fontname="embeddedCjk")
    page = document.new_page()
    page.insert_font(fontname="embeddedCjk", fontbuffer=font)
    columns = [(40, "10/01", 10), (90, "10/02", 10), (155, "測試商店", 16), (515, "100", 10)]
    for x, text, size in columns:
        page.insert_text((x, 100), text, fontsize=size, fontname="embeddedCjk")
    document.subset_fonts()
    apply_unicode_mapping(document, typeface, summary + "\n" + "\n".join(c[1] for c in columns))
    document.save(root / "hsbc-ocr.pdf", garbage=4, deflate=True)
