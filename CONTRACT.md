# TokPaper — CONTRACT (Phase 1: config + data layer)

TokPaper turns any old e-reader/tablet (KOReader) into a live homelab + local-AI rig dashboard.
Phase 1 builds ONLY the data layer: config file, collectors (GPU, LLM engines, Proxmox, services, weather, host agent),
a Hub that merges everything into one snapshot, auto-detect, and a CLI. Rendering/plugin = Phase 2.

This will be published publicly. Code must be generic, clean, documented, and contain NOTHING personal.

## Ground rules
- Python >= 3.11, **stdlib only** (tomllib, json, urllib, socket, ssl, http.server, subprocess for nvidia-smi only).
- Package `tokpaper/` with `tokpaper/sources/`. Every module has a short module docstring.
- Collectors are **pure parse functions + injectable I/O** (fetch/connect/run/clock passed in) so tests need no network.
- Never `shell=True`, never `eval`/`exec`, never write files outside what a function is told to write.
- `detect` probes ONLY hosts the user lists — never scans subnets.
- Numbers: percentages 0–100 rounded to 1 decimal; sizes in GB (bytes / 1024**3) rounded to 1 decimal; tok/s rounded to 1 decimal.
  Missing / "[N/A]" / unparsable values → `None` (never crash, never 0 for unknown).
- Fixtures in `judge/fixtures/` are real (anonymized) outputs.

## 1. `tokpaper/config.py`
- `class ConfigError(ValueError)`; message starts with the key path, e.g. `"engines[1].kind: must be one of vllm, llamacpp, ollama, seppia, openai"`,
  `"hosts[0].name: required"`, `"hosts[1].name: duplicate 'gpu-box'"`, `"proxmox.url: must start with https://"`.
- `load_config(path=None, *, text=None, environ=None) -> dict` (TOML; exactly one of path/text; environ defaults to os.environ).
  Returns a dict with ALL keys present:
  ```
  {"server":  {"host": "0.0.0.0", "port": 8090, "refresh_s": 10},
   "weather": None | {"name": str, "lat": float, "lon": float, "units": "metric"|"imperial"},
   "hosts":   [{"name", "address", "gpu": "none"|"local"|"agent", "agent_port": 9077}],
   "engines": [{"name", "kind": "vllm"|"llamacpp"|"ollama"|"seppia"|"openai", "url"}],      # url http(s)://, trailing "/" stripped
   "proxmox": None | {"url", "token_id", "token_secret", "verify_tls": True, "node": None|str},
   "services":[{"name", "group": "other", "check": "tcp"|"http", "host", "port", "url", "timeout_s": 3.0}]}
  ```
  TOML layout: `[server]`, `[weather]`, `[[hosts]]`, `[[engines]]`, `[proxmox]`, `[[services]]` (all optional; empty file is valid).
  Validation: names required + unique within hosts / engines / services; ports int 1–65535; weather lat −90..90, lon −180..180;
  tcp service needs host+port (url None), http service needs url (host/port None); proxmox url must start with https://;
  `token_secret = "env:NAME"` → read from environ, missing → `ConfigError("proxmox.token_secret: environment variable NAME is not set")`.
  Unknown keys → ConfigError naming them (catches typos). Invalid TOML → ConfigError starting with "toml:".
- `tokpaper.example.toml` at repo root: fully commented example using placeholder addresses (`192.0.2.x` / `gpu-box.local`) that
  `load_config` accepts.

## 2. `tokpaper/sources/gpu.py`
- `NVSMI_QUERY = "name,index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed"`
- `parse_nvidia_smi(text) -> list[GPU]` for `--format=csv,noheader,nounits` output. GPU =
  `{"name": "RTX 3090" (strip leading "NVIDIA " and "GeForce "), "index": int, "util_pct", "mem_used_mb", "mem_total_mb",
    "temp_c", "power_w", "power_limit_w", "fan_pct"}` (floats; `[N/A]`/`[Not Supported]`/blank → None). Skip malformed lines.
- `local_gpus(run=subprocess.run) -> list[GPU]` runs `["nvidia-smi", "--query-gpu=" + NVSMI_QUERY, "--format=csv,noheader,nounits"]`
  (timeout 5); any failure (missing binary, non-zero exit) → `[]`.

## 3. `tokpaper/sources/prom.py`
- `parse_prometheus(text) -> dict[str, list[tuple[dict, float]]]` — Prometheus text exposition: skips `#` lines and blanks;
  labels `{a="x",b="y, z \"q\""}` (escaped quotes, commas inside values); values incl. `NaN`, `+Inf`, `-Inf`, scientific; optional
  trailing timestamp ignored. Malformed lines skipped.
- `metric_sum(parsed, name, **labels) -> float | None` — sum of samples of `name` whose labels contain all given label=value;
  None if no sample matches.

## 4. `tokpaper/sources/llm.py` — Engine dict (same keys for every kind)
`{"name", "kind", "up": bool, "error": None|str, "model": None|str, "running": None|int, "waiting": None|int, "kv_pct": None|float,
  "prefix_hit_pct": None|float, "prompt_tokens_total": None|int, "gen_tokens_total": None|int, "tok_s": None|float,
  "avg_tok_s": None|float, "models": list}`
- `vllm_engine(name, metrics_text, prev=None, dt=None)`: model = first `model_name` label seen; running/waiting =
  `vllm:num_requests_running`/`_waiting`; kv_pct = `vllm:kv_cache_usage_perc`×100 (fallback `vllm:gpu_cache_usage_perc`);
  prefix_hit_pct = hits/queries×100 from `vllm:prefix_cache_hits_total`/`_queries_total` (None if queries == 0);
  totals from `vllm:prompt_tokens_total`, `vllm:generation_tokens_total`; avg_tok_s None; models [].
- `llamacpp_engine(name, metrics_text, prev=None, dt=None)`: running = `llamacpp:requests_processing`, waiting =
  `llamacpp:requests_deferred`, prompt/gen totals = `llamacpp:prompt_tokens_total` / `llamacpp:tokens_predicted_total`,
  avg_tok_s = `llamacpp:predicted_tokens_seconds`; model/kv/prefix None; models [].
- tok_s (both): `(gen_tokens_total − prev["gen_tokens_total"]) / dt` when prev given, dt > 0 and delta >= 0, else None
  (a counter reset → None).
- `ollama_engine(name, ps_json)`: models = `[{"name", "size_gb", "vram_gb"}]` from `/api/ps` (size, size_vram bytes → GB);
  model = first model's name or None; running = number of loaded models; everything else None.
- `seppia_engine(name, metrics_json)` (Seppia serves JSON at `GET <url>/metrics`): model = `engine.model`;
  running = 0 if `live.state` is "idle" (or missing) else 1; waiting = `live.queued`; tok_s = `live.tok_s` rounded to 1 decimal
  when running, 0.0 when idle; avg_tok_s = mean of `requests[*].decode_tok_s` (non-null), 1 decimal, None if none;
  prompt_tokens_total / gen_tokens_total = `totals.prompt_tokens` / `totals.output_tokens`; prefix_hit_pct =
  `totals.reused` / `totals.prompt_tokens` × 100, 1 decimal (None if prompt_tokens 0); kv_pct None; models []. Missing or
  wrong-typed fields → None (never raise; `{}` → up True, all None, running 0, tok_s 0.0).
- `openai_engine(name, models_json)` — any OpenAI-compatible server, `GET <url>/v1/models`: model = first `data[].id`
  (None if none); every number None; models [].
- `down_engine(name, kind, error)` → up False, error str, all numeric None, models [].
- Empty / garbage metrics text → engine with up True but all numbers None (never raise).

## 5. `tokpaper/sources/weather.py`
- `weather_url(lat, lon, units="metric") -> str` Open-Meteo forecast URL requesting exactly:
  `current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day`,
  `hourly=temperature_2m,precipitation_probability,weather_code,is_day`,
  `daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset`,
  `timezone=auto`, `forecast_days=7`; imperial adds `temperature_unit=fahrenheit&wind_speed_unit=mph`.
- `describe(code) -> str` WMO code → short English ("Clear", "Partly cloudy", "Fog", "Rain", "Snow", "Thunderstorm", …); any int
  0–99 returns a non-empty string; unknown → "Unknown".
- `parse_open_meteo(d) -> {"temp", "feels", "humidity", "wind", "code", "is_day": bool, "desc", "hourly": [...], "daily": [...]}`
  hourly = next 24 entries starting at the hour of `current.time` (`{"time": "HH:MM", "temp", "pop", "code", "is_day": bool|None}` — None when the hour has no is_day value);
  daily = 7 × `{"date": "YYYY-MM-DD", "code", "desc", "tmax", "tmin", "pop", "sunrise": "HH:MM", "sunset": "HH:MM"}`.
  Missing pieces → None / []. Never raises on `{}`.

- Hub: the snapshot's weather dict also carries `"name"` = the configured `weather.name` (the city the user picked).
- Screens (overview next-24h strip AND weather screen): each hour's icon is day/night from that hour's `is_day`; if it is None,
  derive it from the matching day's sunrise/sunset in `daily` (time ≥ sunrise and < sunset → day); if neither is known, assume
  day. Both the overview weather card and the weather screen show the city `name` (small, dim, e.g. next to "Clear"/"Now" or
  as the card title); no name → nothing shown.

## 6. `tokpaper/sources/proxmox.py`
- `parse_cluster_resources(items) -> {"nodes": [...], "guests": [...], "storage": [...], "counts": {"running", "stopped", "total"}}`
  input = the `data` list of `GET /api2/json/cluster/resources`.
  node `{"name", "status", "cpu_pct", "mem_used_gb", "mem_total_gb", "uptime_s"}`;
  guest `{"vmid": int, "name", "type": "vm"|"ct" (qemu→vm, lxc→ct), "node", "status", "cpu_pct", "mem_used_gb", "mem_total_gb", "uptime_s"}`
  sorted running first, then by vmid; templates (`template` == 1) excluded;
  storage `{"name", "node", "used_gb", "total_gb", "pct"}` for entries with maxdisk > 0, sorted by pct desc.
  cpu_pct = cpu×100. Other types ignored. counts over guests.
- `class ProxmoxClient(url, token_id, token_secret, verify_tls=True, fetch=None)`:
  `.headers()` → `{"Authorization": "PVEAPIToken=<token_id>=<token_secret>"}`;
  `.get(path)` → calls `fetch(full_url, headers)` with full_url = url + "/api2/json" + path, returns the response's `"data"`;
  default fetch = urllib + ssl (unverified context only when verify_tls False), timeout 8 s;
  `.snapshot()` → `parse_cluster_resources(self.get("/cluster/resources"))`.
  `__repr__` must NOT contain the secret.

## 7. `tokpaper/sources/services.py`
- `check_tcp(host, port, timeout=3.0, connect=socket.create_connection, clock=time.monotonic)` →
  `{"up": bool, "latency_ms": float|None, "error": None|str}` (closes the socket; exception → up False with error text).
- `check_http(url, timeout=3.0, opener=urllib.request.urlopen, clock=time.monotonic)` → same shape; up when HTTP status < 500
  (HTTPError with code < 500, e.g. 401, counts as up); 5xx / exception → down.
- `run_checks(services, tcp=check_tcp, http=check_http)` → list in config order of
  `{"name", "group", "check", "target": "host:port" | url, "up", "latency_ms", "error"}`.

## 8. `tokpaper/agent.py` — tiny per-host agent (`python -m tokpaper agent`)
- `parse_meminfo(text) -> {"mem_total_gb", "mem_used_gb", "mem_pct"}` (used = MemTotal − MemAvailable).
- `parse_loadavg(text) -> {"load1", "load5", "load15"}`; `parse_uptime(text) -> int seconds`.
- `disk_usage(mounts, statvfs=os.statvfs) -> [{"mount", "used_gb", "total_gb", "pct"}]` (skip mounts that raise).
- `collect(mounts=("/",), read=<reads a /proc file → str>, statvfs=os.statvfs, gpus=local_gpus) -> dict`
  `{"mem": {...}, "load": {...}, "uptime_s", "disks": [...], "gpus": [...]}` (each part None/[] on failure, never raises).
- `make_server(host, port, collect_fn) -> http.server.ThreadingHTTPServer`: `GET /stats` → 200 JSON of `collect_fn()`,
  `Cache-Control: no-store`; anything else 404. Read-only, no other endpoints.

## 9. `tokpaper/hub.py`
- `class Hub(config, *, fetch_text=None, fetch_json=None, clock=time.time, local_gpus=None, tcp=None, http=None, proxmox_fetch=None)`
  (defaults = real urllib/socket implementations; fetch_text(url) → str, fetch_json(url) → parsed JSON; both may raise).
- `snapshot() -> dict`:
  `{"ts": int(clock()), "hosts": [...], "engines": [...], "proxmox": None|dict, "services": [...], "weather": None|dict, "errors": {}}`
  * host: `{"name", "online": bool, "gpus": [...], "stats": None|dict}`; gpu "local" → local_gpus(); "agent" →
    fetch_json(f"http://{address}:{agent_port}/stats") → stats = the JSON, gpus = its "gpus"; "none" → online True, gpus [], stats None.
    Agent failure → online False, errors[f"host:{name}"] = message.
  * engines: vllm/llamacpp → fetch_text(url + "/metrics"); ollama → fetch_json(url + "/api/ps"). Failure → down_engine(...)
    and errors[f"engine:{name}"]. tok_s uses the previous snapshot's totals and the clock difference.
  * proxmox: when configured → ProxmoxClient(..., fetch=proxmox_fetch).snapshot(); failure → None + errors["proxmox"].
  * services: run_checks(config services, tcp, http).
  * weather: when configured → fetch_json(weather_url(...)) parsed; cached for 900 s of clock time; on failure keep the last good
    value (or None) + errors["weather"].
  * `snapshot()` NEVER raises.

## 10. `tokpaper/detect.py`
- `detect(hosts, *, probe=<tcp connect → bool>, fetch_text=..., fetch_json=...) -> {"engines": [...], "proxmox": [...], "agents": [...]}`
  For each listed host: port 8000, 8080, 8081, 5000, 30000 → if probe ok, GET `http://host:port/metrics`: contains `vllm:` →
  vllm, contains `llamacpp:` → llamacpp. Port 11434 → GET `/api/ps` JSON with a "models" key → ollama. Port 8006 open →
  proxmox url `https://host:8006`. Port 9077 open → agent. Engine entries `{"name": f"{kind}-{host}-{port}", "kind", "url"}`.
- `to_toml(found, hosts) -> str` — a config text that `load_config(text=...)` accepts (hosts with gpu "agent" if found as agent, else
  "none"; engines; a commented-out `[proxmox]` block with the url and placeholder token).

## 11. `tokpaper/__main__.py` CLI
- `python -m tokpaper check-config FILE` → exit 0 and a one-line summary (`OK: 2 hosts, 3 engines, proxmox, 4 services, weather`) or
  exit 2 with `ConfigError: <message>` on stderr.
- `python -m tokpaper detect HOST [HOST...]` → prints suggested TOML.
- `python -m tokpaper snapshot --config FILE` → prints one snapshot as JSON.
- `python -m tokpaper agent [--host 0.0.0.0] [--port 9077] [--mount / ...]` → runs the agent server.

## 12. Repo hygiene (judged)
README.md (what it is, quick start, config reference link to the example), LICENSE placeholder `LICENSE.TODO`, no personal data:
the strings checked by the judge must not appear anywhere outside `judge/`.

## Ownership (Phase 1)
| worker | files |
|---|---|
| parsers (Qwen) | sources/gpu.py, sources/prom.py, sources/llm.py, sources/weather.py |
| infra (Qwen)   | sources/proxmox.py, sources/services.py, agent.py |
| core (Claude)  | config.py, hub.py, detect.py, __main__.py, tokpaper/__init__.py, sources/__init__.py, tokpaper.example.toml, README.md, LICENSE.TODO |

---------------------------------------------------------------------------------------------------------------------------
# PHASE 2 — renderer, HTTP server, KOReader plugin

Goal: the snapshot (Phase 1) becomes beautiful PNG screens served over HTTP, and ONE KOReader plugin shows them full-screen on
Kindle, Kobo (B/W + Kaleido colour) and Android tablets. This is what people will screenshot and share: design quality matters.
Phase 1 code keeps working unchanged (all Phase 1 judge groups must still pass).
Dependency: **Pillow >= 10** for tokpaper/render and tokpaper/server.py only. Everything else stays stdlib.
Fonts: bundled in `tokpaper/fonts/` (IBM Plex Sans Light/Regular/SemiBold/Bold + OFL.txt, provided). Load them from the package
directory (`os.path.dirname(__file__)`-relative) — NEVER from system paths like /usr/share/fonts.

## 13. Themes — `tokpaper/render/theme.py`
- `THEMES = ("dark", "paper", "paper-color")`
  * dark: AMOLED — pure black #000 background, for phones/tablets (Android). RGB images.
  * paper: e-ink B/W (Kindle, Kobo B/W). White background, black text, mode **"L"** (8-bit grayscale) images. Big type, thick
    strokes (lines/bars ≥ 2 px at 1072 px wide), no gradients, no thin grey hairlines, at most ~4 grey levels for fills.
  * paper-color: Kaleido colour e-ink (Kobo Libra Colour/Clara Colour). Like paper (white bg, black text) but status/accents in
    strongly saturated colours (colour e-ink washes colours out). RGB images.
- `get_theme(name)` → object with colour attributes `bg, card, fg, dim, line, accent, ok, warn, bad` + `mode` ("RGB"|"L");
  unknown name → ValueError. `font(weight, px)` with weight in light|regular|semibold|bold (cached).

## 14. Renderer API — `tokpaper/render/__init__.py` (+ `render/kit.py`, `render/screens/<name>.py`)
- `SCREENS = ("overview", "clock", "gpus", "engines", "proxmox", "services", "weather")` (this order).
- `render(name, snapshot, *, w, h, theme="dark", now=None, shift=(0, 0), battery=None) -> PIL.Image.Image`
  * exact size (w, h); mode "L" for paper, "RGB" otherwise. Works for landscape AND portrait (layouts reflow:
    e.g. Kindle PW 1072×1448 portrait, Kobo Libra Colour 1264×1680 portrait, tablet 2560×1600 landscape, phone 1080×2400).
  * `now`: datetime (default datetime.now()) — screens show time from `now` only (never call the clock themselves → deterministic).
  * `shift=(dx, dy)`: burn-in protection — all content drawn offset by dx,dy pixels (background still covers the whole image).
  * `battery=(pct:int, charging:bool)|None` — the DEVICE's battery, shown small in the header when given.
  * unknown name → KeyError; unknown theme → ValueError. Any snapshot content (missing keys, None values, empty lists, `{}`)
    must render without raising — draw a clear empty state ("No GPUs configured", "Engine offline", "Proxmox unreachable", …).
  * Same arguments → identical pixels (no randomness).
- `available_screens(snapshot) -> list` in SCREENS order: overview and clock always; gpus if `hosts` non-empty; engines if `engines`
  non-empty; proxmox if `proxmox` is not None or "proxmox" in errors; services if `services` non-empty; weather if `weather` is
  not None or "weather" in errors.
- `to_png(img) -> bytes`.
- Common chrome on every screen (kit): header = screen title left, time "HH:MM" right (+ battery chip if given); footer = small
  "TokPaper" wordmark + data age ("updated 12 s ago" from now − snapshot ts; > 120 s → clear "STALE" warning) + error count if any.
- Everything sized from the image size (e.g. `u = min(w, h) / 100`) — never hard-coded pixel sizes. Text never overflows its
  card: shrink or ellipsize (kit provides a fit helper). Numbers use tabular-looking alignment where it matters.
- Screen content:
  * overview: the "glance" page — big clock + date, weather now (temp + desc + hi/lo) if available, and a status grid: each
    GPU (name, VRAM bar, temp), engines up/total + current total tok/s, Proxmox running/total guests, services up/total
    (down ones named), errors.
  * gpus: one card per GPU across all hosts (host name, GPU name, VRAM used/total bar + GB, util %, temp °C, power W/limit,
    fan %), offline host shown as an offline card. Host stats (RAM %, load, disk %) when the agent provides them.
  * engines: one card per engine: name, kind badge (vLLM / llama.cpp / Ollama), model, up/down, tok/s now (big),
    running/waiting, KV cache %, prefix-cache hit %, totals; Ollama shows its loaded models with VRAM. Down → error text.
  * proxmox: node(s) CPU/RAM bars, guests list/grid (name, vm/ct, status dot, cpu %, mem), storage bars sorted by %.
    Many guests must still fit (compact grid, ≥ 30 guests).
  * services: grouped by `group`, each with up/down mark, target, latency ms; down ones stand out. ≥ 40 services must fit.
  * clock: ONLY a very large time HH:MM centred with the full date under it (e.g. "Saturday, 26 December"). No header, no
    footer, no data, nothing else — a calm bedside/desk clock. Content block centred on the page (respecting shift).
  * clock colon blink (Android only, done ON the device): `clock_info(*, w, h, theme="dark", now=None, shift=(0, 0)) -> dict`
    exported from tokpaper/render/__init__.py → `{"colon_box": [x0, y0, x1, y1], "bg": "#rrggbb"}`: the integer pixel box that
    tightly contains the clock's colon (both dots, +2 px margin) in the image `render("clock", ..., same args)` produces, and the
    background colour there. Filling that box with `bg` must hide the colon and touch nothing else (no digit pixels inside).
  * weather: now (big temp, desc, feels, humidity, wind), next 24 h strip (temp + rain %), 7-day forecast rows with hi/lo
    and rain %, sunrise/sunset. Weather icons drawn with simple shapes (no icon fonts/emoji, no image files).

## 15. Demo data — `tokpaper/demo.py`
- `demo_snapshot(ts=1767000000) -> dict` — a realistic, generic Hub snapshot (same shape as `Hub.snapshot()`), no real
  names/IPs: ≥ 2 hosts with GPUs (e.g. "gpu-box" RTX 3090 + agent stats, "nas" RTX 3060), ≥ 1 host without GPU, engines of all
  three kinds (≥ 1 busy vLLM with tok_s, 1 llama.cpp, 1 Ollama with 2 models), proxmox with 1 node + ≥ 12 guests (mixed vm/ct,
  some stopped) + 3 storages, ≥ 8 services in ≥ 3 groups with ≥ 1 down, weather with 24 hourly + 7 daily, errors {} .
  Pure function of `ts` (deterministic).

## 16. HTTP server — `tokpaper/server.py`
- `class State(config=None, *, hub=None, snapshot_fn=None, refresh_s=10)` — holds the latest snapshot. `snapshot_fn` (callable
  → dict) wins over `hub.snapshot`; `refresh()` takes one snapshot (never raises; keeps the last good one on failure);
  `start()` refreshes now and then every refresh_s in a daemon thread; `.snapshot` property.
- `make_server(host, port, state, *, clock=time.time, now_fn=datetime.now) -> ThreadingHTTPServer` endpoints (GET only):
  * `/health` → 200 "ok"
  * `/api/screens.json` → `{"screens": available_screens(snapshot), "refresh_s": state.refresh_s, "version": tokpaper.__version__}`
  * `/api/snapshot.json` → the snapshot JSON
  * `/api/clock.json?w=&h=&theme=&shift=` → `clock_info(...)` JSON with exactly the same param rules/validation and the same
    now/shift as `/screen/clock.png` (400 on bad params).
  * `/screen/<name>.png?w=&h=&theme=&shift=&bat=&chg=` → PNG (Content-Type image/png). w,h required ints 200–4096;
    theme default "dark" (must be in THEMES); shift: missing → (0,0), "dx,dy" ints in −40..40, or "auto" → derived from
    clock(): `m = int(clock() // 60)`, `dx = ((m % 9) % 3 - 1) * s`, `dy = ((m % 9) // 3 - 1) * s` with `s = max(2, min(w, h) // 200)`;
    bat int 0–100 optional, chg "0"/"1" (default 0). Bad param → 400 text/plain naming the param; unknown screen → 404.
  * render exception → 500 text, server keeps running. Anything else → 404.
  * EVERY response has `Cache-Control: no-store`. No request logging of query strings to stderr spam (quiet log).
- `tokpaper.__version__ = "0.2.0"` (set in tokpaper/__init__.py).
- CLI additions in `tokpaper/__main__.py` (keep existing commands working):
  * `python -m tokpaper serve (--config FILE | --demo) [--host 0.0.0.0] [--port N]` (port default: config server.port, demo 8090)
  * `python -m tokpaper render SCREEN (--config FILE | --demo) --w W --h H [--theme T] [--out FILE.png]` (default out
    `<screen>.png`) — writes one PNG (used for README previews).

## 17. KOReader plugin — `plugin/tokpaper.koplugin/` (`_meta.lua`, `main.lua`, optional extra .lua files)
Target: KOReader (LuaJIT) on Kindle, Kobo, Android. Must not crash the reader — wrap network/render work in pcall.
- Menu under the main menu's Tools section: "TokPaper" → Start dashboard · Server address… (InputDialog, stored in
  `G_reader_settings` key `tokpaper_server_url`, e.g. `http://192.0.2.10:8090`) · Theme (auto / dark / paper / paper-color;
  key `tokpaper_theme`) · Auto-rotate (off / 30 s / 60 s / 2 min / 5 min; key `tokpaper_rotate_s`) · Full e-ink refresh every
  N updates (key `tokpaper_full_refresh_every`, default 10).
- Auto theme: Android → dark; colour e-ink (`Device:hasColorScreen()`) → paper-color; otherwise paper.
- Start: fetch `/api/screens.json`, then show a full-screen widget with `/screen/<name>.png?w=<Screen width>&h=<height>&theme=
  &shift=auto&bat=&chg=` (battery from the power device when available). Downloads with KOReader's socket.http + ltn12 and short
  timeouts (socketutil); image shown via ImageWidget (file in KOReader's cache dir) — no os.execute / io.popen anywhere.
- Re-fetch the current screen every `refresh_s` (from screens.json; min 10 s on e-ink devices: if not Android use max(refresh_s, 60)
  to save battery/ghosting). Auto-rotate advances screens. Tap right third → next, left third → previous, middle → close.
  Swipe left/right also next/prev. Respect device rotation (use current Screen width/height; re-fetch on rotation).
- Clock colon blink: on Android only, while the clock screen is shown, fetch `/api/clock.json` with the same w/h/theme/shift as
  the image, then every 0.5 s alternately paint the colon box with `bg` and restore it from the shown image (blit only that
  region + setDirty "fast" for that region). Stop the blink timer when leaving the clock screen, on close and on suspend.
- E-ink: normal updates with a partial/"ui" refresh, a "full" refresh every N updates; Android always fast.
- Keep the device awake while the dashboard is open and restore normal behaviour on close (UIManager:preventStandby/
  allowStandby, and prevent the AutoSuspend plugin from suspending while open if possible). On suspend: stop timers; on resume:
  re-fetch. On network failure: keep showing the last image and show a small, non-blocking notice; retry on the next tick.
- Close cleans up everything (unschedule all timers).
- Robustness (learned on a real tablet):
  * every settings change is written to disk immediately (`G_reader_settings:saveSetting` + `G_reader_settings:flush()`), so a
    crash/force-stop never loses them;
  * Server address… : before saving, test the address with GET `<url>/health` (short timeout). If it doesn't answer "ok",
    show a clear message ("No TokPaper server at …") and do NOT replace the previous working address (offer "Save anyway");
  * Orientation (menu; key `tokpaper_orientation`: auto / landscape / portrait, default auto): when the dashboard starts with
    landscape/portrait, rotate the screen to it (KOReader screen rotation API, verify against source) and restore the previous
    rotation when the dashboard closes;
  * Start automatically when KOReader opens (checkbox; key `tokpaper_autostart`, default false): when on, the dashboard opens
    by itself a few seconds after KOReader starts (only if a server address is set).
- `_meta.lua`: name "tokpaper", fullname "TokPaper", description one line.

## 18. Phase 2 ownership
| worker | files |
|---|---|
| kit (Claude)      | tokpaper/render/__init__.py, render/theme.py, render/kit.py, render/screens/__init__.py, render/screens/overview.py |
| screens-a (Qwen)  | render/screens/proxmox.py, render/screens/services.py |
| screens-b (Claude)| render/screens/gpus.py, render/screens/engines.py, render/screens/weather.py |
| server (Qwen)     | tokpaper/server.py, tokpaper/demo.py, tokpaper/__main__.py (additions), tokpaper/__init__.py (__version__) |
| plugin (Claude)   | plugin/tokpaper.koplugin/* |

---
# PHASE 3 — Setup (no hand-edited TOML)

Goal: a new user installs TokPaper, opens `http://<server>:<port>/setup` in a phone/desktop browser, scans their network, ticks
what to show, types a city, picks screens, clicks Save — the dashboard updates live. The TOML file still exists for power users.
Stdlib only (plus Pillow already used). `__version__` → "0.3.0".

## 19. Config additions (`tokpaper/config.py`)
- `[server]` gains `screens` (optional list of screen names from SCREENS, unique, ≥1; default None = automatic) and
  `setup_pin` (optional string of 4–12 digits; default None). Returned dict: `"server": {"host", "port", "refresh_s",
  "screens": None|list, "setup_pin": None|str}`. Unknown screen name → `ConfigError("server.screens: unknown screen 'x'")`.
- `config_to_toml(cfg) -> str` — serialises a config dict (the shape load_config returns) back to TOML such that
  `load_config(text=config_to_toml(c)) == c` for every valid config (strings escaped correctly: quotes, backslashes, unicode,
  newlines). Omits None values and empty lists/sections. For proxmox, if `cfg["proxmox"]` has key `"token_secret_ref"`
  (e.g. "env:PVE_SECRET") that is written instead of the secret value (see §21 masking).
- load_config keeps the raw `token_secret` string when it starts with "env:" in `proxmox["token_secret_ref"]` (None otherwise),
  so the round trip never writes a resolved secret over an env reference.

## 20. Scanner (`tokpaper/setup.py`, new)
- `class ScanError(ValueError)`.
- `expand_targets(text) -> list[str]` — text = comma/space/newline separated items; each item an IPv4 address, a CIDR, or a
  hostname (letters/digits/dots/hyphens, ≤ 253 chars). Rules (SAFETY, judged): CIDR prefix must be ≥ /22 (≤ 1024 addresses)
  else `ScanError("<item>: too big, use /22 or smaller")`; every IP / CIDR must lie entirely inside 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 or 127.0.0.0/8 (IPv4 only) else `ScanError("<item>: not a private address")`; hostnames must resolve (via the injectable `resolve` callable, default socket.getaddrinfo IPv4) ONLY to addresses in those same private ranges, else `ScanError("<item>: not a private address")` (unresolvable → `ScanError("<item>: cannot resolve")`); signature `expand_targets(text, *, resolve=None)`; network/broadcast addresses excluded for CIDRs; result de-duplicated, order
  kept, total ≤ 1024 else ScanError("too many targets"). Empty → ScanError("nothing to scan").
- `scan(targets, *, probe=None, fetch_text=None, fetch_json=None, workers=64, timeout=0.6) -> dict` — probes every (target, port) pair concurrently (not port-by-port per host) so a quiet /24 takes a few seconds; then runs `detect()`-style
  probing of every target IN PARALLEL (ThreadPoolExecutor, `workers`), port probe with `timeout`. Returns
  `{"hosts": [{"address", "agent": bool, "gpus": [names] }], "engines": [{"name","kind","url","model"}], "proxmox": [url]}`.
  Engines: ports 8000, 8080, 8081, 5000, 30000, 11434 as in detect, PLUS: `/metrics` JSON with an "engine" object →
  kind "seppia"; else if `GET /v1/models` returns JSON with a "data" list → kind "openai". model = first model id/name
  when cheaply known, else None. Agent hosts (port 9077 `/stats` JSON) included in hosts with their GPU names. Only hosts
  where something was found are returned. Never raises for unreachable hosts.
- `detect()` in detect.py gains the same seppia/openai detection (keep its existing signature + outputs for old kinds).
- `geocode(query, *, fetch_json=None) -> list[{"name","country","admin1","lat","lon"}]` (≤ 5) via
  `https://geocoding-api.open-meteo.com/v1/search?name=<urlencoded>&count=5&language=en&format=json`; failures → [].

## 21. Server additions (`tokpaper/server.py`)
- `State.reconfigure(cfg)` — swap in a new config: new `Hub(cfg)` (unless the State was built with snapshot_fn), new
  refresh_s, refresh immediately. Thread keeps running.
- `make_server(host, port, state, *, clock=..., now_fn=..., config_path=None, setup_pin=None, scanner=None, geocoder=None)`.
  scanner defaults to `setup.scan`, geocoder to `setup.geocode` (injectable for tests).
  * `GET /setup` → 200 text/html; the setup page (§22). Served even without a pin (page asks for it).
  * `GET /api/config.json` → current config JSON with secrets MASKED: proxmox token_secret → "********" (and
    token_secret_ref kept); setup_pin never included (key removed).
  * `GET /api/setup/geocode?q=` → geocoder(q) JSON list; q required (400).
  * POST endpoints (JSON body ≤ 256 KB, `Content-Type: application/json` required → else 415) — ALL require header
    `X-TokPaper-Pin: <setup_pin>`; missing/wrong → 403 `{"error": "pin"}`; if setup_pin is None (setup disabled) → 403
    `{"error": "setup disabled"}`. Constant-time compare (hmac.compare_digest). 5 wrong pins in a row → 429 for 60 s.
    - `POST /api/setup/scan` body `{"targets": "..."}` → `scanner(expand_targets(targets))` JSON; ScanError → 400
      `{"error": msg}`.
    - `POST /api/setup/save` body = config dict (same shape as /api/config.json). If proxmox.token_secret == "********",
      keep the current secret/ref. Validate via `load_config(text=config_to_toml(body))`; ConfigError → 400 `{"error": msg}` and
      the file is untouched. Valid → write config_path atomically (temp file + os.replace, mode 0600, previous file copied to
      `<path>.bak`), `state.reconfigure(new)`, 200 `{"ok": true, "screens": available screens}`. config_path None → 409.
  * `/api/screens.json` honours `server.screens`: if set, the listed screens in that order, but only those
    `available_screens()` would allow, plus "overview"/"clock" if listed; if that leaves nothing → automatic list.
  * Every response still `Cache-Control: no-store`; HTML/JSON responses also `X-Content-Type-Options: nosniff`.
- CLI `serve`: `--config FILE` may point to a file that does not exist yet → start with an empty config and create it on first
  Save. Setup pin: config `server.setup_pin` if set, else a random 6-digit pin generated at start (secrets module), printed
  once: `TokPaper running: http://<host>:<port>/  ·  setup: http://<host>:<port>/setup  ·  setup PIN 123456`.
  `--no-setup` → setup_pin None (setup disabled). `--demo` → setup disabled.

## 22. Setup page (`tokpaper/web/setup.html`, served by the server; packaged with the package)
- ONE self-contained HTML file (inline CSS+JS, no external URLs of any kind, no CDN, no fonts from the web), ≤ 80 KB, works on
  a phone (360 px wide) and desktop, light + dark (prefers-color-scheme), accessible labels.
- Flow: PIN prompt (kept in sessionStorage) → sections:
  1. **Scan** — text box, empty, with placeholder "192.168.1.0/24 or 192.168.1.10, gpu-box.local";
     button "Scan" → results list with checkboxes (engines with kind badge + model, agent hosts with GPU names, Proxmox); "Add
     selected" merges into the config below (no duplicates by url/address).
  2. **Hosts & GPUs**, **AI engines**, **Services** (tcp host:port or http url, group), **Proxmox** (url, token id, secret
     field shows "********" when set), **Weather** (city search via geocode → pick one; units metric/imperial).
  3. **Screens** — the SCREENS list as toggles with up/down ordering (or "Automatic").
  4. **Save** → POST /api/setup/save; show the server's error message next to the right section on 400; success toast.
- Plain, calm design matching the dashboard (dark #000/#111 cards, accent #4cc0ff), IBM-Plex-like system font stack.
- No secrets in localStorage; the PIN only in sessionStorage.

## 23. Phase 3 ownership
| worker | files |
|---|---|
| core (Claude)  | tokpaper/config.py (§19), tokpaper/setup.py (§20), tokpaper/detect.py (seppia/openai) |
| server (Claude)| tokpaper/server.py (§21), tokpaper/__main__.py, tokpaper/__init__.py, packaging of tokpaper/web/ |
| web (Claude)   | tokpaper/web/setup.html (§22) |

## 24. Auto-discovery (Phase 3b) — no typing the server address on an e-reader
- `tokpaper/discovery.py` (stdlib): `DISCOVERY_PORT = 48090`, `PROBE = b"TOKPAPER_DISCOVER v1"`.
  * `class Responder(http_port, *, name=None, bind_host="0.0.0.0", port=DISCOVERY_PORT, clock=time.monotonic)` — UDP socket
    (SO_REUSEADDR) bound to (bind_host, port); `start()` serves in a daemon thread, `stop()` closes; `.port` = actual bound port
    (port 0 allowed for tests). On a datagram EXACTLY equal to PROBE (surrounding whitespace allowed) reply, to the sender's
    address only, with compact JSON `{"tokpaper": 1, "name": <name or socket.gethostname()>, "port": http_port,
    "version": tokpaper.__version__}` (≤ 300 bytes). Anything else → no reply. Rate limit: at most 10 replies per second in total
    (excess probes ignored) — no amplification. Never raises in the loop.
  * `discover(timeout=2.0, *, port=DISCOVERY_PORT, targets=("255.255.255.255",), tries=3) -> list[{"name","host","port",
    "version","url"}]` — reference client (used by tests and a future CLI): broadcast PROBE `tries` times spread over the
    timeout, collect replies; host = the REPLY'S SOURCE IP (never trust an address inside the payload); url =
    `http://<host>:<port>`; dedupe by url; ignore malformed replies.
- `serve` starts a Responder for its HTTP port unless `--no-discovery` (also off with `--demo`? no — demo keeps discovery on).
  If the UDP port is busy, print one warning line and keep serving HTTP.
- Plugin (§17 additions): menu item "Find server automatically" + automatic run when the dashboard is started with no server
  address set. Using KOReader's luasocket (`require("socket").udp()`), `setoption("broadcast", true)`, send PROBE to
  255.255.255.255:48090 three times over ~2 s, read replies with a short `settimeout`, parse JSON, host = sender IP from
  `receivefrom()`. 0 found → explain ("No TokPaper server answered — is it running on this Wi-Fi?") and open the manual address
  dialog; 1 found → ConfirmBox "Found TokPaper on <name> (<host>:<port>). Use it?"; several → a list to pick from. The chosen
  url is checked with GET /health and saved+flushed like a manually typed one. All inside pcall; closes the socket always.

## 25. Smart home — Home Assistant (Phase 3c)
Works with ANY brand Home Assistant supports (Tuya/Smart Life, Hue, Kasa, Nest, Zigbee…). Read-only.

### Config `[homeassistant]` (config.py)
`url` (http/https, required, trailing "/" stripped), `token` (required; "env:NAME" supported exactly like proxmox.token_secret →
resolved value in `token`, raw ref in `token_ref`, else token_ref None), `verify_tls` (default True), `entities` (optional list of
entity_id strings = whitelist; default None = automatic). Returned dict key `"homeassistant": None | {"url","token","token_ref","control","protect","readonly",
"verify_tls","entities"}`. Errors start with `homeassistant.<key>:`. config_to_toml round-trips it (writes token_ref, never the
resolved env value). Server /api/config.json masks `token` as "********" (like proxmox); save keeps the existing token when
"********" comes back.

### Source `tokpaper/sources/homeassistant.py`
- `AREA_TEMPLATE` — a Jinja template string for `POST <url>/api/template` that renders one line per entity:
  `entity_id<TAB>area name or empty`, e.g. `{% for s in states %}{{ s.entity_id }}\t{{ area_name(s.entity_id) or '' }}\n{% endfor %}`.
- `parse_areas(text) -> dict[entity_id, area|None]` (blank area → None; malformed lines skipped; never raises).
- `ha_summary(states, areas=None, entities=None) -> {"items": [...], "areas": [...], "totals": {...}}` (never raises on garbage):
  * item = `{"entity_id","name","domain","kind","state","value","unit","area","available"}`; name = attributes.friendly_name or
    entity_id; area from `areas` (None if unknown); available = state not in ("unavailable","unknown").
  * kinds: `light.*` → "light" (state "on"/"off"/…); `switch.*` → "plug" if attributes.device_class == "outlet" or the name/
    entity_id contains "plug", "outlet" or "socket" (case-insensitive), else "switch"; `sensor.*` only with device_class
    temperature → "temperature", humidity → "humidity", power → "power" (value in W: kW ×1000, mW ÷1000, 1 decimal),
    energy → "energy" (value in kWh: Wh ÷1000, MWh ×1000, 2 decimals); `binary_sensor.*` door/window/garage_door/opening →
    "door" with state "open"/"closed" (on/off), motion/occupancy/presence → "motion" with state "detected"/"clear";
    `lock.*` → "lock"; `climate.*` → "climate" (value = attributes.current_temperature, unit "°C"/"°F" unknown → None,
    state = attributes.hvac_action or state); `fan.*` → "fan"; `cover.*` → "cover". EVERYTHING ELSE IGNORED (sun, person,
    zone, update, battery/signal sensors, automations, …). value = float(state) for numeric kinds when available else None;
    unit = attributes.unit_of_measurement (normalised "W"/"kWh" for power/energy).
  * `entities` given → only those entity_ids (any of the kinds above), in that order; otherwise items sorted by
    (area is None, area, KIND_ORDER index, name.lower()) with KIND_ORDER = ("climate","temperature","humidity","light","plug",
    "switch","power","energy","door","lock","motion","fan","cover").
  * areas = sorted unique non-None areas of the items.
  * totals = `{"lights_on", "lights_total", "plugs_on", "plugs_total", "switches_on", "switches_total", "power_w" (sum of available power items,
    1 decimal; None if there are none), "energy_kwh" (sum of available energy items, 2 dec; None if none), "doors_open",
    "unlocked", "motion", "unavailable", "count"}`.
- Hub: when configured, `snapshot["home"]` = ha_summary(...) using an injectable `ha_fetch(url, token, verify_tls) ->
  (states_json, areas_text_or_None)` (Hub kwarg; default: urllib GET `<url>/api/states` + POST `<url>/api/template` with
  `Authorization: Bearer <token>`, JSON body, timeout 5 s; areas failure → None, states failure → error). Not configured →
  `snapshot["home"] = None`. Failure → `home` None and `errors["homeassistant"]` = short message (never the token).
- Scanner (§20): port 8123 or 80 → `GET http://host[:8123]/manifest.json` (8123 preferred; url has no port for 80) JSON whose "name" contains "Home Assistant" → scan result key
  `"homeassistant": [url]` (always present, [] when none). The setup page offers it with a token field + a one-line how-to.

### Screen `home` (render/screens/home.py; SCREENS = (... "services", "home", "weather"))
- available_screens: "home" when snapshot["home"] is not None or "homeassistant" in errors.
- Layout (all sizes, all themes, landscape + portrait): header "Home" + clock; a stat strip (Lights "1/3 on", Plugs "2 on",
  Power "422 W" big when known, Inside temp = first temperature item with an area, Doors/locks "all closed"/"1 open" (bad colour
  when open/unlocked)); then one card per area (area-less items in a card "Other") listing items as rows: icon/dot + name +
  value ("on"/"off", "312 W", "21.4°", "closed"/"open", "locked"/"unlocked", "detected"/"clear", climate "20.5° → 21°
  heating"); on = accent/warm, off = dim, unavailable = dim + "offline". Fit by budget: never overlap/clip; overflow → "+N more"
  per card or "+N more rooms". No items → a friendly centred message "No devices yet — add them in Home Assistant".
  Error (home None + error) → the standard error state.
- Demo snapshot gets a "home" with ≥ 14 items in ≥ 4 areas incl. ≥ 3 plugs with power sensors and a climate.
- Overview unchanged.

## 26. Smart home control — tap to toggle (Phase 3d)
On/off ONLY, for lights, plugs and switches. Locks, doors, covers, climate, fans: never controllable.

- Config: `[homeassistant] control` bool, default **False** (product default = read-only). config_to_toml round-trips it;
  /api/config.json shows it; setup.html: checkbox "Allow turning lights & plugs on/off from the e-reader" (contains "control").
- `sources/homeassistant.toggle_target(home, entity_id) -> (domain, service)`: service = "turn_off" when the item's state is "on", else "turn_on" (explicit, idempotent — never "toggle", so a duplicate request can not flip it back). Raises ValueError unless entity_id is an item in
  `home["items"]` with kind in ("light","plug","switch"), available True, and domain (prefix before ".") in ("light","switch").
- Hub: kwarg `ha_call(url, token, verify_tls, domain, service, data) -> any` (default urllib POST
  `<url>/api/services/<domain>/<service>` JSON body, Bearer token, timeout 5 s). `Hub.ha_service(domain, service, entity_id)`
  calls it with data `{"entity_id": entity_id}`; raises RuntimeError with the token scrubbed on failure; raises RuntimeError
  "homeassistant not configured" when not configured.
- Render: `render.home_hits(snapshot, *, w, h, theme="dark", now=None, shift=(0,0)) -> list of {"entity_id","kind","box":[x0,y0,x1,y1]}`
  — one box per DRAWN row of an available light/plug/switch item on the "home" screen, exact pixel box of that row (full row
  width, row height) in the same coordinates as render("home", ...) with the same args. Rows hidden by "+N more" get no box.
  Boxes never overlap; [] when home is None/empty.
- Server:
  * `GET /api/home/hits.json?w&h&theme&shift` (same params/validation as /screen/<name>.png, shift=auto same rule) → JSON list.
  * `POST /api/home/toggle` body `{"entity_id": "..."}` (≤ 4 KB): 415 unless Content-Type application/json; 403 unless header
    `X-TokPaper: 1` (blocks browser CSRF — no CORS headers ever); 403 when control is not enabled; 400 when toggle_target
    refuses; 429 when > 4 toggles in the last 1 s (checked first); 409 when the SAME entity was toggled < 3 s ago (HA not
    called); 502 on HA failure (body never contains the token). Success: calls hub.ha_service(domain, service, entity_id) with
    (domain, service) from toggle_target, then IMMEDIATELY patch the current snapshot's "home" with
    `sources.homeassistant.with_state(home, entity_id, "on"|"off")` and respond 200 `{"ok": true, "entity_id": ...}` (no
    synchronous full refresh — the response must not wait for hosts/engines/weather; a background refresh may be kicked).
    The expected state is held as an override for 15 s: every snapshot taken in that window gets with_state(...) applied for
    that entity unless HA already reports it; after 15 s HA's state wins.
- `sources/homeassistant.with_state(home, entity_id, state) -> new home dict` (deep copy; the item's state replaced; totals
  recomputed exactly as ha_summary would; unknown entity / None home → returned unchanged).
- Plugin (Home screen only): fetch `/api/home/hits.json` with the same w/h/theme/shift as the image; a tap inside a box → POST
  `/api/home/toggle` with headers Content-Type application/json + `X-TokPaper: 1`, then re-fetch the screen at once (no page
  change); taps outside boxes keep the normal page-flip behaviour. On error show a short InfoMessage (≤ 2 s). Immediate
  feedback: invert (or outline) the tapped box at once before the request; ignore further taps on Home for 2 s after a toggle;
  409 = silently ignore.

## 27. Guarded devices — "ask first" and "display-only" (Phase 3e)
- Config `[homeassistant]`: `protect` = list of entity_id strings (default []) → "ask first"; `readonly` = list (default []) →
  never controllable. Each must be a list of strings, else ConfigError starting `homeassistant.protect:` /
  `homeassistant.readonly:`. An id in both lists counts as readonly. config_to_toml round-trips both; /api/config.json shows
  them; save accepts them.
- Every home item gets key `"guard"`: ha_summary sets None; the Hub then sets "readonly" / "confirm" from config (readonly wins).
  with_state keeps guard.
- Render: guarded rows (guard not None) show a small lock glyph before the value (all themes, readable on paper).
  `home_hits` returns NO box for guard == "readonly"; every hit gets `"confirm": bool` (True when guard == "confirm") and
  `"name"` (item name) and `"action"` ("turn_off" when state "on" else "turn_on").
- Server toggle: guard readonly → 403 `{"ok":false,"readonly":true}`; guard confirm and body lacks `"confirm": true` → 428
  `{"ok":false,"confirm_required":true,"name":...}` (HA not called, does NOT start the 3 s same-entity timer); with
  `"confirm": true` → normal path.
- Plugin: a hit with confirm=true → KOReader ConfirmBox "Turn OFF <name>?" / "Turn ON <name>?" (ok_text "Turn off"/"Turn on",
  cancel_text "Cancel"); only on OK POST with `"confirm": true`. A 428 response also opens that dialog. No inversion/lockout
  until confirmed.
- setup.html Smart home card: two fields "Ask before switching" and "Never switch (display only)" (comma-separated entity ids;
  the page should offer the current home devices as tick-boxes if /api/snapshot.json has "home" items). Page must contain
  "protect" and "readonly".

## 28. Home stat strip: Switches tile
totals gains "switches_total" (count of kind "switch"). The Home stat strip shows a "SWITCHES" tile ("<on>/<total> on",
same style as Lights) whenever switches_total > 0, placed right after Plugs (before Power).

## §29 Rename to TokPaper (2026-12-27)
The product is now **TokPaper** ("Your homelab and local AI, on any e-reader"). Clean rename of the previous name, no back-compat shims (pre-release):
- Python package is `tokpaper/`; run with `python -m tokpaper`; `tokpaper.__version__` is **0.5.0**.
- Config: default path `~/.config/tokpaper/tokpaper.toml`; example file `tokpaper.example.toml`; every doc/help string updated.
- Env vars are `TOKPAPER_*`. HTTP headers `X-TokPaper`, `X-TokPaper-Pin`.
- Plugin dir `plugin/tokpaper.koplugin`; `_meta.lua` name/fullname "TokPaper"; settings keys `tokpaper_*`; menu text, logs, discovery strings say TokPaper. Discovery port/protocol unchanged except names.
- Rendered branding: footer wordmark "TokPaper" (same icon, same layout/box sizes, hit boxes do not move).
- Setup page title/headings, `systemd` unit examples (`tokpaper.service`), README/docs all say TokPaper.

## §30 Seppia ≥ 0.8.6 (2026-12-27)
Seppia 0.8.6 changed `/metrics` to Prometheus text; the JSON status moved to `/v1/stats` (sample: `judge/fixtures/seppia086_v1_stats.json`, `judge/fixtures/seppia086_metrics.txt`).
- Hub, kind `seppia`: fetch `/v1/stats` first; if that is not a JSON object, fall back to `/metrics` JSON (≤ 0.8.4). Never raises; a failure is an `errors["engine:<name>"]` entry as today.
- `llm.seppia_engine(name, stats)` accepts BOTH shapes and returns the same engine dict keys as today:
  - new shape (has top-level `queue` or `last_request`): model = `model`; running = `queue.running`; waiting = `queue.waiting`; tok_s = `live.decode_tok_s` rounded 1 dp when running > 0, else 0.0; avg_tok_s = `last_request.decode_tok_s` rounded 1 dp (None if absent); anything missing → same defaults as the old shape.
  - old shape: unchanged behaviour.
- Garbage (non-dict, wrong types) → base dict, never raises.

## §31 Rename to TokPaper (2026-12-27, final name; previous name dropped)
Same rules as §29, new name **TokPaper** ("Your homelab and local AI, on any e-reader"): package `tokpaper/`, `python -m tokpaper`, version **0.5.0**, config `~/.config/tokpaper/tokpaper.toml` + `tokpaper.example.toml`, env `TOKPAPER_*`, headers `X-TokPaper` / `X-TokPaper-Pin`, plugin `plugin/tokpaper.koplugin` with settings keys `tokpaper_*`, footer wordmark "TokPaper", unit `tokpaper.service`, private-words file `~/.tokpaper-private.txt`. Old-name greps over the project (excluding team/, preview/) return nothing; §29/§30/§31 headings may say "Rename to TokPaper".

## §32 Orientation must follow the real screen shape (2026-12-27)
Observed on the Tab (Android, portrait-native): autostart rotates to landscape, then ~0.4 s later Android puts the activity back to REVERSE_PORTRAIT while KOReader's `Screen:getRotationMode()` still reports the wanted mode — so `enforceRotation` returned early forever and the dashboard stayed portrait.
- "Correct orientation" now means: wanted "landscape" ⇔ `Screen:getWidth() > Screen:getHeight()`; wanted "portrait" ⇔ width < height. Mode number alone is not trusted.
- If the shape is wrong: call `setRotation(want)`; if the shape is still wrong right after, force it with `Screen:setRotationMode(want)` even when `getRotationMode()` already equals `want` (on Android this re-requests the activity orientation). Keep the at-most-once-per-2-s guard.
- After the autostart open, re-check at 1.5 s AND 5 s (KOReader's own startup can rotate late).
- No behaviour change when orientation is "auto".

## Backlog (manager notes)
- §32 BUG still open: on the Tab (Android, KOReader v2026.07.1) setting orientation "landscape" makes the plugin's own setRotation(DEVICE_ROTATED_COUNTER_CLOCKWISE) land in REVERSE_PORTRAIT ~3 s after autostart, while KOReader had already started in landscape (closed_rotation_mode=3, input_ignore_gsensor=true). Workaround live on the Tab: tokpaper_orientation = "auto". Proper fix needs on-device logging of Screen:getRotationMode()/getWidth() before/after setRotation, and Android mode mapping research.

## §33 Launch polish v1 (2026-12-27) — license AGPL-3.0-or-later, home github.com/raman164/tokpaper, site tokpaper.com
### A. Packaging (worker "pack")
- `pyproject.toml` (PEP 621, setuptools): name `tokpaper`, dynamic version from `tokpaper.__version__`, `requires-python = ">=3.11"`, dependency `Pillow>=10`, license `AGPL-3.0-or-later` + `LICENSE` file, readme README.md, urls Homepage https://tokpaper.com + Source https://github.com/raman164/tokpaper, console script `tokpaper = tokpaper.__main__:main` (add a `main()` if missing; `python -m tokpaper` must keep working), package data: fonts (*.ttf, OFL.txt) and web files. `pip install .` into a fresh venv then `tokpaper render overview --demo --out x.png` must work from any cwd.
- `Dockerfile`: `python:3.12-slim` (pin by tag), installs the package (no dev tools left), runs as non-root uid 10001, `EXPOSE 8098/tcp 48090/udp`, `VOLUME /config`, `CMD ["tokpaper","serve","--config","/config/tokpaper.toml","--port","8098"]`, HEALTHCHECK hitting `/health` with python (no curl). No secrets baked in.
- `compose.yaml`: one service `tokpaper`, `network_mode: host` (LAN discovery needs it; comment why), `./config:/config`, `restart: unless-stopped`.
- `scripts/make-dist.sh`: builds `dist/tokpaper-plugin-<version>.zip` containing a top-level `tokpaper.koplugin/` (only main.lua, _meta.lua, LICENSE copy) and `dist/tokpaper-<version>.tar.gz` sdist (via `python3 -m build` if available, else skip with a message). Idempotent, `set -euo pipefail`.
- SPDX header `SPDX-License-Identifier: AGPL-3.0-or-later` + `Copyright (C) 2026 TokPaper contributors` at the top of every .py, .lua, .sh and the setup.html (as an HTML comment). Delete `LICENSE.TODO`. Add `NOTICE.md`: fonts = IBM Plex Sans under SIL OFL 1.1 (tokpaper/fonts/OFL.txt); KOReader is AGPL-3.0.
### B. Server name (worker "core")
- Config `[server] name` (optional string, 1–40 printable chars, trimmed; error prefix `server.name:`), default = `socket.gethostname()`. Used in the discovery reply and sent by `/health` as the `X-TokPaper-Name` header (body stays `ok`) and by `/api/screens.json` as `"server_name"`. Example config documents it (`name = "homelab"`), config round-trip keeps it, setup page shows/edits it under Server.
### C. README (worker "docs", after A+B land)
- Rewrite README.md for launch: one-line pitch "TokPaper — your homelab and local AI, on any e-reader."; 3 hero images from `docs/img/` (manager provides; use the real demo-data screenshots already in docs/img/: tab-overview.png, tab-engines.png, home.png (Android tablet, colour) and kobo-colour.png (Kobo Libra Colour, e-ink); add a note that the colon blinks only on colour/Android screens); features list; supported devices (KOReader on Kindle/Kobo/PocketBook/Android); Quick start (Docker compose / pipx / from source); plugin install per device in 3 steps; first-run setup page + PIN; configuration reference table (every section/key from tokpaper.example.toml); screens list; security notes (LAN-only, PIN, tokens never leave the server, display-only/ask-first guards); troubleshooting; license AGPL-3.0. No personal data: no real IPs (use 192.0.2.x / homelab.local), no names, no hostnames from the author's network.

## §34 Discovery on Kobo (LuaSocket 3.1, 2026-12-27)
On Kobo, `socket.udp()` is created lazily, so `setoption("broadcast", true)` fails ("setsockopt failed") and broadcast sendto → "permission denied"; discovery found nothing. Verified fix on the device: create with `(socket.udp4 or socket.udp)()`, then `udp:setsockname("0.0.0.0", 0)` BEFORE `setoption("broadcast", true)`. `discoverServers()` must do exactly that (pcall-guarded as today); behaviour on Android/Kindle unchanged.

## §35 Plugin robustness (2026-12-27)
- If a screen request returns HTTP 400/404 (screen no longer offered by the server), the plugin re-fetches `/api/screens.json`, adopts the new list, clamps `idx`, and shows the next valid screen — never an "unreachable" notice for this case.
- Orientation diagnostics: every time the plugin requests a rotation, and on each `update`, log at info level one line `TokPaper: rotation want=<w> mode=<Screen:getRotationMode()> size=<w>x<h>` (only when it changed since the last log line) — so the open Tab bug can be diagnosed from logcat.

## §36 Orientation: the real screen shape is the only truth (2026-12-27, replaces §32 logic)
Evidence (Galaxy Tab, KOReader v2026.07.1, logcat): with the screen ALREADY landscape (2560x1600) `Screen:getRotationMode()` reported 0 on some starts and 3 on others. With orientation "landscape" the old code saw mode 0 ≠ 3 and called setRotation(3) → Android went REVERSE_PORTRAIT. Mode numbers do not map to shapes reliably on Android; only width/height do.
- `shapeOk()` stays the test (landscape ⇔ w > h, portrait ⇔ w < h, auto ⇔ always true).
- `DashView:init` and `enforceRotation`: if `shapeOk()` → do NOTHING (no setRotation, no Screen:setRotationMode, `saved_rotation` stays nil, gsensor untouched). A mode-number mismatch alone never triggers a rotation.
- Only when the shape is wrong: remember `saved_rotation` (first time only), disable the g-sensor as today, and rotate by 90° RELATIVE to the current mode: candidates `(cur+3)%4` then `(cur+1)%4` (both flip the shape on any device). Apply the first via `setRotation`; re-check the shape 1.5 s later (Android applies rotation asynchronously); if still wrong apply the second candidate; after both, stop trying for this open (log `TokPaper: rotation gave up`). Each attempt is logged with logRotation.
- Remove the §32 "force Screen:setRotationMode(want) even if mode already equals want" step. Keep the 2-s anti-fight guard for later re-checks (e.g. after onSetRotationMode), and the 1.5 s / 5 s post-open re-checks — they also only act when the shape is wrong.
- On close: restore `saved_rotation` only if this open actually rotated; then restore the g-sensor setting as today.
- No behaviour change for "auto".

## §37 Browser viewer `/view` — iPad, iPhone, any browser (2026-12-27)
KOReader does not exist on iOS. The server already renders PNGs, so a tiny same-origin web page turns any browser into a TokPaper display.
### Server (tokpaper/server.py)
- `GET /view` → 200 `text/html; charset=utf-8`, body = packaged `tokpaper/web/view.html` (package data like setup.html). Headers: `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`. Served even when setup is disabled / in --demo.
- `GET /view/icon.png` → 200 `image/png`, 180×180 RGB, drawn with Pillow (black rounded square + the TokPaper glyph/wordmark idea in accent #4cc0ff), deterministic. Used as apple-touch-icon.
- `GET /view/manifest.json` → 200 `application/manifest+json` (or application/json): `{"name":"TokPaper","short_name":"TokPaper","start_url":"/view","display":"standalone","background_color":"#000000","theme_color":"#000000","icons":[{"src":"/view/icon.png","sizes":"180x180","type":"image/png"}]}`.
### Page (tokpaper/web/view.html) — ONE self-contained file, inline CSS+JS, NO external URLs (no http:// or https:// anywhere), ≤ 40 KB, SPDX header comment.
- Head: viewport `width=device-width, initial-scale=1, viewport-fit=cover, user-scalable=no`; `apple-mobile-web-app-capable` yes; `mobile-web-app-capable` yes; `apple-mobile-web-app-status-bar-style` black-translucent; theme-color #000; `<link rel="apple-touch-icon" href="/view/icon.png">`; `<link rel="manifest" href="/view/manifest.json">`; title "TokPaper".
- Full-viewport black page, one `<img>` filling it (object-fit: contain), no scrolling, no text selection / callouts, honours safe-area insets.
- Size: w = round(innerWidth × devicePixelRatio), h likewise; if either > 4096 scale both down proportionally; clamp to ≥ 200. Theme from `?theme=` (dark|paper|paper-color, default dark), remembered in localStorage (try/catch).
- Load `/api/screens.json` → screens + refresh_s; show `/screen/<name>.png?w&h&theme&shift=auto` with a cache-busting `&t=`; double-buffer (load into a new Image, swap on load) so there is never a blank/flicker. Refresh every max(refresh_s,10) s; pause while `document.hidden`, refresh immediately when visible again.
- Navigation: tap right third → next, left third → previous, middle third → toggle a small overlay (screen name, theme buttons, Fullscreen button when `requestFullscreen` exists, hint "Share → Add to Home Screen" on iOS); swipe left/right; keyboard ←/→. Start screen from `?screen=` if valid. Remember index in sessionStorage.
- On resize/orientationchange (debounced 300 ms) re-request at the new size.
- Screen Wake Lock: `navigator.wakeLock.request("screen")` when available, re-acquire on visibilitychange; ignore errors.
- Errors: keep the last image, show a small unobtrusive "offline" badge, retry next tick. A 400/404 for a screen → reload `/api/screens.json`, clamp index.
- Home tap-to-toggle: on the "home" screen fetch `/api/home/hits.json` with the same w/h/theme/shift; map a tap from CSS px to image px (account for object-fit letterboxing); a tap inside a box → (if hit.confirm: an in-page confirm dialog "Turn OFF <name>?"/"Turn ON <name>?", not window.confirm) → `fetch('/api/home/toggle', {method:'POST', headers:{'Content-Type':'application/json','X-TokPaper':'1'}, body: JSON.stringify({entity_id, confirm?})})`; 428 → show the dialog; 409 silently ignored; other errors → short toast; then reload the image at once. Taps outside boxes keep page-flip behaviour. Ignore further Home taps for 2 s after a toggle.
### Docs
- README: new section "Any browser: iPad, iPhone, old laptops" — open `http://<server>:8098/view`, Safari → Share → Add to Home Screen; `?theme=` / `?screen=`; note it's LAN-only like the rest. Add `/view` to the screens/feature bullets where it fits. Keep all README privacy rules (no real IPs, 192.0.2.x only).
- docs/index.html: add "iPad & any browser" to the Supported devices table.

## §38 /view: clock colon blink (2026-12-27)
- view.html: while the current screen is "clock", fetch `/api/clock.json` with the SAME w/h/theme/shift params used for the image request (shift=auto) right after each clock image is shown; place an absolutely-positioned div over `colon_box` (image px → CSS px using the same object-fit: contain mapping as the hit boxes, including the reqW/imgW rescale), background = the returned `bg`; toggle its visibility every 500 ms (visible = colon hidden). Hide the div and stop the timer when leaving the clock screen, when the image is reloaded until the new clock.json arrives, while document.hidden, and on resize. Never cover anything when clock.json fails.
- README "Any browser" section: one line "On the clock screen the colon blinks, like on Android."
