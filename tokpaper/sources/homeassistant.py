# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Home Assistant (read-only): turn /api/states + an area template into a compact smart-home summary."""

from __future__ import annotations

import copy

__all__ = ["AREA_TEMPLATE", "KIND_ORDER", "parse_areas", "ha_summary", "toggle_target", "with_state"]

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
