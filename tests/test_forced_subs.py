"""Forced subtitles (output/forced_subs): the lines where the reference audio plays, the rule for the lines on the
edge of a range, the changes made by hand, the file written and its name."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shotsync.output import forced_subs as fs  # noqa: E402

SRT = """1
00:00:01,000 --> 00:00:03,000
Ya llegamos.

2
00:00:09,000 --> 00:00:11,000
Corre.

3
00:00:12,000 --> 00:00:14,000
No mires atrás.

4
00:00:19,500 --> 00:00:21,500
¡Ahora!

5
00:00:30,000 --> 00:00:32,000
Se ha ido.
"""
# the reference audio plays in [10, 20): line 2 is 50 % in, line 3 all in, line 4 25 % in

ASS = """[Script Info]
Title: x

[V4+ Styles]
Format: Name, Fontname
Style: Default,Arial

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,nota
Dialogue: 0,0:00:12.00,0:00:14.00,Default,,0,0,0,,{\\i1}No mires\\Natrás, ya
Dialogue: 0,0:00:30.00,0:00:32.00,Default,,0,0,0,,Se ha ido.
"""

RANGES = [(10.0, 20.0)]


def chosen(rule="trim", edits=None):
    return fs.choose(fs.parse(SRT, "srt")["lines"], RANGES, rule, edits, frame=0.04)


def by_text(lines):
    return {x["text"]: x for x in lines}


def test_the_lines_of_srt_and_ass():
    p = fs.parse(SRT, "srt")
    assert p["kind"] == "srt" and [x["text"] for x in p["lines"]][:2] == ["Ya llegamos.", "Corre."]
    assert p["lines"][1]["a"] == 9.0 and p["lines"][1]["b"] == 11.0
    q = fs.parse(ASS, "ass")
    assert [x["text"] for x in q["lines"]] == ["No mires\natrás, ya", "Se ha ido."]  # (not the comment)
    assert any(h.startswith("Style: Default") for h in q["header"])


def test_the_ranges_where_the_reference_audio_plays():
    # the source audio covers [0, 10) and [20, 40): the reference audio plays in [10, 20) and from 40 to the end
    assert fs.reference_ranges([(0, 10), (20, 40)], [], 50) == [(10.0, 20.0), (40.0, 50.0)]
    # a range left silent in the editor is not reference audio
    assert fs.reference_ranges([(0, 10), (20, 40)], [(12, 14)], 40) == [(10.0, 12.0), (14.0, 20.0)]
    assert fs.reference_ranges([(5, 50)], [], 50) == [(0.0, 5.0)]  # (at the start of the film too)


def test_trim_cuts_the_lines_on_the_edge_at_the_edge_of_the_range():
    c = by_text(chosen("trim"))
    assert not c["Ya llegamos."]["on"] and c["Ya llegamos."]["place"] == "out"
    assert c["No mires atrás."]["on"] and (c["No mires atrás."]["start"], c["No mires atrás."]["end"]) == (12.0, 14.0)
    corre = c["Corre."]
    assert corre["on"] and corre["place"] == "edge" and (corre["start"], corre["end"]) == (10.0, 11.0)
    ahora = c["¡Ahora!"]
    assert ahora["on"] and (ahora["start"], ahora["end"]) == (19.5, 20.0)


def test_half_and_touch():
    half = by_text(chosen("half"))
    assert not half["Corre."]["on"] and not half["¡Ahora!"]["on"] and half["No mires atrás."]["on"]
    assert (half["Corre."]["start"], half["Corre."]["end"]) == (9.0, 11.0)  # (not cut)
    touch = by_text(chosen("touch"))
    assert touch["Corre."]["on"] and touch["¡Ahora!"]["on"] and (touch["¡Ahora!"]["start"], touch["¡Ahora!"]["end"]) == (19.5, 21.5)


def test_a_line_cut_shorter_than_a_frame_is_left_out():
    lines = fs.parse("1\n00:00:09,000 --> 00:00:10,020\nx\n", "srt")["lines"]
    assert not fs.choose(lines, RANGES, "trim", frame=0.04)[0]["on"]
    assert fs.choose(lines, RANGES, "trim", frame=0.01)[0]["on"]


def test_the_changes_by_hand():
    lines = fs.parse(SRT, "srt")["lines"]
    corre = next(x for x in lines if x["text"] == "Corre.")
    ya = next(x for x in lines if x["text"] == "Ya llegamos.")
    edits = fs.set_edit([], corre, on=False)
    edits = fs.set_edit(edits, ya, on=True)
    c = by_text(chosen("trim", edits))
    assert not c["Corre."]["on"] and c["Corre."]["edited"]
    assert c["Ya llegamos."]["on"] and (c["Ya llegamos."]["start"], c["Ya llegamos."]["end"]) == (1.0, 3.0)
    # stretched back to where it starts in the subtitles
    edits = fs.set_edit(edits, corre, on=None, start=9.25)
    c = by_text(chosen("trim", edits))
    assert c["Corre."]["on"] and (c["Corre."]["start"], c["Corre."]["end"]) == (9.25, 11.0)
    # an entry left with nothing is removed
    edits = fs.set_edit(edits, corre, start=None)
    assert [e["a"] for e in edits] == [1.0]


def test_the_file_written_has_only_the_lines_kept(tmp_path):
    out = tmp_path / "f.srt"
    n = fs.write(chosen("trim"), fs.parse(SRT, "srt"), out)
    assert n == 3
    text = out.read_text(encoding="utf-8")
    assert "00:00:10,000 --> 00:00:11,000\nCorre." in text and "Ya llegamos" not in text and "Se ha ido" not in text
    assert text.startswith("1\n00:00:10,000")
    p = fs.parse(ASS, "ass")
    out2 = tmp_path / "f.ass"
    assert fs.write(fs.choose(p["lines"], RANGES), p, out2) == 1
    t2 = out2.read_text(encoding="utf-8-sig")
    assert "Style: Default,Arial" in t2 and "Dialogue: 0,0:00:12.00,0:00:14.00,Default,,0,0,0,,{\\i1}No mires\\Natrás, ya" in t2
    assert "Se ha ido" not in t2


def test_the_name_of_the_file(tmp_path):
    track = {"kind": "track", "n": 3, "codec": "subrip", "language": "spa", "title": "Español completo"}
    assert fs.file_name("Peli.synced", track, "srt") == "Peli.synced.ref3.spa.forced.srt"
    assert fs.file_name("Peli.synced", fs.file_origin("D:/x/Peli completa.spa.srt"), "srt") == "Peli.synced.Peli completa.spa.forced.srt"
    assert fs.file_name("Peli.synced", {"kind": "file", "path": "Peli.srt", "language": "es"}, "ass") == "Peli.synced.Peli.spa.forced.ass"
    assert fs.file_name("P", fs.file_origin("Peli.spa.forced.srt"), "srt") == "P.Peli.spa.forced.srt"
    taken = [tmp_path / "a.spa.forced.srt"]
    assert fs.unique(tmp_path / "a.spa.forced.srt", taken).name == "a.spa.forced.2.srt"
    assert fs.unique(tmp_path / "b.srt", taken).name == "b.srt"


def test_picture_subtitles_cannot_be_used():
    assert fs.text_kind("hdmv_pgs_subtitle") is None and fs.text_kind("subrip") == "srt" and fs.text_kind("ass") == "ass"
    try:
        fs.read_origin({"kind": "track", "n": 0, "codec": "hdmv_pgs_subtitle"}, "x.mkv")
    except ValueError:
        pass
    else:
        raise AssertionError("picture subtitles read")


def test_an_external_file_is_read_whatever_its_encoding(tmp_path):
    f = tmp_path / "Peli.spa.srt"
    f.write_bytes("1\n00:00:12,000 --> 00:00:13,000\nAtrás, señor\n".encode("cp1252"))
    p = fs.read_origin(fs.file_origin(f), None)
    assert p["lines"][0]["text"] == "Atrás, señor" and fs.file_origin(f)["language"] == "spa"


# --- the S1 track in the editor's model ------------------------------------------------------------------------


def editor_model(recipe=None):
    from shotsync.ui.editmodel import EditModel

    fps = 25.0
    raw = {
        "ratio": 1.0, "source_frames": 2000, "reference_frames": 2500,
        "segments": [{"a0": 0, "a1": 999, "offset_frames": 0}, {"a0": 1000, "a1": 1999, "offset_frames": 500}],
        "audio": [{"start": 0.0, "end": 10.0, "A": 0.0, "measured": "waveform"},
                  {"start": 20.0, "end": 100.0, "A": 20.0, "measured": "waveform"}],
        "blanks": [],
    }  # fmt: skip
    if recipe:
        raw["forced_subs"] = recipe
    m = EditModel(raw, fps, 2500 / fps)
    return m


def test_the_model_chooses_the_lines_where_the_reference_audio_plays():
    origin = {"kind": "file", "path": "x.spa.srt", "language": "spa"}
    m = editor_model()
    assert m.d["forced"] == [] and "forced_subs" not in m.model and m.save_payload()["forced_subs"] is None
    m.do(m.forced_new, origin)
    assert m.model["forced_subs"]["rule"] == "trim" and m.dirty
    m.forced_parsed = {"origin": origin, **fs.parse(SRT, "srt")}
    m.derive()
    assert m.forced_ranges() == [(10.0, 20.0)]
    c = by_text(m.d["forced"])
    assert c["Corre."]["on"] and (c["Corre."]["start"], c["Corre."]["end"]) == (10.0, 11.0)
    assert not c["Ya llegamos."]["on"]


def test_the_changes_in_s1_are_undone_and_saved():
    origin = {"kind": "file", "path": "x.spa.srt", "language": "spa"}
    m = editor_model({"origin": origin, "rule": "trim", "edits": []})
    m.forced_parsed = {"origin": origin, **fs.parse(SRT, "srt")}
    m.derive()
    assert not m.dirty
    key = (9.0, 11.0)
    m.do(m.forced_toggle, key, False)
    assert not m.forced_line(key)["on"] and m.dirty
    assert m.save_payload()["forced_subs"]["edits"] == [{"a": 9.0, "b": 11.0, "on": False}]
    m.undo()
    assert m.forced_line(key)["on"] and not m.dirty
    m.do(m.forced_edges, key, 9.5, 11.0)  # stretched back
    x = m.forced_line(key)
    assert (x["start"], x["end"]) == (9.5, 11.0) and x["on"]
    m.do(m.forced_edges, key, 10.0, 11.0)  # back to where the rule leaves it: no change by hand
    assert m.model["forced_subs"]["edits"] == []
    m.do(m.forced_rule, "half")
    assert not m.forced_line(key)["on"]
    m.do(m.forced_remove)
    assert m.d["forced"] == [] and m.save_payload()["forced_subs"] is None



def test_the_quick_search_of_the_ranges_finds_what_the_plain_one_finds():
    import random

    rnd = random.Random(3)
    for _ in range(200):
        edges = sorted(rnd.uniform(0, 100) for _ in range(2 * rnd.randint(0, 8)))
        ranges = list(zip(edges[::2], edges[1::2]))
        a = rnd.uniform(-5, 100)
        b = a + rnd.uniform(0.01, 20)
        plain = [(max(a, r0), min(b, r1)) for r0, r1 in ranges if min(b, r1) - max(a, r0) > 1e-9]
        assert fs._pieces(a, b, ranges, [r1 for _r0, r1 in ranges]) == plain
