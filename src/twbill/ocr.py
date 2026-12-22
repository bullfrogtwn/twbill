"""Shared HSBC OCR layout and name policy; recognition engines are platform adapters."""

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from twbill.core import MISSING_MERCHANT, merchant_or_review
from twbill.redaction import redact

_DATE = re.compile(r"\d{2}/\d{2}")
_AMOUNT = re.compile(r"[+-]?[\d,]+(?:\.\d{1,2})?")
_REVIEW_CONFIDENCE = 75.0

# The OCR steps a document needs, in the order they run. The desktop reader and the Android app both
# ask this, so the question "does this PDF need OCR, and which" has one answer. Only the engine that
# reads a crop, and the library that opens the PDF, differ between the two.
OCR_STEPS = ("esun_summary", "ctbc", "hsbc")


def ocr_steps(text, *, esun=False, ctbc=False, hsbc=False):
    steps = []
    if esun and "玉山" in text and "信用卡帳單" in text:
        steps.append("esun_summary")
    if ctbc and "ctbc.tw" in text.lower() and "中國信託" not in text:
        steps.append("ctbc")
    if hsbc:
        normalized = re.sub(r"\s+", " ", text.lower())
        if "hsbc" in normalized and "credit card" in normalized:
            steps.append("hsbc")
    return steps
MAX_RETRIES = 8


@dataclass(frozen=True)
class OCRWord:
    text: str
    x: float
    y: float
    confidence: float


@dataclass(frozen=True)
class NativeRow:
    transaction_date: str
    posting_date: str
    amount: Decimal
    y: float


def native_rows(words, width) -> list[NativeRow]:
    """Locate dated ledger rows by their original PDF column positions."""
    dates = sorted(
        (word for word in words if _DATE.fullmatch(word[4]) and word[0] < width * 0.22),
        key=lambda word: (word[1], word[0]),
    )
    result: list[NativeRow] = []
    for first in dates:
        if first[0] >= width * 0.13:
            continue
        center = (first[1] + first[3]) / 2
        posting = [
            word
            for word in dates
            if width * 0.13 <= word[0] < width * 0.22 and abs((word[1] + word[3]) / 2 - center) < 2
        ]
        amounts = [
            word
            for word in words
            if word[0] > width * 0.82
            and _AMOUNT.fullmatch(word[4])
            and abs((word[1] + word[3]) / 2 - center) < 2
        ]
        if len(posting) != 1 or len(amounts) != 1:
            raise ValueError("hsbc_native_row_incomplete")
        result.append(
            NativeRow(first[4], posting[0][4], Decimal(amounts[0][4].replace(",", "")), center)
        )
    if len(result) * 2 != len(dates):
        raise ValueError("hsbc_native_row_incomplete")
    return result


def merchant_cell(words: list[OCRWord]) -> tuple[str, float]:
    words = [word for word in words if word.text not in {"|", "｜", "_"}]
    if not words:
        return merchant_or_review("", 0.0)
    ordered = sorted(words, key=lambda word: word.x)
    merchant = " ".join(word.text for word in ordered)
    merchant = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", merchant)
    merchant = redact(merchant, only={"card"})
    weight = sum(len(word.text) for word in words)
    confidence = sum(word.confidence * len(word.text) for word in words) / weight
    if not any(character.isalpha() for character in merchant):
        return merchant_or_review("", 0.0)
    return merchant_or_review(merchant, confidence)


def page_plan(words, width, page_number):
    rows = native_rows(words, width)
    # Card section headings occupy the extra vertical gap between dated rows.
    # Keep them separate from merchant OCR so a heading never becomes a merchant.
    card_requests = []
    previous = None
    for row in rows:
        top = max(0, row.y - 42) if previous is None else previous + 5
        if row.y - top > 15:
            top = max(top, row.y - 25)
            card_requests.append(
                {
                    "clip": [width * 0.22, top, width * 0.563, row.y - 5],
                    "dpi": 450,
                    "verification": {
                        "clip": [width * 0.44, top, width * 0.563, row.y - 5],
                        "dpi": 450,
                    },
                }
            )
        previous = row.y
    # HSBC prints the next card's masked number after the final transaction in
    # a section. That heading can sit at the bottom of the page, while the
    # card's first transaction is at the top of the next page. OCR only that
    # heading row: combining it with the preceding transaction made Android
    # OCR drop the masked number on real statements.
    tail_top = rows[-1].y + 5 if rows else None
    tail_bottom = rows[-1].y + 27 if rows else None
    if tail_top is not None and tail_bottom - tail_top > 15:
        card_requests.append(
            {
                "clip": [width * 0.15, tail_top, width * 0.60, tail_bottom],
                "dpi": 450,
                "psm": 7,
                "verification": {
                    "clip": [
                        width * 0.44,
                        tail_top,
                        width * 0.563,
                        tail_bottom,
                    ],
                    "dpi": 450,
                },
            }
        )
    return {
        "rows": [
            dict(
                transaction_date=r.transaction_date,
                posting_date=r.posting_date,
                amount=str(r.amount),
                y=r.y,
                source_page=page_number,
            )
            for r in rows
        ],
        "clip": [width * 0.22, rows[0].y - 12, width * 0.563, rows[-1].y + 12] if rows else None,
        "dpi": 300,
        "card_requests": card_requests,
        "card_events": card_event(
            [
                OCRWord(word[4], word[0], (word[1] + word[3]) / 2, 100)
                for word in words
                if width * 0.22 <= word[0] < width * 0.563
            ]
        ),
    }


def card_event(words, verification=()):
    """Read an explicit/masked section heading; an unreadable heading clears context.

    Only the final four digits leave this function. Ambiguous OCR is accepted only
    when the independently cropped suffix agrees with the masked card number.
    """
    ordered = sorted(words, key=lambda word: (word.y, word.x))
    lines = []
    for word in ordered:
        # Word-box baselines can vary across OCR tokens in the same printed
        # heading, especially around masked PAN glyphs and the divider rule.
        if not lines or abs(word.y - lines[-1][0].y) >= 6:
            lines.append([word])
        else:
            lines[-1].append(word)
    events = []
    suffix_text = "".join(w.text for w in sorted(verification, key=lambda w: w.x))
    suffix_text = re.sub(r"[^0-9A-Za-z]", "", unicodedata.normalize("NFKC", suffix_text))
    # ML Kit can confuse a final zero with capital O. Only normalize that
    # substitution in the independent suffix crop and the matching masked PAN.
    suffix = (
        suffix_text.replace("O", "0")
        if re.fullmatch(r"[0-9O]{4}", suffix_text)
        else suffix_text
    )
    verified = re.fullmatch(r"[0-9]{4}", suffix) and all(
        w.confidence == 0 or w.confidence >= 75 for w in verification if re.search(r"\d", w.text)
    )
    for line in lines:
        raw_text = unicodedata.normalize(
            "NFKC", "".join(w.text for w in sorted(line, key=lambda w: w.x))
        )
        text = re.sub(r"[\s:：-]", "", raw_text)
        candidate_text = re.sub(r"\s", "", raw_text)
        # The HSBC table divider at the crop edge is often read as a pipe.
        candidate_text = re.sub(r"\|+$", "", candidate_text)
        if verified:
            def normalize_masked_zero(match):
                return match.group(1) + match.group(2).replace("O", "0")

            text = re.sub(
                r"([Xx*•●×]{1,8})([0-9O]{4})(?![0-9A-Za-z])",
                normalize_masked_zero,
                text,
            )
            candidate_text = re.sub(
                r"([Xx*•●×]{1,8})([0-9O]{4})(?![0-9A-Za-z])",
                normalize_masked_zero,
                candidate_text,
            )
        heading = any(label in text for label in ("卡號", "卡号", "卡片號碼", "卡片号码"))
        # ML Kit can read 卡 as 木 and collapse six mask glyphs to one star.
        # Accept the label variant only beside a masked numeric prefix; a short
        # mask additionally requires an independent, exactly agreeing suffix crop.
        heading |= bool(re.search(r"木[號号]\d{4,6}[Xx*•●×]+", text))
        minimum_masks = 1 if verified and heading else 4
        candidates = set(
            re.findall(
                rf"(?<![0-9A-Za-z])\d{{4,6}}[Xx*•●×]{{{minimum_masks},8}}"
                r"(\d{4})(?![0-9A-Za-z])",
                text,
            )
        )
        if not candidates and verified:
            # A damaged BIN digit is irrelevant to identity: retain no BIN at all.
            # A verified last four digits plus the masked PAN pattern anchor the
            # match; tolerate OCR joining a label/digit to the BIN or collapsing
            # several mask glyphs into one.
            pattern = (
                r"(?:(?<![0-9A-Za-z])|^[A-Za-z]{1,8}:)([0-9A-Za-z]{4,8})"
                r"[Xx*•●×]{1,16}(\d{4})(?![0-9A-Za-z])"
                if heading
                else r"^(?:[A-Za-z]{1,8}:)?([0-9A-Za-z]{4,8})"
                r"[Xx*•●×]{2,16}(\d{4})$"
            )
            match = re.search(pattern, candidate_text)
            if match:
                groups = [group for group in match.groups() if group is not None]
                prefix, ending = groups[0], groups[-1]
                if sum(c.isdigit() for c in prefix) >= len(prefix) - 1:
                    candidates.add(ending)
        if not candidates and heading and verified:
            # Some Android OCR passes retain the explicit card label in the
            # wide crop but drop the masked number itself. The independent
            # suffix crop is confined to this card-heading row, so its verified
            # four digits can recover that heading without guessing a PAN.
            candidates.add(suffix)
        card = next(iter(candidates)) if len(candidates) == 1 else None
        suspicious = bool(re.search(r"[Xx*•●×]{4}", text))
        if candidates or heading or suspicious:
            # ML Kit does not expose confidence (0); its result remains reviewable.
            certain = all(
                w.confidence == 0 or w.confidence >= 75 for w in line if re.search(r"\d", w.text)
            )
            certain = certain or bool(card and verified and suffix == card)
            if verification and (not verified or not card or suffix != card):
                certain = False
            events.append(
                {
                    "y": sum(w.y for w in line) / len(line),
                    "card_last4": card if certain else None,
                }
            )
    return events


def assign_cards(rows, events, active_card=None, native_events=()):
    """Apply section headings in page order, including continuation across pages."""
    events = [
        event
        for event in events
        if not any(abs(event["y"] - native["y"]) < 5 for native in native_events)
    ]
    events = iter(sorted([*events, *native_events], key=lambda event: event["y"]))
    event = next(events, None)
    result = []
    unconfirmed = False
    for row in rows:
        while event is not None and event["y"] < row["y"]:
            active_card = event["card_last4"]
            unconfirmed = active_card is None
            event = next(events, None)
        result.append(dict(row, card_last4=active_card, card_unconfirmed=unconfirmed))
    while event is not None:
        active_card = event["card_last4"]
        event = next(events, None)
    return {"rows": result, "active_card": active_card}


def retry_plan(plan, row):
    left, _, right, _ = plan["clip"]
    return {"clip": [left, row["y"] - 12, right, row["y"] + 12], "dpi": 450}


def source_image_plan(plan, row, images):
    """Select exactly one intact image cell; never join adjacent rows or headings.

    Platform adapters determine whether decoding preserves the PDF paint/clip
    state. This shared policy only selects geometry; it never corrects names.
    """
    left, _, right, _ = plan["clip"]
    candidates = []
    for index, image in enumerate(images):
        x0, y0, x1, y1 = image["bbox"]
        if x1 > left and x0 < right and y0 < row["y"] < y1:
            # Ambiguous/unsupported images also count as candidates: a usable
            # fragment beside another image is not a complete transaction name.
            candidates.append((index, image))
    if len(candidates) != 1:
        return None
    index, image = candidates[0]
    x0, y0, x1, y1 = image["bbox"]
    if (
        not image.get("usable")
        or not 20 <= image["width"] * image["height"] <= 1_000_000
        or x0 < left - 1
        or x1 > right + 1
        or not 4 <= y1 - y0 <= 20
        or abs((y0 + y1) / 2 - row["y"]) >= 3
    ):
        return None
    return dict(index=index, bbox=image["bbox"], width=image["width"], height=image["height"])


def recognize_row(row, words):
    selected = [w for w in words if abs(w.y - row["y"]) < 5]
    merchant, confidence = merchant_cell(selected)
    return dict(merchant=merchant, confidence=confidence, missing=merchant == MISSING_MERCHANT)


def needs_retry(result, attempts):
    # Adapters explicitly mark an unavailable score. A measured zero (for
    # example from Tesseract) remains a low score and must still be retried.
    return (
        result["missing"]
        or (
            result.get("image_source") != "original"
            and result.get("confidence_available", True)
            and result["confidence"] < _REVIEW_CONFIDENCE
        )
    ) and attempts < MAX_RETRIES


def choose_result(primary, retry):
    # Scores from differently resampled images are not calibrated against each
    # other. Do not replace intact source text merely for a higher render score.
    if primary.get("image_source") == "original" and not primary["missing"]:
        return primary
    if (primary["missing"] and not retry["missing"]) or retry["confidence"] > primary["confidence"]:
        return retry
    return primary


def transaction_result(row, result):
    return {key: value for key, value in row.items() if key != "y"} | {
        "merchant": result["merchant"],
        "confidence": result["confidence"],
        "missing": result["missing"],
    }


def summary_card_requests(words, width):
    """Find card-heading gaps between native amount cells on a zero-activity ledger."""
    amounts = sorted(
        {(w[1] + w[3]) / 2 for w in words if w[0] > width * 0.84 and _AMOUNT.fullmatch(w[4])}
    )
    return [
        dict(
            clip=[width * 0.22, before + 5, width * 0.563, after - 5],
            dpi=450,
            verification=dict(clip=[width * 0.44, before + 5, width * 0.563, after - 5], dpi=450),
        )
        for before, after in zip(amounts, amounts[1:], strict=False)
        if 15 < after - before <= 30
    ][:6]


def unique_verified_card(events):
    """A summary may identify one card; ambiguous/unreadable headings stay unresolved."""
    cards = {e["card_last4"] for e in events}
    return next(iter(cards)) if len(cards) == 1 and None not in cards else None
