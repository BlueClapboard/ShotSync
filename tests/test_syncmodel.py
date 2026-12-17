"""ui/syncmodel.py against the sync bar and the list "To review" of the launcher page (static/app.js), run in
Node with the same analysis (saved, or growing from the events of a running analysis)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shotsync.ui.syncmodel import SyncModel

NODE = shutil.which("node")
HERE = Path(__file__).parent
FPS = 24000 / 1001
SAVED = {"fps": FPS, "source_fps": 25.0, "duration": 600.0,
         "segments": [[0, 100.5, 1.234], [100.5, 320.25, -0.5005], [321.0, 600, 2.0]],
         "differences": [[100.5, 100.5417, "missing_from_source", 2], [320.25, 321.0, "replaced", 0], [400.0, 400.0, "extra_in_source", 5],
                         [450.0, 450.2, "repeated_in_source", 0], [500.0, 500.1, "missing_from_source", 3]],
         "audio": [[0, 99.0, "waveform", 1.2345], [99.0, 100.5, "image", 1.2345], [100.5, 300.0, "waveform", -0.5],
                   [300.0, 320.25, "unverified", -0.5], [321.0, 420.0, "waveform", 2.0005], [420.0, 590.0, "image", 2.0]],
         "splices": [[100.52, 0.02, False], [400.01, 0.0, True], [500.05, 0.01, True]], "found": [[592.0, 593.5]],
         "markers": [], "audioFinal": True}  # fmt: skip
EVENTS = [{"kind": "start", "duration": 300.0, "fps": 25.0, "source_fps": 24.0}, {"kind": "phase", "name": "video"},
          {"kind": "video_segment", "segment": [0, 50.0, 0.5]}, {"kind": "video_segment", "segment": [50.0, 120.0, 0.52]},
          {"kind": "video_position", "at": 150.0, "open": 120.0}, {"kind": "phase", "name": "refine"},
          {"kind": "video_live", "segments": [[0, 49.96, 0.5]], "at": 60.0},
          {"kind": "audio", "ranges": [[0, 40, "waveform", 0.5], [40, 49.9, "unverified", 0.5]], "final": False}]  # fmt: skip
CASES = [{"model": SAVED}, {"events": EVENTS, "model": {"live": True}}, {"events": EVENTS[:5], "model": {"live": True}}, {}]


def run_py(case):
    m = SyncModel()
    c = json.loads(json.dumps(case))
    mod = c.get("model") or {}
    if mod.get("duration"):
        m.load({"ok": True, **mod})
    m.live = bool(mod.get("live"))
    for e in c.get("events") or []:
        m.apply_event(e)
    pic, aud = m.lanes()
    items, hidden = m.review_items()
    return {"pic": [list(x) for x in pic], "aud": [list(x) for x in aud], "summary": m.summary(), "items": items, "hidden": hidden,
            "tc": [m.tc(s) for s in (0, 1.5, 3725.04, 59.99)]}  # fmt: skip


@pytest.mark.skipif(not NODE, reason="needs Node.js")
def test_same_as_the_page():
    r = subprocess.run([NODE, str(HERE / "editor" / "run_sync_js.js")], input=json.dumps({"cases": CASES}),
                       capture_output=True, text=True, check=True)  # fmt: skip
    js = json.loads(r.stdout)
    for i, case in enumerate(CASES):
        py = run_py(case)
        for k in py:
            assert py[k] == js[i][k], f"case {i}, {k}"
