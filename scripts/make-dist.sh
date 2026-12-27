#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 TokPaper contributors
# Build dist/tokpaper-plugin-<version>.zip (KOReader plugin) and, if `build` is available, the sdist.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
version="$(python3 -I -c 'import re,pathlib; print(re.search(r"__version__\s*=\s*\"([^\"]+)\"", pathlib.Path("tokpaper/__init__.py").read_text()).group(1))')"

mkdir -p dist
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir "$stage/tokpaper.koplugin"
cp plugin/tokpaper.koplugin/main.lua plugin/tokpaper.koplugin/_meta.lua LICENSE "$stage/tokpaper.koplugin/"

zip="$root/dist/tokpaper-plugin-$version.zip"
rm -f "$zip"
python3 -I - "$stage" "$zip" <<'PY'
import sys, zipfile, os
stage, out = sys.argv[1:3]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("main.lua", "_meta.lua", "LICENSE"):
        z.write(os.path.join(stage, "tokpaper.koplugin", name), "tokpaper.koplugin/" + name)
PY
echo "built $zip"

if python3 -c 'import build' 2>/dev/null; then
    python3 -m build --sdist --outdir dist .
else
    echo "python 'build' module not available; skipping sdist (pip install build)"
fi
