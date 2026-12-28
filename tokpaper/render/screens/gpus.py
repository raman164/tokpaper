# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""GPUs: one card per GPU across all hosts - VRAM hero number + bar, util/temp/power/fan, agent host stats."""
from __future__ import annotations

from .. import kit
from ..kit import as_list, fmt_num, get, level, num, text, text_w


def _entries(snap):
    """Flat list of cards: {"host", "gpu"|None, "state": "gpu"|"offline"|"host", "stats"}."""
    out = []
    for h in as_list(get(snap, "hosts")):
        if not isinstance(h, dict):
            continue
        name = str(h.get("name") or "host")
        stats = h.get("stats") if isinstance(h.get("stats"), dict) else None
        gpus = [g for g in as_list(h.get("gpus")) if isinstance(g, dict)]
        if h.get("online") is False:
            out.append({"host": name, "kind": "offline"})
        elif gpus:
            for g in gpus:
                out.append({"host": name, "kind": "gpu", "gpu": g, "stats": stats, "wall_w": num(h.get("wall_w"))})
        elif stats:
            out.append({"host": name, "kind": "host", "stats": stats, "wall_w": num(h.get("wall_w"))})
    return out


def _host_line(stats, wall_w=None):
    """[(label, value)] from agent stats (+ wall watts from a smart plug)."""
    bits = []
    if num(wall_w) is not None:
        bits.append(("WALL", "%s W" % fmt_num(num(wall_w))))
    ct = num(get(stats, "cpu_temp_c"))
    if ct is not None:
        bits.append(("CPU", "%s\u00b0C" % fmt_num(ct)))
    ram = num(get(stats, "mem", "mem_pct"))
    if ram is not None:
        bits.append(("RAM", "%s%%" % fmt_num(ram)))
    ld = num(get(stats, "load", "load1"))
    if ld is not None:
        bits.append(("LOAD", fmt_num(ld, 2)))
    disks = [d for d in as_list(get(stats, "disks")) if isinstance(d, dict) and num(d.get("pct")) is not None]
    if disks:
        d = max(disks, key=lambda d: num(d.get("pct")))
        bits.append(("DISK", "%s%%" % fmt_num(d.get("pct"))))
    return bits


def _gpu_cells(g):
    """[(label, value, unit_or_sub, state)] for the stat row."""
    temp, util = num(g.get("temp_c")), num(g.get("util_pct"))
    pw, lim, fan = num(g.get("power_w")), num(g.get("power_limit_w")), num(g.get("fan_pct"))
    tstate = level(None if temp is None else temp / 100.0, 0.80, 0.90)
    if fan is None:
        fv, fs = kit.DASH, None
    elif fan <= 0 and (temp is None or temp < 60):
        fv, fs = "idle", "zero-RPM"
    else:
        fv, fs = "%s%%" % fmt_num(fan), None
    pv = "%s W" % fmt_num(pw) if pw is not None else kit.DASH
    ps = "of %s W" % fmt_num(lim) if lim is not None else None
    return [("UTIL", "%s%%" % fmt_num(util) if util is not None else kit.DASH, None, "ok"),
            ("TEMP", "%s°C" % fmt_num(temp) if temp is not None else kit.DASH, None, tstate),
            ("POWER", pv, ps, "ok"),
            ("FAN", fv, fs, "ok")]


def _header(cv, ix0, iy0, ix1, s, name, sub, state, right=None):
    u = cv.u
    r = u * 1.0 * s
    kit.status_dot(cv, ix0 + r * 1.2, iy0 + 2.9 * s * u * 0.35, r, state)
    rw = 0
    if right:
        rw = text(cv, ix1, iy0, right, 2.6 * s, "semibold", cv.theme.dim, ha="r") + u * 1.2
    tx = ix0 + u * 3.4 * s
    text(cv, tx, iy0, name, 2.9 * s, "semibold", cv.theme.fg, max_w=ix1 - tx - rw)
    text(cv, tx, iy0 + u * 3.9 * s, sub, 2.1 * s, "regular", cv.theme.dim, max_w=ix1 - tx)


def _stat_cell(cv, x, y, w, s, label, value, sub, state):
    t, u = cv.theme, cv.u
    text(cv, x, y, label, 1.9 * s, "semibold", t.dim, max_w=w)
    col = t.fg if (t.name == "paper" or state == "ok") else kit.state_color(cv, state)
    vy = y + 1.9 * s * u * 0.7 + u * 1.3 * s
    vw = text(cv, x, vy, value, 3.5 * s, "semibold", col, max_w=w - u * 0.5)
    if sub:
        sx = x + vw + u * 0.9 * s
        if sx + text_w(cv, sub, 1.9 * s) <= x + w:
            text(cv, sx, vy + 3.5 * s * u * 0.7, sub, 1.9 * s, "regular", t.dim, va="b")


def _gpu_card(cv, box, ent, show_host):
    t, u = cv.theme, cv.u
    g, stats = ent["gpu"], ent.get("stats")
    ix0, iy0, ix1, iy1 = kit.card(cv, box, pad=u * 2.2)
    W, H = ix1 - ix0, iy1 - iy0
    cells = _gpu_cells(g)
    hl = _host_line(stats, ent.get("wall_w")) if show_host else []
    cols = 4 if W >= u * 58 else 2
    rows = 4 // cols
    # flow height in u at scale 1
    F = 8.0 + 7.5 + 6.2 + rows * 7.2 + (5.0 if hl else 0)
    s = max(0.62, min(H / (F * u), W / (44.0 * u) * 1.15, 2.0 if cv.portrait else 1.35))
    Fref = F + (0 if hl else 5.0)
    gx = 0 if cv.portrait else max(0.0, (H - Fref * u * s) / 3.0)
    y = iy0
    used, tot = num(g.get("mem_used_mb")), num(g.get("mem_total_mb"))
    frac = (used / tot) if (used is not None and tot) else None
    vst = "ok" if frac is not None else "offline"  # VRAM full is normal on LLM rigs
    temp = num(g.get("temp_c"))
    tst = level(None if temp is None else temp / 100.0, 0.80, 0.90)
    worst = tst if (frac is not None or temp is not None) else "offline"
    idx = num(g.get("index"))
    _header(cv, ix0, y, ix1, s, str(g.get("name") or "GPU"), ent["host"] + ("  ·  GPU %d" % idx if idx is not None and idx > 0 else ""),
            worst, None)
    y += u * (5.6 + 2.4) * s + gx
    # hero: VRAM
    gb = lambda mb: mb / 1024.0 if mb is not None else None
    hs = 8.0 * s
    unit = "/ %s GB" % fmt_num(gb(tot), 1 if (tot or 0) % 1024 else 0) if tot else "GB"
    hw, _h = kit.stat(cv, ix0, y, fmt_num(gb(used), 1) if used is not None else kit.DASH, unit=unit, size=hs, max_w=W * 0.74)
    if frac is not None and hw + text_w(cv, "100%", 3.6 * s, "semibold") + u * 2 < W:
        text(cv, ix1, y + hs * u * 0.7, "%s%%" % fmt_num(frac * 100), 3.6 * s, "semibold", t.dim, ha="r", va="b")
    y += hs * u * 0.7 + u * 1.9 * s
    bh = 2.0 * s
    kit.bar(cv, (ix0, y, ix1, y + bh * u), frac or 0, vst)
    text(cv, ix0, y + bh * u + u * 0.9 * s, "VRAM", 1.7 * s, "semibold", t.dim)
    y += u * (bh + 2.6) * s + 1.7 * s * u * 0.7 + gx
    # stat row(s)
    cw = W / float(cols)
    for i, c in enumerate(cells):
        r_, c_ = divmod(i, cols)
        _stat_cell(cv, ix0 + c_ * cw, y + r_ * u * 7.2 * s, cw - u * 1.2 * s, s, *c)
    y += rows * u * 7.2 * s + gx
    if hl:
        yy = int(y + u * 0.2 * s)
        kit.hline(cv, ix0, ix1, yy)
        x = ix0
        fy = yy + u * 1.9 * s
        for lab, val in hl:
            need = text_w(cv, lab, 1.8 * s, "semibold") + u * 1.0 * s + text_w(cv, val, 2.4 * s, "semibold")
            if x + need > ix1:
                break  # drop trailing items rather than draw past the card edge
            lw = text(cv, x, fy, lab, 1.8 * s, "semibold", t.dim)
            vw = text(cv, x + lw + u * 1.0 * s, fy - u * 0.2, val, 2.4 * s, "semibold", t.fg)
            x += lw + vw + u * 3.2 * s


def _simple_card(cv, box, ent):
    """Offline host, or an online host with agent stats but no GPU."""
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, pad=u * 2.2)
    W, H = ix1 - ix0, iy1 - iy0
    s = max(0.7, min(1.4, H / (u * 14.0), W / (u * 34.0)))
    if ent["kind"] == "offline":
        _header(cv, ix0, iy0, ix1, s, ent["host"], "host unreachable", "offline")
        kit.chip(cv, ix0, iy0 + u * 8.6 * s, "OFFLINE", "offline", size=2.2 * s)
        return
    _header(cv, ix0, iy0, ix1, s, ent["host"], "no GPU", "ok")
    y = iy0 + u * 8.4 * s
    for lab, val in _host_line(ent.get("stats"), ent.get("wall_w")):
        text(cv, ix0, y, lab, 1.8 * s, "semibold", t.dim)
        text(cv, ix0 + u * 9 * s, y - u * 0.3, val, 2.6 * s, "semibold", t.fg)
        y += u * 3.6 * s


def draw(cv, snap, now):
    t, u = cv.theme, cv.u
    body = kit.chrome(cv, "GPUs", snap)
    ents = _entries(snap)
    if not ents:
        return kit.empty_state(cv, body, "No GPUs configured", "Add a host with gpu = \"local\" or an agent")
    n = len(ents)
    W, H = body[2] - body[0], body[3] - body[1]
    gap = cv.gap
    if cv.portrait:
        cols = 1 if n <= 4 else 2
        if W < u * 70 and n > 4:
            cols = 2
    else:
        cols = max(1, min(n, int((W + gap) // (u * 44 + gap)), 4))
    rows = -(-n // cols)
    # offline/simple cards are shorter: give them half height
    heavy = [e["kind"] == "gpu" for e in ent_rows(ents, cols)]
    weights = [1.0 if h else 0.45 for h in heavy]
    tot = sum(weights)
    avail = H - gap * (rows - 1)
    y = body[1]
    cw = (W - gap * (cols - 1)) / float(cols)
    show_host = True
    max_h = (41.0 * 2.0 + 5.0) * u if cv.portrait else 1e9
    unit_h = min(avail / tot, max_h)
    for ri in range(rows):
        rh = int(unit_h * weights[ri])
        for ci in range(cols):
            i = ri * cols + ci
            if i >= n:
                break
            x0 = int(body[0] + ci * (cw + gap))
            box = (x0, int(y), int(x0 + cw), int(y + rh))
            e = ents[i]
            if e["kind"] == "gpu":
                _gpu_card(cv, box, e, show_host)
            else:
                _simple_card(cv, box, e)
        y += rh + gap


def ent_rows(ents, cols):
    """Per grid row: a representative entry (a row is 'heavy' if any card in it is a real GPU)."""
    out = []
    for i in range(0, len(ents), cols):
        row = ents[i:i + cols]
        out.append(next((e for e in row if e["kind"] == "gpu"), row[0]))
    return out
