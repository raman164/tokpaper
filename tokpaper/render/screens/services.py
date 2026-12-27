# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Services screen: checks grouped by group; dot + name + target + latency/error per row; summary line."""
from __future__ import annotations

import math

from .. import kit
from ..kit import as_dict, as_list, fmt_num, num, text, text_w


def _lat_text(s):
    lat = num(s.get("latency_ms"))
    if lat is None:
        return ("%s ms" % kit.DASH) if s.get("up") else kit.DASH
    return "%s ms" % fmt_num(lat)


def _row(cv, box, s, two):
    t = cv.theme
    u = cv.u
    up = bool(s.get("up"))
    st = "ok" if up else "bad"
    ix0, iy0, ix1, iy1 = kit.card(cv, box, pad=u * (1.1 if two else 0.7))
    W = ix1 - ix0
    cy = (iy0 + iy1) / 2.0
    kit.status_dot(cv, ix0 + u * 0.9, cy, u * 0.9, st)
    rtext = _lat_text(s) if up else str(s.get("error") or kit.DASH)
    rcol = t.fg if up else kit.state_color(cv, st)
    rmax = W * 0.5
    rw = text(cv, ix1, cy if not two else iy0, rtext, 2.1, "semibold", rcol, ha="r", va="m" if not two else "t",
              max_w=rmax, min_scale=0.6) if False else 0
    f, shown = kit.fit_text(cv, rtext, "semibold", 2.1, rmax, 0.6)
    rw = int(f.getlength(shown))
    tx = ix0 + u * 2.7
    name = str(s.get("name") or "?")
    target = str(s.get("target") or "")
    if two:
        text(cv, ix1, iy0 + u * 0.1, rtext, 2.1, "semibold", rcol, ha="r", max_w=rmax, min_scale=0.6)
        text(cv, tx, iy0, name, 2.3, "semibold", t.fg, max_w=W - u * 2.7 - rw - u * 1.2, min_scale=0.6)
        if target:
            text(cv, tx, iy0 + u * 2.3 * 0.7 + u * 1.0, target, 1.8, "regular", t.dim, max_w=W - u * 2.7, min_scale=0.6)
    else:
        avail = W - u * 2.7 - rw - u * 1.2
        nw = text(cv, tx, cy, name, 2.0, "semibold", t.fg, va="m", max_w=avail * 0.55, min_scale=0.6)
        if target:
            text(cv, tx + nw + u * 1.2, cy, target, 1.8, "regular", t.dim, va="m", max_w=avail - nw - u * 1.2, min_scale=0.6)
        text(cv, ix1, cy, rtext, 2.1, "semibold", rcol, ha="r", va="m", max_w=rmax, min_scale=0.6)


def _plan(cv, W, H, counts, gap):
    """Pick (cols, row_h, two_line) so every group fits in H. counts = member counts per group."""
    u = cv.u
    hdr = 1.9 * u * 0.75 + 1.4 * u + 1.0 * u + gap * 0.5
    min_cols = max(1, int(round(W / (60 * u))))
    modes = ((6.0 * u, 7.2 * u, 26 * u, True), (3.9 * u, 4.6 * u, 38 * u, False))
    best = None
    for min_h, max_h, min_w, two in modes:
        maxc = max(1, int((W + gap) // (min_w + gap)))
        for cols in range(min(min_cols, maxc), maxc + 1):
            need = sum(hdr + (-(-c // cols)) * (min_h + gap) for c in counts)
            best = (cols, min_h, two, need)
            if need <= H:
                rows = sum(-(-c // cols) for c in counts)
                room = (H - len(counts) * hdr) / float(rows) - gap
                return cols, max(min_h, min(max_h, room)), two, hdr
    cols, min_h, two, need = best
    rows = sum(-(-c // cols) for c in counts)
    room = (H - len(counts) * hdr) / float(max(1, rows)) - gap
    return cols, max(2.6 * u, min(min_h, room)), False, hdr


def draw(cv, snap, now):
    u = cv.u
    body = kit.chrome(cv, "Services", snap)
    bx0, by0, bx1, by1 = body
    gap = min(cv.gap, int(u * 0.9))
    svcs = [s for s in as_list(snap.get("services")) if isinstance(s, dict)]
    errs = as_dict(snap.get("errors"))
    if not svcs:
        err = errs.get("services")
        hint = ("error: %s" % err) if isinstance(err, str) and err else "add services to tokpaper.toml"
        kit.empty_state(cv, body, "No services", hint)
        return

    total = len(svcs)
    up = sum(1 for s in svcs if s.get("up"))
    sy = kit.section_label(cv, bx0, by0, "%d up · %d down" % (up, total - up), w=bx1 - bx0)

    groups, order = {}, []
    for s in svcs:
        g = str(s.get("group") or "other")
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(s)
    for g in order:
        groups[g].sort(key=lambda s: (bool(s.get("up")), str(s.get("name") or "")))

    W = bx1 - bx0
    y = int(sy + u * 0.3)
    H = by1 - y
    cols, row_h, two, hdr = _plan(cv, W, H, [len(groups[g]) for g in order], gap)
    colw = (W - gap * (cols - 1)) / float(cols)
    for g in order:
        members = groups[g]
        ly = kit.section_label(cv, bx0, int(y + u * 1.0 * 0), "%s (%d)" % (g, len(members)), w=W)
        y = ly + u * 1.0 * 0 + gap * 0.5 + u * 0.5
        for i, s in enumerate(members):
            r, c = divmod(i, cols)
            x = bx0 + c * (colw + gap)
            yy = y + r * (row_h + gap)
            if yy + row_h > by1 + 1:
                break
            _row(cv, (int(x), int(yy), int(x + colw), int(yy + row_h)), s, two)
        y += (-(-len(members) // cols)) * (row_h + gap) + u * 0.5
