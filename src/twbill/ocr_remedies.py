"""Everything that exists only to make up for text-recognition (OCR) mistakes, in one place.

Recognition used to be poor, and workarounds piled up wherever they were needed: a table that
folds simplified script, misspelled labels in a rule, a confusion table inside a JSON file, AI
instructions asking for rules that spell a misreading. With accurate recognition most of them are
dead weight, and scattered they are hard to find and to remove.

The rules for keeping this tidy:

* A remedy for misread text lives **here** (code and data) or is **listed here** (``REMEDIES``,
  when it has to live in the Android app). It is never a rule in a catalog or a rule file.
* Every remedy says what it does, which misreading it answers, where it lives, and when it can go.
* To retire one: delete its entry and its use, and delete its test. ``tests/test_ocr_remedies.py``
  fails if an entry points at a file that no longer exists.

See docs/quality/ocr-remedies.md.
"""

from dataclasses import dataclass

# -- Python remedies ----------------------------------------------------------------------------

# Script folding. OCR text sometimes comes out in simplified script ("匯豐银行自動扣款", where the
# bank printed 銀). Rules and catalogs are traditional, so comparison keys fold the simplified
# forms of the characters that occur in bank and ledger wording. This is script conversion, not
# typo repair.
SIMPLIFIED = "银账费额汇丰缴贷开户转还馈优动国联续记据缓节态认证补违约"
TRADITIONAL = "銀帳費額匯豐繳貸開戶轉還饋優動國聯續記據緩節態認證補違約"
_FOLD = str.maketrans(SIMPLIFIED, TRADITIONAL)


def fold_script(text):
    """The text with simplified characters replaced by their traditional forms."""
    return text.translate(_FOLD)


# The bank's foreign-transaction fee labels, and the misreading of one of them (績 for 續).
FOREIGN_FEE_LABELS = ("國外交易手續費", "海外交易手續費", "國外交易服務費")
FOREIGN_FEE_MISREADS = ("國外交易手績費",)


def foreign_fee_labels():
    return FOREIGN_FEE_LABELS + FOREIGN_FEE_MISREADS


# Characters OCR reads in place of the letters of a location tail ("TAIPEITW", "HsinchuCounty").
# Only the tail is read this tolerantly; store names never are.
TAIL_CONFUSIONS = {
    "i": ["1", "l", "|", "!"],
    "l": ["1", "i", "|", "!"],
    "o": ["0"],
    "w": ["v", "vv", "n"],
    "n": ["m"],
}

# What the verification prompt used to tell the external AI about misreadings. With accurate
# recognition it only made the AI write rules that spell a misreading, so it is off. Each value is
# what the prompt gets when the switch is on; when off it gets an empty string.
ASK_AI_FOR_MISREAD_RULES = False
_PROMPT_HINTS = {
    "clues": "、OCR 常見錯字（例如 惇↔停、蔡↔藥、窖↔客、数↔數）",
    "aliases": "（含 OCR 錯字）",
    "rules": (
        "原文有明顯 OCR 錯字時，正確寫法與錯字各寫一條規則（例如「路外停車」與「路外惇車」）。"
    ),
}


def prompt_hint(name):
    return _PROMPT_HINTS[name] if ASK_AI_FOR_MISREAD_RULES else ""


# -- The registry -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Remedy:
    id: str
    what: str  # what it does
    why: str  # the misreading it answers
    where: str  # the file that implements it, relative to the repository root
    retire_when: str  # the evidence that would show it is no longer needed


REMEDIES = (
    Remedy(
        "script-fold",
        "Fold simplified characters to traditional in comparison keys.",
        "OCR reads some traditional glyphs as their simplified look-alike (銀 as 银).",
        "src/twbill/ocr_remedies.py",
        "No simplified character appears in recognized text of a new import.",
    ),
    Remedy(
        "foreign-fee-misread",
        "Accept 國外交易手績費 as the foreign-fee label.",
        "續 read as 績.",
        "src/twbill/ocr_remedies.py",
        "The misspelling no longer appears in stored transactions.",
    ),
    Remedy(
        "tail-confusions",
        "Let a location tail match when letters are replaced by look-alikes (I/1/l, O/0, W/V/N).",
        "Wide letter spacing and thin strokes make look-alike characters swap.",
        "src/twbill/ocr_remedies.py",
        "Tails read by PP-OCRv5 never need it (check with the evaluation script).",
    ),
    Remedy(
        "ai-prompt-misread-hints",
        "Tell the external AI to write rules that spell misreadings.",
        "The older recognizer produced many fixed misspellings.",
        "src/twbill/ocr_remedies.py",
        "Already switched off (ASK_AI_FOR_MISREAD_RULES); delete when no prompt refers to it.",
    ),
    Remedy(
        "glyph-repack",
        "Cut a merchant image into glyphs and lay them out again with tight spacing.",
        "General recognizers misread the very wide letter spacing of HSBC's merchant images.",
        "src/twbill/ppocr.py",
        "A recognizer reads the original spacing with no extra errors.",
    ),
    Remedy(
        "zero-or-letter-o",
        "Decide 0 versus O from the glyph's width (20 px versus 28 px).",
        "The font draws both as ovals and the model confuses them.",
        "src/twbill/ppocr.py",
        "The model separates them reliably on new statements.",
    ),
)
