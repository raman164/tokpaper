# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Doorbell events + the latest visitor picture, from Home Assistant's media browser (Google Nest event clips).

Battery doorbells have no still image; Home Assistant keeps a short clip per event (ring / person / motion) and
serves a thumbnail of it. Pictures stay in memory only: never written to disk, never put in the snapshot JSON."""
from __future__ import annotations

import re
import ssl
import threading
import time
import urllib.request
from datetime import datetime

from .sources.hews import HAWebSocket

REFRESH_S = 120     # re-list events this often
NUDGE_MIN_S = 8     # after a new ring/person event, re-list no sooner than this
TIMEOUT_S = 15
MAX_BYTES = 6 << 20
MAX_EVENTS = 12
ROOT = "media-source://nest"
_SUFFIX = ": Recent Events"
_TITLE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d): (.+)$")
_LABELS = {"doorbell pressed": "ring", "doorbell chime": "ring", "chime": "ring", "person": "person",
           "motion": "motion", "sound": "sound", "camera motion": "motion", "camera person": "person",
           "camera sound": "sound"}


def parse_title(title: str):
    """'2026-12-27 20:51:03: Doorbell Pressed, Person' -> (local epoch or None, ['ring', 'person'])."""
    m = _TITLE.match(title or "")
    if not m:
        return None, [str(title or "event")[:40]]
    try:
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        ts = None
    kinds = []
    for part in m.group(2).split(","):
        k = _LABELS.get(part.strip().lower(), part.strip().lower()[:20])
        if k and k not in kinds:
            kinds.append(k)
    return ts, kinds or ["event"]


def _is_image(b: bytes) -> bool:
    return bool(b) and (b[:2] == b"\xff\xd8" or b[:8] == b"\x89PNG\r\n\x1a\n" or b[:6] in (b"GIF87a", b"GIF89a"))


def _list_events(url, token, verify_tls):
    """-> {device title: [{"ts", "kinds", "thumb"}] newest first}."""
    out = {}
    with HAWebSocket(url, token, verify_tls, timeout=TIMEOUT_S) as ws:
        root = ws.call({"type": "media_source/browse_media", "media_content_id": ROOT}) or {}
        for d in root.get("children") or []:
            title = str(d.get("title") or "")
            name = title[: -len(_SUFFIX)] if title.endswith(_SUFFIX) else title
            node = ws.call({"type": "media_source/browse_media", "media_content_id": d.get("media_content_id")}) or {}
            evs = []
            for c in node.get("children") or []:
                ts, kinds = parse_title(c.get("title"))
                thumb = c.get("thumbnail")
                evs.append({"ts": ts, "kinds": kinds, "thumb": thumb if isinstance(thumb, str) and thumb.startswith("/") else None})
            evs.sort(key=lambda e: e["ts"] or 0, reverse=True)
            out[name] = evs[:MAX_EVENTS]
    return out


def _fetch_thumb(url, token, verify_tls, path):
    ctx = None if verify_tls or not url.startswith("https://") else ssl._create_unverified_context()  # noqa: S323
    req = urllib.request.Request(url + path, headers={"Authorization": f"Bearer {token}", "User-Agent": "tokpaper"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=ctx) as resp:  # noqa: S310
        return resp.read(MAX_BYTES)


class DoorCache:
    def __init__(self, list_events=None, fetch_thumb=None, clock=time.time):
        self.list_events = list_events or _list_events
        self.fetch_thumb = fetch_thumb or _fetch_thumb
        self.clock = clock
        self._events: dict = {}   # device name -> events
        self._img: dict = {}      # device name -> (bytes, event ts, kinds)
        self._last = 0.0
        self._seen = None
        self._busy = False
        self._lock = threading.Lock()
        self.ok = None

    def events(self, name):
        return self._events.get(name) or []

    def image(self, name):
        """-> (image bytes, event ts, kinds) or None."""
        return self._img.get(name)

    def request(self, url, token, verify_tls=True, latest=None):
        """Re-list in the background when due, or soon after *latest* (newest ring/motion ts) changes."""
        now = self.clock()
        due = now - self._last >= REFRESH_S or (latest != self._seen and now - self._last >= NUDGE_MIN_S)
        if not due:
            return
        with self._lock:
            if self._busy:
                return
            self._busy = True
        self._last, self._seen = now, latest
        threading.Thread(target=self._run, args=(url, token, verify_tls), daemon=True).start()

    def _run(self, url, token, verify_tls):
        try:
            evs = self.list_events(url, token, verify_tls)
            self._events = evs
            self.ok = True
            for name, lst in evs.items():
                top = next((e for e in lst if e.get("thumb")), None)
                if top is None:
                    continue
                have = self._img.get(name)
                if have and have[1] == top["ts"]:
                    continue
                try:
                    data = self.fetch_thumb(url, token, verify_tls, top["thumb"])
                    if _is_image(data):
                        self._img[name] = (data, top["ts"], top["kinds"])
                except Exception:  # noqa: BLE001 - keep the last good picture
                    pass
        except Exception:  # noqa: BLE001 - no Nest integration / HA down: page shows what it has
            self.ok = False
        finally:
            with self._lock:
                self._busy = False


CACHE = DoorCache()
