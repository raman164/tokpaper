# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Engines: one card per LLM engine - tok/s hero, kind badge, KV/prefix meters, request counts, Ollama model list."""
from __future__ import annotations

from .. import kit
from ..kit import as_list, fmt_num, get, level, num, text, text_w

KINDS = {"vllm": "vLLM", "llamacpp": "llama.cpp", "llama.cpp": "llama.cpp", "ollama": "Ollama", "seppia": "Seppia", "openai": "OpenAI API"}
MAX_MODELS = 4


def _big(v):
    f = num(v)
    if f is None:
        return kit.DASH
    for lim, suf in ((1e12, " T"), (1e9, " B"), (1e6, " M"), (1e3, " K")):
        if abs(f) >= lim:
            x = f / lim
            return ("%.1f" % x if x < 100 else "%.0f" % x) + suf
    return "%d" % round(f)


def _engines(snap):
    return [e for e in as_list(get(snap, "engines")) if isinstance(e, dict)]


def _model_list(e):
    return [m for m in as_list(e.get("models")) if isinstance(m, dict)]


def _plan(e, compact):
    """What a card shows: meters [(label, text, frac, state)], cells [(label, value)], models."""
    kv, pf = num(e.get("kv_pct")), num(e.get("prefix_hit_pct"))
    meters, cells = [], []
    if kv is not None:
        meters.append(("KV cache", "%s%%" % fmt_num(kv), kv / 100.0, level(kv / 100.0, 0.95, 1.01)))
    if pf is not None:
        meters.append(("Prefix hits", "%s%%" % fmt_num(pf), pf / 100.0, "ok"))
    if compact:
        cells += [(l, v) for l, v, _f, _s in [(m[0].split()[0].upper(), m[1], 0, 0) for m in meters]]
        meters = []
    if num(e.get("running")) is not None and e.get("kind") != "ollama":
        cells.append(("RUNNING", fmt_num(e.get("running"))))
    if num(e.get("waiting")) is not None:
        cells.append(("WAITING", fmt_num(e.get("waiting"))))
    ttft = num(e.get("ttft_ms"))
    if ttft is not None:
        cells.append(("TTFT", "%s ms" % fmt_num(ttft, 0) if ttft < 1000 else "%s s" % fmt_num(ttft / 1000.0, 1)))
    for key, lab in (("prefill_tok_s", "PREFILL tok/s"), ("decode_tok_s", "DECODE tok/s")):
        v = num(e.get(key))
        if v is not None:
            cells.append((lab, fmt_num(v, 1 if v < 100 else 0)))
    if num(e.get("prompt_tokens_total")) is not None:
        cells.append(("PROMPT", _big(e.get("prompt_tokens_total"))))
    if num(e.get("gen_tokens_total")) is not None:
        cells.append(("GENERATED", _big(e.get("gen_tokens_total"))))
    models = _model_list(e) if e.get("kind") == "ollama" else []
    return meters, cells, models


def _cols(W, u):
    return 4 if W >= u * 58 else 2


def _flow(e, W, u, compact):
    """Height in u at scale 1."""
    if not e.get("up"):
        return 8.0 + 6.0 + 12.0
    meters, cells, models = _plan(e, compact)
    cols = _cols(W, u)
    if compact:
        cols = max(cols, 3) if W >= u * 40 else cols
    f = 8.0 + 7.5 + 1.5 + len(meters) * 6.6
    if cells:
        f += -(-len(cells) // cols) * 8.2
    if models:
        f += 3.6 + (min(len(models), MAX_MODELS) + (1 if len(models) > MAX_MODELS else 0)) * 3.9
    return f


def _hero(e):
    """(value, unit, label) for the big number."""
    if e.get("kind") == "ollama":
        ms = _model_list(e)
        vram = sum(num(m.get("vram_gb"), 0) or 0 for m in ms)
        if not ms:
            return "idle", None, "no model loaded"
        return fmt_num(vram, 1), "GB VRAM", "%d loaded" % len(ms)
    tok = num(e.get("tok_s"))
    if tok is not None and tok > 0:
        return fmt_num(tok, 1 if tok < 100 else 0), "tok/s", "now"
    avg = num(e.get("avg_tok_s"))
    run = num(e.get("running"))
    if tok is not None or run is not None:  # live info present and not generating -> idle
        if tok == 0 or run == 0:
            if avg is not None and avg > 0:
                return "idle", None, "avg %s tok/s" % fmt_num(avg, 1 if avg < 100 else 0)
            return "idle", None, "no active requests"
    if avg is not None and avg > 0:
        return fmt_num(avg, 1 if avg < 100 else 0), "tok/s", "avg"
    return kit.DASH, "tok/s", None


def _wrap(cv, s, size, weight, max_w, lines):
    words, out, cur = str(s).split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if cur and text_w(cv, t, size, weight) > max_w:
            out.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        out.append(cur)
    return out[:lines]


def _header(cv, ix0, y, ix1, s, e, state):
    t, u = cv.theme, cv.u
    r = u * 1.0 * s
    kit.status_dot(cv, ix0 + r * 1.2, y + 2.9 * s * u * 0.35, r, state)
    kind = KINDS.get(str(e.get("kind")).lower(), str(e.get("kind") or "engine"))
    bw, _h = kit.badge(cv, ix1, y - u * 0.2 * s, kind, size=1.9 * s, ha="r")
    tx = ix0 + u * 3.4 * s
    text(cv, tx, y, str(e.get("name") or "engine"), 2.9 * s, "semibold", t.fg, max_w=ix1 - tx - bw - u * 1.5)
    if e.get("up"):
        model = e.get("model")
        if model:
            text(cv, tx, y + u * 3.9 * s, model, 2.1 * s, "regular", t.dim, max_w=ix1 - tx)
        else:
            text(cv, tx, y + u * 3.9 * s, "no model reported", 2.1 * s, "regular", t.dim)
    else:
        text(cv, tx, y + u * 3.9 * s, "engine offline", 2.1 * s, "regular", t.dim)


def _card(cv, box, e, s, compact, spare_ref=0.0):
    t, u = cv.theme, cv.u
    ix0, iy0, ix1, iy1 = kit.card(cv, box, pad=u * 2.2)
    W = ix1 - ix0
    y = iy0
    up = bool(e.get("up"))
    _header(cv, ix0, y, ix1, s, e, "ok" if up else "bad")
    y += u * 8.0 * s + spare_ref * 0.3
    if not up:
        kit.chip(cv, ix0, y, "DOWN", "bad", size=2.2 * s)
        y += u * 6.0 * s
        err = e.get("error") or "no response"
        for ln in _wrap(cv, err, 2.3 * s, "regular", W, 3):
            text(cv, ix0, y, ln, 2.3 * s, "regular", t.fg if t.name == "paper" else kit.state_color(cv, "bad"), max_w=W)
            y += u * 3.4 * s
        return
    meters, cells, models = _plan(e, compact)
    spare_e = max(0.0, (iy1 - iy0) - _flow(e, W, u, compact) * u * s - spare_ref * 0.3)
    k = max(1, (1 if meters else 0) + (1 if cells else 0) + (1 if models else 0))
    g = spare_e / k if spare_ref else 0.0
    val, unit, label = _hero(e)
    hs = 8.0 * s
    hw, _h = kit.stat(cv, ix0, y, val, unit=unit, size=hs, max_w=W * 0.8)
    if label:
        lw = text_w(cv, label, 2.4 * s, "semibold")
        if hw + lw + u * 2 < W:
            text(cv, ix1, y + hs * u * 0.7, label, 2.4 * s, "semibold", t.dim, ha="r", va="b")
    y += u * 9.0 * s + g
    for lab, vt, frac, st in meters:
        y = kit.meter(cv, ix0, y, W, lab, vt, frac, st, size=2.2 * s, bar_h=1.6 * s) + u * 2.4 * s
    if meters:
        y += g
    if cells:
        cols = _cols(W, u)
        if compact and W >= u * 40:
            cols = max(cols, 3)
        cw = W / float(cols)
        for i, (lab, v) in enumerate(cells):
            r_, c_ = divmod(i, cols)
            cx, cy = ix0 + c_ * cw, y + r_ * u * 8.2 * s
            text(cv, cx, cy, lab, 1.9 * s, "semibold", t.dim, max_w=cw - u)
            text(cv, cx, cy + u * 3.2 * s, v, 3.5 * s, "semibold", t.fg, max_w=cw - u * 1.2 * s)
        y += -(-len(cells) // cols) * u * 8.2 * s + g
    if models:
        kit.hline(cv, ix0, ix1, int(y - u * 0.8 * s))
        y += u * 0.6 * s
        text(cv, ix0, y, "LOADED MODELS", 1.8 * s, "semibold", t.dim)
        y += u * 3.6 * s
        for m in models[:MAX_MODELS]:
            g = num(m.get("vram_gb"))
            gt = ("%s GB" % fmt_num(g, 1)) if g is not None else kit.DASH
            gw = text(cv, ix1, y, gt, 2.4 * s, "semibold", t.fg, ha="r")
            text(cv, ix0, y, str(m.get("name") or "model"), 2.4 * s, "regular", t.fg, max_w=W - gw - u * 2)
            y += u * 3.9 * s
        if len(models) > MAX_MODELS:
            text(cv, ix0, y, "+%d more" % (len(models) - MAX_MODELS), 2.0 * s, "regular", t.dim)


def draw(cv, snap, now):
    u = cv.u
    body = kit.chrome(cv, "Engines", snap)
    engs = _engines(snap)
    if not engs:
        return kit.empty_state(cv, body, "No engines configured", "Add an engine with kind = \"vllm\", \"llamacpp\" or \"ollama\"")
    n = len(engs)
    W, H = body[2] - body[0], body[3] - body[1]
    gap = cv.gap
    maxc = 2 if cv.portrait else 4
    best = None
    for cols in range(1, min(n, maxc) + 1):
        if cols * u * 34 + gap * (cols - 1) > W:
            continue
        rows = -(-n // cols)
        cw = (W - gap * (cols - 1)) / float(cols)
        iw = cw - u * 4.4
        ch = (H - gap * (rows - 1)) / float(rows)
        for compact in (False, True):
            F = max(_flow(e, iw, u, compact) for e in engs)
            sc = max(0.5, min((ch - u * 4.4) / (F * u), cw / (44.0 * u) * 1.15, 1.8 if cv.portrait else 1.35))
            if sc >= 0.78 or compact:
                break
        key = (not compact, round(sc, 2))
        if best is None or key > best[0]:
            best = (key, cols, rows, cw, ch, F, sc, compact)
    if best is None:
        best = ((0, 0), 1, n, W, (H - gap * (n - 1)) / float(n), 30.0, 0.5, True)
    _k, cols, rows, cw, ch, F, s, compact = best
    card_h = min(ch, (F * s + 5.0) * u) if (rows == 1 and cv.portrait) else ch
    spare_ref = 0.0 if (cv.portrait or rows != 1 and False) else max(0.0, (card_h - u * 4.4) - F * u * s)
    for i, e in enumerate(engs):
        r, c = divmod(i, cols)
        x0 = int(body[0] + c * (cw + gap))
        y0 = int(body[1] + r * (card_h + gap))
        _card(cv, (x0, y0, int(x0 + cw), int(y0 + card_h)), e, s, compact, spare_ref)
