# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Minimal Home Assistant websocket client (stdlib only): connect + auth, request/response calls, event reads.

Used for the things HA only offers over the websocket: the media browser (doorbell event clips) and the
WebRTC live-video handshake. One connection per use; not thread-safe."""
from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import urllib.parse

MAX_FRAME = 8 << 20


class HAWebSocketError(RuntimeError):
    pass


class HAWebSocket:
    def __init__(self, url: str, token: str, verify_tls: bool = True, timeout: float = 15.0):
        self.url, self.token, self.verify_tls, self.timeout = url, token, verify_tls, timeout
        self.sock = None
        self._buf = b""
        self._id = 0

    # -- connection ----------------------------------------------------------------------------
    def connect(self):
        u = urllib.parse.urlparse(self.url)
        tls = u.scheme == "https"
        port = u.port or (443 if tls else 80)
        s = socket.create_connection((u.hostname, port), timeout=self.timeout)
        if tls:
            ctx = ssl.create_default_context() if self.verify_tls else ssl._create_unverified_context()  # noqa: S323
            s = ctx.wrap_socket(s, server_hostname=u.hostname)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path.rstrip("/") or "") + "/api/websocket"
        host = u.hostname if u.port is None else f"{u.hostname}:{u.port}"
        s.sendall((f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: tokpaper\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(4096)
            if not chunk:
                raise HAWebSocketError("connection closed during handshake")
            buf += chunk
            if len(buf) > 65536:
                raise HAWebSocketError("bad handshake")
        head, self._buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise HAWebSocketError("websocket upgrade refused")
        self.sock = s
        first = self.recv()
        if first.get("type") != "auth_required":
            raise HAWebSocketError("unexpected greeting")
        self.send({"type": "auth", "access_token": self.token})
        r = self.recv()
        if r.get("type") != "auth_ok":
            raise HAWebSocketError("authentication failed")
        return self

    def close(self):
        if self.sock is not None:
            try:
                self.sock.sendall(bytes([0x88, 0x80]) + os.urandom(4))
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    # -- frames --------------------------------------------------------------------------------
    def _rx(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise HAWebSocketError("connection closed")
            self._buf += chunk
        d, self._buf = self._buf[:n], self._buf[n:]
        return d

    def recv(self, timeout: float | None = None) -> dict:
        """Next JSON message. Raises socket.timeout if *timeout* passes with nothing complete."""
        if timeout is not None:
            self.sock.settimeout(timeout)
        try:
            out = b""
            while True:
                b1, b2 = self._rx(2)
                ln = b2 & 127
                if ln == 126:
                    ln = struct.unpack(">H", self._rx(2))[0]
                elif ln == 127:
                    ln = struct.unpack(">Q", self._rx(8))[0]
                if ln > MAX_FRAME:
                    raise HAWebSocketError("frame too large")
                if b2 & 0x80:
                    mask = self._rx(4)
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(self._rx(ln)))
                else:
                    data = self._rx(ln)
                op = b1 & 0x0F
                if op == 0x8:
                    raise HAWebSocketError("connection closed by server")
                if op == 0x9:  # ping -> pong
                    self._frame(0xA, data)
                    continue
                if op == 0xA:
                    continue
                out += data
                if len(out) > MAX_FRAME:
                    raise HAWebSocketError("message too large")
                if b1 & 0x80:
                    return json.loads(out.decode("utf-8"))
        finally:
            if timeout is not None and self.sock is not None:
                self.sock.settimeout(self.timeout)

    def _frame(self, op: int, payload: bytes):
        m = os.urandom(4)
        n = len(payload)
        h = bytes([0x80 | op])
        if n < 126:
            h += bytes([0x80 | n])
        elif n < 65536:
            h += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            h += bytes([0x80 | 127]) + struct.pack(">Q", n)
        self.sock.sendall(h + m + bytes(b ^ m[i % 4] for i, b in enumerate(payload)))

    def send(self, obj: dict):
        self._frame(0x1, json.dumps(obj).encode("utf-8"))

    # -- messages ------------------------------------------------------------------------------
    def next_id(self) -> int:
        self._id += 1
        return self._id

    def call(self, obj: dict, timeout: float | None = None):
        """Send a command and return its result; raises HAWebSocketError on failure."""
        obj = dict(obj, id=self.next_id())
        self.send(obj)
        while True:
            r = self.recv(timeout)
            if r.get("id") == obj["id"] and r.get("type") == "result":
                if not r.get("success"):
                    err = r.get("error") or {}
                    raise HAWebSocketError(str(err.get("message") or err.get("code") or "request failed")[:200])
                return r.get("result")
