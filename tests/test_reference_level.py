"""The level of the reference audio in the ranges without source audio: the calculation the analysis, the export
and the editor share (audio/reference_level)."""

import numpy as np

from shotsync.audio import reference_level as TL
from shotsync.playback.graphs import _blocks
from shotsync.ui.editmodel import EditModel
from test_editmodel import DURATION, FPS, analysis


def tone(seconds: float, amp: float, ch: int = 2) -> np.ndarray:
    t = np.arange(int(round(seconds * TL.SR))) / TL.SR
    return np.repeat((amp * np.sin(2 * np.pi * 440 * t))[:, None], ch, axis=1).astype(np.float32)


class Fake:
    """Source and reference audio of constant level (a 440 Hz tone)."""

    def __init__(self, src_amp, ref_amp):
        self.src_amp, self.ref_amp = src_amp, ref_amp

    def source_audio(self, t0, t1, A):
        return tone(t1 - t0, self.src_amp)

    def reference_audio(self, t0, t1):
        return tone(t1 - t0, self.ref_amp)


def db(x):
    return 20 * np.log10(x)


def test_overall_and_local():
    # the reference 6 dB louder than the source around the range; the overall baseline says -4 dB: the local
    # correction takes it to -6 dB
    lv = TL.range_level(Fake(0.25, 0.5), 30, 40, (0, 30, 1.0, 0.0), (40, 80, 1.0, 0.0), {"gain_db": -4.0, "ceiling": None})
    assert abs(lv["overall"] + 4) < 1e-9 and abs(lv["local"] + 2.02) < 0.1 and lv["clip"] == 0
    assert abs(lv["total"] - (lv["overall"] + lv["local"])) < 1e-6
    # without a limit: 20 dB louder around it, 20 dB lower; at the start or end of the film only the overall baseline
    lv = TL.range_level(Fake(0.05, 0.5), 30, 40, (0, 30, 1.0, 0.0), None, {"gain_db": 0.0, "ceiling": None})
    assert abs(lv["local"] + 20) < 0.1 and abs(lv["total"] + 20) < 0.1
    lv = TL.range_level(Fake(0.05, 0.5), 0, 10, None, (10, 80, 1.0, 0.0), {"gain_db": 0.0, "ceiling": None}, edge=True)
    assert lv["local"] == 0.0


def test_ceiling_user_and_clip():
    rd = Fake(0.25, 0.25)
    # ceiling: the reference no louder than the loudest of the source
    lv = TL.range_level(rd, 30, 40, None, None, {"gain_db": 0.0, "ceiling": -30.0})
    assert lv["ceiling"] < -5 and abs(lv["total"] - lv["ceiling"]) < 1e-6
    # the level set in the editor goes over the rest; raised, never over -1 dBFS (and never below 0 dB)
    lv = TL.range_level(rd, 30, 40, None, None, {"gain_db": 0.0, "ceiling": None}, user_db=20)
    assert lv["user"] == 20 and abs(lv["total"] - (TL.CLIP_CEILING_DB - db(0.25))) < 0.01
    lv = TL.range_level(Fake(0.25, 1.0), 30, 40, None, None, {"gain_db": 2.0, "ceiling": None})
    assert lv["total"] == 0.0
    # at its level or lower nothing changes, unless the reference audio as it is heard already goes over full scale
    # (the channels of a 5.1 added up in stereo can): then lowered for its loudest sample to stay at -1 dBFS
    lv = TL.range_level(Fake(0.25, 0.9), 30, 40, None, None, {"gain_db": -0.5, "ceiling": None})
    assert lv["clip"] == 0 and lv["total"] == -0.5
    lv = TL.range_level(Fake(0.25, 1.5), 30, 40, None, None, {"gain_db": -0.5, "ceiling": None})
    assert abs(lv["total"] - (TL.CLIP_CEILING_DB - db(1.5))) < 0.01


def test_heard_channels_and_spread():
    from shotsync.audio.extraction import ChannelMix

    v = np.array([[1.0, 2.0], [3.0, 4.0]])
    stereo, mono, centre = ChannelMix(2, [0, 1], "stereo", ""), ChannelMix(2, [0, 1], "mono", ""), ChannelMix(6, [2], "mono", "")
    assert TL.heard_channels(stereo) == 2 and TL.heard_channels(mono) == 1 and TL.heard_channels(centre) == 1
    assert TL.heard_channels(ChannelMix(6, [0, 1, 2, 4, 5], "multichannel", "")) == 6
    assert np.array_equal(TL.spread(v, stereo), v)
    assert np.array_equal(TL.spread(v[:, :1], mono), [[1, 1], [3, 3]])  # (the same in both channels with signal)
    out = TL.spread(v[:, :1], centre)
    assert out.shape == (2, 6) and np.array_equal(out[:, 2], [1, 3]) and not out[:, [0, 1, 3, 4, 5]].any()
    assert TL.mix_of(TL.mix_dict(centre)).active_channels == [2] and TL.mix_of(None) is None


def test_the_reference_audio_is_measured_as_it_is_heard(tmp_path):
    """A 5.1 whose front channels carry the same sound, for a stereo source: brought to stereo in floating point (as
    the editor and the export play it), louder than its channels measure, and nothing lowered on the way."""
    import subprocess

    import pytest

    from shotsync.audio.extraction import ChannelMix
    from shotsync.audio.mixing import _k_weighting, _multichannel_loudness

    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("needs ffmpeg")
    src, ref = tmp_path / "s.wav", tmp_path / "r.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=3", "-ac", "2", "-c:a", "pcm_s16le", str(src)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=3", "-af",
                    "volume=6,pan=5.1(side)|c0=c0|c1=c0|c2=c0|c3=0*c0|c4=0*c0|c5=0*c0", "-c:a", "pcm_f32le", str(ref)], check=True)  # fmt: skip
    k = _k_weighting(TL.SR)

    def lufs(x):
        return 10 * np.log10(np.mean(10 ** (_multichannel_loudness(x, TL.SR, k) / 10)))

    rd = TL.Reader(src, 0, ref, 0, mix=ChannelMix(2, [0, 1], "stereo", ""))
    heard = rd.reference_audio(0.5, 2.5)
    own = TL.Reader(src, 0, ref, 0, mix=ChannelMix(6, list(range(6)), "multichannel", "")).reference_audio(0.5, 2.5)
    assert heard.shape[1] == 2 and own.shape[1] == 6
    assert abs(lufs(heard) - lufs(own) - 3.0) < 0.3  # (the three front channels added up in stereo: 3 dB louder)
    assert np.abs(heard).max() > 1.0  # (in floating point: over full scale, not lowered by ffmpeg)
    mono = TL.Reader(src, 0, ref, 0, mix=ChannelMix(2, [0, 1], "mono", "")).reference_audio(0.5, 2.5)
    assert np.array_equal(mono[:, 0], mono[:, 1])  # (a source actually mono: the same in both channels)


def test_the_editor_sees_the_ranges_as_the_export():
    """Each range with the reference audio and the source clips next to it: the same in the editor's model and in
    the plan the export (and the player) build."""
    m = EditModel(analysis(), FPS, DURATION)
    base = m.snapshot()
    m.drag(base, m.edge_to, "source", 0, "end", m.snap_time(8.0), False, False)
    m.end_drag(base)
    m.sel = m.item_at("source", 10.0)
    m.op("reference")
    ranges = m.reference_ranges()
    d = {"audio": m.model["audio"], "blank_ranges": m.model["blanks"], "gap_gains": m.model["gap_gains"]}
    plan = _blocks(d, DURATION)
    for a, b, left, right, user, edge, _D in ranges:
        i = next(k for k, x in enumerate(plan) if abs(x[0] - a) < 1e-6 and abs(x[1] - b) < 1e-6 and x[2] is None)
        before = plan[i - 1] if i > 0 and plan[i - 1][2] is not None else None
        after = plan[i + 1] if i + 1 < len(plan) and plan[i + 1][2] is not None else None
        assert (left is None) == (before is None) and (right is None) == (after is None)
        if left:
            assert abs(left[1] - before[1]) < 1e-6 and abs(left[2] - before[2]) < 1e-9
        if right:
            assert abs(right[0] - after[0]) < 1e-6 and abs(right[2] - after[2]) < 1e-9
        assert edge == (i == 0 or i == len(plan) - 1)
    assert any(abs(a - m.snap_time(8.0)) < 1e-3 for a, *_r in ranges)


def test_one_reading_gives_the_same_audio(tmp_path):
    """The audio the analysis measures, extracted together with the one its loudness is measured on, is exactly
    the one extracted alone; and so is the loudness."""
    import shutil
    import subprocess

    import pytest

    from shotsync.audio.extraction import extract_audio, extract_measure_and_loudness

    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    f = tmp_path / "a.mka"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=20:a=0.2:r=48000",
                    "-f", "lavfi", "-i", "sine=f=330:d=20:r=48000", "-filter_complex", "[0][1]amerge=2",
                    "-c:a", "flac", str(f)], check=True)  # fmt: skip
    for speed in (1.0, 25 / 23.976):
        alone = extract_audio(f, 0, 8000, 1, speed, "f32le")
        loud = tmp_path / "l.raw"
        both = extract_measure_and_loudness(f, 0, 8000, speed, TL.SR, loud)
        assert both == alone
        extract_audio(f, 0, TL.SR, None, speed, "s16le", str(tmp_path / "l2.raw"))
        assert np.allclose(TL._frames(loud, 2), TL._frames(tmp_path / "l2.raw", 2), atol=0.01)


def test_the_audio_as_it_is_heard_in_the_same_reading(tmp_path):
    """The reference audio as it is heard, taken in the same reading as the audio of the analysis: exactly the same
    samples as reading it on its own (heard_profile without the kept one)."""
    import subprocess

    import pytest

    from shotsync.audio.extraction import extract_audio, extract_measure_and_loudness

    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("needs ffmpeg")
    ref = tmp_path / "r.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=4", "-f", "lavfi", "-i",
                    "anoisesrc=d=4:r=48000:a=0.1", "-filter_complex",
                    "[0][1]amerge,pan=5.1(side)|c0=c0|c1=c1|c2=0.5*c0+0.5*c1|c3=0*c0|c4=c1|c5=0.3*c0",
                    "-c:a", "pcm_f32le", str(ref)], check=True)  # fmt: skip
    heard, loud = tmp_path / "h.raw", tmp_path / "l.raw"
    extract_measure_and_loudness(ref, 0, 8000, 1.0, TL.SR, loud, heard_channels=2, heard_file=heard)
    alone = extract_audio(ref, 0, TL.SR, 2, 1.0, "f32le")
    assert heard.read_bytes() == alone and len(alone) > 0
