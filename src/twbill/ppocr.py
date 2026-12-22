"""PP-OCRv5 text detection and recognition, written once for every platform, without numpy.

The models do all the pixel work themselves (``tools/build_ocr_models.py`` builds them): they take raw RGB
bytes plus a target size, resize and normalise inside the model, and return small results. This module
only does what is left, on plain ``bytes``: choosing sizes, finding text lines in the detection map,
repacking glyphs, decoding the CTC output, deciding 0 versus O, and encoding PNG.

A platform supplies one *port*, whose single job is to run a model:

    port.run(name, image, shape, size) -> (data, shape)

``name`` is ``"det"`` or ``"rec"``; ``image`` is packed RGB bytes with ``shape`` ``[1, H, W, 3]``; ``size``
is the target ``[1, 3, H', W']``. ``det`` returns the text-probability map as bytes (0-255) of shape
``[1, 1, H', W']``; ``rec`` returns little-endian float32 ``[1, 2, T]``: the CTC class of each time step,
then its probability. On the desktop the port is onnxruntime for Python, on Android onnxruntime-mobile;
both load the very same files from ``twbill/ocr_models``.
"""

import math
import struct
import time
import unicodedata
import zlib
from array import array
from functools import lru_cache
from importlib import resources

# Recognition: text lines are scaled to this height; the width follows the aspect ratio.
REC_HEIGHT = 48
# Detection: inputs are scaled so the long side is at most this many pixels, in multiples of 32.
DET_LIMIT = 1600
DET_THRESHOLD = 0.3
DET_BOX_THRESHOLD = 0.6
DET_UNCLIP = 1.5
# HSBC prints merchant names as 1-bit stencil images with very wide letter spacing; repacking the glyphs
# with this gap before recognition removes the misreads that spacing causes.
REPACK_GAP = 4
# In HSBC's font a zero is 20 px wide and a capital O is 28 px, so width decides between them.
ZERO_MAX_WIDTH = 24
# Detection boxes are widened a little so that thin marks at the edge (an underscore) are kept.
LINE_PAD = 6

_INK = bytes(1 if value < 128 else 0 for value in range(256))
_PAINT = bytes([255, 0]) + bytes(254)  # ink flag -> gray: ink is dark on white
_MASK = bytes(1 if value / 255 > DET_THRESHOLD else 0 for value in range(256))


def model_bytes(name):
    return resources.files("twbill.ocr_models").joinpath(name).read_bytes()


@lru_cache(maxsize=1)
def characters():
    names = model_bytes("dict.txt").decode("utf-8").split("\n")
    if names and not names[-1]:
        names.pop()
    return names + [" "]


# -- plain-bytes images --------------------------------------------------------------------------------


def gray_of(rgb, width, height):
    """Gray bytes (Rec. 601 luma) of packed RGB."""
    r, g, b = rgb[0::3], rgb[1::3], rgb[2::3]
    return bytes(
        (x * 299 + y * 587 + z * 114 + 500) // 1000 for x, y, z in zip(r, g, b, strict=True)
    )


def gray_to_rgb(gray, width, height):
    rgb = bytearray(len(gray) * 3)
    rgb[0::3] = gray
    rgb[1::3] = gray
    rgb[2::3] = gray
    return bytes(rgb)


def crop(pixels, width, height, left, top, right, bottom, channels):
    """The part of a packed image inside ``[left, right) x [top, bottom)``, clamped to the image."""
    left, top = max(int(left), 0), max(int(top), 0)
    right, bottom = min(int(right), width), min(int(bottom), height)
    if right <= left or bottom <= top:
        return 0, 0, b""
    rows = [
        pixels[(y * width + left) * channels : (y * width + right) * channels]
        for y in range(top, bottom)
    ]
    return right - left, bottom - top, b"".join(rows)


def pad_gray(gray, width, height, pad):
    """White border of ``pad`` pixels around a gray image."""
    side, blank = b"\xff" * pad, b"\xff" * (width + 2 * pad)
    rows = [side + gray[y * width : (y + 1) * width] + side for y in range(height)]
    return width + 2 * pad, height + 2 * pad, blank * pad + b"".join(rows) + blank * pad


# -- glyphs --------------------------------------------------------------------------------------------


def _normalise(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def _runs(flags):
    found, start = [], None
    for x, on in enumerate(flags):
        if on and start is None:
            start = x
        if not on and start is not None:
            found.append([start, x - 1])
            start = None
    if start is not None:
        found.append([start, len(flags) - 1])
    return found


def _ink_columns(ink, width, height):
    return [b"\x01" in ink[x::width] for x in range(width)]


def _ink_rows(ink, width, height):
    return [b"\x01" in ink[y * width : (y + 1) * width] for y in range(height)]


def glyphs(ink, width, height, em=38, gap=7):
    """Column runs of ink, with the two halves of split characters (such as 外) joined back together."""
    merged = []
    for run in _runs(_ink_columns(ink, width, height)):
        if (
            merged
            and run[1] - merged[-1][0] + 1 <= em
            and run[0] - merged[-1][1] - 1 <= gap
            and (merged[-1][1] - merged[-1][0] + 1 < 30 or run[1] - run[0] + 1 < 30)
        ):
            merged[-1][1] = run[1]
        else:
            merged.append(list(run))
    return merged


def repack(gray, width, height, gap=REPACK_GAP):
    """Lay the glyphs of a line out again with tight, even spacing: ``(width, height, gray)``."""
    ink = gray.translate(_INK)
    rows = [y for y, on in enumerate(_ink_rows(ink, width, height)) if on]
    if not rows:
        return width, height, gray
    top, bottom = rows[0], rows[-1]
    parts = glyphs(ink, width, height)
    line_height = bottom - top + 1
    canvas_width = sum(b - a + 1 for a, b in parts) + gap * (len(parts) - 1) + 16
    blank = b"\xff" * canvas_width
    body = []
    for y in range(top, bottom + 1):
        row = bytearray(canvas_width)
        x = 8
        for a, b in parts:
            row[x : x + b - a + 1] = ink[y * width + a : y * width + b + 1]
            x += b - a + 1 + gap
        body.append(bytes(row).translate(_PAINT))
    return canvas_width, line_height + 16, blank * 8 + b"".join(body) + blank * 8


def fix_zero_or_o(text, gray, width, height):
    """Decide 0 versus O from the glyph's width, which the font fixes, not from the model."""
    found = glyphs(gray.translate(_INK), width, height)
    text = _normalise(text)
    if len(found) != len(text):
        return text
    return "".join(
        ("0" if b - a + 1 < ZERO_MAX_WIDTH else "O") if ch in "0O" else ch
        for (a, b), ch in zip(found, text, strict=True)
    )


def _trim(gray, width, height):
    """Crop to the ink plus 6 px on every side."""
    ink = gray.translate(_INK)
    rows = [y for y, on in enumerate(_ink_rows(ink, width, height)) if on]
    columns = [x for x, on in enumerate(_ink_columns(ink, width, height)) if on]
    if not rows:
        return width, height, gray
    return crop(gray, width, height, columns[0] - 6, rows[0] - 6, columns[-1] + 7, rows[-1] + 7, 1)


# -- the models ----------------------------------------------------------------------------------------


class PpOcr:
    """Detection and recognition on packed pixels; ``port`` runs the models."""

    def __init__(self, port):
        self.port = port
        # Seconds spent per stage, for the diagnostics log: where a slow device loses its time.
        self.stats = {}

    def _clock(self, stage, started):
        self.stats[stage] = self.stats.get(stage, 0.0) + time.perf_counter() - started
        self.stats[stage + "#"] = self.stats.get(stage + "#", 0) + 1

    def recognise(self, rgb, width, height):
        """Text and confidence (0-100) of one line of packed RGB."""
        wide = max(16, math.ceil(REC_HEIGHT * width / height))
        started = time.perf_counter()
        data, shape = self.port.run("rec", rgb, [1, height, width, 3], [1, 3, REC_HEIGHT, wide])
        self._clock("rec_model", started)
        steps = shape[2]
        values = array("f")
        values.frombytes(data)
        names, text, confidence, previous = characters(), [], [], -1
        for index, score in zip(values[:steps], values[steps : 2 * steps], strict=True):
            index = int(index)
            if index != previous and index != 0 and index - 1 < len(names):
                text.append(names[index - 1])
                confidence.append(score)
            previous = index
        return "".join(text), (sum(confidence) / len(confidence) * 100 if confidence else 0.0)

    def stencil_line(self, gray, width, height):
        """One merchant-name image: repack, trim, recognise, then settle 0 versus O by glyph width."""
        started = time.perf_counter()
        w, h, packed = repack(gray, width, height)
        w, h, packed = _trim(packed, w, h)
        self._clock("repack", started)
        if not packed:
            return "", 0.0
        text, confidence = self.recognise(gray_to_rgb(packed, w, h), w, h)
        return fix_zero_or_o(text, gray, width, height), confidence

    def detect(self, rgb, width, height, limit=DET_LIMIT):
        """Text lines as ``(x0, y0, x1, y1, score)`` in image pixels, in reading order."""
        ratio = min(1.0, limit / max(height, width))
        new_height = max(32, round(height * ratio / 32) * 32)
        new_width = max(32, round(width * ratio / 32) * 32)
        started = time.perf_counter()
        data, _shape = self.port.run(
            "det", rgb, [1, height, width, 3], [1, 3, new_height, new_width]
        )
        self._clock("det_model", started)
        started = time.perf_counter()
        regions = components(data, new_width, new_height)
        self._clock("det_regions", started)
        boxes = []
        for x0, y0, x1, y1, score in regions:
            if score < DET_BOX_THRESHOLD or min(x1 - x0, y1 - y0) < 3:
                continue
            grow = (x1 - x0) * (y1 - y0) * DET_UNCLIP / (2 * ((x1 - x0) + (y1 - y0)))
            x0, y0, x1, y1 = x0 - grow, y0 - grow, x1 + grow, y1 + grow
            if min(x1 - x0, y1 - y0) < 5:
                continue
            boxes.append(
                (
                    max(0.0, x0 * width / new_width),
                    max(0.0, y0 * height / new_height),
                    min(float(width), x1 * width / new_width),
                    min(float(height), y1 * height / new_height),
                    score,
                )
            )
        return sorted(boxes, key=lambda b: (round((b[1] + b[3]) / 2 / 10), b[0]))

    def lines(self, rgb, width, height, stencil=False):
        """Detect and read every text line: ``[{text, x0, y0, x1, y1, confidence}]`` in image pixels."""
        found = []
        for x0, y0, x1, y1, _score in self.detect(rgb, width, height):
            w, h, pixels = crop(
                rgb,
                width,
                height,
                x0 - LINE_PAD,
                y0 - LINE_PAD,
                math.ceil(x1 + LINE_PAD),
                math.ceil(y1 + LINE_PAD),
                3,
            )
            if not pixels:
                continue
            if stencil:
                text, confidence = self.stencil_line(gray_of(pixels, w, h), w, h)
            else:
                text, confidence = self.recognise(pixels, w, h)
            found.append(dict(text=text, x0=x0, y0=y0, x1=x1, y1=y1, confidence=confidence))
        return found


def components(probability, width, height):
    """Connected regions of a 0-255 map above the detection threshold: ``(x0, y0, x1, y1, mean)``."""
    mask = probability.translate(_MASK)
    runs = []  # (row, start, end)
    row_first = [0]
    for y in range(height):
        row = mask[y * width : (y + 1) * width]
        position = row.find(b"\x01")
        while position >= 0:
            end = row.find(b"\x00", position)
            end = width if end < 0 else end
            runs.append((y, position, end))
            position = row.find(b"\x01", end)
        row_first.append(len(runs))
    parent = list(range(len(runs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    # Runs on consecutive rows that overlap belong to one region.
    for y in range(1, height):
        a, b = row_first[y - 1], row_first[y]
        a_end, b_end = row_first[y], row_first[y + 1]
        while a < a_end and b < b_end:
            if runs[a][1] < runs[b][2] and runs[b][1] < runs[a][2]:
                parent[find(a)] = find(b)
            if runs[a][2] < runs[b][2]:
                a += 1
            else:
                b += 1
    regions = {}
    for i, (y, start, end) in enumerate(runs):
        total = sum(probability[y * width + start : y * width + end]) / 255
        item = regions.setdefault(find(i), [start, y, end, y + 1, 0.0, 0])
        item[0], item[1] = min(item[0], start), min(item[1], y)
        item[2], item[3] = max(item[2], end), max(item[3], y + 1)
        item[4] += total
        item[5] += end - start
    return [(x0, y0, x1, y1, total / pixels) for x0, y0, x1, y1, total, pixels in regions.values()]


def png(pixels, width, height, channels):
    """Encode packed gray (1 channel) or RGB (3 channels) bytes as PNG."""
    stride = width * channels
    raw = b"".join(b"\x00" + pixels[y * stride : (y + 1) * stride] for y in range(height))

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0 if channels == 1 else 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )
