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
- `class ConfigError(ValueError)`; message starts with the key path, e.g. `"engines[1].kind: must be one of vllm, llamacpp, ollama"`,
  `"hosts[0].name: required"`, `"hosts[1].name: duplicate 'gpu-box'"`, `"proxmox.url: must start with https://"`.
- `load_config(path=None, *, text=None, environ=None) -> dict` (TOML; exactly one of path/text; environ defaults to os.environ).
  Returns a dict with ALL keys present:
  ```
  {"server":  {"host": "0.0.0.0", "port": 8090, "refresh_s": 10},
   "weather": None | {"name": str, "lat": float, "lon": float, "units": "metric"|"imperial"},
   "hosts":   [{"name", "address", "gpu": "none"|"local"|"agent", "agent_port": 9077}],
   "engines": [{"name", "kind": "vllm"|"llamacpp"|"ollama", "url"}],      # url http(s)://, trailing "/" stripped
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
- `down_engine(name, kind, error)` → up False, error str, all numeric None, models [].
- Empty / garbage metrics text → engine with up True but all numbers None (never raise).

## 5. `tokpaper/sources/weather.py`
- `weather_url(lat, lon, units="metric") -> str` Open-Meteo forecast URL requesting exactly:
  `current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day`,
  `hourly=temperature_2m,precipitation_probability,weather_code`,
  `daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset`,
  `timezone=auto`, `forecast_days=7`; imperial adds `temperature_unit=fahrenheit&wind_speed_unit=mph`.
- `describe(code) -> str` WMO code → short English ("Clear", "Partly cloudy", "Fog", "Rain", "Snow", "Thunderstorm", …); any int
  0–99 returns a non-empty string; unknown → "Unknown".
- `parse_open_meteo(d) -> {"temp", "feels", "humidity", "wind", "code", "is_day": bool, "desc", "hourly": [...], "daily": [...]}`
  hourly = next 24 entries starting at the hour of `current.time` (`{"time": "HH:MM", "temp", "pop", "code"}`);
  daily = 7 × `{"date": "YYYY-MM-DD", "code", "desc", "tmax", "tmin", "pop", "sunrise": "HH:MM", "sunset": "HH:MM"}`.
  Missing pieces → None / []. Never raises on `{}`.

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
