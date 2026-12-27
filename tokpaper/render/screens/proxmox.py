# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Proxmox screen: summary line, node card(s), guest grid (strict space budget) and storage anchored at the bottom."""
from __future__ import annotations

import math

from .. import kit
from ..kit import as_dict, as_list, fmt_gb, fmt_num, num, text, text_w

_NODE_STATE = {"online": "ok", "offline": "bad"}
_GUEST_STATE = {"running": "ok", "stopped": "offline", "paused": "warn"}


def _node_state(status):
    return _NODE_STATE.get(str(status or "").lower(), "warn")


def _guest_state(status):
    return _GUEST_STATE.get(str(status or "").lower(), "warn")


def _mem_text(used, total):
    u, t = num(used), num(total)
    if u is None or t is None:
        return kit.DASH
    if t >= 1000:
        return "%s / %s" % (fmt_num(u), fmt_gb(t))
    return "%s / %s GB" % (fmt_num(u, 1), fmt_num(t, 1))


def _mem_frac(used, total):
    u, t = num(used), num(total)
    if u is None or t is None or t <= 0:
        return None
    return max(0.0, min(1.0, u / t))


# --------------------------------------------------------------------------- nodes
def _meter_h(u, size):
    return size * u * 0.7 + 1.5 * u + 1.7 * u


def _node_h(cv, node):
    u = cv.u
    h = 3.5 * u + 3.6 * u  # title row + top/bottom padding
    n = 0
    if num(node.get("cpu_pct")) is not None:
        n += 1
    if _mem_frac(node.get("mem_used_gb"), node.get("mem_total_gb")) is not None:
        n += 1
    if n == 0:
        h += 2 * u
    h += n * _meter_h(u, 2.3) + max(0, n - 1) * 1.8 * u
    return int(math.ceil(h))


def _node_card(cv, box, node):
    u = cv.u
    inner = kit.card(cv, box, title=str(node.get("name") or "node"), pad=u * 1.8)
    ix0, iy0, ix1, iy1 = inner
    kit.status_dot(cv, ix1 - u * 1.2, iy0 - u * 2.9, u * 1.0, _node_state(node.get("status")))
    y = iy0
    cpu = num(node.get("cpu_pct"))
    if cpu is not None:
        y = kit.meter(cv, ix0, y, ix1 - ix0, "CPU", "%s%%" % fmt_num(cpu, 1), cpu / 100.0, kit.level(cpu / 100.0)) + u * 1.8
    mf = _mem_frac(node.get("mem_used_gb"), node.get("mem_total_gb"))
    if mf is not None:
        kit.meter(cv, ix0, y, ix1 - ix0, "Memory", _mem_text(node.get("mem_used_gb"), node.get("mem_total_gb")), mf, kit.level(mf))


def _node_boxes(cv, box, nodes, node_h, gap):
    """Nodes side by side (cols from width), stacked if more. Returns (boxes, total_h)."""
    u = cv.u
    x0, y0, x1, _ = box
    W = x1 - x0
    cols = max(1, min(len(nodes), int((W + gap) // (34 * u + gap))))
    rows = -(-len(nodes) // cols)
    cw = (W - gap * (cols - 1)) / float(cols)
    boxes = []
    for i in range(len(nodes)):
        r, c = divmod(i, cols)
        bx = x0 + c * (cw + gap)
        by = y0 + r * (node_h + gap)
        boxes.append((int(bx), int(by), int(bx + cw), int(by + node_h)))
    return boxes, rows * node_h + (rows - 1) * gap


# --------------------------------------------------------------------------- guests
def _guest_name(g):
    return str(g.get("name") or ("vmid %s" % g.get("vmid")))


def _guest_cell(cv, box, g):
    t = cv.theme
    u = cv.u
    two = (box[3] - box[1]) >= 8.2 * u
    inner = kit.card(cv, box, pad=u * (1.3 if two else 0.9))
    ix0, iy0, ix1, iy1 = inner
    W = ix1 - ix0
    ih = iy1 - iy0
    kind = "VM" if str(g.get("type")).lower() in ("vm", "qemu") else "CT"
    bw = text_w(cv, kind, 1.7, "semibold") + int(1.7 * u * 0.6 * 2)
    bh = int(1.7 * u * 1.85)
    content = bh + (u * 1.4 + 2.0 * u * 0.7 if two else 0)
    top = iy0 + max(0.0, (ih - content) / 2.0)
    cy = top + bh / 2.0
    kit.status_dot(cv, ix0 + u * 0.9, cy, u * 0.9, _guest_state(g.get("status")))
    kit.badge(cv, ix1, int(top), kind, 1.7, ha="r")
    text(cv, ix0 + u * 2.7, cy, _guest_name(g), 2.4, "semibold", t.fg, va="m",
         max_w=W - u * 2.7 - bw - u * 1.0, min_scale=0.5)
    if two:
        cpu = num(g.get("cpu_pct"))
        l2 = ("CPU %s%%" % fmt_num(cpu)) if cpu is not None else "CPU %s" % kit.DASH
        text(cv, ix0, top + bh + u * 1.4, l2 + "   " + _mem_text(g.get("mem_used_gb"), g.get("mem_total_gb")),
             2.0, "regular", t.dim, max_w=W, min_scale=0.6)


def _plan_grid(cv, area, n, gap):
    """Pick (cols, rows, cell_h, shown) so the grid fits strictly inside area."""
    u = cv.u
    W, H = area[2] - area[0], area[3] - area[1]
    best = None
    # (min cell width, min cell h, max cell h)
    for min_w, min_h, max_h in ((30 * u, 10.2 * u, 10.6 * u), (24 * u, 5.4 * u, 8.0 * u), (19 * u, 5.4 * u, 8.0 * u), (15 * u, 5.4 * u, 8.0 * u)):
        cols = max(1, min(n, int((W + gap) // (min_w + gap))))
        rows_fit = int((H + gap) // (min_h + gap))
        cap = rows_fit * cols
        best = (cols, rows_fit, min_h, max_h, cap)
        if cap >= n:
            rows = -(-n // cols)
            ch = min(max_h, (H - gap * (rows - 1)) / float(rows))
            return cols, rows, ch, n
    cols, rows_fit, min_h, max_h, cap = best
    rows_fit = max(1, rows_fit)
    ch = min(max_h, (H - gap * (rows_fit - 1)) / float(rows_fit))
    show = max(0, rows_fit * cols - 1)
    return cols, rows_fit, ch, show


def _guest_grid(cv, area, guests, gap):
    t = cv.theme
    u = cv.u
    n = len(guests)
    if n == 0:
        kit.empty_state(cv, area, "No guests", None)
        return
    if area[3] - area[1] < 5.4 * u:
        return
    gap = min(gap, int(u * 1.0))
    cols, rows, ch, show = _plan_grid(cv, area, n, gap)
    cw = ((area[2] - area[0]) - gap * (cols - 1)) / float(cols)
    more = n - show
    for i in range(show + (1 if more > 0 else 0)):
        r, c = divmod(i, cols)
        bx = area[0] + c * (cw + gap)
        by = area[1] + r * (ch + gap)
        box = (int(bx), int(by), int(bx + cw), int(by + ch))
        if i < show:
            _guest_cell(cv, box, guests[i])
        else:
            kit.card(cv, box, pad=u * 1.0)
            text(cv, (box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0, "+%d more" % more, 2.6, "semibold", t.dim,
                 ha="m", va="m", max_w=cw - u * 2)


# --------------------------------------------------------------------------- storage
_LABEL_H = lambda u: 1.9 * u * 0.75 + 1.4 * u


def _storage_plan(cv, w, n, max_h, gap):
    """(cols, rows_shown, total_h, row_h) for n storages in width w within max_h (label included)."""
    u = cv.u
    row_h = _meter_h(u, 2.2) + 1.6 * u
    avail = max_h - _LABEL_H(u) - 0.4 * u
    maxcols = max(1, int((w + gap) // (28 * u + gap)))
    for cols in range(1, maxcols + 1):
        rows = -(-n // cols)
        if rows * row_h <= avail + 1.6 * u:
            return cols, rows, int(_LABEL_H(u) + 0.4 * u + rows * row_h - 1.6 * u), row_h
    rows = max(1, int((avail + 1.6 * u) // row_h))
    return maxcols, rows, int(_LABEL_H(u) + 0.4 * u + rows * row_h - 1.6 * u), row_h


def _draw_storage(cv, box, storage, plan, gap):
    u = cv.u
    cols, rows, _, row_h = plan
    x0, y0, x1, y1 = box
    ly = kit.section_label(cv, x0, y0, "Storage", w=x1 - x0)
    cw = ((x1 - x0) - gap * (cols - 1)) / float(cols)
    y = ly + 0.4 * u
    for i, s in enumerate(storage[: rows * cols]):
        r, c = divmod(i, cols)
        pct = num(s.get("pct"))
        frac = 0.0 if pct is None else max(0.0, min(1.0, pct / 100.0))
        val = "%s / %s" % (fmt_gb(num(s.get("used_gb"))), fmt_gb(num(s.get("total_gb"))))
        kit.meter(cv, int(x0 + c * (cw + gap)), int(y + r * row_h), int(cw), str(s.get("name") or "storage"), val, frac,
                  kit.level(frac), size=2.2)


def draw(cv, snap, now):
    u = cv.u
    body = kit.chrome(cv, "Proxmox", snap)
    bx0, by0, bx1, by1 = body
    gap = cv.gap
    px = snap.get("proxmox")
    px = as_dict(px) if isinstance(px, dict) else {}
    errs = as_dict(snap.get("errors"))
    nodes = [n for n in as_list(px.get("nodes")) if isinstance(n, dict)][:6]
    guests = [g for g in as_list(px.get("guests")) if isinstance(g, dict)]
    storage = [s for s in as_list(px.get("storage")) if isinstance(s, dict)]
    storage.sort(key=lambda s: -(num(s.get("pct"), -1)))
    counts = as_dict(px.get("counts"))

    if not (nodes or guests or storage):
        err = errs.get("proxmox")
        hint = ("error: %s" % err) if isinstance(err, str) and err else "check the [proxmox] section"
        kit.empty_state(cv, body, "Proxmox unreachable", hint)
        return

    total = num(counts.get("total"))
    running = num(counts.get("running"))
    total = int(total) if total is not None else len(guests)
    running = int(running) if running is not None else sum(1 for g in guests if str(g.get("status")).lower() == "running")
    W, H = bx1 - bx0, by1 - by0
    y = kit.section_label(cv, bx0, by0, "%d running · %d total" % (running, total), w=W)
    y = int(y + u * 0.3)

    wide = W > H * 1.25 and storage and nodes
    node_h = max((_node_h(cv, nd) for nd in nodes), default=0)

    if wide:
        # nodes left, storage right, same band; band height from the taller of the two
        sw = int(W * 0.38)
        sx0 = bx1 - sw
        splan = _storage_plan(cv, sw, len(storage), (by1 - y) * 0.4, gap)
        nbox0 = (bx0, y, sx0 - gap * 2, by1)
        nb, nh = _node_boxes(cv, nbox0, nodes, node_h, gap)
        band = max(nh, splan[2])
        if nh < band and len(nodes) == 1:
            node_h = band
            nb, nh = _node_boxes(cv, nbox0, nodes, node_h, gap)
        for b, nd in zip(nb, nodes):
            _node_card(cv, b, nd)
        _draw_storage(cv, (sx0, y, bx1, y + band), storage, splan, gap)
        gy = y + band + gap
        _guest_grid(cv, (bx0, int(gy), bx1, by1), guests, gap)
        return

    # portrait / narrow: storage reserved FIRST at the bottom, grid gets what is left
    sbox = None
    if storage:
        splan = _storage_plan(cv, W, len(storage), H * 0.28, gap)
        sbox = (bx0, by1 - splan[2], bx1, by1)
    if nodes:
        nb, nh = _node_boxes(cv, (bx0, y, bx1, by1), nodes, node_h, gap)
        for b, nd in zip(nb, nodes):
            _node_card(cv, b, nd)
        y = int(y + nh + gap)
    gy1 = (sbox[1] - gap) if sbox else by1
    _guest_grid(cv, (bx0, y, bx1, gy1), guests, gap)
    if sbox:
        _draw_storage(cv, sbox, storage, splan, gap)
