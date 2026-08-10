"""preprocess_image tests: vision only ever sees a normalized image (≤1600px,
JPEG), small images pass untouched, and corrupt input never fails the
pipeline. Images are generated in-memory with Pillow — no fixtures, no disk."""

import io

import pytest
from PIL import Image

from app.services.extraction import MAX_IMAGE_DIMENSION, preprocess_image


def make_image(width: int, height: int, fmt: str) -> bytes:
    img = Image.new("RGB", (width, height), "white")
    buffer = io.BytesIO()
    img.save(buffer, format=fmt)
    return buffer.getvalue()


def dims(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as img:
        return img.width, img.height


def test_small_image_passes_untouched():
    data = make_image(800, 600, "JPEG")
    out, media_type = preprocess_image(data, "image/jpeg")
    assert out == data
    assert media_type == "image/jpeg"


def test_large_image_is_downscaled_to_jpeg():
    data = make_image(3000, 2000, "JPEG")
    out, media_type = preprocess_image(data, "image/jpeg")
    assert media_type == "image/jpeg"
    assert out.startswith(b"\xff\xd8")  # still a JPEG
    assert max(dims(out)) <= MAX_IMAGE_DIMENSION


def test_large_png_is_converted_to_jpeg():
    data = make_image(2500, 1500, "PNG")
    out, media_type = preprocess_image(data, "image/png")
    assert media_type == "image/jpeg"
    assert max(dims(out)) <= MAX_IMAGE_DIMENSION


def test_portrait_keeps_aspect_ratio():
    data = make_image(1000, 4000, "JPEG")
    out, _ = preprocess_image(data, "image/jpeg")
    width, height = dims(out)
    # 1000:4000 = 1:4 must hold after downscaling to 1600 on the long side.
    assert height == MAX_IMAGE_DIMENSION
    assert round(width / height, 3) == round(1000 / 4000, 3)


def test_corrupt_image_falls_through_unchanged():
    data = b"not an image at all"
    out, media_type = preprocess_image(data, "image/jpeg")
    assert out == data
    assert media_type == "image/jpeg"


def test_transparent_png_renders_over_white_not_black():
    img = Image.new("RGBA", (2000, 1000), (255, 0, 0, 0))  # fully transparent red
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    out, media_type = preprocess_image(buffer.getvalue(), "image/png")
    assert media_type == "image/jpeg"
    with Image.open(io.BytesIO(out)).convert("RGB") as decoded:
        # White background, not black: the corner pixel stays light.
        corner = decoded.getpixel((0, 0))
        assert corner[0] > 200 and corner[1] > 200 and corner[2] > 200
