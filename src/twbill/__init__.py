"""twbill: parsers for Taiwanese credit card statement PDFs.

from twbill import parse_pdf
result = parse_pdf("statement.pdf", passwords=["A123456789"])
print(result.statement.total_due, len(result.statement.transactions))
"""

__version__ = "0.1.0"

from twbill.api import ParseResult, StatementError, parse_pdf, parse_pdf_bytes, supported_banks

__all__ = [
    "ParseResult",
    "StatementError",
    "parse_pdf",
    "parse_pdf_bytes",
    "supported_banks",
    "__version__",
]
