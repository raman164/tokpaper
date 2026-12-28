# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""Camera stills from Home Assistant (/api/camera_proxy), fetched in the background and kept in memory only.

Never written to disk and never put in the snapshot JSON: the renderer asks this cache for the bytes by entity id."""
from __future__ import annotations

import ssl
import threading
import time
import urllib.request

REFRESH_S = 300        # normal refresh
ACTIVE_REFRESH_S = 30  # while the camera reports a detection
RETRY_S = 120          # after a failed fetch
TIMEOUT_S = 15
MAX_BYTES = 4 << 20


class CamCache:
    def __init__(self, fetch=None, clock=time.time):
        self._img: dict = {}      # entity_id -> (bytes, ts)
        self._tried: dict = {}    # entity_id -> ts of last attempt
        self._busy = False
        self._lock = threading.Lock()
        self.fetch = fetch or _fetch
        self.clock = clock

    def get(self, entity_id):
        """-> (jpeg bytes, fetched_ts) or None."""
        return self._img.get(entity_id)

    def request(self, cameras, url, token, verify_tls=True):
        """Schedule a background refresh of the cameras that are due. Returns immediately."""
        now = self.clock()
        due = []
        for c in cameras or []:
            eid = c.get("entity_id") if isinstance(c, dict) else None
            if not eid or c.get("available") is False:
                continue
            have = self._img.get(eid)
            age = now - have[1] if have else None
            last = self._tried.get(eid)
            want = ACTIVE_REFRESH_S if c.get("active") else REFRESH_S
            if have is None:
                if last is None or now - last >= RETRY_S:
                    due.append(eid)
            elif age >= want and (last is None or now - last >= min(want, RETRY_S)):
                due.append(eid)
        if not due:
            return
        with self._lock:
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._run, args=(due, url, token, verify_tls), daemon=True).start()

    def _run(self, due, url, token, verify_tls):
        try:
            for eid in due:
                self._tried[eid] = self.clock()
                try:
                    data = self.fetch(url, token, verify_tls, eid)
                    if data and (data[:2] == b"\xff\xd8" or data[:8] == b"\x89PNG\r\n\x1a\n"):
                        self._img[eid] = (data, self.clock())
                except Exception:  # noqa: BLE001 - keep the last good still
                    pass
        finally:
            with self._lock:
                self._busy = False


def _fetch(url, token, verify_tls, entity_id):
    ctx = None if verify_tls or not url.startswith("https://") else ssl._create_unverified_context()  # noqa: S323
    req = urllib.request.Request(f"{url}/api/camera_proxy/{entity_id}",
                                 headers={"Authorization": f"Bearer {token}", "User-Agent": "tokpaper"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=ctx) as resp:  # noqa: S310
        return resp.read(MAX_BYTES)


CACHE = CamCache()
