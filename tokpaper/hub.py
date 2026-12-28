# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""The Hub merges every collector (GPUs, hosts, LLM engines, Proxmox, services, weather) into one snapshot dict."""

from __future__ import annotations

import json
import time
import ssl
import urllib.request

from .sources import homeassistant, llm, weather
from .sources.gpu import local_gpus as _local_gpus
from .sources.proxmox import ProxmoxClient
from .sources.services import check_http, check_tcp, run_checks

WEATHER_TTL_S = 900
WEATHER_RETRY_S = 60
HTTP_TIMEOUT_S = 5


def _urlopen_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "tokpaper"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as resp:  # noqa: S310 - http(s) URLs from the user's config
        return resp.read().decode("utf-8", errors="replace")


def _urlopen_json(url: str):
    return json.loads(_urlopen_text(url))


def _ha_fetch(url: str, token: str, verify_tls: bool):
    """Default Home Assistant fetch: (states JSON, area text or None). Needs a long-lived access token."""
    ctx = None if verify_tls or not url.startswith("https://") else ssl._create_unverified_context()  # noqa: S323
    auth = {"Authorization": f"Bearer {token}", "User-Agent": "tokpaper"}
    req = urllib.request.Request(url + "/api/states", headers=auth)
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S, context=ctx) as resp:  # noqa: S310
        states = json.loads(resp.read(8 << 20).decode("utf-8", errors="replace"))
    areas = None
    try:
        body = json.dumps({"template": homeassistant.AREA_TEMPLATE}).encode()
        req = urllib.request.Request(url + "/api/template", data=body, method="POST",
                                     headers={**auth, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S, context=ctx) as resp:  # noqa: S310
            areas = resp.read(4 << 20).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - areas are optional
        pass
    return states, areas


def _ha_call(url: str, token: str, verify_tls: bool, domain: str, service: str, data: dict):
    """Default Home Assistant service call: POST <url>/api/services/<domain>/<service>."""
    ctx = None if verify_tls or not url.startswith("https://") else ssl._create_unverified_context()  # noqa: S323
    req = urllib.request.Request(f"{url}/api/services/{domain}/{service}", data=json.dumps(data).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "tokpaper",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S, context=ctx) as resp:  # noqa: S310
        return json.loads(resp.read(1 << 20).decode("utf-8", errors="replace") or "null")


def plug_watts(state) -> float | None:
    """Watts from a Home Assistant power sensor state (W or kW); None when unknown/unavailable."""
    if not isinstance(state, dict):
        return None
    try:
        v = float(state.get("state"))
    except (TypeError, ValueError):
        return None
    if v != v or v < 0 or v == float("inf"):
        return None
    unit = str((state.get("attributes") or {}).get("unit_of_measurement") or "W").strip()
    return round(v * 1000.0 if unit == "kW" else v, 1)


def _msg(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:200]


class Hub:
    """Collects one snapshot per call to `snapshot()`; all I/O is injectable for tests."""

    def __init__(self, config, *, fetch_text=None, fetch_json=None, clock=time.time, local_gpus=None,
                 tcp=None, http=None, proxmox_fetch=None, ha_fetch=None, ha_call=None, cams=None, doors=None):
        self.config = config
        self.fetch_text = fetch_text or _urlopen_text
        self.fetch_json = fetch_json or _urlopen_json
        self.clock = clock
        self.local_gpus = local_gpus or _local_gpus
        self.tcp = tcp or check_tcp
        self.http = http or check_http
        self.proxmox_fetch = proxmox_fetch
        self.ha_fetch = ha_fetch or _ha_fetch
        self.ha_call = ha_call or _ha_call
        self.cams = cams
        self.doors = doors
        self._frontdoor = None
        self._prev_engines: dict = {}
        self._prev_ts: float | None = None
        self._weather = None
        self._weather_at: float | None = None
        self._weather_ok = False

    # -- parts ---------------------------------------------------------------------------------
    def _host(self, h: dict, errors: dict) -> dict:
        name = h["name"]
        try:
            if h["gpu"] == "local":
                return {"name": name, "online": True, "gpus": list(self.local_gpus()), "stats": None}
            if h["gpu"] == "agent":
                stats = self.fetch_json(f"http://{h['address']}:{h['agent_port']}/stats")
                if not isinstance(stats, dict):
                    raise ValueError("agent returned unexpected data")
                return {"name": name, "online": True, "gpus": stats.get("gpus") or [], "stats": stats}
            return {"name": name, "online": True, "gpus": [], "stats": None}
        except Exception as exc:  # noqa: BLE001 - a snapshot never raises
            errors[f"host:{name}"] = _msg(exc)
            return {"name": name, "online": False, "gpus": [], "stats": None}

    def _engine(self, e: dict, now: float, errors: dict) -> dict:
        name, kind, url = e["name"], e["kind"], e["url"]
        prev = self._prev_engines.get(name)
        dt = None if self._prev_ts is None else now - self._prev_ts
        try:
            if kind == "ollama":
                return llm.ollama_engine(name, self.fetch_json(url + "/api/ps"))
            if kind == "seppia":
                stats = None
                try:
                    stats = self.fetch_json(url + "/v1/stats")
                except Exception:  # noqa: BLE001 - fall back to legacy /metrics
                    stats = None
                if not isinstance(stats, dict):
                    stats = self.fetch_json(url + "/metrics")
                return llm.seppia_engine(name, stats)
            if kind == "openai":
                return llm.openai_engine(name, self.fetch_json(url + "/v1/models"))
            text = self.fetch_text(url + "/metrics")
            fn = llm.vllm_engine if kind == "vllm" else llm.llamacpp_engine
            return fn(name, text, prev, dt)
        except Exception as exc:  # noqa: BLE001
            errors[f"engine:{name}"] = _msg(exc)
            return llm.down_engine(name, kind, _msg(exc))

    def _proxmox(self, errors: dict):
        p = self.config.get("proxmox")
        if not p:
            return None
        try:
            client = ProxmoxClient(p["url"], p["token_id"], p["token_secret"], verify_tls=p["verify_tls"],
                                   fetch=self.proxmox_fetch)
            return client.snapshot()
        except Exception as exc:  # noqa: BLE001
            errors["proxmox"] = _msg(exc)
            return None

    def _services(self, errors: dict) -> list:
        svcs = self.config.get("services") or []
        try:
            return run_checks(svcs, tcp=self.tcp, http=self.http)
        except Exception as exc:  # noqa: BLE001
            errors["services"] = _msg(exc)
            return [{"name": s["name"], "group": s["group"], "check": s["check"],
                     "target": f"{s['host']}:{s['port']}" if s["check"] == "tcp" else s["url"],
                     "up": False, "latency_ms": None, "error": _msg(exc)} for s in svcs]

    def _weather_part(self, now: float, errors: dict):
        w = self.config.get("weather")
        if not w:
            return None
        ttl = WEATHER_TTL_S if self._weather_ok else WEATHER_RETRY_S
        if self._weather_at is None or now - self._weather_at >= ttl or now < self._weather_at:
            self._weather_at = now
            try:
                data = self.fetch_json(weather.weather_url(w["lat"], w["lon"], w["units"]))
                self._weather = weather.parse_open_meteo(data)
                self._weather["name"] = w.get("name")
                self._weather_ok = True
            except Exception as exc:  # noqa: BLE001
                self._weather_ok = False
                errors["weather"] = _msg(exc)
        elif not self._weather_ok:
            errors["weather"] = "last weather fetch failed; retrying shortly"
        return self._weather

    def _home(self, errors: dict):
        ha = self.config.get("homeassistant")
        if not ha:
            return None
        try:
            states, areas = self.ha_fetch(ha["url"], ha["token"], ha.get("verify_tls", True))
            self._ha_states = {s.get("entity_id"): s for s in states if isinstance(s, dict)} if isinstance(states, list) else {}
            home = homeassistant.ha_summary(states, homeassistant.parse_areas(areas), ha.get("entities"))
            self._security = homeassistant.security_summary(states)
            if self._security is not None and self.cams is not None:
                cams = self._security["cameras"]
                self.cams.request([dict(c, active=bool(c.get("active"))) for c in cams if not c.get("no_still")],
                                  ha["url"], ha["token"],
                                  ha.get("verify_tls", True))
                for c in cams:
                    got = self.cams.get(c.get("entity_id")) if c.get("entity_id") else None
                    c["image_ts"] = got[1] if got else None
            self._frontdoor = self._front_door(ha)
            if self._security is not None and not ha.get("entities"):
                # room-less doors/motion live on the security screen; keep the home screen for devices
                kept = [i for i in home["items"] if i.get("area") or i.get("kind") not in ("door", "motion")]
                if len(kept) != len(home["items"]):
                    home = dict(home, items=kept, totals=homeassistant._totals(kept),
                                areas=sorted({i["area"] for i in kept if i["area"]}))
            hide = set(ha.get("hide") or ())
            if hide:
                kept = [i for i in home["items"] if i["entity_id"] not in hide]
                if len(kept) != len(home["items"]):
                    home = dict(home, items=kept, totals=homeassistant._totals(kept),
                                areas=sorted({i["area"] for i in kept if i["area"]}))
            readonly, protect = set(ha.get("readonly") or ()), set(ha.get("protect") or ())
            for item in home["items"]:
                item["guard"] = "readonly" if item["entity_id"] in readonly else "confirm" if item["entity_id"] in protect else None
            return home
        except Exception as exc:  # noqa: BLE001
            msg = _msg(exc)
            for secret in (ha.get("token"),):
                if secret:
                    msg = msg.replace(secret, "***")
            errors["homeassistant"] = msg
            self._security = None
            self._frontdoor = None
            self._ha_states = {}
            return None

    def _front_door(self, ha):
        """The first doorbell, merged with its recent event clips (rings / people / motion)."""
        sec = self._security
        bells = (sec or {}).get("doorbells") or []
        if not bells:
            return None
        b = bells[0]
        name = b.get("name")
        events, photo = [], None
        if self.doors is not None:
            latest = max([t for t in (b.get("last_ts"), b.get("last_event_ts")) if t] or [0]) or None
            self.doors.request(ha["url"], ha["token"], ha.get("verify_tls", True), latest)
            events = [{"ts": e.get("ts"), "kinds": list(e.get("kinds") or [])} for e in self.doors.events(name)]
            photo = self.doors.image(name)
        rings = [e["ts"] for e in events if e.get("ts") and "ring" in e["kinds"]]
        return {"name": name, "available": b.get("available", True),
                "last_ring_ts": max([t for t in [b.get("last_ts")] + rings if t] or [0]) or None,
                "last_event": b.get("last_event"), "last_event_ts": b.get("last_event_ts"),
                "events": events,
                "photo_ts": photo[1] if photo else None, "photo_kinds": list(photo[2]) if photo else [],
                "live": bool(ha.get("live_view"))}

    def ha_service(self, domain: str, service: str, entity_id: str):
        """Call a Home Assistant service on one entity; raises RuntimeError (token scrubbed) on failure."""
        ha = self.config.get("homeassistant")
        if not ha:
            raise RuntimeError("homeassistant not configured")
        try:
            return self.ha_call(ha["url"], ha["token"], ha.get("verify_tls", True), domain, service,
                                {"entity_id": entity_id})
        except Exception as exc:  # noqa: BLE001
            msg = _msg(exc)
            if ha.get("token"):
                msg = msg.replace(ha["token"], "***")
            raise RuntimeError(msg) from None

    def _attach_plugs(self, hosts: list) -> None:
        """Add `wall_w` (watts at the wall, from a smart plug) and `plug` ("on"/"off"/None) to configured hosts."""
        states = getattr(self, "_ha_states", None) or {}
        by_name = {h["name"]: h for h in self.config.get("hosts", [])}
        for host in hosts:
            cfg = by_name.get(host.get("name")) or {}
            if not (cfg.get("power_entity") or cfg.get("switch_entity")):
                continue
            host["wall_w"] = plug_watts(states.get(cfg.get("power_entity"))) if cfg.get("power_entity") else None
            sw = states.get(cfg.get("switch_entity")) if cfg.get("switch_entity") else None
            host["plug"] = sw.get("state") if isinstance(sw, dict) and sw.get("state") in ("on", "off") else None

    # -- public --------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        """Collect everything once. Never raises: failures become entries in `errors`."""
        errors: dict = {}
        try:
            now = float(self.clock())
        except Exception:  # noqa: BLE001
            now = time.time()
        snap = {"ts": int(now), "hosts": [], "engines": [], "proxmox": None, "services": [], "weather": None, "home": None,
                "security": None, "frontdoor": None, "errors": errors}
        for key, fn in (("hosts", lambda: [self._host(h, errors) for h in self.config.get("hosts", [])]),
                        ("engines", lambda: [self._engine(e, now, errors) for e in self.config.get("engines", [])]),
                        ("proxmox", lambda: self._proxmox(errors)),
                        ("services", lambda: self._services(errors)),
                        ("weather", lambda: self._weather_part(now, errors)),
                        ("home", lambda: self._home(errors)),
                        ("security", lambda: getattr(self, "_security", None) if self.config.get("homeassistant") else None),
                        ("frontdoor", lambda: self._frontdoor if self.config.get("homeassistant") else None)):
            try:
                snap[key] = fn()
            except Exception as exc:  # noqa: BLE001
                errors[key] = _msg(exc)
        try:
            self._attach_plugs(snap["hosts"])
        except Exception as exc:  # noqa: BLE001
            errors["plugs"] = _msg(exc)
        self._prev_engines = {e["name"]: e for e in snap["engines"]}
        self._prev_ts = now
        return snap
