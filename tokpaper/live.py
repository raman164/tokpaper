# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Live camera video for /live: relays the browser's WebRTC offer to Home Assistant and returns the answer.

The Home Assistant token never reaches the browser; the video itself flows camera -> browser directly (WebRTC).
Each session keeps one HA websocket open (closing it ends the stream) and stops when the page goes away
(no keepalive), when it is closed, or after max_s, so a battery doorbell is not kept awake for long."""
from __future__ import annotations

import secrets
import socket
import threading
import time

from .sources.hews import HAWebSocket, HAWebSocketError

KEEPALIVE_S = 45       # session ends if the page has not pinged for this long
MAX_SESSIONS = 3
ANSWER_TIMEOUT_S = 25
CAPS_TTL_S = 600


class LiveError(RuntimeError):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


class _Session:
    def __init__(self, sid, entity_id, ws, sub_id, max_s, clock):
        self.sid, self.entity_id, self.ws, self.sub_id = sid, entity_id, ws, sub_id
        self.clock = clock
        self.started = clock()
        self.seen = self.started
        self.max_s = max_s
        self.stop = threading.Event()
        self.ha_session = None

    def left_s(self):
        return max(0, int(self.max_s - (self.clock() - self.started)))


class LiveManager:
    def __init__(self, clock=time.time, ws_factory=None):
        self.clock = clock
        self.ws_factory = ws_factory or (lambda url, token, verify: HAWebSocket(url, token, verify, timeout=15).connect())
        self._sessions: dict = {}
        self._lock = threading.Lock()
        self._caps: dict = {}   # entity_id -> (ts, stream types)

    # -- which cameras can stream ---------------------------------------------------------------
    def cameras(self, ha, sec):
        """[{entity_id, name}] for security cameras whose Home Assistant stream type is WebRTC."""
        cams = [c for c in (sec or {}).get("cameras") or [] if isinstance(c, dict) and c.get("entity_id")]
        bells = {b.get("key") for b in (sec or {}).get("doorbells") or [] if isinstance(b, dict) and b.get("key")}
        have = {c["entity_id"] for c in cams}
        for b in (sec or {}).get("doorbells") or []:  # a doorbell's own camera (merged into its doorbell row)
            if isinstance(b, dict) and b.get("key") and "camera." + b["key"] not in have:
                cams.append({"entity_id": "camera." + b["key"], "name": b.get("name")})
        out, need = [], []
        now = self.clock()
        for c in cams:
            got = self._caps.get(c["entity_id"])
            if got is None or now - got[0] > CAPS_TTL_S:
                need.append(c["entity_id"])
        if need:
            try:
                ws = self.ws_factory(ha["url"], ha["token"], ha.get("verify_tls", True))
                try:
                    for eid in need:
                        try:
                            r = ws.call({"type": "camera/capabilities", "entity_id": eid}, timeout=10) or {}
                            self._caps[eid] = (now, list(r.get("frontend_stream_types") or []))
                        except HAWebSocketError:
                            self._caps[eid] = (now, [])
                finally:
                    ws.close()
            except Exception:  # noqa: BLE001 - HA unreachable: offer nothing new
                pass
        for c in cams:
            if "web_rtc" in (self._caps.get(c["entity_id"]) or (0, []))[1]:
                key = c["entity_id"].split(".", 1)[1]
                out.append({"entity_id": c["entity_id"], "name": c.get("name") or key, "doorbell": key in bells})
        out.sort(key=lambda c: not c["doorbell"])
        return out

    def client_config(self, ha, entity_id):
        ws = self.ws_factory(ha["url"], ha["token"], ha.get("verify_tls", True))
        try:
            r = ws.call({"type": "camera/webrtc/get_client_config", "entity_id": entity_id}, timeout=10) or {}
        finally:
            ws.close()
        conf = r.get("configuration") or {}
        ice = [s for s in conf.get("iceServers") or [] if isinstance(s, dict)]
        return {"iceServers": ice, "dataChannel": r.get("dataChannel")}

    # -- sessions --------------------------------------------------------------------------------
    def offer(self, ha, entity_id, sdp, max_s):
        """Start a session: -> {"session", "answer", "candidates", "max_s"}."""
        self._reap()
        with self._lock:
            if len(self._sessions) >= MAX_SESSIONS:
                raise LiveError(429, "too many live views open")
        ws = self.ws_factory(ha["url"], ha["token"], ha.get("verify_tls", True))
        try:
            sub = ws.next_id()
            ws.send({"id": sub, "type": "camera/webrtc/offer", "entity_id": entity_id, "offer": sdp})
            answer, cands, ha_sid = None, [], None
            deadline = self.clock() + ANSWER_TIMEOUT_S
            while answer is None:
                left = deadline - self.clock()
                if left <= 0:
                    raise LiveError(504, "camera did not answer (it may be asleep or offline)")
                try:
                    m = ws.recv(left)
                except socket.timeout:
                    continue
                if m.get("id") != sub:
                    continue
                if m.get("type") == "result" and not m.get("success"):
                    err = m.get("error") or {}
                    raise LiveError(502, str(err.get("message") or "Home Assistant refused the stream")[:160])
                ev = m.get("event") or {}
                kind = ev.get("type")
                if kind == "session":
                    ha_sid = ev.get("session_id")
                elif kind == "answer":
                    answer = ev.get("answer")
                elif kind == "candidate":
                    cands.append(ev.get("candidate"))
                elif kind == "error":
                    raise LiveError(502, str(ev.get("message") or ev.get("code") or "stream error")[:160])
            # pick up candidates sent right after the answer
            end = self.clock() + 1.0
            while self.clock() < end:
                try:
                    m = ws.recv(max(0.05, end - self.clock()))
                except socket.timeout:
                    break
                ev = m.get("event") or {}
                if m.get("id") == sub and ev.get("type") == "candidate":
                    cands.append(ev.get("candidate"))
        except Exception:
            ws.close()
            raise
        sid = secrets.token_urlsafe(16)
        s = _Session(sid, entity_id, ws, sub, max_s, self.clock)
        s.ha_session = ha_sid
        with self._lock:
            self._sessions[sid] = s
        threading.Thread(target=self._hold, args=(s,), daemon=True).start()
        return {"session": sid, "answer": answer, "candidates": [c for c in cands if c], "max_s": int(max_s)}

    def keepalive(self, sid):
        s = self._sessions.get(sid)
        if s is None or s.stop.is_set():
            return None
        s.seen = self.clock()
        return s.left_s()

    def close(self, sid):
        s = self._sessions.get(sid)
        if s is not None:
            s.stop.set()

    def active(self):
        return len(self._sessions)

    def _reap(self):
        now = self.clock()
        for s in list(self._sessions.values()):
            if now - s.seen > KEEPALIVE_S or now - s.started > s.max_s:
                s.stop.set()

    def _hold(self, s):
        """Keep the HA websocket (and so the stream) alive until the session ends; then tear it down."""
        try:
            while not s.stop.is_set():
                now = self.clock()
                if now - s.seen > KEEPALIVE_S or now - s.started > s.max_s:
                    break
                try:
                    s.ws.recv(1.0)  # drain late candidates / pings
                except socket.timeout:
                    pass
                except Exception:  # noqa: BLE001 - HA closed it
                    break
        finally:
            try:
                s.ws.send({"id": s.ws.next_id(), "type": "unsubscribe_events", "subscription": s.sub_id})
            except Exception:  # noqa: BLE001
                pass
            s.ws.close()
            with self._lock:
                self._sessions.pop(s.sid, None)


LIVE = LiveManager()
