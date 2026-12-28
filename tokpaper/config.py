# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper configuration loading and validation (TOML, stdlib only)."""

from __future__ import annotations

import os
import tomllib


class ConfigError(ValueError):
    """Raised for any invalid configuration; the message starts with the offending key path."""


_SERVER_KEYS = {"name", "host", "port", "refresh_s", "screens", "setup_pin"}
_WEATHER_KEYS = {"name", "lat", "lon", "units"}
_HOST_KEYS = {"name", "address", "gpu", "agent_port", "power_entity", "switch_entity"}
_ENGINE_KEYS = {"name", "kind", "url"}
_PROXMOX_KEYS = {"url", "token_id", "token_secret", "verify_tls", "node"}
_SERVICE_KEYS = {"name", "group", "check", "host", "port", "url", "timeout_s"}
_HA_KEYS = {"url", "token", "verify_tls", "entities", "control", "protect", "readonly", "live_view", "hide"}
_TOP_KEYS = {"server", "weather", "hosts", "engines", "proxmox", "services", "homeassistant"}


def _unknown(path: str, table: dict, allowed: set) -> None:
    extra = sorted(set(table) - allowed)
    if extra:
        raise ConfigError(f"{path}: unknown key(s) {', '.join(extra)} (allowed: {', '.join(sorted(allowed))})")


def _table(path: str, value) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{path}: must be a table")
    return value


def _list_of_tables(path: str, value) -> list:
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise ConfigError(f"{path}: must be an array of tables ([[{path}]])")
    return value


def _str(path: str, t: dict, key: str, default=None, required=False) -> str | None:
    v = t.get(key, default)
    if v is None:
        if required:
            raise ConfigError(f"{path}.{key}: required")
        return None
    if not isinstance(v, str) or not v.strip():
        raise ConfigError(f"{path}.{key}: must be a non-empty string")
    return v.strip()


def _int(path: str, t: dict, key: str, default=None, lo=1, hi=None) -> int | None:
    v = t.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ConfigError(f"{path}.{key}: must be an integer")
    if v < lo or (hi is not None and v > hi):
        rng = f"{lo}-{hi}" if hi is not None else f">= {lo}"
        raise ConfigError(f"{path}.{key}: must be {rng}")
    return v


def _num(path: str, t: dict, key: str, default=None, lo=None, hi=None, lo_excl=False) -> float | None:
    v = t.get(key, default)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ConfigError(f"{path}.{key}: must be a number")
    v = float(v)
    if (lo is not None and (v < lo or (lo_excl and v == lo))) or (hi is not None and v > hi):
        raise ConfigError(f"{path}.{key}: must be between {lo} and {hi}" if hi is not None else f"{path}.{key}: must be > 0")
    return v


def _bool(path: str, t: dict, key: str, default: bool) -> bool:
    v = t.get(key, default)
    if not isinstance(v, bool):
        raise ConfigError(f"{path}.{key}: must be true or false")
    return v


def _unique(path: str, key: str, seen: set, name: str) -> None:
    if name in seen:
        raise ConfigError(f"{path}.{key}: duplicate '{name}'")
    seen.add(name)


def _http_url(path: str, url: str, schemes=("http://", "https://")) -> str:
    if not url.startswith(schemes):
        raise ConfigError(f"{path}: must start with {' or '.join(schemes)}")
    return url.rstrip("/")


def load_config(path=None, *, text=None, environ=None) -> dict:
    """Load and validate a TOML config from `path` or `text` (exactly one); returns a dict with every key present."""
    if (path is None) == (text is None):
        raise ValueError("load_config: pass exactly one of path or text")
    env = os.environ if environ is None else environ
    try:
        if path is not None:
            with open(path, "rb") as fh:
                raw = tomllib.load(fh)
        else:
            raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"toml: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"file: {exc}") from None

    _unknown("config", raw, _TOP_KEYS)
    cfg = {"server": _server(raw), "weather": _weather(raw), "hosts": _hosts(raw),
           "engines": _engines(raw), "proxmox": _proxmox(raw, env), "services": _services(raw),
           "homeassistant": _homeassistant(raw, env)}
    return cfg


def _server(raw: dict) -> dict:
    t = _table("server", raw.get("server", {}))
    _unknown("server", t, _SERVER_KEYS)
    return {"name": _name(t),
            "host": _str("server", t, "host", "0.0.0.0"),
            "port": _int("server", t, "port", 8090, 1, 65535),
            "refresh_s": _int("server", t, "refresh_s", 10, 1),
            "screens": _screens(t), "setup_pin": _pin(t)}


def _name(t: dict) -> str:
    v = t.get("name")
    if v is None:
        import socket
        v = socket.gethostname().strip()[:40] or "tokpaper"
        return v
    if not isinstance(v, str) or not (1 <= len(v.strip()) <= 40) or not v.strip().isprintable():
        raise ConfigError("server.name: must be 1-40 printable characters")
    return v.strip()


def _screens(t: dict):
    v = t.get("screens")
    if v is None:
        return None
    from .render import SCREENS  # lazy: render needs Pillow, plain config loading should not

    if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
        raise ConfigError("server.screens: must be a non-empty list of screen names")
    seen = set()
    for x in v:
        if x not in SCREENS:
            raise ConfigError(f"server.screens: unknown screen '{x}'")
        if x in seen:
            raise ConfigError(f"server.screens: duplicate '{x}'")
        seen.add(x)
    return list(v)


def _pin(t: dict):
    v = t.get("setup_pin")
    if v is None:
        return None
    if not isinstance(v, str) or not (4 <= len(v) <= 12) or not (v.isascii() and v.isdigit()):
        raise ConfigError("server.setup_pin: must be a string of 4-12 digits")
    return v


def _weather(raw: dict):
    if "weather" not in raw:
        return None
    t = _table("weather", raw["weather"])
    _unknown("weather", t, _WEATHER_KEYS)
    if "lat" not in t:
        raise ConfigError("weather.lat: required")
    if "lon" not in t:
        raise ConfigError("weather.lon: required")
    lat = _num("weather", t, "lat", lo=-90, hi=90)
    lon = _num("weather", t, "lon", lo=-180, hi=180)
    units = _str("weather", t, "units", "metric")
    if units not in ("metric", "imperial"):
        raise ConfigError("weather.units: must be one of metric, imperial")
    return {"name": _str("weather", t, "name", "Home"), "lat": lat, "lon": lon, "units": units}


def _hosts(raw: dict) -> list:
    out, seen = [], set()
    for i, t in enumerate(_list_of_tables("hosts", raw.get("hosts", []))):
        p = f"hosts[{i}]"
        _unknown(p, t, _HOST_KEYS)
        name = _str(p, t, "name", required=True)
        _unique(p, "name", seen, name)
        gpu = _str(p, t, "gpu", "none")
        if gpu not in ("none", "local", "agent"):
            raise ConfigError(f"{p}.gpu: must be one of none, local, agent")
        out.append({"name": name, "address": _str(p, t, "address", required=True), "gpu": gpu,
                    "agent_port": _int(p, t, "agent_port", 9077, 1, 65535),
                    "power_entity": _entity(p, t, "power_entity", "sensor."),
                    "switch_entity": _entity(p, t, "switch_entity", "switch.")})
    return out


def _entity(path: str, t: dict, key: str, prefix: str) -> str | None:
    """Optional Home Assistant entity id that must live in `prefix` (e.g. "sensor.")."""
    v = _str(path, t, key)
    if v is not None and (not v.startswith(prefix) or len(v) <= len(prefix) or " " in v):
        raise ConfigError(f"{path}.{key}: must be a Home Assistant entity id starting with {prefix}")
    return v


def _engines(raw: dict) -> list:
    out, seen = [], set()
    for i, t in enumerate(_list_of_tables("engines", raw.get("engines", []))):
        p = f"engines[{i}]"
        _unknown(p, t, _ENGINE_KEYS)
        name = _str(p, t, "name", required=True)
        _unique(p, "name", seen, name)
        kind = _str(p, t, "kind", required=True)
        if kind not in ("vllm", "llamacpp", "ollama", "seppia", "openai"):
            raise ConfigError(f"{p}.kind: must be one of vllm, llamacpp, ollama, seppia, openai")
        url = _http_url(f"{p}.url", _str(p, t, "url", required=True))
        out.append({"name": name, "kind": kind, "url": url})
    return out


def _proxmox(raw: dict, env) -> dict | None:
    if "proxmox" not in raw:
        return None
    t = _table("proxmox", raw["proxmox"])
    _unknown("proxmox", t, _PROXMOX_KEYS)
    url = _http_url("proxmox.url", _str("proxmox", t, "url", required=True), ("https://",))
    token_id = _str("proxmox", t, "token_id", required=True)
    secret = _str("proxmox", t, "token_secret", required=True)
    ref = secret if secret.startswith("env:") else None
    if secret.startswith("env:"):
        var = secret[4:].strip()
        value = env.get(var)
        if not var or not value:
            raise ConfigError(f"proxmox.token_secret: environment variable {var} is not set")
        secret = value
    return {"url": url, "token_id": token_id, "token_secret": secret,
            "token_secret_ref": ref, "verify_tls": _bool("proxmox", t, "verify_tls", True), "node": _str("proxmox", t, "node")}


def _homeassistant(raw: dict, env) -> dict | None:
    if "homeassistant" not in raw:
        return None
    t = _table("homeassistant", raw["homeassistant"])
    _unknown("homeassistant", t, _HA_KEYS)
    url = _http_url("homeassistant.url", _str("homeassistant", t, "url", required=True))
    token = _str("homeassistant", t, "token", required=True)
    ref = token if token.startswith("env:") else None
    if ref:
        var = token[4:].strip()
        token = env.get(var)
        if not var or not token:
            raise ConfigError(f"homeassistant.token: environment variable {var} is not set")
    ents = t.get("entities")
    if ents is not None and (not isinstance(ents, list) or not all(isinstance(e, str) and e.strip() for e in ents)):
        raise ConfigError("homeassistant.entities: must be a list of entity id strings")
    lists = {}
    for key in ("protect", "readonly", "hide"):
        v = t.get(key, [])
        if not isinstance(v, list) or not all(isinstance(e, str) and e.strip() for e in v):
            raise ConfigError(f"homeassistant.{key}: must be a list of entity id strings")
        lists[key] = [e.strip() for e in v]
    return {"url": url, "token": token, "token_ref": ref, "verify_tls": _bool("homeassistant", t, "verify_tls", True),
            "entities": [e.strip() for e in ents] if ents else None,
            "control": _bool("homeassistant", t, "control", False),
            "protect": lists["protect"], "readonly": lists["readonly"], "hide": lists["hide"],
            "live_view": _bool("homeassistant", t, "live_view", False)}


def _services(raw: dict) -> list:
    out, seen = [], set()
    for i, t in enumerate(_list_of_tables("services", raw.get("services", []))):
        p = f"services[{i}]"
        _unknown(p, t, _SERVICE_KEYS)
        name = _str(p, t, "name", required=True)
        _unique(p, "name", seen, name)
        check = _str(p, t, "check", required=True)
        if check not in ("tcp", "http"):
            raise ConfigError(f"{p}.check: must be one of tcp, http")
        host = port = url = None
        if check == "tcp":
            host = _str(p, t, "host", required=True)
            if "port" not in t:
                raise ConfigError(f"{p}.port: required")
            port = _int(p, t, "port", None, 1, 65535)
            if "url" in t:
                raise ConfigError(f"{p}.url: not allowed for check = \"tcp\"")
        else:
            url = _http_url(f"{p}.url", _str(p, t, "url", required=True))
            for k in ("host", "port"):
                if k in t:
                    raise ConfigError(f"{p}.{k}: not allowed for check = \"http\"")
        out.append({"name": name, "group": _str(p, t, "group", "other"), "check": check, "host": host,
                    "port": port, "url": url,
                    "timeout_s": _num(p, t, "timeout_s", 3.0, lo=0, lo_excl=True)})
    return out


def _q(s: str) -> str:
    """TOML basic string with every special character escaped."""
    out = []
    for ch in str(s):
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\r":
            out.append("\\r")
        elif o < 0x20 or o == 0x7F:
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _v(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_v(x) for x in value) + "]"
    return _q(value)


def _table_lines(header: str, table: dict, skip=()) -> list:
    lines = [header]
    lines += [f"{k} = {_v(v)}" for k, v in table.items() if v is not None and k not in skip]
    return lines + [""]


def config_to_toml(cfg: dict) -> str:
    """Serialise a config dict (as returned by `load_config`) to TOML that loads back to the same dict."""
    lines: list = []
    server = {k: v for k, v in (cfg.get("server") or {}).items() if v is not None}
    if server:
        lines += _table_lines("[server]", server)
    if cfg.get("weather"):
        lines += _table_lines("[weather]", cfg["weather"])
    for key in ("hosts", "engines"):
        for item in cfg.get(key) or []:
            lines += _table_lines(f"[[{key}]]", item)
    px = cfg.get("proxmox")
    if px:
        px = dict(px)
        if px.get("token_secret_ref"):
            px["token_secret"] = px["token_secret_ref"]
        lines += _table_lines("[proxmox]", px, skip=("token_secret_ref",))
    for item in cfg.get("services") or []:
        lines += _table_lines("[[services]]", item)
    ha = cfg.get("homeassistant")
    if ha:
        ha = dict(ha)
        if ha.get("token_ref"):
            ha["token"] = ha["token_ref"]
        lines += _table_lines("[homeassistant]", ha, skip=("token_ref",))
    return "\n".join(lines)
