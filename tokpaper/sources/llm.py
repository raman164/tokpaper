# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""LLM engine status parsing for vLLM, llama.cpp and Ollama (pure parse functions)."""
from . import prom

__all__ = ["vllm_engine", "llamacpp_engine", "ollama_engine", "seppia_engine", "openai_engine", "down_engine"]

_ENGINE_KEYS = {
    "name", "kind", "up", "error", "model", "running", "waiting", "kv_pct",
    "prefix_hit_pct", "prompt_tokens_total", "gen_tokens_total", "tok_s",
    "avg_tok_s", "models", "ttft_ms", "prefill_tok_s", "decode_tok_s", "timing_totals",
}


def _base(name, kind):
    return {
        "name": name, "kind": kind, "up": True, "error": None, "model": None,
        "running": None, "waiting": None, "kv_pct": None, "prefix_hit_pct": None,
        "prompt_tokens_total": None, "gen_tokens_total": None, "tok_s": None,
        "avg_tok_s": None, "models": [],
        # recent request timing: time to first token, prompt (prefill) and generation (decode) speed
        "ttft_ms": None, "prefill_tok_s": None, "decode_tok_s": None, "timing_totals": None,
    }


def _round1(x):
    return round(x, 1) if isinstance(x, float) else x


def _int_total(parsed, name):
    total = prom.metric_sum(parsed, name)
    if total is None:
        return None
    try:
        return int(round(total))
    except (OverflowError, ValueError):
        return None


def _tok_s(gen_total, prev, dt):
    """(gen_total - prev gen) / dt when valid; None on reset/missing/bad dt."""
    if prev is None or dt is None or gen_total is None:
        return None
    try:
        prev_gen = prev.get("gen_tokens_total")
        dt = float(dt)
    except (TypeError, ValueError, AttributeError):
        return None
    if prev_gen is None or dt <= 0:
        return None
    delta = gen_total - prev_gen
    if delta < 0:
        return None
    return _round1(delta / dt)


def _first_model_name(parsed):
    """Return the first model_name label seen on any vllm metric (or None)."""
    for metric, series in parsed.items():
        if metric.startswith("vllm:"):
            for labels, _value in series:
                if "model_name" in labels:
                    return labels["model_name"]
    return None


def vllm_engine(name, metrics_text, prev=None, dt=None):
    """Build a vLLM engine status dict from /metrics text (never raises)."""
    e = _base(name, "vllm")
    try:
        parsed = prom.parse_prometheus(metrics_text or "")
    except Exception:
        return e
    e["model"] = _first_model_name(parsed)
    e["running"] = _int_total(parsed, "vllm:num_requests_running")
    e["waiting"] = _int_total(parsed, "vllm:num_requests_waiting")
    kv = prom.metric_sum(parsed, "vllm:kv_cache_usage_perc")
    if kv is None:
        kv = prom.metric_sum(parsed, "vllm:gpu_cache_usage_perc")
    if kv is not None:
        e["kv_pct"] = _round1(kv * 100)
    hits = prom.metric_sum(parsed, "vllm:prefix_cache_hits_total")
    queries = prom.metric_sum(parsed, "vllm:prefix_cache_queries_total")
    if hits is not None and queries is not None and queries > 0:
        e["prefix_hit_pct"] = _round1(hits / queries * 100)
    e["prompt_tokens_total"] = _int_total(parsed, "vllm:prompt_tokens_total")
    e["gen_tokens_total"] = _int_total(parsed, "vllm:generation_tokens_total")
    e["tok_s"] = _tok_s(e["gen_tokens_total"], prev, dt)
    try:
        _vllm_timing(e, parsed, prev)
    except Exception:  # noqa: BLE001 - timing is optional
        pass
    return e


_VLLM_TIMING = {
    "ttft_s": "vllm:time_to_first_token_seconds_sum", "ttft_n": "vllm:time_to_first_token_seconds_count",
    "prefill_s": "vllm:request_prefill_time_seconds_sum", "prompt_tok": "vllm:request_prompt_tokens_sum",
    "decode_s": "vllm:request_decode_time_seconds_sum", "gen_tok": "vllm:request_generation_tokens_sum",
    "done_n": "vllm:request_decode_time_seconds_count",
}


def _rate(tokens, seconds):
    if tokens is None or seconds is None or seconds <= 0 or tokens < 0:
        return None
    return _round1(float(tokens) / float(seconds))


def _vllm_timing(e, parsed, prev):
    """TTFT / prefill / decode from vLLM's per-request histograms.

    Uses only the requests that finished since the previous snapshot; when none did, keeps the previous
    values (so an idle engine still shows its last turn); on the first snapshot or a counter reset it
    falls back to the averages since the engine started."""
    tot = {k: prom.metric_sum(parsed, m) for k, m in _VLLM_TIMING.items()}
    if tot["ttft_n"] is None and tot["done_n"] is None:
        return
    e["timing_totals"] = tot
    ptot = prev.get("timing_totals") if isinstance(prev, dict) else None
    d = None
    if isinstance(ptot, dict):
        d = {k: (tot[k] - ptot[k]) if isinstance(tot[k], (int, float)) and isinstance(ptot.get(k), (int, float)) else None
             for k in tot}
        if any(v is not None and v < 0 for v in d.values()):
            d = None  # engine restarted: counters went backwards
    if d is not None and not (d["ttft_n"] or d["done_n"]):
        for k in ("ttft_ms", "prefill_tok_s", "decode_tok_s"):
            e[k] = prev.get(k)
        return
    src = d if d is not None else tot
    if src["ttft_n"] and src["ttft_s"] is not None:
        e["ttft_ms"] = round(src["ttft_s"] / src["ttft_n"] * 1000.0)
    elif d is not None:
        e["ttft_ms"] = prev.get("ttft_ms")
    if src["done_n"]:
        e["prefill_tok_s"] = _rate(src["prompt_tok"], src["prefill_s"])
        e["decode_tok_s"] = _rate(src["gen_tok"], src["decode_s"])
    elif d is not None:
        e["prefill_tok_s"], e["decode_tok_s"] = prev.get("prefill_tok_s"), prev.get("decode_tok_s")


def llamacpp_engine(name, metrics_text, prev=None, dt=None):
    """Build a llama.cpp engine status dict from /metrics text (never raises)."""
    e = _base(name, "llamacpp")
    try:
        parsed = prom.parse_prometheus(metrics_text or "")
    except Exception:
        return e
    e["running"] = _int_total(parsed, "llamacpp:requests_processing")
    e["waiting"] = _int_total(parsed, "llamacpp:requests_deferred")
    e["prompt_tokens_total"] = _int_total(parsed, "llamacpp:prompt_tokens_total")
    e["gen_tokens_total"] = _int_total(parsed, "llamacpp:tokens_predicted_total")
    avg = prom.metric_sum(parsed, "llamacpp:predicted_tokens_seconds")
    if avg is not None:
        e["avg_tok_s"] = _round1(avg)
        if avg > 0:
            e["decode_tok_s"] = _round1(avg)
    pre = prom.metric_sum(parsed, "llamacpp:prompt_tokens_seconds")
    if pre is not None and pre > 0:
        e["prefill_tok_s"] = _round1(pre)
    e["tok_s"] = _tok_s(e["gen_tokens_total"], prev, dt)
    return e


def ollama_engine(name, ps_json):
    """Build an Ollama engine status dict from /api/ps JSON (never raises)."""
    e = _base(name, "ollama")
    models = []
    try:
        raw = (ps_json or {}).get("models") or []
    except (AttributeError, TypeError):
        raw = []
    for m in raw:
        if not isinstance(m, dict):
            continue
        size = m.get("size") or 0
        vram = m.get("size_vram") or 0
        models.append({
            "name": m.get("name"),
            "size_gb": _round1(size / 1024 ** 3),
            "vram_gb": _round1(vram / 1024 ** 3),
        })
    e["models"] = models
    if models:
        e["model"] = models[0].get("name")
        e["running"] = len(models)
    return e


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _seppia_v086(e, st):
    """Seppia >= 0.8.6 /v1/stats shape (never raises)."""
    model = st.get("model")
    if isinstance(model, str):
        e["model"] = model
    q = st.get("queue")
    q = q if isinstance(q, dict) else {}
    running = q.get("running")
    if isinstance(running, int) and not isinstance(running, bool):
        e["running"] = running
    else:
        e["running"] = 0
    waiting = q.get("waiting")
    if isinstance(waiting, int) and not isinstance(waiting, bool):
        e["waiting"] = waiting
    e["tok_s"] = 0.0
    if e["running"] > 0:
        live = st.get("live")
        v = live.get("decode_tok_s") if isinstance(live, dict) else None
        if _num(v):
            e["tok_s"] = _round1(float(v))
    lr = st.get("last_request")
    v = lr.get("decode_tok_s") if isinstance(lr, dict) else None
    if _num(v):
        e["avg_tok_s"] = _round1(float(v))
    if isinstance(lr, dict):
        ttft, pre, dec = lr.get("ttft_s"), lr.get("prefill_tok_s"), lr.get("decode_tok_s")
        if _num(ttft) and ttft > 0:
            e["ttft_ms"] = round(float(ttft) * 1000.0)
        if _num(pre) and pre > 0:
            e["prefill_tok_s"] = _round1(float(pre))
        if _num(dec) and dec > 0:
            e["decode_tok_s"] = _round1(float(dec))
    return e


def seppia_engine(name, metrics_json):
    """Build a Seppia engine status dict from /metrics JSON (never raises)."""
    e = _base(name, "seppia")
    if not isinstance(metrics_json, dict):
        return e
    if "queue" in metrics_json or "last_request" in metrics_json:
        return _seppia_v086(e, metrics_json)

    # model = engine.model
    engine = metrics_json.get("engine")
    if isinstance(engine, dict):
        model = engine.get("model")
        if isinstance(model, str):
            e["model"] = model

    # running = 0 if live.state is "idle" (or missing) else 1
    live = metrics_json.get("live")
    state = "idle"
    if isinstance(live, dict):
        state_val = live.get("state")
        if isinstance(state_val, str) and state_val.lower() == "idle":
            state = "idle"
        else:
            state = "busy"

    e["running"] = 1 if state == "busy" else 0

    # waiting = live.queued
    if isinstance(live, dict):
        queued = live.get("queued")
        if isinstance(queued, int) and not isinstance(queued, bool):
            e["waiting"] = queued

    # tok_s = live.tok_s rounded to 1 decimal when running, 0.0 when idle
    if state == "busy":
        if isinstance(live, dict):
            tok_s_val = live.get("tok_s")
            if isinstance(tok_s_val, (int, float)) and not isinstance(tok_s_val, bool):
                e["tok_s"] = _round1(float(tok_s_val))
    else:
        e["tok_s"] = 0.0

    # avg_tok_s = mean of requests[*].decode_tok_s (non-null), 1 decimal, None if none
    requests = metrics_json.get("requests")
    if isinstance(requests, list):
        decode_vals = []
        for req in requests:
            if isinstance(req, dict):
                dtok = req.get("decode_tok_s")
                if isinstance(dtok, (int, float)) and not isinstance(dtok, bool):
                    decode_vals.append(float(dtok))
        if decode_vals:
            e["avg_tok_s"] = _round1(sum(decode_vals) / len(decode_vals))

    # totals.prompt_tokens / totals.output_tokens
    totals = metrics_json.get("totals")
    if isinstance(totals, dict):
        prompt = totals.get("prompt_tokens")
        if isinstance(prompt, int) and not isinstance(prompt, bool):
            e["prompt_tokens_total"] = prompt
        output = totals.get("output_tokens")
        if isinstance(output, int) and not isinstance(output, bool):
            e["gen_tokens_total"] = output

        # prefix_hit_pct = totals.reused / totals.prompt_tokens × 100, 1 decimal
        if isinstance(prompt, int) and prompt > 0:
            reused = totals.get("reused")
            if isinstance(reused, (int, float)) and not isinstance(reused, bool):
                e["prefix_hit_pct"] = _round1(reused / prompt * 100)

    return e


def openai_engine(name, models_json):
    """Build an OpenAI-compatible engine status dict from /v1/models JSON (never raises)."""
    e = _base(name, "openai")
    if not isinstance(models_json, dict):
        return e

    # model = first data[].id (None if none)
    data = models_json.get("data")
    if isinstance(data, list) and len(data) > 0:
        first = data[0]
        if isinstance(first, dict):
            model_id = first.get("id")
            if isinstance(model_id, str):
                e["model"] = model_id

    # All other numbers stay None (from _base)
    return e


def down_engine(name, kind, error):
    """Build an 'engine down' status dict with the given error message."""
    e = _base(name, kind)
    e["up"] = False
    e["error"] = str(error)
    return e
