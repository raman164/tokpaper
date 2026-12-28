# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Home Assistant (read-only): turn /api/states + an area template into a compact smart-home summary."""

from __future__ import annotations

import copy

__all__ = ["AREA_TEMPLATE", "KIND_ORDER", "parse_areas", "ha_summary", "toggle_target", "with_state", "security_summary",
           "is_camera_detection"]

AREA_TEMPLATE = "{% for s in states %}{{ s.entity_id }}\t{{ area_name(s.entity_id) or '' }}\n{% endfor %}"
KIND_ORDER = ("climate", "temperature", "humidity", "light", "plug", "switch", "power", "energy", "door", "lock",
              "motion", "fan", "cover")
_UNAVAILABLE = ("unavailable", "unknown")
_DOOR_CLASSES = ("door", "window", "garage_door", "opening")
_MOTION_CLASSES = ("motion", "occupancy", "presence")
_SENSOR_KINDS = {"temperature": "temperature", "humidity": "humidity", "power": "power", "energy": "energy"}
_PLATFORM_KINDS = {"light": "light", "lock": "lock", "climate": "climate", "fan": "fan", "cover": "cover"}


def parse_areas(text) -> dict:
    """Parse 'entity_id<TAB>area' lines into {entity_id: area or None}; malformed lines are skipped."""
    out: dict = {}
    if not isinstance(text, str):
        return out
    for line in text.splitlines():
        if "\t" not in line:
            continue
        eid, _, area = line.partition("\t")
        eid, area = eid.strip(), area.strip()
        if eid and "." in eid:
            out[eid] = area or None
    return out


def _num(value):
    try:
        if isinstance(value, bool):
            return None
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _classify(domain: str, eid: str, name: str, attrs: dict):
    dc = attrs.get("device_class")
    if domain in _PLATFORM_KINDS:
        return _PLATFORM_KINDS[domain]
    if domain == "switch":
        low = f"{eid} {name}".lower()
        if dc == "outlet" or any(w in low for w in ("plug", "outlet", "socket")):
            return "plug"
        return "switch"
    if domain == "sensor":
        return _SENSOR_KINDS.get(dc)
    if domain == "binary_sensor":
        if is_camera_detection(eid):
            return None
        if dc in _DOOR_CLASSES:
            return "door"
        if dc in _MOTION_CLASSES:
            return "motion"
    return None


def _item(s, areas):
    if not isinstance(s, dict) or not isinstance(s.get("entity_id"), str) or "." not in s["entity_id"]:
        return None
    eid = s["entity_id"]
    domain = eid.split(".", 1)[0]
    attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
    fname = attrs.get("friendly_name")
    name = fname if isinstance(fname, str) and fname.strip() else eid
    kind = _classify(domain, eid, name, attrs)
    if kind is None:
        return None
    raw = s.get("state")
    state = raw if isinstance(raw, str) else ("unknown" if raw is None else str(raw))
    available = state not in _UNAVAILABLE
    unit = attrs.get("unit_of_measurement") if isinstance(attrs.get("unit_of_measurement"), str) else None
    value = None
    if kind in ("temperature", "humidity"):
        value = _num(state) if available else None
        value = round(value, 1) if value is not None else None
    elif kind == "power":
        v = _num(state) if available else None
        if v is not None:
            v = v * 1000 if unit == "kW" else v / 1000 if unit == "mW" else v
            value = round(v, 1)
        unit = "W"
    elif kind == "energy":
        v = _num(state) if available else None
        if v is not None:
            v = v / 1000 if unit == "Wh" else v * 1000 if unit == "MWh" else v
            value = round(v, 2)
        unit = "kWh"
    elif kind == "climate":
        v = _num(attrs.get("current_temperature"))
        value = round(v, 1) if v is not None else None
        tu = attrs.get("temperature_unit")
        unit = tu if tu in ("°C", "°F") else None
        action = attrs.get("hvac_action")
        if available and isinstance(action, str) and action:
            state = action
    elif kind == "door" and available:
        state = "open" if state == "on" else "closed" if state == "off" else state
    elif kind == "motion" and available:
        state = "detected" if state == "on" else "clear" if state == "off" else state
    area = areas.get(eid) if isinstance(areas, dict) else None
    return {"entity_id": eid, "name": name, "domain": domain, "kind": kind, "state": state, "value": value,
            "unit": unit, "area": area if isinstance(area, str) and area else None, "available": available,
            "guard": None}


def _totals(items: list) -> dict:
    def on(i):
        return i["available"] and i["state"] == "on"

    power = [i["value"] for i in items if i["kind"] == "power" and i["available"] and i["value"] is not None]
    energy = [i["value"] for i in items if i["kind"] == "energy" and i["available"] and i["value"] is not None]
    return {
        "lights_on": sum(1 for i in items if i["kind"] == "light" and on(i)),
        "lights_total": sum(1 for i in items if i["kind"] == "light"),
        "plugs_on": sum(1 for i in items if i["kind"] == "plug" and on(i)),
        "plugs_total": sum(1 for i in items if i["kind"] == "plug"),
        "switches_on": sum(1 for i in items if i["kind"] == "switch" and on(i)),
        "switches_total": sum(1 for i in items if i["kind"] == "switch"),
        "power_w": round(sum(power), 1) if power else None,
        "energy_kwh": round(sum(energy), 2) if energy else None,
        "doors_open": sum(1 for i in items if i["kind"] == "door" and i["state"] == "open"),
        "unlocked": sum(1 for i in items if i["kind"] == "lock" and i["available"] and i["state"] != "locked"),
        "motion": sum(1 for i in items if i["kind"] == "motion" and i["state"] == "detected"),
        "unavailable": sum(1 for i in items if not i["available"]),
        "count": len(items),
    }


def ha_summary(states, areas=None, entities=None) -> dict:
    """Summarise Home Assistant states: {"items", "areas", "totals"}; never raises on garbage input."""
    items: list = []
    try:
        parsed = [_item(s, areas or {}) for s in (states if isinstance(states, list) else [])]
        parsed = [i for i in parsed if i]
        if entities:
            by_id = {i["entity_id"]: i for i in parsed}
            seen: set = set()
            for e in entities:
                if e in by_id and e not in seen:
                    seen.add(e)
                    items.append(by_id[e])
        else:
            items = sorted(parsed, key=lambda i: (i["area"] is None, i["area"] or "", KIND_ORDER.index(i["kind"]),
                                                  i["name"].lower()))
    except Exception:  # noqa: BLE001 - garbage in, empty summary out
        items = []
    return {"items": items, "areas": sorted({i["area"] for i in items if i["area"]}), "totals": _totals(items)}


def toggle_target(home, entity_id) -> tuple:
    """Return (domain, "turn_off" if on else "turn_on") if entity_id is an available light/plug/switch in `home`; else raise ValueError."""
    items = home.get("items") if isinstance(home, dict) else None
    if not isinstance(items, list) or not isinstance(entity_id, str):
        raise ValueError("not controllable")
    for i in items:
        if isinstance(i, dict) and i.get("entity_id") == entity_id:
            domain = entity_id.split(".", 1)[0]
            if i.get("kind") in ("light", "plug", "switch") and i.get("available") is True and domain in ("light", "switch"):
                return domain, "turn_off" if i.get("state") == "on" else "turn_on"
            break
    raise ValueError("not controllable")


def with_state(home, entity_id, state):
    """Return a deep copy of `home` with one item's state replaced and totals recomputed; unknown input -> `home`."""
    items = home.get("items") if isinstance(home, dict) else None
    if not isinstance(items, list) or not any(isinstance(i, dict) and i.get("entity_id") == entity_id for i in items):
        return home
    new = copy.deepcopy(home)
    for i in new["items"]:
        if isinstance(i, dict) and i.get("entity_id") == entity_id:
            i["state"] = state
    new["totals"] = _totals([i for i in new["items"] if isinstance(i, dict)])
    return new


# ----------------------------------------------------------------------------- security (display-only)
import re as _re
from datetime import datetime as _dt

_CAM_DET = _re.compile(r"^binary_sensor\.(.+)_(person|vehicle|animal|package)_detected$")
_SAFETY_CLASSES = ("smoke", "gas", "carbon_monoxide", "co", "moisture", "heat", "safety", "glass_break", "tamper")
_SAFETY_WORDS = {"smoke": "smoke", "carbon_monoxide": "CO", "co": "CO", "gas": "gas", "moisture": "water", "heat": "heat",
                 "glass_break": "glass break", "tamper": "tamper", "safety": "safety"}


def is_camera_detection(entity_id) -> bool:
    """Camera AI detection sensors (…_person_detected etc.): shown on the security screen, not as home 'motion' rows."""
    return isinstance(entity_id, str) and bool(_CAM_DET.match(entity_id))


def _ts(v):
    if not isinstance(v, str) or not v:
        return None
    try:
        return _dt.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def security_summary(states) -> dict | None:
    """Read-only security view from /api/states: alarm panels, doors, motion, camera detections, doorbell events,
    safety sensors and trouble flags. Returns None when there is nothing security-related. Never raises.
    `since` is None when the time is unknown (e.g. every entity shares Home Assistant's restart time)."""
    try:
        rows = [s for s in (states if isinstance(states, list) else [])
                if isinstance(s, dict) and isinstance(s.get("entity_id"), str) and "." in s["entity_id"]]
        out = {"alarm": [], "doors": [], "motion": [], "cameras": [], "doorbells": [], "safety": [], "issues": []}
        picked = []

        def name_of(s):
            a = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            n = a.get("friendly_name")
            return n.strip() if isinstance(n, str) and n.strip() else s["entity_id"]

        cams: dict = {}
        for s in rows:
            eid = s["entity_id"]
            dom = eid.split(".", 1)[0]
            a = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            dc = a.get("device_class")
            st = s.get("state") if isinstance(s.get("state"), str) else "unknown"
            ok = st not in _UNAVAILABLE
            lc = _ts(s.get("last_changed"))
            if dom == "alarm_control_panel":
                picked.append(lc)
                out["alarm"].append({"name": name_of(s), "state": st, "since": lc, "available": ok})
            elif dom == "camera":
                cam = cams.setdefault(eid.split(".", 1)[1], {"name": name_of(s), "active": [], "last": None,
                                                           "last_ts": None, "available": ok})
                cam.update(name=name_of(s), available=ok, entity_id=eid,
                           no_still=a.get("brand") == "Google Nest")  # Nest WebRTC cams have no still image
            elif dom == "event" and dc == "doorbell":
                bname = name_of(s)
                for suf in (" Chime", " chime", " Doorbell chime"):
                    if bname.endswith(suf):
                        bname = bname[: -len(suf)]
                out["doorbells"].append({"name": bname, "last_ts": _ts(st), "available": st != "unavailable",
                                         "key": eid.split(".", 1)[1].rsplit("_chime", 1)[0]})
            elif dom == "event" and dc == "motion":
                key = eid.split(".", 1)[1].rsplit("_motion", 1)[0]
                cam = cams.setdefault(key, {"name": name_of(s).rsplit(" Motion", 1)[0], "active": [], "last": None,
                                            "last_ts": None, "available": True})
                t = _ts(st)
                what = {"camera_person": "person", "camera_motion": "motion", "camera_sound": "sound"}.get(
                    a.get("event_type"), "motion")
                if t is not None and (cam["last_ts"] is None or t > cam["last_ts"]):
                    cam["last_ts"], cam["last"] = t, what
            elif dom != "binary_sensor":
                continue
            elif is_camera_detection(eid):
                key, what = _CAM_DET.match(eid).groups()
                cam = cams.setdefault(key, {"name": key.replace("_", " "), "active": [], "last": None, "last_ts": None,
                                            "available": True})
                picked.append(lc)
                if ok and st == "on":
                    cam["active"].append(what)
                if lc is not None and (cam["last_ts"] is None or lc > cam["last_ts"]):
                    cam["last_ts"], cam["last"] = lc, what
            elif dc in _DOOR_CLASSES:
                picked.append(lc)
                out["doors"].append({"name": name_of(s), "open": ok and st == "on", "since": lc, "available": ok,
                                     "garage": dc == "garage_door" or "garage" in eid})
            elif dc in _MOTION_CLASSES:
                picked.append(lc)
                out["motion"].append({"name": name_of(s), "active": ok and st == "on", "since": lc, "available": ok})
            elif dc in _SAFETY_CLASSES:
                picked.append(lc)
                out["safety"].append({"name": name_of(s), "kind": _SAFETY_WORDS.get(dc, dc), "alert": ok and st == "on",
                                      "since": lc, "available": ok})
            elif dc == "problem" and ok and st == "on" and "charging" not in eid:
                out["issues"].append(name_of(s))
        # entities that all share one timestamp (HA restart / integration load) have no real "since"
        ts = sorted(t for t in picked if t is not None)
        best, lo = (0, None), 0
        for hi in range(len(ts)):
            while ts[hi] - ts[lo] > 10:
                lo += 1
            if hi - lo + 1 > best[0]:
                best = (hi - lo + 1, ts[lo])
        boot = best[1] if best[0] >= 5 and best[0] * 2 >= len(ts) else None

        def at_boot(t):
            return boot is not None and t is not None and boot <= t <= boot + 10

        for k in ("alarm", "doors", "motion", "safety"):
            for r in out[k]:
                if at_boot(r["since"]):
                    r["since"] = None
        for key, cam in sorted(cams.items()):
            if at_boot(cam["last_ts"]):
                cam["last_ts"], cam["last"] = None, None
            out["cameras"].append(cam)
        for b in out["doorbells"]:
            cam = next((c for c in out["cameras"] if c.get("no_still") and
                        (c.get("entity_id") == "camera." + b["key"] or c["name"] == b["name"])), None)
            if cam is not None:
                out["cameras"].remove(cam)
                b["last_event"], b["last_event_ts"] = cam.get("last"), cam.get("last_ts")
        if not any(out[k] for k in ("alarm", "doors", "motion", "cameras", "doorbells", "safety")):
            return None
        out["doors"].sort(key=lambda r: (not r["open"], r["name"].lower()))
        out["motion"].sort(key=lambda r: (not r["active"], r["name"].lower()))
        out["totals"] = {"doors_open": sum(r["open"] for r in out["doors"]),
                         "motion": sum(r["active"] for r in out["motion"]),
                         "alerts": sum(r["alert"] for r in out["safety"]),
                         "issues": len(out["issues"])}
        return out
    except Exception:  # noqa: BLE001 - garbage in, nothing out
        return None
