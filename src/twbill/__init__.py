"""twbill: parsers for Taiwanese credit card statement PDFs.

from twbill import parse_pdf
result = parse_pdf("statement.pdf", passwords=["A123456789"])
print(result.statement.total_due, len(result.statement.transactions))
"""

__version__ = "0.1.0"

__all__ = [
    "ParseResult",
    "StatementError",
    "parse_pdf",
    "parse_pdf_bytes",
    "supported_banks",
    "__version__",
]


def __getattr__(name):
    # Load the PDF-facing API on first use, so embedders that ship only the parser
    # modules (for example an Android app with its own PDF engine) can import
    # twbill.banks and twbill.models without it.
    if name in __all__:
        from twbill import api

        return getattr(api, name)
    raise AttributeError(f"module 'twbill' has no attribute {name!r}")
