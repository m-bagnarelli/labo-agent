"""A fictional medical order as a PNG, for the demo chat.

Dated today: an order older than its insurer accepts goes to a person, so a
committed picture would stop working."""

import io
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.services.order_date import ARGENTINA

# Pillow's bundled default font has no accented glyphs; prefer a system TTF
# so the order looks like a real (accented) Argentine order.
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
]


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default(size=size)


def sample_order(now: datetime) -> bytes:
    lines = [
        (22, "ORDEN MÉDICA - ANÁLISIS CLÍNICOS"),
        (17, "Dr. GARCÍA, MARÍA EUGENIA  -  M.N. 123.456"),
        (17, f"Fecha: {now.astimezone(ARGENTINA):%d/%m/%Y}"),
        (14, ""),
        (18, "Paciente: PÉREZ, JUAN CARLOS"),
        (18, "DNI: 30.123.456    Fecha de nacimiento: 15/03/1975"),
        (18, "Obra social: OSDE    Credencial: 12345678/01"),
        (14, ""),
        (18, "Solicita:"),
        (18, "  - Hemograma"),
        (18, "  - Glucemia"),
        (18, "  - Hepatograma"),
        (18, "  - Colesterol total"),
        (18, "  - TSH"),
        (14, ""),
        (16, "Diagnóstico: Control de rutina"),
    ]
    image = Image.new("RGB", (1240, 1000), "white")
    draw = ImageDraw.Draw(image)
    y = 70
    for size, text in lines:
        draw.text((90, y), text, fill="black", font=_font(size * 2))
        y += int(size * 2.6)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
