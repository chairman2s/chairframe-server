"""Draws the two invented school notes for the demo page, as if photographed: python demo/notes.py"""

import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS = "/usr/share/fonts/truetype/"
NB = [
    ("b", "Nytt fra 4B"),
    ("", ""),
    ("", "Hei alle sammen!"),
    ("", ""),
    ("", "Vi skal på skitur tirsdag 19. januar"),
    ("", "kl. 08.30–13.30. Husk matpakke og"),
    ("", "varm drikke."),
    ("", ""),
    ("", "Foreldremøte onsdag 27. januar kl. 18.00"),
    ("", "i gymsalen."),
    ("", ""),
    ("", "Planleggingsdag fredag 5. februar."),
    ("", "Skolen og SFO er stengt."),
    ("", ""),
    ("", "Vinterferie i uke 8."),
    ("", ""),
    ("", "Spørsmål? Ring kontoret, 22 00 00 00."),
    ("", ""),
    ("", "Hilsen kontaktlærer"),
]
EN = [
    ("b", "Hilltop Primary, Year 3"),
    ("", ""),
    ("", "Dear parents,"),
    ("", ""),
    ("", "Swimming starts on Monday 11 January"),
    ("", "at 9:15 am. Please bring a towel."),
    ("", ""),
    ("", "Our class assembly is on Friday"),
    ("", "22 January, 2:30–3:15 pm. All welcome."),
    ("", ""),
    ("", "The museum trip costs £6.50. Please"),
    ("", "return the slip by Thursday 14 January."),
    ("", ""),
    ("", "No school on Monday 15 February."),
    ("", ""),
    ("", "Thank you,"),
    ("", "The Year 3 team"),
]


def draw(lines: list[tuple[str, str]], font: str, tilt: float, seed: int) -> Image.Image:
    rnd = random.Random(seed)
    page = Image.new("RGB", (1000, 1300), (250, 249, 244))
    d, y = ImageDraw.Draw(page), 100
    for kind, text in lines:
        size = 58 if kind else 40
        face = font.replace("Regular", "Bold") if kind else font
        d.text((90, y), text, font=ImageFont.truetype(FONTS + face, size), fill=(38, 38, 48))
        y += (size + 26) if text else 34
    table = Image.new("RGB", (1180, 1480), (146, 108, 74))
    grain = ImageDraw.Draw(table)
    for x in range(0, 1180, 7):
        c = rnd.randint(-9, 9)
        grain.line([(x, 0), (x + rnd.randint(-20, 20), 1480)], fill=(146 + c, 108 + c, 74 + c), width=7)
    turned = page.convert("RGBA").rotate(tilt, Image.Resampling.BICUBIC, expand=True)
    at = ((1180 - turned.width) // 2, (1480 - turned.height) // 2)
    table.paste((70, 48, 30), (at[0] + 12, at[1] + 14), turned.getchannel("A").filter(ImageFilter.GaussianBlur(12)))
    table.paste(turned, at, turned)
    shade = Image.linear_gradient("L").rotate(25).resize(table.size).point(lambda v: 205 + v * 50 // 255)
    dark = Image.new("RGB", table.size, (40, 30, 20))
    return Image.composite(table, dark, shade).filter(ImageFilter.GaussianBlur(0.6))


if __name__ == "__main__":
    here = Path(__file__).parent
    draw(NB, "crosextra/Carlito-Regular.ttf", 1.6, 1).save(here / "note-nb.jpg", quality=82)
    draw(EN, "liberation/LiberationSerif-Regular.ttf", -1.3, 2).save(here / "note-en.jpg", quality=82)
