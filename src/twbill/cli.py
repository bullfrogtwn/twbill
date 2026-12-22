"""Command line: twbill parse / banks / detect."""

import argparse
import csv
import json
import os
import sys
from pathlib import Path

from twbill import __version__
from twbill.api import StatementError, parse_pdf_bytes, supported_banks

CSV_FIELDS = (
    "file",
    "bank_id",
    "statement_date",
    "payment_due_date",
    "card_last4",
    "transaction_date",
    "posting_date",
    "merchant",
    "amount",
    "currency",
    "installment_info",
)


def _passwords(args) -> list[str]:
    found = list(args.password or [])
    if args.password_file:
        found += [
            line.strip()
            for line in Path(args.password_file).read_text().splitlines()
            if line.strip()
        ]
    env = os.environ.get("TWBILL_PASSWORD")
    if env:
        found.append(env)
    return found


_CHECK = {"passed": "通過", "failed": "不符", "not_checked": "未核對"}


def _money(value) -> str:
    return f"{float(value):,.0f}" if value is not None else "—"


def _table(path: Path, data: dict) -> str:
    check = data["reconciliation_status"]
    due = data.get("payment_due_date") or (
        "無需繳款" if float(data["total_due"]) <= 0 else "未辨識"
    )
    lines = [
        f"{path.name}  {data['bank_name']}  帳單日 {data.get('statement_date') or '未辨識'}",
        f"  應繳 {data['currency']} {_money(data['total_due'])}"
        f"  最低 {_money(data.get('minimum_due'))}  繳款截止 {due}",
        f"  金額核對：{_CHECK.get(check, check)}  "
        + (
            "需人工確認：" + "；".join(data["review_reasons"])
            if data["requires_review"]
            else "不需確認"
        ),
    ]
    for tx in data["transactions"]:
        lines.append(
            f"  {tx.get('transaction_date') or '':10}  {tx.get('card_last4') or '':4}  "
            f"{float(tx['amount']):>12,.0f}  {tx['merchant']}"
        )
    return "\n".join(lines)


def _parse(args) -> int:
    passwords = _passwords(args)
    results, failed = [], 0
    for path in args.files:
        try:
            result = parse_pdf_bytes(
                path.read_bytes(), passwords, ocr=not args.no_ocr, subject=args.subject
            )
            results.append((path, result.data))
        except StatementError as error:
            failed += 1
            print(f"{path}: {error.message} [{error.code}]", file=sys.stderr)
        except OSError as error:
            failed += 1
            print(f"{path}: 無法讀取檔案：{error.strerror}", file=sys.stderr)
    out = open(args.output, "w", newline="", encoding="utf-8") if args.output else sys.stdout
    try:
        if args.format == "json":
            payload = [dict(file=str(p), **d) for p, d in results]
            json.dump(
                payload[0] if len(args.files) == 1 and payload else payload,
                out,
                ensure_ascii=False,
                indent=2,
            )
            out.write("\n")
        elif args.format == "csv":
            writer = csv.DictWriter(out, CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for path, data in results:
                for tx in data["transactions"]:
                    writer.writerow(
                        {
                            "file": str(path),
                            "bank_id": data["bank_id"],
                            "statement_date": data.get("statement_date"),
                            "payment_due_date": data.get("payment_due_date"),
                            **tx,
                            "card_last4": tx.get("card_last4") or data.get("card_last4"),
                        }
                    )
        else:
            out.write("\n\n".join(_table(p, d) for p, d in results) + ("\n" if results else ""))
    finally:
        if out is not sys.stdout:
            out.close()
    return 1 if failed else 0


def _detect(args) -> int:
    from twbill.banks.selection import import_bank_decision
    from twbill.pdf.decrypt import decrypt_and_extract

    passwords = list(dict.fromkeys(["", *_passwords(args)]))
    status = 0
    for path in args.files:
        data = path.read_bytes()
        for password in passwords:
            try:
                document = decrypt_and_extract(data, password)
                break
            except PermissionError:
                continue
            except Exception as error:
                document = error
                break
        else:
            print(f"{path}\t加密（密碼不符或未提供）")
            status = 1
            continue
        if isinstance(document, Exception):
            print(f"{path}\t無法讀取（{document}）")
            status = 1
            continue
        decision = import_bank_decision(document.page_text or (document.text,), None)
        bank = decision["bank_id"]
        print(f"{path}\t{bank or '不支援'}\t{supported_banks().get(bank, '') if bank else ''}")
        status |= 0 if bank else 1
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="twbill", description="解析台灣信用卡帳單 PDF")
    parser.add_argument("--version", action="version", version=f"twbill {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def password_options(p):
        p.add_argument(
            "-p",
            "--password",
            action="append",
            help="PDF 開啟密碼，可重複指定（也可設環境變數 TWBILL_PASSWORD）",
        )
        p.add_argument("--password-file", help="一行一個密碼的檔案")

    parse = sub.add_parser("parse", help="解析帳單，輸出帳單摘要與交易明細")
    parse.add_argument("files", nargs="+", type=Path)
    password_options(parse)
    parse.add_argument("-f", "--format", choices=("json", "csv", "table"), default="json")
    parse.add_argument("-o", "--output", help="寫入檔案而不是標準輸出")
    parse.add_argument(
        "--no-ocr", action="store_true", help="不執行本機 OCR（中信、滙豐、玉山部分欄位需要 OCR）"
    )
    parse.add_argument("--subject", default="", help="帳單郵件主旨，用來推定帳期（選填）")
    parse.set_defaults(run=_parse)

    detect = sub.add_parser("detect", help="只判斷帳單是哪家銀行")
    detect.add_argument("files", nargs="+", type=Path)
    password_options(detect)
    detect.set_defaults(run=_detect)

    banks = sub.add_parser("banks", help="列出支援的銀行")
    banks.set_defaults(
        run=lambda _: print("\n".join(f"{k}\t{v}" for k, v in supported_banks().items())) or 0
    )
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.run(args)
