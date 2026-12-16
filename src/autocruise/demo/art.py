"""Original book jackets and the Library's logical screen, drawn at 2x."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from autocruise.core.models import Element, Frame

INK = "#162637"
BLUE = "#103E94"
PAPER = "#FAFAF7"
RED = "#ED472D"
BOOKS = (
    (
        "Passage",
        "Elin Voss",
        "A crossing of the northern seas told in a series of letters from a ship's navigator.",
    ),
    (
        "Intervals",
        "Ada Kern",
        "A collection of essays on rhythm, silence and the spaces between everyday sounds.",
    ),
    (
        "High Plain",
        "Theo Lee",
        "Two brothers return to a mountain valley and retrace a walk they took as children.",
    ),
    (
        "Orbit",
        "Mira Sol",
        "An astronomer charts the paths of three small moons from a remote island observatory.",
    ),
    ("The Fold", "Iris Benn", "A paper conservator uncovers a hidden history in the pages of an old atlas."),
    ("Soundings", "Leon Abel", "A field guide to the echoes and currents of a city built on water."),
)


@lru_cache(maxsize=64)
def font(size, bold=False):
    for path in (
        "/System/Library/Fonts/Supplemental/Arial" + (" Bold" if bold else "") + ".ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans" + ("-Bold" if bold else "") + ".ttf",
        "C:/Windows/Fonts/" + ("arialbd.ttf" if bold else "arial.ttf"),
    ):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


@lru_cache(maxsize=6)
def cover(i):
    image = Image.new(
        "RGB", (600, 816), ("#F5F0DD", "#E75034", "#BDDBE6", "#212639", "#EDC7DA", "#F2C54B")[i]
    )
    d = ImageDraw.Draw(image)
    if i == 0:
        d.ellipse((384, 216, 520, 352), fill=RED)
        d.rectangle((0, 587, 600, 816), fill=BLUE)
        d.polygon([(68, 540), (318, 176), (318, 540)], fill="#FFFFFF")
        d.polygon([(334, 312), (486, 540), (334, 540)], fill=INK)
        d.polygon([(39, 558), (535, 558), (465, 620), (110, 620)], fill=RED)
        d.polygon([(110, 620), (465, 620), (384, 660), (167, 660)], fill="#112956")
        for j in range(4):
            d.line((0, 699 + j * 32, 235 - j * 40, 699 + j * 32), fill="#F5F0DD", width=5)
    elif i in (1, 5):
        for j in range(9):
            x = j * 76 - 22
            d.rectangle(
                (x, 280 + (j % 4) * 55, x + 37, 765 - (j % 3) * 72), fill=INK if i == 1 else "#984222"
            )
    elif i == 2:
        for j, c in enumerate(("#F9F6E4", "#2A7281", "#12433D")):
            y = 241 + j * 167
            d.polygon([(-150, 810), (350 - j * 88, y), (760, y + 295), (760, 816), (-150, 816)], fill=c)
    elif i == 3:
        for j in range(6):
            d.ellipse((44 + j * 31, 230 + j * 31, 715 - j * 31, 901 - j * 31), outline="#C5CFEF", width=6)
        d.ellipse((146, 367, 283, 504), fill="#FFA845")
    else:
        for j in range(5):
            d.polygon([(0, 286 + 102 * j), (600, 145 + 102 * j), (600, 247 + 102 * j)], fill="#813E78")
    c = PAPER if i == 3 else INK
    d.text((34, 26), BOOKS[i][0], font=font(89, True), fill=c, anchor="lt")
    d.text((39, 137), BOOKS[i][1], font=font(29), fill=c, anchor="lt")
    return image


class Canvas:
    def __init__(self):
        self.image = Image.new("RGB", (780, 1520), PAPER)
        self.d = ImageDraw.Draw(self.image)
        self.elements = []

    def text(self, x, y, s, size=16, color=INK, bold=False, center=False):
        self.d.text((x * 2, y * 2), s, font=font(size * 2, bold), fill=color, anchor="mm" if center else "lm")

    def box(self, x, y, w, h, color, r=0):
        self.d.rounded_rectangle((x * 2, y * 2, (x + w) * 2, (y + h) * 2), r * 2, fill=color)

    def element(self, key, title, x, y, w, h, role="tap"):
        self.elements.append(
            Element(
                index=len(self.elements),
                role=role,
                type="Button" if role == "tap" else "Text",
                text=title,
                id=key,
                frame=Frame(x=x, y=y, width=w, height=h),
            )
        )

    def jacket(self, i, x, y, w):
        self.image.paste(cover(i).resize((2 * w, round(2.72 * w)), Image.Resampling.LANCZOS), (2 * x, 2 * y))

    def button(self, key, title, y, primary=True):
        self.box(24, y, 342, 52, INK if primary else "#E7EBEC", 9)
        self.text(195, y + 26, title, 17, PAPER if primary else INK, True, True)
        self.element(key, title, 24, y, 342, 52)

    def jpeg(self):
        stream = BytesIO()
        self.image.save(stream, format="JPEG", quality=94, subsampling=0)
        return stream.getvalue()
