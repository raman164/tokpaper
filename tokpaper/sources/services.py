# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Service health checks via TCP and HTTP."""

import socket
import time
import urllib.error
import urllib.request
from typing import Any, Callable


def check_tcp(
    host: str,
    port: int,
    timeout: float = 3.0,
    connect: Callable = socket.create_connection,
    clock: Callable = time.monotonic,
) -> dict[str, Any]:
    """Check if a TCP port is reachable.
    
    Args:
        host: Hostname or IP address
        port: Port number
        timeout: Connection timeout in seconds
        connect: Connection function (for testing)
        clock: Time function (for testing)
        
    Returns:
        {"up": bool, "latency_ms": float|None, "error": None|str}
    """
    start = clock()
    sock = None
    try:
        sock = connect((host, port), timeout=timeout)
        latency = (clock() - start) * 1000
        return {"up": True, "latency_ms": latency, "error": None}
    except Exception as e:
        return {"up": False, "latency_ms": None, "error": str(e)}
    finally:
        if sock is not None:
            sock.close()


def check_http(
    url: str,
    timeout: float = 3.0,
    opener: Callable = urllib.request.urlopen,
    clock: Callable = time.monotonic,
) -> dict[str, Any]:
    """Check if an HTTP endpoint is reachable.
    
    Args:
        url: HTTP/HTTPS URL
        timeout: Request timeout in seconds
        opener: URL opener function (for testing)
        clock: Time function (for testing)
        
    Returns:
        {"up": bool, "latency_ms": float|None, "error": None|str}
    """
    start = clock()
    try:
        resp = opener(url, timeout=timeout)
        if hasattr(resp, "read"):
            resp.read()
        if hasattr(resp, "close"):
            resp.close()
        
        status = resp.status if hasattr(resp, "status") else 200
        latency = (clock() - start) * 1000
        
        # Up for status < 500 (401, 403, etc. count as up)
        if status < 500:
            return {"up": True, "latency_ms": latency, "error": None}
        else:
            return {"up": False, "latency_ms": latency, "error": f"HTTP {status}"}
    
    except urllib.error.HTTPError as e:
        latency = (clock() - start) * 1000
        # HTTP 4xx errors count as up, 5xx as down
        if e.code < 500:
            return {"up": True, "latency_ms": latency, "error": None}
        else:
            return {"up": False, "latency_ms": latency, "error": str(e)}
    
    except Exception as e:
        return {"up": False, "latency_ms": None, "error": str(e)}


def run_checks(
    services: list[dict[str, Any]],
    tcp: Callable = check_tcp,
    http: Callable = check_http,
) -> list[dict[str, Any]]:
    """Run health checks on a list of services.
    
    Args:
        services: List of service configs with name, group, check, host, port, url, timeout_s
        tcp: TCP check function (for testing)
        http: HTTP check function (for testing)
        
    Returns:
        List of results in config order: [{"name", "group", "check", "target", "up", "latency_ms", "error"}]
    """
    results = []
    
    for svc in services:
        name = svc.get("name", "")
        group = svc.get("group", "other")
        check_type = svc.get("check", "tcp")
        timeout = svc.get("timeout_s", 3.0)
        
        if check_type == "tcp":
            host = svc.get("host", "")
            port = svc.get("port", 0)
            target = f"{host}:{port}"
            result = tcp(host, port, timeout=timeout)
        
        elif check_type == "http":
            url = svc.get("url", "")
            target = url
            result = http(url, timeout=timeout)
        
        else:
            # Unknown check type, mark as down
            result = {"up": False, "latency_ms": None, "error": f"Unknown check type: {check_type}"}
            target = ""
        
        results.append({
            "name": name,
            "group": group,
            "check": check_type,
            "target": target,
            "up": result.get("up", False),
            "latency_ms": result.get("latency_ms"),
            "error": result.get("error"),
        })
    
    return results