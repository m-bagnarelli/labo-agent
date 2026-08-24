"""Generate a synthetic, fully fictional medical order photo.

It was written for the live vision test; that suite was deleted on 2026-08-22
(tests are deferred to the end of the project), so today its use is manual —
generate an order and send it to staging over WhatsApp to exercise the flow
without photographing a real patient's paperwork.

Printed-style layout on purpose — handwritten samples come from the lab's
real orders (calibration set), never committed to the repo.

Run: .venv/bin/python scripts/generate_sample_order.py
"""

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Not under tests/: that directory is gone, and recreating it would make the
# suite look like it is back. Pass a path to put it elsewhere.
OUTPUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("sample_order.png")

# Pillow's bundled default font has no accented glyphs; use a system TTF so
# the fixture looks like a real (accented) Argentine order.
FONT_CANDIDATES = [
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/Library/Fonts/Arial.ttf",
]

LINES = [
    (22, "ORDEN MÉDICA - ANÁLISIS CLÍNICOS"),
    (17, "Dr. GARCÍA, MARÍA EUGENIA  -  M.N. 123.456"),
    (17, "Fecha: 01/08/2026"),
    (14, ""),
    (18, "Paciente: PÉREZ, JUAN CARLOS"),
    (18, "DNI: 30.123.456    Fecha de nacimiento: 15/03/1975"),
    (18, "Obra social: OSDE Plan 210    Credencial: 12345678/01"),
    (14, ""),
    (18, "Solicita:"),
    (18, "  - Glucemia (GLU)"),
    (18, "  - Hemograma completo (HEMO)"),
    (18, "  - Colesterol total (COL)"),
    (18, "  - Vitamina D 25-OH"),
    (14, ""),
    (16, "Diagnóstico: Control de rutina"),
]


def load_font(size: int) -> ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size=size)
    return ImageFont.load_default(size=size)


def main() -> None:
    width, height = 1240, 1754  # A6-ish at 200dpi
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    y = 70
    for size, text in LINES:
        draw.text((90, y), text, fill="black", font=load_font(size * 2))
        y += int(size * 2.6)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUTPUT)
    print(f"wrote {OUTPUT} ({OUTPUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
