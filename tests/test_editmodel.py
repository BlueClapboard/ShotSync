"""The Qt editor's model (shotsync/ui/editmodel.py) gives the same edits as the former web editor (editor.js):
the same steps are run from the same analysis and the model is compared after every step with what the web
editor gave (recorded in tests/fixtures/web_editor.json before the web part was removed)."""

import json
import math
from pathlib import Path

import pytest

from shotsync.ui.editmodel import EditModel, Item


@pytest.fixture(autouse=True)
def audio_units(monkeypatch):
    """These edits were recorded with the audio moving by samples: the editor's audio units."""
    monkeypatch.setattr(EditModel, "sample_units", True)

WEB = Path(__file__).parent / "fixtures" / "web_editor.json"
FPS = 24000 / 1001


def analysis(ratio=1.0):
    """A small made-up analysis: three picture segments with gaps and a different offset each, source audio
    in pieces (two checked by the waveform, one by the picture only, one cut), a gain, fades, a changed
    crossfade, a range left silent, a level of the reference audio and markers."""
    return {
        "ratio": ratio, "source_frames": 2400, "reference_frames": 2600,
        "segments": [
            {"a0": 0, "a1": 599, "offset_frames": 12, "shots": 5, "confidence": 0.9},
            {"a0": 640, "a1": 1399, "offset_frames": 30, "shots": 8, "confidence": 0.8,
             "non_matching_shots": [[900, 3], [1300, 2]], "markers": [{"a": 700, "text": "x"}]},
            {"a0": 1450, "a1": 2350, "offset_frames": 70},
        ],
        "audio": [
            {"start": 0.5, "end": 10.0, "A": 0.5, "measured": "waveform", "confidence": 9},
            {"start": 10.0, "end": 14.0, "A": 0.5, "measured": "picture"},
            {"start": 14.0, "end": 25.0, "A": 1.25, "measured": "waveform", "gain_db": -3, "fade_in": 200},
            {"start": 25.0, "end": 40.0, "A": 1.25, "measured": "waveform", "cut": True, "xfade_out": 30,
             "markers": [{"s": 30.0, "text": "m"}]},
            {"start": 44.0, "end": 80.0, "A": 2.9, "measured": "unverified"},
            {"start": 82.0, "end": 100.0, "A": 2.95, "measured": "waveform", "fade_out": 500},
        ],
        "markers": [{"t": 12.0, "text": "mark"}],
        "gap_gains": [{"t": 42.0, "gain_db": 2}],
        "blanks": [[80.0, 81.0]],
    }


DURATION = 2600 / FPS

SCENARIOS = {
    "delete a clip, then the silence back to the reference audio": [
        {"sel": ["clip", 1]}, {"op": "remove"}, {"sel": ["gap", "audio", 15.0]}, {"op": "reference"}],
    "reference audio left silent, then source audio put there": [
        {"sel": ["gap", "audio", 42.0]}, {"op": "remove"}, {"sel": ["gap", "audio", 42.0]}, {"op": "fill"}],
    "use the reference audio instead of a clip": [{"sel": ["clip", 3]}, {"op": "clipreference"}],
    "delete a segment": [{"sel": ["segment", 1]}, {"op": "remove"}],
    "split a segment and a clip at the playhead": [
        {"pos": 40.0, "sel": ["segment", 1]}, {"op": "split"}, {"pos": 20.0, "sel": ["clip", 1]}, {"op": "split"}],
    "split on the active tracks (Ctrl+K)": [{"pos": 50.0, "split_active": [True, True]},
                                            {"pos": 12.0, "split_active": [False, True]}],
    "ripple delete a segment, a clip and a silent range": [
        {"sel": ["segment", 0]}, {"ripple_delete": 1}, {"sel": ["clip", 1]}, {"ripple_delete": 1},
        {"sel": ["gap", "audio", 69.5]}, {"ripple_delete": 1}],
    "move a clip over another one, then a segment": [
        {"move": [["clip", 3]], "dt": 7.3}, {"move": [["segment", 2]], "dt": -3.0}],
    "move a clip and a segment together": [{"move": [["clip", 0], ["segment", 0]], "dt": 2.04}],
    "trim edges: normal, rolling and ripple": [
        {"edge": ["source", 0, "end", 8.0, False, False]}, {"edge": ["source", 1, "start", 12.0, True, False]},
        {"edge": ["picture", 1, "end", 50.0, False, True]}, {"edge": ["picture", 0, "start", 3.0, False, False]},
        {"edge": ["source", 3, "end", 70.0, False, True]}],
    "gain, fades and an automatic crossfade": [
        {"sel": ["clip", 0]}, {"op": "gainset", "args": [4.5]}, {"op": "gain", "args": [-1]},
        {"op": "fade", "args": ["out", 333.6]}, {"op": "fadetoggle", "args": [0]},
        {"sel": ["xfade", 1]}, {"op": "xfset", "args": [55.4]}, {"sel": ["xfade", 2]}, {"op": "remove"},
        {"sel": ["gap", "audio", 42.0]}, {"op": "gainset", "args": [-6]}],
    "slip and shift": [{"sel": ["segment", 1]}, {"op": "slip", "args": [5]}, {"sel": ["clip", 3]},
                       {"op": "shift", "args": [0.0417]}],
    "several items: gain, delete, ripple delete": [
        {"multi": [["clip", 0], ["clip", 2]]}, {"op": "gainset", "args": [2]},
        {"multi": [["clip", 1], ["segment", 2]]}, {"op": "remove"},
        {"multi": [["clip", 0], ["segment", 0]]}, {"ripple_delete": 1}],
    "slip, fades and ripple trim by dragging": [
        {"slip": ["picture", 1, 0.5]}, {"slip": ["source", 2, -0.0123]}, {"fade": [0, "in", 1.37]},
        {"fade": [0, "out", 13.2]}, {"fade": [0, "in", 0.5015]},
        {"rtrim": ["end", ["clip", 3], 60.0]}, {"rtrim": ["start", ["segment", 1], 30.0]}],
    "markers of the film and of the clips (M)": [
        {"mark": 5.0}, {"sel": ["segment", 1]}, {"mark": 33.3}, {"sel": ["clip", 1]}, {"mark": 20.02},
        {"mark": 20.02}, {"sel": ["clip", 1]}, {"op": "split", "pos": 21.0}],
    "undo and redo": [{"sel": ["clip", 2]}, {"op": "remove"}, {"sel": ["segment", 0]}, {"op": "remove"},
                      {"undo": 1}, {"undo": 1}, {"redo": 1}],
}


def run_js(name, ratio):
    """What the web editor gave for this scenario (recorded)."""
    return json.loads(WEB.read_text(encoding="utf-8"))[f"{name}|{ratio!r}"]


def pick(m: EditModel, s):
    if s[0] == "segment":
        return Item("segment", m.model["segments"][s[1]])
    if s[0] == "clip":
        return Item("clip", m.groups[s[1]]["frags"][0])
    if s[0] == "gap":
        lst = m.d["a1gaps"] if s[1] == "audio" else [[a, b, False] for a, b in m.gaps(m.d["segments"])]
        g = next(x for x in lst if x[0] <= s[2] < x[1])
        return Item("gap", track=s[1], a=g[0], b=g[1], blank=bool(g[2]))
    if s[0] == "xfade":
        x = [b for b in m.d["xfades"] if b["kind"] == "x"][s[1]]
        return Item("xfade", i=x["i"], key=x["key"])
    raise ValueError(s)


class AsTheWebEditor(EditModel):
    drag_leaves_silence = False  # (as the web editor did: the gap left was the reference audio)
    levels_follow_ranges = False  # (and the level of a reference range stayed at its time)


def run_py(raw, steps):
    m, out = AsTheWebEditor(raw, FPS, DURATION), []
    for st in steps:
        if st.get("pos") is not None:
            m.pos = st["pos"]
        if st.get("sel"):
            m.sel, m.msel = pick(m, st["sel"]), []
        if st.get("multi"):
            m.set_multi([pick(m, s) for s in st["multi"]])
        if st.get("op"):
            m.op(st["op"], *st.get("args", []))
        if st.get("ripple_delete"):
            m.ripple_delete()
        if st.get("split_active"):
            m.split_active(*st["split_active"])
        if st.get("move"):
            base = m.snapshot()
            items = [pick(m, s) for s in st["move"]]
            if len(items) > 1:
                m.set_multi(items)
            m.drag(base, m.move, m.sel_idx(items), st["dt"])
            m.end_drag(base)
        if st.get("edge"):
            row, i, side, t, roll, ripple = st["edge"]
            base = m.snapshot()
            m.drag(base, m.edge_to, row, i, side, m.snap_time(t), roll, ripple)
            m.end_drag(base)
        if st.get("slip"):
            row, i, dt = st["slip"]
            base = m.snapshot()
            m.drag(base, m.slip, row, i, dt)
            m.end_drag(base)
        if st.get("fade"):
            i, side, t = st["fade"]
            base = m.snapshot()
            a, b = m.span("source", i)
            m.drag(base, m.fade_to, i, side, t, abs(t * 1000 - (a if side == "in" else b) * 1000) <= 4)
            m.end_drag(base)
        if st.get("rtrim"):
            side, sel, pos = st["rtrim"]
            m.pos, m.sel = pos, pick(m, sel)
            m.ripple_trim(side, "picture" if sel[0] == "segment" else "source")
        if st.get("mark") is not None:
            m.pos = st["mark"]
            m.mark(max(0.0, min(DURATION - 1 / FPS, math.floor(st["mark"] * FPS + 1e-6) / FPS)))
        if st.get("undo"):
            m.undo()
        if st.get("redo"):
            m.redo()
        snap = json.loads(m.snapshot())
        if not snap.get("gap_eq"):  # (the web editor had no equalization)
            snap.pop("gap_eq", None)
        if not any(r["markers"] for r in (snap.get("refs") or {}).values()):  # (nor markers on V1 / A2)
            snap.pop("refs", None)
        for k in ("gap_offsets", "ref_cuts"):  # (nor reference clips moved)
            if not snap.get(k):
                snap.pop(k, None)
        out.append(snap)
    return out


def same(a, b, where="model"):
    if isinstance(a, dict) and isinstance(b, dict):
        assert sorted(a) == sorted(b), f"{where}: keys {sorted(a)} != {sorted(b)}"
        for k in a:
            same(a[k], b[k], f"{where}.{k}")
    elif isinstance(a, list) and isinstance(b, list):
        assert len(a) == len(b), f"{where}: {len(a)} items != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            same(x, y, f"{where}[{i}]")
    elif isinstance(a, bool) or isinstance(b, bool) or a is None or b is None or isinstance(a, str):
        assert a == b, f"{where}: {a!r} != {b!r}"
    else:
        assert math.isclose(a, b, rel_tol=0, abs_tol=1e-9), f"{where}: {a!r} != {b!r}"


@pytest.mark.parametrize("ratio", [1.0, 25 / (24000 / 1001)])
@pytest.mark.parametrize("name", list(SCENARIOS))
def test_same_edits_as_the_web_editor(name, ratio):
    raw = analysis(ratio)
    steps = SCENARIOS[name]
    js, py = run_js(name, ratio), run_py(raw, steps)
    assert len(js) == len(py)
    for k, (a, b) in enumerate(zip(js, py)):
        same(a, b, f"step {k} {steps[k]}")


def test_derived_plan():
    m = EditModel(analysis(), FPS, DURATION)
    assert len(m.groups) == 5  # pieces in a row with the same offset are one clip; a cut starts another
    assert m.d["audio"][0][2] == "waveform" and m.d["audio"][3][2] == "unverified"
    assert [g[2] for g in m.d["a1gaps"]].count(True) == 1  # the silent range
    assert any(x["kind"] == "x" and x["user"] for x in m.d["xfades"])  # the changed crossfade


def test_a_drag_leaves_silence():
    """Moving a clip or an edge: what it leaves without source audio is silence, not the reference audio; covered
    again, the silence goes."""
    m = EditModel(analysis(), FPS, DURATION)
    base = m.snapshot()
    m.drag(base, m.edge_to, "source", 0, "end", m.snap_time(8.0), False, False)
    m.end_drag(base)
    g = next(x for x in m.d["a1gaps"] if x[0] <= 10.0 < x[1])
    assert g[2] and g[0] < 8.1 and g[1] == 14.0  # (silent)
    assert next(x for x in m.d["a1gaps"] if x[0] <= 42.0 < x[1])[2] is False  # (the analysis' gap: reference audio)
    base = m.snapshot()
    m.drag(base, m.edge_to, "source", 0, "end", m.snap_time(14.0), False, False)
    m.end_drag(base)
    assert not any(x[0] <= 10.0 < x[1] for x in m.d["a1gaps"])  # (covered again)


def test_a_selection_with_clips_and_reference_audio():
    """Source clips and ranges with the reference audio selected together: Delete leaves the ranges silent, the gain
    reaches both (the ranges by their level set here), and moving them moves only the clips."""
    from shotsync.ui.editmodel import Item

    m = EditModel(analysis(), FPS, DURATION)
    gap = next(Item("gap", track="audio", a=a, b=b) for a, b, k in m.d["a1gaps"] if not k)
    clip = Item("clip", m.groups[0]["frags"][0])
    m.set_multi([clip, gap])
    assert len(m.sel_list()) == 2 and m.sel_idx(m.sel_list()) == {"picture": [], "source": [0]}
    m.op("gain", 2)
    assert m.gap_gain(gap) == 2 and float(m.groups[0]["frags"][0]["gain_db"]) == 2
    m.set_mixed_gains([clip.obj], [-1.0], [gap], [3.0])
    assert m.gap_gain(gap) == 3 and float(m.groups[0]["frags"][0]["gain_db"]) == -1
    m.set_multi([Item("clip", m.groups[0]["frags"][0]), gap])
    m.op("remove")
    assert any(k and a <= gap.a + 1e-6 and b >= gap.b - 1e-6 for a, b, k in m.d["a1gaps"])  # (silent now)


def test_the_level_of_a_reference_range_follows_it():
    """The level set for a range with the reference audio stays with it when its edges move (even when its old
    middle falls outside it)."""
    from shotsync.ui.editmodel import Item

    m = EditModel(analysis(), FPS, DURATION)
    a, b = next((a, b) for a, b, k in m.d["a1gaps"] if not k)
    m.sel = Item("gap", track="audio", a=a, b=b)
    m.op("gainset", 4)
    i = next(k for k, (s0, s1, *_r) in enumerate(m.d["audio"]) if abs(s0 - b) < 1e-6)  # the clip after it
    base = m.snapshot()
    m.drag(base, m.edge_to, "source", i, "start", m.snap_time(a + (b - a) * 0.3), False, False)
    m.end_drag(base)
    a2, b2 = next((x, y) for x, y, k in m.d["a1gaps"] if not k and x <= a + 1e-6 < y)
    assert b2 < (a + b) / 2  # (its old middle is now under the clip)
    assert m.gap_gain(Item("gap", track="audio", a=a2, b=b2)) == 4


def test_crossfades_centred_and_moved():
    """A crossfade is centred on its cut (as the export and the player make it), and dragged inside it moves,
    always over its cut and within half of each piece next to it."""
    from shotsync.audio.crossfade import split
    from shotsync.ui.editmodel import Item

    assert split(0.08, 0, 10, 10) == (0.04, 0.04)
    assert split(0.08, 0.04, 10, 10) == (0.0, 0.08)  # (moved all after the cut, at most)
    assert split(0.08, 0, 0.02, 10) == (0.01, 0.04)  # (never more than half of a short piece)
    m = EditModel(analysis(), FPS, DURATION)
    xf = next(x for x in m.d["xfades"] if x["kind"] == "x")
    assert abs((xf["t0"] + xf["t1"]) / 2 - xf["cut"]) < 1e-9
    sel = Item("xfade", i=xf["i"], key=xf["key"])
    ms = xf["ms"]
    m.xfade_place(sel, xf["t0"] + ms / 4000, xf["t1"] + ms / 4000)  # (a quarter of its length later)
    m.derive()
    xf2 = m.xfade_of(sel)
    assert abs(xf2["ms"] - ms) < 1.5 and abs((xf2["t0"] + xf2["t1"]) / 2 - xf2["cut"] - ms / 4000) < 0.0015
    m.xfade_place(sel, xf2["cut"] + 1, xf2["cut"] + 2)  # (never off its cut)
    m.derive()
    assert m.xfade_of(sel)["t0"] <= m.xfade_of(sel)["cut"] + 1e-9


def test_up_and_down_reach_the_start_and_the_end():
    """↑ / ↓ go through the edit points and always reach the start and the last frame of the film, even when
    nothing starts or ends there."""
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    m.model["segments"][0]["a0"] = 100  # (the film starts with nothing synced)
    m.derive()
    cuts = m.cuts()
    assert cuts[0] == 0.0 and min(a for a, *_r in m.d["segments"]) > 0
    assert cuts[-1] == pytest.approx(DURATION - 1 / FPS)


def test_moving_a_crossfade_keeps_its_length():
    """Dragged by its inside, a crossfade keeps its length: it stops when an edge reaches its cut (or half of the
    piece next to it), it never grows."""
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    b = next(x for x in m.d["xfades"] if x["kind"] == "x" and x["ms"] >= 10)
    sel = Item("xfade", i=b["i"], key=b["key"])
    base = m.snapshot()
    for dt in (0.003, 0.5, -0.5, 5.0):
        m.drag(base, lambda: m.xfade_move(sel, b["t0"], b["t1"], dt))
        x = m.xfade_of(sel)
        assert abs(x["ms"] - b["ms"]) < 1.01 and x["t0"] <= x["cut"] + 1e-9 <= x["t1"] + 2e-9
    m.drag(base, lambda: m.xfade_move(sel, b["t0"], b["t1"], 5.0))
    x = m.xfade_of(sel)
    assert abs(x["t0"] - x["cut"]) < 1e-3  # (as far as it goes: its left edge on the cut)
    m.drag(base, lambda: m.xfade_move(sel, b["t0"], b["t1"], -5.0))
    assert abs(m.xfade_of(sel)["t1"] - x["cut"]) < 1e-3


def test_the_clips_of_v1_and_a2_take_markers_only():
    """V1 and A2 (the reference): their one clip is selected for its markers (M), which move and are deleted as the
    others, and are kept; the clip itself cannot change."""
    from shotsync.ui.editmodel import Item

    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    m.sel = Item("ref", m.model["refs"]["reference"], track="reference")
    assert m.op("remove") == "This track belongs to the reference: it cannot be changed."
    m.pos = 3.0
    mk = m.mark(3.0)
    assert mk.kind == "marker" and mk.clip[0] == "reference" and m.marker_t(mk) == 3.0
    assert any(c[2] == "reference" for c in m.clip_marks())
    m.move_clip_marker("reference", mk.clip[1], mk.obj, 5.0)
    assert m.marker_t(mk) == 5.0
    m.move_clip_marker("reference", mk.clip[1], mk.obj, DURATION + 9)
    assert m.marker_t(mk) < DURATION
    m.move_clip_marker("reference", mk.clip[1], mk.obj, 5.0)
    saved = m.save_payload()["ref_markers"]
    assert saved == [{"row": "reference", "t": 5.0, "text": "", "color": m.MARKER_COLOR}]
    again = EditModel({**analysis(), "ref_markers": saved}, FPS, DURATION)
    again.derive()
    assert again.model["refs"]["reference"]["markers"][0]["t"] == 5.0 and not again.model["refs"]["frames"]["markers"]
    m.sel = mk
    m.op("remove")
    assert not m.model["refs"]["reference"]["markers"]
    m.undo()  # (back after an undo; M on the clip found again by its track)
    assert m.model["refs"]["reference"]["markers"]
    m.sel = Item("ref", None, track="frames")
    assert m.mark(1.0).clip[0] == "frames" and m.model["refs"]["frames"]["markers"]


def test_the_reference_audio_grows_into_a_silence():
    """The edge between a range with the reference audio and a silence moves both ways."""
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    a, b, _k = next(g for g in m.d["a1gaps"] if not g[2] and g[1] - g[0] > 1)
    mid = (a + b) / 2
    m.blank_add(mid, b)  # (silence after the middle)
    m.derive()
    m.blank_edge_to(mid, True, mid + 0.2)  # (the reference audio into the silence)
    assert [a, mid + 0.2, False] in [[round(x, 9) for x in g[:2]] + [g[2]] for g in m.d["a1gaps"]] or \
        any(abs(g[1] - (mid + 0.2)) < 1e-9 and not g[2] for g in m.d["a1gaps"])  # fmt: skip
    m.blank_edge_to(mid + 0.2, True, mid - 0.3)  # (the silence into the reference audio)
    assert any(abs(g[0] - (mid - 0.3)) < 1e-9 and g[2] for g in m.d["a1gaps"])
    m.blank_remove(0, DURATION)
    m.blank_add(a, mid)  # (silence before)
    m.derive()
    m.blank_edge_to(mid, False, mid - 0.25)
    assert any(abs(g[0] - (mid - 0.25)) < 1e-9 and not g[2] for g in m.d["a1gaps"])
    m.blank_edge_to(mid, False, a)  # (the reference audio fills the whole silence, however short)
    assert any(abs(g[0] - a) < 1e-9 and abs(g[1] - b) < 1e-9 and not g[2] for g in m.d["a1gaps"])


def test_a_reference_audio_clip_moved_and_slipped():
    """A reference audio clip moved takes its audio with it (offset = how far it went): where it was is left
    silent, where it lands it covers the source clips; slipped (tool Y, Alt+arrows), it stays and what plays in it
    moves. Both kept when saved, one step to undo."""
    from shotsync.ui.editmodel import Item

    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    gap = Item("gap", track="audio", a=40.0, b=44.0)
    assert m.gap_offset(gap) == 0.0
    base = m.snapshot()
    m.drag(base, m.ref_move, gap, 2.0)
    m.end_drag(base)
    g = m.sel
    assert (g.kind, round(g.a, 6), round(g.b, 6)) == ("gap", 42.0, 46.0) and m.gap_offset(g) == 2.0
    gaps = [(round(a, 6), round(b, 6), k) for a, b, k in m.d["a1gaps"]]
    assert (40.0, 42.0, True) in gaps and (42.0, 46.0, False) in gaps  # (silence where it was; it covers 44-46)
    assert all(not (a < 46 - 1e-6 and b > 42 + 1e-6) for a, b, *_r in m.d["audio"])
    rr = next(r for r in m.reference_ranges() if abs(r[0] - 42) < 1e-6)
    assert rr[6] == 2.0
    m.do(lambda: m.ref_slip(m.sel, -0.0125))
    assert abs(m.gap_offset(m.sel) - 1.9875) < 1e-9
    m.sel = Item("gap", track="audio", a=42.0, b=46.0)
    m.op("shift", 0.001)  # (Alt+Shift+→: 1 ms)
    assert abs(m.gap_offset(m.sel) - 1.9885) < 1e-9
    p = m.save_payload()
    assert p["gap_offsets"] == [{"a": 42.0, "b": 46.0, "D": 1.9885}]  # (no cut needed: silence on its left)
    again = EditModel({**analysis(), **{k: p[k] for k in ("audio", "blanks", "gap_offsets", "ref_cuts")}}, FPS, DURATION)
    again.derive()
    assert abs(again.gap_offset_at(42.0, 46.0) - 1.9885) < 1e-9
    m.undo()
    m.undo()
    m.undo()
    assert m.gap_offset_at(40.0, 44.0) == 0.0 and not m.model["ref_cuts"]


def test_moving_a_reference_clip_over_another_keeps_the_other_one():
    """A reference clip dropped over part of another one cuts it; what is left of the other one keeps its own
    offset; the edge of the moved one grows with its own audio when a source clip next to it is trimmed."""
    from shotsync.ui.editmodel import Item

    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    m.ref_slip(Item("gap", track="audio", a=100.0, b=DURATION), 0.5)  # (the last one: offset 0.5)
    m.ref_move(Item("gap", track="audio", a=81.0, b=82.0), 20.0)  # (onto 101-102)
    pieces = {(round(a, 6), round(b, 6)): round(m.gap_offset_at(a, b), 6) for a, b, k in m.d["a1gaps"] if not k}
    assert pieces[(101.0, 102.0)] == 20.0
    assert pieces[(100.0, 101.0)] == 0.5 and pieces[(102.0, round(DURATION, 6))] == 0.5
    # the source clip before the clip at 40-44 trimmed back: the clip grows with its own offset
    m.ref_slip(Item("gap", track="audio", a=40.0, b=44.0), 0.25)
    i = next(k for k, (a, b, *_r) in enumerate(m.d["audio"]) if abs(b - 40) < 1e-6)
    m.edge_to("source", i, "end", 38.0)
    assert abs(m.gap_offset_at(38.0, 44.0) - 0.25) < 1e-9


def test_original_and_waveform_sync():
    """Original / Waveform: the whole film (not the clips moved by hand), one clip (also moved by hand), undo;
    the clips stay where they are, only what plays in them changes."""
    raw = analysis()
    for g, pic in zip(raw["audio"], (0.48, 0.48, 1.2, 1.2, 2.9, None)):
        g["A_wave"] = g["A"]
        if pic is not None:
            g["A_picture"] = pic
    m = EditModel(raw, FPS, DURATION)
    assert m.sync_state() == "waveform"
    places = [(g["start"], g["end"]) for g in m.model["audio"]]
    m.set_sync("original")
    assert [g["A"] for g in m.model["audio"]] == [0.48, 0.48, 1.2, 1.2, 2.9, 2.95]  # (the last: no picture)
    assert [(g["start"], g["end"]) for g in m.model["audio"]] == places and m.sync_state() == "original"
    m.undo()
    assert [g["A"] for g in m.model["audio"]] == [0.5, 0.5, 1.25, 1.25, 2.9, 2.95]
    i = next(k for k, G in enumerate(m.groups) if G["frags"][0]["start"] == 14.0)  # a clip moved by hand
    for x in m.groups[i]["frags"]:
        x["A"] = 1.3
    m.derive()
    assert m.sync_of(m.groups[i]["frags"][0]) == "manual"
    m.set_sync("original")
    assert [g["A"] for g in m.model["audio"]][:4] == [0.48, 0.48, 1.3, 1.2]  # (the one moved by hand keeps it)
    m.set_sync("waveform", [Item("clip", m.groups[i]["frags"][0])])  # (one clip: also if moved by hand)
    assert [g["A"] for g in m.model["audio"]][:4] == [0.48, 0.48, 1.25, 1.2] and m.sync_state() == "mixed"
    assert all(x.get("edited") for x in m.groups[i]["frags"])


def test_without_two_syncs_there_is_nothing_to_choose():
    m = EditModel(analysis(), FPS, DURATION)  # (an analysis from before, or without waveform sync)
    assert m.sync_state() is None and m.sync_of(m.model["audio"][0]) is None
    before = [g["A"] for g in m.model["audio"]]
    assert m.set_sync("original") is None and [g["A"] for g in m.model["audio"]] == before


def test_the_unverified_picture_stays_when_its_audio_is_moved():
    """The unverified range of the picture (Sync bar, upper lane) stays on the reference timeline when the audio
    clip marked unverified is moved; where a segment of V2 now is, it is not drawn."""
    m = EditModel(analysis(), FPS, DURATION)
    before = m.unverified_picture_ranges()
    assert len(before) == 1 and before[0][0] == m.d["segments"][1][1] and before[0][1] == m.d["segments"][2][0]
    i = next(k for k, G in enumerate(m.groups) if G["frags"][0]["start"] == 44.0)
    m.move({"source": [i]}, 1.5)
    m.derive()
    assert m.model["audio"][4]["start"] == 45.5 and m.unverified_picture_ranges() == before


def test_in_the_video_units_the_audio_moves_by_frames(monkeypatch):
    """In the video units a move or a slip of the audio goes by whole frames; in the audio units, by samples."""
    m = EditModel.__new__(EditModel)
    m.fps = 24000 / 1001
    monkeypatch.setattr(EditModel, "sample_units", False)
    assert abs(m.unit_round(0.03) * m.fps - 1) < 1e-9
    monkeypatch.setattr(EditModel, "sample_units", True)
    assert abs(m.unit_round(0.03) - 0.03) < 1e-12
