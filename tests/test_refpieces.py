"""The reference audio clips moved in the editor (audio/refpieces): the export and the preview play each one shifted
by its offset, exactly."""

import argparse
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from shotsync.audio import refpieces

SR = 48000


def test_pieces_and_offsets():
    offs = [{"a": 10.0, "b": 20.0, "D": 1.5}]
    assert refpieces.split([(0.0, 30.0)], [10.0, 20.0], offs) == [(0.0, 10.0, 0.0), (10.0, 20.0, 1.5), (20.0, 30.0, 0.0)]
    assert refpieces.split([(12.0, 18.0)], [], offs) == [(12.0, 18.0, 1.5)]  # (a piece trimmed keeps it)
    assert refpieces.offset_of(0.0, 5.0, offs) == 0.0 and refpieces.offset_of(5.0, 16.0, offs) == 1.5


def _wav(path: Path, x: np.ndarray) -> None:
    import wave

    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32000).astype("<i2").tobytes())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")
def test_the_export_plays_a_moved_reference_clip_shifted(tmp_path, monkeypatch):
    """The reference audio of [10, 20) with offset 1.5 s plays, there, the reference audio of [8.5, 18.5)."""
    from shotsync import state
    from shotsync.audio import mixing
    from shotsync.audio.sync import AudioSegment

    rng = np.random.default_rng(1)
    n = 30 * SR
    src = 0.3 * np.sin(2 * np.pi * 440 * np.arange(n) / SR)
    ref = 0.3 * np.convolve(rng.standard_normal(n), np.ones(8) / 8, "same")  # (a noise: no lag looks like another)
    _wav(tmp_path / "source.wav", src)
    _wav(tmp_path / "reference.wav", ref)
    out = tmp_path / "out.wav"

    class Ref:
        fps = 25.0

        def __len__(self):
            return 30 * 25

    args = argparse.Namespace(source=tmp_path / "source.wav", source_track=0, reference=tmp_path / "reference.wav",
                              reference_track=0, silent_gaps=False, pitch="speed", crossfade=10, reference_fade=80,
                              reference_eq="off", splice_max=0.5, splice_search=0.5)  # fmt: skip
    monkeypatch.setattr(state.run, "gap_offsets", [{"a": 10.0, "b": 20.0, "D": 1.5}])
    monkeypatch.setattr(state.run, "ref_cuts", [])
    monkeypatch.setattr(state.run, "blank_ranges", [])
    monkeypatch.setattr(state.run, "loudness", None)
    monkeypatch.setattr(state.run, "eq", None)
    monkeypatch.setattr(state.run, "bits", 24)
    segs = [AudioSegment(0.0, 10.0, 0.0), AudioSegment(20.0, 30.0, 0.0)]
    mixing.build_audio(segs, Ref(), args, 1.0, 1.0, out)
    y = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "f32le", "-ac", "1", "-"],
                                     capture_output=True, check=True).stdout, np.float32)  # fmt: skip
    seg = y[12 * SR : 18 * SR]  # (away from its crossfades)
    want = ref[int(10.5 * SR) : int(16.5 * SR)]
    g = float(np.dot(seg, want) / np.dot(want, want))
    assert g > 0.1 and np.allclose(seg, g * want, atol=0.01 * float(np.abs(want).max()) + 2e-4)
    unshifted = ref[12 * SR : 18 * SR]
    assert abs(float(np.dot(seg, unshifted))) < 0.1 * abs(float(np.dot(seg, want)))


def test_the_preview_reads_a_moved_reference_clip_shifted(monkeypatch):
    """The player's graph reads the reference audio of a moved clip from its shifted time; before the start of the
    reference audio, silence."""
    from shotsync.playback import graphs

    info = {"audio": [(1, SR)], "video": [0], "start": 0.0, "layouts": [(2, "stereo")]}
    monkeypatch.setattr(graphs, "_probe", lambda p: info)
    d = {"reference": {"frames": 750, "fps": 25.0}, "source": {"fps": 25.0}, "audio_speed": 1.0, "options": {},
         "audio": [{"start": 0.0, "end": 10.0, "A": 0.0}, {"start": 20.0, "end": 30.0, "A": 0.0}],
         "gap_offsets": [{"a": 10.0, "b": 20.0, "D": 1.5}], "ref_cuts": []}  # fmt: skip
    graph, _ = graphs.build_graph(d, "s.mkv", "t.mkv", 0.0, False, False)
    line = next(x for x in graph.split(";\n") if "amovie=t.mkv" in x and "atrim=start=" in x and "[p" in x)
    assert "atrim=start=8.46" in line  # (10 - 1.5, less the half crossfade before it)
    d2 = {**d, "gap_offsets": [{"a": 10.0, "b": 20.0, "D": 12.0}]}  # (it would start 2 s before the reference audio)
    graph2, _ = graphs.build_graph(d2, "s.mkv", "t.mkv", 0.0, False, False)
    assert "anullsrc" in graph2
