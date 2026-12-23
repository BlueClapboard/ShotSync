"""ui/syncmodel.py against the sync bar and the list "To review" of the former launcher page (app.js): the same
analysis (saved, or growing from the events of a running analysis) gives what the page gave (recorded in
tests/fixtures/web_sync.json before the web part was removed)."""

from __future__ import annotations

import json
from pathlib import Path

from shotsync.ui.syncmodel import SyncModel

WEB = Path(__file__).parent / "fixtures" / "web_sync.json"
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


def test_same_as_the_page():
    js = json.loads(WEB.read_text(encoding="utf-8"))
    for i, case in enumerate(CASES):
        py = run_py(case)
        for k in py:
            assert py[k] == js[i][k], f"case {i}, {k}"


def test_segments_include_the_audio_with_no_picture():
    """The "Segments" and "Overlay" views: the source audio with no picture is a segment of its own, numbered in
    time order, only in the audio lane."""
    m = SyncModel()
    m.load({"ok": True, **SAVED, "found": [[40.0, 60.0]], "segments": [[0, 30.0, 1.2], [70.0, 600, 2.0]]})
    blocks = m.segment_blocks()
    assert [(b[0], b[3]) for b in blocks] == [(0, True), (40.0, False), (70.0, True)]
    assert blocks[1][2] == 1.2345  # (the offset of the audio there)
    assert [x[4] for x in m.segment_bars(0)] == ["1", "3"]
    assert [x[4] for x in m.segment_bars(1)] == ["1", "2", "3"]


def test_the_overlay_frames_the_audio_clips_as_the_editor_joins_them():
    """In "Overlay" the audio lane frames its own clips: pieces in a row with the same offset are one clip (one
    audio clip under several picture segments); a change of offset or a gap starts another."""
    m = SyncModel()
    m.load({"ok": True, **SAVED, "segments": [[0, 10.0, 1.0], [10.04, 20.0, 1.0], [20.04, 30.0, 1.04]],
            "audio": [[0, 10.02, "waveform", 1.0], [10.02, 20.02, "image", 1.0], [20.02, 30.0, "image", 1.04],
                      [32.0, 40.0, "waveform", 1.04]]})  # fmt: skip
    assert m.audio_blocks() == [(0, 20.02), (20.02, 30.0), (32.0, 40.0)]
    assert len([b for b in m.segment_blocks() if b[3]]) == 3
