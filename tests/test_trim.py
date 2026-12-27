"""The source audio that clips (its loudest sample at 0 dBFS or over it): measured in the analysis in the same reading
as its loudness, and lowered as a whole just enough for that sample to be at -1 dBFS, in the final audio, the
preview, the editor and the projects; one that does not clip is not touched."""

import argparse
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np
import pytest

from shotsync.audio import extraction
from shotsync.audio import reference_level as TL

SR = 48000
ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def test_the_rule():
    assert extraction.source_trim(0.8) == -1.8 and extraction.source_trim(0.0) == -1.0
    assert extraction.source_trim(-0.01) == 0.0 and extraction.source_trim(None) == 0.0  # (close to 0: not touched)
    assert extraction.trim_of({"gain_db": 1.0, "source_trim_db": -1.8}) == -1.8
    assert extraction.trim_of({"gain_db": 1.0}) == 0.0 and extraction.trim_of(None) == 0.0  # (an analysis from before)


def _float_wav(path: Path, x: np.ndarray) -> None:
    """A WAV in floating point (it can go over 0 dBFS, like a decoded AC-3 or DTS track)."""
    raw = path.with_suffix(".raw")
    raw.write_bytes(x.astype("<f4").tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", str(raw),
                    "-c:a", "pcm_f32le", str(path)], check=True)  # fmt: skip
    raw.unlink()


@ffmpeg
def test_measured_in_the_same_reading(tmp_path):
    """The loudest sample, over 0 dBFS, measured on the way: the audio the analysis measures stays exactly the same."""
    f = tmp_path / "s.wav"
    t = np.arange(20 * SR) / SR
    _float_wav(f, 1.5 * np.sin(2 * np.pi * 440 * t))  # (+3.5 dBFS)
    for speed in (1.0, 25 / 23.976):
        pk = tmp_path / "peak.txt"
        both = extraction.extract_measure_and_loudness(f, 0, 8000, speed, TL.SR, tmp_path / "l.raw", peak_file=pk)
        assert both == extraction.extract_audio(f, 0, 8000, 1, speed, "f32le")
        assert abs(extraction.read_peak(pk) - 20 * np.log10(1.5)) < 0.01


def test_the_baseline_is_that_of_the_source_lowered(monkeypatch):
    """The gain of the reference audio and the ceiling are measured against the source audio as it is once lowered."""
    from shotsync.audio.sync import AudioSegment

    n = int(60 / TL.FRAME)
    rng = np.random.default_rng(3)
    ls, lt = -20 + rng.normal(0, 2, n), -26 + rng.normal(0, 2, n)

    def run(peak):
        monkeypatch.setattr(TL, "_profile", lambda path, track, speed, label, with_peak=False:
                            ((ls, peak) if with_peak else ls) if path == "s" else lt)  # fmt: skip
        monkeypatch.setattr(TL, "heard_profile", lambda path, track, mix, label: lt)  # (the reference as it is heard)
        monkeypatch.setattr("shotsync.audio.extraction.analyse_mix",  # (the module as the code imports it now)
                            lambda path, track: extraction.ChannelMix(2, [0, 1], "stereo", ""))  # fmt: skip
        args = argparse.Namespace(source="s", source_track=0, reference="r", reference_track=0)
        return TL.measure_baseline([AudioSegment(0.0, 60.0, 0.0)], args, 1.0)

    a, b = run(-3.0), run(0.8)
    assert a["source_trim_db"] == 0.0 and b["source_trim_db"] == -1.8 and b["source_peak_db"] == 0.8
    assert a["source_mix"] == {"channels": 2, "active": [0, 1], "effective": "stereo"}  # (kept for the editor)
    assert abs(b["gain_db"] - (a["gain_db"] - 1.8)) < 1e-6 and abs(b["ceiling"] - (a["ceiling"] - 1.8)) < 1e-6


@ffmpeg
def test_the_reader_reads_it_lowered(tmp_path):
    f = tmp_path / "s.wav"
    _float_wav(f, 1.5 * np.sin(2 * np.pi * 440 * np.arange(10 * SR) / SR))
    trim = extraction.source_trim(20 * np.log10(1.5))
    rd = TL.Reader(f, 0, f, 0, 1.0, False, trim)
    x, y = rd.source_audio(2.0, 4.0, 0.0), rd.reference_audio(2.0, 4.0)
    assert abs(20 * np.log10(np.abs(x).max()) + 1.0) < 0.05  # (the source, at -1 dBFS)
    assert abs(20 * np.log10(np.abs(y).max()) - 20 * np.log10(1.5)) < 0.05  # (the reference, as it is)


def _export(tmp_path, monkeypatch, src: np.ndarray, loudness, segs) -> np.ndarray:
    from shotsync import state
    from shotsync.audio import mixing

    _float_wav(tmp_path / "source.wav", src)
    with wave.open(str(tmp_path / "reference.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((0.2 * np.sin(2 * np.pi * 300 * np.arange(len(src)) / SR) * 32000).astype("<i2").tobytes())
    out = tmp_path / "out.wav"

    class Ref:
        fps = 25.0

        def __len__(self):
            return int(len(src) / SR * 25)

    args = argparse.Namespace(source=tmp_path / "source.wav", source_track=0, reference=tmp_path / "reference.wav",
                              reference_track=0, silent_gaps=False, pitch="speed", crossfade=10, reference_fade=80,
                              reference_eq="off", splice_max=0.5, splice_search=0.5)  # fmt: skip
    for k, v in (("gap_offsets", []), ("ref_cuts", []), ("blank_ranges", []), ("gap_gains", []), ("gap_eq", []),
                 ("loudness", loudness), ("eq", None), ("bits", 24)):  # fmt: skip
        monkeypatch.setattr(state.run, k, v)
    mixing.build_audio(segs, Ref(), args, 1.0, 1.0, out)
    return out


@ffmpeg
def test_the_export_lowers_it(tmp_path, monkeypatch):
    """A source that clips: its audio in the final audio, the same sound lowered to -1 dBFS (nothing cut off)."""
    from shotsync.audio.sync import AudioSegment

    src = 1.5 * np.sin(2 * np.pi * 440 * np.arange(10 * SR) / SR)
    peak = 20 * np.log10(1.5)
    base = {"gain_db": 0.0, "ceiling": None, "source_peak_db": round(peak, 3), "source_trim_db": extraction.source_trim(peak)}
    out = _export(tmp_path, monkeypatch, src, base, [AudioSegment(0.0, 10.0, 0.0)])
    y = np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "f32le", "-"],
                                     capture_output=True, check=True).stdout, np.float32)  # fmt: skip
    assert abs(20 * np.log10(np.abs(y).max()) + 1.0) < 0.02
    want = src * 10 ** (base["source_trim_db"] / 20)
    assert np.abs(y[: len(want)] - want[: len(y)]).max() < 1e-5


@ffmpeg
def test_a_source_that_does_not_clip_is_not_touched(tmp_path, monkeypatch):
    """Byte for byte: the source audio in the final audio is the source audio converted to 24 bits, as before."""
    from shotsync.audio.sync import AudioSegment

    rng = np.random.default_rng(5)
    src = np.clip(0.25 * rng.standard_normal(10 * SR), -0.97, 0.97)
    out = _export(tmp_path, monkeypatch, src, {"gain_db": 0.0, "ceiling": None, "source_peak_db": -0.3, "source_trim_db": 0.0},
                  [AudioSegment(0.0, 10.0, 0.0)])  # fmt: skip
    direct = tmp_path / "direct.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp_path / "source.wav"), "-c:a", "pcm_s24le", str(direct)],
                   check=True)  # fmt: skip
    a = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "s24le", "-"], capture_output=True, check=True).stdout
    b = subprocess.run(["ffmpeg", "-v", "error", "-i", str(direct), "-f", "s24le", "-"], capture_output=True, check=True).stdout
    assert len(a) == len(b) and a == b


def test_the_preview_plays_it_lowered(monkeypatch):
    """The player's graph plays the source pieces lowered (the reference pieces as they were)."""
    from shotsync.playback import graphs

    monkeypatch.setattr(graphs, "_probe", lambda p: {"audio": [(1, 48000)], "video": [0], "start": 0.0,
                                                     "layouts": [(2, "stereo")]})  # fmt: skip
    d = {"reference": {"frames": 750, "fps": 25.0}, "audio_speed": 1.0, "options": {},
         "audio": [{"start": 0.0, "end": 10.0, "A": 0.0}, {"start": 20.0, "end": 30.0, "A": 0.0}]}
    plain, _ = graphs.build_graph(d, "s.mkv", "r.mkv", 0.0, False, False)
    low, _ = graphs.build_graph({**d, "loudness": {"gain_db": 0.0, "source_trim_db": -1.8}}, "s.mkv", "r.mkv", 0.0, False, False)
    v = f"volume={10 ** (-1.8 / 20):.6f}"
    assert v not in plain and low.count(v) == 2
    assert [x for x in low.split(";") if "r.mkv" in x and "amovie" in x] == [x for x in plain.split(";") if "r.mkv" in x and "amovie" in x]


def test_the_whole_reference_audio_plays_as_loud_as_the_source(monkeypatch):
    """A2 heard: the whole reference audio at the level the editor gives it (as loud as the source audio); the
    synced audio as it was."""
    from shotsync.playback import graphs

    monkeypatch.setattr(graphs, "_probe", lambda p: {"audio": [(1, 48000)], "video": [0], "start": 0.0,
                                                     "layouts": [(2, "stereo")]})  # fmt: skip
    d = {"reference": {"frames": 750, "fps": 25.0}, "audio_speed": 1.0, "options": {},
         "audio": [{"start": 0.0, "end": 10.0, "A": 0.0}, {"start": 20.0, "end": 30.0, "A": 0.0}]}
    plain, _ = graphs.build_graph(d, "s.mkv", "r.mkv", 0.0, False, False, mute=(False, False))
    low, _ = graphs.build_graph({**d, "reference_track_gain_db": -9.1}, "s.mkv", "r.mkv", 0.0, False, False, mute=(False, False))
    v = f"volume={10 ** (-9.1 / 20):.6f}"
    a2 = [x for x in low.split(";") if "[a2]" in x and "amovie" in x]
    assert v not in plain and len(a2) == 1 and v in a2[0] and low.count(v) == 1
    assert [x for x in low.split(";") if "[a2]" not in x] == [x for x in plain.split(";") if "[a2]" not in x]
    muted, _ = graphs.build_graph({**d, "reference_track_gain_db": -9.1}, "s.mkv", "r.mkv", 0.0, False, False)
    assert v not in muted  # (A2 not heard: nothing changes)


def test_the_reference_audio_plays_as_the_export_brings_it(monkeypatch):
    """The player brings the reference audio to the channels of the source audio as the export does (one channel
    for a source actually mono, in its channels with signal) and, where the level of a range is not known yet,
    plays it at the overall baseline of the analysis."""
    from shotsync.playback import graphs

    monkeypatch.setattr(graphs, "_probe", lambda p: {"audio": [(1, 48000)], "video": [0], "start": 0.0,
                                                     "layouts": [(2, "stereo")]})  # fmt: skip
    d = {"reference": {"frames": 750, "fps": 25.0}, "audio_speed": 1.0, "options": {}, "reference_gain": 0.5,
         "audio": [{"start": 0.0, "end": 10.0, "A": 0.0}, {"start": 20.0, "end": 30.0, "A": 0.0}]}
    stereo = {"channels": 2, "active": [0, 1], "effective": "stereo"}
    mono = {"channels": 2, "active": [0, 1], "effective": "mono"}
    plain, _ = graphs.build_graph({**d, "loudness": {"gain_db": -9.0, "source_mix": stereo}}, "s.mkv", "r.mkv", 0.0,
                                  False, False, mute=(False, False))  # fmt: skip
    one, _ = graphs.build_graph({**d, "loudness": {"gain_db": -9.0, "source_mix": mono}}, "s.mkv", "r.mkv", 0.0,
                                False, False, mute=(False, False))  # fmt: skip
    pan = "channel_layouts=mono,pan=stereo|c0=c0|c1=c0"
    refs = [x for x in one.split(";") if "r.mkv" in x and "amovie" in x]
    assert pan not in plain and refs and all(pan in x for x in refs)  # (the range and A2: both)
    assert all(pan not in x for x in one.split(";") if "s.mkv" in x)  # (the source audio as it was)
    assert f"volume={10 ** (-9 / 20):.6f}" in plain and "volume=0.500000" not in plain  # (the baseline, not reference_gain)
