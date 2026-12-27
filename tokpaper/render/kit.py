# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper render kit - the shared drawing toolkit for every screen.

Screens live in ``tokpaper/render/screens/<name>.py`` and expose one entry point::

    def draw(cv, snap, now): ...        # cv is a kit.Canvas, snap the Hub snapshot, now a datetime

QUICK EXAMPLE (a complete minimal screen)::

    from .. import kit
    from ..kit import get, as_list, fmt_num

    def draw(cv, snap, now):
        x0, y0, x1, y1 = kit.chrome(cv, "GPUs", snap)          # header+footer drawn, returns the free body box
        gpus = [g for h in as_list(snap.get("hosts")) for g in as_list(get(h, "gpus"))]
        if not gpus:
            return kit.empty_state(cv, (x0, y0, x1, y1), "No GPUs configured", "Add a host with gpu = \"local\"")
        for box, g in zip(kit.grid((x0, y0, x1, y1), len(gpus), min_w=cv.u * 40, gap=cv.gap), gpus):
            inner = kit.card(cv, box, title=str(get(g, "name", default="GPU")))
            frac = (kit.num(g.get("mem_used_mb"), 0) / max(1, kit.num(g.get("mem_total_mb"), 1)))
            kit.meter(cv, inner[0], inner[1] + cv.u * 2, inner[2] - inner[0], "VRAM", fmt_num(frac * 100) + "%", frac,
                      state=kit.level(frac))

CONVENTIONS
* Every size is expressed in ``u`` units (``cv.u = min(w, h) / 100``); pass "size" arguments in u (e.g. text size 2.6),
  never pixels.  Boxes are pixel tuples ``(x0, y0, x1, y1)``.
* Draw with plain coordinates; burn-in ``shift`` is applied for you when the canvas is finished.
* ``state`` is one of "ok", "warn", "bad", "offline" (None -> "ok").  Colour always carries meaning, and on the B/W
  paper theme status is also encoded by shape/pattern, so use ``level()``/``status_dot``/``chip`` rather than raw colours.
* Missing/None/garbage data must never raise: use get/num/as_list/as_dict and the fmt_* helpers.
* Text y is the TOP of capital letters (digits too); ``va="m"`` centres the cap height on y, ``va="b"`` puts the baseline on y.

CANVAS (``Canvas(w, h, theme="dark", now=None, shift=(0, 0), battery=None)``)
  .img .draw  PIL image/ImageDraw (content layer)   .theme  colours: bg card fg dim line accent ok warn bad track soft
  .w .h  .u  .portrait (bool)  .margin  .gap  .now (datetime)  .battery  .shift  .finish() -> final PIL image

LAYOUT
  chrome(cv, title, snap=None, show_time=True) -> body box      header + footer; use this first
  header(cv, title, show_time=True) -> bottom y     footer(cv, snap) -> top y
  grid(box, n, min_w, gap=None, cell_h=None, max_cols=None) -> [n boxes]   responsive; columns from width; cell_h None = fit rows
  split(box, fractions, gap, vertical=False) -> boxes     inset(box, d) -> box
  card(cv, box, title=None, pad=None, fill=None) -> inner box      empty_state(cv, box, title, hint=None)
  section_label(cv, x, y, text, w=None) -> bottom y                small caps label with a rule

TEXT
  text(cv, x, y, s, size=2.6, weight="regular", fill=None, ha="l", va="t", max_w=None, min_scale=0.7) -> width drawn
  fit_text(cv, s, weight, size, max_w, min_scale=0.7) -> (font, text)      shrink then ellipsize
  text_w(cv, s, size, weight="regular") -> px          stat(cv, x, y, value, label=None, unit=None, size=7, ...) -> (w, h)

WIDGETS
  meter(cv, x, y, w, label, value_text, frac, state=None, size=2.3) -> bottom y     label/value row + bar
  bar(cv, box, frac, state="ok")                                                    bare bar
  status_dot(cv, cx, cy, r, state)      chip(cv, x, y, text, state="ok", size=2.1, ha="l") -> (w, h)
  badge(cv, x, y, text, size=1.9, ha="l") -> (w, h)       neutral outlined tag, e.g. "vLLM"
  home_icon(cv, cx, cy, size, kind, on=True, color=None)   hours_is_day(hours, daily=None) -> [bool]   weather_icon(cv, cx, cy, size, code, is_day=True)       battery_chip(cv, x_right, cy, battery) -> width
  level(frac, warn=0.75, bad=0.9) -> state    state_color(cv, state) -> colour    rrect / ellipse (anti-aliased)

DATA HELPERS (never raise)
  get(obj, *path, default=None)  num(v, default=None)  as_list(x)  as_dict(x)
  fmt_num(v, nd=0, dash="-")  fmt_pct  fmt_gb  fmt_temp  fmt_age(sec)  fmt_dur(sec)
"""
from __future__ import annotations

import math
from datetime import datetime

from PIL import Image, ImageDraw

from .theme import Theme, font, get_theme

DASH = "–"
STATES = ("ok", "warn", "bad", "offline")


# --------------------------------------------------------------------------- data helpers
def get(obj, *path, default=None):
    """Safely walk dict keys / list indexes; None or missing anywhere -> default."""
    cur = obj
    for p in path:
        try:
            cur = cur[p]
        except (KeyError, IndexError, TypeError):
            return default
        if cur is None:
            return default
    return cur


def num(v, default=None):
    """float(v) or default (None, bool, NaN, inf, garbage -> default)."""
    if v is None or isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def as_list(x):
    return list(x) if isinstance(x, (list, tuple)) else []


def as_dict(x):
    return x if isinstance(x, dict) else {}


def fmt_num(v, nd=0, dash=DASH):
    f = num(v)
    if f is None:
        return dash
    return ("%.*f" % (nd, f)).replace("-0", "-") if nd == 0 and round(f) == 0 and f < 0 else "%.*f" % (nd, f)


def fmt_pct(v, nd=0):
    f = num(v)
    return DASH if f is None else "%.*f%%" % (nd, f)


def fmt_gb(v, nd=1):
    """GB value -> '12.3 GB' / '1.2 TB' (>= 1000 GB)."""
    f = num(v)
    if f is None:
        return DASH
    if f >= 1000:
        return "%.1f TB" % (f / 1000.0)
    return "%.*f GB" % (nd, f)


def fmt_temp(v, unit="°", nd=0):
    f = num(v)
    return DASH if f is None else "%.*f%s" % (nd, f, unit)


def fmt_age(sec):
    """Seconds -> '12 s' / '5 min' / '3 h' / '2 d'."""
    s = num(sec)
    if s is None:
        return DASH
    s = max(0, int(s))
    if s < 90:
        return "%d s" % s
    if s < 5400:
        return "%d min" % round(s / 60.0)
    if s < 172800:
        return "%d h" % round(s / 3600.0)
    return "%d d" % round(s / 86400.0)


def fmt_dur(sec):
    """Uptime style: '3d 4h' / '5h 12m' / '7m'."""
    s = num(sec)
    if s is None:
        return DASH
    s = int(max(0, s))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return "%dd %dh" % (d, h)
    if h:
        return "%dh %dm" % (h, m)
    return "%dm" % m


def level(frac, warn=0.75, bad=0.9):
    """Fraction (0..1) -> 'ok'|'warn'|'bad' (None -> 'offline')."""
    f = num(frac)
    if f is None:
        return "offline"
    return "bad" if f >= bad else ("warn" if f >= warn else "ok")


# --------------------------------------------------------------------------- colour helpers
def _mix(a, b, t):
    if isinstance(a, tuple):
        return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))
    return int(round(a + (b - a) * t))


def _lum(c):
    if isinstance(c, tuple):
        return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
    return float(c)


def state_color(cv, state):
    """Theme colour for a state ('offline' -> dim)."""
    t = cv.theme
    return {"ok": t.ok, "warn": t.warn, "bad": t.bad, "accent": t.fg if t.name == "paper" else t.accent}.get(state or "ok", t.dim)


def _on(cv, color):
    """Readable text colour on top of a solid *color*."""
    t = cv.theme
    return t.bg if _lum(color) < 150 else (t.fg if _lum(t.fg) < 100 else t.bg)


# --------------------------------------------------------------------------- canvas
class Canvas:
    """Drawing surface. ``img``/``draw`` is the content layer; ``finish()`` applies burn-in shift."""

    def __init__(self, w, h, theme="dark", now=None, shift=(0, 0), battery=None):
        self.theme = theme if isinstance(theme, Theme) else get_theme(theme)
        self.w, self.h = int(w), int(h)
        self.u = min(self.w, self.h) / 100.0
        self.portrait = self.h >= self.w
        self.margin = int(round(self.u * 4.2))
        self.gap = int(round(self.u * 2.2))
        self.now = now if now is not None else datetime.now()
        try:
            self.shift = (int(shift[0]), int(shift[1]))
        except (TypeError, ValueError, IndexError):
            self.shift = (0, 0)
        self.battery = battery
        self.img = Image.new(self.theme.mode, (self.w, self.h), self.theme.bg)
        self.draw = ImageDraw.Draw(self.img)

    def px(self, v):
        """u units -> int pixels."""
        return int(round(v * self.u))

    def stroke(self, v=0.28, minimum=2):
        """Stroke width in px (>= 2 px so it survives e-ink)."""
        return max(minimum, int(round(v * self.u)))

    def finish(self):
        base = Image.new(self.theme.mode, (self.w, self.h), self.theme.bg)
        base.paste(self.img, self.shift)
        return base


# --------------------------------------------------------------------------- anti-aliased primitives
class _T:
    def __init__(self, ox, oy, ss):
        self.ox, self.oy, self.ss = ox, oy, ss

    def p(self, x, y):
        return ((x - self.ox) * self.ss, (y - self.oy) * self.ss)

    def s(self, v):
        return max(0, int(round(v * self.ss)))

    def box(self, x0, y0, x1, y1):
        return [(x0 - self.ox) * self.ss, (y0 - self.oy) * self.ss, (x1 - self.ox) * self.ss - 1, (y1 - self.oy) * self.ss - 1]


def aa(cv, box, painter, ss=3):
    """Run ``painter(draw, T)`` on a supersampled copy of *box* and paste it back (smooth edges on any background)."""
    x0, y0, x1, y1 = [int(math.floor(box[0])), int(math.floor(box[1])), int(math.ceil(box[2])), int(math.ceil(box[3]))]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(cv.w, x1), min(cv.h, y1)
    if x1 <= x0 or y1 <= y0:
        return
    reg = cv.img.crop((x0, y0, x1, y1))
    big = reg.resize(((x1 - x0) * ss, (y1 - y0) * ss), Image.NEAREST)
    painter(ImageDraw.Draw(big), _T(x0, y0, ss))
    cv.img.paste(big.reduce(ss), (x0, y0))


def rrect(cv, box, r=None, fill=None, outline=None, width=0):
    """Anti-aliased rounded rectangle. r in px (default: theme radius)."""
    x0, y0, x1, y1 = box
    if x1 <= x0 or y1 <= y0:
        return
    r = cv.u * cv.theme.radius if r is None else r
    r = max(0, min(r, (x1 - x0) / 2.0, (y1 - y0) / 2.0))
    if r < 1.0:
        cv.draw.rectangle([x0, y0, x1 - 1, y1 - 1], fill=fill, outline=outline, width=width if outline is not None else 0)
        return

    def paint(d, T):
        d.rounded_rectangle(T.box(x0, y0, x1, y1), radius=T.s(r), fill=fill, outline=outline,
                            width=T.s(width) if outline is not None else 0)
    aa(cv, (x0 - 1, y0 - 1, x1 + 1, y1 + 1), paint, 2 if (x1 - x0) * (y1 - y0) > 400000 else 3)


def ellipse(cv, box, fill=None, outline=None, width=0):
    """Anti-aliased ellipse."""
    x0, y0, x1, y1 = box

    def paint(d, T):
        d.ellipse(T.box(x0, y0, x1, y1), fill=fill, outline=outline, width=T.s(width) if outline is not None else 0)
    aa(cv, (x0 - 1, y0 - 1, x1 + 1, y1 + 1), paint)


# --------------------------------------------------------------------------- text
_CAP = {}


def _cap(f):
    k = (f.path, f.size)
    if k not in _CAP:
        _CAP[k] = -f.getbbox("H", anchor="ls")[1]
    return _CAP[k]


def text_w(cv, s, size, weight="regular"):
    return int(math.ceil(font(weight, size * cv.u).getlength(str(s))))


def fit_text(cv, s, weight, size, max_w, min_scale=0.7):
    """Return (font, text) fitting max_w: shrink down to min_scale, then ellipsize with an ellipsis."""
    s = "" if s is None else str(s)
    px = max(1, int(round(size * cv.u)))
    f = font(weight, px)
    if max_w is None or f.getlength(s) <= max_w:
        return f, s
    lo = max(1, int(round(px * min_scale)))
    for p in range(px - 1, lo - 1, -1):
        f = font(weight, p)
        if f.getlength(s) <= max_w:
            return f, s
    f = font(weight, lo)
    if f.getlength("…") > max_w:
        return f, ""
    a, b = 0, len(s)
    while a < b:
        mid = (a + b + 1) // 2
        if f.getlength(s[:mid].rstrip() + "…") <= max_w:
            a = mid
        else:
            b = mid - 1
    return f, s[:a].rstrip() + "…"


def text(cv, x, y, s, size=2.6, weight="regular", fill=None, ha="l", va="t", max_w=None, min_scale=0.7):
    """Draw text. y = top of capitals (va t), centre of caps (m) or baseline (b). Returns drawn width in px."""
    f, s = fit_text(cv, s, weight, size, max_w, min_scale)
    if not s:
        return 0
    cap = _cap(f)
    base = y + cap if va == "t" else (y + cap / 2.0 if va == "m" else y)
    cv.draw.text((x, base), s, font=f, fill=cv.theme.fg if fill is None else fill, anchor={"l": "l", "m": "m", "r": "r"}[ha] + "s")
    return int(math.ceil(f.getlength(s)))


def stat(cv, x, y, value, label=None, unit=None, size=7.0, weight="bold", fill=None, ha="l", max_w=None, label_size=2.1):
    """Big number with optional small unit (baseline-aligned) and a dim label underneath. Returns (w, h)."""
    t = cv.theme
    fill = t.fg if fill is None else fill
    value = DASH if value is None else str(value)
    usz = size * 0.42
    gap = cv.u * 0.8 if unit else 0
    uw = text_w(cv, unit, usz, "semibold") if unit else 0
    vmax = None if max_w is None else max_w - uw - gap
    f, vs = fit_text(cv, value, weight, size, vmax, 0.5)
    vw = int(math.ceil(f.getlength(vs)))
    total = vw + (gap + uw if unit else 0)
    x0 = x if ha == "l" else (x - total / 2.0 if ha == "m" else x - total)
    cap = _cap(f)
    cv.draw.text((x0, y + cap), vs, font=f, fill=fill, anchor="ls")
    if unit:
        text(cv, x0 + vw + gap, y + cap, unit, usz, "semibold", t.dim, va="b")
    h = cap
    if label:
        h += cv.u * 1.5
        text(cv, x0 if ha == "l" else (x if ha == "m" else x - total) + (total / 2.0 if ha == "m" else 0) * 0, y + h, label,
             label_size, "regular", t.dim, ha="l" if ha == "l" else "l", max_w=max(total, cv.u * 12) if max_w is None else max_w)
        h += label_size * cv.u
    return int(total), int(h)


# --------------------------------------------------------------------------- status marks
def status_dot(cv, cx, cy, r, state="ok"):
    """State mark: ok=filled circle, warn=diamond, bad=square with X, offline=hollow ring (shape + colour)."""
    t = cv.theme
    col = state_color(cv, state)
    state = state if state in STATES else "ok"

    def paint(d, T):
        if state == "ok":
            d.ellipse(T.box(cx - r, cy - r, cx + r, cy + r), fill=col)
        elif state == "warn":
            d.polygon([T.p(cx, cy - r * 1.2), T.p(cx + r * 1.2, cy), T.p(cx, cy + r * 1.2), T.p(cx - r * 1.2, cy)], fill=col)
        elif state == "bad":
            d.rounded_rectangle(T.box(cx - r, cy - r, cx + r, cy + r), radius=T.s(r * 0.28), fill=col)
            k, w = r * 0.5, max(1.5, r * 0.34)
            d.line([T.p(cx - k, cy - k), T.p(cx + k, cy + k)], fill=t.bg, width=T.s(w))
            d.line([T.p(cx - k, cy + k), T.p(cx + k, cy - k)], fill=t.bg, width=T.s(w))
        else:
            d.ellipse(T.box(cx - r, cy - r, cx + r, cy + r), outline=col, width=T.s(max(2, r * 0.32)))
    aa(cv, (cx - r * 1.4 - 1, cy - r * 1.4 - 1, cx + r * 1.4 + 1, cy + r * 1.4 + 1), paint)


def chip(cv, x, y, s, state="ok", size=2.1, ha="l"):
    """Pill with text, y = top. Returns (w, h). dark: tinted; paper-color: solid; paper: outline(ok/warn) / solid(bad)."""
    t = cv.theme
    f = font("semibold", size * cv.u)
    tw = int(math.ceil(f.getlength(s)))
    padx, h = int(size * cv.u * 0.62), int(size * cv.u * 1.9)
    w = tw + 2 * padx
    x0 = x if ha == "l" else (x - w // 2 if ha == "m" else x - w)
    col = state_color(cv, state)
    box = (x0, y, x0 + w, y + h)
    sw = cv.stroke(0.24)
    if t.name == "dark":
        rrect(cv, box, h / 2.0, fill=_mix(t.card, col, 0.2))
        tc = col if state != "offline" else t.dim
    elif t.name == "paper":
        if state == "bad":
            rrect(cv, box, h / 2.0, fill=t.fg)
            tc = t.bg
        else:
            rrect(cv, box, h / 2.0, fill=t.bg, outline=t.fg if state != "offline" else t.dim, width=sw * (2 if state == "warn" else 1))
            tc = t.fg if state != "offline" else t.dim
    else:
        if state == "offline":
            rrect(cv, box, h / 2.0, fill=t.bg, outline=t.dim, width=sw)
            tc = t.dim
        else:
            rrect(cv, box, h / 2.0, fill=col)
            tc = _on(cv, col) if state != "warn" else t.fg
    text(cv, x0 + padx, y + h / 2.0, s, size, "semibold", tc, va="m")
    return w, h


def badge(cv, x, y, s, size=1.9, ha="l", fill=None):
    """Neutral outlined tag (e.g. engine kind). y = top. Returns (w, h)."""
    t = cv.theme
    f = font("semibold", size * cv.u)
    tw = int(math.ceil(f.getlength(s)))
    padx, h = int(size * cv.u * 0.6), int(size * cv.u * 1.85)
    w = tw + 2 * padx
    x0 = x if ha == "l" else (x - w // 2 if ha == "m" else x - w)
    rrect(cv, (x0, y, x0 + w, y + h), cv.u * 0.6, outline=t.dim if t.name != "paper" else t.fg, width=cv.stroke(0.2))
    text(cv, x0 + padx, y + h / 2.0, s, size, "semibold", t.dim if fill is None else fill, va="m")
    return w, h


# --------------------------------------------------------------------------- bars
def bar(cv, box, frac, state="ok"):
    """Pill bar filled to frac (0..1). paper: ok grey, warn black, bad black+white stripes."""
    t = cv.theme
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    h = y1 - y0
    f = num(frac)
    f = 0.0 if f is None else max(0.0, min(1.0, f))
    bw = cv.stroke(0.24) if t.name != "dark" else 0
    rrect(cv, (x0, y0, x1, y1), h / 2.0, fill=t.track, outline=t.line if bw else None, width=bw)
    ix0, iy0, ix1, iy1 = x0 + bw, y0 + bw, x1 - bw, y1 - bw
    if f <= 0 or ix1 <= ix0:
        return
    ih = iy1 - iy0
    fw = max(ih * 0.9, (ix1 - ix0) * f) if f > 0.004 else 0
    fw = min(fw, ix1 - ix0)
    if fw <= 0:
        return
    col = state_color(cv, state)
    fb = (ix0, iy0, ix0 + int(fw), iy1)
    rrect(cv, fb, ih / 2.0, fill=col)
    if t.hatch and state == "bad":
        reg = cv.img.crop((fb[0], fb[1], fb[2], fb[3]))
        d = ImageDraw.Draw(reg)
        per = max(6, int(cv.u * 1.5))
        sw = max(2, int(cv.u * 0.5))
        for k in range(-ih, fb[2] - fb[0] + ih, per):
            d.line([(k, ih), (k + ih, 0)], fill=t.bg, width=sw)
        mask = Image.new("L", reg.size, 0)
        md = ImageDraw.Draw(mask)
        md.rounded_rectangle([0, 0, reg.size[0] - 1, reg.size[1] - 1], radius=int(ih / 2), fill=255)
        cv.img.paste(reg, (fb[0], fb[1]), mask)


def meter(cv, x, y, w, label, value_text, frac, state=None, size=2.3, bar_h=1.7, label_color=None):
    """Label (left) + value (right) over a bar. Returns bottom y."""
    t = cv.theme
    vw = text_w(cv, value_text, size, "semibold") if value_text else 0
    text(cv, x, y, label, size, "regular", label_color or t.dim, max_w=max(10, w - vw - cv.u * 1.5))
    if value_text:
        text(cv, x + w, y, value_text, size, "semibold", t.fg, ha="r")
    by = y + size * cv.u * 0.7 + cv.u * 1.5
    bh = int(bar_h * cv.u)
    bar(cv, (x, by, x + w, by + bh), frac, state or level(frac))
    return int(by + bh)


# --------------------------------------------------------------------------- layout
def inset(box, d):
    return (box[0] + d, box[1] + d, box[2] - d, box[3] - d)


def grid(box, n, min_w, gap=None, cell_h=None, max_cols=None):
    """Responsive grid: columns = as many cells of >= min_w as fit. Returns n boxes (may overflow bottom if cell_h fixed).
    cell_h None -> rows share the box height equally."""
    x0, y0, x1, y1 = box
    gap = 0 if gap is None else gap
    W, H = x1 - x0, y1 - y0
    n = max(0, int(n))
    cols = max(1, int((W + gap) // (min_w + gap)))
    if max_cols:
        cols = min(cols, max_cols)
    cols = max(1, min(cols, n)) if n else 1
    rows = max(1, int(math.ceil(n / float(cols))))
    cw = (W - gap * (cols - 1)) / float(cols)
    ch = cell_h if cell_h is not None else (H - gap * (rows - 1)) / float(rows)
    out = []
    for i in range(n):
        r, c = divmod(i, cols)
        cx, cy = x0 + c * (cw + gap), y0 + r * (ch + gap)
        out.append((int(round(cx)), int(round(cy)), int(round(cx + cw)), int(round(cy + ch))))
    return out


def split(box, fractions, gap=0, vertical=False):
    """Split box into parts by fractions (sum normalised). vertical=True stacks them top to bottom."""
    x0, y0, x1, y1 = box
    tot = float(sum(fractions)) or 1.0
    span = (y1 - y0) if vertical else (x1 - x0)
    avail = span - gap * (len(fractions) - 1)
    out, pos = [], (y0 if vertical else x0)
    for f in fractions:
        sz = avail * f / tot
        a, b = int(round(pos)), int(round(pos + sz))
        out.append((x0, a, x1, b) if vertical else (a, y0, b, y1))
        pos += sz + gap
    return out


def card(cv, box, title=None, pad=None, fill=None, border=None):
    """Panel. Returns the inner box (below the optional small-caps title)."""
    t = cv.theme
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    bw = cv.stroke(t.border) if t.border else 0
    if border is not None:
        bw = cv.stroke(border) if border else 0
    rrect(cv, (x0, y0, x1, y1), fill=t.card if fill is None else fill,
          outline=t.line if bw else None, width=bw)
    pad = int(cv.u * 2.2) if pad is None else int(pad)
    ix0, iy0, ix1, iy1 = x0 + pad + bw, y0 + pad + bw, x1 - pad - bw, y1 - pad - bw
    if title:
        text(cv, ix0, iy0, str(title).upper(), 1.9, "semibold", t.dim, max_w=ix1 - ix0)
        iy0 += int(cv.u * 1.9 + cv.u * 1.6)
    return (ix0, iy0, ix1, iy1)


def section_label(cv, x, y, s, w=None):
    """Small caps label followed by a rule (when w given). Returns bottom y."""
    t = cv.theme
    tw = text(cv, x, y, str(s).upper(), 1.9, "semibold", t.dim, max_w=w)
    if w:
        ry = int(y + _cap(font("semibold", 1.9 * cv.u)) / 2.0)
        sw = cv.stroke(0.2)
        cv.draw.rectangle([x + tw + cv.u * 1.4, ry - sw // 2, x + w, ry - sw // 2 + sw - 1], fill=t.line if t.name != "dark" else t.line)
    return int(y + 1.9 * cv.u * 0.75 + cv.u * 1.4)


def empty_state(cv, box, title, hint=None):
    """Centered 'nothing here' panel with a simple glyph, title and optional hint."""
    t = cv.theme
    x0, y0, x1, y1 = box
    inner = card(cv, box, pad=cv.u * 2)
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    r = cv.u * 3.2
    top = cy - r - cv.u * 3
    ellipse(cv, (cx - r, top - r, cx + r, top + r), outline=t.dim, width=cv.stroke(0.4))
    cv.draw.line([(cx - r * 0.45, top), (cx + r * 0.45, top)], fill=t.dim, width=cv.stroke(0.4))
    text(cv, cx, cy + cv.u * 1.2, title, 3.4, "semibold", t.fg, ha="m", max_w=(x1 - x0) - cv.u * 6)
    if hint:
        text(cv, cx, cy + cv.u * 6.2, hint, 2.3, "regular", t.dim, ha="m", max_w=(x1 - x0) - cv.u * 6)
    return inner


# --------------------------------------------------------------------------- chrome
def _epoch(now):
    try:
        return now.timestamp()
    except Exception:
        return 0.0


def battery_chip(cv, x_right, cy, battery):
    """Small battery glyph + percent, right-aligned at x_right, vertically centred on cy. Returns its width."""
    try:
        pct, charging = int(battery[0]), bool(battery[1])
    except (TypeError, ValueError, IndexError):
        return 0
    pct = max(0, min(100, pct))
    t = cv.theme
    u = cv.u
    st = "bad" if (pct <= 15 and not charging) else ("warn" if pct <= 30 and not charging else "ok")
    label = "%d%%" % pct
    tw = text_w(cv, label, 2.3, "semibold")
    bw_, bh_ = u * 4.6, u * 2.4
    total = int(bw_ + u * 0.5 + u * 1.0 + tw)
    x0 = x_right - total
    sw = cv.stroke(0.22)
    rrect(cv, (x0, cy - bh_ / 2, x0 + bw_, cy + bh_ / 2), u * 0.5, outline=t.fg, width=sw)
    cv.draw.rectangle([x0 + bw_, cy - bh_ * 0.18, x0 + bw_ + u * 0.5, cy + bh_ * 0.18], fill=t.fg)
    inner = bw_ - 2 * sw - u * 0.4
    fw = max(u * 0.4, inner * pct / 100.0)
    col = t.fg if t.name == "paper" else state_color(cv, st)
    cv.draw.rectangle([x0 + sw + u * 0.2, cy - bh_ / 2 + sw + u * 0.2, x0 + sw + u * 0.2 + fw, cy + bh_ / 2 - sw - u * 0.2], fill=col)
    if charging:
        bx, by = x0 + bw_ / 2, cy
        k = bh_ * 0.5
        pts = [(bx + k * 0.15, by - k), (bx - k * 0.55, by + k * 0.15), (bx, by + k * 0.15), (bx - k * 0.15, by + k),
               (bx + k * 0.55, by - k * 0.15), (bx, by - k * 0.15)]
        cv.draw.polygon(pts, fill=t.bg, outline=t.fg)
    text(cv, x_right, cy, label, 2.3, "semibold", t.fg, ha="r", va="m")
    return total


def header(cv, title, show_time=True):
    """Title left (with accent tick), HH:MM right (+ battery chip). Returns the y below the header rule."""
    t = cv.theme
    m = cv.margin
    cy = m + cv.u * 3.0
    tick = cv.px(1.0)
    cv.draw.rectangle([m, cy - cv.u * 2.0, m + tick, cy + cv.u * 2.0], fill=t.accent)
    right = cv.w - m
    if show_time:
        right -= text(cv, right, cy, cv.now.strftime("%H:%M"), 4.4, "semibold", t.fg, ha="r", va="m")
        right -= cv.u * 2.6
    if cv.battery is not None:
        right -= battery_chip(cv, right, cy, cv.battery) + cv.u * 1.0
    text(cv, m + tick + cv.u * 1.6, cy, title, 4.4, "bold", t.fg, va="m", max_w=right - m - cv.u * 4)
    ry = int(cy + cv.u * 4.2)
    sw = cv.stroke(0.28)
    cv.draw.rectangle([m, ry, cv.w - m, ry + sw - 1], fill=t.line)
    return ry + sw


def footer(cv, snap):
    """Wordmark left; errors chip, STALE chip, 'updated N s ago' right. Returns the y of the footer's top edge."""
    t = cv.theme
    m = cv.margin
    snap = as_dict(snap)
    fh = int(cv.u * 4.4)
    ty = cv.h - m - fh
    sw = cv.stroke(0.28)
    cv.draw.rectangle([m, ty, cv.w - m, ty + sw - 1], fill=t.line)
    cy = ty + sw + (fh - sw) / 2.0 + cv.u * 0.3
    # wordmark: tiny page glyph + name
    gs = cv.u * 1.7
    rrect(cv, (m, cy - gs, m + gs * 1.5, cy + gs), cv.u * 0.4, outline=t.fg, width=cv.stroke(0.24))
    for i, wd in enumerate((0.75, 0.55)):
        ly = cy - gs * 0.35 + i * gs * 0.7
        cv.draw.rectangle([m + gs * 0.3, ly - 1, m + gs * 0.3 + gs * wd, ly + cv.stroke(0.2) - 2], fill=t.accent if i == 0 else t.fg)
    text(cv, m + gs * 1.5 + cv.u * 1.4, cy, "TokPaper", 2.5, "semibold", t.fg, va="m")
    # right side, laid out right-to-left
    right = cv.w - m
    ts = num(snap.get("ts"))
    errs = as_dict(snap.get("errors"))
    if errs:
        w, h = chip(cv, right, cy - cv.u * 1.9 * 0.95, "%d error%s" % (len(errs), "" if len(errs) == 1 else "s"), "bad", 1.9, ha="r")
        right -= w + cv.u * 1.6
    if ts is None or ts <= 0:
        text(cv, right, cy, "no data yet", 2.3, "regular", t.dim, ha="r", va="m")
        return ty
    age = max(0.0, _epoch(cv.now) - ts)
    stale = age > 120
    if stale:
        w, h = chip(cv, right, cy - cv.u * 1.9 * 0.95, "STALE", "bad", 1.9, ha="r")
        right -= w + cv.u * 1.6
    text(cv, right, cy, "updated %s ago" % fmt_age(age), 2.3, "semibold" if stale else "regular", t.fg if stale else t.dim,
         ha="r", va="m")
    return ty


def chrome(cv, title, snap=None, show_time=True):
    """Draw header + footer and return the free body box (x0, y0, x1, y1)."""
    top = header(cv, title, show_time)
    bot = footer(cv, snap)
    g = int(cv.u * 2.2)
    return (cv.margin, top + g, cv.w - cv.margin, bot - g)


# --------------------------------------------------------------------------- weather icons
def weather_icon(cv, cx, cy, size, code, is_day=True):
    """Simple shape icon (WMO code) centred on cx, cy; size = px width. No fonts/images."""
    t = cv.theme
    c = num(code)
    c = -1 if c is None else int(c)
    if t.name == "dark":
        sun, cloud, cl_line, rain, snow = (255, 200, 64), (150, 162, 180), (150, 162, 180), (90, 170, 255), (220, 232, 245)
    elif t.name == "paper":
        sun, cloud, cl_line, rain, snow = 0, 255, 0, 0, 0
    else:
        sun, cloud, cl_line, rain, snow = (255, 140, 0), (255, 255, 255), (0, 0, 0), (0, 80, 220), (0, 0, 0)
    ink = t.fg
    lw = max(cv.stroke(0.3), size * 0.055)
    s = size

    kind = ("clear" if c == 0 else "partly" if c in (1, 2) else "cloud" if c == 3 else "fog" if c in (45, 48)
            else "rain" if (51 <= c <= 67 or 80 <= c <= 82) else "snow" if (71 <= c <= 77 or c in (85, 86))
            else "storm" if c >= 95 else "cloud")

    def sun_at(d, T, x, y, r, rays=True, fill=True):
        if rays:
            for k in range(8):
                a = k * math.pi / 4
                d.line([T.p(x + math.cos(a) * r * 1.4, y + math.sin(a) * r * 1.4), T.p(x + math.cos(a) * r * 1.85, y + math.sin(a) * r * 1.85)],
                       fill=sun if t.name != "paper" else ink, width=T.s(lw), joint="curve")
        d.ellipse(T.box(x - r, y - r, x + r, y + r), fill=sun if (fill and t.name != "paper") else (t.bg if t.name == "paper" else sun),
                  outline=ink if t.name == "paper" else None, width=T.s(lw))

    def moon_at(d, T, x, y, r):
        d.ellipse(T.box(x - r, y - r, x + r, y + r), fill=(sun if t.name != "paper" else t.bg), outline=ink if t.name == "paper" else None,
                  width=T.s(lw))
        d.ellipse(T.box(x - r * 0.15, y - r * 1.15, x + r * 1.6, y + r * 0.6), fill=t.card)
        if t.name == "paper":
            d.arc(T.box(x - r, y - r, x + r, y + r), 100, 260, fill=ink, width=T.s(lw))

    def cloud_at(d, T, x, y, w):
        h = w * 0.55
        col_o = cl_line if t.name != "dark" else None
        pieces = [(x - w * 0.22, y + h * 0.05, w * 0.22), (x + w * 0.04, y - h * 0.18, w * 0.28), (x + w * 0.3, y + h * 0.1, w * 0.19)]
        base = (x - w * 0.42, y + h * 0.1, x + w * 0.49, y + h * 0.42)
        if col_o is not None:  # outline pass then fill pass to merge the silhouette
            ow = T.s(lw)
            for (px, py, pr) in pieces:
                d.ellipse(T.box(px - pr - lw, py - pr - lw, px + pr + lw, py + pr + lw), fill=col_o)
            d.rounded_rectangle(T.box(base[0] - lw, base[1] - lw, base[2] + lw, base[3] + lw), radius=T.s(h * 0.16), fill=col_o)
        for (px, py, pr) in pieces:
            d.ellipse(T.box(px - pr, py - pr, px + pr, py + pr), fill=cloud)
        d.rounded_rectangle(T.box(*base), radius=T.s(h * 0.16), fill=cloud)

    def box_of(k):
        return (cx - s * 0.8, cy - s * 0.8, cx + s * 0.8, cy + s * 0.8)

    def paint(d, T):
        if kind == "clear":
            if is_day:
                sun_at(d, T, cx, cy, s * 0.24)
            else:
                moon_at(d, T, cx, cy, s * 0.3)
        elif kind == "partly":
            if is_day:
                sun_at(d, T, cx - s * 0.17, cy - s * 0.17, s * 0.17)
            else:
                moon_at(d, T, cx - s * 0.17, cy - s * 0.17, s * 0.2)
            cloud_at(d, T, cx + s * 0.07, cy + s * 0.1, s * 0.72)
        elif kind == "cloud":
            cloud_at(d, T, cx, cy, s * 0.86)
        elif kind == "fog":
            cloud_at(d, T, cx, cy - s * 0.12, s * 0.7)
            for i, (a, b) in enumerate(((-0.34, 0.34), (-0.22, 0.42), (-0.34, 0.26))):
                yy = cy + s * (0.2 + i * 0.12)
                d.line([T.p(cx + s * a, yy), T.p(cx + s * b, yy)], fill=ink, width=T.s(lw), joint="curve")
        elif kind in ("rain", "storm"):
            cloud_at(d, T, cx, cy - s * 0.14, s * 0.78)
            if kind == "storm":
                bx, by = cx, cy + s * 0.08
                d.polygon([T.p(bx + s * 0.06, by), T.p(bx - s * 0.12, by + s * 0.2), T.p(bx - s * 0.01, by + s * 0.2),
                           T.p(bx - s * 0.08, by + s * 0.4), T.p(bx + s * 0.14, by + s * 0.15), T.p(bx + s * 0.03, by + s * 0.15)],
                          fill=sun if t.name != "paper" else ink)
            else:
                for dx in (-0.22, 0.0, 0.22):
                    d.line([T.p(cx + s * dx + s * 0.05, cy + s * 0.13), T.p(cx + s * dx - s * 0.05, cy + s * 0.34)],
                           fill=rain, width=T.s(lw * 1.1), joint="curve")
        elif kind == "snow":
            cloud_at(d, T, cx, cy - s * 0.14, s * 0.78)
            for dx in (-0.22, 0.0, 0.22):
                px, py = cx + s * dx, cy + s * 0.27
                for a in (0, 60, 120):
                    r = math.radians(a)
                    d.line([T.p(px - math.cos(r) * s * 0.07, py - math.sin(r) * s * 0.07),
                            T.p(px + math.cos(r) * s * 0.07, py + math.sin(r) * s * 0.07)], fill=snow, width=T.s(lw * 0.8))
    aa(cv, box_of(kind), paint, 3)


# --------------------------------------------------------------------------- misc
def hline(cv, x0, x1, y, color=None, width=0.28):
    """Horizontal rule (>= 2 px)."""
    sw = cv.stroke(width)
    cv.draw.rectangle([x0, y, x1, y + sw - 1], fill=cv.theme.line if color is None else color)


def _hm(s):
    """'HH:MM' -> minutes since midnight (None if unparsable)."""
    try:
        a, b = str(s).split(":")[:2]
        return int(a) * 60 + int(b[:2])
    except (ValueError, TypeError):
        return None


def hours_is_day(hours, daily=None):
    """Day/night flag per hourly entry -> list[bool]. Uses hour["is_day"] if not None; else derives from that day's
    daily sunrise/sunset (>= sunrise and < sunset; the day index advances each time the clock wraps past midnight);
    else assumes day. Shared by the overview strip and the weather screen."""
    hours, daily = as_list(hours), as_list(daily)
    out, day, prev = [], 0, None
    for h in hours:
        h = h if isinstance(h, dict) else {}
        m = _hm(h.get("time"))
        if m is not None and prev is not None and m < prev:
            day += 1
        if m is not None:
            prev = m
        flag = h.get("is_day")
        if flag is None:
            d = daily[day] if day < len(daily) and isinstance(daily[day], dict) else {}
            sr, ss = _hm(d.get("sunrise")), _hm(d.get("sunset"))
            flag = (m is None or sr is None or ss is None) or (sr <= m < ss)
        out.append(bool(flag))
    return out


def home_icon(cv, cx, cy, size, kind, on=True, color=None):
    """Smart-home glyph centred on cx, cy (size = px box). kind: light plug switch temperature climate humidity power energy
    door lock motion fan cover (anything else = dot). on=True draws filled, False outline. color default theme fg."""
    t = cv.theme
    col = t.fg if color is None else color
    s = float(size)
    lw = max(cv.stroke(0.22), s * 0.09)
    bgc = t.card

    def paint(d, T):
        def fillc():
            return col if on else None

        def outl():
            return None if on else col

        def circ(x, y, r, fill=None, width=None):
            d.ellipse(T.box(x - r, y - r, x + r, y + r), fill=fill, outline=None if fill else col, width=T.s(width or lw))

        def rect(x0, y0, x1, y1, r, fill=None, width=None):
            d.rounded_rectangle(T.box(x0, y0, x1, y1), radius=T.s(r), fill=fill, outline=None if fill else col, width=T.s(width or lw))

        def line(pts, w=None):
            d.line([T.p(*p) for p in pts], fill=col, width=T.s(w or lw), joint="curve")

        if kind == "light":
            circ(cx, cy - s * 0.1, s * 0.32, fillc())
            rect(cx - s * 0.14, cy + s * 0.27, cx + s * 0.14, cy + s * 0.46, s * 0.04, col)
        elif kind == "plug":
            rect(cx - s * 0.27, cy - s * 0.02, cx + s * 0.27, cy + s * 0.42, s * 0.09, fillc())
            line([(cx - s * 0.12, cy - s * 0.4), (cx - s * 0.12, cy - s * 0.02)])
            line([(cx + s * 0.12, cy - s * 0.4), (cx + s * 0.12, cy - s * 0.02)])
        elif kind == "switch":
            rect(cx - s * 0.44, cy - s * 0.22, cx + s * 0.44, cy + s * 0.22, s * 0.22, fillc())
            kx = cx + s * 0.22 if on else cx - s * 0.22
            circ(kx, cy, s * 0.13, bgc if on else col)
        elif kind in ("temperature", "climate"):
            rect(cx - s * 0.1, cy - s * 0.46, cx + s * 0.1, cy + s * 0.16, s * 0.1, fillc())
            circ(cx, cy + s * 0.27, s * 0.22, col)
        elif kind == "humidity":
            d.polygon([T.p(cx, cy - s * 0.5), T.p(cx - s * 0.28, cy + s * 0.04), T.p(cx + s * 0.28, cy + s * 0.04)], fill=col)
            circ(cx, cy + s * 0.18, s * 0.28, col)
        elif kind in ("power", "energy"):
            d.polygon([T.p(cx + s * 0.1, cy - s * 0.48), T.p(cx - s * 0.26, cy + s * 0.06), T.p(cx - s * 0.02, cy + s * 0.06),
                       T.p(cx - s * 0.1, cy + s * 0.48), T.p(cx + s * 0.26, cy - s * 0.1), T.p(cx + s * 0.02, cy - s * 0.1)],
                      fill=col)
        elif kind == "door":
            if on:  # open: frame + swung panel
                rect(cx - s * 0.28, cy - s * 0.46, cx + s * 0.28, cy + s * 0.46, s * 0.03)
                d.polygon([T.p(cx - s * 0.28, cy - s * 0.46), T.p(cx + s * 0.06, cy - s * 0.34), T.p(cx + s * 0.06, cy + s * 0.34),
                           T.p(cx - s * 0.28, cy + s * 0.46)], fill=col)
            else:
                rect(cx - s * 0.28, cy - s * 0.46, cx + s * 0.28, cy + s * 0.46, s * 0.03, col)
                circ(cx + s * 0.14, cy + s * 0.02, s * 0.06, bgc)
        elif kind == "lock":
            rect(cx - s * 0.3, cy - s * 0.02, cx + s * 0.3, cy + s * 0.44, s * 0.06, col)
            r = s * 0.19
            if on:  # locked: closed shackle
                d.arc(T.box(cx - r, cy - s * 0.02 - r * 1.5, cx + r, cy - s * 0.02 + r * 0.5), 180, 360, fill=col, width=T.s(lw))
                line([(cx - r, cy - s * 0.02 - r * 0.5), (cx - r, cy)])
                line([(cx + r, cy - s * 0.02 - r * 0.5), (cx + r, cy)])
            else:  # unlocked: shackle swung open
                d.arc(T.box(cx - r, cy - s * 0.02 - r * 1.5 - s * 0.12, cx + r, cy - s * 0.02 + r * 0.5 - s * 0.12), 180, 360, fill=col, width=T.s(lw))
                line([(cx - r, cy - s * 0.02 - r * 0.5 - s * 0.12), (cx - r, cy - s * 0.02 - s * 0.1)])
                line([(cx + r, cy - s * 0.02 - r * 0.5 - s * 0.12), (cx + r, cy - s * 0.02 - s * 0.3)])
        elif kind == "motion":
            circ(cx - s * 0.3, cy + s * 0.1, s * 0.11, col)
            for r in (s * 0.3, s * 0.52):
                d.arc(T.box(cx - s * 0.3 - r, cy + s * 0.1 - r, cx - s * 0.3 + r, cy + s * 0.1 + r), -55, 20, fill=col, width=T.s(lw))
        elif kind == "fan":
            circ(cx, cy, s * 0.44)
            for a in (90, 210, 330):
                r = math.radians(a)
                d.line([T.p(cx, cy), T.p(cx + math.cos(r) * s * 0.34, cy - math.sin(r) * s * 0.34)], fill=col, width=T.s(lw * 1.2))
            circ(cx, cy, s * 0.07, col)
        elif kind == "cover":
            for i, hw in enumerate((0.42, 0.34, 0.26)):
                yy = cy - s * 0.3 + i * s * 0.28
                line([(cx - s * hw, yy), (cx + s * hw, yy)], lw * 1.1)
        else:
            circ(cx, cy, s * 0.2, col)

    aa(cv, (cx - s * 0.7, cy - s * 0.7, cx + s * 0.7, cy + s * 0.7), paint, 3)
