"""Build the 1200x630 link-preview card used by every page's og:image.

A link shared on Telegram or WhatsApp used to render as a bare grey box. This
card is drawn from the same brand mark, fonts and colours as the site, so the
preview looks like the product it points at.

    python tools/build_og_image.py
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONTS = os.path.join(BASE_DIR, "static", "fonts")
OUT = os.path.join(BASE_DIR, "static", "brand", "og-default.png")
LOGO = os.path.join(BASE_DIR, "static", "brand", "parikshara-logo.png")

W, H = 1200, 630
NAVY = (21, 27, 46)
NAVY_SOFT = (43, 51, 80)
CREAM = (253, 246, 236)
ORANGE = (240, 144, 47)
MUTED = (154, 161, 181)


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.path.join(FONTS, weight), size)


def build(path: str = OUT) -> str:
    image = Image.new("RGB", (W, H), NAVY)
    draw = ImageDraw.Draw(image)

    # Warm glow, echoing the site's cream surfaces.
    for step in range(220, 0, -4):
        alpha = int(6 * (1 - step / 220))
        draw.ellipse([W - step * 2.6, -step * 1.9, W + step, step * 2.2],
                     fill=(NAVY[0] + alpha, NAVY[1] + alpha, NAVY[2] + alpha + 6))

    # Brand lockup.
    badge = Image.open(LOGO).convert("RGBA").resize((86, 86), Image.LANCZOS)
    image.paste(badge, (72, 62), badge)
    draw.text((176, 70), "PARIKSHARA", font=font("SpaceGrotesk-Variable.ttf", 40),
              fill=CREAM)
    pill = [176, 118, 176 + 132, 118 + 40]
    draw.rounded_rectangle(pill, radius=20, fill=ORANGE)
    draw.text((196, 125), "NEET · JEE", font=font("Manrope-Variable.ttf", 20), fill=NAVY)

    # Headline, two lines, with the accent on the second.
    draw.text((72, 232), "Mock tests that are", font=font("SpaceGrotesk-Variable.ttf", 68),
              fill=CREAM)
    draw.text((72, 312), "reviewed by hand.", font=font("SpaceGrotesk-Variable.ttf", 68),
              fill=ORANGE)
    draw.text((72, 412), "Full-length NEET (UG) and JEE Main papers · real timer · negative marking",
              font=font("Manrope-Variable.ttf", 27), fill=MUTED)

    # Offer strip.
    strip_top = 486
    draw.rounded_rectangle([72, strip_top, 640, strip_top + 64], radius=14, fill=NAVY_SOFT)
    draw.text((96, strip_top + 18), "First test of every series is free",
              font=font("Manrope-Variable.ttf", 25), fill=CREAM)

    draw.text((W - 300, H - 74), "parikshara.in", font=font("SpaceGrotesk-Variable.ttf", 30),
              fill=CREAM)
    draw.rectangle([W - 300, H - 96, W - 176, H - 92], fill=ORANGE)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.save(path, "PNG", optimize=True)
    return path


if __name__ == "__main__":
    print(build())
