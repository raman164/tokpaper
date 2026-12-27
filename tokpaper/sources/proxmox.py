# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Proxmox VE cluster resource parsing and API client."""

import json
import ssl
import urllib.request
from typing import Any, Callable


def parse_cluster_resources(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Parse Proxmox cluster/resources API response into nodes, guests, storage, and counts."""
    nodes = []
    guests = []
    storage = []
    
    for item in items:
        item_type = item.get("type")
        
        if item_type == "node":
            node = {
                "name": item.get("node", ""),
                "status": item.get("status", ""),
                "cpu_pct": round(float(item.get("cpu", 0.0)) * 100, 1),
                "mem_used_gb": round(item.get("mem", 0) / (1024**3), 1),
                "mem_total_gb": round(item.get("maxmem", 0) / (1024**3), 1),
                "uptime_s": int(item.get("uptime", 0)),
            }
            nodes.append(node)
        
        elif item_type in ("qemu", "lxc"):
            # Skip templates
            if item.get("template") == 1:
                continue
            
            vm_type = "vm" if item_type == "qemu" else "ct"
            status = item.get("status", "")
            uptime = int(item.get("uptime", 0))
            cpu = float(item.get("cpu", 0.0))
            mem = int(item.get("mem", 0))
            maxmem = int(item.get("maxmem", 0))
            
            guest = {
                "vmid": int(item.get("vmid", 0)),
                "name": item.get("name", ""),
                "type": vm_type,
                "node": item.get("node", ""),
                "status": status,
                "cpu_pct": round(cpu * 100, 1),
                "mem_used_gb": round(mem / (1024**3), 1),
                "mem_total_gb": round(maxmem / (1024**3), 1),
                "uptime_s": uptime,
            }
            guests.append(guest)
        
        elif item_type == "storage":
            maxdisk = item.get("maxdisk", 0)
            if maxdisk <= 0:
                continue
            
            disk = item.get("disk", 0)
            pct = round((disk / maxdisk) * 100, 1) if maxdisk > 0 else 0.0
            
            storage_entry = {
                "name": item.get("storage", ""),
                "node": item.get("node", ""),
                "used_gb": round(disk / (1024**3), 1),
                "total_gb": round(maxdisk / (1024**3), 1),
                "pct": pct,
            }
            storage.append(storage_entry)
    
    # Sort guests: running first, then by vmid
    guests.sort(key=lambda g: (0 if g["status"] == "running" else 1, g["vmid"]))
    
    # Sort storage by pct descending
    storage.sort(key=lambda s: s["pct"], reverse=True)
    
    # Count guests
    running_count = sum(1 for g in guests if g["status"] == "running")
    stopped_count = sum(1 for g in guests if g["status"] != "running")
    total_count = len(guests)
    
    return {
        "nodes": nodes,
        "guests": guests,
        "storage": storage,
        "counts": {
            "running": running_count,
            "stopped": stopped_count,
            "total": total_count,
        },
    }


class ProxmoxClient:
    """Proxmox VE API client with token authentication."""
    
    def __init__(
        self,
        url: str,
        token_id: str,
        token_secret: str,
        verify_tls: bool = True,
        fetch: Callable[[str, dict[str, str]], dict[str, Any]] | None = None,
    ):
        """Initialize Proxmox client.
        
        Args:
            url: Base URL (e.g., "https://pve.example:8006")
            token_id: API token ID (e.g., "user@realm!tokenname")
            token_secret: API token secret
            verify_tls: Whether to verify TLS certificates
            fetch: Optional fetch function for testing (url, headers) -> dict
        """
        self.url = url.rstrip("/")
        self.token_id = token_id
        self.token_secret = token_secret
        self.verify_tls = verify_tls
        self._fetch = fetch or self._default_fetch
    
    def _default_fetch(self, url: str, headers: dict[str, str]) -> dict[str, Any]:
        """Default fetch using urllib with SSL context."""
        ctx = None
        if not self.verify_tls:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("data", data)
    
    def headers(self) -> dict[str, str]:
        """Return authorization headers for Proxmox API."""
        return {"Authorization": f"PVEAPIToken={self.token_id}={self.token_secret}"}
    
    def get(self, path: str) -> Any:
        """Get data from Proxmox API endpoint.
        
        Args:
            path: API path (e.g., "/cluster/resources")
            
        Returns:
            The "data" field from the API response
        """
        full_url = self.url + "/api2/json" + path
        response = self._fetch(full_url, self.headers())
        return response.get("data", response) if isinstance(response, dict) else response
    
    def snapshot(self) -> dict[str, Any]:
        """Fetch and parse cluster resources snapshot."""
        return parse_cluster_resources(self.get("/cluster/resources"))
    
    def __repr__(self) -> str:
        """Return string representation without exposing token secret."""
        return f"ProxmoxClient(url={self.url!r}, token_id={self.token_id!r}, verify_tls={self.verify_tls!r})"