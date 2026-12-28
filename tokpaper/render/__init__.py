# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper renderer: snapshot -> PNG screens (Pillow only)."""
from __future__ import annotations

import importlib
import io
from datetime import datetime

from .kit import Canvas, as_dict, as_list
from .theme import THEMES, get_theme

SCREENS = ("overview", "clock", "gpus", "engines", "proxmox", "services", "home", "security", "frontdoor", "weather")


def available_screens(snapshot):
    """Screens worth showing for this snapshot, in SCREENS order (overview always)."""
    s = as_dict(snapshot)
    out = ["overview", "clock"]
    errs = as_dict(s.get("errors"))
    if as_list(s.get("hosts")):
        out.append("gpus")
    if as_list(s.get("engines")):
        out.append("engines")
    if s.get("proxmox") is not None or "proxmox" in errs:
        out.append("proxmox")
    if as_list(s.get("services")):
        out.append("services")
    if s.get("home") is not None or "homeassistant" in errs:
        out.append("home")
    if s.get("security") is not None:
        out.append("security")
    if s.get("frontdoor") is not None:
        out.append("frontdoor")
    if s.get("weather") is not None or "weather" in errs:
        out.append("weather")
    return out


def render(name, snapshot, *, w, h, theme="dark", now=None, shift=(0, 0), battery=None):
    """Render screen *name* to a PIL image of exactly (w, h): mode "L" for theme paper, else "RGB"."""
    if name not in SCREENS:
        raise KeyError(name)
    get_theme(theme)  # ValueError for unknown themes
    now = now if now is not None else datetime.now()
    mod = importlib.import_module("tokpaper.render.screens.%s" % name)
    cv = Canvas(w, h, theme=theme, now=now, shift=shift, battery=battery)
    mod.draw(cv, as_dict(snapshot), now)
    return cv.finish()


def clock_info(*, w, h, theme="dark", now=None, shift=(0, 0)):
    """Geometry for on-device colon blinking: {"colon_box": [x0, y0, x1, y1], "bg": "#rrggbb"} in the pixels of
    render("clock", {}, w=w, h=h, theme=theme, now=now, shift=shift). Filling the box with bg hides the colon only."""
    from .screens import clock as _clock
    now = now if now is not None else datetime.now()
    cv = Canvas(w, h, theme=theme, now=now, shift=shift)
    x0, y0, x1, y1 = _clock.layout(cv, now)["colon_box"]
    dx, dy = cv.shift
    bg = cv.theme.bg
    bg = (bg, bg, bg) if isinstance(bg, int) else bg
    return {"colon_box": [x0 + dx, y0 + dy, x1 + dx, y1 + dy], "bg": "#%02x%02x%02x" % tuple(bg)}


def home_hits(snapshot, *, w, h, theme="dark", now=None, shift=(0, 0)):
    """Tap targets of the home screen: [{"entity_id", "kind", "box": [x0, y0, x1, y1]}] for every DRAWN, available
    light/plug/switch row, in the pixel coordinates of render("home", ...) with the same arguments (incl. shift).
    Recorded by the very same layout pass that draws the screen, so boxes can never drift from the pixels."""
    snap = as_dict(snapshot)
    if not isinstance(snap.get("home"), dict):
        return []
    from .screens import home as _home
    now = now if now is not None else datetime.now()
    cv = Canvas(w, h, theme=theme, now=now, shift=shift)
    cv.hits = []
    _home.draw(cv, snap, now)
    dx, dy = cv.shift
    return [dict(x, box=[x["box"][0] + dx, x["box"][1] + dy, x["box"][2] + dx, x["box"][3] + dy]) for x in cv.hits]


def to_png(img):
    """PIL image -> PNG bytes."""
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


__all__ = ["home_hits", "SCREENS", "THEMES", "available_screens", "render", "to_png", "Canvas"]
