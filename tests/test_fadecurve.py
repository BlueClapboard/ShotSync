"""The shapes of fades and crossfades (audio/fadecurve): the same curve in the export, the preview and the
editor, chosen in the editor."""

import shutil
import subprocess

import numpy as np
import pytest

from shotsync.audio import fadecurve
from shotsync.playback import graphs
from shotsync.ui.editmodel import EditModel, Item
from test_editmodel import DURATION, FPS, analysis


@pytest.mark.parametrize("kind", fadecurve.KINDS)
def test_the_curves_are_ffmpegs(kind):
    """The export's curve (numpy) is exactly ffmpeg's afade (the preview and the editor)."""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    sr = 8000
    for side in ("in", "out"):
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc=1:s={sr}:d=1", "-af",
                            f"afade=t={side}:st=0:d=1:curve={fadecurve.FFMPEG[kind]}", "-f", "f64le", "-"],
                           capture_output=True, check=True)  # fmt: skip
        y = np.frombuffer(r.stdout, np.float64)
        t = np.arange(len(y)) / sr
        assert np.abs(y - fadecurve.gain(kind, t if side == "in" else 1 - t)).max() < 1e-9


def test_the_shapes_go_from_silence_to_full():
    for kind in fadecurve.KINDS:
        g = fadecurve.gain(kind, np.linspace(0, 1, 101))
        assert g[0] < 1e-4 and abs(g[-1] - 1) < 1e-9 and np.all(np.diff(g) >= -1e-12)
    assert fadecurve.kind_of(None) == fadecurve.DEFAULT == "power" and fadecurve.kind_of("nonsense") == "power"


def test_the_editor_selects_a_fade_and_changes_its_shape():
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    fades = [x for x in m.d["xfades"] if x["kind"] in ("in", "out")]
    assert fades and all(x["curve"] == "power" for x in fades)
    f = fades[0]
    m.sel = Item("fade", i=f["i"], key=f["key"])
    assert m.fade_of(m.sel)["t0"] == f["t0"] and m.sel_range() is None
    m.op("curve", "exp")
    assert m.fade_of(m.sel)["curve"] == "exp"
    assert m.fade_frag(m.sel)["fade_" + f["key"] + "_curve"] == "exp"
    m.op("curve", "power")  # (the usual one: nothing kept)
    assert "fade_" + f["key"] + "_curve" not in m.fade_frag(m.sel)
    m.op("curve", "log")
    m.undo()
    assert m.d["xfades"][m.d["xfades"].index(next(x for x in m.d["xfades"] if x.get("i") == f["i"] and x["kind"] == f["kind"]))]["curve"] == "power"
    m.sel = Item("fade", i=f["i"], key=f["key"])
    m.op("curve", "gain")
    m.op("remove")  # the fade goes, with its shape; the clip is selected
    assert m.sel.kind == "clip" and not any(x.get("i") == f["i"] and x["kind"] == f["kind"] for x in m.d["xfades"])


def test_the_editor_changes_the_shape_of_a_crossfade():
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    b = next(x for x in m.d["xfades"] if x["kind"] == "x")
    m.sel = Item("xfade", i=b["i"], key=b["key"])
    m.op("curve", "gain")
    assert m.xfade_of(m.sel)["curve"] == "gain"
    assert m.xfade_frag(b["i"], b["key"])[b["key"] + "_curve"] == "gain"
    assert Item("xfade", i=b["i"], key=b["key"]).same(m.sel) and not Item("xfade", i=b["i"] + 1, key=b["key"]).same(m.sel)


def test_the_preview_plays_the_shapes(monkeypatch):
    info = {"audio": [(1, 48000)], "video": [0], "start": 0.0}
    monkeypatch.setattr(graphs, "_probe", lambda path: info)
    d = {"reference": {"frames": 750, "fps": 25}, "audio_speed": 1.0, "options": {}, "reference_gain": 1.0,
         "audio": [{"start": 0, "end": 10, "A": 0.0, "fade_in": 500},
                   {"start": 10, "end": 20, "A": 0.1}, {"start": 22, "end": 30, "A": 0.2}]}  # fmt: skip
    usual, _ = graphs.build_graph(d, "s.mkv", "t.mkv", 0.0, False, False)
    assert "curve=qsin" in usual and "c1=qsin:c2=qsin" in usual and "curve=exp" not in usual
    d["audio"][0]["fade_in_curve"] = "exp"
    d["audio"][1]["xfade_in_curve"] = "log"  # (its crossfade with the clip before)
    d["audio"][1]["xfade_out_curve"] = "gain"  # (with the reference audio after it)
    shaped, _ = graphs.build_graph(d, "s.mkv", "t.mkv", 0.0, False, False)
    assert "afade=t=in:st=0:d=0.500000:curve=exp" in shaped
    assert "c1=log:c2=log" in shaped and "c1=tri:c2=tri" in shaped
    inside, _ = graphs.build_graph(d, "s.mkv", "t.mkv", 0.2, False, False)  # (it starts inside the fade)
    assert "exp(-11.512925464970227" in inside


def test_the_shapes_are_saved_and_read_back(tmp_path):
    from shotsync.ui.editing import apply_edits

    d = {"source": {"path": "", "fps": FPS, "frames": 100}, "reference": {"fps": FPS, "frames": 100}, "segments": [],
         "audio": [], "ratio": 1.0}  # fmt: skip
    clips = [{"start": 0.0, "end": 2.0, "A": 0.0, "fade_in": 300, "fade_in_curve": "log"},
             {"start": 2.0, "end": 3.0, "A": 0.1, "xfade_in_curve": "gain"}]  # fmt: skip
    out = apply_edits(d, [], clips)
    assert out["audio"][0]["fade_in_curve"] == "log" and out["audio"][1]["xfade_in_curve"] == "gain"


def test_a_fade_type_dropped_on_a_cut_or_a_clip():
    """The Effects panel: a type dropped on a crossfade gives it that shape (a hard cut gets its crossfade back);
    on a clip, its fade in or out (500 ms if it had none, its length if it had one), selected; one step to undo."""
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    b = next(x for x in m.d["xfades"] if x["kind"] == "x")
    m.sel = Item("xfade", i=b["i"], key=b["key"])
    m.op("xfset", 0)  # a hard cut
    assert m.xfade_of(m.sel)["ms"] == 0
    m.apply_shape(("x", b["i"], b["key"]), "log")
    x = m.xfade_of(m.sel)
    assert m.sel.kind == "xfade" and x["curve"] == "log" and x["ms"] == x["auto"]
    m.undo()
    assert m.xfade_of(Item("xfade", i=b["i"], key=b["key"]))["ms"] == 0
    i = next(k for k, f in enumerate(m.d["audio_fades"]) if not f[1])  # a clip with no fade out
    m.apply_shape(("fade", i, "out"), "exp")
    f = m.fade_of(m.sel)
    assert m.sel.kind == "fade" and f["curve"] == "exp" and round((f["t1"] - f["t0"]) * 1000) == m.NEW_FADE_MS
    j = next(k for k, f in enumerate(m.d["audio_fades"]) if f[0])  # a clip with a fade in already
    before = m.d["audio_fades"][j][0]
    m.apply_shape(("fade", j, "in"), "gain")
    assert m.d["audio_fades"][j][0] == before and m.fade_of(m.sel)["curve"] == "gain"
