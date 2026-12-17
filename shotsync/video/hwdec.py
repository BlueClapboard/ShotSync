"""Video decoding on the graphics card (NVIDIA NVDEC, AMD/Intel through D3D11/DXVA2 or Quick Sync, Apple
VideoToolbox): ffmpeg's '-hwaccel auto' uses the card's video decoder, a part of it made only for that, and gives
the frames back to the processor for the rest (greyscale, scaling). H.264, HEVC and MPEG-2 decode exactly the
same pictures as on the processor, but the card gives them in its own pixel format (NV12, P010...), and
ffmpeg's conversions from it round differently: native() converts them back to the video's own format first,
so the frames are the same, bit for bit, as decoded on the processor. If the card or the format cannot,
ffmpeg decodes on the processor as before. SHOTSYNC_CPU_DECODE=1 turns it off."""

from __future__ import annotations

import os
import subprocess
import sys

_FMT: dict = {}
_HIDDEN = 0x08000000 if sys.platform == "win32" else 0  # no console window


def hw() -> list:
    """The ffmpeg input options for decoding on the graphics card (before -i)."""
    return [] if os.environ.get("SHOTSYNC_CPU_DECODE") else ["-hwaccel", "auto"]


def native(path) -> str:
    """The start of a filter chain ("format=yuv420p,") that turns the card's frames into the pixel format of the
    video's first picture stream, as the processor decodes it ("" when decoding on the processor)."""
    if not hw():
        return ""
    key = str(path)
    if key not in _FMT:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt",
                            "-of", "csv=p=0", key], capture_output=True, text=True, creationflags=_HIDDEN, check=False)  # fmt: skip
        fmt = r.stdout.strip().split("\n")[0].strip()
        _FMT[key] = f"format={fmt}," if fmt and all(c.isalnum() or c == "_" for c in fmt) else ""
    return _FMT[key]
