# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Front door: the latest visitor picture (doorbell event clip), last ring, and recent rings / people / motion.

Battery doorbells have no live still, so the picture is the thumbnail of the newest event clip. Display-only."""
from __future__ import annotations

import io
from datetime import datetime

from PIL import Image, ImageOps

from .. import kit
from ..kit import as_dict, as_list, num, text
from .security import _ago, _col, _icon

_WORD = {"ring": "Rang", "person": "Person", "motion": "Motion", "sound": "Sound"}
_RECENT_S = 120


def _photo():
    """-> (PIL image, event ts, kinds) of the latest visitor, or (None, None, [])."""
    try:
        from ...doorcache import CACHE
        for name in list(CACHE._img):
            got = CACHE.image(name)
            if got:
                return Image.open(io.BytesIO(got[0])), got[1], list(got[2] or [])
    except Exception:  # noqa: BLE001 - a broken picture never breaks the screen
        pass
    return None, None, []


def _label(kinds):
    ks = [k for k in as_list(kinds) if isinstance(k, str)]
    if "ring" in ks:
        return "Rang"
    return " + ".join(_WORD.get(k, k.title()) for k in ks[:2]) or "Event"


def _when(snap, ts):
    ts, now = num(ts), num(snap.get("ts"))
    if ts is None:
        return kit.DASH
    d = datetime.fromtimestamp(ts)
    hm = d.strftime("%H:%M")
    if now is not None and datetime.fromtimestamp(now).date() == d.date():
        return hm
    if now is not None and 0 <= now - ts < 6 * 86400:
        return d.strftime("%a ") + hm
    return d.strftime("%b %d ") + hm


def _photo_card(cv, box, fd, snap):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title="Latest visitor", pad=u * 2.0)
    bx = (int(ix0), int(iy0), int(ix1), int(iy1))
    bw, bh = bx[2] - bx[0], bx[3] - bx[1]
    if bw < 20 or bh < 20:
        return
    im, ts, kinds = _photo()
    kit.rrect(cv, bx, u * 1.0, fill=t.soft)
    if im is None:
        cx, cy = (bx[0] + bx[2]) / 2.0, (bx[1] + bx[3]) / 2.0
        _icon(cv, cx, cy - u * 6, u * 7, "bell", False, t.dim)
        text(cv, cx, cy + u * 1.5, "No visitor photo yet", 3.0, "semibold", t.fg, ha="m", va="m", max_w=bw * 0.9)
        text(cv, cx, cy + u * 5.5, "It appears after the next ring or person at the door", 2.2, "regular", t.dim,
             ha="m", va="m", max_w=bw * 0.9)
        return
    try:
        im = ImageOps.exif_transpose(im)
        if getattr(im, "is_animated", False):
            im.seek(0)
        im = ImageOps.contain(im.convert("RGB"), (bw, bh), Image.LANCZOS)
        if cv.img.mode == "L":
            im = ImageOps.autocontrast(im.convert("L"), cutoff=1)
        cv.img.paste(im, (bx[0] + (bw - im.width) // 2, bx[1] + (bh - im.height) // 2))
    except Exception:  # noqa: BLE001
        return
    ago = _ago(snap, ts, " ago")
    tag = _label(kinds) + (" · " + ago if ago else "")
    recent = num(ts) is not None and num(snap.get("ts"), 0) - num(ts) < _RECENT_S
    kit.chip(cv, bx[2] - u * 1.0, bx[3] - u * 5.0, tag,
             "offline" if t.name == "paper" else ("warn" if recent else "ok"), size=2.3, ha="r")


def _status_card(cv, box, fd, snap):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title=str(fd.get("name") or "Doorbell"), pad=u * 2.0)
    h = iy1 - iy0
    ring = _ago(snap, fd.get("last_ring_ts"))
    recent = num(fd.get("last_ring_ts")) is not None and num(snap.get("ts"), 0) - num(fd.get("last_ring_ts")) < _RECENT_S
    if fd.get("available") is False:
        big, tone = "Offline", "dim"
    elif recent:
        big, tone = "Ringing now", "warn"
    else:
        big, tone = ("Rang " + ring) if ring else "No rings yet", "neutral" if ring else "dim"
    isz = min(h * 0.55, u * 7)
    _icon(cv, ix0 + isz / 2.0, iy0 + h * 0.36, isz, "bell", recent, _col(cv, tone) if tone != "neutral" else t.fg)
    tx = ix0 + isz + u * 2.2
    text(cv, tx, iy0 + h * 0.36, big, 4.6, "bold", t.fg if tone == "neutral" else _col(cv, tone), va="m",
         max_w=ix1 - tx, min_scale=0.55)
    ev = _ago(snap, fd.get("last_event_ts"))
    sub = ("Last seen: %s %s" % (fd.get("last_event"), ev)) if ev and fd.get("last_event") else "No person or motion yet"
    text(cv, ix0, iy0 + h * 0.82, sub, 2.4, "regular", t.dim, va="m", max_w=ix1 - ix0)


def _recent_card(cv, box, fd, snap, hint):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, title="Recent", pad=u * 2.0)
    if hint:
        iy1 -= u * 4.6
        text(cv, (ix0 + ix1) / 2.0, iy1 + u * 2.6, hint, 2.2, "semibold", _col(cv, "accent"), ha="m", va="m",
             max_w=ix1 - ix0)
    evs = [e for e in as_list(fd.get("events")) if isinstance(e, dict)]
    if not evs:
        text(cv, ix0, iy0 + u * 1.5, "Nothing yet", 2.6, "regular", t.dim)
        return
    rowh = u * 4.6
    fit = max(1, int((iy1 - iy0) // rowh))
    for k, e in enumerate(evs[:fit]):
        cy = iy0 + k * rowh + rowh / 2.0
        kinds = as_list(e.get("kinds"))
        ring = "ring" in kinds
        isz = u * 3.0
        col = _col(cv, "accent") if ring else t.dim
        _icon(cv, ix0 + isz / 2.0, cy, isz, "bell" if ring else "motion", ring, col)
        vw = text(cv, ix1, cy, _when(snap, e.get("ts")), 2.4, "regular", t.dim, ha="r", va="m")
        text(cv, ix0 + isz + u * 1.5, cy, _label(kinds), 2.5, "semibold" if ring else "regular", t.fg, va="m",
             max_w=ix1 - vw - ix0 - isz - u * 3.0)


def draw(cv, snap, now):
    body = kit.chrome(cv, "Front door", snap)
    fd = snap.get("frontdoor")
    if not isinstance(fd, dict):
        msg = as_dict(snap.get("errors")).get("homeassistant")
        if msg:
            return kit.empty_state(cv, body, "Home Assistant unreachable", str(msg)[:90])
        return kit.empty_state(cv, body, "No doorbell", "Add a doorbell (e.g. Google Nest) in Home Assistant")
    hint = "Tap the middle for live video" if fd.get("live") else None  # Tab/phone; e-ink readers close instead
    x0, y0, x1, y1 = body
    gap = cv.gap
    W, H = x1 - x0, y1 - y0
    if cv.portrait:
        ph = H * 0.55
        _photo_card(cv, (x0, y0, x1, y0 + ph), fd, snap)
        sh = min(H * 0.15, cv.u * 16)
        _status_card(cv, (x0, y0 + ph + gap, x1, y0 + ph + gap + sh), fd, snap)
        _recent_card(cv, (x0, y0 + ph + sh + gap * 2, x1, y1), fd, snap, hint)
        return
    pw = (W - gap) * 0.6
    _photo_card(cv, (x0, y0, x0 + pw, y1), fd, snap)
    rx = x0 + pw + gap
    sh = min(H * 0.3, cv.u * 18)
    _status_card(cv, (rx, y0, x1, y0 + sh), fd, snap)
    _recent_card(cv, (rx, y0 + sh + gap, x1, y1), fd, snap, hint)
