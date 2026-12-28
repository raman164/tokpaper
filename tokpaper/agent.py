# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Per-host agent for collecting system statistics and serving them via HTTP."""

import http.server
import json
import os
import socketserver
from typing import Any, Callable

from .sources.gpu import local_gpus


def parse_meminfo(text: str) -> dict[str, float]:
    """Parse /proc/meminfo and extract memory statistics.
    
    Args:
        text: Content of /proc/meminfo
        
    Returns:
        {"mem_total_gb": float, "mem_used_gb": float, "mem_pct": float}
    """
    meminfo = {}
    for line in text.split("\n"):
        if ":" in line:
            key, value = line.split(":", 1)
            # Value is in kB, extract the number
            parts = value.strip().split()
            if parts:
                try:
                    meminfo[key.strip()] = int(parts[0])
                except ValueError:
                    pass
    
    mem_total_kb = meminfo.get("MemTotal", 0)
    mem_available_kb = meminfo.get("MemAvailable", 0)
    mem_used_kb = mem_total_kb - mem_available_kb
    
    mem_total_gb = round(mem_total_kb / (1024**2), 1)
    mem_used_gb = round(mem_used_kb / (1024**2), 1)
    mem_pct = round((mem_used_kb / mem_total_kb) * 100, 1) if mem_total_kb > 0 else 0.0
    
    return {
        "mem_total_gb": mem_total_gb,
        "mem_used_gb": mem_used_gb,
        "mem_pct": mem_pct,
    }


def parse_loadavg(text: str) -> dict[str, float]:
    """Parse /proc/loadavg and extract load averages.
    
    Args:
        text: Content of /proc/loadavg
        
    Returns:
        {"load1": float, "load5": float, "load15": float}
    """
    parts = text.strip().split()
    if len(parts) >= 3:
        try:
            return {
                "load1": float(parts[0]),
                "load5": float(parts[1]),
                "load15": float(parts[2]),
            }
        except (ValueError, IndexError):
            pass
    
    return {"load1": 0.0, "load5": 0.0, "load15": 0.0}


def parse_uptime(text: str) -> int:
    """Parse /proc/uptime and extract uptime in seconds.
    
    Args:
        text: Content of /proc/uptime
        
    Returns:
        Uptime in seconds as integer
    """
    parts = text.strip().split()
    if parts:
        try:
            # First field is uptime in seconds (as float)
            uptime = float(parts[0])
            return int(uptime)
        except (ValueError, IndexError):
            pass
    
    return 0


def disk_usage(mounts: list[str], statvfs: Callable = os.statvfs) -> list[dict[str, Any]]:
    """Get disk usage for a list of mount points.
    
    Args:
        mounts: List of mount point paths
        statvfs: statvfs function (for testing)
        
    Returns:
        List of {"mount": str, "used_gb": float, "total_gb": float, "pct": float}
    """
    results = []
    
    for mount in mounts:
        try:
            stats = statvfs(mount)
            # Use f_frsize (fragment size) for accurate calculation
            block_size = stats.f_frsize
            total = stats.f_blocks * block_size
            free = stats.f_bavail * block_size
            used = total - free
            
            total_gb = round(total / (1024**3), 1)
            used_gb = round(used / (1024**3), 1)
            pct = round((used / total) * 100, 1) if total > 0 else 0.0
            
            results.append({
                "mount": mount,
                "used_gb": used_gb,
                "total_gb": total_gb,
                "pct": pct,
            })
        except (OSError, AttributeError):
            # Skip mounts that can't be stat'd
            continue
    
    return results


_CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "soc_thermal", "cpu-thermal")
_CPU_LABELS = ("package id 0", "tdie", "tctl", "cpu temp")


def cpu_temp(root: str = "/sys/class/hwmon", listdir: Callable = os.listdir, read: Callable | None = None):
    """CPU temperature in degC from hwmon (Intel coretemp package, AMD k10temp Tdie/Tctl, ARM SoC), or None."""
    if read is None:
        def read(path: str) -> str:
            with open(path) as f:
                return f.read()
    best = None
    try:
        names = sorted(listdir(root))
    except OSError:
        return None
    for d in names:
        base = f"{root}/{d}"
        try:
            kind = read(f"{base}/name").strip()
        except OSError:
            continue
        if kind not in _CPU_SENSORS:
            continue
        temps = {}
        for i in range(1, 64):
            try:
                v = float(read(f"{base}/temp{i}_input").strip()) / 1000.0
            except (OSError, ValueError):
                continue
            try:
                lab = read(f"{base}/temp{i}_label").strip().lower()
            except OSError:
                lab = f"temp{i}"
            temps[lab] = v
        if not temps:
            continue
        pick = next((temps[l] for l in _CPU_LABELS if l in temps), None)
        if pick is None:
            pick = max(temps.values())
        if -40.0 < pick < 150.0:
            best = pick if best is None else max(best, pick)  # several CPU packages: report the hottest
    return round(best, 1) if best is not None else None


def collect(
    mounts: list[str] | None = None,
    read: Callable[[str], str] | None = None,
    statvfs: Callable = os.statvfs,
    gpus: Callable = local_gpus,
) -> dict[str, Any]:
    """Collect system statistics.
    
    Args:
        mounts: List of mount points to check (defaults to ["/"])
        read: Function to read /proc files (for testing)
        statvfs: statvfs function (for testing)
        gpus: Function to get GPU info (defaults to local_gpus)
        
    Returns:
        {"mem": dict|None, "load": dict|None, "uptime_s": int, "disks": list, "cpu_temp_c": float|None, "gpus": list}
    """
    if mounts is None:
        mounts = ["/"]
    
    if read is None:
        def read(path: str) -> str:
            with open(path) as f:
                return f.read()
    
    result = {
        "mem": None,
        "load": None,
        "uptime_s": 0,
        "disks": [],
        "gpus": [],
    }
    
    # Memory info
    try:
        meminfo = read("/proc/meminfo")
        result["mem"] = parse_meminfo(meminfo)
    except Exception:
        pass
    
    # Load average
    try:
        loadavg = read("/proc/loadavg")
        result["load"] = parse_loadavg(loadavg)
    except Exception:
        pass
    
    # Uptime
    try:
        uptime = read("/proc/uptime")
        result["uptime_s"] = parse_uptime(uptime)
    except Exception:
        pass
    
    # Disk usage
    try:
        result["disks"] = disk_usage(mounts, statvfs=statvfs)
    except Exception:
        pass
    
    # CPU temperature
    try:
        result["cpu_temp_c"] = cpu_temp()
    except Exception:
        result["cpu_temp_c"] = None

    # GPU info
    try:
        result["gpus"] = gpus()
    except Exception:
        pass
    
    return result


class AgentHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler for agent /stats endpoint."""
    
    def do_GET(self):
        """Handle GET requests."""
        if self.path == "/stats":
            # Return system statistics as JSON
            try:
                data = self.server.collect_fn()
                response = json.dumps(data).encode("utf-8")
                
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)
            except Exception as e:
                # Error in collection
                error = json.dumps({"error": str(e)}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(error)))
                self.end_headers()
                self.wfile.write(error)
        else:
            # 404 for everything else
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
    
    def log_message(self, format, *args):
        """Suppress default logging."""
        pass


def make_server(host: str, port: int, collect_fn: Callable[[], dict[str, Any]]) -> http.server.ThreadingHTTPServer:
    """Create an HTTP server that serves agent statistics.
    
    Args:
        host: Host to bind to
        port: Port to bind to (0 for auto-assign)
        collect_fn: Function that returns system statistics dict
        
    Returns:
        ThreadingHTTPServer instance (call serve_forever() to start)
    """
    server = http.server.ThreadingHTTPServer((host, port), AgentHandler)
    server.collect_fn = collect_fn
    return server