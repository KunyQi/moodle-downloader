"""Offline terminal approximation of the UNSW Sydney crest.

Pixel data sampled from the current UNSW website logo (crest only):
https://www.unsw.edu.au/content/dam/images/graphics/logos/unsw/unsw_0.png
The original crest and university marks belong to UNSW. This deliberately small
terminal rendering is an approximation; the full motto is shown by the UI.
No image library or network request is needed at runtime.
"""
from __future__ import annotations

from rich.style import Style
from rich.text import Text


_PALETTE: dict[str, str] = {
    "k": "#231f20",
    "w": "#ffffff",
    "r": "#db4827",
    "g": "#ffd231",
}

# Two pixel rows form one terminal row; dots retain the terminal background.
_PIXELS: tuple[str, ...] = (
    "kkkkkkkkkkkkkkkkkkkk",
    "kkkkkkggwwwwggkkkkkk",
    "kkkkkkgwwwwwwgkkkkkk",
    "kkkkkkggkggkggkkkkkk",
    "kgggggkkkkkkkkgggggk",
    "gwwwwwrrrrrrrgwwwwwg",
    "gwwwwwrrrggrrgwwwwwg",
    "gwwwwwrrrrrrrgwwwwwg",
    "gwwwwwrrrrrrrgwwwwwg",
    "gwwwwwrrrrrrrrwwwwwg",
    "rrrrrrrkkggggrrrrrrk",
    "rrrrrrggggggrrrrrrrk",
    "rrgrrrgggggggrrrrgrk",
    "rrrrrrrgkkgggggrrrrk",
    "rrrrrggrrrgrrggrrrrk",
    "gwwwwwrrrrrrrgwwwwwg",
    "gwwwwwrrrrrrrgwwwwwg",
    "kwwwwwrrrggrrgwwwwg.",
    "..kgwwrrrrrrrgwwgk..",
    "wwg..grrrrrrrgg..wwg",
    "wwwwwg.krrrrk.gwwwww",
    "wwggwwwk....gwwwgwwg",
    ".wwwwwgg....gggwwwg.",
    "....wwgwwwwwwgww....",
    "......wwwwwwwg......",
    "......ggwwwwg.......",
)


def unsw_crest(*, compact: bool = False) -> Text:
    """Return a terminal crest, optionally reduced to 10 columns and 7 rows."""
    pixels = _PIXELS
    if compact:
        priority = ".kwgr"
        small = []
        for row in range(0, len(pixels), 2):
            values = []
            for column in range(0, len(pixels[0]), 2):
                block = "".join(line[column:column + 2] for line in pixels[row:row + 2])
                values.append(max(block, key=lambda value: (block.count(value), priority.index(value))))
            small.append("".join(values))
        pixels = tuple(small) + ("." * len(small[0]),)
    crest = Text(no_wrap=True)
    for row in range(0, len(pixels), 2):
        if row:
            crest.append("\n")
        for upper, lower in zip(pixels[row], pixels[row + 1]):
            top = _PALETTE.get(upper)
            bottom = _PALETTE.get(lower)
            if top is None and bottom is None:
                crest.append(" ")
            elif top == bottom:
                crest.append("█", Style(color=top))
            elif top is None:
                crest.append("▄", Style(color=bottom))
            elif bottom is None:
                crest.append("▀", Style(color=top))
            else:
                crest.append("▀", Style(color=top, bgcolor=bottom))
    return crest
