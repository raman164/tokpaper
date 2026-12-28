# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Realistic, generic demo snapshot for TokPaper (no real names, no real IPs; placeholder 192.0.2.x only)."""

from __future__ import annotations

import copy

from .sources.homeassistant import ha_summary, security_summary

_DEMO: dict = {}


def _gpu(index: int, name: str, util: float, used_mb: int, total_mb: int, temp: float, power: float,
         limit: float, fan: float) -> dict:
    return {
        "name": name, "index": index, "util_pct": util, "mem_used_mb": used_mb, "mem_total_mb": total_mb,
        "temp_c": temp, "power_w": power, "power_limit_w": limit, "fan_pct": fan,
    }


def _ent(eid, state, name, area, **attrs):
    return ({"entity_id": eid, "state": state, "attributes": dict(friendly_name=name, **attrs)}, (eid, area))


def _home() -> dict:
    """Demo smart-home summary, built through ha_summary so the shape always matches the real thing."""
    rows = [
        _ent("light.office_ceiling", "on", "Office ceiling", "Office"),
        _ent("light.desk_lamp", "off", "Desk lamp", "Office"),
        _ent("sensor.office_temperature", "21.4", "Office temperature", "Office", unit_of_measurement="°C", device_class="temperature"),
        _ent("switch.rig_plug", "on", "Rig plug", "Office"),
        _ent("sensor.rig_plug_power", "312.4", "Rig power", "Office", unit_of_measurement="W", device_class="power"),
        _ent("switch.nas_plug", "on", "NAS plug", "Server closet"),
        _ent("sensor.nas_plug_power", "96.8", "NAS power", "Server closet", unit_of_measurement="W", device_class="power"),
        _ent("switch.server_plug", "on", "Server plug", "Server closet"),
        _ent("sensor.server_plug_power", "0.145", "Server power", "Server closet", unit_of_measurement="kW", device_class="power"),
        _ent("sensor.closet_temperature", "27.9", "Closet temperature", "Server closet", unit_of_measurement="°C", device_class="temperature"),
        _ent("climate.thermostat", "heat", "Thermostat", "Living room", current_temperature=20.5, temperature=21, hvac_action="heating"),
        _ent("light.living_lamp", "on", "Living room lamp", "Living room"),
        _ent("light.kitchen_ceiling", "off", "Kitchen ceiling", "Kitchen"),
        _ent("sensor.kitchen_humidity", "46", "Kitchen humidity", "Kitchen", unit_of_measurement="%", device_class="humidity"),
        _ent("binary_sensor.front_door", "off", "Front door", "Hallway", device_class="door"),
        _ent("lock.front_door", "locked", "Front door lock", "Hallway"),
        _ent("binary_sensor.hall_motion", "off", "Hall motion", "Hallway", device_class="motion"),
        _ent("sensor.outdoor_temp", "-3.5", "Outdoor temperature", None, unit_of_measurement="°C", device_class="temperature"),
    ]
    return ha_summary([r[0] for r in rows], {k: v for k, v in (r[1] for r in rows)})


_T0 = 1767000000


def _security() -> dict:
    """Demo security view (display-only), built through security_summary; times relative to _T0."""
    from datetime import datetime, timezone

    def iso(ago):
        return datetime.fromtimestamp(_T0 - ago, timezone.utc).isoformat()

    def b(eid, state, name, dc, ago):
        return {"entity_id": eid, "state": state, "last_changed": iso(ago),
                "attributes": {"friendly_name": name, "device_class": dc}}
    states = [
        {"entity_id": "alarm_control_panel.house", "state": "armed_home", "last_changed": iso(2 * 3600),
         "attributes": {"friendly_name": "House"}},
        b("binary_sensor.front_door", "off", "Front door", "door", 25 * 60),
        b("binary_sensor.back_door", "off", "Back door", "door", 3 * 3600),
        b("binary_sensor.garage_door", "on", "Garage door", "garage_door", 4 * 60),
        b("binary_sensor.patio_window", "off", "Patio window", "window", 9 * 3600),
        b("binary_sensor.hall_motion", "on", "Hall motion", "motion", 30),
        b("binary_sensor.basement_motion", "off", "Basement motion", "motion", 50 * 60),
        b("binary_sensor.kitchen_smoke", "off", "Kitchen smoke", "smoke", 6 * 86400),
        b("binary_sensor.laundry_leak", "off", "Laundry leak", "moisture", 6 * 86400),
        {"entity_id": "camera.driveway", "state": "idle", "attributes": {"friendly_name": "Driveway"}},
        {"entity_id": "camera.backyard", "state": "idle", "attributes": {"friendly_name": "Backyard"}},
        b("binary_sensor.driveway_person_detected", "off", "Driveway person detected", "motion", 12 * 60),
        b("binary_sensor.driveway_vehicle_detected", "off", "Driveway vehicle detected", "motion", 70 * 60),
        b("binary_sensor.backyard_animal_detected", "off", "Backyard animal detected", "motion", 3 * 3600),
        {"entity_id": "event.front_doorbell", "state": iso(40 * 60),
         "attributes": {"friendly_name": "Front doorbell", "device_class": "doorbell"}},
    ]
    return security_summary(states)


def _build() -> dict:
    gpus_a = [_gpu(0, "RTX 3090", 42.0, 18200, 24576, 61.0, 220.5, 280.0, 55.0)]
    gpus_b = [_gpu(0, "RTX 3060", 12.0, 4100, 12288, 44.0, 65.0, 170.0, 30.0)]

    stats_a = {
        "mem": {"mem_total_gb": 62.8, "mem_used_gb": 38.2, "mem_pct": 60.8},
        "load": {"load1": 2.1, "load5": 1.8, "load15": 1.5},
        "uptime_s": 864000,
        "cpu_temp_c": 52.0,
        "disks": [
            {"mount": "/", "used_gb": 120.4, "total_gb": 465.8, "pct": 25.8},
            {"mount": "/data", "used_gb": 3200.1, "total_gb": 8192.0, "pct": 39.1},
        ],
        "gpus": gpus_a,
    }

    hosts = [
        {"name": "gpu-box", "online": True, "gpus": gpus_a, "stats": stats_a, "wall_w": 412.6, "plug": "on"},
        {"name": "nas", "online": True, "gpus": gpus_b, "stats": None},
        {"name": "edge-box", "online": True, "gpus": [], "stats": None},
    ]

    engines = [
        {
            "name": "main", "kind": "vllm", "up": True, "error": None,
            "model": "llama3-70b-instruct", "running": 3, "waiting": 1, "kv_pct": 34.2, "prefix_hit_pct": 67.5,
            "prompt_tokens_total": 1245678, "gen_tokens_total": 892345, "tok_s": 94.3, "avg_tok_s": None, "models": [],
        },
        {
            "name": "coder", "kind": "llamacpp", "up": True, "error": None,
            "model": None, "running": 1, "waiting": 0, "kv_pct": None, "prefix_hit_pct": None,
            "prompt_tokens_total": 345678, "gen_tokens_total": 123456, "tok_s": 42.1, "avg_tok_s": 38.5, "models": [],
        },
        {
            "name": "spare", "kind": "ollama", "up": True, "error": None,
            "model": "mistral:7b", "running": 2, "waiting": None, "kv_pct": None, "prefix_hit_pct": None,
            "prompt_tokens_total": None, "gen_tokens_total": None, "tok_s": None, "avg_tok_s": None,
            "models": [
                {"name": "mistral:7b", "size_gb": 4.1, "vram_gb": 4.1},
                {"name": "llama2:13b", "size_gb": 7.9, "vram_gb": 0.0},
            ],
        },
    ]

    guests = []
    for i in range(12):
        running = i < 9
        guests.append({
            "vmid": 100 + i, "name": "guest-%02d" % i, "type": "ct" if i % 2 == 0 else "vm", "node": "pve-node",
            "status": "running" if running else "stopped",
            "cpu_pct": round(5.0 + i * 1.5, 1) if running else 0.0,
            "mem_used_gb": round(2.0 + i * 0.5, 1) if running else 0.0,
            "mem_total_gb": 8.0,
            "uptime_s": 86400 * (i + 1) if running else 0,
        })
    guests.sort(key=lambda g: (0 if g["status"] == "running" else 1, g["vmid"]))

    storage = [
        {"name": "ssd-pool", "node": "pve-node", "used_gb": 850.2, "total_gb": 1800.0, "pct": 47.2},
        {"name": "hdd-backup", "node": "pve-node", "used_gb": 8200.0, "total_gb": 16000.0, "pct": 51.3},
        {"name": "archive", "node": "pve-node", "used_gb": 14500.0, "total_gb": 24000.0, "pct": 60.4},
    ]
    storage.sort(key=lambda s: s["pct"], reverse=True)

    proxmox = {
        "nodes": [
            {
                "name": "pve-node", "status": "online", "cpu_pct": 22.5,
                "mem_used_gb": 48.2, "mem_total_gb": 128.0, "uptime_s": 2592000,
            },
        ],
        "guests": guests,
        "storage": storage,
        "counts": {
            "running": sum(1 for g in guests if g["status"] == "running"),
            "stopped": sum(1 for g in guests if g["status"] != "running"),
            "total": len(guests),
        },
    }

    services = [
        {"name": "ssh", "group": "infra", "check": "tcp", "target": "192.0.2.2:22", "up": True, "latency_ms": 1.2, "error": None},
        {"name": "prometheus", "group": "infra", "check": "http", "target": "http://192.0.2.3:9090", "up": True, "latency_ms": 5.4, "error": None},
        {"name": "grafana", "group": "infra", "check": "http", "target": "http://192.0.2.3:3000", "up": True, "latency_ms": 8.1, "error": None},
        {"name": "photos", "group": "media", "check": "http", "target": "http://192.0.2.4:2283", "up": True, "latency_ms": 12.3, "error": None},
        {"name": "jellyfin", "group": "media", "check": "http", "target": "http://192.0.2.4:8096", "up": False, "latency_ms": None, "error": "connection refused"},
        {"name": "wiki", "group": "media", "check": "http", "target": "http://192.0.2.4:8920", "up": True, "latency_ms": 6.7, "error": None},
        {"name": "notes", "group": "home", "check": "http", "target": "http://192.0.2.5:8080", "up": True, "latency_ms": 3.5, "error": None},
        {"name": "vault", "group": "home", "check": "tcp", "target": "192.0.2.5:8200", "up": True, "latency_ms": 2.1, "error": None},
    ]

    hourly = []
    for h in range(24):
        hourly.append({
            "time": "%02d:00" % h,
            "temp": round(4.0 + 3.0 * (1 + ((h * 7 + 3) % 11) / 5.0) - 2.0, 1),
            "pop": int((h * 13 + 7) % 40),
            "code": [0, 1, 2, 3, 61, 63][h % 6],
        })

    daily = []
    for d in range(7):
        daily.append({
            "date": "2026-01-%02d" % (1 + d),
            "code": [0, 1, 2, 3, 61, 63, 1][d],
            "desc": "Clear" if d == 0 else ("Mostly clear" if d == 1 else ("Partly cloudy" if d == 2 else ("Overcast" if d == 3 else ("Light rain" if d == 4 else ("Rain" if d == 5 else "Mostly clear"))))),
            "tmax": round(5.0 + d * 0.8, 1),
            "tmin": round(-1.0 + d * 0.5, 1),
            "pop": int((d * 17 + 5) % 60),
            "sunrise": "07:%02d" % (40 + d),
            "sunset": "16:%02d" % (30 + d * 2),
        })

    weather = {
        "temp": 6.2, "feels": 3.1, "humidity": 78, "wind": 12.4, "code": 1, "is_day": False, "desc": "Mostly clear",
        "hourly": hourly,
        "daily": daily,
    }

    home = _home()

    return {
        "ts": 0,  # overwritten by demo_snapshot
        "hosts": hosts,
        "engines": engines,
        "proxmox": proxmox,
        "services": services,
        "weather": weather,
        "home": home,
        "security": _security(),
        "frontdoor": _frontdoor(),
        "errors": {},
    }


def _frontdoor() -> dict:
    """Demo front door: a few rings / people / motion events (no picture: pictures are never in demo data)."""
    ev = [(240, ["person"]), (300, ["ring", "person"]), (3900, ["motion"]), (8100, ["ring"]), (26000, ["person"])]
    return {"name": "Front doorbell", "available": True, "last_ring_ts": _T0 - 300, "last_event": "person",
            "last_event_ts": _T0 - 240, "events": [{"ts": _T0 - a, "kinds": k} for a, k in ev],
            "photo_ts": None, "photo_kinds": [], "live": True}


def demo_snapshot(ts: int = 1767000000) -> dict:
    """Return a realistic, deterministic demo snapshot (pure function of ts)."""
    global _DEMO
    if not _DEMO:
        _DEMO = _build()
    snap = copy.deepcopy(_DEMO)
    snap["ts"] = ts
    sec = snap.get("security")
    if isinstance(sec, dict):  # keep demo ages fixed whatever ts is
        d = ts - _T0
        for k in ("alarm", "doors", "motion", "safety"):
            for r in sec.get(k, []):
                if r.get("since") is not None:
                    r["since"] += d
        for c in sec.get("cameras", []) + sec.get("doorbells", []):
            if c.get("last_ts") is not None:
                c["last_ts"] += d
    fd = snap.get("frontdoor")
    if isinstance(fd, dict):
        d = ts - _T0
        for k in ("last_ring_ts", "last_event_ts"):
            if fd.get(k) is not None:
                fd[k] += d
        for e in fd.get("events", []):
            e["ts"] += d
    return snap
