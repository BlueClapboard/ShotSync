"""The project with the audio effects of the final audio (--project-effects): the level of each clip, the fades and
the crossfades (project/effects), in the four formats; without the option, none."""

import glob
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from shotsync.project.effects import Effects, overlapped

ROOT = Path(__file__).resolve().parent.parent

PLAN = {
    "blocks": [
        dict(start=0.0, end=10.0, A=None, blank=False, D=0.0, gain_db=2.5, fade_in=0.0, fade_out=0.0,
             fade_in_curve="power", fade_out_curve="power"),
        dict(start=10.0, end=20.0, A=1.0, blank=False, D=0.0, gain_db=-3.0, fade_in=0.0, fade_out=0.5,
             fade_in_curve="power", fade_out_curve="gain"),
        dict(start=20.0, end=25.0, A=None, blank=False, D=0.0, gain_db=1.0, fade_in=0.01, fade_out=0.0,
             fade_in_curve="power", fade_out_curve="power"),
        dict(start=25.0, end=30.0, A=None, blank=False, D=0.2, gain_db=1.5, fade_in=0.0, fade_out=0.0,
             fade_in_curve="power", fade_out_curve="power"),
        dict(start=30.0, end=40.0, A=2.0, blank=False, D=0.0, gain_db=0.0, fade_in=0.0, fade_out=0.0,
             fade_in_curve="power", fade_out_curve="power"),
        dict(start=40.0, end=50.0, A=2.5, blank=False, D=0.0, gain_db=0.0, fade_in=0.0, fade_out=0.0,
             fade_in_curve="power", fade_out_curve="power"),
    ],
    "cuts": [dict(t=10.0, pre=0.04, post=0.04, curve="power"), dict(t=20.0, pre=0.0, post=0.0, curve="power"),
             dict(t=25.0, pre=0.04, post=0.04, curve="gain"), dict(t=30.0, pre=0.03, post=0.05, curve="power"),
             dict(t=40.0, pre=0.005, post=0.005, curve="power")],
}  # fmt: skip


def test_each_clip_takes_the_effects_of_the_final_audio():
    fx = Effects(PLAN, 0.02)
    ref1 = fx.clip(0.0, 10.0, "reference")
    assert ref1["gain_db"] == 2.5 and ref1["ext_out"] == 0.04 and ref1["fade_out"] == pytest.approx(0.08)
    src1 = fx.clip(10.0, 20.0, "source")  # (the crossfade with the reference audio: under it; the editor's fade out)
    assert src1["gain_db"] == -3.0 and src1["ext_in"] == 0.04 and src1["fade_in"] == pytest.approx(0.08)
    assert src1["fade_out"] == 0.5 and src1["fade_out_curve"] == "gain" and src1["ext_out"] == 0.0
    ref2 = fx.clip(20.0, 25.0, "reference")
    assert ref2["fade_in"] == 0.01 and ref2["x_in"] is None and ref2["ext_out"] == 0.0  # (a reference clip follows)
    ref3 = fx.clip(25.0, 30.0, "reference")  # (two reference clips: a transition between them)
    assert ref3["x_in"] == (0.04, 0.04, "gain") and ref3["gain_db"] == 1.5 and ref3["fade_in"] == 0.0
    assert ref3["ext_out"] == 0.05 and ref3["fade_out"] == pytest.approx(0.08)
    src3 = fx.clip(40.0, 50.0, "source")
    assert src3["x_in"] == (0.005, 0.005, "power")


def test_overlapped_for_the_formats_without_transitions():
    clips = [dict(n0=0, n1=10, fx=Effects(PLAN, 0.02).clip(20.0, 25.0, "reference")),
             dict(n0=10, n1=20, fx=Effects(PLAN, 0.02).clip(25.0, 30.0, "reference"))]
    a, b = overlapped(clips)
    assert not a["alt"] and b["alt"] and b["fx"]["x_in"] is None
    assert a["fx"]["ext_out"] == 0.04 and a["fx"]["fade_out"] == pytest.approx(0.08)
    assert b["fx"]["ext_in"] == 0.04 and b["fx"]["fade_in"] == pytest.approx(0.08) and b["fx"]["fade_in_curve"] == "gain"


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from generate_synthetic import generate

    folder = generate(tmp_path_factory.mktemp("projectfx"))
    # (--no-unverified: the reference audio plays in the D/X range, so there are crossfades with it to export)
    subprocess.run([sys.executable, str(ROOT / "shotsync"), "source.mkv", "reference.mkv", "--analysis-only",
                    "--no-unverified"], cwd=folder, capture_output=True, check=True)  # fmt: skip
    return folder


def export(folder: Path, fmt: str, effects: bool, media: bool = False) -> str:
    out = folder / f"{fmt}_{int(effects)}"
    analysis = glob.glob(str(folder / "reference.shotsync" / "analysis.*.json"))[0]
    subprocess.run([sys.executable, str(ROOT / "shotsync"), "source.mkv", "reference.mkv", "--analysis", analysis,
                    "--project", str(out) + "/", "--project-format", fmt]
                   + ([] if media else ["--project-no-media"]) + (["--project-effects"] if effects else []),
                   cwd=folder, capture_output=True, check=True)  # fmt: skip
    return next(p for p in out.iterdir() if p.suffix in (".xml", ".fcpxml", ".otio", ".aaf"))


def test_fcp7xml(film):
    plain, fx = export(film, "fcp7xml", False).read_text(encoding="utf-8"), export(film, "fcp7xml", True).read_text(encoding="utf-8")
    assert "audiolevels" not in plain and "transitionitem" not in plain
    assert "audiolevels" in fx  # (the level of the reference audio in the gaps)
    aligns = set(re.findall(r"<alignment>([\w-]+)</alignment>", fx))
    assert {"end-black", "start-black"} <= aligns  # (the crossfades with the reference audio, as fades)
    assert aligns & {"start", "center", "end"}  # (between two source clips: a transition)


def test_fcpxml_and_otio(film):
    plain, fx = export(film, "fcpxml", False).read_text(encoding="utf-8"), export(film, "fcpxml", True).read_text(encoding="utf-8")
    assert "adjust-volume" not in plain and "<fadeIn" in fx and "<fadeOut" in fx and 'lane="-4"' in fx
    o = json.loads(export(film, "otio", True).read_text(encoding="utf-8"))
    kinds = [c["OTIO_SCHEMA"] for t in o["tracks"]["children"] for c in t["children"]]
    meta = [c["metadata"]["shotsync"] for t in o["tracks"]["children"] for c in t["children"] if c["OTIO_SCHEMA"] == "Clip.2"]
    assert "Transition.1" in kinds and any("gain_db" in m for m in meta) and any("fade_in" in m for m in meta)
    o = json.loads(export(film, "otio", False).read_text(encoding="utf-8"))
    assert all(c["OTIO_SCHEMA"] != "Transition.1" for t in o["tracks"]["children"] for c in t["children"])


def test_aaf(film):
    from shotsync.vendor import aaf2

    with aaf2.open(str(export(film, "aaf", True, media=True)), "r") as f:
        comp = next(f.content.compositionmobs())
        names = [type(c).__name__ for s in comp.slots if s.media_kind == "Sound" for c in s.segment.components]
        fades = [c for s in comp.slots if s.media_kind == "Sound" for c in s.segment.components
                 if type(c).__name__ == "SourceClip" and "FadeInLength" in c]  # fmt: skip
    assert "OperationGroup" in names and "Transition" in names and fades
