# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Security: alarm state, doors, motion, camera detections, doorbell and safety sensors (display-only, no controls)."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

from .. import kit
from ..kit import as_dict, as_list, num, text

_CAM_TITLE = "Cameras & doorbell"

_ALARM = {
    "disarmed": ("Disarmed", "neutral"), "armed_away": ("Armed · Away", "ok"), "armed_home": ("Armed · Stay", "ok"),
    "armed_night": ("Armed · Night", "ok"), "armed_vacation": ("Armed · Vacation", "ok"),
    "armed_custom_bypass": ("Armed · Custom", "ok"), "arming": ("Arming…", "warn"), "disarming": ("Disarming…", "warn"),
    "pending": ("Entry delay", "bad"), "triggered": ("ALARM", "bad"),
}


def _col(cv, tone):
    t = cv.theme
    if t.name == "paper":
        return t.dim if tone in ("neutral", "dim") else t.fg
    return {"ok": t.ok, "warn": t.warn, "bad": t.bad, "neutral": t.fg, "dim": t.dim, "accent": t.accent}[tone]


def _ago(snap, ts, suffix=" ago"):
    now, ts = num(snap.get("ts")), num(ts)
    if now is None or ts is None:
        return None
    return kit.fmt_age(max(0, now - ts)) + suffix


def _shield(cv, cx, cy, s, color, filled):
    def paint(d, T):
        pts = [(cx, cy - s * 0.5), (cx + s * 0.42, cy - s * 0.34), (cx + s * 0.38, cy + s * 0.08),
               (cx, cy + s * 0.5), (cx - s * 0.38, cy + s * 0.08), (cx - s * 0.42, cy - s * 0.34)]
        if filled:
            d.polygon([T.p(*p) for p in pts], fill=color)
        else:
            d.line([T.p(*p) for p in pts + [pts[0]]], fill=color, width=T.s(max(cv.stroke(0.3), s * 0.07)), joint="curve")
    kit.aa(cv, (cx - s * 0.6, cy - s * 0.6, cx + s * 0.6, cy + s * 0.6), paint, 3)


def _hero(cv, box, sec, snap):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title="Alarm", pad=u * 2.2)
    alarms = [a for a in as_list(sec.get("alarm")) if isinstance(a, dict)]
    if not alarms:
        text(cv, ix0, iy0, "No alarm panel", 3.4, "semibold", t.dim)
        return
    a = alarms[0]
    st = str(a.get("state") or "")
    label, tone = ("Offline", "dim") if a.get("available") is False else _ALARM.get(st, (st.replace("_", " ").title() or kit.DASH, "neutral"))
    col = _col(cv, tone)
    h = iy1 - iy0
    s = min(h * 0.92, (ix1 - ix0) * 0.3)
    _shield(cv, ix0 + s * 0.5, iy0 + h / 2.0, s, col, tone in ("ok", "bad"))
    tx = ix0 + s + u * 2.5
    ago = _ago(snap, a.get("since"))
    big = 7.0 if h > 14 * u else 5.2
    text(cv, tx, iy0 + h / 2.0 - (u * 2.2 if ago else 0), label, big, "bold", col, va="m", max_w=ix1 - tx, min_scale=0.5)
    if ago:
        text(cv, tx, iy0 + h / 2.0 + big * u * 0.55, "since " + ago, 2.4, "regular", t.dim, va="m", max_w=ix1 - tx)


def _tiles(sec):
    tot = as_dict(sec.get("totals"))
    out = []
    nd = len(as_list(sec.get("doors")))
    if nd:
        op = int(num(tot.get("doors_open"), 0))
        out.append(("Doors", "%d open" % op if op else "all closed", "bad" if op else "ok"))
    nm = len(as_list(sec.get("motion")))
    if nm:
        m = int(num(tot.get("motion"), 0))
        out.append(("Motion", "%d active" % m if m else "quiet", "accent" if m else "dim"))
    if as_list(sec.get("safety")):
        al = int(num(tot.get("alerts"), 0))
        out.append(("Safety", "%d ALERT" % al if al else "all OK", "bad" if al else "ok"))
    iss = int(num(tot.get("issues"), 0))
    out.append(("System", "%d issue%s" % (iss, "" if iss == 1 else "s") if iss else "no issues", "warn" if iss else "ok"))
    return out


def _tile_grid(cv, box, tiles, cols=None):
    u = cv.u
    gap = cv.gap
    n = len(tiles)
    cols = cols or (2 if n > 2 else n)
    rows = -(-n // cols)
    W, H = box[2] - box[0], box[3] - box[1]
    cw, ch = (W - gap * (cols - 1)) / cols, (H - gap * (rows - 1)) / rows
    for k, (label, value, tone) in enumerate(tiles):
        r, c = divmod(k, cols)
        x0, y0 = box[0] + c * (cw + gap), box[1] + r * (ch + gap)
        ix0, iy0, ix1, iy1 = kit.card(cv, (x0, y0, x0 + cw, y0 + ch), title=label, pad=u * 1.8)
        col = _col(cv, tone)
        text(cv, ix0, iy0 + u * 0.2, value, 3.8 if cols <= 2 else 3.0, "bold", col, max_w=ix1 - ix0 - u * 2.5, min_scale=0.55)
        if tone in ("bad", "warn"):
            kit.status_dot(cv, ix1 - u * 0.8, iy0 - u * 2.2, u * 0.95, tone)


def _rows(sec, snap):
    """-> list of (section title, [(icon kind, name, value, tone, on)])."""
    out = []
    doors = []
    for d in as_list(sec.get("doors")):
        if not isinstance(d, dict):
            continue
        ago = _ago(snap, d.get("since"), "")
        if d.get("available") is False:
            doors.append(("door", d.get("name"), "offline", "dim", False))
        elif d.get("open"):
            doors.append(("door", d.get("name"), "open" + (" · " + ago if ago else ""), "bad", True))
        else:
            doors.append(("door", d.get("name"), "closed" + (" · " + ago if ago else ""), "dim", False))
    if doors:
        out.append(("Doors & windows", doors))
    mot = []
    for m in as_list(sec.get("motion")):
        if not isinstance(m, dict):
            continue
        ago = _ago(snap, m.get("since"), "")
        if m.get("available") is False:
            mot.append(("motion", m.get("name"), "offline", "dim", False))
        elif m.get("active"):
            mot.append(("motion", m.get("name"), "now", "accent", True))
        else:
            mot.append(("motion", m.get("name"), "clear" + (" · " + ago if ago else ""), "dim", False))
    for s in as_list(sec.get("safety")):
        if not isinstance(s, dict):
            continue
        if s.get("available") is False:
            mot.append(("dot", s.get("name"), "offline", "dim", False))
        else:
            mot.append(("dot", s.get("name"), "ALERT" if s.get("alert") else "OK", "bad" if s.get("alert") else "ok", bool(s.get("alert"))))
    if mot:
        out.append(("Motion & safety", mot))
    cams = []
    for c in as_list(sec.get("cameras")):
        if not isinstance(c, dict):
            continue
        act = [str(x) for x in as_list(c.get("active"))]
        if c.get("available") is False:
            cams.append(("camera", c.get("name"), "offline", "dim", False))
        elif act:
            cams.append(("camera", c.get("name"), ", ".join(act) + " now", "accent", True))
        elif c.get("last") and _ago(snap, c.get("last_ts")):
            cams.append(("camera", c.get("name"), "%s · %s" % (c["last"], _ago(snap, c.get("last_ts"), "")), "dim", False))
        else:
            cams.append(("camera", c.get("name"), "quiet", "dim", False))
    for b in as_list(sec.get("doorbells")):
        if not isinstance(b, dict):
            continue
        ago = _ago(snap, b.get("last_ts"), "")
        val = ("rang " + ago) if ago else "no rings yet"
        ev = _ago(snap, b.get("last_event_ts"), "")
        if ev and b.get("last_event"):
            val += " · %s %s" % (b["last_event"], ev)
        recent = num(b.get("last_ts")) is not None and num(snap.get("ts"), 0) - num(b.get("last_ts")) < 120
        cams.append(("bell", b.get("name"), val, "accent" if recent else "dim", recent))
    if cams:
        out.append((_CAM_TITLE, cams))
    return out


def _icon(cv, cx, cy, s, kind, on, col):
    if kind in ("door", "motion"):
        kit.home_icon(cv, cx, cy, s, kind, on=on, color=col)
        return

    def paint(d, T):
        lw = T.s(max(cv.stroke(0.22), s * 0.09))
        if kind == "camera":
            d.rounded_rectangle(T.box(cx - s * 0.42, cy - s * 0.26, cx + s * 0.18, cy + s * 0.26), radius=T.s(s * 0.06),
                                fill=col if on else None, outline=None if on else col, width=lw)
            d.polygon([T.p(cx + s * 0.18, cy - s * 0.04), T.p(cx + s * 0.44, cy - s * 0.2), T.p(cx + s * 0.44, cy + s * 0.2),
                       T.p(cx + s * 0.18, cy + s * 0.04)], fill=col)
        elif kind == "bell":
            d.chord(T.box(cx - s * 0.34, cy - s * 0.4, cx + s * 0.34, cy + s * 0.5), 180, 360, fill=col)
            d.rectangle(T.box(cx - s * 0.34, cy + s * 0.04, cx + s * 0.34, cy + s * 0.22), fill=col)
            d.ellipse(T.box(cx - s * 0.09, cy + s * 0.26, cx + s * 0.09, cy + s * 0.44), fill=col)
        else:
            r = s * 0.2
            d.ellipse(T.box(cx - r, cy - r, cx + r, cy + r), fill=col)
    kit.aa(cv, (cx - s * 0.7, cy - s * 0.7, cx + s * 0.7, cy + s * 0.7), paint, 3)


def _list_card(cv, box, title, rows, scale):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title=title, pad=u * 2.0)
    rowh = 4.9 * scale * u
    fit = max(1, int((iy1 - iy0 + u * 0.5) // rowh))
    shown = rows if len(rows) <= fit else rows[: fit - 1]
    isz = 3.3 * scale * u
    for r, (kind, name, val, tone, on) in enumerate(shown):
        cy = iy0 + r * rowh + rowh / 2.0
        col = _col(cv, tone)
        hot = tone in ("bad", "accent", "warn")
        _icon(cv, ix0 + isz / 2.0, cy, isz, kind, on, col if (hot or tone == "ok") else t.dim)
        vw = text(cv, ix1, cy, str(val), 2.4 * scale, "semibold" if hot else "regular", col if hot or tone == "ok" else t.dim,
                  ha="r", va="m", max_w=(ix1 - ix0) * 0.45)
        nx = ix0 + isz + u * 1.5
        text(cv, nx, cy, str(name or "?"), 2.5 * scale, "semibold" if hot else "regular", t.fg if hot else t.dim if tone == "dim" and not on else t.fg,
             va="m", max_w=ix1 - vw - nx - u * 2.0, min_scale=0.7)
    if len(shown) < len(rows):
        text(cv, ix0, iy0 + len(shown) * rowh + rowh / 2.0, "+%d more" % (len(rows) - len(shown)), 2.3 * scale, "semibold", t.dim, va="m")


def _cam_image(eid):
    try:
        from ...camcache import CACHE
        got = CACHE.get(eid)
        if not got:
            return None, None
        return Image.open(io.BytesIO(got[0])), got[1]
    except Exception:  # noqa: BLE001 - a broken still never breaks the screen
        return None, None


def _has_cams(sec):
    return any(isinstance(c, dict) and c.get("entity_id") and not c.get("no_still") for c in as_list(sec.get("cameras")))


def _cam_card(cv, box, sec, snap, rows, scale, side_by_side):
    """Cameras as picture tiles (caption row + still), doorbell rows underneath."""
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title=_CAM_TITLE, pad=u * 2.0)
    cams = [c for c in as_list(sec.get("cameras")) if isinstance(c, dict) and c.get("entity_id") and not c.get("no_still")]
    tiled = {str(c.get("name")) for c in cams}
    cam_rows = {str(r[1]): r for r in rows if r[0] == "camera"}
    bell_rows = [r for r in rows if not (r[0] == "camera" and str(r[1]) in tiled)]
    rowh = 4.9 * scale * u
    iy1b = iy1 - len(bell_rows) * rowh
    n = len(cams)
    if n:
        gap = cv.gap * 0.7
        if side_by_side:
            tw = (ix1 - ix0 - gap * (n - 1)) / n
            tiles = [(ix0 + k * (tw + gap), iy0, ix0 + k * (tw + gap) + tw, iy1b - gap * 0.5) for k in range(n)]
        else:
            th = (iy1b - iy0 - gap * (n - 1)) / n
            tiles = [(ix0, iy0 + k * (th + gap), ix1, iy0 + k * (th + gap) + th) for k in range(n)]
        for c, (x0, y0, x1, y1) in zip(cams, tiles):
            r = cam_rows.get(str(c.get("name"))) or ("camera", c.get("name"), "", "dim", False)
            capc = 4.6 * u
            _, name, val, tone, on = r
            hot = tone in ("bad", "accent", "warn")
            col = _col(cv, tone)
            cy = y0 + capc / 2.0
            _icon(cv, x0 + 1.4 * u, cy, 2.8 * u, "camera", on, col if hot else t.dim)
            vw = text(cv, x1, cy, str(val), 2.2, "semibold" if hot else "regular", col if hot else t.dim, ha="r", va="m",
                      max_w=(x1 - x0) * 0.5)
            text(cv, x0 + 3.6 * u, cy, str(name or "?"), 2.4, "semibold", t.fg, va="m", max_w=x1 - vw - x0 - 5.5 * u,
                 min_scale=0.7)
            bx = (int(x0), int(y0 + capc), int(x1), int(y1))
            bw, bh = bx[2] - bx[0], bx[3] - bx[1]
            if bw < 20 or bh < 20:
                continue
            im, ts = _cam_image(c.get("entity_id"))
            if im is None:
                kit.rrect(cv, bx, u * 1.0, fill=t.soft, outline=t.line if t.border else None,
                          width=cv.stroke(t.border) if t.border else 0)
                text(cv, (bx[0] + bx[2]) / 2.0, (bx[1] + bx[3]) / 2.0,
                     "no picture" if c.get("available") is False else "picture loading…", 2.3, "regular", t.dim,
                     ha="m", va="m")
                continue
            try:
                im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (bw, bh), Image.LANCZOS)
                if cv.img.mode == "L":
                    im = ImageOps.autocontrast(im.convert("L"), cutoff=1)
                cv.img.paste(im, (bx[0], bx[1]))
                if t.border:
                    kit.rrect(cv, bx, 0, outline=t.line, width=cv.stroke(t.border))
            except Exception:  # noqa: BLE001
                continue
            age = _ago(snap, ts, "")
            if age:
                kit.chip(cv, bx[2] - u * 0.8, bx[3] - u * 4.8, "photo " + age, "offline" if t.name == "paper" else "ok",
                         size=1.9, ha="r")
    for k, (kind, name, val, tone, on) in enumerate(bell_rows):
        cy = iy1b + k * rowh + rowh / 2.0
        isz = 3.3 * scale * u
        hot = tone in ("bad", "accent", "warn")
        col = _col(cv, tone) if hot else t.dim
        _icon(cv, ix0 + isz / 2.0, cy, isz, kind, on, col)
        vw = text(cv, ix1, cy, str(val), 2.4 * scale, "semibold" if hot else "regular", col, ha="r", va="m",
                  max_w=(ix1 - ix0) * 0.6)
        text(cv, ix0 + isz + u * 1.5, cy, str(name or "?"), 2.5 * scale, "regular", t.fg, va="m",
             max_w=ix1 - vw - ix0 - isz - u * 3.5, min_scale=0.7)


def draw(cv, snap, now):
    t, u = cv.theme, cv.u
    body = kit.chrome(cv, "Security", snap)
    sec = snap.get("security")
    if not isinstance(sec, dict):
        msg = as_dict(snap.get("errors")).get("homeassistant")
        if msg:
            return kit.empty_state(cv, body, "Home Assistant unreachable", str(msg)[:90])
        return kit.empty_state(cv, body, "No security devices", "Add an alarm, door or camera integration in Home Assistant")
    x0, y0, x1, y1 = body
    gap = cv.gap
    W, H = x1 - x0, y1 - y0
    top_h = min(H * 0.34, 26 * u)
    if cv.portrait:
        hero_h = min(H * 0.17, 20 * u)
        _hero(cv, (x0, y0, x1, y0 + hero_h), sec, snap)
        tl = _tiles(sec)
        tb = (x0, y0 + hero_h + gap, x1, y0 + hero_h + gap + 11 * u)
        _tile_grid(cv, tb, tl, cols=len(tl))
        ly0 = tb[3] + gap
    elif _has_cams(sec) and not cv.portrait and W > H * 1.2:
        # wide screen with pictures: cameras get a full-height right column (stacked),
        # status + lists share the left column so nothing gets squeezed
        rw = (W - gap) * 0.44
        lx1 = x1 - rw - gap
        lw = lx1 - x0
        th = min(H * 0.38, 30 * u)
        hs = x0 + lw * 0.5
        _hero(cv, (x0, y0, hs, y0 + th), sec, snap)
        _tile_grid(cv, (hs + gap, y0, lx1, y0 + th), _tiles(sec), cols=2)
        groups = _rows(sec, snap)
        issues = [str(i) for i in as_list(sec.get("issues"))]
        if issues:
            y1 -= int(u * 4.2)
            text(cv, x0, y1 + u * 1.6, "Trouble: " + ", ".join(issues), 2.3, "semibold", _col(cv, "warn"), max_w=W)
        lists = [g for g in groups if g[0] != _CAM_TITLE]
        ly = y0 + th + gap
        most = max([len(g[1]) for g in lists] or [1])
        scale = 1.1 if (y1 - ly) >= (most * 4.9 * 1.1 + 9) * u else 0.95
        if lists:
            cw = (lw - gap * (len(lists) - 1)) / float(len(lists))
            for k, (title, rows) in enumerate(lists):
                cx = x0 + k * (cw + gap)
                _list_card(cv, (cx, ly, cx + cw, y1), title, rows, scale)
        rows = next((g[1] for g in groups if g[0] == _CAM_TITLE), [])
        _cam_card(cv, (x1 - rw, y0, x1, y1), sec, snap, rows, 1.0, False)
        return
    else:
        split = x0 + W * 0.42
        _hero(cv, (x0, y0, split, y0 + top_h), sec, snap)
        _tile_grid(cv, (split + gap, y0, x1, y0 + top_h), _tiles(sec))
        ly0 = y0 + top_h + gap
    groups = _rows(sec, snap)
    issues = [str(i) for i in as_list(sec.get("issues"))]
    if issues:
        y1 -= int(u * 4.2)
        text(cv, x0, y1 + u * 1.6, "Trouble: " + ", ".join(issues), 2.3, "semibold", _col(cv, "warn"), max_w=W)
    if not groups:
        return
    n = len(groups)
    if cv.portrait:
        hdr = 9.0 * u
        pics = _has_cams(sec)

        def nrows(g):
            return max(len(g[1]), 7) if pics and g[0] == _CAM_TITLE else len(g[1])
        if pics:  # pictures get a full-width row of their own
            other = [g for g in groups if g[0] != _CAM_TITLE]
            rows_of = [other[i:i + 2] for i in range(0, len(other), 2)] + [[g for g in groups if g[0] == _CAM_TITLE]]
        else:
            rows_of = [groups[i:i + 2] for i in range(0, n, 2)]
        avail = y1 - ly0 - gap * (len(rows_of) - 1)
        scale = 1.0
        for sc in (1.25, 1.15, 1.0):
            if sum(hdr + max(nrows(g) for g in r) * 4.9 * sc * u for r in rows_of) <= avail:
                scale = sc
                break
        need = [hdr + max(nrows(g) for g in r) * 4.9 * scale * u for r in rows_of]
        extra = max(0.0, avail - sum(need)) / len(rows_of)
        yy = ly0
        for r, nh in zip(rows_of, need):
            ch = nh + extra if sum(need) <= avail else avail * nh / sum(need)
            cw = (W - gap * (len(r) - 1)) / float(len(r))
            for k, (title, rows) in enumerate(r):
                cx = x0 + k * (cw + gap)
                if pics and title == _CAM_TITLE:
                    _cam_card(cv, (cx, yy, cx + cw, yy + ch), sec, snap, rows, scale, True)
                else:
                    _list_card(cv, (cx, yy, cx + cw, yy + ch), title, rows, scale)
            yy += ch + gap
        return
    pics = _has_cams(sec)
    most = max([len(g[1]) for g in groups if g[0] != _CAM_TITLE or not pics] or [1])
    scale = 1.25 if (y1 - ly0) >= (most * 4.9 * 1.25 + 9) * u else 1.0
    # cameras get half the width with pictures side by side, so stills aren't squashed into strips
    lists = [g for g in groups if not (pics and g[0] == _CAM_TITLE)]
    cam_w = (W - gap) * 0.5 if pics and lists else (W if pics else 0)
    lw = W - cam_w - (gap if pics and lists else 0)
    cw = (lw - gap * (len(lists) - 1)) / float(len(lists)) if lists else 0
    for k, (title, rows) in enumerate(lists):
        cx = x0 + k * (cw + gap)
        _list_card(cv, (cx, ly0, cx + cw, y1), title, rows, 0.9 if pics else scale)  # narrower columns → smaller text
    if pics:
        rows = next(g[1] for g in groups if g[0] == _CAM_TITLE)
        _cam_card(cv, (x1 - cam_w, ly0, x1, y1), sec, snap, rows, scale, True)
