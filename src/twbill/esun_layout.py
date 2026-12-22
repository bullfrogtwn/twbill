"""E.SUN's first-page summary box: the labels are pictures, only the dates are text.

Planning and validation are pure (no PDF or OCR library), so the desktop reader and the Android app
run exactly the same logic; each only supplies the engine that reads the crop.
"""

import re

LABELS = ("帳單結帳日", "繳款截止日")
MIN_CONFIDENCE = 75
_DATE = re.compile(r"\d{2,4}/\d{1,2}/\d{1,2}")


def summary_plan(width, height):
    """The region of page 1 to read, as [left, top, right, bottom], and the resolution."""
    return {"clip": [width * 0.035, height * 0.30, width * 0.50, height * 0.445], "dpi": 300}


def _inside(clip, rect):
    return clip[0] <= rect[0] and clip[1] <= rect[1] and rect[2] <= clip[2] and rect[3] <= clip[3]


def summary_finish(words, native_words, clip):
    """Dated lines such as ``帳單結帳日：115/09/21`` for every recognized date that has a label and
    also exists, exactly once, on the same row of the PDF's own text.

    ``words`` are dicts with text, x, y, confidence; ``native_words`` are
    ``[x0, y0, x1, y1, text, ...]`` rows from the PDF's text layer.
    """
    result = []
    for word in words:
        if not _DATE.fullmatch(word["text"]) or word["confidence"] < MIN_CONFIDENCE:
            continue
        line = sorted((w for w in words if abs(w["y"] - word["y"]) < 4), key=lambda w: w["x"])
        label = "".join(w["text"] for w in line if w["x"] < word["x"])
        # The recognized date must also exist on the same original PDF row.
        matching = [
            w
            for w in native_words
            if w[4] == word["text"]
            and abs((w[1] + w[3]) / 2 - word["y"]) < 5
            and _inside(clip, w[:4])
        ]
        if len(matching) != 1:
            continue
        for name in LABELS:
            if name in label:
                result.append(f"{name}：{word['text']}")
    return "\n".join(result)
