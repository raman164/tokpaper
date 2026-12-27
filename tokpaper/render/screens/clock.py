# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Clock: only a huge HH:MM and the full date, centred. No chrome, no data (a calm bedside/desk clock)."""
from __future__ import annotations

from .. import kit
from ..theme import font

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


def layout(cv, now):
    """Single source of truth for the clock geometry (used by draw() and by clock_info())."""
    t = cv.theme
    weight = {"dark": "light", "paper": "bold", "paper-color": "semibold"}[t.name]
    hhmm = now.strftime("%H:%M")
    date = "%s, %d %s" % (_DAYS[now.weekday()], now.day, _MONTHS[now.month - 1])

    # Fixed-width digit cells so the time never jitters; the colon gets a narrower cell.
    def cells(px):
        f = font(weight, px)
        dw = max(f.getlength(str(d)) for d in range(10))
        cw = f.getlength(":") * 1.25
        return f, dw, cw, sum(cw if c == ":" else dw for c in hhmm)

    avail_w = cv.w * (0.9 if cv.portrait else 0.8)
    cap_k = 0.698
    px = cv.h * (0.30 if cv.portrait else 0.40) / cap_k
    f, dw, cw, tw = cells(px)
    if tw > avail_w:
        px *= avail_w / tw
        f, dw, cw, tw = cells(px)
    cap = -f.getbbox("H", anchor="ls")[1]
    dsz = max(2.4, px / cv.u * 0.14)
    dcap = dsz * cv.u * cap_k
    gap = cap * 0.34
    top = (cv.h - (cap + gap + dcap)) / 2.0
    base = top + cap
    x = (cv.w - tw) / 2.0
    glyphs, colon_box = [], None
    for c in hhmm:
        if c == ":":
            pos = (x + cw / 2.0, base - cap * 0.06)
            glyphs.append((c, pos))
            l, tp, r, b = f.getbbox(c, anchor="ms")
            colon_box = (int(pos[0] + l) - 2, int(pos[1] + tp) - 2, int(pos[0] + r) + 3, int(pos[1] + b) + 3)
            x += cw
        else:
            glyphs.append((c, (x + dw / 2.0, base)))
            x += dw
    return {"font": f, "glyphs": glyphs, "base": base, "gap": gap, "dcap": dcap, "dsz": dsz, "date": date,
            "colon_box": colon_box}


def draw(cv, snap, now):
    t = cv.theme
    L = layout(cv, now)
    for c, pos in L["glyphs"]:
        col = t.fg if c != ":" else (t.accent if t.name != "paper" else t.fg)
        cv.draw.text(pos, c, font=L["font"], fill=col, anchor="ms")
    kit.text(cv, cv.w / 2.0, L["base"] + L["gap"] + L["dcap"], L["date"], L["dsz"], "regular" if t.name == "dark" else "semibold",
             t.dim, ha="m", va="b", max_w=cv.w * 0.9)
