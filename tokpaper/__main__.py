# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
"""TokPaper command line: check-config, detect, snapshot, agent, serve, render."""

from __future__ import annotations

import argparse
import json
import sys


def _summary(cfg: dict) -> str:
    parts = [f"{len(cfg['hosts'])} hosts", f"{len(cfg['engines'])} engines"]
    if cfg["proxmox"]:
        parts.append("proxmox")
    parts.append(f"{len(cfg['services'])} services")
    if cfg["weather"]:
        parts.append("weather")
    return "OK: " + ", ".join(parts)


def _load(path: str):
    from .config import ConfigError, load_config
    try:
        return load_config(path)
    except ConfigError as exc:
        print(f"ConfigError: {exc}", file=sys.stderr)
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tokpaper", description="TokPaper: e-reader homelab and local-AI dashboard data layer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-config", help="validate a config file")
    p.add_argument("file")
    p = sub.add_parser("detect", help="probe the listed hosts and print a suggested config")
    p.add_argument("hosts", nargs="+", metavar="HOST")
    p = sub.add_parser("snapshot", help="print one snapshot as JSON")
    p.add_argument("--config", required=True)
    p = sub.add_parser("agent", help="run the per-host stats agent")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9077)
    p.add_argument("--mount", action="append", metavar="PATH", help="mount point to report (repeatable)")
    p = sub.add_parser("serve", help="run the HTTP server")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--config", metavar="FILE")
    g.add_argument("--demo", action="store_true")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--no-discovery", action="store_true", help="do not answer LAN discovery probes (UDP 48090)")
    p.add_argument("--no-setup", action="store_true", help="disable the web setup page's write/scan endpoints")
    p = sub.add_parser("render", help="render one PNG screen")
    p.add_argument("screen")
    g2 = p.add_mutually_exclusive_group(required=True)
    g2.add_argument("--config", metavar="FILE")
    g2.add_argument("--demo", action="store_true")
    p.add_argument("--w", type=int, required=True)
    p.add_argument("--h", type=int, required=True)
    p.add_argument("--theme", default="dark")
    p.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    if args.cmd == "check-config":
        cfg = _load(args.file)
        if cfg is None:
            return 2
        print(_summary(cfg))
        return 0
    if args.cmd == "detect":
        from .detect import detect, to_toml
        print(to_toml(detect(args.hosts), args.hosts))
        return 0
    if args.cmd == "snapshot":
        cfg = _load(args.config)
        if cfg is None:
            return 2
        from .hub import Hub
        print(json.dumps(Hub(cfg).snapshot(), indent=2))
        return 0
    if args.cmd == "agent":
        from . import agent
        mounts = tuple(args.mount or ["/"])
        server = agent.make_server(args.host, args.port, lambda: agent.collect(mounts))
        print(f"tokpaper agent listening on {args.host}:{args.port} (GET /stats)", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
        return 0
    if args.cmd == "serve":
        from .demo import demo_snapshot
        from .server import State, make_server
        setup_pin = None
        config_path = None
        if args.demo:
            state = State(snapshot_fn=lambda: demo_snapshot(int(__import__("time").time()) - 3), refresh_s=10)
            port = args.port or 8090
        else:
            import os
            from .config import load_config
            from .hub import Hub
            from .camcache import CACHE
            from .doorcache import CACHE as DOORS
            if os.path.exists(args.config):
                cfg = _load(args.config)
                if cfg is None:
                    return 2
            else:
                cfg = load_config(text="")
            config_path = args.config
            state = State(config=cfg, hub=Hub(cfg, cams=CACHE, doors=DOORS), refresh_s=cfg["server"]["refresh_s"])
            port = args.port or cfg["server"]["port"]
            if not args.no_setup:
                setup_pin = cfg["server"].get("setup_pin")
                generated = setup_pin is None
                if generated:
                    import secrets
                    setup_pin = "%06d" % secrets.randbelow(1000000)
        state.start()
        srv = make_server(args.host, port, state, config_path=config_path, setup_pin=setup_pin)
        shown = args.host
        if shown in ("0.0.0.0", "::", ""):
            shown = "localhost"
            try:
                import socket
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as _s:
                    _s.connect(("10.255.255.255", 1))  # UDP connect sends no traffic
                    shown = _s.getsockname()[0] or "localhost"
            except Exception:
                shown = "localhost"
        if setup_pin is not None:
            pin_part = f"setup PIN {setup_pin}" if generated else "setup PIN from config"
            print(f"TokPaper running: http://{shown}:{port}/  \u00b7  setup: http://{shown}:{port}/setup  \u00b7  {pin_part}", flush=True)
        else:
            print(f"TokPaper running: http://{shown}:{port}/  (setup disabled)", flush=True)
        responder = None
        if not args.no_discovery:
            from .discovery import Responder
            try:
                responder = Responder(port, name=((state.config or {}).get("server") or {}).get("name"))
                responder.start()
            except OSError as exc:
                print(f"warning: discovery disabled, UDP port {48090} unavailable ({exc.strerror or exc})", flush=True)
                responder = None
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if responder is not None:
                responder.stop()
            state.stop()
            srv.server_close()
        return 0
    if args.cmd == "render":
        from .demo import demo_snapshot
        from .render import render, to_png
        if args.demo:
            snap = demo_snapshot(int(__import__("time").time()) - 3)
        else:
            cfg = _load(args.config)
            if cfg is None:
                return 2
            from .hub import Hub
            snap = Hub(cfg).snapshot()
        img = render(args.screen, snap, w=args.w, h=args.h, theme=args.theme)
        png = to_png(img)
        out = args.out or (args.screen + ".png")
        with open(out, "wb") as f:
            f.write(png)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
