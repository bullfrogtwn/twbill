"""Statement parser interface."""

from abc import ABC, abstractmethod

from twbill.models import PDFDocument, Statement


class StatementParser(ABC):
    bank_id: str
    version: str = "1"
    mail_filter_terms: tuple[str, ...] = ()

    def matches_mail(self, subject: str, sender: str = "") -> bool:
        """Match the bank's configured sender/subject identifiers before PDF fetch."""
        import unicodedata

        def key(value: str) -> str:
            return "".join(unicodedata.normalize("NFKC", value).casefold().split())

        subject_key, sender_key = key(subject or ""), key(sender or "")
        return any(
            key(term) in subject_key or key(term) in sender_key
            for term in self.mail_filter_terms
            if term
        )

    @abstractmethod
    def detect(self, document: PDFDocument) -> bool:
        """Return true when this parser recognizes the document."""

    @abstractmethod
    def parse(self, document: PDFDocument) -> Statement:
        """Parse a recognized document into normalized statement data."""
