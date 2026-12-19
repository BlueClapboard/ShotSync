"""ui/options.py against the option logic of the former launcher page (app.js): the same options and values
give what the page gave (recorded in tests/fixtures/web_options.json before the web part was removed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shotsync.ui.data import program_options
from shotsync.ui.options import EXPORTS, TABS, Options, q

WEB = json.loads((Path(__file__).parent / "fixtures" / "web_options.json").read_text(encoding="utf-8"))
SRC_INFO = {"sub_tracks": [{"n": 2, "language": "spa", "title": "Forzados", "forced": True, "codec": "subrip", "text": True},
                           {"n": 3, "language": "eng", "title": "", "forced": False, "codec": "hdmv_pgs_subtitle", "text": False},
                           {"n": 4, "language": "eng", "title": "", "forced": False, "codec": "ass", "text": True}]}  # fmt: skip
CASES = [
    {},
    {"V": {"source": r"D:\v\a b.mkv", "reference": r"D:\v\b.mkv"}},
    {"V": {"source": r"D:\v\a.mkv", "reference": r"D:\v\b.mkv", "mkv": {"on": True, "val": ""}, "audio": {"on": True, "val": r"D:\o\x.wav"},
           "codec": "flac", "bits": "24", "speed": "1.04", "waveform_sync": False}, "has_analysis": True},
    {"V": {"source": "/a.mkv", "reference": "/b.mkv", "project": {"on": True, "val": "/b/FCP7XML/"}, "project_format": "fcpxml",
           "project_source_video": "gpu-h264", "project_audio_format": "aac", "csv": {"on": True, "val": ""}}},
    {"V": {"source": "/a.mkv", "reference": "/b.mkv", "subs_output": {"on": True, "val": ""}, "mkv": {"on": True, "val": "/o.mkv"},
           "sub": ["/s/one.srt:spa", "/s/two.srt:eng:forced"], "reference_sub": ["/t/x.srt"],
           "subs_off": {"mkv": ["s:2", "f:/s/two.srt"], "srt": []}, "codec_mkv": "ac3", "bitrate_mkv": {"on": True, "val": "640k"}},
     "info": {"source": SRC_INFO, "reference": None}},
    {"V": {"source": "/a.mkv", "reference": "", "speed": "", "csv": {"on": True, "val": " "}, "snapshots": {"on": True, "val": ""}, "analysis": {"on": True, "val": "/x.json"}},
     "has_analysis": True},
    {"V": {"source": "C:\\\\x\\\\", "reference": "C:\\\\y z\\\\", "priority": "low", "hw_decode": "off", "silent_gaps": True,
           "audio": {"on": True, "val": ""}, "codec": "opus"}},
]  # fmt: skip


@pytest.fixture(scope="module")
def options():
    return program_options("en")


def run_py(options, case):
    o = Options(options)
    o.V.update(json.loads(json.dumps(case.get("V", {}))))
    o.info = case.get("info") or {"source": None, "reference": None}
    o.has_analysis = bool(case.get("has_analysis"))
    a, e = o.build("analyse"), o.build("export")
    return {"analyse": {"args": a[0], "errors": a[1]}, "export": {"args": e[0], "errors": e[1]},
            "summary": {x["d"]: o.export_summary(x["d"]) for x in EXPORTS},
            "active": {d: o.is_active(d) for d in o.order}, "used": {d: o.is_used(d) for d in o.order},
            "subs": {"mkv": o.sub_choice("mkv"), "srt": o.sub_choice("srt")}, "items": o.sub_items(),
            "tabs": [o.tab_options(i) for i in range(len(TABS) + 1)], "advanced": o.advanced_changed(),
            "cmd": " ".join(q(x) for x in e[0])}  # fmt: skip


def test_same_as_the_page():
    js = WEB["results"]
    for i, case in enumerate(CASES):
        py = run_py(WEB["options"], case)
        for k in py:
            assert py[k] == js[i][k], f"case {i}, {k}"


def test_project_folder_follows_the_reference(options):
    o = Options(options)
    o.V["reference"] = r"D:\films\b.mkv"
    o.V["project_format"] = "otio"
    assert o.update_project_path() and o.V["project"]["val"] == "D:\\films\\OTIO\\"
    o.V["project_format"] = "aaf"
    assert o.update_project_path() and o.V["project"]["val"] == "D:\\films\\AAF\\"
    o.V["project"]["val"] = r"E:\mine"
    assert not o.update_project_path() and o.V["project"]["val"] == r"E:\mine"


def test_output_names_follow_the_videos():
    o = Options(program_options())
    o.V["reference"] = "D:\\films\\Film.mkv"
    o.update_auto_names()
    assert o.V["mkv"]["val"] == "D:\\films\\Film.synced.a1.mkv"
    assert o.V["audio"]["val"] == "D:\\films\\Film.synced.audio.a1.und.wav"
    assert o.V["subs_output"]["val"] == "D:\\films\\"
    o.info["source"] = {"audio": [{"language": "spa"}]}
    o.V["codec"] = "flac"
    assert o.update_auto_names() == ["audio"] and o.V["audio"]["val"] == "D:\\films\\Film.synced.audio.a1.spa.flac"
    o.info["source"] = {"audio": [{"language": "spa"}, {"language": "spa"}]}  # (two dubbings: the second one)
    o.V["source_track"] = 1
    assert sorted(o.update_auto_names()) == ["audio", "mkv"]
    assert o.V["mkv"]["val"].endswith("Film.synced.a2.mkv") and o.V["audio"]["val"].endswith("Film.synced.audio.a2.spa.flac")
    o.V["source_track"] = 0
    o.V["mkv"]["val"] = "E:\\mine.mkv"  # (chosen by hand: kept)
    o.V["codec"] = "ac3"
    o.update_auto_names()
    assert o.V["mkv"]["val"] == "E:\\mine.mkv" and o.V["audio"]["val"].endswith(".spa.ac3")
    o.V["reference"] = "D:\\other\\Two.mkv"  # (a new reference: all back to the automatic ones)
    o.forget_output_names()
    o.update_auto_names()
    assert o.V["mkv"]["val"] == "D:\\other\\Two.synced.a1.mkv" and o.V["subs_output"]["val"] == "D:\\other\\"
