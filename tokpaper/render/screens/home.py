# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Home: smart-home (Home Assistant) overview - stat strip plus one card per area listing its devices."""
from __future__ import annotations

from .. import kit
from ..kit import as_dict, as_list, fmt_num, num, text

_ACTIVE_KINDS = ("light", "plug", "switch", "fan")


def _warm(cv):
    t = cv.theme
    return {"dark": (255, 196, 64), "paper-color": (236, 118, 0)}.get(t.name, t.fg)


def _temp(it):
    v = num(it.get("value"))
    if v is None:
        return None
    u = str(it.get("unit") or "")
    return "%s%s" % (fmt_num(v, 1), u if u in ("°C", "°F") else "°")


def _info(it):
    """-> (value text, on, bad, offline, icon kind)."""
    kind = str(it.get("kind") or "")
    st = str(it.get("state") or "").lower()
    if it.get("available") is False or st in ("unavailable", "unknown"):
        return "offline", False, False, True, kind
    if kind in _ACTIVE_KINDS:
        txt = "on" if st == "on" else "off"
        pw = it.get("_pwr")
        if st == "on" and isinstance(pw, dict):
            pv = _info(pw)
            if not pv[3] and pv[0] != kit.DASH:
                txt += " \u00b7 " + pv[0]
        return txt, st == "on", False, False, kind
    if kind == "door":
        o = st in ("open", "on")
        return ("open" if o else "closed"), o, o, False, kind
    if kind == "lock":
        un = st in ("unlocked", "open", "unlocking", "jammed")
        return ("unlocked" if un else "locked"), not un, un, False, kind
    if kind == "motion":
        d = st in ("detected", "on")
        return ("detected" if d else "clear"), d, False, False, kind
    if kind == "cover":
        o = st in ("open", "opening")
        return ("open" if o else "closed"), o, False, False, kind
    if kind == "climate":
        tv = _temp(it)
        act = st in ("heating", "cooling", "heat", "cool")
        return ((tv + " " if tv else "") + (st or "")).strip() or kit.DASH, act, False, False, kind
    if kind == "temperature":
        return (_temp(it) or kit.DASH), False, False, False, kind
    if kind == "humidity":
        v = num(it.get("value"))
        return (kit.DASH if v is None else "%s%%" % fmt_num(v)), False, False, False, kind
    if kind == "power":
        v = num(it.get("value"))
        return (kit.DASH if v is None else "%s W" % fmt_num(v, 0 if v >= 100 else 1)), (v or 0) > 1, False, False, kind
    if kind == "energy":
        v = num(it.get("value"))
        return (kit.DASH if v is None else "%s kWh" % fmt_num(v, 2)), False, False, False, kind
    return st or kit.DASH, False, False, False, kind


# ----------------------------------------------------------------------------- stat strip
def _tiles(home):
    tot = as_dict(home.get("totals"))
    items = [i for i in as_list(home.get("items")) if isinstance(i, dict)]
    out = []
    lt = int(num(tot.get("lights_total"), 0))
    if lt:
        on = int(num(tot.get("lights_on"), 0))
        out.append(("Lights", "%d/%d" % (on, lt), "on", "accent" if on else "dim", None))
    pt = int(num(tot.get("plugs_total"), 0))
    if pt:
        pn = int(num(tot.get("plugs_on"), 0))
        out.append(("Plugs", str(pn), "on", "accent" if pn else "dim", None))
    sw = int(num(tot.get("switches_total"), 0))
    if sw:
        sn = int(num(tot.get("switches_on"), 0))
        out.append(("Switches", "%d/%d" % (sn, sw), "on", "accent" if sn else "dim", None))
    pw = num(tot.get("power_w"))
    if pw is not None:
        out.append(("Power", fmt_num(pw, 0 if pw >= 100 else 1), "W", "accent", None))
    # A thermostat reads the whole house, so it wins over a single room's sensor
    temp = next((i for i in items if i.get("kind") == "climate" and i.get("available") is not False
                 and num(i.get("value")) is not None), None)
    if temp is None:
        temp = next((i for i in items if i.get("kind") == "temperature" and i.get("area") and i.get("available") is not False
                     and num(i.get("value")) is not None), None)
    if temp is None:
        temp = next((i for i in items if i.get("kind") == "temperature" and num(i.get("value")) is not None), None)
    if temp is not None:
        out.append(("Inside", _temp(temp), None, "fg", None))
    nd = sum(1 for i in items if i.get("kind") in ("door", "lock"))
    if nd or tot.get("doors_open") or tot.get("unlocked"):
        op, un = int(num(tot.get("doors_open"), 0)), int(num(tot.get("unlocked"), 0))
        if op or un:
            bits = (["%d open" % op] if op else []) + (["%d unlocked" % un] if un else [])
            out.append(("Doors / locks", ", ".join(bits), None, "bad", "text"))
        else:
            out.append(("Doors / locks", "all closed", None, "ok", "text"))
    return out


def _strip(cv, box, tiles):
    t, u = cv.theme, cv.u
    gap = cv.gap
    W = box[2] - box[0]
    cols = max(1, min(len(tiles), int((W + gap) // ((21 if W > 120 * u else 24) * u + gap))))
    rows = -(-len(tiles) // cols)
    th = 13.6 * u
    boxes = kit.grid((box[0], box[1], box[2], box[1] + rows * th + (rows - 1) * gap), len(tiles), 1, gap, cell_h=th, max_cols=cols)
    for b, (label, value, unit, tone, mode) in zip(boxes, tiles):
        ix0, iy0, ix1, iy1 = kit.card(cv, b, title=label, pad=u * 1.8)
        col = {"accent": _warm(cv), "dim": t.dim, "fg": t.fg, "ok": t.ok if t.name != "paper" else t.fg,
               "bad": t.bad if t.name != "paper" else t.fg}[tone]
        if mode == "text":
            text(cv, ix0, iy0 + u * 0.2, value, 3.6, "bold", col, max_w=ix1 - ix0, min_scale=0.6)
            if tone == "bad":
                kit.status_dot(cv, ix1 - u * 0.6, iy0 - u * 2.2, u * 0.95, "bad")
        else:
            kit.stat(cv, ix0, iy0, value, unit=unit, size=6.0, fill=col, max_w=ix1 - ix0)
    return box[1] + rows * th + (rows - 1) * gap


# ----------------------------------------------------------------------------- area cards
def _stem(name):
    n = str(name or "").strip()
    for suf in (" plug", " outlet", " socket"):
        if n.lower().endswith(suf):
            return n[: -len(suf)].strip()
    return n


def _merge_power(its):
    """Fold a plug/switch's matching power/energy sensor (same area, name starts with the plug's stem) into the plug row."""
    used, out = set(), []
    for it in its:
        if it.get("kind") in ("plug", "switch"):
            stem = _stem(it.get("name")).lower()
            hit = None
            if stem:
                for kinds in (("power",), ("energy",)):
                    for j, c in enumerate(its):
                        cn = str(c.get("name") or "").lower()
                        if (j not in used and c.get("kind") in kinds and cn.startswith(stem)
                                and (len(cn) == len(stem) or not cn[len(stem)].isalnum())):
                            used.add(j)
                            hit = hit or c
                            break
            if hit is not None:
                it = dict(it, _pwr=hit)
        out.append(it)
    return [it for i, it in enumerate(out) if i not in used]


def _groups(home):
    items = [i for i in as_list(home.get("items")) if isinstance(i, dict)]
    by, order = {}, []
    for a in as_list(home.get("areas")):
        if a and a not in by:
            by[a] = []
            order.append(a)
    other = []
    for it in items:
        a = it.get("area")
        if a:
            if a not in by:
                by[a] = []
                order.append(a)
            by[a].append(it)
        else:
            other.append(it)
    g = [(a, _merge_power(by[a])) for a in order if by[a]]
    if other:
        g.append(("Other", _merge_power(other)))
    return g


def _place(groups, ncols, H, gap, rowh, hdr, m):
    heights = [0.0] * ncols
    out, skipped = [], []
    for gi, (name, its) in enumerate(groups):
        n = len(its)
        shown = n if n <= m else m - 1
        rows = shown + (1 if shown < n else 0)
        h = hdr + rows * rowh
        cands = [i for i in range(ncols) if heights[i] + h + (gap if heights[i] else 0) <= H]
        if not cands:
            skipped.append((name, its))
            continue
        c = min(cands, key=lambda i: heights[i])
        y = heights[c] + (gap if heights[c] else 0)
        out.append((c, y, name, its[:shown], n - shown, h))
        heights[c] = y + h
    return out, skipped


def _card(cv, x0, y0, x1, y1, name, its, more, s):
    t, u = cv.theme, cv.u
    pad = u * 2.0
    bx = (x0, y0, x1, y1)
    ix0, iy0, ix1, iy1 = kit.card(cv, bx, title=name, pad=pad)
    bw = cv.stroke(t.border) if t.border else 0
    n_on = sum(1 for i in its if i.get("kind") in _ACTIVE_KINDS and _info(i)[1])
    if n_on:
        text(cv, ix1, y0 + pad + bw, "%d on" % n_on, 1.9, "semibold", _warm(cv) if t.name != "paper" else t.fg, ha="r")
    rowh, isz = 4.9 * s * u, 3.3 * s * u
    warm = _warm(cv)
    for r, it in enumerate(its):
        val, on, bad, off, kind = _info(it)
        cy = iy0 + r * rowh + rowh / 2.0
        rec = getattr(cv, "hits", None)
        guard = it.get("guard")
        if (rec is not None and kind in ("light", "plug", "switch") and not off and it.get("entity_id")
                and guard != "readonly"):
            rec.append({"entity_id": str(it["entity_id"]), "kind": kind, "confirm": guard == "confirm",
                        "name": str(it.get("name") or it["entity_id"]),
                        "action": "turn_off" if str(it.get("state")).lower() == "on" else "turn_on",
                        "box": [int(ix0), int(round(iy0 + r * rowh)), int(ix1), int(round(iy0 + (r + 1) * rowh))]})
        if off:
            col, tcol, wgt = t.dim, t.dim, "regular"
        elif bad:
            col, tcol, wgt = t.bad, t.bad, "semibold"
        elif on:
            col, tcol, wgt = warm, t.fg, "semibold"
        else:
            col, tcol, wgt = t.dim, t.dim, "regular"
        if t.name == "paper":
            col = t.fg if (on or bad) else t.dim
            tcol = t.fg if (on or bad) else t.dim
        kit.home_icon(cv, ix0 + isz / 2.0, cy, isz, kind, on=(on or bad) and not off, color=col)
        vx = ix1
        vw = 0
        if bad:
            kit.status_dot(cv, ix1 - u * 0.9 * s, cy, u * 0.9 * s, "bad")
            vx = ix1 - u * 2.8 * s
        vw = text(cv, vx, cy, val, 2.4 * s, wgt if t.name != "dark" or not bad else "semibold", tcol if not (bad and t.name == "paper") else t.fg,
                  ha="r", va="m", max_w=(ix1 - ix0) * 0.6)
        gl = 0
        if guard is not None and not off:
            gl = 2.6 * s * u
            kit.home_icon(cv, vx - vw - u * 1.0 * s - gl / 2.0, cy, gl, "lock", on=True,
                          color=t.fg if t.name == "paper" else t.dim)
            gl += u * 1.4 * s
        nx = ix0 + isz + u * 1.5
        text(cv, nx, cy, str(it.get("name") or it.get("entity_id") or "?"), 2.5 * s, "regular" if not on else "semibold",
             t.fg if (on or bad) and not off else t.dim, va="m", max_w=vx - vw - nx - u * 2.6 - gl, min_scale=0.75)
    if more:
        cy = iy0 + len(its) * rowh + rowh / 2.0
        text(cv, ix0, cy, "+%d more" % more, 2.3 * s, "semibold", t.dim, va="m")


def _error_state(cv, body, snap):
    errs = as_dict(snap.get("errors"))
    msg = errs.get("homeassistant")
    if msg:
        return kit.empty_state(cv, body, "Home Assistant unreachable", str(msg)[:90])
    return kit.empty_state(cv, body, "Home Assistant not configured", "Add a [homeassistant] section")


def draw(cv, snap, now):
    t, u = cv.theme, cv.u
    body = kit.chrome(cv, "Home", snap)
    home = snap.get("home")
    if not isinstance(home, dict):
        return _error_state(cv, body, snap)
    groups = _groups(home)
    if not groups:
        return kit.empty_state(cv, body, "No devices yet — add them in Home Assistant", None)
    x0, y0, x1, y1 = body
    gap = cv.gap
    sb = _strip(cv, body, _tiles(home)) if _tiles(home) else y0
    ay0 = int(sb + gap) if _tiles(home) else y0
    ay0 = kit.section_label(cv, x0, ay0, "Rooms", w=x1 - x0) + int(u * 0.2)
    W, H = x1 - x0, y1 - ay0
    ncols = max(1, min(len(groups), int((W + gap) // (38 * u + gap))))
    colw = (W - gap * (ncols - 1)) / float(ncols)
    maxn = max(len(g[1]) for g in groups)
    chosen = None
    orders = (groups, sorted(groups, key=lambda g: -len(g[1])))
    hdr = (2 * 2.0 + 3.5) * u + cv.stroke(t.border or 0) * 2
    for s in (1.3, 1.15, 1.0):
        for grp in orders:
            out, rest = _place(grp, ncols, H, gap, 4.9 * s * u, hdr, maxn + 1)
            if not rest:
                chosen = (s, out, rest, H)
                break
        if chosen:
            break
    if chosen is None:
        s, rowh = 1.0, 4.9 * u
        for m in range(maxn, 2, -1):
            for grp in orders:
                out, rest = _place(grp, ncols, H, gap, rowh, hdr, m)
                if not rest:
                    chosen = (s, out, rest, H)
                    break
            if chosen:
                break
        if chosen is None:
            out, rest = _place(orders[1], ncols, H - 4.6 * u, gap, rowh, hdr, 3)
            chosen = (s, out, rest, H)
    s, out, rest, _H = chosen
    for c, y, name, its, more, h in out:
        cx = x0 + c * (colw + gap)
        _card(cv, int(cx), int(ay0 + y), int(cx + colw), int(ay0 + y + h), name, its, more, s)
    if rest:
        text(cv, x1, y1, "+%d more room%s" % (len(rest), "" if len(rest) == 1 else "s"), 2.4, "semibold", t.dim, ha="r", va="b")
