"""Machine-readable progress events for the graphical launcher.

When the ``SHOTSYNC_EVENTS`` environment variable is set, the program writes, between its normal messages,
lines ``@@EVENT {json}`` describing what the analysis has found so far (segments, differences, audio ranges)
and how far it has got. The launcher reads them to draw the sync bar while the analysis runs; the lines never
appear in its log. Without the variable nothing is written.
"""

from __future__ import annotations

import json
import os
import sys
import threading

_ENABLED = bool(os.environ.get("SHOTSYNC_EVENTS"))
_LOCK = threading.Lock()
_LAST_PROGRESS = {}


def enabled() -> bool:
    """Whether events are being written."""
    return _ENABLED


def emit(kind: str, **data) -> None:
    """Writes one event line (if events are enabled)."""
    if not _ENABLED:
        return
    line = "@@EVENT " + json.dumps({"kind": kind, **data}, ensure_ascii=False, separators=(",", ":"))
    with _LOCK:
        sys.stdout.write("\n" + line + "\n")
        sys.stdout.flush()


def progress(label: str, fraction: float, at: float | None = None) -> None:
    """Progress of the current step (0-1), written at most once per whole percent; at: the reference time (s)
    the step has reached, when the step walks along the film."""
    if not _ENABLED:
        return
    if fraction is None:  # (a step without a percentage: only what it is doing)
        _LAST_PROGRESS.pop(label, None)
        emit("progress", label=label, fraction=None, at=None if at is None else round(at, 3))
        return
    step = int(fraction * 100)
    if _LAST_PROGRESS.get(label) == step and fraction < 1:
        return
    _LAST_PROGRESS[label] = step
    emit("progress", label=label, fraction=round(float(fraction), 4), at=None if at is None else round(at, 3))


def segments_payload(segments: list, ratio: float, fps: float) -> list:
    """Video segments as reference times: [start, end, offset in seconds]."""
    return [
        [
            round(t.n(t.a0, ratio) / fps, 3),
            round((t.n(t.a1, ratio) + 1) / fps, 3),
            round(t.offset_frames / fps, 4),
        ]
        for t in segments
    ]


def differences_payload(diffs: list, fps: float) -> list:
    """Differences as reference times: [start, end, kind]."""
    return [
        [round(d["n0"] / fps, 3), round((d["n0"] + max(d["frames_dst"], 0)) / fps, 3), d["kind"]]
        for d in diffs
    ]


def audio_payload(segs: list) -> list:
    """Source audio ranges: [start, end, how it was measured, offset in seconds]."""
    return [[round(g.start, 3), round(g.end, 3), g.measured, round(g.A, 4)] for g in segs]
