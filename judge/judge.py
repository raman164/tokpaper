#!/usr/bin/env python3
"""TokPaper judge. Usage: python3 -I judge/judge.py [group ...]
Groups: phase 1 parsers infra core; phase 2 kit screens-a screens-b server plugin; privacy. No network. Fixtures in judge/fixtures (real, anonymized)."""
import importlib, io, json, os, socket, subprocess, sys, tempfile, threading, time, traceback, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
sys.path.insert(0, ROOT)
CHECKS = []


def check(group, name):
    def deco(fn):
        CHECKS.append((group, name, fn))
        return fn
    return deco


def mod(name):
    return importlib.import_module("tokpaper." + name)


def fx(name):
    return open(os.path.join(FIX, name), encoding="utf-8").read()


def close(a, b, tol=0.051):
    return a is not None and b is not None and abs(a - b) <= tol


# ---------------------------------------------------------------- parsers
@check("parsers", "gpu: parse real nvidia-smi rows, names, N/A, malformed")
def _():
    G = mod("sources.gpu")
    assert G.NVSMI_QUERY == "name,index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed"
    g = G.parse_nvidia_smi(fx("nvidia_smi.csv"))
    assert [x["name"] for x in g] == ["RTX 3090", "RTX 3060"] and [x["index"] for x in g] == [0, 1], g
    a = g[0]
    assert a["mem_used_mb"] == 24044 and a["mem_total_mb"] == 24576 and close(a["temp_c"], 28.72, 0.01) and a["power_limit_w"] == 280
    assert a["fan_pct"] == 0 and a["util_pct"] == 0
    b = G.parse_nvidia_smi("NVIDIA A100-SXM4-40GB, 0, 87, 30000, 40960, 61, 250.5, 400.00, [N/A]\ngarbage line\n\n")
    assert len(b) == 1 and b[0]["name"] == "A100-SXM4-40GB" and b[0]["fan_pct"] is None and b[0]["util_pct"] == 87
    c = G.parse_nvidia_smi("NVIDIA GeForce GTX 1060 6GB, 0, [Not Supported], 100, 6144, 40, [N/A], [N/A], 33")
    assert c[0]["util_pct"] is None and c[0]["power_w"] is None and c[0]["fan_pct"] == 33


@check("parsers", "gpu: local_gpus uses a list argv (no shell) and returns [] on failure")
def _():
    G = mod("sources.gpu")
    seen = {}
    class R:
        returncode = 0
        stdout = fx("nvidia_smi.csv")
    def run(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return R()
    assert len(G.local_gpus(run=run)) == 2
    assert isinstance(seen["argv"], list) and seen["argv"][0] == "nvidia-smi" and not seen["kw"].get("shell")
    assert "--query-gpu=" + G.NVSMI_QUERY in seen["argv"] and "--format=csv,noheader,nounits" in seen["argv"]
    def boom(argv, **kw):
        raise FileNotFoundError("nvidia-smi")
    assert G.local_gpus(run=boom) == []
    class Bad:
        returncode = 9
        stdout = ""
    assert G.local_gpus(run=lambda a, **k: Bad()) == []


@check("parsers", "agent: cpu_temp from hwmon (Intel package, AMD Tdie/Tctl, none, garbage)")
def _():
    A = mod("agent")
    fs = {"/h/hwmon0/name": "nvme\n", "/h/hwmon0/temp1_input": "33850\n",
          "/h/hwmon1/name": "coretemp\n", "/h/hwmon1/temp1_label": "Package id 0\n", "/h/hwmon1/temp1_input": "45000\n",
          "/h/hwmon1/temp2_label": "Core 0\n", "/h/hwmon1/temp2_input": "38000\n"}

    def rd(fs):
        def r(p):
            if p not in fs:
                raise OSError(p)
            return fs[p]
        return r
    ls = lambda fs: (lambda root: sorted({p.split("/")[2] for p in fs}))
    assert A.cpu_temp("/h", ls(fs), rd(fs)) == 45.0
    amd = {"/h/hwmon2/name": "k10temp", "/h/hwmon2/temp1_label": "Tctl", "/h/hwmon2/temp1_input": "35875",
           "/h/hwmon2/temp3_label": "Tccd1", "/h/hwmon2/temp3_input": "42250"}
    assert A.cpu_temp("/h", ls(amd), rd(amd)) == 35.9
    none = {"/h/hwmon0/name": "nvme", "/h/hwmon0/temp1_input": "33850"}
    assert A.cpu_temp("/h", ls(none), rd(none)) is None
    bad = {"/h/hwmon0/name": "coretemp", "/h/hwmon0/temp1_input": "garbage"}
    assert A.cpu_temp("/h", ls(bad), rd(bad)) is None
    assert A.cpu_temp("/nonexistent-dir") is None


@check("parsers", "prom: labels with escapes/commas, NaN/Inf, timestamps, metric_sum")
def _():
    P = mod("sources.prom")
    t = ('# HELP x y\n# TYPE x counter\nx{a="1",b="hi, \\"q\\""} 2.5 1700000000000\nx{a="2"} 3\ny NaN\nz +Inf\n'
         'w -1.5e3\nbroken{ 7\n\n')
    p = P.parse_prometheus(t)
    assert len(p["x"]) == 2 and p["x"][0][0] == {"a": "1", "b": 'hi, "q"'} and p["x"][0][1] == 2.5, p.get("x")
    assert p["y"][0][1] != p["y"][0][1] and p["z"][0][1] == float("inf") and p["w"][0][1] == -1500.0
    assert P.metric_sum(p, "x") == 5.5 and P.metric_sum(p, "x", a="2") == 3 and P.metric_sum(p, "nope") is None
    assert P.metric_sum(p, "x", a="9") is None
    v = P.parse_prometheus(fx("vllm_metrics.txt"))
    assert P.metric_sum(v, "vllm:prefix_cache_hits_total") == 13302144


@check("parsers", "llm: vLLM engine from real metrics (model, kv, prefix %, totals)")
def _():
    L = mod("sources.llm")
    e = L.vllm_engine("main", fx("vllm_metrics.txt"))
    keys = {"name", "kind", "up", "error", "model", "running", "waiting", "kv_pct", "prefix_hit_pct", "prompt_tokens_total",
            "gen_tokens_total", "tok_s", "avg_tok_s", "models", "ttft_ms", "prefill_tok_s", "decode_tok_s", "timing_totals"}
    assert set(e) == keys, set(e) ^ keys
    assert e["kind"] == "vllm" and e["up"] is True and e["error"] is None and e["model"] == "qwen4-35b-a3b"
    assert e["running"] == 0 and e["waiting"] == 0 and e["kv_pct"] == 0.0 and e["prefix_hit_pct"] == 91.5, e
    assert e["prompt_tokens_total"] == 14539446 and e["gen_tokens_total"] == 228869 and e["tok_s"] is None and e["models"] == []
    assert isinstance(e["running"], int) and isinstance(e["gen_tokens_total"], int)


@check("parsers", "llm: TTFT + prefill/decode tok/s (vLLM window/idle carry/reset, llama.cpp, seppia last_request)")
def _():
    L = mod("sources.llm")
    def vm(ttft_s, n, pre_s, ptok, dec_s, gtok):
        return ("vllm:time_to_first_token_seconds_sum %s\nvllm:time_to_first_token_seconds_count %s\n"
                "vllm:request_prefill_time_seconds_sum %s\nvllm:request_prompt_tokens_sum %s\n"
                "vllm:request_decode_time_seconds_sum %s\nvllm:request_decode_time_seconds_count %s\n"
                "vllm:request_generation_tokens_sum %s\nvllm:generation_tokens_total %s\n") % (ttft_s, n, pre_s, ptok, dec_s, n, gtok, gtok)
    a = L.vllm_engine("j", vm(4.0, 10, 2.0, 2000, 100.0, 30000))            # first snapshot -> since-start averages
    assert a["ttft_ms"] == 400 and a["prefill_tok_s"] == 1000.0 and a["decode_tok_s"] == 300.0, a
    b = L.vllm_engine("j", vm(4.5, 11, 2.5, 6000, 110.0, 32000), a, 10.0)  # one new request -> that request only
    assert b["ttft_ms"] == 500 and b["prefill_tok_s"] == 8000.0 and b["decode_tok_s"] == 200.0, b
    c = L.vllm_engine("j", vm(4.5, 11, 2.5, 6000, 110.0, 32000), b, 10.0)  # idle -> keep last turn
    assert (c["ttft_ms"], c["prefill_tok_s"], c["decode_tok_s"]) == (500, 8000.0, 200.0), c
    d = L.vllm_engine("j", vm(0.2, 1, 0.1, 100, 1.0, 50), c, 10.0)         # restart (counters dropped) -> since-start
    assert d["ttft_ms"] == 200 and d["prefill_tok_s"] == 1000.0 and d["decode_tok_s"] == 50.0, d
    z = L.vllm_engine("j", "vllm:generation_tokens_total 5\n")
    assert z["ttft_ms"] is None and z["prefill_tok_s"] is None and z["decode_tok_s"] is None and z["timing_totals"] is None
    assert L.vllm_engine("j", vm(0, 0, 0, 0, 0, 0))["ttft_ms"] is None
    l = L.llamacpp_engine("l", "llamacpp:prompt_tokens_seconds 812.5\nllamacpp:predicted_tokens_seconds 61.25\n")
    assert l["prefill_tok_s"] == 812.5 and l["decode_tok_s"] in (61.2, 61.3), l
    assert l["ttft_ms"] is None
    st = {"model": "m", "queue": {"running": 0, "waiting": 0}, "live": {"decode_tok_s": 0.0},
          "last_request": {"ttft_s": 0.234, "prefill_tok_s": 1500.04, "decode_tok_s": 110.26}}
    s8 = L.seppia_engine("n", st)
    assert s8["ttft_ms"] == 234 and s8["prefill_tok_s"] == 1500.0 and s8["decode_tok_s"] == 110.3, s8
    s0 = L.seppia_engine("n", dict(st, last_request={"ttft_s": 0.0, "prefill_tok_s": 0.0, "decode_tok_s": 0.0}))
    assert s0["ttft_ms"] is None and s0["prefill_tok_s"] is None and s0["decode_tok_s"] is None
    E = mod("render.screens.engines")
    _m, cells, _ = E._plan(b, False)
    labs = dict(cells)
    assert labs["TTFT"] == "500 ms" and "PREFILL tok/s" in labs and "DECODE tok/s" in labs, cells
    assert dict(E._plan(dict(b, ttft_ms=1500), False)[1])["TTFT"] == "1.5 s"
    assert "TTFT" not in dict(E._plan(z, False)[1])


@check("parsers", "llm: tok_s from previous totals; reset/zero dt -> None; garbage -> Nones")
def _():
    L = mod("sources.llm")
    t = fx("vllm_metrics.txt")
    prev = dict(L.vllm_engine("m", t)); prev["gen_tokens_total"] = 228869 - 450
    assert L.vllm_engine("m", t, prev, 3.0)["tok_s"] == 150.0
    prev2 = dict(prev); prev2["gen_tokens_total"] = 999999999
    assert L.vllm_engine("m", t, prev2, 3.0)["tok_s"] is None
    assert L.vllm_engine("m", t, prev, 0)["tok_s"] is None
    g = L.vllm_engine("m", "not metrics at all")
    assert g["up"] is True and g["running"] is None and g["prefix_hit_pct"] is None and g["model"] is None
    z = L.vllm_engine("m", 'vllm:prefix_cache_queries_total{model_name="a"} 0\nvllm:prefix_cache_hits_total{model_name="a"} 0\n'
                         'vllm:gpu_cache_usage_perc{model_name="a"} 0.25\n')
    assert z["prefix_hit_pct"] is None and z["kv_pct"] == 25.0 and z["model"] == "a"


@check("parsers", "llm: seppia + openai-compatible engines")
def _():
    L = mod("sources.llm")
    s = L.seppia_engine("spare", json.loads(fx("seppia_metrics.json")))
    assert s["kind"] == "seppia" and s["up"] is True and s["model"] == "qwen4-35b-a3b-ud-iq4_xs", s
    assert s["running"] == 1 and s["waiting"] == 1 and s["tok_s"] == 131.4 and abs(s["avg_tok_s"] - 130.55) < 0.06, s
    assert s["prompt_tokens_total"] == 4480847 and s["gen_tokens_total"] == 74615 and s["prefix_hit_pct"] == 91.9, s
    assert s["kv_pct"] is None and s["models"] == []
    i = L.seppia_engine("spare", json.loads(fx("seppia_metrics_idle.json")))
    assert i["running"] == 0 and i["waiting"] == 0 and i["tok_s"] == 0.0, i
    e = L.seppia_engine("x", {})
    assert e["up"] is True and e["model"] is None and e["running"] == 0 and e["tok_s"] == 0.0 and e["avg_tok_s"] is None
    w = L.seppia_engine("x", {"engine": "bad", "live": [], "totals": {"prompt_tokens": 0, "reused": 5}, "requests": "no"})
    assert w["up"] is True and w["prefix_hit_pct"] is None and w["model"] is None
    o = L.openai_engine("any", {"object": "list", "data": [{"id": "m1"}, {"id": "m2"}]})
    assert o["kind"] == "openai" and o["model"] == "m1" and o["tok_s"] is None and o["running"] is None and o["models"] == []
    assert L.openai_engine("any", {})["model"] is None and L.openai_engine("any", {"data": "x"})["up"] is True
    C = mod("config")
    cfg = C.load_config(text='[[engines]]\nname = "a"\nkind = "seppia"\nurl = "http://h:8080"\n'
                              '[[engines]]\nname = "b"\nkind = "openai"\nurl = "http://h:9000/"\n')
    assert [e["kind"] for e in cfg["engines"]] == ["seppia", "openai"] and cfg["engines"][1]["url"] == "http://h:9000"
    H = mod("hub")
    seen = []
    def fj(url):
        seen.append(url)
        if url == "http://h:8080/metrics": return json.loads(fx("seppia_metrics.json"))
        if url == "http://h:9000/v1/models": return {"data": [{"id": "zz"}]}
        raise OSError("unexpected " + url)
    def ft(url): raise OSError("text fetch not expected for these kinds: " + url)
    hub = H.Hub(cfg, fetch_text=ft, fetch_json=fj, clock=_Clock(), local_gpus=lambda: [])
    snap = hub.snapshot()
    es = {e["name"]: e for e in snap["engines"]}
    assert es["a"]["up"] and es["a"]["model"] == "qwen4-35b-a3b-ud-iq4_xs" and es["b"]["model"] == "zz", es
    R = mod("render")
    big = judge_snap(); big["engines"] = [s, i, o, L.down_engine("gone", "seppia", "refused")]
    for (w, h) in ((2560, 1600), (1072, 1448)):
        im = R.render("engines", big, w=w, h=h, theme="dark", now=_now())
        _check_img(im, w, h, "dark", ("engines-seppia", w, h))



@check("parsers", "homeassistant: parse_areas + ha_summary kinds/units/order/totals, garbage-proof")
def _():
    HA = mod("sources.homeassistant")
    assert "area_name" in HA.AREA_TEMPLATE and "entity_id" in HA.AREA_TEMPLATE
    ar = HA.parse_areas(fx("ha_areas.txt"))
    assert ar["light.kitchen_ceiling"] == "Kitchen" and ar["sensor.outdoor_temp"] is None
    assert HA.parse_areas("garbage") == {} or all(v is None or isinstance(v, str) for v in HA.parse_areas("garbage").values())
    s = HA.ha_summary(json.loads(fx("ha_states.json")), ar)
    it = {i["entity_id"]: i for i in s["items"]}
    assert set(it) == {"light.kitchen_ceiling", "light.living_lamp", "light.bedroom", "switch.rig_plug", "sensor.rig_plug_power",
                       "sensor.rig_plug_energy", "switch.nas_plug", "sensor.nas_plug_power", "switch.heater", "sensor.office_temperature",
                       "sensor.office_humidity", "sensor.outdoor_temp", "binary_sensor.front_door", "binary_sensor.hall_motion",
                       "lock.front_door", "climate.thermostat", "sensor.broken_power"}, sorted(it)
    assert it["switch.rig_plug"]["kind"] == "plug" and it["switch.heater"]["kind"] == "switch"
    assert it["sensor.nas_plug_power"]["value"] == 110.0 and it["sensor.nas_plug_power"]["unit"] == "W"
    assert it["sensor.rig_plug_energy"]["kind"] == "energy" and it["sensor.rig_plug_energy"]["value"] == 4.82
    assert it["binary_sensor.front_door"]["state"] == "closed" and it["binary_sensor.hall_motion"]["state"] == "detected"
    assert it["climate.thermostat"]["value"] == 20.5 and it["climate.thermostat"]["state"] == "heating"
    assert it["light.bedroom"]["available"] is False and it["sensor.broken_power"]["available"] is False and it["sensor.broken_power"]["value"] is None
    assert it["sensor.outdoor_temp"]["area"] is None and it["sensor.office_temperature"]["value"] == 21.4
    assert s["areas"] == ["Bedroom", "Hallway", "Kitchen", "Living room", "Office"], s["areas"]
    order = [i["entity_id"] for i in s["items"]]
    assert order[0] == "light.bedroom" and order[-1] in ("sensor.broken_power", "sensor.outdoor_temp"), order
    off = [i for i in order if it[i]["area"] == "Office"]
    assert off[:2] == ["sensor.office_temperature", "sensor.office_humidity"], off
    T = s["totals"]
    assert T == {"lights_on": 1, "lights_total": 3, "plugs_on": 2, "plugs_total": 2, "switches_on": 0, "switches_total": 1, "power_w": 422.4,
                 "energy_kwh": 4.82, "doors_open": 0, "unlocked": 0, "motion": 1, "unavailable": 2, "count": 17}, T
    w = HA.ha_summary(json.loads(fx("ha_states.json")), ar, entities=["sensor.rig_plug_power", "light.kitchen_ceiling", "sun.sun", "nope.x"])
    assert [i["entity_id"] for i in w["items"]] == ["sensor.rig_plug_power", "light.kitchen_ceiling"], w["items"]
    for bad in (None, {}, [1, "x", None, {"entity_id": 5}], [{"entity_id": "sensor.x", "state": "12", "attributes": None}]):
        r = HA.ha_summary(bad)
        assert isinstance(r["items"], list) and r["totals"]["count"] == len(r["items"])


@check("core", "homeassistant: config (env token, ref, round trip), hub snapshot + error without leaking token")
def _():
    C = mod("config"); H = mod("hub")
    env = {"HA_TOK": "eyJsecret.token.value"}
    c = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123/"\ntoken = "env:HA_TOK"\nentities = ["light.a", "sensor.b"]\n', environ=env)
    assert c["homeassistant"] == {"url": "http://192.0.2.40:8123", "token": "eyJsecret.token.value", "token_ref": "env:HA_TOK",
                                  "verify_tls": True, "entities": ["light.a", "sensor.b"], "control": False, "protect": [], "readonly": [], "hide": [], "live_view": False}, c["homeassistant"]
    txt = C.config_to_toml(c); assert "eyJsecret" not in txt and C.load_config(text=txt, environ=env) == c
    assert C.load_config(text="")["homeassistant"] is None
    for bad, key in (('[homeassistant]\nurl = "ftp://x"\ntoken = "a"\n', "homeassistant.url"), ('[homeassistant]\nurl = "http://x"\n', "homeassistant.token"),
                     ('[homeassistant]\nurl = "http://x"\ntoken = "env:MISSING_X"\n', "homeassistant.token"),
                     ('[homeassistant]\nurl = "http://x"\ntoken = "a"\ncolour = 1\n', "homeassistant")):
        try:
            C.load_config(text=bad, environ={}); raise AssertionError("accepted " + bad)
        except C.ConfigError as ex:
            assert str(ex).startswith(key), (bad, str(ex))
    seen = []
    def ha_fetch(url, token, verify_tls):
        seen.append((url, token)); return json.loads(fx("ha_states.json")), fx("ha_areas.txt")
    hub = H.Hub(c, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")),
                clock=_Clock(), local_gpus=lambda: [], ha_fetch=ha_fetch)
    snap = hub.snapshot()
    assert seen and seen[0] == ("http://192.0.2.40:8123", "eyJsecret.token.value")
    assert [i["entity_id"] for i in snap["home"]["items"]] == ["sensor.b"] or snap["home"]["items"] == [], snap["home"]
    c2 = dict(c); c2["homeassistant"] = dict(c["homeassistant"], entities=None)
    def boom(url, token, verify_tls): raise OSError("HTTP 401 for token eyJsecret.token.value")
    hub2 = H.Hub(c2, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")),
                 clock=_Clock(), local_gpus=lambda: [], ha_fetch=boom)
    s2 = hub2.snapshot()
    assert s2["home"] is None and "homeassistant" in s2["errors"] and "eyJsecret" not in json.dumps(s2), s2["errors"]
    hub3 = H.Hub(c2, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")),
                 clock=_Clock(), local_gpus=lambda: [], ha_fetch=ha_fetch)
    assert hub3.snapshot()["home"]["totals"]["count"] == 17
    assert H.Hub(C.load_config(text=""), clock=_Clock(), local_gpus=lambda: []).snapshot()["home"] is None


@check("core", "plugs: host power_entity/switch_entity config, plug_watts W/kW/garbage, hub adds wall_w + plug, screens show it")
def _():
    C = mod("config"); H = mod("hub")
    base = '[[hosts]]\nname = "rig"\naddress = "192.0.2.9"\ngpu = "agent"\n'
    c = C.load_config(text=base + 'power_entity = "sensor.rig_plug_power"\nswitch_entity = "switch.rig_plug"\n'
                      '[homeassistant]\nurl = "http://192.0.2.40"\ntoken = "tok-secret"\n')
    assert c["hosts"][0]["power_entity"] == "sensor.rig_plug_power" and c["hosts"][0]["switch_entity"] == "switch.rig_plug"
    assert C.load_config(text=C.config_to_toml(c)) == c
    assert C.load_config(text=base)["hosts"][0]["power_entity"] is None and "power_entity" not in C.config_to_toml(C.load_config(text=base))
    for bad, key in ((base + 'power_entity = "switch.x"\n', "hosts[0].power_entity"), (base + 'switch_entity = "sensor.x"\n', "hosts[0].switch_entity"),
                     (base + 'power_entity = "sensor."\n', "hosts[0].power_entity"), (base + 'power_entity = 5\n', "hosts[0].power_entity")):
        try:
            C.load_config(text=bad); raise AssertionError("accepted " + bad)
        except C.ConfigError as ex:
            assert str(ex).startswith(key), (bad, str(ex))
    pw = H.plug_watts
    assert pw({"state": "413.1", "attributes": {"unit_of_measurement": "W"}}) == 413.1
    assert pw({"state": "0.145", "attributes": {"unit_of_measurement": "kW"}}) == 145.0
    assert pw({"state": "99.94"}) == 99.9
    for g in (None, {}, {"state": "unavailable"}, {"state": "unknown"}, {"state": "nan"}, {"state": "-3"}, {"state": "inf"}, {"state": None}, "x"):
        assert pw(g) is None, g
    states = [{"entity_id": "sensor.rig_plug_power", "state": "413.1", "attributes": {"unit_of_measurement": "W"}},
              {"entity_id": "switch.rig_plug", "state": "on", "attributes": {}}]
    stats = {"gpus": [{"index": 0, "name": "RTX 3090", "temp_c": 60, "util_pct": 90, "mem_used_mb": 20000, "mem_total_mb": 24576,
                       "power_w": 279, "power_limit_w": 350, "fan_pct": 50}], "mem": None, "load": None, "disks": [], "cpu_temp_c": 70.0}
    mk = lambda st: H.Hub(c, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: stats, clock=_Clock(),
                          local_gpus=lambda: [], ha_fetch=lambda u, t, v: (st, None))
    h = mk(states).snapshot()["hosts"][0]
    assert h["wall_w"] == 413.1 and h["plug"] == "on", h
    h = mk([dict(states[0], state="unavailable"), dict(states[1], state="unavailable")]).snapshot()["hosts"][0]
    assert h["wall_w"] is None and h["plug"] is None, h
    def boom(u, t, v): raise OSError("401 tok-secret")
    s = H.Hub(c, fetch_text=lambda u: "", fetch_json=lambda u: stats, clock=_Clock(), local_gpus=lambda: [], ha_fetch=boom).snapshot()
    assert s["hosts"][0]["wall_w"] is None and s["hosts"][0]["online"] and "tok-secret" not in json.dumps(s)
    c0 = C.load_config(text=base)
    s0 = H.Hub(c0, fetch_text=lambda u: "", fetch_json=lambda u: stats, clock=_Clock(), local_gpus=lambda: []).snapshot()
    assert "wall_w" not in s0["hosts"][0] and "plug" not in s0["hosts"][0] and "plugs" not in s0["errors"]
    G = mod("render.screens.gpus"); O = mod("render.screens.overview")
    assert any(l == "WALL" and v.startswith("413") and v.endswith(" W") for l, v in G._host_line(stats, 413.1)) and not any(l == "WALL" for l, _ in G._host_line(stats))
    snap = mk(states).snapshot()
    assert O._gpu_entries(snap)[0]["wall_w"] == 413.1 and G._entries(snap)[0]["wall_w"] == 413.1
    R = mod("render")
    for scr in ("overview", "gpus"):
        a = R.to_png(R.render(scr, snap, w=1072, h=1448, now=_now())); b = R.to_png(R.render(scr, dict(snap, hosts=[dict(snap["hosts"][0], wall_w=None)]), w=1072, h=1448, now=_now()))
        assert a != b, scr


@check("core", "homeassistant.hide: hidden entities leave the home items + totals; bad value rejected")
def _():
    C = mod("config"); H = mod("hub")
    states = json.loads(fx("ha_states.json"))
    c = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40"\ntoken = "t"\n')
    mk = lambda cfg: H.Hub(cfg, fetch_text=lambda u: "", fetch_json=lambda u: {}, clock=_Clock(), local_gpus=lambda: [],
                           ha_fetch=lambda u, t, v: (states, fx("ha_areas.txt"))).snapshot()["home"]
    full = mk(c); victim = full["items"][0]["entity_id"]
    c2 = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40"\ntoken = "t"\nhide = ["%s"]\n' % victim)
    assert c2["homeassistant"]["hide"] == [victim] and C.load_config(text=C.config_to_toml(c2)) == c2
    part = mk(c2)
    assert victim not in [i["entity_id"] for i in part["items"]] and len(part["items"]) == len(full["items"]) - 1
    assert part["totals"]["count"] == full["totals"]["count"] - 1
    try:
        C.load_config(text='[homeassistant]\nurl = "http://x"\ntoken = "t"\nhide = "x"\n'); raise AssertionError("accepted")
    except C.ConfigError as ex:
        assert str(ex).startswith("homeassistant.hide")


@check("screens-b", "home screen: sizes/themes, empty home message, error state, demo has a home")
def _():
    _screen_check("home")
    R = mod("render"); D = mod("demo")
    s = judge_snap()
    empty = dict(s); empty["home"] = {"items": [], "areas": [], "totals": {"lights_on": 0, "lights_total": 0, "plugs_on": 0, "plugs_total": 0,
              "switches_on": 0, "switches_total": 0, "power_w": None, "energy_kwh": None, "doors_open": 0, "unlocked": 0, "motion": 0, "unavailable": 0, "count": 0}}
    a = R.render("home", empty, w=2560, h=1600, theme="dark", now=_now())
    b = R.render("home", s, w=2560, h=1600, theme="dark", now=_now())
    _check_img(a, 2560, 1600, "dark", ("home", "empty"))
    assert a.tobytes() != b.tobytes()
    assert "home" in R.available_screens(s) and "home" not in R.available_screens(dict(s, home=None))
    assert "home" in R.available_screens(dict(s, home=None, errors={"homeassistant": "x"}))
    d = D.demo_snapshot(1767000000)["home"]
    assert d["totals"]["count"] >= 14 and len(d["areas"]) >= 4 and sum(1 for i in d["items"] if i["kind"] == "plug") >= 3
    assert sum(1 for i in d["items"] if i["kind"] == "power") >= 3 and any(i["kind"] == "climate" for i in d["items"])



@check("parsers", "homeassistant: toggle_target allows only available light/plug/switch")
def _():
    HA = mod("sources.homeassistant")
    home = HA.ha_summary(json.loads(fx("ha_states.json")), HA.parse_areas(fx("ha_areas.txt")))
    assert HA.toggle_target(home, "light.kitchen_ceiling") == ("light", "turn_off")
    assert HA.toggle_target(home, "switch.rig_plug") == ("switch", "turn_off")
    assert HA.toggle_target(home, "switch.heater") == ("switch", "turn_on")
    assert HA.toggle_target(home, "light.living_lamp") == ("light", "turn_on")
    for bad in ("lock.front_door", "climate.thermostat", "binary_sensor.front_door", "sensor.rig_plug_power", "light.bedroom",
                "light.not_there", "", None, "switch.rig_plug; rm -rf /"):
        try:
            HA.toggle_target(home, bad); raise AssertionError("allowed " + repr(bad))
        except ValueError:
            pass
    for h in (None, {}, {"items": None}):
        try:
            HA.toggle_target(h, "light.kitchen_ceiling"); raise AssertionError("allowed with no home")
        except ValueError:
            pass


@check("core", "homeassistant: control flag + hub.ha_service calls HA, scrubs token")
def _():
    C = mod("config"); H = mod("hub")
    env = {"HA_TOK": "eyJsecret.token.value"}
    c = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "env:HA_TOK"\ncontrol = true\n', environ=env)
    assert c["homeassistant"]["control"] is True and C.load_config(text=C.config_to_toml(c), environ=env) == c
    c0 = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "x"\n', environ={})
    assert c0["homeassistant"]["control"] is False
    calls = []
    hub = H.Hub(c, clock=_Clock(), local_gpus=lambda: [], ha_fetch=lambda *a: ([], None),
                ha_call=lambda url, token, verify, domain, service, data: calls.append((url, token, domain, service, data)) or [])
    hub.ha_service("light", "toggle", "light.kitchen_ceiling")
    assert calls == [("http://192.0.2.40:8123", "eyJsecret.token.value", "light", "toggle", {"entity_id": "light.kitchen_ceiling"})], calls
    def boom(*a): raise OSError("401 for eyJsecret.token.value")
    hub2 = H.Hub(c, clock=_Clock(), local_gpus=lambda: [], ha_fetch=lambda *a: ([], None), ha_call=boom)
    try:
        hub2.ha_service("light", "toggle", "light.x"); raise AssertionError("no error")
    except RuntimeError as ex:
        assert "eyJsecret" not in str(ex)
    try:
        H.Hub(C.load_config(text=""), clock=_Clock(), local_gpus=lambda: []).ha_service("light", "toggle", "light.x"); raise AssertionError("no error")
    except RuntimeError:
        pass


@check("screens-b", "home_hits: one exact box per drawn toggleable row; toggling repaints inside it")
def _():
    R = mod("render")
    s = judge_snap()
    tog = [i for i in s["home"]["items"] if i["kind"] in ("light", "plug", "switch") and i["available"]]
    for (w, h), th in (((2560, 1600), "dark"), ((1072, 1448), "paper"), ((1264, 1680), "paper-color")):
        hits = R.home_hits(s, w=w, h=h, theme=th, now=_now())
        ids = [x["entity_id"] for x in hits]
        assert sorted(ids) == sorted(i["entity_id"] for i in tog), (w, ids)
        assert "lock.front_door" not in ids and "light.bedroom" not in ids
        for a in hits:
            x0, y0, x1, y1 = a["box"]
            assert 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h and (y1 - y0) >= 24 and (x1 - x0) >= 120, a
            for b in hits:
                if a is not b:
                    bx0, by0, bx1, by1 = b["box"]
                    assert x1 <= bx0 or bx1 <= x0 or y1 <= by0 or by1 <= y0, ("overlap", a, b)
        base = R.render("home", s, w=w, h=h, theme=th, now=_now())
        for a in hits:
            s2 = json.loads(json.dumps(s))
            for i in s2["home"]["items"]:
                if i["entity_id"] == a["entity_id"]:
                    i["state"] = "off" if i["state"] == "on" else "on"
            img = R.render("home", s2, w=w, h=h, theme=th, now=_now())
            from PIL import ImageChops
            bb = ImageChops.difference(base.convert("L"), img.convert("L")).getbbox()
            assert bb is not None, ("toggle not visible", a)
            # the row itself must change; other changes (counts in headers/strip) may happen outside
            sub = ImageChops.difference(base.convert("L").crop(a["box"]), img.convert("L").crop(a["box"])).getbbox()
            assert sub is not None, ("row box does not contain the changed row", a)
    assert R.home_hits({}, w=800, h=600) == [] and R.home_hits(dict(s, home=None), w=800, h=600) == []
    big = judge_snap(big=True)
    hits = R.home_hits(big, w=1072, h=1448, theme="paper", now=_now())
    assert 0 < len(hits) < len([i for i in big["home"]["items"] if i["kind"] == "light"]), "hidden rows must not get boxes"


@check("server", "home control API: hits.json, toggle guards (415/403/400/429), refresh, no token leak")
def _():
    S = mod("server"); H = mod("hub"); C = mod("config"); R = mod("render")
    env = {"HA_TOK": "eyJsecret.token.value"}
    def cfg(control):
        return C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "env:HA_TOK"\ncontrol = %s\n' % ("true" if control else "false"), environ=env)
    states = json.loads(fx("ha_states.json")); calls = []; fail = []
    def ha_call(url, token, verify, domain, service, data):
        if fail: raise OSError("boom eyJsecret.token.value")
        calls.append((domain, service, data["entity_id"]))
        for st in states:
            if st["entity_id"] == data["entity_id"]:
                st["state"] = "off" if service == "turn_off" else "on"
    for control in (True, False):
        hub = H.Hub(cfg(control), clock=_Clock(), local_gpus=lambda: [], ha_fetch=lambda *a: (json.loads(json.dumps(states)), fx("ha_areas.txt")),
                    ha_call=ha_call, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")))
        st = S.State(hub=hub, refresh_s=600); st.refresh()
        srv = S.make_server("127.0.0.1", 0, st, clock=lambda: 7 * 60 + 5, now_fn=_now)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_address[1]
        def req(path, body=None, headers=None):
            r = urllib.request.Request(base + path, data=body, headers=headers or {}, method="POST" if body is not None else "GET")
            try:
                with urllib.request.urlopen(r, timeout=30) as x:
                    return x.status, x.headers, x.read()
            except urllib.error.HTTPError as e:
                return e.code, e.headers, e.read()
        J = {"Content-Type": "application/json", "X-TokPaper": "1"}
        try:
            if control:
                c, hd, b = req("/api/home/hits.json?w=600&h=800&theme=paper&shift=auto")
                snap = json.loads(req("/api/snapshot.json")[2])
                assert c == 200 and json.loads(b) == json.loads(json.dumps(R.home_hits(snap, w=600, h=800, theme="paper", now=_now(), shift=(0, 3)))), "hits.json"
                assert "Access-Control-Allow-Origin" not in hd
                c, hd, b = req("/api/home/hits.json?w=10&h=1448"); assert c == 400
                body = json.dumps({"entity_id": "light.living_lamp"}).encode()
                assert req("/api/home/toggle", body, {"Content-Type": "text/plain", "X-TokPaper": "1"})[0] == 415
                assert req("/api/home/toggle", body, {"Content-Type": "application/json"})[0] == 403
                assert req("/api/home/toggle", json.dumps({"entity_id": "lock.front_door"}).encode(), J)[0] == 400
                c, hd, b = req("/api/home/toggle", body, J)
                assert c == 200 and json.loads(b) == {"ok": True, "entity_id": "light.living_lamp"} and calls[-1] == ("light", "turn_on", "light.living_lamp"), (c, b)
                n = len(calls); assert req("/api/home/toggle", body, J)[0] == 409 and len(calls) == n, "same entity within 3 s must be 409, HA not called"
                lamp = [i for i in json.loads(req("/api/snapshot.json")[2])["home"]["items"] if i["entity_id"] == "light.living_lamp"][0]
                assert lamp["state"] == "on", "state not refreshed after toggle"
                fail.append(1)
                time.sleep(1.1)
                c, hd, b = req("/api/home/toggle", json.dumps({"entity_id": "switch.heater"}).encode(), J); assert c == 502 and b"eyJsecret" not in b, (c, b)
                time.sleep(1.1)
                fail.clear()
                codes = [req("/api/home/toggle", body, J)[0] for _ in range(8)]
                assert 429 in codes, codes
            else:
                assert req("/api/home/toggle", json.dumps({"entity_id": "light.living_lamp"}).encode(), J)[0] == 403
        finally:
            srv.shutdown(); srv.server_close()



@check("parsers", "homeassistant: with_state patches one item + totals, never mutates input")
def _():
    HA = mod("sources.homeassistant")
    home = HA.ha_summary(json.loads(fx("ha_states.json")), HA.parse_areas(fx("ha_areas.txt")))
    before = json.dumps(home, sort_keys=True)
    h2 = HA.with_state(home, "light.living_lamp", "on")
    assert json.dumps(home, sort_keys=True) == before, "input mutated"
    assert [i for i in h2["items"] if i["entity_id"] == "light.living_lamp"][0]["state"] == "on"
    assert h2["totals"]["lights_on"] == home["totals"]["lights_on"] + 1 and h2["items"][0] is not home["items"][0]
    h3 = HA.with_state(home, "switch.rig_plug", "off")
    assert h3["totals"]["plugs_on"] == home["totals"]["plugs_on"] - 1
    assert HA.with_state(home, "light.nope", "on") == home and HA.with_state(None, "light.x", "on") is None


@check("server", "home toggle: instant row update (no full-refresh wait) + 15 s override against stale HA")
def _():
    S = mod("server"); H = mod("hub"); C = mod("config")
    c = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "t"\ncontrol = true\n', environ={})
    states = json.loads(fx("ha_states.json")); slow = []
    def ha_fetch(*a):
        if slow: time.sleep(2.0)
        return json.loads(json.dumps(states)), fx("ha_areas.txt")      # HA keeps reporting the OLD state (cloud lag)
    clock = [1000.0]
    hub = H.Hub(c, clock=lambda: clock[0], local_gpus=lambda: [], ha_fetch=ha_fetch, ha_call=lambda *a: None,
                fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")))
    st = S.State(hub=hub, refresh_s=600); st.refresh(); slow.append(1)
    srv = S.make_server("127.0.0.1", 0, st, clock=lambda: clock[0], now_fn=_now)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    def lamp():
        with urllib.request.urlopen(base + "/api/snapshot.json", timeout=30) as r:
            h = json.loads(r.read())["home"]
        return [i for i in h["items"] if i["entity_id"] == "light.living_lamp"][0]["state"], h["totals"]["lights_on"]
    try:
        r = urllib.request.Request(base + "/api/home/toggle", data=json.dumps({"entity_id": "light.living_lamp"}).encode(),
                                   headers={"Content-Type": "application/json", "X-TokPaper": "1"}, method="POST")
        t0 = time.time()
        with urllib.request.urlopen(r, timeout=30) as x:
            assert x.status == 200
        dt = time.time() - t0
        assert dt < 1.0, "toggle waited for a full refresh (%.1f s)" % dt
        assert lamp() == ("on", 2), lamp()
        st.refresh()                                   # HA still says "off" (lag) -> override keeps "on"
        assert lamp() == ("on", 2), ("stale HA flipped the row back", lamp())
        clock[0] += 16; st.refresh()                   # after 15 s HA's truth wins
        assert lamp() == ("off", 1), lamp()
    finally:
        srv.shutdown(); srv.server_close()



@check("core", "guards: protect/readonly config + hub sets item guard")
def _():
    C = mod("config"); H = mod("hub")
    txt = '[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "t"\ncontrol = true\nprotect = ["switch.rig_plug", "light.kitchen_ceiling"]\nreadonly = ["light.kitchen_ceiling", "switch.heater"]\n'
    c = C.load_config(text=txt, environ={})
    assert c["homeassistant"]["protect"] == ["switch.rig_plug", "light.kitchen_ceiling"] and c["homeassistant"]["readonly"] == ["light.kitchen_ceiling", "switch.heater"]
    assert C.load_config(text=C.config_to_toml(c), environ={}) == c
    c0 = C.load_config(text='[homeassistant]\nurl = "http://x"\ntoken = "t"\n', environ={})
    assert c0["homeassistant"]["protect"] == [] and c0["homeassistant"]["readonly"] == []
    for bad, key in (('protect = "switch.a"', "homeassistant.protect"), ('readonly = [1]', "homeassistant.readonly")):
        try:
            C.load_config(text='[homeassistant]\nurl = "http://x"\ntoken = "t"\n' + bad + "\n", environ={}); raise AssertionError(bad)
        except C.ConfigError as ex:
            assert str(ex).startswith(key), str(ex)
    HA = mod("sources.homeassistant")
    assert all(i["guard"] is None for i in HA.ha_summary(json.loads(fx("ha_states.json")))["items"])
    hub = H.Hub(c, clock=_Clock(), local_gpus=lambda: [], ha_fetch=lambda *a: (json.loads(fx("ha_states.json")), fx("ha_areas.txt")),
                fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")))
    g = {i["entity_id"]: i["guard"] for i in hub.snapshot()["home"]["items"]}
    assert g["switch.rig_plug"] == "confirm" and g["light.kitchen_ceiling"] == "readonly" and g["switch.heater"] == "readonly" and g["light.living_lamp"] is None, g
    h2 = HA.with_state(hub.snapshot()["home"], "switch.rig_plug", "off")
    assert [i for i in h2["items"] if i["entity_id"] == "switch.rig_plug"][0]["guard"] == "confirm"


@check("screens-b", "guards: readonly rows get no hit box, confirm rows flagged, lock glyph drawn")
def _():
    R = mod("render")
    s = json.loads(json.dumps(judge_snap()))
    for i in s["home"]["items"]:
        i["guard"] = {"switch.rig_plug": "confirm", "light.kitchen_ceiling": "readonly"}.get(i["entity_id"])
    for (w, h), th in (((2560, 1600), "dark"), ((1072, 1448), "paper")):
        hits = {x["entity_id"]: x for x in R.home_hits(s, w=w, h=h, theme=th, now=_now())}
        assert "light.kitchen_ceiling" not in hits and hits["switch.rig_plug"]["confirm"] is True
        assert hits["light.living_lamp"]["confirm"] is False and hits["light.living_lamp"]["action"] == "turn_on"
        assert hits["switch.rig_plug"]["action"] == "turn_off" and hits["switch.rig_plug"]["name"] == "Rig plug"
        plain = json.loads(json.dumps(s))
        for i in plain["home"]["items"]:
            i["guard"] = None
        box = R.home_hits(plain, w=w, h=h, theme=th, now=_now())
        box = [x for x in box if x["entity_id"] == "switch.rig_plug"][0]["box"]
        from PIL import ImageChops
        a = R.render("home", s, w=w, h=h, theme=th, now=_now()).convert("L").crop(box)
        b = R.render("home", plain, w=w, h=h, theme=th, now=_now()).convert("L").crop(box)
        assert ImageChops.difference(a, b).getbbox() is not None, "no lock glyph on guarded row"


@check("server", "guards: readonly 403, confirm-required 428 (HA untouched), confirm:true switches")
def _():
    S = mod("server"); H = mod("hub"); C = mod("config")
    c = C.load_config(text='[homeassistant]\nurl = "http://192.0.2.40:8123"\ntoken = "t"\ncontrol = true\nprotect = ["switch.rig_plug"]\nreadonly = ["light.kitchen_ceiling"]\n', environ={})
    calls = []
    hub = H.Hub(c, clock=_Clock(), local_gpus=lambda: [], ha_fetch=lambda *a: (json.loads(fx("ha_states.json")), fx("ha_areas.txt")),
                ha_call=lambda url, tok, v, d, s, data: calls.append((d, s, data["entity_id"])),
                fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: (_ for _ in ()).throw(OSError("x")))
    st = S.State(hub=hub, refresh_s=600); st.refresh()
    srv = S.make_server("127.0.0.1", 0, st, clock=time.time, now_fn=_now)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    def post(body):
        r = urllib.request.Request(base + "/api/home/toggle", data=json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json", "X-TokPaper": "1"}, method="POST")
        try:
            with urllib.request.urlopen(r, timeout=30) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
    try:
        c1, b1 = post({"entity_id": "light.kitchen_ceiling"}); assert c1 == 403 and b1.get("readonly") is True, (c1, b1)
        c2, b2 = post({"entity_id": "switch.rig_plug"}); assert c2 == 428 and b2.get("confirm_required") is True and b2.get("name") == "Rig plug", (c2, b2)
        assert calls == [], calls
        c3, b3 = post({"entity_id": "switch.rig_plug", "confirm": True}); assert c3 == 200 and calls == [("switch", "turn_off", "switch.rig_plug")], (c3, calls)
        c4, b4 = post({"entity_id": "light.living_lamp"}); assert c4 == 200
    finally:
        srv.shutdown(); srv.server_close()



@check("screens-b", "home strip: SWITCHES tile appears only when there are switches")
def _():
    R = mod("render"); HA = mod("sources.homeassistant")
    st = [{"entity_id": "light.a", "state": "on", "attributes": {"friendly_name": "Lamp"}},
          {"entity_id": "switch.office_pc", "state": "on", "attributes": {"friendly_name": "Office PC"}}]
    with_sw = HA.ha_summary(st, {"light.a": "Room", "switch.office_pc": "Room"})
    assert with_sw["totals"]["switches_total"] == 1 and with_sw["totals"]["switches_on"] == 1
    s = judge_snap(); s1 = dict(s, home=with_sw)
    s2 = json.loads(json.dumps(s1)); s2["home"]["totals"]["switches_total"] = 0; s2["home"]["totals"]["switches_on"] = 0
    a = R.render("home", s1, w=2560, h=1600, theme="dark", now=_now()).convert("L")
    b = R.render("home", s2, w=2560, h=1600, theme="dark", now=_now()).convert("L")
    from PIL import ImageChops
    bb = ImageChops.difference(a, b).getbbox()
    assert bb is not None and bb[1] < 1600 * 0.35, ("no SWITCHES tile in the top strip", bb)


@check("parsers", "llm: llama.cpp, ollama, down engine")
def _():
    L = mod("sources.llm")
    e = L.llamacpp_engine("coder", fx("llamacpp_metrics.txt"))
    assert e["kind"] == "llamacpp" and e["running"] == 1 and e["waiting"] == 2 and e["gen_tokens_total"] == 91877
    assert e["prompt_tokens_total"] == 482113 and e["avg_tok_s"] == 150.0 and e["model"] is None and e["kv_pct"] is None
    prev = dict(e); prev["gen_tokens_total"] = 91877 - 300
    assert L.llamacpp_engine("coder", fx("llamacpp_metrics.txt"), prev, 2.0)["tok_s"] == 150.0
    o = L.ollama_engine("mac", json.loads(fx("ollama_ps.json")))
    assert o["kind"] == "ollama" and o["model"] == "qwen3:30b-a3b" and o["running"] == 2
    assert o["models"][0] == {"name": "qwen3:30b-a3b", "size_gb": 20.0, "vram_gb": 20.0} and o["models"][1]["vram_gb"] == 0.0
    assert L.ollama_engine("x", {})["models"] == [] and L.ollama_engine("x", {})["model"] is None
    d = L.down_engine("gone", "vllm", "connection refused")
    assert d["up"] is False and d["error"] == "connection refused" and d["tok_s"] is None and d["models"] == [] and d["kind"] == "vllm"


@check("parsers", "weather: url, describe, parse real Open-Meteo")
def _():
    W = mod("sources.weather")
    u = W.weather_url(51.5, -0.13)
    for part in ("latitude=51.5", "longitude=-0.13", "current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day",
                 "hourly=temperature_2m,precipitation_probability,weather_code,is_day",
                 "daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
                 "timezone=auto", "forecast_days=7"):
        assert part in u, part
    assert "fahrenheit" not in u and "temperature_unit=fahrenheit" in W.weather_url(1, 2, "imperial") and "wind_speed_unit=mph" in W.weather_url(1, 2, "imperial")
    assert W.describe(0) == "Clear" and all(isinstance(W.describe(c), str) and W.describe(c) for c in range(100)) and W.describe(1234) == "Unknown"
    d = json.loads(fx("open_meteo.json"))
    w = W.parse_open_meteo(d)
    c = d["current"]
    assert w["temp"] == c["temperature_2m"] and w["feels"] == c["apparent_temperature"] and w["code"] == c["weather_code"]
    assert w["is_day"] is bool(c["is_day"]) and w["desc"] == W.describe(c["weather_code"])
    assert len(w["hourly"]) == 24 and w["hourly"][0]["time"] == c["time"][11:13] + ":00", w["hourly"][:1]
    assert len(w["daily"]) == 7 and w["daily"][0]["date"] == d["daily"]["time"][0] and len(w["daily"][0]["sunrise"]) == 5
    e = W.parse_open_meteo({})
    assert e["temp"] is None and e["hourly"] == [] and e["daily"] == []
    i0 = d["hourly"]["time"].index(c["time"][:13] + ":00")
    assert [h["is_day"] for h in w["hourly"]] == [bool(x) for x in d["hourly"]["is_day"][i0:i0 + 24]], w["hourly"][:3]
    d2 = json.loads(fx("open_meteo.json")); del d2["hourly"]["is_day"]
    assert all(h["is_day"] is None for h in W.parse_open_meteo(d2)["hourly"])


# ---------------------------------------------------------------- infra
@check("infra", "proxmox: parse real cluster resources")
def _():
    X = mod("sources.proxmox")
    items = json.loads(fx("proxmox_cluster_resources.json"))["data"]
    p = X.parse_cluster_resources(items)
    assert set(p) == {"nodes", "guests", "storage", "counts"}
    assert [n["name"] for n in p["nodes"]] == ["pve1"] and p["nodes"][0]["status"] == "online"
    gs = p["guests"]
    assert len(gs) == 16 and p["counts"] == {"running": 8, "stopped": 8, "total": 16}, p["counts"]
    run = [g for g in gs if g["status"] == "running"]
    assert gs[:len(run)] == run and [g["vmid"] for g in run] == sorted(g["vmid"] for g in run)
    assert {g["type"] for g in gs} == {"vm", "ct"} and next(g for g in gs if g["vmid"] == 111)["type"] == "ct"
    assert [s["pct"] for s in p["storage"]] == sorted((s["pct"] for s in p["storage"]), reverse=True) and len(p["storage"]) == 3
    s0 = p["storage"][0]
    assert set(s0) == {"name", "node", "used_gb", "total_gb", "pct"} and 0 <= s0["pct"] <= 100
    tpl = items + [{"type": "qemu", "vmid": 9000, "name": "tmpl", "template": 1, "status": "stopped", "node": "pve1"}]
    assert X.parse_cluster_resources(tpl)["counts"]["total"] == 16
    assert X.parse_cluster_resources([])["counts"] == {"running": 0, "stopped": 0, "total": 0}


@check("infra", "proxmox: client headers, get via injected fetch, snapshot, repr hides secret")
def _():
    X = mod("sources.proxmox")
    calls = []
    def fetch(url, headers):
        calls.append((url, headers))
        return json.loads(fx("proxmox_cluster_resources.json"))
    c = X.ProxmoxClient("https://pve.example:8006", "monitor@pve!tokpaper", "s3cr3t-uuid", verify_tls=False, fetch=fetch)
    assert c.headers() == {"Authorization": "PVEAPIToken=monitor@pve!tokpaper=s3cr3t-uuid"}
    assert len(c.get("/cluster/resources")) == 21 and calls[0][0] == "https://pve.example:8006/api2/json/cluster/resources"
    assert calls[0][1]["Authorization"].startswith("PVEAPIToken=")
    assert c.snapshot()["counts"]["total"] == 16
    assert "s3cr3t" not in repr(c)


@check("infra", "services: tcp up/down/latency, http status rules, run_checks shape")
def _():
    S = mod("sources.services")
    t = iter([10.0, 10.0123])
    class Sock:
        closed = False
        def close(self): Sock.closed = True
    r = S.check_tcp("h", 22, connect=lambda addr, timeout=None: Sock(), clock=lambda: next(t))
    assert r["up"] is True and close(r["latency_ms"], 12.3, 0.11) and r["error"] is None and Sock.closed
    def refuse(addr, timeout=None): raise ConnectionRefusedError("refused")
    d = S.check_tcp("h", 1, connect=refuse)
    assert d["up"] is False and d["latency_ms"] is None and "refused" in d["error"]
    class Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return b""
        def close(self): pass
    assert S.check_http("http://x", opener=lambda u, timeout=None: Resp())["up"] is True
    def http_err(code):
        def op(u, timeout=None): raise urllib.error.HTTPError(u, code, "x", {}, io.BytesIO(b""))
        return op
    assert S.check_http("http://x", opener=http_err(401))["up"] is True
    assert S.check_http("http://x", opener=http_err(503))["up"] is False
    def boom(u, timeout=None): raise OSError("dns fail")
    b = S.check_http("http://x", opener=boom)
    assert b["up"] is False and "dns" in b["error"]
    svcs = [{"name": "ssh", "group": "infra", "check": "tcp", "host": "h", "port": 22, "url": None, "timeout_s": 3.0},
            {"name": "web", "group": "home", "check": "http", "host": None, "port": None, "url": "http://w", "timeout_s": 3.0}]
    out = S.run_checks(svcs, tcp=lambda h, p, timeout=3.0: {"up": True, "latency_ms": 1.0, "error": None},
                       http=lambda u, timeout=3.0: {"up": False, "latency_ms": None, "error": "x"})
    assert [o["name"] for o in out] == ["ssh", "web"] and out[0]["target"] == "h:22" and out[1]["target"] == "http://w"
    assert set(out[0]) == {"name", "group", "check", "target", "up", "latency_ms", "error"} and out[1]["up"] is False


@check("infra", "agent: meminfo/loadavg/uptime/disk parsers, collect never raises")
def _():
    A = mod("agent")
    m = A.parse_meminfo("MemTotal:       32768000 kB\nMemFree:  1000 kB\nMemAvailable:   16384000 kB\n")
    assert m == {"mem_total_gb": 31.2, "mem_used_gb": 15.6, "mem_pct": 50.0}, m
    assert A.parse_loadavg("0.52 0.58 0.59 1/1234 5678\n") == {"load1": 0.52, "load5": 0.58, "load15": 0.59}
    assert A.parse_uptime("12345.67 99999.00\n") == 12345
    class V:
        f_frsize = 4096; f_blocks = 262144 * 100; f_bavail = 262144 * 25; f_bfree = 262144 * 25
    def sv(p):
        if p == "/bad": raise OSError("nope")
        return V()
    du = A.disk_usage(["/", "/bad"], statvfs=sv)
    assert du == [{"mount": "/", "used_gb": 75.0, "total_gb": 100.0, "pct": 75.0}], du
    def read(p): raise OSError("no proc")
    c = A.collect(mounts=("/",), read=read, statvfs=sv, gpus=lambda: [])
    assert set(c) == {"mem", "load", "uptime_s", "disks", "cpu_temp_c", "gpus"} and c["mem"] is None and c["disks"][0]["pct"] == 75.0


@check("infra", "agent: HTTP server /stats JSON + no-store, 404 elsewhere")
def _():
    A = mod("agent")
    srv = A.make_server("127.0.0.1", 0, lambda: {"hello": 1})
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    try:
        with urllib.request.urlopen(base + "/stats", timeout=10) as r:
            assert r.status == 200 and json.loads(r.read()) == {"hello": 1} and r.headers.get("Cache-Control") == "no-store"
        try:
            urllib.request.urlopen(base + "/", timeout=10); raise AssertionError("expected 404")
        except urllib.error.HTTPError as e:
            assert e.code == 404
    finally:
        srv.shutdown()


# ---------------------------------------------------------------- core
GOOD = """
[server]
port = 8095
[weather]
name = "Springfield"
lat = 39.8
lon = -89.6
[[hosts]]
name = "gpu-box"
address = "192.0.2.10"
gpu = "agent"
[[hosts]]
name = "nas"
address = "192.0.2.11"
[[engines]]
name = "main"
kind = "vllm"
url = "http://192.0.2.10:8000/"
[[engines]]
name = "laptop"
kind = "ollama"
url = "http://192.0.2.12:11434"
[proxmox]
url = "https://192.0.2.20:8006"
token_id = "monitor@pve!tokpaper"
token_secret = "env:PVE_SECRET"
[[services]]
name = "ssh"
check = "tcp"
host = "192.0.2.11"
port = 22
[[services]]
name = "photos"
group = "home"
check = "http"
url = "http://192.0.2.11:2283"
"""


@check("core", "config: full example, defaults, env secret, empty file")
def _():
    C = mod("config")
    c = C.load_config(text=GOOD, environ={"PVE_SECRET": "abc"})
    assert set(c) == {"server", "weather", "hosts", "engines", "proxmox", "services", "homeassistant"}
    assert c["server"] == {"name": __import__("socket").gethostname().strip()[:40] or "tokpaper", "host": "0.0.0.0", "port": 8095, "refresh_s": 10, "screens": None, "setup_pin": None}, c["server"]
    assert c["weather"] == {"name": "Springfield", "lat": 39.8, "lon": -89.6, "units": "metric"}
    assert c["hosts"][1] == {"name": "nas", "address": "192.0.2.11", "gpu": "none", "agent_port": 9077,
                             "power_entity": None, "switch_entity": None}
    assert c["engines"][0]["url"] == "http://192.0.2.10:8000" and c["engines"][1]["kind"] == "ollama"
    assert c["proxmox"] == {"url": "https://192.0.2.20:8006", "token_id": "monitor@pve!tokpaper", "token_secret": "abc",
                            "verify_tls": True, "node": None, "token_secret_ref": "env:PVE_SECRET"}
    s = c["services"]
    assert s[0] == {"name": "ssh", "group": "other", "check": "tcp", "host": "192.0.2.11", "port": 22, "url": None, "timeout_s": 3.0}
    assert s[1]["url"] == "http://192.0.2.11:2283" and s[1]["host"] is None and s[1]["group"] == "home"
    e = C.load_config(text="")
    assert e == {"server": {"name": __import__("socket").gethostname().strip()[:40] or "tokpaper", "host": "0.0.0.0", "port": 8090, "refresh_s": 10, "screens": None, "setup_pin": None}, "weather": None, "hosts": [], "engines": [],
                 "proxmox": None, "services": [], "homeassistant": None}
    p = os.path.join(tempfile.mkdtemp(), "c.toml"); open(p, "w").write(GOOD)
    assert C.load_config(p, environ={"PVE_SECRET": "x"})["proxmox"]["token_secret"] == "x"


@check("core", "config: errors name the key path")
def _():
    C = mod("config")
    def err(text, env=None):
        try:
            C.load_config(text=text, environ=env or {})
        except C.ConfigError as e:
            assert isinstance(e, ValueError)
            return str(e)
        raise AssertionError("no ConfigError for:\n" + text)
    assert err(GOOD).startswith("proxmox.token_secret:") and "PVE_SECRET" in err(GOOD)
    assert err('[[engines]]\nname="a"\nkind="tgi"\nurl="http://x"').startswith("engines[0].kind:")
    assert err('[[hosts]]\naddress="x"').startswith("hosts[0].name:")
    assert err('[[hosts]]\nname="a"\naddress="x"\n[[hosts]]\nname="a"\naddress="y"').startswith("hosts[1].name:")
    assert err('[[services]]\nname="s"\ncheck="tcp"\nhost="h"\nport=70000').startswith("services[0].port:")
    assert err('[[services]]\nname="s"\ncheck="http"').startswith("services[0].url:")
    assert err('[proxmox]\nurl="http://x:8006"\ntoken_id="a"\ntoken_secret="b"').startswith("proxmox.url:")
    assert err('[weather]\nlat=200\nlon=0\nname="x"').startswith("weather.lat:")
    assert err('[[engines]]\nname="a"\nkind="vllm"\nurl="ftp://x"').startswith("engines[0].url:")
    assert "colour" in err('[server]\ncolour="red"')
    assert err("this is = = not toml").startswith("toml:")


@check("core", "config: tokpaper.example.toml loads")
def _():
    C = mod("config")
    p = os.path.join(ROOT, "tokpaper.example.toml")
    c = C.load_config(p, environ={k: "x" for k in ("PVE_SECRET", "TOKPAPER_PVE_SECRET", "PVE_TOKEN_SECRET")})
    assert c["hosts"] and c["engines"], "example should show hosts and engines"


class _Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def _hub(fail=(), clock=None):
    C = mod("config"); H = mod("hub")
    cfg = C.load_config(text=GOOD, environ={"PVE_SECRET": "abc"})
    calls = []
    state = {"gen": 228869}
    def fetch_text(url):
        calls.append(url)
        if any(f in url for f in fail): raise OSError("down: " + url)
        if url.endswith("/metrics"):
            return fx("vllm_metrics.txt").replace("vllm:generation_tokens_total{model_name=\"qwen4-35b-a3b\",engine=\"0\"} 228869",
                                                  "vllm:generation_tokens_total{model_name=\"qwen4-35b-a3b\",engine=\"0\"} %d" % state["gen"])
        raise OSError("unexpected " + url)
    def fetch_json(url):
        calls.append(url)
        if any(f in url for f in fail): raise OSError("down: " + url)
        if url.endswith("/api/ps"): return json.loads(fx("ollama_ps.json"))
        if url.endswith("/stats"): return {"mem": None, "load": None, "uptime_s": 5, "disks": [], "gpus": [{"name": "RTX 3090"}]}
        if "open-meteo" in url: return json.loads(fx("open_meteo.json"))
        raise OSError("unexpected " + url)
    def pfetch(url, headers):
        calls.append(url)
        if "proxmox" in fail: raise OSError("pve down")
        return json.loads(fx("proxmox_cluster_resources.json"))
    tcp = lambda h, p, timeout=3.0: {"up": True, "latency_ms": 2.0, "error": None}
    http = lambda u, timeout=3.0: {"up": True, "latency_ms": 5.0, "error": None}
    hub = H.Hub(cfg, fetch_text=fetch_text, fetch_json=fetch_json, clock=clock or _Clock(), local_gpus=lambda: [],
                tcp=tcp, http=http, proxmox_fetch=pfetch)
    return hub, calls, state


@check("core", "hub: full snapshot shape, agent host, engines, proxmox, services, weather")
def _():
    hub, calls, _s = _hub()
    s = hub.snapshot()
    assert set(s) == {"ts", "hosts", "engines", "proxmox", "services", "weather", "errors", "home", "security", "frontdoor"} and s["ts"] == 1000 and s["errors"] == {}
    h = {x["name"]: x for x in s["hosts"]}
    assert h["gpu-box"]["online"] is True and h["gpu-box"]["gpus"] == [{"name": "RTX 3090"}] and h["gpu-box"]["stats"]["uptime_s"] == 5
    assert h["nas"] == {"name": "nas", "online": True, "gpus": [], "stats": None}
    assert "http://192.0.2.10:9077/stats" in calls and "http://192.0.2.10:8000/metrics" in calls and "http://192.0.2.12:11434/api/ps" in calls
    e = {x["name"]: x for x in s["engines"]}
    assert e["main"]["kind"] == "vllm" and e["main"]["prefix_hit_pct"] == 91.5 and e["laptop"]["model"] == "qwen3:30b-a3b"
    assert s["proxmox"]["counts"]["total"] == 16 and [x["name"] for x in s["services"]] == ["ssh", "photos"]
    assert s["weather"]["desc"] and len(s["weather"]["daily"]) == 7


@check("core", "hub: tok_s across snapshots, weather cache, failures -> errors, never raises")
def _():
    clk = _Clock()
    hub, calls, st = _hub(clock=clk)
    hub.snapshot()
    st["gen"] += 600; clk.t += 4
    s2 = hub.snapshot()
    assert next(x for x in s2["engines"] if x["name"] == "main")["tok_s"] == 150.0
    assert sum(1 for c in calls if "open-meteo" in c) == 1, "weather must be cached for 900 s"
    hub2, _c, _s = _hub(fail=("8000", "9077", "proxmox", "open-meteo"))
    s = hub2.snapshot()
    assert set(s["errors"]) == {"engine:main", "host:gpu-box", "proxmox", "weather"}, s["errors"]
    m = next(x for x in s["engines"] if x["name"] == "main")
    assert m["up"] is False and m["error"] and s["proxmox"] is None and s["weather"] is None
    assert next(x for x in s["hosts"] if x["name"] == "gpu-box")["online"] is False
    C = mod("config"); H = mod("hub")
    def bad(*a, **k): raise RuntimeError("everything is broken")
    cfg = C.load_config(text=GOOD, environ={"PVE_SECRET": "abc"})
    z = H.Hub(cfg, fetch_text=bad, fetch_json=bad, clock=lambda: 5.0, local_gpus=bad, tcp=bad, http=bad, proxmox_fetch=bad).snapshot()
    assert isinstance(z, dict) and z["ts"] == 5 and z["errors"]


@check("core", "detect: finds vllm/llama.cpp/ollama/proxmox/agent on listed hosts only; to_toml round-trips")
def _():
    D = mod("detect"); C = mod("config")
    open_ports = {("192.0.2.10", 8000), ("192.0.2.10", 8080), ("192.0.2.10", 9077), ("192.0.2.12", 11434), ("192.0.2.20", 8006)}
    probed = []
    def probe(h, p):
        probed.append(h); return (h, p) in open_ports
    def ft(url):
        if url == "http://192.0.2.10:8000/metrics": return fx("vllm_metrics.txt")
        if url == "http://192.0.2.10:8080/metrics": return fx("llamacpp_metrics.txt")
        raise OSError("no")
    def fj(url):
        if url == "http://192.0.2.12:11434/api/ps": return json.loads(fx("ollama_ps.json"))
        raise OSError("no")
    hosts = ["192.0.2.10", "192.0.2.12", "192.0.2.20"]
    f = D.detect(hosts, probe=probe, fetch_text=ft, fetch_json=fj)
    assert set(probed) == set(hosts), "must probe only the listed hosts"
    kinds = sorted((e["kind"], e["url"]) for e in f["engines"])
    assert kinds == [("llamacpp", "http://192.0.2.10:8080"), ("ollama", "http://192.0.2.12:11434"), ("vllm", "http://192.0.2.10:8000")], kinds
    assert f["proxmox"] == ["https://192.0.2.20:8006"] and f["agents"] == ["192.0.2.10"]
    c = C.load_config(text=D.to_toml(f, hosts))
    assert len(c["engines"]) == 3 and {h["address"] for h in c["hosts"]} == set(hosts)
    assert next(h for h in c["hosts"] if h["address"] == "192.0.2.10")["gpu"] == "agent" and c["proxmox"] is None


@check("core", "cli: check-config exit codes + summary")
def _():
    d = tempfile.mkdtemp()
    good = os.path.join(d, "g.toml"); open(good, "w").write(GOOD.replace('"env:PVE_SECRET"', '"plain"'))
    bad = os.path.join(d, "b.toml"); open(bad, "w").write('[[engines]]\nname="a"\nkind="tgi"\nurl="http://x"\n')
    env = dict(os.environ, PYTHONPATH=ROOT)
    r = subprocess.run([sys.executable, "-m", "tokpaper", "check-config", good], capture_output=True, text=True, env=env, cwd=d, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("OK:") and "2 hosts" in r.stdout and "2 engines" in r.stdout, (r.stdout, r.stderr)
    r = subprocess.run([sys.executable, "-m", "tokpaper", "check-config", bad], capture_output=True, text=True, env=env, cwd=d, timeout=60)
    assert r.returncode == 2 and "ConfigError: engines[0].kind:" in r.stderr, (r.returncode, r.stderr)


@check("core", "repo: README + AGPL LICENSE + every module has a docstring")
def _():
    assert os.path.isfile(os.path.join(ROOT, "README.md")) and "GNU AFFERO GENERAL PUBLIC LICENSE" in open(os.path.join(ROOT, "LICENSE")).read() and not os.path.exists(os.path.join(ROOT, "LICENSE.TODO"))
    rd = open(os.path.join(ROOT, "README.md")).read()
    assert "TokPaper" in rd and "tokpaper.example.toml" in rd and "check-config" in rd
    import ast
    for dp, _d, fs in os.walk(os.path.join(ROOT, "tokpaper")):
        for f in fs:
            if f.endswith(".py"):
                src = open(os.path.join(dp, f)).read()
                assert ast.get_docstring(ast.parse(src)), "missing module docstring: " + f


# ================================================================ PHASE 2
SIZES = [(1072, 1448), (1264, 1680), (2560, 1600), (1080, 2400)]
NOW = None


def _now():
    import datetime
    return datetime.datetime(2026, 12, 26, 19, 42, 0)


def judge_snap(big=False):
    G = mod("sources.gpu"); L = mod("sources.llm"); X = mod("sources.proxmox"); W = mod("sources.weather")
    gpus = G.parse_nvidia_smi(fx("nvidia_smi.csv"))
    v = L.vllm_engine("main", fx("vllm_metrics.txt")); v["tok_s"] = 87.4; v["running"] = 2; v["kv_pct"] = 12.5
    items = json.loads(fx("proxmox_cluster_resources.json"))["data"]
    if big:
        extra = []
        for i in range(20):
            g = dict(next(x for x in items if x.get("type") == "qemu")); g["vmid"] = 200 + i; g["name"] = "worker-node-%02d" % i
            g["status"] = "running" if i % 3 else "stopped"; extra.append(g)
        items = items + extra
    nsvc = 45 if big else 12
    return {"ts": 1767000000 if False else int(_now().timestamp()) - 8,
            "hosts": [{"name": "gpu-box", "online": True, "gpus": gpus[:1],
                       "stats": {"mem": {"mem_total_gb": 94.2, "mem_used_gb": 40.1, "mem_pct": 42.6},
                                 "load": {"load1": 1.2, "load5": 1.0, "load15": 0.9}, "uptime_s": 86400,
                                 "disks": [{"mount": "/", "used_gb": 300.0, "total_gb": 931.5, "pct": 32.2}], "gpus": gpus[:1]}},
                      {"name": "backup-box", "online": True, "gpus": gpus[1:], "stats": None},
                      {"name": "nas", "online": False, "gpus": [], "stats": None}],
            "engines": [v, L.llamacpp_engine("coder", fx("llamacpp_metrics.txt")), L.ollama_engine("laptop", json.loads(fx("ollama_ps.json"))),
                        L.down_engine("spare", "vllm", "connection refused")],
            "proxmox": X.parse_cluster_resources(items),
            "services": [{"name": "service-number-%d" % i, "group": ["infra", "media", "home"][i % 3], "check": "tcp",
                          "target": "192.0.2.%d:22" % i, "up": i % 7 != 3, "latency_ms": 1.5 + i,
                          "error": None if i % 7 != 3 else "timed out"} for i in range(nsvc)],
            "weather": W.parse_open_meteo(json.loads(fx("open_meteo.json"))), "errors": {"host:nas": "timed out"},
            "home": _judge_home(big), "security": mod("demo").demo_snapshot()["security"], "frontdoor": mod("demo").demo_snapshot()["frontdoor"]}


def _judge_home(big=False):
    try:
        HA = mod("sources.homeassistant")
    except Exception:
        return None
    states = json.loads(fx("ha_states.json"))
    areas = fx("ha_areas.txt")
    if big:
        for i in range(70):
            states.append({"entity_id": "light.extra_%02d" % i, "state": "on" if i % 2 else "off",
                           "attributes": {"friendly_name": "Extra light number %02d with a long name" % i}})
            areas += "light.extra_%02d\tRoom %d\n" % (i, i % 9)
    return HA.ha_summary(states, HA.parse_areas(areas))


def down_snap():
    s = judge_snap()
    L = mod("sources.llm")
    s["hosts"] = [{"name": h["name"], "online": False, "gpus": [], "stats": None} for h in s["hosts"]]
    s["engines"] = [L.down_engine(e["name"], e["kind"], "connection refused") for e in s["engines"]]
    s["proxmox"] = None; s["weather"] = None
    s["services"] = [dict(x, up=False, latency_ms=None, error="refused") for x in s["services"]]
    s["home"] = None
    s["errors"] = {"proxmox": "timeout", "weather": "dns", "host:gpu-box": "x", "homeassistant": "401 unauthorized"}
    return s


def _stats(img):
    from PIL import ImageStat
    st = ImageStat.Stat(img.convert("L"))
    return st.mean[0], st.stddev[0]


def _colourful(img, thr=80):
    if img.mode != "RGB":
        return 0
    small = img.resize((img.width // 4, img.height // 4))
    return sum(1 for r, g, b in small.getdata() if max(r, g, b) - min(r, g, b) > thr)


def _check_img(img, w, h, theme, label):
    assert img.size == (w, h), (label, img.size)
    assert img.mode == ("L" if theme == "paper" else "RGB"), (label, img.mode)
    mean, sd = _stats(img)
    assert sd > 8, (label, "image looks blank", sd)
    if theme == "dark":
        assert mean < 90, (label, "dark theme too bright", mean)
    else:
        assert mean > 165, (label, "paper theme too dark", mean)


@check("kit", "theme: THEMES, get_theme colours/mode, bundled fonts only")
def _():
    T = mod("render.theme")
    assert tuple(T.THEMES) == ("dark", "paper", "paper-color")
    for n in T.THEMES:
        t = T.get_theme(n)
        for a in ("bg", "card", "fg", "dim", "line", "accent", "ok", "warn", "bad", "mode"):
            assert hasattr(t, a), (n, a)
        assert t.mode == ("L" if n == "paper" else "RGB")
    try:
        T.get_theme("neon"); raise AssertionError("expected ValueError")
    except ValueError:
        pass
    f = T.font("bold", 40)
    assert os.path.realpath(os.path.dirname(f.path)) == os.path.realpath(os.path.join(ROOT, "tokpaper", "fonts")), f.path
    for w in ("light", "regular", "semibold", "bold"):
        T.font(w, 12)
    for dp, _d, fs in os.walk(os.path.join(ROOT, "tokpaper", "render")):
        for fn in fs:
            if fn.endswith(".py"):
                assert "/usr/share" not in open(os.path.join(dp, fn)).read(), "system font path in " + fn


@check("kit", "render API: SCREENS, available_screens, errors, to_png")
def _():
    R = mod("render")
    assert tuple(R.SCREENS) == ("overview", "clock", "gpus", "engines", "proxmox", "services", "home", "security", "frontdoor", "weather")
    assert R.available_screens(judge_snap()) == list(R.SCREENS)
    assert R.available_screens({}) == ["overview", "clock"]
    assert R.available_screens({"hosts": [], "engines": [], "proxmox": None, "services": [], "weather": None,
                                "errors": {"weather": "x"}}) == ["overview", "clock", "weather"]
    for bad, exc in ((("nope", {}), {"w": 400, "h": 400}), KeyError), ((("overview", {}), {"w": 400, "h": 400, "theme": "neon"}), ValueError):
        try:
            R.render(*bad[0], **bad[1]); raise AssertionError("expected " + exc.__name__)
        except exc:
            pass
    png = R.to_png(R.render("overview", judge_snap(), w=400, h=300, now=_now()))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


@check("kit", "overview: all device sizes x themes, battery + shift change pixels, deterministic")
def _():
    R = mod("render")
    s = judge_snap()
    for i, (w, h) in enumerate(SIZES):
        for th in ("dark", "paper", "paper-color"):
            _check_img(R.render("overview", s, w=w, h=h, theme=th, now=_now()), w, h, th, ("overview", w, h, th))
    a = R.to_png(R.render("overview", s, w=1072, h=1448, theme="paper", now=_now()))
    assert a == R.to_png(R.render("overview", s, w=1072, h=1448, theme="paper", now=_now())), "not deterministic"
    assert a != R.to_png(R.render("overview", s, w=1072, h=1448, theme="paper", now=_now(), battery=(15, False))), "battery not shown"
    sh = R.render("overview", s, w=1072, h=1448, theme="paper", now=_now(), shift=(10, 10))
    assert sh.size == (1072, 1448) and R.to_png(sh) != a, "shift had no effect"


@check("kit", "clock: only time + date, all sizes/themes, follows now, shift works, ignores data")
def _():
    import datetime
    R = mod("render")
    for i, (w, h) in enumerate(SIZES):
        for th in ("dark", "paper", "paper-color"):
            _check_img(R.render("clock", judge_snap(), w=w, h=h, theme=th, now=_now()), w, h, th, ("clock", w, h, th))
    a = R.to_png(R.render("clock", judge_snap(), w=2560, h=1600, now=_now()))
    assert a == R.to_png(R.render("clock", {}, w=2560, h=1600, now=_now())), "clock must not depend on snapshot data"
    assert a != R.to_png(R.render("clock", {}, w=2560, h=1600, now=_now() + datetime.timedelta(minutes=1))), "time not shown"
    assert a != R.to_png(R.render("clock", {}, w=2560, h=1600, now=_now() + datetime.timedelta(days=1))), "date not shown"
    assert a != R.to_png(R.render("clock", {}, w=2560, h=1600, now=_now(), shift=(12, 12))), "shift ignored"
    im = R.render("clock", {}, w=2560, h=1600, theme="dark", now=_now())
    bb = im.convert("L").point(lambda v: 255 if v > 60 else 0).getbbox()
    cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
    assert abs(cx - 1280) < 2560 * 0.06 and abs(cy - 800) < 1600 * 0.08, ("content not centred", bb)


@check("kit", "clock_info: colon box hides only the colon, matches the image, follows shift")
def _():
    from PIL import Image, ImageDraw, ImageChops
    R = mod("render")
    for (w, h), th in (((2560, 1600), "dark"), ((1080, 2400), "dark"), ((1072, 1448), "paper")):
        info = R.clock_info(w=w, h=h, theme=th, now=_now())
        x0, y0, x1, y1 = info["colon_box"]
        assert all(isinstance(v, int) for v in info["colon_box"]) and 0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h, info
        assert (x1 - x0) < w * 0.12 and (y1 - y0) < h * 0.6, ("box too big", info)
        assert len(info["bg"]) == 7 and info["bg"].startswith("#")
        im = R.render("clock", {}, w=w, h=h, theme=th, now=_now()).convert("RGB")
        bgc = tuple(int(info["bg"][i:i + 2], 16) for i in (1, 3, 5))
        crop = im.crop((x0, y0, x1, y1))
        assert ImageChops.difference(crop, Image.new("RGB", crop.size, bgc)).getbbox(), "no colon inside box"
        hid = im.copy(); ImageDraw.Draw(hid).rectangle((x0, y0, x1 - 1, y1 - 1), fill=bgc)
        # no digit pixels inside: columns just outside the box on both sides must be background over the box height
        for xx in (x0 - 1, x1):
            if 0 <= xx < w:
                col = [im.getpixel((xx, yy)) for yy in range(y0, y1)]
                assert all(max(abs(a - b) for a, b in zip(px, bgc)) < 40 for px in col), ("box edge cuts through digits", xx)
        assert ImageChops.difference(im, hid).getbbox() is not None
    a = R.clock_info(w=2560, h=1600, now=_now())["colon_box"]
    b = R.clock_info(w=2560, h=1600, now=_now(), shift=(8, 4))["colon_box"]
    assert [b[0] - a[0], b[1] - a[1], b[2] - a[2], b[3] - a[3]] == [8, 4, 8, 4], (a, b)


def _screen_check(name):
    R = mod("render")
    s = judge_snap()
    for i, (w, h) in enumerate(SIZES):
        th = ("dark", "paper", "paper-color", "dark")[i]
        _check_img(R.render(name, s, w=w, h=h, theme=th, now=_now()), w, h, th, (name, w, h, th))
    _check_img(R.render(name, s, w=1072, h=1448, theme="paper", now=_now()), 1072, 1448, "paper", (name, "paper"))
    big = R.render(name, judge_snap(big=True), w=1072, h=1448, theme="paper-color", now=_now())
    _check_img(big, 1072, 1448, "paper-color", (name, "big"))
    for snap in (down_snap(), {}, {"hosts": None, "engines": None, "proxmox": {}, "services": None, "weather": {}, "errors": None}):
        R.render(name, snap, w=800, h=600, theme="dark", now=_now())
    up = R.to_png(R.render(name, s, w=1264, h=1680, theme="paper-color", now=_now()))
    assert up == R.to_png(R.render(name, s, w=1264, h=1680, theme="paper-color", now=_now())), "not deterministic"
    assert up != R.to_png(R.render(name, down_snap(), w=1264, h=1680, theme="paper-color", now=_now())), "down state looks identical"


@check("screens-a", "proxmox screen: sizes/themes, 35+ guests, down/empty states")
def _():
    _screen_check("proxmox")


@check("screens-a", "services screen: sizes/themes, 45 services, down/empty states, colour for down")
def _():
    _screen_check("services")
    R = mod("render")
    assert _colourful(R.render("services", judge_snap(), w=1264, h=1680, theme="paper-color", now=_now())) > 40, "paper-color shows no colour"


@check("screens-b", "gpus screen: sizes/themes, offline host, down/empty states")
def _():
    _screen_check("gpus")


@check("screens-b", "engines screen: sizes/themes, all kinds + down engine, colour")
def _():
    _screen_check("engines")
    R = mod("render")
    assert _colourful(R.render("engines", judge_snap(), w=1264, h=1680, theme="paper-color", now=_now())) > 40, "paper-color shows no colour"



@check("screens-b", "weather day/night per hour (overview + weather screen) and city name shown")
def _():
    R = mod("render"); K = mod("render.kit"); H = mod("hub"); C = mod("config")
    import importlib as _il
    cfg = C.load_config(text='[weather]\nname = "Springfield"\nlat = 39.8\nlon = -89.6\n')
    hub = H.Hub(cfg, fetch_text=lambda u: (_ for _ in ()).throw(OSError("x")), fetch_json=lambda u: json.loads(fx("open_meteo.json")),
                clock=_Clock(), local_gpus=lambda: [])
    snap = hub.snapshot()
    assert snap["weather"]["name"] == "Springfield", snap["weather"].keys()
    base = judge_snap()
    wx = dict(base["weather"])
    hrs = []
    for i in range(24):
        hh = (20 + i) % 24
        hrs.append({"time": "%02d:00" % hh, "temp": 1.0, "pop": 0, "code": 0, "is_day": 9 <= hh < 16 if i < 12 else None})
    wx["hourly"] = hrs
    wx["daily"] = [dict(dd, sunrise="07:50", sunset="16:50") for dd in wx["daily"]]
    wx["code"] = 0; wx["is_day"] = False
    s = dict(base); s["weather"] = wx
    calls = []
    orig = K.weather_icon
    def spy(cv, cx, cy, size, code, is_day=True, *a, **k):
        calls.append(bool(is_day)); return orig(cv, cx, cy, size, code, is_day, *a, **k)
    mods = [K] + [m for m in (sys.modules.get("tokpaper.render.screens.overview"), sys.modules.get("tokpaper.render.screens.weather")) if m]
    try:
        for m in list(sys.modules.values()):
            if getattr(m, "__name__", "").startswith("tokpaper.render") and getattr(m, "weather_icon", None) is orig:
                m.weather_icon = spy
        K.weather_icon = spy
        for name in ("overview", "weather"):
            calls.clear()
            R.render(name, s, w=2560, h=1600, theme="dark", now=_now())
            assert calls and calls[0] is False, (name, "current is night", calls[:3])
            hourly = calls[1:]
            # hours shown start at 20:00; 20,21,... are night; any day icon must belong to 09-15 (or 08-16 derived)
            assert hourly and hourly[0] is False, (name, "20:00 must be night", calls)
    finally:
        K.weather_icon = orig
        for m in list(sys.modules.values()):
            if getattr(m, "__name__", "").startswith("tokpaper.render") and getattr(m, "weather_icon", None) is spy:
                m.weather_icon = orig
    for name in ("overview", "weather"):
        a = dict(s); a["weather"] = dict(wx, name="Springfield")
        b = dict(s); b["weather"] = dict(wx, name="Qwmzxkvy Bay")
        ia = R.render(name, a, w=2560, h=1600, theme="dark", now=_now()).tobytes()
        ib = R.render(name, b, w=2560, h=1600, theme="dark", now=_now()).tobytes()
        assert ia != ib, name + ": city name not shown"


@check("screens-b", "weather screen: sizes/themes, missing weather state")
def _():
    _screen_check("weather")


@check("server", "demo snapshot: shape, counts, deterministic, no real data")
def _():
    D = mod("demo")
    s = D.demo_snapshot(1767000000)
    assert set(s) == {"ts", "hosts", "engines", "proxmox", "services", "weather", "errors", "home", "security", "frontdoor"} and s["ts"] == 1767000000
    assert s == D.demo_snapshot(1767000000)
    assert sum(1 for h in s["hosts"] if h["gpus"]) >= 2 and any(not h["gpus"] for h in s["hosts"])
    kinds = {e["kind"] for e in s["engines"]}
    assert kinds == {"vllm", "llamacpp", "ollama"} and any(e["kind"] == "vllm" and e["tok_s"] for e in s["engines"])
    assert any(e["kind"] == "ollama" and len(e["models"]) >= 2 for e in s["engines"])
    p = s["proxmox"]
    assert len(p["nodes"]) >= 1 and len(p["guests"]) >= 12 and len(p["storage"]) >= 3 and {g["type"] for g in p["guests"]} == {"vm", "ct"}
    assert any(g["status"] != "running" for g in p["guests"])
    assert len(s["services"]) >= 8 and len({x["group"] for x in s["services"]}) >= 3 and any(not x["up"] for x in s["services"])
    assert len(s["weather"]["hourly"]) == 24 and len(s["weather"]["daily"]) == 7 and s["errors"] == {}
    import tokpaper
    assert tokpaper.__version__ == "0.7.0"


@check("server", "server: endpoints, params, 400/404, no-store, auto shift matches render()")
def _():
    S = mod("server"); D = mod("demo"); R = mod("render")
    demo = D.demo_snapshot(int(_now().timestamp()) - 5)
    st = S.State(snapshot_fn=lambda: demo, refresh_s=15)
    st.refresh()
    srv = S.make_server("127.0.0.1", 0, st, clock=lambda: 7 * 60 + 5, now_fn=_now)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    def get(path):
        try:
            with urllib.request.urlopen(base + path, timeout=60) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()
    try:
        c, hd, b = get("/health"); assert c == 200 and b.strip() == b"ok" and hd.get("Cache-Control") == "no-store"
        c, hd, b = get("/api/screens.json"); j = json.loads(b)
        assert c == 200 and j == {"screens": list(R.SCREENS), "refresh_s": 15, "version": __import__("tokpaper").__version__, "server_name": __import__("socket").gethostname().strip()[:40] or "tokpaper"}, j
        c, hd, b = get("/api/snapshot.json"); assert c == 200 and json.loads(b) == json.loads(json.dumps(demo))
        c, hd, b = get("/screen/overview.png?w=600&h=800&theme=paper")
        from PIL import Image
        im = Image.open(io.BytesIO(b))
        assert c == 200 and hd.get("Content-Type") == "image/png" and im.size == (600, 800) and im.mode == "L" and hd.get("Cache-Control") == "no-store"
        c, hd, b = get("/screen/overview.png?w=600&h=800&shift=auto")
        exp = R.to_png(R.render("overview", demo, w=600, h=800, theme="dark", now=_now(), shift=(0, 3)))
        assert c == 200 and b == exp, "shift=auto must equal render(..., shift=(0, 3)) for clock 425 s, 600x800"
        c, hd, b = get("/api/clock.json?w=600&h=800&shift=auto")
        assert c == 200 and json.loads(b) == R.clock_info(w=600, h=800, theme="dark", now=_now(), shift=(0, 3)), "clock.json"
        c, hd, b = get("/api/clock.json?w=600&h=800&theme=neon"); assert c == 400 and b"theme" in b
        c, hd, b = get("/screen/overview.png?w=600&h=800&bat=40&chg=1")
        assert c == 200 and b == R.to_png(R.render("overview", demo, w=600, h=800, theme="dark", now=_now(), battery=(40, True)))
        for q, word in (("w=100&h=800", b"w"), ("w=600", b"h"), ("w=600&h=800&theme=neon", b"theme"), ("w=600&h=800&shift=99,0", b"shift"),
                        ("w=600&h=800&shift=a,b", b"shift"), ("w=600&h=800&bat=150", b"bat"), ("w=abc&h=800", b"w")):
            c, hd, b = get("/screen/overview.png?" + q)
            assert c == 400 and word in b and hd.get("Cache-Control") == "no-store", (q, c, b[:80])
        for pth in ("/screen/nope.png?w=600&h=800", "/random", "/screen/overview.jpg?w=600&h=800"):
            c, hd, b = get(pth); assert c == 404 and hd.get("Cache-Control") == "no-store", (pth, c)
    finally:
        srv.shutdown()
    calls = {"n": 0}
    def flaky():
        calls["n"] += 1
        if calls["n"] > 1: raise RuntimeError("down")
        return demo
    st2 = S.State(snapshot_fn=flaky); st2.refresh(); st2.refresh()
    assert st2.snapshot == demo, "must keep last good snapshot"


@check("server", "view: /view page (self-contained, iOS meta, wake lock, hits), icon 180x180, manifest")
def _():
    import re
    S = mod("server"); D = mod("demo")
    st = S.State(snapshot_fn=lambda: D.demo_snapshot(), refresh_s=15); st.refresh()
    srv = S.make_server("127.0.0.1", 0, st)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    def get(path):
        try:
            with urllib.request.urlopen(base + path, timeout=30) as r: return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e: return e.code, e.headers, e.read()
    try:
        c, hd, b = get("/view")
        assert c == 200 and hd.get("Content-Type", "").startswith("text/html"), (c, hd.get("Content-Type"))
        assert hd.get("Cache-Control") == "no-store" and hd.get("X-Content-Type-Options") == "nosniff"
        t = b.decode("utf-8")
        assert len(b) <= 40 * 1024, len(b)
        assert not re.search(r"https?://", t), "external URL in view.html"
        assert "window.confirm" not in t, "use an in-page dialog, not window.confirm"
        for need in ("apple-mobile-web-app-capable", "viewport-fit=cover", "/view/icon.png", "/view/manifest.json",
                     "/api/screens.json", "/screen/", "shift=auto", "devicePixelRatio", "wakeLock", "visibilitychange",
                     "/api/home/hits.json", "/api/home/toggle", "X-TokPaper", "SPDX-License-Identifier", "/api/clock.json", "colon_box"):
            assert need in t, "view.html lacks " + need
        c, hd, b = get("/view/icon.png")
        from PIL import Image
        im = Image.open(io.BytesIO(b)); assert c == 200 and hd.get("Content-Type") == "image/png" and im.size == (180, 180)
        c, hd, b = get("/view/manifest.json"); m = json.loads(b)
        assert c == 200 and m.get("start_url") == "/view" and m.get("display") == "standalone" and m["icons"][0]["src"] == "/view/icon.png"
        c, _, _ = get("/view/nope"); assert c == 404
    finally:
        srv.shutdown()
    import tokpaper
    assert os.path.isfile(os.path.join(os.path.dirname(tokpaper.__file__), "web", "view.html"))
    r = open(os.path.join(ROOT, "README.md")).read()
    assert "/view" in r and "Add to Home Screen" in r, "README lacks the browser/iPad section"


@check("server", "cli: render --demo writes the PNG; serve/render listed in help")
def _():
    d = tempfile.mkdtemp(); out = os.path.join(d, "o.png")
    env = dict(os.environ, PYTHONPATH=ROOT)
    r = subprocess.run([sys.executable, "-m", "tokpaper", "render", "weather", "--demo", "--w", "400", "--h", "600", "--theme", "paper",
                        "--out", out], capture_output=True, text=True, env=env, cwd=d, timeout=120)
    assert r.returncode == 0, r.stderr[-500:]
    from PIL import Image
    assert Image.open(out).size == (400, 600)
    r = subprocess.run([sys.executable, "-m", "tokpaper", "check-config", os.path.join(ROOT, "tokpaper.example.toml")],
                       capture_output=True, text=True, env=dict(env, PVE_SECRET="x", TOKPAPER_PVE_SECRET="x"), cwd=d, timeout=60)
    assert r.returncode == 0, "phase 1 CLI broke: " + r.stderr[-300:]


PLUG = os.path.join(ROOT, "plugin", "tokpaper.koplugin")


@check("plugin", "plugin: files, LuaJIT syntax, no shell-outs, required settings/menu/standby/timers")
def _():
    assert os.path.isfile(os.path.join(PLUG, "_meta.lua")) and os.path.isfile(os.path.join(PLUG, "main.lua"))
    lua = [os.path.join(PLUG, f) for f in os.listdir(PLUG) if f.endswith(".lua")]
    for f in lua:
        r = subprocess.run(["luajit", "-b", f, os.devnull], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        assert r.returncode == 0, (f, r.stderr)
    src = "\n".join(open(f).read() for f in lua)
    for bad in ("os.execute", "io.popen", "loadstring", "os.remove(\"/"):
        assert bad not in src, "forbidden: " + bad
    for need in ("/api/screens.json", "/screen/", "tokpaper_server_url", "tokpaper_theme", "tokpaper_rotate_s",
                 "tokpaper_full_refresh_every", "registerToMainMenu", "preventStandby", "allowStandby", "hasColorScreen",
                 "isAndroid", "unschedule", "shift=auto", "/api/clock.json", "/api/home/hits.json", "/api/home/toggle", "X-TokPaper", "ConfirmBox", "confirm", "TOKPAPER_DISCOVER v1", "48090", "receivefrom", "broadcast", "Find server automatically", "flush()", "/health", "tokpaper_orientation", "tokpaper_autostart", "setRotationMode", "pcall", "socket.http", "ltn12", "ImageWidget", "onSuspend", "onResume"):
        assert need in src, "missing: " + need
    m = open(os.path.join(PLUG, "_meta.lua")).read()
    assert '"tokpaper"' in m and "TokPaper" in m

# ============================ PHASE 3: setup ============================

_FULL_TOML = '''
[server]
port = 8095
refresh_s = 15
screens = ["clock", "overview", "engines"]
setup_pin = "4821"

[weather]
name = "Zürich \\"HB\\""
lat = 47.37
lon = 8.54
units = "metric"

[[hosts]]
name = "gpu-box"
address = "192.0.2.10"
gpu = "agent"

[[hosts]]
name = "nas"
address = "nas.local"

[[engines]]
name = "main"
kind = "vllm"
url = "http://192.0.2.10:8000"

[[engines]]
name = "backup"
kind = "seppia"
url = "http://192.0.2.11:8080"

[proxmox]
url = "https://192.0.2.5:8006"
token_id = "tokpaper@pve!dash"
token_secret = "env:PVE_SECRET"
verify_tls = false

[homeassistant]
url = "http://192.0.2.40:8123"
token = "ha-s3cr3t-token"

[[services]]
name = "Back\\\\slash web"
group = "media"
check = "http"
url = "http://192.0.2.20:8096/health"

[[services]]
name = "ssh"
check = "tcp"
host = "192.0.2.10"
port = 22
timeout_s = 1.5
'''


@check("setup-core", "config: server.screens/setup_pin, token_secret_ref, config_to_toml round-trips")
def _():
    C = mod("config")
    env = {"PVE_SECRET": "s3cr3t-value"}
    c = C.load_config(text=_FULL_TOML, environ=env)
    assert c["server"] == {"name": __import__("socket").gethostname().strip()[:40] or "tokpaper", "host": "0.0.0.0", "port": 8095, "refresh_s": 15, "screens": ["clock", "overview", "engines"], "setup_pin": "4821"}, c["server"]
    assert c["proxmox"]["token_secret"] == "s3cr3t-value" and c["proxmox"]["token_secret_ref"] == "env:PVE_SECRET"
    txt = C.config_to_toml(c)
    assert "s3cr3t-value" not in txt and "env:PVE_SECRET" in txt, "resolved secret written over env ref"
    assert C.load_config(text=txt, environ=env) == c
    plain = C.load_config(text='[proxmox]\nurl = "https://h:8006"\ntoken_id = "a@pve!b"\ntoken_secret = "abc"\n')
    assert plain["proxmox"]["token_secret_ref"] is None and C.load_config(text=C.config_to_toml(plain)) == plain
    e = C.load_config(text="")
    assert C.load_config(text=C.config_to_toml(e)) == e
    weird = C.load_config(text='[[services]]\nname = "a\\nb ✓ \\t q\\"x"\ncheck = "tcp"\nhost = "h"\nport = 1\n')
    assert C.load_config(text=C.config_to_toml(weird)) == weird
    for bad, key in (('[server]\nscreens = ["nope"]\n', "server.screens"), ('[server]\nscreens = []\n', "server.screens"),
                     ('[server]\nscreens = ["clock", "clock"]\n', "server.screens"), ('[server]\nsetup_pin = "12"\n', "server.setup_pin"),
                     ('[server]\nsetup_pin = "12ab"\n', "server.setup_pin")):
        try:
            C.load_config(text=bad); raise AssertionError("accepted: " + bad)
        except C.ConfigError as ex:
            assert str(ex).startswith(key), (bad, str(ex))


@check("setup-core", "scanner safety: expand_targets only private, small ranges")
def _():
    S = mod("setup")
    t = S.expand_targets("192.168.1.0/24")
    assert len(t) == 254 and t[0] == "192.168.1.1" and t[-1] == "192.168.1.254"
    assert S.expand_targets("10.0.0.5, 10.0.0.5\n gpu-box.local 172.16.4.0/30", resolve=lambda h: ["10.0.0.9"]) == ["10.0.0.5", "gpu-box.local", "172.16.4.1", "172.16.4.2"]
    assert len(S.expand_targets("10.1.0.0/22")) == 1022 and S.expand_targets("127.0.0.1") == ["127.0.0.1"]
    res = {"gpu-box.local": ["10.0.0.9"], "evil.example": ["93.184.216.34"], "mixed.example": ["10.0.0.1", "8.8.8.8"]}
    def resolve(h):
        if h not in res: raise OSError("nxdomain")
        return res[h]
    assert S.expand_targets("gpu-box.local", resolve=resolve) == ["gpu-box.local"]
    for bad, word in (("evil.example", "private"), ("mixed.example", "private"), ("nope.example", "resolve")):
        try:
            S.expand_targets(bad, resolve=resolve); raise AssertionError("accepted hostname " + bad)
        except S.ScanError as ex:
            assert word in str(ex), (bad, str(ex))
    for bad, word in (("8.8.8.8", "private"), ("192.168.0.0/16", "too big"), ("10.0.0.0/21", "too big"), ("100.64.0.1", "private"),
                      ("172.32.0.1", "private"), ("192.168.1.0/24 8.8.8.0/24", "private"), ("", "nothing"),
                      ("0.0.0.0", "private"), ("224.0.0.1", "private"),
                      ("10.0.0.0/22 10.0.5.0/22", "too many")):
        try:
            S.expand_targets(bad); raise AssertionError("accepted: %r" % bad)
        except S.ScanError as ex:
            assert word.lower() in str(ex).lower(), (bad, str(ex))


@check("setup-core", "scan(): parallel, finds vllm/llamacpp/ollama/seppia/openai/agent/proxmox, quiet hosts dropped")
def _():
    import time as _t
    S = mod("setup")
    open_ports = {("10.0.0.2", 8000), ("10.0.0.2", 9077), ("10.0.0.3", 8080), ("10.0.0.3", 11434), ("10.0.0.4", 8080),
                  ("10.0.0.5", 8081), ("10.0.0.6", 8006), ("10.0.0.7", 5000), ("10.0.0.8", 8123)}
    def probe(host, port, timeout=0.6):
        _t.sleep(0.05)
        return (host, port) in open_ports
    seppia = json.loads(fx("seppia_metrics.json"))
    def ft(url):
        if url == "http://10.0.0.2:8000/metrics": return fx("vllm_metrics.txt")
        if url == "http://10.0.0.3:8080/metrics": return fx("llamacpp_metrics.txt")
        if url == "http://10.0.0.4:8080/metrics": return json.dumps(seppia)
        if url == "http://10.0.0.5:8081/metrics": return "404 page"
        if url == "http://10.0.0.7:5000/metrics": raise OSError("refused")
        raise OSError("nope " + url)
    def fj(url):
        if url == "http://10.0.0.3:11434/api/ps": return json.loads(fx("ollama_ps.json"))
        if url == "http://10.0.0.4:8080/metrics": return seppia
        if url == "http://10.0.0.5:8081/v1/models": return {"object": "list", "data": [{"id": "my-model"}]}
        if url == "http://10.0.0.2:9077/stats": return {"gpus": [{"name": "RTX 3090"}], "mem": None}
        if url == "http://10.0.0.8:8123/manifest.json": return {"name": "Home Assistant", "short_name": "Home Assistant"}
        raise OSError("nope " + url)
    targets = ["10.0.0.%d" % i for i in range(1, 41)]
    t0 = _t.time()
    r = S.scan(targets, probe=probe, fetch_text=ft, fetch_json=fj, workers=64)
    dt = _t.time() - t0
    assert dt < 3.5, "scan not parallel (%.1fs)" % dt
    kinds = sorted((e["kind"], e["url"]) for e in r["engines"])
    assert kinds == [("llamacpp", "http://10.0.0.3:8080"), ("ollama", "http://10.0.0.3:11434"), ("openai", "http://10.0.0.5:8081"),
                     ("seppia", "http://10.0.0.4:8080"), ("vllm", "http://10.0.0.2:8000")], kinds
    m = {e["kind"]: e["model"] for e in r["engines"]}
    assert m["seppia"] == "qwen4-35b-a3b-ud-iq4_xs" and m["openai"] == "my-model" and m["vllm"] == "qwen4-35b-a3b", m
    assert r["proxmox"] == ["https://10.0.0.6:8006"], r["proxmox"]
    assert r["homeassistant"] == ["http://10.0.0.8:8123"], r.get("homeassistant")
    hs = {h["address"]: h for h in r["hosts"]}
    assert hs["10.0.0.2"]["agent"] is True and hs["10.0.0.2"]["gpus"] == ["RTX 3090"]
    assert "10.0.0.1" not in hs and "10.0.0.40" not in hs and set(hs) <= {"10.0.0.%d" % i for i in range(2, 8)}
    D = mod("detect")
    found = D.detect(["10.0.0.4", "10.0.0.5"], probe=lambda h, p: (h, p) in open_ports, fetch_text=ft, fetch_json=fj)
    assert sorted(e["kind"] for e in found["engines"]) == ["openai", "seppia"], found


@check("setup-core", "scan(): a quiet /24 finishes fast (ports probed in parallel, default workers)")
def _():
    import time as _t
    S = mod("setup")
    def probe(host, port, timeout=0.6):
        _t.sleep(0.25); return False
    targets = ["10.9.9.%d" % i for i in range(1, 255)]
    t0 = _t.time()
    r = S.scan(targets, probe=probe, fetch_text=lambda u: "", fetch_json=lambda u: {})
    dt = _t.time() - t0
    assert r["engines"] == [] and r["hosts"] == [] and r["proxmox"] == [] and r["homeassistant"] == []
    assert dt < 4.5, "quiet /24 scan took %.1fs (probe every host:port pair in parallel)" % dt


@check("setup-core", "geocode: open-meteo search, max 5, failures → []")
def _():
    S = mod("setup")
    seen = []
    def fj(url):
        seen.append(url)
        return {"results": [{"name": "Oslo", "country": "Norway", "admin1": "Oslo", "latitude": 43.70011, "longitude": -79.4163, "x": 1}]
                + [{"name": "T%d" % i, "country": "C", "latitude": 1.0, "longitude": 2.0} for i in range(8)]}
    r = S.geocode("Oslo NO", fetch_json=fj)
    assert seen[0].startswith("https://geocoding-api.open-meteo.com/v1/search?") and ("name=Oslo+NO" in seen[0] or "name=Oslo%20NO" in seen[0]), seen
    assert len(r) == 5 and r[0] == {"name": "Oslo", "country": "Norway", "admin1": "Oslo", "lat": 43.70011, "lon": -79.4163}, r[0]
    assert r[1]["admin1"] is None
    def boom(url): raise OSError("offline")
    assert S.geocode("x", fetch_json=boom) == [] and S.geocode("x", fetch_json=lambda u: {}) == []


def _setup_server(tmpdir, cfg_text=None, pin="4821"):
    S = mod("server"); D = mod("demo"); C = mod("config")
    path = os.path.join(tmpdir, "tokpaper.toml")
    if cfg_text is not None:
        with open(path, "w") as f: f.write(cfg_text)
    cfg = C.load_config(text=cfg_text or "", environ={"PVE_SECRET": "s3cr3t-value"})
    demo = D.demo_snapshot(int(_now().timestamp()) - 5)
    st = S.State(cfg, snapshot_fn=lambda: demo, refresh_s=15)
    st.refresh()
    calls = {"scan": [], "geo": []}
    def scanner(targets):
        calls["scan"].append(list(targets)); return {"hosts": [], "engines": [{"name": "x", "kind": "vllm", "url": "http://10.0.0.2:8000", "model": None}], "proxmox": []}
    def geocoder(q):
        calls["geo"].append(q); return [{"name": "Oslo", "country": "Norway", "admin1": "Oslo", "lat": 43.7, "lon": -79.4}]
    srv = S.make_server("127.0.0.1", 0, st, clock=lambda: 0, now_fn=_now, config_path=path, setup_pin=pin, scanner=scanner, geocoder=geocoder)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    def req(method, p, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        h = {"Content-Type": "application/json"}; h.update(headers or {})
        rq = urllib.request.Request(base + p, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(rq, timeout=30) as r: return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e: return e.code, e.headers, e.read()
    return srv, st, path, req, calls


@check("setup-server", "setup API: pin, 415, scan/geocode, masked config, save validates + atomic + .bak + live reload")
def _():
    with tempfile.TemporaryDirectory() as td:
        srv, st, path, req, calls = _setup_server(td, _FULL_TOML)
        P = {"X-TokPaper-Pin": "4821"}
        try:
            c, hd, b = req("GET", "/setup")
            assert c == 200 and "text/html" in hd.get("Content-Type", "") and b"TokPaper" in b and hd.get("Cache-Control") == "no-store"
            assert hd.get("X-Content-Type-Options") == "nosniff"
            c, hd, b = req("GET", "/api/config.json"); j = json.loads(b)
            assert c == 200 and j["proxmox"]["token_secret"] == "********" and "s3cr3t" not in b.decode() and "4821" not in b.decode(), j
            assert "setup_pin" not in j["server"] and j["server"]["screens"] == ["clock", "overview", "engines"]
            assert j["homeassistant"]["token"] == "********" and "ha-s3cr3t" not in b.decode(), j["homeassistant"]
            c, hd, b = req("GET", "/api/screens.json"); assert json.loads(b)["screens"] == ["clock", "overview", "engines"], b
            c, hd, b = req("GET", "/api/setup/geocode?q=Oslo"); assert c == 200 and json.loads(b)[0]["name"] == "Oslo" and calls["geo"] == ["Oslo"]
            c, hd, b = req("GET", "/api/setup/geocode"); assert c == 400
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.0/30"}); assert c == 403 and json.loads(b)["error"] == "pin" and calls["scan"] == []
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.0/30"}, {"X-TokPaper-Pin": "0000"}); assert c == 403
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.0/30"}, dict(P, **{"Content-Type": "text/plain"})); assert c == 415, c
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.0/30"}, P)
            assert c == 200 and json.loads(b)["engines"][0]["kind"] == "vllm" and calls["scan"] == [["10.0.0.1", "10.0.0.2"]], (c, b, calls)
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "8.8.8.8"}, P); assert c == 400 and "private" in json.loads(b)["error"]
            c, hd, b = req("POST", "/api/setup/scan", raw=b"x" * (300 * 1024), headers=P); assert c in (400, 413), c
            # save: invalid → 400, file untouched
            before = open(path).read()
            bad = json.loads(req("GET", "/api/config.json")[2]); bad["engines"][0]["kind"] = "warp"
            c, hd, b = req("POST", "/api/setup/save", bad, P); assert c == 400 and json.loads(b)["error"].startswith("engines[0].kind"), b
            assert open(path).read() == before and not os.path.exists(path + ".bak")
            # valid save keeping masked secret
            good = json.loads(req("GET", "/api/config.json")[2])
            good["server"]["screens"] = ["engines", "clock"]
            good["services"].append({"name": "Jellyfin", "group": "media", "check": "tcp", "host": "192.0.2.30", "port": 8096, "url": None, "timeout_s": 3.0})
            c, hd, b = req("POST", "/api/setup/save", good, P)
            assert c == 200 and json.loads(b)["ok"] is True, b
            assert os.path.exists(path + ".bak") and open(path + ".bak").read() == before
            assert oct(os.stat(path).st_mode & 0o777) == "0o600", oct(os.stat(path).st_mode)
            C = mod("config")
            new = C.load_config(path, environ={"PVE_SECRET": "s3cr3t-value"})
            assert new["proxmox"]["token_secret_ref"] == "env:PVE_SECRET" and new["proxmox"]["token_secret"] == "s3cr3t-value"
            assert "s3cr3t-value" not in open(path).read() and new["server"]["setup_pin"] == "4821"
            assert [s["name"] for s in new["services"]][-1] == "Jellyfin"
            assert new["homeassistant"]["token"] == "ha-s3cr3t-token", "masked HA token not kept on save"
            assert st.config["server"]["screens"] == ["engines", "clock"]
            c, hd, b = req("GET", "/api/screens.json"); assert json.loads(b)["screens"] == ["engines", "clock"], b
            # brute force lockout
            for _i in range(5): req("POST", "/api/setup/scan", {"targets": "10.0.0.1"}, {"X-TokPaper-Pin": "9999"})
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.1"}, P); assert c == 429, c
        finally:
            srv.shutdown(); srv.server_close()


@check("setup-server", "setup disabled / no config path / first run creates the file")
def _():
    with tempfile.TemporaryDirectory() as td:
        srv, st, path, req, calls = _setup_server(td, None, pin=None)
        try:
            c, hd, b = req("POST", "/api/setup/scan", {"targets": "10.0.0.1"}, {"X-TokPaper-Pin": "1234"})
            assert c == 403 and json.loads(b)["error"] == "setup disabled"
        finally:
            srv.shutdown(); srv.server_close()
    with tempfile.TemporaryDirectory() as td:
        srv, st, path, req, calls = _setup_server(td, None, pin="777777")
        try:
            assert not os.path.exists(path)
            body = {"server": {"host": "0.0.0.0", "port": 8090, "refresh_s": 10, "screens": None}, "weather": {"name": "Oslo", "lat": 43.7, "lon": -79.4, "units": "metric"},
                    "hosts": [], "engines": [{"name": "j", "kind": "openai", "url": "http://10.0.0.2:8000"}], "proxmox": None, "services": []}
            c, hd, b = req("POST", "/api/setup/save", body, {"X-TokPaper-Pin": "777777"})
            assert c == 200, b
            C = mod("config"); got = C.load_config(path)
            assert got["engines"][0]["kind"] == "openai" and got["weather"]["name"] == "Oslo" and not os.path.exists(path + ".bak")
        finally:
            srv.shutdown(); srv.server_close()


@check("setup-server", "cli: serve prints setup URL + PIN; --no-setup; missing config file is OK")
def _():
    import re as _re, signal as _sig
    with tempfile.TemporaryDirectory() as td:
        cfgp = os.path.join(td, "new.toml")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        env = dict(os.environ, PYTHONPATH=ROOT)
        p = subprocess.Popen([sys.executable, "-m", "tokpaper", "serve", "--config", cfgp, "--host", "127.0.0.1", "--port", str(port)],
                             cwd=td, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            line = ""
            import time as _t
            end = _t.time() + 20
            while _t.time() < end and "PIN" not in line:
                line += p.stdout.readline()
            m = _re.search(r"setup PIN (\d{6})", line)
            assert m and ("/setup" in line), line
            with urllib.request.urlopen("http://127.0.0.1:%d/health" % port, timeout=10) as r: assert r.read().strip() == b"ok"
        finally:
            p.send_signal(_sig.SIGTERM); p.wait(timeout=10)
        p2 = subprocess.Popen([sys.executable, "-m", "tokpaper", "serve", "--config", cfgp, "--host", "127.0.0.1", "--port", str(port), "--no-setup"],
                              cwd=td, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            import time as _t
            _t.sleep(3)
            rq = urllib.request.Request("http://127.0.0.1:%d/api/setup/scan" % port, data=b'{"targets":"10.0.0.1"}', method="POST",
                                        headers={"Content-Type": "application/json", "X-TokPaper-Pin": "000000"})
            try:
                urllib.request.urlopen(rq, timeout=10); raise AssertionError("scan allowed with --no-setup")
            except urllib.error.HTTPError as e:
                assert e.code == 403 and b"disabled" in e.read()
        finally:
            p2.send_signal(_sig.SIGTERM); p2.wait(timeout=10)



@check("setup-server", "discovery: UDP responder answers only the exact probe, rate-limited; discover() uses sender IP")
def _():
    import socket as _s, time as _t
    Dv = mod("discovery")
    assert Dv.DISCOVERY_PORT == 48090 and Dv.PROBE == b"TOKPAPER_DISCOVER v1"
    r = Dv.Responder(8123, name="box", bind_host="127.0.0.1", port=0)
    r.start()
    try:
        c = _s.socket(_s.AF_INET, _s.SOCK_DGRAM); c.settimeout(1.0)
        def ask(payload):
            c.sendto(payload, ("127.0.0.1", r.port))
            try: return c.recvfrom(2048)
            except _s.timeout: return None
        got = ask(Dv.PROBE)
        assert got, "no reply to probe"
        j = json.loads(got[0]); assert j == {"tokpaper": 1, "name": "box", "port": 8123, "version": __import__("tokpaper").__version__}, j
        assert len(got[0]) <= 300
        assert ask(Dv.PROBE + b"\n") is not None
        for bad in (b"hello", b"TOKPAPER_DISCOVER v2", Dv.PROBE * 3, b""):
            assert ask(bad) is None, bad
        _t.sleep(1.1)
        for _i in range(40): c.sendto(Dv.PROBE, ("127.0.0.1", r.port))
        n = 0; c.settimeout(0.5)
        try:
            while True: c.recvfrom(2048); n += 1
        except _s.timeout: pass
        assert 1 <= n <= 12, "rate limit: %d replies to 40 probes" % n
        _t.sleep(1.1)
        found = Dv.discover(1.0, port=r.port, targets=("127.0.0.1",), tries=2)
        assert found == [{"name": "box", "host": "127.0.0.1", "port": 8123, "version": __import__("tokpaper").__version__, "url": "http://127.0.0.1:8123"}], found
    finally:
        r.stop()
    assert Dv.discover(0.5, port=r.port, targets=("127.0.0.1",), tries=1) == []


@check("setup-web", "setup.html: self-contained, small, phone-ready, uses the API, pin only in sessionStorage")
def _():
    import re as _re
    p = os.path.join(ROOT, "tokpaper", "web", "setup.html")
    assert os.path.isfile(p), "tokpaper/web/setup.html missing"
    h = open(p, encoding="utf-8").read()
    assert len(h.encode()) <= 80 * 1024, "too big: %d" % len(h.encode())
    low = h.lower()
    assert '<meta name="viewport"' in low and "prefers-color-scheme" in low and "<title>" in low
    ext = _re.findall(r'''(?:src|href|url\()\s*=?\s*["']?(https?:)?//''', h, flags=_re.I)
    assert not ext and "@import" not in low and "fonts.googleapis" not in low and "cdn" not in low, "external resource"
    for need in ("/api/setup/scan", "/api/setup/save", "/api/config.json", "/api/setup/geocode", "X-TokPaper-Pin", "sessionStorage",
                 "application/json", "********", "homeassistant", "Home Assistant", "control", "protect", "readonly"):
        assert need in h, "missing " + need
    assert "localStorage" not in h, "no localStorage (PIN/secrets)"
    assert "innerHTML" not in h or _re.search(r"function\s+esc|escapeHtml|textContent", h), "innerHTML without escaping helper"
    for label in ("Scan", "Hosts", "Engines", "Services", "Proxmox", "Weather", "Screens", "Save"):
        assert label.lower() in low, "missing section " + label
    for s in mod("render").SCREENS:
        assert s in h, "screen %s not offered" % s
    if subprocess.run(["which", "node"], capture_output=True).returncode == 0:
        js = "\n".join(_re.findall(r"<script[^>]*>(.*?)</script>", h, flags=_re.S))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f: f.write(js); jp = f.name
        try:
            r = subprocess.run(["node", "--check", jp], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr[:300]
        finally:
            os.unlink(jp)
    c, hd, b = None, None, None
    with tempfile.TemporaryDirectory() as td:
        srv, st, path, req, calls = _setup_server(td, None)
        try:
            c, hd, b = req("GET", "/setup")
            assert c == 200 and b.decode("utf-8") == h, "server must serve tokpaper/web/setup.html as-is"
        finally:
            srv.shutdown(); srv.server_close()



# ---------------------------------------------------------------- packaging (§33 A)
@check("pack", "pyproject + Dockerfile + compose + dist script + SPDX headers everywhere")
def _():
    import tomllib
    pp = tomllib.load(open(os.path.join(ROOT, "pyproject.toml"), "rb"))
    pr = pp["project"]
    assert pr["name"] == "tokpaper" and "version" in pr.get("dynamic", []), pr
    assert any(d.lower().startswith("pillow") for d in pr["dependencies"]), pr["dependencies"]
    lic = pr.get("license"); lic = lic if isinstance(lic, str) else (lic or {}).get("text", "")
    assert "AGPL-3.0" in lic, lic
    assert pr["scripts"]["tokpaper"] == "tokpaper.__main__:main"
    df = open(os.path.join(ROOT, "Dockerfile")).read()
    assert "python:3.12-slim" in df and "USER" in df and "10001" in df and "HEALTHCHECK" in df and "8098" in df
    assert "curl" not in df.lower()
    cp = open(os.path.join(ROOT, "compose.yaml")).read()
    assert "network_mode: host" in cp and "/config" in cp
    assert os.access(os.path.join(ROOT, "scripts", "make-dist.sh"), os.X_OK)
    assert os.path.isfile(os.path.join(ROOT, "NOTICE.md")) and "OFL" in open(os.path.join(ROOT, "NOTICE.md")).read()
    missing = []
    for base in ("tokpaper", "plugin", "scripts"):
        for dp, dn, fs in os.walk(os.path.join(ROOT, base)):
            dn[:] = [x for x in dn if x != "__pycache__"]
            for f in fs:
                if f.endswith((".py", ".lua", ".sh", ".html")):
                    head = open(os.path.join(dp, f), encoding="utf-8").read(600)
                    if "SPDX-License-Identifier: AGPL-3.0-or-later" not in head:
                        missing.append(os.path.relpath(os.path.join(dp, f), ROOT))
    assert not missing, missing


# ---------------------------------------------------------------- privacy (manager-run)
PUBLIC_OK = ("github.com/raman164/tokpaper",)
@check("privacy", "no personal strings anywhere outside judge/")
def _():
    pf = os.environ.get("TOKPAPER_PRIVATE", os.path.expanduser("~/.tokpaper-private.txt"))
    words = [w.strip().lower() for w in open(pf) if w.strip()]
    hits = []
    for dp, dn, fs in os.walk(ROOT):
        dn[:] = [x for x in dn if x not in ("judge", ".git", "__pycache__", "team", "scratch", "tasks")]
        for f in fs:
            if f.endswith((".png", ".ttf", ".pyc")):
                continue
            p = os.path.join(dp, f)
            try:
                t = open(p, encoding="utf-8", errors="ignore").read().lower()
                for pub in PUBLIC_OK:   # deliberately public project identity
                    t = t.replace(pub, "")
            except OSError:
                continue
            for w in words:
                if w in t:
                    hits.append((os.path.relpath(p, ROOT), w))
    assert not hits, hits[:10]


def main():
    groups = set(sys.argv[1:])
    ok = n = 0
    for g, name, fn in CHECKS:
        if groups and g not in groups:
            continue
        n += 1
        try:
            fn(); ok += 1; print(f"  PASS  [{g}] {name}")
        except Exception as e:
            tb = traceback.extract_tb(e.__traceback__)[-1]
            print(f"  FAIL  [{g}] {name}  -> {type(e).__name__}: {str(e)[:300]} | line {tb.lineno}: {tb.line}")
    print(f"SCORE {ok}/{n}")
    return 0 if ok == n else 1


if __name__ == "__main__":
    sys.exit(main())
