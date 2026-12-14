#!/bin/sh
# ShotSync for Linux: opens the launcher in the browser.
# The portable version uses its own Python (folder "python") and tools (folder "tools": ffmpeg, MKVToolNix); otherwise, the
# ones installed in the system.
cd "$(dirname "$0")" || exit 1
if [ -x python/bin/python3 ]; then PY=python/bin/python3; else PY=python3; fi
exec "$PY" -m shotsync.launcher
