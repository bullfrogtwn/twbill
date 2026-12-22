# Bank parser implementation guideline

> Written for [BillBot](https://github.com/bullfrogtwn/billbot), which uses twbill for all statement parsing; sections about Gmail, Android, storage and notifications apply to applications built on twbill rather than to this library.

Use this checklist when adding a bank or changing an existing layout. These rules apply to desktop ingestion, Gmail discovery, Android imports, storage, reports, and notifications. A parser is complete only after its integration and field preservation have been verified.

The current data contract is defined by [`models.py`](../src/twbill/models.py), with JSON encoding in [`codec.py`](../src/twbill/codec.py). Consult [field coverage and known limitations](parser-field-coverage.md) and [verified bank layouts](bank-parsers.md) before extending a format. If code and this guide disagree, investigate and update both; do not silently introduce a second contract.

## 1. Establish the evidence

- Use an actual, decryptable credit card statement to establish a layout. A bank name in an email, a deposit statement, or a synthetic fixture alone is insufficient evidence.
- For the current research task, use statements whose **printed billing period is in 2026**. Email receipt or forwarding dates do not establish the billing period. Keep date parsing reusable; do not hard-code the current year or reject valid historical statements in the parser.
- Inspect native text, page structure, labels, coordinates where necessary, sign conventions, card sections, summary equations, and continuation pages.
- Record the verified layout, extraction engine, statement period, and unsupported cases. Do not claim other card products, currencies, or page layouts were validated without evidence.
- Keep passwords in the protected local `.env` under `BANK_<ID>_PDF_PASSWORD`. Do not commit raw PDFs, full extracted text, personal transactions, account identifiers, credentials, or unredacted screenshots. Fixtures must use fictional data while preserving the relevant layout.
- Parser research does not itself authorize production database imports, Gmail changes, or notifications.

## 2. Respect the shared architecture

### One bank per parser module

Every production bank must have its own `src/twbill/banks/<bank_id>.py` file. Define that bank's concrete `StatementParser` subclass **in that file**, with its own `detect`, `parse`, summary rules, ledger rules, and reconciliation logic. Register the class directly from its owning module; an import alias or thin wrapper around a multi-bank parser does not satisfy this rule.

Examples:

```text
src/twbill/banks/
  first.py             # FirstParser: First Bank detection, summary, ledger, reconciliation
  cathay.py            # CathayParser: Cathay United detection, summary, ledger, reconciliation
  esun.py              # EsunParser
  ubot.py              # UbotParser
  hsbc.py              # HsbcParser
  taishin.py           # TaishinParser
  ctbc.py              # CtbcParser
  dbs.py               # DbsParser
  base.py              # StatementParser interface
  registry.py          # Imports and registers each concrete bank class
  native_text.py       # Bank-independent date/Decimal conversion and page-aware cells
  text_layout.py       # Bank-independent text-layout normalization
  fields.py            # Shared optional-field completion
  statement_pages.py   # Shared standalone-slip exclusion
```

Shared helpers may convert values, map cell offsets to physical pages, normalize supported text layouts, complete explicit optional fields, or apply systemwide slip rules. They must not select a bank, own bank-specific summary/ledger patterns, or branch on `bank_id` to execute different banks' parsing flows. Do not introduce a multi-bank parser superclass containing those rules. It is acceptable for bank modules to repeat a short orchestration sequence when that keeps ownership explicit.

For a new bank, add `tests/test_<bank_id>.py` for bank-specific cases and fictional fixtures under `tests/fixtures/`. Shared integration/contract tests remain separate. Keep parser IDs, versions, payload fields, and selection behavior stable during a structural refactor; bump the parser version if extraction semantics change. `test_registered_parsers_have_independent_bank_modules` verifies module ownership for every registered production bank.


| Component | Responsibility |
| --- | --- |
| `mail/bank_mail.py` | Bank hints and email document-kind classification; not authentication |
| `mail/filters.py` | Source, recipient, subject, and authentication eligibility |
| `mail/bank_mail.py`、`mail/sync.py` | Shared subject terms, bank/date discovery and latest-period selection |
| `banks/documents.py` | Attachment assessment before transaction parsing |
| `banks/statement_pages.py` | Exclusion of content-confirmed standalone payment slips |
| `banks/<bank_id>.py` | Verified summary and ledger extraction, validation, reconciliation |
| `banks/native_text.py`, `banks/text_layout.py` | Bank-independent conversion, cell locations, and layout utilities |
| `banks/fields.py` | Explicitly labeled optional dates, points, and installment completion |
| `core.parse_document` | Shared orchestration, billing-period provenance, payload and review state |
| `codec.py`, `storage/` | Exact JSON values, idempotent and atomic persistence |
| `android_bridge.py` | Android access to the same Python logic |

Keep bank parsers deterministic and platform independent: no network calls, Gmail access, file downloads, environment reads, database writes, notification delivery, or desktop-only OCR imports. Adapters supply decrypted `PDFDocument` data and any validated `OCRTransactionRow` values.

At the start of each dedicated parser's `parse`, call `statement_document(document)` **before detection and extraction**. Validate the cleaned document. Return `complete_fields(statement, document)` after constructing and validating the bank-specific `Statement`. This preserves the shared optional-field rules and rejects conflicting explicit values.

`detect` must require bank-specific PDF evidence and statement structure. It must reject marketing materials and other financial products. Do not register a broad detector that captures another bank's statement. Unsupported layouts must fail explicitly rather than falling back to invented values; the production core rejects the generic parser.

## 3. Exclude payment slips everywhere

- Use `is_payment_slip` and `statement_document`; extend their shared rules when new content evidence warrants it. Avoid separate per-bank or Android-only exclusion rules.
- Standalone slips are assessed for exclusion only. Do not extract their payment amounts, minimum payments, dates, account numbers, or transactions into a statement. Do not require them for reconciliation.
- Exclusion blanks the relevant `page_text` entries and removes their OCR rows. Preserve the original physical page numbers and `PDFDocument.pages`; do not compact the page sequence.
- Skip confirmed slips before transaction OCR on desktop and Android. If adding a new OCR adapter, apply the same exclusion there.
- If a page contains both a statement and a payment form, retain the page and parse only its main summary and ledger. Never delete actual summary or transaction data because payment instructions appear nearby.
- Known standalone attachment names (`TSB_PaymentSlip_YYYYMM.pdf`) are excluded before PDF decryption/OCR using the shared `is_payment_slip_attachment` rule. They need no manual review or hash configuration. Other filenames, page counts, blank pages and unreadable scans must not cause unrelated statements to be discarded.
- A genuine summary-only statement is not a payment slip. If its layout is explicitly supported, retain it with the appropriate review state; do not claim complete ledger reconciliation.

## 4. Populate the complete system contract

Every model field must survive parser → JSON → storage → reports/Android. Nullable fields remain present with `null`; an unknown value is different from zero. A missing value essential to the bank's verified layout must stop parsing rather than produce a partial success.

| Statement fields | Required handling |
| --- | --- |
| `bank_id`, `parser_version` | Stable lowercase bank ID and explicit parser version. Increment the version when extraction semantics change. |
| `statement_date` | Confirmed main-statement closing/statement date. Never use today's date, email receipt date, or a payment-slip date. |
| `billing_period_start`, `billing_period_end` | Printed, verified period boundaries. Leave an unavailable start date null; do not use the first transaction as the period start. |
| `payment_due_date` | Main-statement due date. Permit null only under an explicitly supported condition, such as verified no-payment wording with a nonpositive balance. |
| `total_due`, `minimum_due`, `currency` | Main-statement summary and its settlement currency. Validate signs, minimum bounds, and any no-payment conditions. A minimum may be null only if the supported layout permits it. |
| `card_last4` | One unambiguous statement card. For multiple cards, leave statement-level card null and retain per-row cards. Never store a full card number. |
| `transactions` | All supported financial rows, including applicable payments, credits, refunds, fees, and installment charges. Reject malformed dated rows; never silently omit them. |
| `parse_status`, `reconciliation_status` | Use the status rules below and the shared review logic. |
| `points_earned`, `points_balance`, `points_expired` | Explicitly identified reward counts only. Preserve zero. Do not infer points from money, cashback, unlabeled numeric sequences, or another period's future expiry notice. Document the exact supported meaning of each label. |

| Transaction fields | Required handling |
| --- | --- |
| `transaction_date`, `posting_date` | Parse the bank's actual column order. Convert ROC years and handle December/January correctly. If a supported payment row prints only one date, populate only the known date field. |
| `merchant` | Preserve the transaction description, apply the shared redaction rules as needed, and clearly mark unavailable OCR descriptions for review. |
| `amount`, `currency` | Signed amount in the verified settlement column. Use `Decimal` from strings; never binary floats. |
| `card_last4` | Track the active card section across pages. Do not assign the first card in the PDF to every transaction. |
| `installment_info` | Preserve explicit plan/current-period information. Charge only the current installment amount, not the purchase total or remaining balance. |
| `description` | Relevant source/provenance or review details, including OCR confidence when applicable; otherwise null. |
| `source_page` | Original physical PDF page number, including when intervening slips are excluded. |

Raw foreign-currency amounts and merchant country are not currently separate model fields. Do not squeeze them into `amount` or change its currency semantics. If a new feature requires new fields, update the model, codec, database migrations, repository, Android storage/interface, reports, and contract tests together.

The core adds `source_sha256`, `period`, `period_source`, `period_review_required`, `requires_review`, and `review_reasons`. Do not construct a competing payload or bypass `parse_document`. A billing month inferred only from the email subject must retain its review provenance.

## 5. Validate dates, money, and reconciliation

- Parse only confirmed labels or a complete, verified positional layout. Reject missing, conflicting, duplicated, or ambiguous required fields.
- Preserve native date and amount evidence. OCR must not overwrite available native numbers.
- Use independent checks wherever printed evidence permits: summary arithmetic, prior balance plus ledger movements, payment subtotals, and per-card subtotals. Define each equation using the bank's own sign convention.
- Do not force the sum of purchases to equal the amount due; prior balances, repayments, credits, interest, and fees may explain the difference.
- Validate the complete ledger before returning it. Unsupported foreign-currency structures, incomplete rows, missing card sections where required, or unfamiliar continuations must fail explicitly.
- Prefer shared `text_layout.py` helpers for supported horizontal cells, repeated headers, and continuation footers. Test both vertical and horizontal extraction; avoid globally splitting merchant text or treating page counters as dates.

| Condition | Result |
| --- | --- |
| Valid fields and all implemented independent checks pass | `parsed` / `passed`, unless a bank-specific review rule still applies |
| Fields parsed but reconciliation fails | `manual_review` / `failed` |
| Supported layout has no implemented independent reconciliation | `not_checked`; shared review logic must require confirmation |
| Required evidence missing, ambiguous, or unsupported | Raise a stable, non-sensitive error; do not return incomplete success |
| Confirmed standalone slip | Shared adapter records/skips the supplement; no statement or notification |

Keep `requires_review`, `review_reasons`, and notification decisions in the shared core. Do not send a success notification for a review-required result. All banks share `reconciliation_outcome()`: reconciled arithmetic is `parsed`, otherwise `manual_review`.

## 6. Integrate email, settings, and Android

Complete all applicable entries:

- Register the dedicated parser in `banks/registry.py` before `GenericParser`, importing it directly from `banks/<bank_id>.py`.
- Add the display name to `report_rendering.BANK_NAMES`.
- Add verified bank names/domain hints to `mail/bank_mail.BANK_HINTS`; test original and forwarded subjects, including dates between “credit card” and “statement”.
- Confirm `identify_bank_mail`, `infer_terms`, and PDF-backed `identify_statement_bank` can recognize the bank. A supported PDF must be discoverable even when the optional transaction OCR is disabled, except formats that inherently require enabled layout OCR.
- Test credit card statements separately from card notifications, deposit statements, securities statements, and promotions. Do not weaken source authentication or configured sender/recipient restrictions.
- Add `BANK_<ID>_PDF_PASSWORD` to `.env.example`. Confirm the shared settings catalog exposes the bank, password name, and availability and Android's environment import accepts it. Add a localized password label in `EnvTransferCard.kt` where applicable.
- Use the shared bank selection and Python bridge; do not create a separate Kotlin parser, bank list, reconciliation rule, or schema.
- For OCR, keep planning and validation platform independent. Desktop (pymupdf) and Android (PDFBox) differ only in the PDF reader and the model runner; both run the shared PP-OCRv5 pipeline in billbot/ppocr.py. Apply time/resource limits and preserve confidence/provenance.
- Any new error requiring user action should have a safe, useful `core.classify_error` mapping. Do not expose PDF contents, passwords, or complete financial rows in errors/logs.

## 7. Required verification

Create fictional fixtures for the supported layout and cover:

1. Independent `banks/<bank_id>.py` module ownership, normal summary and every supported transaction column; explicit zero and absent optional fields.
2. Payments, refunds, negative balances, prior unpaid amounts, installments, fees/interest as applicable, and reconciliation mismatches.
3. ROC/Gregorian dates, year boundaries, malformed dates, and ambiguous summary/point values.
4. Multiple cards, continued pages, repeated headers, horizontal cells, and source-page preservation where supported. Explicit rejection tests for unimplemented structures.
5. Standalone slips, main statements with embedded forms, missing slips, and changed slip amounts. Adding or removing an independent slip must not change the statement result or trigger transaction OCR for the slip.
6. Missing/malformed ledger fields; ensure no financial row is silently dropped.
7. Email hints, stable filter terms, PDF-based discovery, selection/settings, different attachments, and unsupported/marketing PDFs.
8. Every `Statement` and `Transaction` field through codec and SQLite, including exact decimal strings, null versus zero, duplicate-message/attachment handling, atomic rollback, and review/notification behavior.
9. Android bridge parity and real PDF-engine/OCR checks when claiming Android support. Shared Python tests alone do not validate actual PDFBox/ML Kit output.

Add the bank's fictional document to `tests/test_parser_contract.py`. Its registry-coverage assertion intentionally fails if a production parser lacks a contract fixture. Extend the shared Android PDF-layout assets when supporting another extraction engine; never place customer PDFs there.

Run from the project root:

```bash
.venv/bin/pytest
.venv/bin/ruff check .
git diff --check
```

When Android code/assets change and the required JDK/SDK are available, also run the relevant build/unit tests; validate PDFBox/ML Kit changes on a device or emulator:

```bash
cd android
./gradlew assembleDebug testDebugUnitTest
./gradlew connectedDebugAndroidTest
```

Recheck the actual authorized local sample and report only its period, row count, parse status, and reconciliation result. Update the verified-layout notes and field-coverage documentation. State unavailable tools, untested platforms, and unsupported layouts explicitly. Do not describe an untested format or a parser blocked on decryption as complete.
