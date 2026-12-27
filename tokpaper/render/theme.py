# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper themes and bundled fonts.

Three themes: ``dark`` (AMOLED black, RGB), ``paper`` (white/black e-ink, mode "L") and ``paper-color`` (white with strongly
saturated status colours for Kaleido colour e-ink, RGB).  Fonts are IBM Plex Sans, loaded from ``tokpaper/fonts`` relative to
this package.
"""
from __future__ import annotations

import os
from functools import lru_cache

from PIL import ImageFont

THEMES = ("dark", "paper", "paper-color")

_FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
_FONT_FILES = {
    "light": "IBMPlexSans-Light.ttf",
    "regular": "IBMPlexSans-Regular.ttf",
    "semibold": "IBMPlexSans-SemiBold.ttf",
    "bold": "IBMPlexSans-Bold.ttf",
}


@lru_cache(maxsize=512)
def font(weight: str, px: int):
    """Return a cached bundled IBM Plex Sans font. weight: light|regular|semibold|bold."""
    if weight not in _FONT_FILES:
        raise ValueError("unknown font weight %r" % (weight,))
    return ImageFont.truetype(os.path.join(_FONT_DIR, _FONT_FILES[weight]), max(1, int(round(px))))


class Theme:
    """Colour set. Colours are RGB tuples (mode RGB) or ints 0-255 (mode L).

    bg: page background; card: card fill; fg: main text/ink; dim: secondary text; line: strokes/borders;
    accent: highlight; ok/warn/bad: status colours; track: empty part of bars; soft: faint fill;
    border: card border width in u (0 = borderless); radius: corner radius in u; hatch: True on B/W (status
    is also encoded by shape/pattern, never by colour alone).
    """

    def __init__(self, name, mode, **kw):
        self.name = name
        self.mode = mode
        self.__dict__.update(kw)

    def __repr__(self):
        return "<Theme %s>" % self.name


_DEFS = {
    "dark": Theme(
        "dark", "RGB",
        bg=(0, 0, 0), card=(16, 19, 25), fg=(238, 242, 247), dim=(128, 138, 152), line=(44, 51, 62),
        accent=(72, 190, 255), ok=(46, 214, 140), warn=(255, 190, 40), bad=(255, 84, 84),
        track=(36, 42, 52), soft=(26, 31, 40), border=0.0, radius=1.8, hatch=False,
    ),
    "paper": Theme(
        "paper", "L",
        bg=255, card=255, fg=0, dim=85, line=0, accent=0, ok=105, warn=0, bad=0,
        track=224, soft=240, border=0.28, radius=1.4, hatch=True,
    ),
    "paper-color": Theme(
        "paper-color", "RGB",
        bg=(255, 255, 255), card=(255, 255, 255), fg=(0, 0, 0), dim=(80, 80, 80), line=(0, 0, 0),
        accent=(0, 60, 200), ok=(0, 150, 60), warn=(255, 140, 0), bad=(228, 0, 24),
        track=(226, 226, 226), soft=(240, 240, 240), border=0.28, radius=1.4, hatch=False,
    ),
}


def get_theme(name: str) -> Theme:
    """Return the Theme called *name*; unknown name raises ValueError."""
    try:
        return _DEFS[name]
    except (KeyError, TypeError):
        raise ValueError("unknown theme %r (choose from %s)" % (name, ", ".join(THEMES)))
