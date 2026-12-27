# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Weather: now (big temp + icon), next 24 h strip, 7-day rows with range bars, sunrise/sunset."""
from __future__ import annotations

from datetime import datetime

from .. import kit
from ..kit import as_dict, as_list, fmt_num, get, num, text, text_w

MINUS = "−"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _deg(v, nd=0, sign=True):
    f = num(v)
    if f is None:
        return kit.DASH
    s = "%.*f" % (nd, f)
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s.replace("-", MINUS) + ("°" if sign else "")


def _pop(v):
    f = num(v)
    return "%d%%" % round(f) if f is not None else kit.DASH


def _day_name(date, i):
    try:
        return "Today" if i == 0 else DAYS[datetime.strptime(str(date), "%Y-%m-%d").weekday()]
    except Exception:
        return str(date or kit.DASH)[:5]


def _hours(wx):
    return [h for h in as_list(wx.get("hourly")) if isinstance(h, dict)][:24]


def _days(wx):
    return [d for d in as_list(wx.get("daily")) if isinstance(d, dict)][:7]


# ----------------------------------------------------------------------------- now
def _now_card(cv, box, wx, days, horizontal):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, pad=u * 2.4)
    W, H = ix1 - ix0, iy1 - iy0
    d0 = days[0] if days else {}
    facts = []
    if num(wx.get("feels")) is not None:
        facts.append(("FEELS LIKE", _deg(wx.get("feels"))))
    if num(wx.get("humidity")) is not None:
        facts.append(("HUMIDITY", "%s%%" % fmt_num(wx.get("humidity"))))
    if num(wx.get("wind")) is not None:
        facts.append(("WIND", "%s km/h" % fmt_num(wx.get("wind"))))
    if d0.get("sunrise"):
        facts.append(("SUNRISE", str(d0.get("sunrise"))))
    if d0.get("sunset"):
        facts.append(("SUNSET", str(d0.get("sunset"))))
    fcols = 3 if W >= u * 62 else 2
    frows = -(-len(facts) // fcols)
    fact_h = frows * u * 8.6 + u * 2.5
    # hero: icon + temperature + description
    avail_h = H - fact_h - u * 2.5
    k = max(0.6, min(avail_h / (u * 22.0), W / (u * 44.0), 1.6))
    isz = 15.0 * k * u
    kit.weather_icon(cv, ix0 + isz / 2.0, iy0 + isz / 2.0 + u * 0.5, isz, wx.get("code"), bool(wx.get("is_day", True)))
    tx = ix0 + isz + u * 2.2 * k
    tsz = 16.0 * k
    text(cv, tx - u * 0.6, iy0 + u * 1.0 * k, _deg(wx.get("temp")), tsz, "bold", t.fg, max_w=ix1 - tx)
    y = iy0 + isz + u * 2.4 * k
    desc = wx.get("desc")
    if desc:
        dw = text(cv, ix0, y, str(desc), 3.6 * k, "semibold", t.fg, max_w=W)
        city = wx.get("name")
        if city and W - dw > u * 9:
            text(cv, ix0 + dw + u * 2.0, y + 0.5 * u, str(city), 2.4, "regular", t.dim, max_w=W - dw - u * 2.0)
        y += 3.6 * k * u * 0.7 + u * 1.6 * k
    if d0 and (num(d0.get("tmax")) is not None or num(d0.get("tmin")) is not None):
        w1 = text(cv, ix0, y, "H %s" % _deg(d0.get("tmax")), 2.7 * k, "semibold", t.fg)
        text(cv, ix0 + w1 + u * 2.5, y, "L %s" % _deg(d0.get("tmin")), 2.7 * k, "semibold", t.dim)
    # facts at the bottom
    fy = iy1 - fact_h + u * 3.5
    if facts:
        kit.hline(cv, ix0, ix1, int(fy - u * 1.8))
    cw = W / float(fcols)
    for i, (lab, val) in enumerate(facts):
        r, c = divmod(i, fcols)
        cx, cy = ix0 + c * cw, fy + r * u * 8.6
        text(cv, cx, cy, lab, 1.8, "semibold", t.dim, max_w=cw - u)
        text(cv, cx, cy + u * 3.0, val, 3.1, "semibold", t.fg, max_w=cw - u * 1.5)


# ----------------------------------------------------------------------------- hourly
def _hourly_card(cv, box, hours, flags=None):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title="Next 24 hours", pad=u * 2.2)
    W, H = ix1 - ix0, iy1 - iy0
    if not hours:
        return text(cv, ix0, iy0, "no hourly data", 2.4, "regular", t.dim)
    per = 12 if len(hours) > 12 else max(1, len(hours))
    rows = -(-len(hours) // per)
    rh = (H - (rows - 1) * u * 3.0) / float(rows)
    cw = W / float(per)
    ks = max(0.6, min(1.5, rh / (u * 14.0), cw / (u * 7.4)))
    temps = [num(h.get("temp")) for h in hours]
    temps = [x for x in temps if x is not None]
    for i, h in enumerate(hours):
        r, c = divmod(i, per)
        cx = ix0 + c * cw + cw / 2.0
        y = iy0 + r * (rh + u * 3.0)
        hh = str(h.get("time") or "")[:2] if h.get("time") else kit.DASH
        text(cv, cx, y, hh + "h" if hh != kit.DASH else hh, 1.9 * ks, "semibold", t.dim, ha="m")
        isz = 4.8 * ks * u
        y2 = y + u * 3.2 * ks
        kit.weather_icon(cv, cx, y2 + isz / 2.0, isz, h.get("code"), (flags[i] if flags and i < len(flags) else True))
        y3 = y2 + isz + u * 1.8 * ks
        text(cv, cx, y3, _deg(h.get("temp")), 2.6 * ks, "semibold", t.fg, ha="m", max_w=cw - u * 0.4)
        p = num(h.get("pop"))
        text(cv, cx, y3 + u * 3.6 * ks, _pop(p), 1.9 * ks, "semibold" if (p or 0) >= 40 else "regular",
             t.fg if (p or 0) >= 40 else t.dim, ha="m", max_w=cw - u * 0.4)


# ----------------------------------------------------------------------------- daily
def _daily_card(cv, box, days):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title="7-day forecast", pad=u * 2.2)
    W, H = ix1 - ix0, iy1 - iy0
    if not days:
        return text(cv, ix0, iy0, "no daily data", 2.4, "regular", t.dim)
    n = len(days)
    rh = H / float(n)
    ks = max(0.6, min(1.5, rh / (u * 6.0), W / (u * 60.0)))
    los = [num(d.get("tmin")) for d in days if num(d.get("tmin")) is not None]
    his = [num(d.get("tmax")) for d in days if num(d.get("tmax")) is not None]
    lo_all = min(los + his) if (los or his) else 0
    hi_all = max(los + his) if (los or his) else 1
    span = max(1.0, hi_all - lo_all)
    ndw = text_w(cv, "Wed", 2.9 * ks, "semibold") + u * 3
    ndw = max(ndw, text_w(cv, "Today", 2.9 * ks, "semibold") + u * 1.5)
    isz = min(rh * 0.82, 5.6 * ks * u)
    tw = text_w(cv, "-88°", 2.9 * ks, "semibold") + u * 0.5
    pw = text_w(cv, "100%", 2.3 * ks, "regular") + u * 0.5
    for i, d in enumerate(days):
        cy = iy0 + i * rh + rh / 2.0
        if i:
            kit.hline(cv, ix0, ix1, int(iy0 + i * rh), color=t.line, width=0.14)
        x = ix0
        text(cv, x, cy, _day_name(d.get("date"), i), 2.9 * ks, "semibold", t.fg, va="m")
        x += ndw
        kit.weather_icon(cv, x + isz / 2.0, cy, isz, d.get("code"), True)
        x += isz + u * 1.6
        p = num(d.get("pop"))
        text(cv, x + pw, cy, _pop(p), 2.3 * ks, "semibold" if (p or 0) >= 40 else "regular",
             t.fg if (p or 0) >= 40 else t.dim, ha="r", va="m")
        x += pw + u * 2.0
        # lo .... bar .... hi
        text(cv, x + tw, cy, _deg(d.get("tmin")), 2.9 * ks, "regular", t.dim, ha="r", va="m")
        hx = ix1
        text(cv, hx, cy, _deg(d.get("tmax")), 2.9 * ks, "semibold", t.fg, ha="r", va="m")
        bx0, bx1 = x + tw + u * 1.6, hx - tw - u * 1.6
        if bx1 - bx0 > u * 6:
            bh = max(4, int(1.2 * ks * u))
            kit.rrect(cv, (bx0, cy - bh / 2.0, bx1, cy + bh / 2.0), bh / 2.0, fill=t.track)
            lo, hi = num(d.get("tmin")), num(d.get("tmax"))
            if lo is not None and hi is not None:
                a = bx0 + (bx1 - bx0) * (lo - lo_all) / span
                b = bx0 + (bx1 - bx0) * (hi - lo_all) / span
                b = max(b, a + bh)
                kit.rrect(cv, (a, cy - bh / 2.0, min(b, bx1), cy + bh / 2.0), bh / 2.0, fill=t.accent)


def draw(cv, snap, now):
    u = cv.u
    body = kit.chrome(cv, "Weather", snap)
    wx = get(snap, "weather")
    if not isinstance(wx, dict) or not (wx.get("temp") is not None or wx.get("desc") or wx.get("hourly") or wx.get("daily")):
        err = as_dict(get(snap, "errors")).get("weather")
        return kit.empty_state(cv, body, "Weather unavailable", str(err) if err else "Set [weather] lat/lon in the config")
    hours, days = _hours(wx), _days(wx)
    x0, y0, x1, y1 = body
    gap = cv.gap
    if cv.portrait:
        H = y1 - y0
        nowh = min(H * 0.35, u * 46)
        hrh = min(H * 0.27, u * 40) if len(hours) > 12 else min(H * 0.17, u * 24)
        _now_card(cv, (x0, y0, x1, int(y0 + nowh)), wx, days, False)
        yb = int(y0 + nowh + gap)
        _hourly_card(cv, (x0, yb, x1, int(yb + hrh)), hours, kit.hours_is_day(hours, wx.get("daily")))
        yb = int(yb + hrh + gap)
        _daily_card(cv, (x0, yb, x1, y1), days)
    else:
        lw = (x1 - x0) * 0.34
        _now_card(cv, (x0, y0, int(x0 + lw), y1), wx, days, True)
        rx = int(x0 + lw + gap)
        H = y1 - y0
        hrh = H * 0.42
        _hourly_card(cv, (rx, y0, x1, int(y0 + hrh)), hours, kit.hours_is_day(hours, wx.get("daily")))
        _daily_card(cv, (rx, int(y0 + hrh + gap), x1, y1), days)
