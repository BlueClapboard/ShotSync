"""ui/options.py against the option logic of the launcher page (static/app.js), run in Node with the same
options (read from the program's own parser) and the same values."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from shotsync.launcher.server import program_options
from shotsync.ui.options import EXPORTS, TABS, Options, q

NODE = shutil.which("node")
HERE = Path(__file__).parent
SRC_INFO = {"sub_tracks": [{"n": 2, "language": "spa", "title": "Forzados", "forced": True, "codec": "subrip", "text": True},
                           {"n": 3, "language": "eng", "title": "", "forced": False, "codec": "hdmv_pgs_subtitle", "text": False},
                           {"n": 4, "language": "eng", "title": "", "forced": False, "codec": "ass", "text": True}]}  # fmt: skip
CASES = [
    {},
    {"V": {"source": r"D:\v\a b.mkv", "target": r"D:\v\b.mkv"}},
    {"V": {"source": r"D:\v\a.mkv", "target": r"D:\v\b.mkv", "mkv": {"on": True, "val": ""}, "audio": {"on": True, "val": r"D:\o\x.wav"},
           "codec": "flac", "bits": "24", "speed": "1.04", "waveform_sync": False}, "has_analysis": True},
    {"V": {"source": "/a.mkv", "target": "/b.mkv", "project": {"on": True, "val": "/b/FCP7XML/"}, "project_format": "fcpxml",
           "project_source_video": "gpu-h264", "project_audio_format": "aac", "csv": {"on": True, "val": ""}}},
    {"V": {"source": "/a.mkv", "target": "/b.mkv", "subs_output": {"on": True, "val": ""}, "mkv": {"on": True, "val": "/o.mkv"},
           "sub": ["/s/one.srt:spa", "/s/two.srt:eng:forced"], "target_sub": ["/t/x.srt"],
           "subs_off": {"mkv": ["s:2", "f:/s/two.srt"], "srt": []}, "codec_mkv": "ac3", "bitrate_mkv": {"on": True, "val": "640k"}},
     "info": {"source": SRC_INFO, "target": None}},
    {"V": {"source": "/a.mkv", "target": "", "speed": "", "csv": {"on": True, "val": " "}, "snapshots": {"on": True, "val": ""}, "analysis": {"on": True, "val": "/x.json"}},
     "has_analysis": True},
    {"V": {"source": "C:\\\\x\\\\", "target": "C:\\\\y z\\\\", "priority": "low", "hw_decode": "off", "silent_gaps": True,
           "audio": {"on": True, "val": ""}, "codec": "opus"}},
]  # fmt: skip


@pytest.fixture(scope="module")
def options():
    return program_options("en")


def run_js(options, cases):
    r = subprocess.run([NODE, str(HERE / "editor" / "run_app_js.js")], input=json.dumps({"options": options, "steps": cases}),
                       capture_output=True, text=True, check=True)  # fmt: skip
    return json.loads(r.stdout)


def run_py(options, case):
    o = Options(options)
    o.V.update(json.loads(json.dumps(case.get("V", {}))))
    o.info = case.get("info") or {"source": None, "target": None}
    o.has_analysis = bool(case.get("has_analysis"))
    a, e = o.build("analyse"), o.build("export")
    return {"analyse": {"args": a[0], "errors": a[1]}, "export": {"args": e[0], "errors": e[1]},
            "summary": {x["d"]: o.export_summary(x["d"]) for x in EXPORTS},
            "active": {d: o.is_active(d) for d in o.order}, "used": {d: o.is_used(d) for d in o.order},
            "subs": {"mkv": o.sub_choice("mkv"), "srt": o.sub_choice("srt")}, "items": o.sub_items(),
            "tabs": [o.tab_options(i) for i in range(len(TABS) + 1)], "advanced": o.advanced_changed(),
            "cmd": " ".join(q(x) for x in e[0])}  # fmt: skip


@pytest.mark.skipif(not NODE, reason="needs Node.js")
def test_same_as_the_page(options):
    js = run_js(options, CASES)
    for i, case in enumerate(CASES):
        py = run_py(options, case)
        for k in py:
            assert py[k] == js[i][k], f"case {i}, {k}"


def test_project_folder_follows_the_target(options):
    o = Options(options)
    o.V["target"] = r"D:\films\b.mkv"
    o.V["project_format"] = "otio"
    assert o.update_project_path() and o.V["project"]["val"] == "D:\\films\\OTIO\\"
    o.V["project_format"] = "aaf"
    assert o.update_project_path() and o.V["project"]["val"] == "D:\\films\\AAF\\"
    o.V["project"]["val"] = r"E:\mine"
    assert not o.update_project_path() and o.V["project"]["val"] == r"E:\mine"
