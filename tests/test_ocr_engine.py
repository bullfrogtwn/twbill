from twbill.ocr_engine import Recognizer


class _Reader:
    def size(self, page):
        return 100, 100

    def render(self, page, clip, dpi):
        return 10, 10, bytes(300)


class _Lines:
    def _clock(self, stage, started):
        pass

    def lines(self, data, width, height, stencil=False):
        return [
            dict(text="商店", x0=0, y0=0, x1=10, y1=10, confidence=90),
            dict(text="  ", x0=20, y0=0, x1=30, y1=10, confidence=0),
            dict(text="", x0=40, y0=0, x1=50, y1=10, confidence=0),
        ]


def test_a_text_box_that_read_as_nothing_is_dropped():
    engine = Recognizer(_Reader(), port=None)
    engine.ocr = _Lines()
    words = engine.read(0, [0, 0, 100, 100], 300, "cell")
    assert [w["text"] for w in words] == ["商店"]
