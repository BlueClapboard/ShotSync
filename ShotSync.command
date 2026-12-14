#!/bin/bash
# ShotSync for macOS: opens the launcher in the browser (double click in the Finder).
# The portable version uses its own Python (folder "python") and tools (folder "tools": ffmpeg, MKVToolNix); otherwise, the
# ones installed in the system.
cd "$(dirname "$0")" || exit 1
# files downloaded from the internet are marked by macOS and their programs would be blocked one by one:
# the mark is removed from the folder of ShotSync only
xattr -dr com.apple.quarantine . 2>/dev/null
if [ -x python/bin/python3 ]; then PY=python/bin/python3; else PY=python3; fi
"$PY" -m shotsync.launcher || read -r -p "Press Enter to close..."
