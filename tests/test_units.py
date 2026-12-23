"""Fast unit tests (no video files needed)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shotsync import i18n  # noqa: E402
from shotsync.analysis_store import analysis_path  # noqa: E402
from shotsync.audio.sync import _consensus  # noqa: E402
from shotsync.cli import build_parser  # noqa: E402
from shotsync.output.subtitles import external_sub_info  # noqa: E402
from shotsync.utils import diff_label, fraction, timecode  # noqa: E402


def test_timecode() -> None:
    assert timecode(3723.5) == "01:02:03.500"


def test_fraction() -> None:
    assert abs(fraction("24000/1001") - 23.976) < 1e-3
    assert fraction("25/0") == 0.0


def test_analysis_path() -> None:
    args = argparse.Namespace(reference=Path("/films/movie.mkv"), source=Path("/films/other.mkv"))
    p = analysis_path(args)
    assert p.parent == Path("/films/movie.shotsync") and p.name.startswith("analysis.") and p.name.endswith(".json")
    assert p.name.endswith(".a1-1.json") and len(p.name) == len("analysis.12345678.a1-1.json")
    args.source_track, args.reference_track = 1, 0  # (another audio track: another analysis)
    assert analysis_path(args).name.endswith(".a2-1.json")


def test_one_analysis_per_audio_track(tmp_path) -> None:
    """Several analyses of the same videos with different audio tracks; one from before the tracks were in the
    name still counts for the tracks it was made with."""
    import json

    from shotsync.analysis_store import find_saved, source_id
    from shotsync.video.reader import work_dir

    src, ref = tmp_path / "src.mkv", tmp_path / "ref.mkv"
    src.write_bytes(b"x" * 10)
    ref.write_bytes(b"y")
    folder = work_dir(ref)
    folder.mkdir()
    old = folder / f"analysis.{source_id(src)}.json"
    old.write_text(json.dumps({"source": {"size": 10}, "options": {"source_track": 0, "reference_track": 0}}))
    assert find_saved(src, ref) == old and find_saved(src, ref, 1, 0) is None
    second = folder / f"analysis.{source_id(src)}.a2-1.json"
    second.write_text(json.dumps({"source": {"size": 10}, "options": {"source_track": 1, "reference_track": 0}}))
    assert find_saved(src, ref, 1, 0) == second and find_saved(src, ref) == old


def test_external_subtitle_name() -> None:
    _, info = external_sub_info(Path("film.spa.forced.srt"))
    assert info["language"] == "spa" and info["forced"]
    _, info = external_sub_info(Path("film.srt:en:forced"))
    assert info["language"] == "eng" and info["forced"]


def test_consensus_ignores_outliers() -> None:
    measurements = [(c, 1.0 + np.random.default_rng(c).normal(0, 0.002), 6) for c in range(8)]
    r = _consensus(measurements + [(9, 1.37, 6.5), (10, 0.81, 6.2)], 5.0)
    assert r is not None and abs(r[0] - 1.0) < 0.005
    # below the noise of the film nothing counts, however many agree
    assert _consensus(measurements, 6.0) is None


def test_spanish_catalogue() -> None:
    i18n.set_language("es")
    try:
        assert diff_label("replaced") == "MATERIAL SUSTITUIDO"
    finally:
        i18n.set_language("en")
    assert diff_label("replaced") == "REPLACED MATERIAL"


def test_parser_options() -> None:
    args = build_parser().parse_args(["a.mkv", "b.mkv", "--project-format", "otio", "--lang", "es"])
    assert args.project_format == "otio" and args.lang == "es" and args.waveform_sync


def test_audio_edges_between_frames_are_counted_for_the_project():
    """An edge of the audio moved by samples (the editor's audio units) falls between frames: the project warns,
    as it places its clips on whole frames; a clip starting with the source audio itself does not count."""
    from shotsync.audio.sync import AudioSegment
    from shotsync.main import off_frame_edges

    fps = 25.0
    on = [AudioSegment(0.0, 4.0, 0.0), AudioSegment(4.0, 8.0, 0.0)]
    assert off_frame_edges(on, [[8.0, 9.0]], fps) == 0
    assert off_frame_edges([AudioSegment(0.0056, 4.0, 0.0056)], [], fps) == 0  # (where the source audio begins)
    moved = [AudioSegment(0.0, 4.0 + 1 / 48000, 0.0), AudioSegment(4.0 + 1 / 48000, 8.0, 0.0)]
    assert off_frame_edges(moved, [[8.0, 9.01]], fps) == 2


def test_an_audio_edge_lands_on_a_sample_in_audio_units():
    """Without snapping, a dragged edge lands on a frame, or on a sample in the audio units."""
    from types import SimpleNamespace

    from shotsync.ui.editmodel import SAMPLE_RATE, EditModel

    m = SimpleNamespace(fps=25.0)
    t = 1.0 + 0.3 / 25
    assert EditModel.snap_time(m, t) == 1.0
    assert abs(EditModel.snap_time(m, t, sample=True) - round(t * SAMPLE_RATE) / SAMPLE_RATE) < 1e-12


def test_the_cuts_of_the_picture_inside_an_audio_clip_are_marked():
    """The cuts between two segments in a row that fall inside an audio clip (only the picture changes there):
    the middle of the frames between them; not the ones at its edges or outside it."""
    from types import SimpleNamespace

    from shotsync.ui.editmodel import EditModel

    f = 1 / 25
    m = SimpleNamespace(fps=25.0, d={"segments": [(20.0 + f, 30.0, 1.0), (0.0, 10.0, 1.0), (10.0 + f, 20.0, 1.04)]})
    assert [round(t, 3) for t in EditModel.picture_only_cuts(m, 0.0, 30.0)] == [10.02, 20.02]
    assert [round(t, 3) for t in EditModel.picture_only_cuts(m, 10.0 + f, 30.0)] == [20.02]
    assert EditModel.picture_only_cuts(m, 0.0, 10.0) == []


def test_the_time_in_the_audio_units_counts_samples():
    """In the audio units the time is h:mm:ss as the timecode counts them, then the samples since that second
    began; a time typed that way goes back to the same place."""
    import pytest

    pytest.importorskip("PySide6")
    from shotsync.ui.editor import widgets
    from shotsync.ui.timeline.common import tc, tc_samples

    fps = 24000 / 1001
    t = 125250 / fps + 1000 / 48000  # (1:26:58 frame 18, plus 1000 samples)
    assert tc(t, fps) == "1:26:58:18"
    text = tc_samples(t, fps)
    assert text.startswith("1:26:58:") and len(text.split(":")[-1]) == 5
    assert abs(widgets.parse_tc(text, fps, samples=True) - t) < 1 / 48000
