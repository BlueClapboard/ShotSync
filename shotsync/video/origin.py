"""Where the picture of a video starts in its file.

The analysis counts the frames of a video from its first picture (frame 0). Most files start their picture at the
start of the file, but some start it a little later (e.g. 0.043 s: the first picture of a 23.976 fps video one
frame after the audio). 'ffmpeg -ss t' and the audio count from the start of the file, so to reach frame f by its
time, or to turn a picture offset into an audio offset, the start of the picture is added: video_start(path).
"""

from __future__ import annotations

import json
import subprocess
import sys

_START: dict = {}
_HIDDEN = 0x08000000 if sys.platform == "win32" else 0  # no console window


def video_start(path) -> float:
    """Seconds from the start of the file (the origin of 'ffmpeg -ss' and of the audio) to the first picture of
    its video stream; 0 if it cannot be read."""
    key = str(path)
    if key not in _START:
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "stream=start_time:format=start_time", "-of", "json", key],
                capture_output=True, text=True, creationflags=_HIDDEN, check=False,
            ).stdout  # fmt: skip
            d = json.loads(out or "{}")
            streams = d.get("streams") or [{}]
            v = float(streams[0].get("start_time") or 0)
            f = float((d.get("format") or {}).get("start_time") or 0)
            _START[key] = max(0.0, v - f)
        except (OSError, ValueError, TypeError):
            _START[key] = 0.0
    return _START[key]


def frame_seek(path, frame: float, fps: float) -> float:
    """The time for 'ffmpeg -ss' that gives frame `frame` first: half a frame before it starts (ffmpeg gives the
    frames that start at the time asked or later), from the start of the file."""
    return max(0.0, video_start(path) + (frame - 0.5) / fps)


def picture_origin(source, reference, speed: float) -> float:
    """What turns a picture offset (reference frame n against source frame a, in reference seconds: n/fps - a/fps
    at the reference speed) into an audio offset (reference time against source time, both from the start of
    their files): the start of the reference picture minus the start of the source picture at the reference
    speed. 0 when both pictures start at the start of their files."""
    return video_start(reference) - speed * video_start(source)
