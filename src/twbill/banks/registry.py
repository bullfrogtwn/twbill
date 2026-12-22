"""Parser registry and parser selection."""

from twbill.banks.base import StatementParser
from twbill.banks.cathay import CathayParser
from twbill.banks.ctbc import CtbcParser
from twbill.banks.dbs import DbsParser
from twbill.banks.demo import DemoBankParser
from twbill.banks.esun import EsunParser
from twbill.banks.first import FirstParser
from twbill.banks.generic import GenericParser
from twbill.banks.hsbc import HsbcParser
from twbill.banks.taishin import TaishinParser
from twbill.banks.ubot import UbotParser
from twbill.models import PDFDocument


class ParserRegistry:
    def __init__(self) -> None:
        self._parsers: list[StatementParser] = []

    def register(self, parser: StatementParser) -> None:
        self._parsers.append(parser)

    @property
    def supported_bank_ids(self) -> frozenset[str]:
        """Banks with dedicated parsers; generic and synthetic parsers are excluded."""
        return frozenset(
            parser.bank_id for parser in self._parsers if parser.bank_id not in {"generic", "demo"}
        )

    def match_mail_filter(self, subject: str, sender: str = "") -> str | None:
        """Return the unique parser whose bank mail filter matches the headers."""
        matches = {
            parser.bank_id
            for parser in self._parsers
            if parser.bank_id not in {"generic", "demo"} and parser.matches_mail(subject, sender)
        }
        return next(iter(matches)) if len(matches) == 1 else None

    @property
    def mail_filter_terms_by_bank(self) -> dict[str, tuple[str, ...]]:
        return {
            parser.bank_id: parser.mail_filter_terms
            for parser in self._parsers
            if parser.bank_id not in {"generic", "demo"} and parser.mail_filter_terms
        }

    def find(self, document: PDFDocument) -> StatementParser:
        for parser in self._parsers:
            if parser.detect(document):
                return parser
        raise LookupError("unsupported_bank")


def default_registry() -> ParserRegistry:
    registry = ParserRegistry()
    registry.register(DemoBankParser())
    registry.register(EsunParser())
    registry.register(UbotParser())
    registry.register(HsbcParser())
    registry.register(TaishinParser())
    registry.register(CtbcParser())
    registry.register(DbsParser())
    registry.register(FirstParser())
    registry.register(CathayParser())
    registry.register(GenericParser())
    return registry
