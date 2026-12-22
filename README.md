# twbill

台灣信用卡帳單 PDF 解析器與命令列工具。把各家銀行的電子帳單 PDF 轉成結構化資料：帳單日、繳款截止日、應繳／最低應繳金額、卡號末四碼、逐筆交易，以及金額核對結果。

全部在本機執行，不會把帳單送到任何網路服務。

| 銀行 | bank id | 需要 OCR |
| --- | --- | --- |
| 國泰世華銀行 | `cathay` | 否 |
| 中國信託 | `ctbc` | 是（交易說明是圖片） |
| 星展銀行 | `dbs` | 否 |
| 玉山銀行 | `esun` | 部分欄位 |
| 第一銀行 | `first` | 否 |
| HSBC 滙豐 | `hsbc` | 商店名稱 |
| 台新銀行 | `taishin` | 否 |
| 聯邦銀行 | `ubot` | 否 |

各銀行已驗證的版面與限制見 [docs/bank-parsers.md](docs/bank-parsers.md)。只支援已驗證過的版面，遇到不認得的格式會停下來回報錯誤，不會猜測。

## 安裝

需要 Python 3.11 以上。

```sh
pip install git+https://github.com/bullfrogtwn/twbill
```

OCR 使用隨套件附上的 PP-OCRv5 模型（約 10 MB），透過 onnxruntime 在本機執行，不需要另外安裝 Tesseract。

## 命令列

```sh
# 解析一份帳單，輸出 JSON
twbill parse 帳單.pdf --password A123456789

# 多份帳單、多組密碼（會依序嘗試），輸出交易明細 CSV
twbill parse *.pdf -p A123456789 -p 19900101 -f csv -o transactions.csv

# 方便閱讀的表格
twbill parse 帳單.pdf -f table

# 只判斷是哪家銀行
twbill detect *.pdf

# 列出支援的銀行
twbill banks
```

`twbill parse first.pdf -f table` 的輸出範例（虛構資料）：

```
first.pdf  第一銀行  帳單日 2026-10-05
  應繳 TWD 290  最低 290  繳款截止 2026-10-20
  金額核對：通過  不需確認
                            -100  感謝您本行自動扣繳已收到
  2026-09-21  5678           300  合成商店
  2026-10-05  5678           -10  合成回饋
```

- 密碼也可以用環境變數 `TWBILL_PASSWORD` 或 `--password-file`（一行一個）提供，避免留在 shell 歷史紀錄裡。
- 加密 PDF 沒給密碼、密碼錯誤、不支援的銀行、不是 PDF 等情況，會在 stderr 印出不同的說明和錯誤代碼，並以結束碼 1 結束。
- `--no-ocr` 會跳過本機 OCR，速度較快，但中信、滙豐和玉山的部分欄位會缺少。

## 當成 Python 函式庫使用

```python
from twbill import StatementError, parse_pdf

try:
    result = parse_pdf("statement.pdf", passwords=["A123456789"])
except StatementError as error:
    print(error.code, error.message)
else:
    statement = result.statement          # twbill.models.Statement（金額是 Decimal）
    print(statement.bank_id, statement.total_due, statement.payment_due_date)
    for tx in statement.transactions:
        print(tx.transaction_date, tx.merchant, tx.amount)
    print(result.requires_review, result.review_reasons)
    result.data                            # 可直接轉成 JSON 的 dict
```

`reconciliation_status` 是金額核對結果：`passed` 表示摘要金額和逐筆明細互相吻合，`failed` 表示不符，`not_checked` 表示這種版面還沒有自動核對。`requires_review` 為 true 時，`review_reasons` 會說明要人工確認什麼。

## 開發

```sh
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check src tests tools
```

測試只使用虛構資料。`tests/fixtures/pdf-layouts/*.pdf` 由 `tools/generate_layout_pdfs.py` 依同目錄的 JSON 產生。

**請不要提交真實帳單**：PDF、擷取出的全文、交易內容、卡號、帳號、身分證字號或密碼都不行。要回報新版面時，請先把資料改成虛構內容，保留版面結構即可。新增或修改 parser 前請先讀 [parser 實作指南](docs/parser-implementation-guideline.md)。

## 授權

本專案以 [Apache License 2.0](LICENSE) 授權，詳見 [NOTICE](NOTICE)。

- 附帶的 OCR 模型來自 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 的 PP-OCRv5，同樣是 Apache-2.0。
- PDF 處理依賴 [PyMuPDF](https://github.com/pymupdf/PyMuPDF)，它是 **AGPL-3.0**（或 Artifex 商業授權）。如果你散布結合 twbill 與 PyMuPDF 的軟體，必須遵守 PyMuPDF 的授權。

twbill 原本是 [BillBot](https://github.com/bullfrogtwn/billbot) 的一部分，BillBot 現在使用 twbill 處理所有帳單解析。

---

## English

twbill parses credit card statement PDFs from Taiwanese banks (Cathay United, CTBC, DBS, E.SUN, First Bank, HSBC, Taishin, Union Bank) into structured data: dates, amounts due, card numbers, transactions and a reconciliation check of the summary against the ledger. It runs entirely offline; CTBC and parts of HSBC/E.SUN statements need the bundled PP-OCRv5 models.

```sh
pip install git+https://github.com/bullfrogtwn/twbill
twbill parse statement.pdf -p PASSWORD -f json   # or -f csv / -f table
```

Licensed under Apache-2.0. The PDF dependency PyMuPDF is AGPL-3.0; see NOTICE.
