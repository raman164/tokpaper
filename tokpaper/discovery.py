# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""LAN auto-discovery: a tiny UDP responder (server side) and a reference client."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections import deque

from . import __version__

DISCOVERY_PORT = 48090
PROBE = b"TOKPAPER_DISCOVER v1"
MAX_REPLIES_PER_SEC = 10
_MAX_REPLY = 300


class Responder:
    """Answers the exact PROBE datagram with a small JSON reply, to the sender only, rate limited."""

    def __init__(self, http_port, *, name=None, bind_host="0.0.0.0", port=DISCOVERY_PORT, clock=time.monotonic):
        self.http_port = int(http_port)
        self.name = name
        self._clock = clock
        self._sent = deque()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._sock.bind((bind_host, port))
        except OSError:
            self._sock.close()
            raise
        self._sock.settimeout(0.5)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = None

    def _reply(self) -> bytes:
        name = self.name or socket.gethostname()
        for _ in range(50):
            data = json.dumps({"tokpaper": 1, "name": name, "port": self.http_port, "version": __version__},
                              separators=(",", ":"), ensure_ascii=True).encode("ascii")
            if len(data) <= _MAX_REPLY:
                return data
            name = name[: max(1, len(name) // 2)]
        return data

    def _allow(self) -> bool:
        now = self._clock()
        while self._sent and now - self._sent[0] >= 1.0:
            self._sent.popleft()
        if len(self._sent) >= MAX_REPLIES_PER_SEC:
            return False
        self._sent.append(now)
        return True

    def _loop(self):
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.1)
                continue
            try:
                if data.strip() == PROBE and self._allow():
                    self._sock.sendto(self._reply(), addr)
            except Exception:
                pass

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)


def discover(timeout=2.0, *, port=DISCOVERY_PORT, targets=("255.255.255.255",), tries=3):
    """Broadcast PROBE and collect replies. host is the reply's SOURCE IP, never an address from the payload."""
    found, seen = [], set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        tries = max(1, tries)
        start = time.monotonic()
        end = start + timeout
        for i in range(tries):
            for t in targets:
                try:
                    s.sendto(PROBE, (t, port))
                except OSError:
                    pass
            slot_end = start + timeout * (i + 1) / tries
            while True:
                left = slot_end - time.monotonic()
                if left <= 0:
                    break
                s.settimeout(left)
                try:
                    data, addr = s.recvfrom(2048)
                except socket.timeout:
                    break
                except OSError:
                    continue
                try:
                    j = json.loads(data.decode("utf-8"))
                    if not isinstance(j, dict) or j.get("tokpaper") != 1:
                        continue
                    p = j.get("port")
                    if not isinstance(p, int) or isinstance(p, bool) or not 1 <= p <= 65535:
                        continue
                    name, ver = j.get("name"), j.get("version")
                    if not isinstance(name, str) or not isinstance(ver, str):
                        continue
                except (ValueError, UnicodeDecodeError):
                    continue
                url = f"http://{addr[0]}:{p}"
                if url in seen:
                    continue
                seen.add(url)
                found.append({"name": name, "host": addr[0], "port": p, "version": ver, "url": url})
    finally:
        s.close()
    return found
