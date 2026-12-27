# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""NVIDIA GPU collection via nvidia-smi CSV output (parse only; I/O is injectable)."""
import subprocess

NVSMI_QUERY = "name,index,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit,fan.speed"

_NA = {"[n/a]", "[not supported]", ""}


def _f(token):
    """Parse one CSV field; unknown/blank values become None, never 0."""
    s = token.strip()
    if s.lower() in _NA:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clean_name(raw):
    name = raw.strip()
    for prefix in ("NVIDIA GeForce ", "NVIDIA "):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    return name


def parse_nvidia_smi(text):
    """Parse `nvidia-smi --format=csv,noheader,nounits` output into GPU dicts.

    Malformed lines (wrong field count) are skipped. Missing values are None.
    """
    gpus = []
    for line in text.splitlines():
        parts = line.split(",")
        if len(parts) != 9:
            continue
        raw_name = parts[0].strip()
        if not raw_name:
            continue
        try:
            index = int(parts[1].strip())
        except ValueError:
            continue
        gpus.append({
            "name": _clean_name(raw_name),
            "index": index,
            "util_pct": _f(parts[2]),
            "mem_used_mb": _f(parts[3]),
            "mem_total_mb": _f(parts[4]),
            "temp_c": _f(parts[5]),
            "power_w": _f(parts[6]),
            "power_limit_w": _f(parts[7]),
            "fan_pct": _f(parts[8]),
        })
    return gpus


def local_gpus(run=subprocess.run):
    """Run nvidia-smi locally and return the parsed GPU list ([] on any failure)."""
    argv = ["nvidia-smi", "--query-gpu=" + NVSMI_QUERY, "--format=csv,noheader,nounits"]
    try:
        proc = run(argv, capture_output=True, text=True, timeout=5)
    except Exception:
        return []
    try:
        if proc.returncode != 0:
            return []
        return parse_nvidia_smi(proc.stdout)
    except Exception:
        return []
