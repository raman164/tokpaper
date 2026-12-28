# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper HTTP server: serves PNG screens and JSON endpoints."""

from __future__ import annotations

import collections
import copy
import hmac
import http.server
import json
import os
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from . import __version__
from .demo import demo_snapshot
from .render import SCREENS, available_screens, clock_info, render, theme as render_theme, to_png


MASK = "********"
MAX_BODY = 256 * 1024
_SETUP_HTML = Path(__file__).resolve().parent / "web" / "setup.html"
_VIEW_HTML = Path(__file__).resolve().parent / "web" / "view.html"
_WALL_HTML = Path(__file__).resolve().parent / "web" / "wall.html"
_LIVE_HTML = Path(__file__).resolve().parent / "web" / "live.html"
LIVE_MAX_S = 300  # one live view lasts at most 5 minutes (battery doorbells)
_VIEW_MANIFEST = {
    "name": "TokPaper", "short_name": "TokPaper", "start_url": "/view", "display": "standalone",
    "background_color": "#000000", "theme_color": "#000000",
    "icons": [{"src": "/view/icon.png", "sizes": "180x180", "type": "image/png"}],
}


def _view_icon_png() -> bytes:
    """Deterministic 180x180 apple-touch-icon: black rounded square, accent 'T' glyph over a page line."""
    import io
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (180, 180), (0, 0, 0))
    d = ImageDraw.Draw(im)
    acc = (0x4C, 0xC0, 0xFF)
    d.rounded_rectangle((10, 10, 169, 169), radius=36, outline=(40, 40, 40), width=3, fill=(10, 10, 10))
    d.rounded_rectangle((42, 44, 138, 66), radius=6, fill=acc)       # T bar
    d.rounded_rectangle((78, 44, 102, 132), radius=6, fill=acc)      # T stem
    d.rounded_rectangle((42, 144, 138, 150), radius=3, fill=(120, 120, 120))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


class State:
    """Holds the latest snapshot; refreshes periodically in a daemon thread."""

    def __init__(self, config=None, *, hub=None, snapshot_fn=None, refresh_s=10):
        self.config = config
        self.hub = hub
        self.snapshot_fn = snapshot_fn
        self.refresh_s = refresh_s
        self._snap: dict = {}
        self.clock = time.time
        self._overrides: dict = {}  # entity_id -> (state, until)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def refresh(self):
        """Take one snapshot; never raises; keeps the last good one on failure."""
        try:
            if self.snapshot_fn is not None:
                snap = self.snapshot_fn()
            elif self.hub is not None:
                snap = self.hub.snapshot()
            else:
                snap = {}
            with self._lock:
                self._snap = self._apply_overrides(snap)
        except Exception:
            pass  # keep last good snapshot

    def _apply_overrides(self, snap):
        """Re-apply recent toggles (caller holds the lock) unless HA already reports that state or the window passed."""
        if not self._overrides or not isinstance(snap, dict) or not snap.get("home"):
            if self._overrides and self.clock() >= max(u for _, u in self._overrides.values()):
                self._overrides.clear()
            return snap
        from .sources.homeassistant import with_state
        now = self.clock()
        home = snap["home"]
        for eid, (want, until) in list(self._overrides.items()):
            if now >= until:
                del self._overrides[eid]
                continue
            cur = next((i.get("state") for i in home.get("items", []) if i.get("entity_id") == eid), None)
            if cur == want:
                del self._overrides[eid]
            else:
                home = with_state(home, eid, want)
        return dict(snap, home=home)

    def override_state(self, entity_id: str, new_state: str, seconds: float = 15.0):
        """Patch the current snapshot's home row now and keep it for `seconds` against stale HA reads."""
        from .sources.homeassistant import with_state
        with self._lock:
            self._overrides[entity_id] = (new_state, self.clock() + seconds)
            snap = self._snap
            if isinstance(snap, dict) and snap.get("home"):
                self._snap = dict(snap, home=with_state(snap["home"], entity_id, new_state))

    def reconfigure(self, cfg):
        """Swap in a new config: new Hub (unless snapshot_fn), new refresh_s, refresh immediately."""
        self.config = cfg
        if self.snapshot_fn is None:
            from .hub import Hub
            from .camcache import CACHE
            from .doorcache import CACHE as DOORS
            self.hub = Hub(cfg, cams=CACHE, doors=DOORS)
        self.refresh_s = cfg["server"]["refresh_s"]
        self.refresh()

    @property
    def snapshot(self) -> dict:
        with self._lock:
            return self._snap

    def start(self):
        """Refresh now, then every refresh_s in a daemon thread."""
        self.refresh()

        def _loop():
            while not self._stop.is_set():
                self._stop.wait(self.refresh_s)
                if not self._stop.is_set():
                    self.refresh()

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.refresh_s + 1)


class _Handler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler for TokPaper server endpoints."""

    def log_message(self, fmt, *args):
        """Suppress default request logging."""
        pass

    def _send(self, code: int, body: bytes, content_type: str = "text/plain", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if content_type.startswith(("text/html", "application/json")):
            self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/health":
            self._send(200, b"ok", extra={"X-TokPaper-Name": _server_name(self.server.state.config)})
            return

        if path == "/setup":
            try:
                html = _SETUP_HTML.read_bytes()
            except OSError:
                self._send(404, b"setup page not installed")
                return
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path == "/view":
            try:
                html = _VIEW_HTML.read_bytes()
            except OSError:
                self._send(404, b"view page not installed")
                return
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path == "/wall":
            try:
                html = _WALL_HTML.read_bytes()
            except OSError:
                self._send(404, b"wall page not installed")
                return
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path == "/live":
            try:
                html = _LIVE_HTML.read_bytes()
            except OSError:
                self._send(404, b"live page not installed")
                return
            self._send(200, html, "text/html; charset=utf-8")
            return

        if path == "/api/live/cameras.json":
            ha = self._live_ha()
            if ha is None:
                self._json(200, {"enabled": False, "cameras": []})
                return
            from .live import LIVE
            cams = LIVE.cameras(ha, self.server.state.snapshot.get("security"))
            self._json(200, {"enabled": True, "cameras": cams, "max_s": LIVE_MAX_S})
            return

        if path == "/api/live/ice.json":
            ha = self._live_ha()
            eid = (qs.get("entity_id") or [""])[0]
            if ha is None or not eid.startswith("camera."):
                self._json(403, {"error": "live view is off"})
                return
            from .live import LIVE
            try:
                self._json(200, LIVE.client_config(ha, eid))
            except Exception:  # noqa: BLE001
                self._json(200, {"iceServers": [], "dataChannel": None})
            return

        if path == "/view/icon.png":
            self._send(200, _view_icon_png(), "image/png")
            return

        if path == "/view/manifest.json":
            self._send(200, json.dumps(_VIEW_MANIFEST).encode("utf-8"), "application/manifest+json")
            return

        if path == "/api/config.json":
            cfg = copy.deepcopy(self.server.state.config or _empty_config())
            cfg["server"].pop("setup_pin", None)
            if cfg.get("proxmox"):
                cfg["proxmox"]["token_secret"] = MASK
            if cfg.get("homeassistant"):
                cfg["homeassistant"]["token"] = MASK
            self._json(200, cfg)
            return

        if path == "/api/setup/geocode":
            q = (qs.get("q") or [""])[0].strip()
            if not q or len(q) > 200:
                self._json(400, {"error": "missing parameter: q"})
                return
            try:
                res = self.server.geocoder(q)
            except Exception:
                res = []
            self._json(200, res)
            return

        if path == "/api/home/hits.json":
            parsed = self._parse_common_params(qs)
            if parsed is None:
                return
            w, h, theme, shift = parsed
            from .render import home_hits
            try:
                hits = home_hits(self.server.state.snapshot, w=w, h=h, theme=theme, now=self.server.now_fn(), shift=shift)
            except Exception as exc:
                self._send(500, f"home_hits error: {type(exc).__name__}".encode("utf-8"))
                return
            self._json(200, hits)
            return

        if path == "/api/screens.json":
            snap = self.server.state.snapshot
            screens = available_screens(snap)
            cfg = self.server.state.config
            want = ((cfg or {}).get("server") or {}).get("screens")
            if want:
                allowed = set(screens) | {"overview", "clock"}
                picked = [x for x in want if x in allowed]
                if picked:
                    screens = picked
            data = {
                "screens": screens,
                "refresh_s": self.server.state.refresh_s,
                "server_name": _server_name(cfg),
                "version": __version__,
            }
            self._send(200, json.dumps(data).encode("utf-8"), "application/json")
            return

        if path == "/api/snapshot.json":
            snap = self.server.state.snapshot
            self._send(200, json.dumps(snap).encode("utf-8"), "application/json")
            return

        if path == "/api/clock.json":
            self._handle_clock(qs)
            return

        if path.startswith("/screen/") and path.endswith(".png"):
            self._handle_screen(path, qs)
            return

        self._send(404, b"not found")

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/api/home/toggle":
            self._do_toggle()
            return
        if path.startswith("/api/live/"):
            self._do_live(path)
            return
        if path not in ("/api/setup/scan", "/api/setup/save"):
            self._send(404, b"not found")
            return
        srv = self.server
        if srv.setup_pin is None:
            self._json(403, {"error": "setup disabled"})
            return
        with srv.pin_lock:
            if time.monotonic() < srv.locked_until:
                self._json(429, {"error": "too many attempts, try again later"})
                return
            given = self.headers.get("X-TokPaper-Pin", "")
            ok = hmac.compare_digest(given.encode("utf-8"), srv.setup_pin.encode("utf-8"))
            if ok:
                srv.pin_fails = 0
            else:
                srv.pin_fails += 1
                if srv.pin_fails >= 5:
                    srv.pin_fails = 0
                    srv.locked_until = time.monotonic() + 60
        if not ok:
            self._json(403, {"error": "pin"})
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(415, {"error": "content-type must be application/json"})
            return
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._json(400, {"error": "content-length required"})
            return
        if n < 0 or n > MAX_BODY:
            self.close_connection = True
            self._json(413, {"error": "body too large"})
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "body must be a JSON object"})
            return
        try:
            if path == "/api/setup/scan":
                self._do_scan(body)
            else:
                self._do_save(body)
        except Exception as exc:
            self._json(500, {"error": f"internal error: {type(exc).__name__}"})

    def _live_ha(self):
        """Home Assistant config when live video is switched on (homeassistant.live_view = true), else None."""
        cfg = self.server.state.config
        if cfg is None and self.server.state.hub is not None:
            cfg = getattr(self.server.state.hub, "config", None)
        ha = (cfg or {}).get("homeassistant")
        return ha if ha and ha.get("live_view") is True else None

    def _do_live(self, path):
        """POST /api/live/{offer,keepalive,close}. Offer needs JSON + X-TokPaper (no cross-site starts)."""
        from .live import LIVE, LiveError
        ha = self._live_ha()
        if ha is None:
            self._json(403, {"error": "live view is off"})
            return
        if path not in ("/api/live/offer", "/api/live/keepalive", "/api/live/close"):
            self._send(404, b"not found")
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if path != "/api/live/close" and (ctype != "application/json" or self.headers.get("X-TokPaper") != "1"):
            self._json(403, {"error": "missing X-TokPaper header or JSON body"})
            return
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._json(400, {"error": "content-length required"})
            return
        if n < 0 or n > 64 * 1024:
            self.close_connection = True
            self._json(413, {"error": "body too large"})
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "body must be a JSON object"})
            return
        if path == "/api/live/close":
            LIVE.close(str(body.get("session") or ""))
            self._json(200, {"ok": True})
            return
        if path == "/api/live/keepalive":
            left = LIVE.keepalive(str(body.get("session") or ""))
            self._json(200 if left is not None else 410, {"ok": left is not None, "left_s": left})
            return
        eid, sdp = body.get("entity_id"), body.get("sdp")
        if not isinstance(eid, str) or not isinstance(sdp, str) or not sdp.startswith("v=0"):
            self._json(400, {"error": "entity_id and sdp required"})
            return
        allowed = {c["entity_id"] for c in LIVE.cameras(ha, self.server.state.snapshot.get("security"))}
        if eid not in allowed:
            self._json(403, {"error": "not a live camera"})
            return
        try:
            res = LIVE.offer(ha, eid, sdp, LIVE_MAX_S)
        except LiveError as exc:
            self._json(exc.code, {"error": str(exc)})
            return
        except Exception as exc:  # noqa: BLE001 - token never in the message
            msg = (str(exc) or type(exc).__name__)[:160]
            if ha.get("token"):
                msg = msg.replace(ha["token"], "***")
            self._json(502, {"error": "Home Assistant: " + msg})
            return
        self._json(200, res)

    def _do_toggle(self):
        srv = self.server
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._json(415, {"error": "content-type must be application/json"})
            return
        if self.headers.get("X-TokPaper") != "1":
            self._json(403, {"error": "missing X-TokPaper header"})
            return
        state = srv.state
        cfg = state.config
        if cfg is None and state.hub is not None:
            cfg = getattr(state.hub, "config", None)
        ha = (cfg or {}).get("homeassistant")
        if not ha or ha.get("control") is not True:
            self._json(403, {"error": "control disabled"})
            return
        try:
            n = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._json(400, {"error": "content-length required"})
            return
        if n < 0 or n > 4096:
            self.close_connection = True
            self._json(413, {"error": "body too large"})
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON"})
            return
        eid = body.get("entity_id") if isinstance(body, dict) else None
        if not isinstance(eid, str) or not eid:
            self._json(400, {"error": "entity_id required"})
            return
        from .sources.homeassistant import toggle_target
        try:
            domain, service = toggle_target(state.snapshot.get("home"), eid)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        item = next((i for i in ((state.snapshot.get("home") or {}).get("items") or []) if i.get("entity_id") == eid), {})
        guard = item.get("guard")
        if guard == "readonly":
            self._json(403, {"ok": False, "readonly": True})
            return
        if guard == "confirm" and body.get("confirm") is not True:
            self._json(428, {"ok": False, "confirm_required": True, "name": item.get("name")})
            return
        with srv.toggle_lock:
            now = time.monotonic()
            while srv.toggle_times and now - srv.toggle_times[0] >= 1.0:
                srv.toggle_times.popleft()
            if len(srv.toggle_times) >= 4:
                self._json(429, {"error": "too many toggles"})
                return
            srv.toggle_times.append(now)
            last = srv.toggle_last.get(eid)
            if last is not None and now - last < 3.0:
                self._json(409, {"ok": False, "busy": True})
                return
            srv.toggle_last[eid] = now
            if len(srv.toggle_last) > 256:
                for k in [k for k, v in srv.toggle_last.items() if now - v >= 3.0]:
                    del srv.toggle_last[k]
        hub = state.hub
        try:
            if hub is None:
                raise RuntimeError("homeassistant not configured")
            hub.ha_service(domain, service, eid)
        except Exception:
            self._json(502, {"error": "homeassistant call failed"})
            return
        state.override_state(eid, "on" if service == "turn_on" else "off")
        threading.Thread(target=state.refresh, daemon=True).start()
        self._json(200, {"ok": True, "entity_id": eid})

    def _do_scan(self, body: dict):
        from .setup import ScanError, expand_targets
        targets = body.get("targets")
        if not isinstance(targets, str):
            self._json(400, {"error": "targets must be a string"})
            return
        try:
            result = self.server.scanner(expand_targets(targets))
        except ScanError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, result)

    def _do_save(self, body: dict):
        from .config import ConfigError, config_to_toml, load_config
        srv = self.server
        if srv.config_path is None:
            self._json(409, {"error": "no config file configured"})
            return
        state = srv.state
        cur = state.config or _empty_config()
        with srv.save_lock:
            body = copy.deepcopy(body)
            # keep the PIN that lives in the config file (never sent to the browser)
            if isinstance(body.get("server"), dict):
                pin = (cur.get("server") or {}).get("setup_pin")
                if pin is not None and body["server"].get("setup_pin") is None:
                    body["server"]["setup_pin"] = pin
            env = dict(os.environ)
            for sect, key, refkey in (("proxmox", "token_secret", "token_secret_ref"), ("homeassistant", "token", "token_ref")):
                px, cpx = body.get(sect), cur.get(sect)
                if not isinstance(px, dict):
                    continue
                if px.get(key) == MASK:
                    if cpx:
                        px[key] = cpx.get(key)
                        if cpx.get(refkey):
                            px[refkey] = cpx[refkey]
                        else:
                            px.pop(refkey, None)
                    else:
                        px[key] = ""
                else:
                    px.pop(refkey, None)
                ref = px.get(refkey)
                if isinstance(ref, str) and ref.startswith("env:") and cpx:
                    env.setdefault(ref[4:].strip(), cpx.get(key) or "")
            try:
                text = config_to_toml(body)
                new = load_config(text=text, environ=env)
            except ConfigError as exc:
                self._json(400, {"error": str(exc)})
                return
            except (TypeError, KeyError, AttributeError, ValueError) as exc:
                self._json(400, {"error": f"invalid config: {exc}"})
                return
            path = os.path.abspath(srv.config_path)
            d = os.path.dirname(path)
            try:
                fd, tmp = tempfile.mkstemp(dir=d, prefix=".tokpaper-", suffix=".tmp")
                try:
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(text)
                        fh.flush()
                        os.fsync(fh.fileno())
                    if os.path.exists(path):
                        bak = path + ".bak"
                        btmp = tempfile.mkstemp(dir=d, prefix=".tokpaper-", suffix=".bak")
                        os.close(btmp[0])
                        with open(path, "rb") as src, open(btmp[1], "wb") as dst:
                            dst.write(src.read())
                        os.chmod(btmp[1], 0o600)
                        os.replace(btmp[1], bak)
                    os.replace(tmp, path)
                except BaseException:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                    raise
            except OSError as exc:
                self._json(500, {"error": f"cannot write config: {exc.strerror or 'error'}"})
                return
            state.reconfigure(new)
        self._json(200, {"ok": True, "screens": available_screens(state.snapshot)})

    def _handle_screen(self, path: str, qs: dict):
        name = path[len("/screen/"):-len(".png")]
        if name not in SCREENS:
            self._send(404, b"unknown screen")
            return

        parsed = self._parse_common_params(qs)
        if parsed is None:
            return
        w, h, theme, shift = parsed

        bat_vals = qs.get("bat")
        bat = None
        if bat_vals:
            try:
                b = int(bat_vals[0])
            except (ValueError, TypeError):
                self._send(400, "bad parameter: bat".encode("utf-8"))
                return
            if b < 0 or b > 100:
                self._send(400, "parameter bat out of range 0..100".encode("utf-8"))
                return
            bat = b

        chg_vals = qs.get("chg")
        chg = 0
        if chg_vals:
            try:
                chg = int(chg_vals[0])
            except (ValueError, TypeError):
                self._send(400, "bad parameter: chg".encode("utf-8"))
                return
            if chg not in (0, 1):
                self._send(400, "bad parameter: chg (must be 0 or 1)".encode("utf-8"))
                return

        battery = (bat, bool(chg)) if bat is not None else None
        snap = self.server.state.snapshot
        now = self.server.now_fn()

        try:
            img = render(name, snap, w=w, h=h, theme=theme, now=now, shift=shift, battery=battery)
            png = to_png(img)
        except Exception as exc:
            self._send(500, f"render error: {exc}".encode("utf-8"))
            return

        self._send(200, png, "image/png")

    def _parse_common_params(self, qs: dict) -> tuple[int, int, str, tuple[int, int]] | None:
        """Parse w, h, theme, shift from query string. Returns (w, h, theme, shift) or None on error (400 sent)."""

        def _req_int(key: str) -> int | None:
            vals = qs.get(key)
            if not vals:
                self._send(400, f"missing parameter: {key}".encode("utf-8"))
                return None
            try:
                return int(vals[0])
            except (ValueError, TypeError):
                self._send(400, f"bad parameter: {key}".encode("utf-8"))
                return None

        w = _req_int("w")
        if w is None or w < 200 or w > 4096:
            if w is not None:
                self._send(400, "parameter w out of range 200..4096".encode("utf-8"))
            return None
        h = _req_int("h")
        if h is None or h < 200 or h > 4096:
            if h is not None:
                self._send(400, "parameter h out of range 200..4096".encode("utf-8"))
            return None

        theme_vals = qs.get("theme")
        theme = theme_vals[0] if theme_vals else "dark"
        if theme not in ("dark", "paper", "paper-color"):
            self._send(400, f"bad parameter: theme (must be one of dark, paper, paper-color)".encode("utf-8"))
            return None

        shift_vals = qs.get("shift")
        shift = (0, 0)
        if shift_vals:
            sv = shift_vals[0]
            if sv == "auto":
                m = int(self.server.clock() // 60)
                s = max(2, min(w, h) // 200)
                dx = ((m % 9) % 3 - 1) * s
                dy = ((m % 9) // 3 - 1) * s
                shift = (dx, dy)
            else:
                parts = sv.split(",")
                if len(parts) != 2:
                    self._send(400, "bad parameter: shift (expected dx,dy or 'auto')".encode("utf-8"))
                    return None
                try:
                    dx, dy = int(parts[0]), int(parts[1])
                except (ValueError, TypeError):
                    self._send(400, "bad parameter: shift (expected integers)".encode("utf-8"))
                    return None
                if abs(dx) > 40 or abs(dy) > 40:
                    self._send(400, "parameter shift out of range -40..40".encode("utf-8"))
                    return None
                shift = (dx, dy)

        return (w, h, theme, shift)

    def _handle_clock(self, qs: dict):
        """Handle /api/clock.json endpoint."""
        parsed = self._parse_common_params(qs)
        if parsed is None:
            return
        w, h, theme, shift = parsed

        now = self.server.now_fn()
        try:
            info = clock_info(w=w, h=h, theme=theme, now=now, shift=shift)
        except Exception as exc:
            self._send(500, f"clock_info error: {exc}".encode("utf-8"))
            return

        self._send(200, json.dumps(info).encode("utf-8"), "application/json")


def _server_name(cfg) -> str:
    import socket
    n = ((cfg or {}).get("server") or {}).get("name")
    return n if isinstance(n, str) and n else socket.gethostname()


def _empty_config() -> dict:
    return {"server": {"name": None, "host": "0.0.0.0", "port": 8090, "refresh_s": 10, "screens": None, "setup_pin": None},
            "weather": None, "hosts": [], "engines": [], "proxmox": None, "services": []}


def make_server(host: str, port: int, state: State, *, clock=time.time, now_fn=datetime.now,
                config_path=None, setup_pin=None, scanner=None, geocoder=None) -> http.server.ThreadingHTTPServer:
    """Create and return a ThreadingHTTPServer serving TokPaper endpoints."""
    if scanner is None or geocoder is None:
        from . import setup as _setup
        scanner = scanner or _setup.scan
        geocoder = geocoder or _setup.geocode
    server = http.server.ThreadingHTTPServer((host, port), _Handler)
    server.state = state
    state.clock = clock
    server.clock = clock
    server.now_fn = now_fn
    server.config_path = config_path
    server.setup_pin = str(setup_pin) if setup_pin is not None else None
    server.scanner = scanner
    server.geocoder = geocoder
    server.pin_lock = threading.Lock()
    server.save_lock = threading.Lock()
    server.toggle_lock = threading.Lock()
    server.toggle_times = collections.deque()
    server.toggle_last = {}
    server.pin_fails = 0
    server.locked_until = 0.0
    return server
