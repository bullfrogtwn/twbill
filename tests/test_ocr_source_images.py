"""Source-pixel selection is geometric, independent of merchant aliases."""

from twbill.ocr import choose_result, needs_retry, source_image_plan


def image(bounds=(134, 94, 310, 106), **changes):
    return dict(bbox=list(bounds), width=728, height=51, usable=True) | changes


PLAN = dict(clip=[132, 80, 338, 150])
ROW = dict(y=100)


def test_isolated_original_pixels_do_not_include_neighbor_or_card_heading():
    images = [image((134, 69, 310, 81)), image(), image((134, 106, 310, 118))]
    result = source_image_plan(PLAN, ROW, images)
    assert result["index"] == 1
    assert result["bbox"] == [134, 94, 310, 106]


def test_multiple_images_on_same_line_must_not_drop_part_of_description():
    assert source_image_plan(PLAN, ROW, [image(), image((310, 94, 335, 106))]) is None


def test_fragment_beside_an_unsupported_image_is_not_a_complete_name():
    assert source_image_plan(PLAN, ROW, [image(), image(usable=False)]) is None
    assert source_image_plan(PLAN, ROW, [image(), image((310, 94, 400, 106))]) is None
    assert source_image_plan(PLAN, ROW, [image(), image((0, 0, 600, 800))]) is None


def test_rotated_clipped_or_oversized_images_fall_back_to_rendering():
    assert source_image_plan(PLAN, ROW, [image(usable=False)]) is None
    assert source_image_plan(PLAN, ROW, [image(width=10000, height=10000)]) is None
    assert source_image_plan(PLAN, ROW, [image((120, 94, 310, 106))]) is None
    assert source_image_plan(PLAN, ROW, [image((134, 50, 310, 150))]) is None


def test_unavailable_confidence_does_not_exhaust_retries_before_missing_names():
    assert not needs_retry(dict(missing=False, confidence=0, confidence_available=False), 0)
    assert needs_retry(dict(missing=False, confidence=0), 0)
    assert needs_retry(dict(missing=True, confidence=0), 0)
    assert needs_retry(dict(missing=False, confidence=50), 0)
    assert not needs_retry(dict(missing=False, confidence=95), 0)
    assert not needs_retry(dict(missing=True, confidence=0), 8)


def test_resampling_score_cannot_override_complete_original_pixels():
    original = dict(merchant="ORIGINAL TEXT", missing=False, confidence=60, image_source="original")
    rendered = dict(merchant="DIFFERENT TEXT", missing=False, confidence=95)
    assert not needs_retry(original, 0)
    assert choose_result(original, rendered) == original
    missing = dict(original, merchant="", missing=True, confidence=0)
    assert needs_retry(missing, 0)
    assert choose_result(missing, rendered) == rendered
