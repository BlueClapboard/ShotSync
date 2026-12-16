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
    args = argparse.Namespace(target=Path("/films/movie.mkv"), source=Path("/films/other.mkv"))
    p = analysis_path(args)
    assert p.parent == Path("/films/movie.shotsync") and p.name.startswith("analysis.") and p.name.endswith(".json")
    assert len(p.name) == len("analysis.12345678.json")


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
