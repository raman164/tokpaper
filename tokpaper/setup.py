# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Network scanner and city geocoder behind the /setup page (private ranges only, small ranges only)."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import detect as _detect

MAX_TARGETS = 1024
_PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*\.?$")
_IPV4ISH = re.compile(r"^[0-9.]+(/[0-9]+)?$")


class ScanError(ValueError):
    """Invalid or unsafe scan request."""


def _private(net) -> bool:
    return any(net.subnet_of(p) for p in _PRIVATE)


def _resolve(host: str) -> list:
    return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None, socket.AF_INET)})


def expand_targets(text: str, *, resolve=None) -> list:
    """Turn 'ip, cidr, hostname' text into a de-duplicated target list; refuses public or huge ranges."""
    items = [i for i in re.split(r"[,\s]+", text or "") if i]
    if not items:
        raise ScanError("nothing to scan")
    out: dict = {}
    for item in items:
        if "/" in item or _IPV4ISH.match(item):
            try:
                net = ipaddress.IPv4Network(item, strict=False) if "/" in item else ipaddress.IPv4Network(item + "/32")
            except ValueError:
                raise ScanError(f"{item}: not a valid IPv4 address or range") from None
            if net.prefixlen < 22:
                raise ScanError(f"{item}: too big, use /22 or smaller")
            if not _private(net):
                raise ScanError(f"{item}: not a private address")
            addrs = list(net.hosts()) if net.prefixlen < 31 else list(net)
            for a in addrs:
                out[str(a)] = None
        elif _HOSTNAME.match(item):
            try:
                ips = (resolve or _resolve)(item)
            except Exception:  # noqa: BLE001
                raise ScanError(f"{item}: cannot resolve") from None
            if not ips:
                raise ScanError(f"{item}: cannot resolve")
            for ip in ips:
                try:
                    ok = _private(ipaddress.IPv4Network(ip + "/32"))
                except ValueError:
                    ok = False
                if not ok:
                    raise ScanError(f"{item}: not a private address")
            out[item] = None
        else:
            raise ScanError(f"{item}: not a valid address or hostname")
        if len(out) > MAX_TARGETS:
            raise ScanError("too many targets")
    return list(out)


def _tcp_probe(timeout: float):
    def probe(host, port):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False
    return probe


def _get(url: str, timeout: float = 1.0) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - http URL on a validated target
        return resp.read(1 << 20).decode("utf-8", errors="replace")


def _get_json(url: str):
    return json.loads(_get(url))


def _scan_host(host, probe, fetch_text, fetch_json):
    try:
        engines = _detect.probe_engines(host, probe, fetch_text, fetch_json)
        proxmox = f"https://{_detect._netloc(host)}:{_detect.PROXMOX_PORT}" if probe(host, _detect.PROXMOX_PORT) else None
        agent, gpus = False, []
        if probe(host, _detect.AGENT_PORT):
            agent = True
            try:
                data = fetch_json(f"http://{_detect._netloc(host)}:{_detect.AGENT_PORT}/stats")
                for g in (data.get("gpus") if isinstance(data, dict) else None) or []:
                    if isinstance(g, dict) and isinstance(g.get("name"), str):
                        gpus.append(g["name"])
            except Exception:  # noqa: BLE001
                pass
        ha = None
        for port in HA_PORTS:
            if not probe(host, port):
                continue
            url = f"http://{_detect._netloc(host)}" + ("" if port == 80 else f":{port}")
            try:
                data = fetch_json(url + "/manifest.json")
                if isinstance(data, dict) and "home assistant" in str(data.get("name", "")).lower():
                    ha = url
                    break
            except Exception:  # noqa: BLE001
                pass
        return host, engines, proxmox, agent, gpus, ha
    except Exception:  # noqa: BLE001 - an unreachable host must never abort the scan
        return host, [], None, False, [], None


HA_PORTS = (8123, 80)  # preferred order: the default port first, then a reverse proxy / add-on on 80
_PORTS = (*_detect.METRIC_PORTS, _detect.OLLAMA_PORT, _detect.PROXMOX_PORT, _detect.AGENT_PORT, *HA_PORTS)


def scan(targets, *, probe=None, fetch_text=None, fetch_json=None, workers=1024, timeout=0.5) -> dict:
    """Probe every target in parallel; returns {"hosts", "engines", "proxmox"} (plus "homeassistant": [urls]; hosts with nothing found are dropped).

    Every (target, port) pair is probed concurrently first; HTTP identification then runs only for open ports.
    """
    probe = probe or _tcp_probe(timeout)
    fetch_text = fetch_text or _get
    fetch_json = fetch_json or _get_json
    targets = list(targets)
    result = {"hosts": [], "engines": [], "proxmox": [], "homeassistant": []}
    if not targets:
        return result
    pairs = [(h, p) for h in targets for p in _PORTS]

    def safe_probe(pair):
        try:
            return bool(probe(*pair))
        except Exception:  # noqa: BLE001
            return False

    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(pairs)))) as pool:
        opened = {pair for pair, ok in zip(pairs, pool.map(safe_probe, pairs)) if ok}
        live = [h for h in targets if any((h, p) in opened for p in _PORTS)]
        rows = list(pool.map(lambda h: _scan_host(h, lambda host, port: (host, port) in opened, fetch_text, fetch_json),
                             live))
    for host, engines, proxmox, agent, gpus, ha in rows:
        if agent:
            result["hosts"].append({"address": host, "agent": True, "gpus": gpus})
        result["engines"] += engines
        if proxmox:
            result["proxmox"].append(proxmox)
        if ha:
            result["homeassistant"].append(ha)
    return result


def geocode(query: str, *, fetch_json=None) -> list:
    """City search via Open-Meteo geocoding; returns up to 5 {"name","country","admin1","lat","lon"}; [] on any failure."""
    fetch_json = fetch_json or _get_json
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": query, "count": 5, "language": "en", "format": "json"})
    try:
        results = fetch_json(url).get("results") or []
        out = []
        for r in results[:5]:
            out.append({"name": r["name"], "country": r.get("country"), "admin1": r.get("admin1"),
                        "lat": r["latitude"], "lon": r["longitude"]})
        return out
    except Exception:  # noqa: BLE001
        return []
