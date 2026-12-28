# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Overview: the 'glance' page - clock, weather, GPU status grid and summary tiles."""
from __future__ import annotations

from .. import kit
from ..kit import as_dict, as_list, fmt_gb, fmt_num, get, level, num, text, text_w

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
MINUS = "−"


def _deg(v, nd=0):
    f = num(v)
    if f is None:
        return kit.DASH
    s = "%.*f" % (nd, f)
    if s.startswith("-") and float(s) == 0:
        s = s[1:]
    return s.replace("-", MINUS) + "°"


def _date(now):
    return "%s, %d %s" % (_DAYS[now.weekday()], now.day, _MONTHS[now.month - 1])


# ----------------------------------------------------------------------------- hero
def _weather_block(cv, x, y, w, wx, k, stacked, tall):
    """Weather summary in box starting at (x, y), width w. Returns used height."""
    t = cv.theme
    u = cv.u
    temp = _deg(wx.get("temp"))
    isz = (9.5 if stacked else 8.5) * k
    tsz = (13.0 if stacked else 9.5) * k
    kit.weather_icon(cv, x + isz * u / 2.0, y + isz * u / 2.0, isz * u, wx.get("code"), bool(wx.get("is_day", True)))
    tx = x + isz * u + u * 1.8
    cap = tsz * u * 0.7
    text(cv, tx, y + isz * u / 2.0 - cap / 2.0, temp, tsz, "bold", t.fg, max_w=w - (tx - x))
    yy = y + max(isz * u, cap) + u * 1.6
    desc = wx.get("desc") or ""
    if desc:
        dw = text(cv, x, yy, desc, 2.9 * min(k, 1.25), "semibold", t.fg, max_w=w)
        city = wx.get("name")
        if city and w - dw > u * 9:
            text(cv, x + dw + u * 1.6, yy + 0.35 * u, str(city), 2.1, "regular", t.dim, max_w=w - dw - u * 1.6)
        yy += 2.9 * min(k, 1.25) * u * 0.7 + u * 1.6
    d0 = as_list(wx.get("daily"))
    d0 = d0[0] if d0 and isinstance(d0[0], dict) else {}
    hi, lo = num(d0.get("tmax")), num(d0.get("tmin"))
    if hi is not None or lo is not None:
        sz = 2.5 * min(k, 1.25)
        text(cv, x, yy, "H %s" % _deg(hi), sz, "semibold", t.fg)
        text(cv, x + u * 11 * min(k, 1.25), yy, "L %s" % _deg(lo), sz, "semibold", t.dim)
        yy += sz * u * 0.7 + u * 1.6
    if tall:
        bits = []
        if num(wx.get("feels")) is not None:
            bits.append("Feels %s" % _deg(wx.get("feels")))
        if num(wx.get("humidity")) is not None:
            bits.append("%s%% hum." % fmt_num(wx.get("humidity")))
        if num(wx.get("wind")) is not None:
            bits.append("%s km/h" % fmt_num(wx.get("wind")))
        if bits:
            text(cv, x, yy, "  \u00b7  ".join(bits), 2.3, "regular", t.dim, max_w=w)
            yy += 2.3 * u * 0.7 + u * 1.3
    return int(yy - y)


def _hero(cv, box, snap, now, k, stacked):
    t = cv.theme
    u = cv.u
    inner = kit.card(cv, box, pad=u * 2.6)
    ix0, iy0, ix1, iy1 = inner
    wx = snap.get("weather")
    wx = wx if isinstance(wx, dict) and (wx.get("temp") is not None or wx.get("desc")) else None
    clock = now.strftime("%H:%M")
    cw_weight = "light" if t.name == "dark" else "bold"
    W, H = ix1 - ix0, iy1 - iy0
    if wx and not stacked:
        wblock_w = u * 25 * min(k, 1.3)
        avail = W - wblock_w - u * 3
    else:
        wblock_w = W
        avail = W
    size = 22.0 * k
    while size > 6 and text_w(cv, clock, size, cw_weight) > avail:
        size *= 0.96
    if stacked:
        size = min(size, 26 * k)
    ccap = size * u * 0.7
    # vertical composition of the clock stack
    dsz = 3.1 * min(k, 1.3)
    stack_h = ccap + u * 2.6 + dsz * u * 0.7
    if wx and stacked:
        # clock stack at top, rule, weather below
        est = stack_h + u * 6.2 + u * 36 * k
        top = iy0 + max(u * 0.5, (H - est) / 2.0 if H < est + u * 30 else u * 1.0)
        text(cv, ix0 - u * 0.4, top, clock, size, cw_weight, t.fg)
        text(cv, ix0, top + ccap + u * 2.6, _date(now), dsz, "semibold", t.dim, max_w=W)
        ry = int(top + stack_h + u * 3.0)
        kit.hline(cv, ix0, ix1, ry)
        wy = ry + u * 3.2
        wh = _weather_block(cv, ix0, wy, W, wx, k * 1.0, True, (iy1 - wy) > u * 34)
        if iy1 - (wy + wh) > u * 18:
            _hourly_strip(cv, ix0, ix1, iy1 - u * 19.5, wx)
    else:
        top = iy0 + (H - stack_h) / 2.0
        if wx:
            top = iy0 + max(0, (H - stack_h) / 2.0)
            text(cv, ix0 - u * 0.4, top, clock, size, cw_weight, t.fg)
            text(cv, ix0, top + ccap + u * 2.6, _date(now), dsz, "semibold", t.dim, max_w=avail)
            wx0 = ix1 - wblock_w
            sw = cv.stroke(0.28)
            cv.draw.rectangle([wx0 - u * 1.5, iy0 + u * 0.5, wx0 - u * 1.5 + sw - 1, iy1 - u * 0.5], fill=t.line)
            _weather_block(cv, wx0 + u * 1.0, iy0 + max(0, (H - u * 20 * min(k, 1.3)) / 2.0), wblock_w - u * 1.0, wx, min(k, 1.3), False, False)
        else:
            text(cv, (ix0 + ix1) / 2.0, top, clock, size, cw_weight, t.fg, ha="m")
            text(cv, (ix0 + ix1) / 2.0, top + ccap + u * 2.6, _date(now), dsz, "semibold", t.dim, ha="m", max_w=W)
            if W > u * 30:
                text(cv, (ix0 + ix1) / 2.0, iy1 - u * 1.2, "weather not configured", 2.1, "regular", t.dim, ha="m", va="b")


# ----------------------------------------------------------------------------- summary tiles
def _tile(cv, box, title, value, unit, sub, state, k, extra=None, extra_state="bad"):
    t = cv.theme
    u = cv.u
    inner = kit.card(cv, box, title=title, pad=u * 2.0)
    ix0, iy0, ix1, iy1 = inner
    # status mark at the top-right of the title row
    r = u * 1.05
    bx0, by0 = box[0], box[1]
    kit.status_dot(cv, box[2] - u * 2.0 - r * 1.2 - cv.stroke(t.border or 0), iy0 - u * 1.6 - 1.9 * u * 0.35 - u * 0.2, r, state)
    size = min(8.4 * k, max(4.0, ((iy1 - iy0) / u - 6.0) / 0.7 * 0.62))
    w, h = kit.stat(cv, ix0, iy0, value, unit=unit, size=size, max_w=ix1 - ix0)
    y = iy0 + h + u * 2.6
    if sub:
        text(cv, ix0, y, sub, 2.4, "regular", t.dim, max_w=ix1 - ix0)
        y += 2.4 * u * 0.7 + u * 1.5
    if extra and y + 2.4 * u * 0.7 <= iy1 + u * 0.5:
        text(cv, ix0, y, extra, 2.4, "semibold", kit.state_color(cv, extra_state) if t.name != "paper" else t.fg, max_w=ix1 - ix0)


def _tiles_data(snap):
    engines = [e for e in as_list(snap.get("engines")) if isinstance(e, dict)]
    out = []
    # engines
    if engines:
        up = sum(1 for e in engines if e.get("up"))
        tok = [num(e.get("tok_s")) for e in engines if e.get("up")]
        tok = [x for x in tok if x is not None]
        st = "ok" if up == len(engines) else ("warn" if up else "bad")
        sub = ("%s tok/s now" % fmt_num(sum(tok))) if tok else "no throughput data"
        down = [str(e.get("name") or "?") for e in engines if not e.get("up")]
        out.append(("Engines", "%d/%d" % (up, len(engines)), "up", sub, st, ("Down: " + ", ".join(down)) if down else None))
    else:
        out.append(("Engines", kit.DASH, None, "No engines configured", "offline", None))
    # proxmox
    px = snap.get("proxmox")
    errs = as_dict(snap.get("errors"))
    counts = as_dict(get(px, "counts", default={})) if isinstance(px, dict) else {}
    if counts.get("total") is not None:
        run, tot = int(num(counts.get("running"), 0)), int(num(counts.get("total"), 0))
        nodes = [n for n in as_list(get(px, "nodes")) if isinstance(n, dict)]
        cpu = num(nodes[0].get("cpu_pct")) if nodes else None
        sub = "%d stopped" % max(0, tot - run) if tot > run else "all guests running"
        if cpu is not None:
            sub += "  ·  CPU %s%%" % fmt_num(cpu)
        out.append(("Proxmox", "%d/%d" % (run, tot), "running", sub, "ok", None))
    elif "proxmox" in errs:
        out.append(("Proxmox", kit.DASH, None, "Proxmox unreachable", "bad", None))
    else:
        out.append(("Proxmox", kit.DASH, None, "Not configured", "offline", None))
    # services
    svcs = [s for s in as_list(snap.get("services")) if isinstance(s, dict)]
    if svcs:
        up = sum(1 for s in svcs if s.get("up"))
        down = [str(s.get("name") or "?") for s in svcs if not s.get("up")]
        st = "ok" if not down else ("bad" if len(down) * 2 >= len(svcs) else "warn")
        extra = None
        if down:
            extra = "Down: " + ", ".join(down[:3]) + ("  +%d" % (len(down) - 3) if len(down) > 3 else "")
        out.append(("Services", "%d/%d" % (up, len(svcs)), "up", "all checks passing" if not down else "%d failing" % len(down), st, extra))
    else:
        out.append(("Services", kit.DASH, None, "No services configured", "offline", None))
    # errors
    n = len(errs)
    if n:
        keys = ", ".join(str(x) for x in list(errs)[:4]) + ("  +%d" % (n - 4) if n > 4 else "")
        out.append(("Errors", str(n), "error" if n == 1 else "errors", "sources failing", "bad", keys))
    else:
        out.append(("Errors", "0", None, "all sources healthy", "ok", None))
    return out


# ----------------------------------------------------------------------------- GPUs
def _gpu_entries(snap):
    ents = []
    for h in as_list(snap.get("hosts")):
        if not isinstance(h, dict):
            continue
        name = str(h.get("name") or "host")
        gpus = [g for g in as_list(h.get("gpus")) if isinstance(g, dict)]
        if h.get("online") is False:
            ents.append({"host": name, "offline": True})
        for g in gpus if h.get("online") is not False else []:
            ents.append({"host": name, "gpu": g, "cpu_temp": num((h.get("stats") or {}).get("cpu_temp_c"))
                         if isinstance(h.get("stats"), dict) else None, "wall_w": num(h.get("wall_w"))})
    return ents


def _gpu_card(cv, box, ent, k):
    t = cv.theme
    u = cv.u
    inner = kit.card(cv, box, pad=u * 1.9)
    ix0, iy0, ix1, iy1 = inner
    W = ix1 - ix0
    r = u * 1.0
    g = ent["gpu"]
    temp = num(g.get("temp_c"))
    # GPU state = temperature only (full VRAM is normal on LLM rigs)
    tst = "offline" if temp is None else ("bad" if temp >= 90 else ("warn" if temp >= 80 else "ok"))
    kit.status_dot(cv, ix0 + r, iy0 + u * 1.0, r, tst)
    tw = 0
    if temp is not None:
        tw = text(cv, ix1, iy0 - u * 0.2, "%s\u00b0C" % fmt_num(temp), 3.2, "semibold", t.fg, ha="r")
    text(cv, ix0 + u * 3.2, iy0, g.get("name") or "GPU", 2.8, "semibold", t.fg, max_w=W - u * 3.2 - tw - u * 1.5)
    sub = ent["host"]
    if ent.get("cpu_temp") is not None:
        sub += " \u00b7 CPU %s\u00b0C" % fmt_num(ent["cpu_temp"])
    if ent.get("wall_w") is not None:
        sub += " \u00b7 %s W wall" % fmt_num(ent["wall_w"])
    text(cv, ix0 + u * 3.2, iy0 + u * 3.9, sub, 2.1, "regular", t.dim, max_w=W - u * 3.2)
    mh = 2.3 * u * 0.7 + u * 1.5 + 1.7 * u + u * 1.6
    y = iy0 + u * 6.8
    used, tot = num(g.get("mem_used_mb")), num(g.get("mem_total_mb"))
    frac = (used / tot) if (used is not None and tot) else None
    val = "%s / %s" % (fmt_num(used / 1024.0, 1), fmt_gb(tot / 1024.0)) if frac is not None else kit.DASH
    ut = num(g.get("util_pct"))
    rows = [("VRAM", val, frac if frac is not None else 0.0)]
    if ut is not None:
        rows.append(("Util", "%s%%" % fmt_num(ut), ut / 100.0))
    pw, pl = num(g.get("power_w")), num(g.get("power_limit_w"))
    if pw is not None and pl:
        rows.append(("Power", "%s / %s W" % (fmt_num(pw), fmt_num(pl)), pw / pl))
    for label, v, fr in rows:
        if y + mh - u * 1.6 > iy1 + u * 1.2:
            break
        kit.meter(cv, ix0, y, W, label, v, fr, "accent" if frac is not None or label != "VRAM" else "offline")
        y += mh


def _offline_row(cv, box, ent):
    t = cv.theme
    u = cv.u
    x0, y0, x1, y1 = box
    kit.rrect(cv, box, fill=t.card, outline=t.line if t.border else None, width=cv.stroke(t.border) if t.border else 0)
    cy = (y0 + y1) / 2.0
    kit.status_dot(cv, x0 + u * 2.6, cy, u * 1.0, "offline")
    cw, ch = kit.chip(cv, x1 - u * 1.6, cy - 1.9 * u * 0.95, "OFFLINE", "offline", 1.9, ha="r")
    text(cv, x0 + u * 5.2, cy, ent["host"], 2.6, "semibold", t.fg, va="m", max_w=x1 - x0 - u * 8 - cw)


def _hourly_strip(cv, x0, x1, y, wx):
    t = cv.theme
    u = cv.u
    hrs = [h for h in as_list(wx.get("hourly")) if isinstance(h, dict)]
    if len(hrs) < 5:
        return False
    picks = [hrs[i] for i in range(0, min(len(hrs), 24), 4)][:6]
    kit.section_label(cv, x0, y, "Next 24 h", w=x1 - x0)
    n = len(picks)
    cw = (x1 - x0) / float(n)
    flags = kit.hours_is_day(hrs, wx.get("daily"))
    day_of = [flags[i] for i in range(0, min(len(hrs), 24), 4)][:6]
    for i, h in enumerate(picks):
        cx = x0 + cw * (i + 0.5)
        text(cv, cx, y + u * 5.2, str(h.get("time") or ""), 2.0, "regular", t.dim, ha="m")
        kit.weather_icon(cv, cx, y + u * 11.0, u * 5.4, h.get("code"), day_of[i])
        text(cv, cx, y + u * 15.0, _deg(h.get("temp")), 2.7, "semibold", t.fg, ha="m")
        pop = num(h.get("pop"))
        if pop is not None:
            text(cv, cx, y + u * 18.6, "%s%%" % fmt_num(pop), 1.9, "regular", t.dim, ha="m")
    return True


# ----------------------------------------------------------------------------- screen
def draw(cv, snap, now):
    t = cv.theme
    u = cv.u
    body = kit.chrome(cv, "Overview", snap, show_time=False)
    bx0, by0, bx1, by1 = body
    gap = cv.gap
    tiles = _tiles_data(snap)
    ents = _gpu_entries(snap)
    BH = (by1 - by0) / u
    if cv.portrait:
        grows = min(3, -(-max(1, len(ents)) // 2))
        gpu_min = 4.2 + grows * 15.5 + (grows - 1) * 2.2
        k = max(0.85, min(1.55, (BH - 2 * 2.2 - gpu_min) / (27.0 + 2 * 19.0 + 2.2)))
        hero_h = 27.0 * k * u
        tile_h = 19.0 * k * u
        hero_box = (bx0, by0, bx1, by0 + hero_h)
        ty = hero_box[3] + gap
        cols = 2
        boxes = kit.grid((bx0, ty, bx1, ty + 2 * tile_h + gap), 4, (bx1 - bx0 - gap) / 2.0, gap, cell_h=tile_h)
        gy0 = boxes[-1][3] + gap
        gbox = (bx0, gy0, bx1, by1)
        _hero(cv, hero_box, snap, now, k, False)
        stacked = False
    else:
        left_w = (bx1 - bx0) * 0.37
        hero_box = (bx0, by0, bx0 + left_w, by1)
        rx0 = hero_box[2] + gap
        k = max(0.9, min(1.4, (bx1 - rx0) / u / 94.0))
        th = max(14.0, min(24.0, (BH - 4.4 - 4.2 - 30.0) / 2.0)) * u
        boxes = kit.grid((rx0, by0, bx1, by0 + 2 * th + gap), 4, (bx1 - rx0 - gap) / 2.0, gap, cell_h=th)
        gbox = (rx0, boxes[-1][3] + gap, bx1, by1)
        k_h = min(1.45, left_w / u / 52.0)
        _hero(cv, hero_box, snap, now, k_h, True)
        k = min(1.3, max(0.8, th / u / 21.0))
    for b, (title, value, unit, sub, st, extra) in zip(boxes, tiles):
        _tile(cv, b, title, value, unit, sub, st, k, extra)

    # GPU section
    gx0, gy0, gx1, gy1 = gbox
    ny = kit.section_label(cv, gx0, gy0, "GPUs", w=gx1 - gx0)
    area = (gx0, int(ny + u * 0.2), gx1, gy1)
    if not ents:
        kit.empty_state(cv, area, "No GPUs configured", "Add a host with gpu = \"local\" or an agent")
        return
    online = [e for e in ents if not e.get("offline")]
    offline = [e for e in ents if e.get("offline")]
    off_h = 7.0 * u
    off_n = min(len(offline), 3)
    off_total = (off_n * (off_h + gap)) if off_n else 0
    gpu_area = (area[0], area[1], area[2], area[3] - off_total)
    min_h, max_h = 15.0 * u, (30.0 if not cv.portrait else 27.0) * u
    W, H = gpu_area[2] - gpu_area[0], gpu_area[3] - gpu_area[1]
    min_w = (40.0 if cv.portrait else 29.0) * u
    n = len(online)
    if n:
        cols = min(max(1, int((W + gap) // (min_w + gap))), n)
        if cv.portrait and n <= 3 and H > n * min_h * 1.3 + (n - 1) * gap:
            cols = 1
        rows = -(-n // cols)
        rows_fit = max(1, int((H + gap) // (min_h + gap)))
        show = online
        if rows > rows_fit:
            show = online[:max(0, cols * rows_fit - 1)]
            rows = rows_fit
        ch = min(max_h, (H - (rows - 1) * gap) / rows)
        cells = kit.grid(gpu_area, cols * rows, 1, gap, cell_h=ch, max_cols=cols)
        for i, cell in enumerate(cells):
            if i < len(show):
                _gpu_card(cv, cell, show[i], 1.0)
            elif i == len(show) and len(show) < n:
                kit.card(cv, cell, pad=u * 1.9)
                text(cv, (cell[0] + cell[2]) / 2.0, (cell[1] + cell[3]) / 2.0, "+%d more" % (n - len(show)), 3.0, "semibold", t.dim, ha="m", va="m")
        used_h = rows * ch + (rows - 1) * gap
    else:
        used_h = 0
    oy = gpu_area[1] + used_h + (gap if n else 0)
    for e in offline[:off_n]:
        _offline_row(cv, (gpu_area[0], int(oy), gpu_area[2], int(oy + off_h)), e)
        oy += off_h + gap
