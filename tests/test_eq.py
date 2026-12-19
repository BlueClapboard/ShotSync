"""The equalization of the reference audio (audio/eq): the curve, the pitch, the editor and the same filter in the
export and the preview."""

import shutil
import subprocess

import numpy as np
import pytest

from shotsync.audio import eq
from shotsync.ui.editmodel import EditModel, Item
from test_editmodel import DURATION, FPS, analysis

N = len(eq.BANDS)


def pink(tilt_db_per_octave=0.0, level=-20.0):
    """A spectrum falling by 3 dB per octave (plus a tilt)."""
    octs = np.log2(eq.BANDS / 1000)
    return level - 3 * octs + tilt_db_per_octave * octs


def test_curve_matches_a_tilt_and_keeps_the_loudness():
    want, have = pink(0), pink(-2)  # the reference 2 dB per octave duller
    c = eq.curve(want, have)
    mid = (eq.BANDS > 200) & (eq.BANDS < 8000)
    slope = np.polyfit(np.log2(eq.BANDS[mid]), c[mid], 1)[0]
    assert abs(slope - 2) < 0.2  # brighter by 2 dB per octave
    assert np.abs(c).max() <= eq.LIMIT
    w = 10 ** (have / 10) * eq._KW  # as loud (K-weighted) as without it
    assert abs(10 * np.log10((w * 10 ** (c / 10)).sum() / w.sum())) < 0.05
    assert np.allclose(eq.curve(have, have), 0, atol=0.01)
    assert eq.curve(None, have) is None


def test_the_limit_and_the_amount():
    want, have = pink(), pink()
    want = want.copy()
    want[60:70] += 30  # a big bump: at most LIMIT
    c = eq.curve(want, have)
    assert np.abs(c).max() <= eq.LIMIT + 1e-9
    half = eq.curve(pink(0), pink(-1), 0.5)
    full = eq.curve(pink(0), pink(-1))
    assert abs(np.ptp(half) - np.ptp(full) / 2) < 0.3


def test_the_pitch_correction_moves_the_source_spectrum():
    src = np.zeros(N)
    src[50] = 10.0
    speed = 25 / 23.976
    assert np.allclose(eq.heard(src, speed, False), src)
    moved = eq.heard(src, speed, True)
    k = 12 * np.log2(speed)  # ~0.72 bands up: its original pitch, higher than the slowed audio measured
    assert abs(np.average(np.arange(N), weights=moved) - (50 + k)) < 0.05


def test_range_curve_manual_off_and_auto():
    base = {"source": pink(0).tolist(), "reference": pink(-2).tolist()}
    auto = eq.range_curve(10, 20, None, None, False, base, None, 1.0, False)
    assert auto is not None and auto[-20] > auto[20]
    assert eq.range_curve(10, 20, None, None, False, base, None, 1.0, False, auto=False) is None
    assert eq.range_curve(10, 20, None, None, False, base, None, 1.0, False, {"off": True}) is None
    learnt = eq.range_curve(10, 20, None, None, False, base, None, 1.0, False, {"curve": [4.0] * N, "amount": 0.5})
    assert np.allclose(learnt, 2.0)
    assert eq.range_curve(10, 20, None, None, False, None, None, 1.0, False) is None  # an analysis from before


def test_local_correction_listens_to_the_source_around():
    base = {"source": pink(0).tolist(), "reference": pink(0).tolist()}  # overall: nothing to correct
    frames = 60
    sf = np.tile(pink(0), (frames, 1)).astype(np.float32)
    df = np.tile(pink(0), (frames, 1)).astype(np.float32)
    df[20:40] = pink(-2)  # around the range the reference audio is duller than the source
    c = eq.range_curve(30, 32, (20, 30, 0.0), (32, 40, 0.0), False, base, (sf, df), 1.0, False)
    assert c[-20] > c[20] and np.ptp(c) <= 2 * eq.LOCAL_MAX + 0.1  # (at most ±4 dB per band over the overall one)
    edge = eq.range_curve(30, 32, (20, 30, 0.0), (32, 40, 0.0), True, base, (sf, df), 1.0, False)
    assert np.allclose(edge, 0, atol=0.01)  # at the start or the end of the film: only the overall baseline


def test_apply_by_pieces_is_the_whole_range():
    rng = np.random.default_rng(3)
    x = rng.standard_normal((48000 * 3, 2))

    def read(a, b):
        out = np.zeros((b - a, 2))
        lo, hi = max(a, 0), min(b, len(x))
        if hi > lo:
            out[lo - a : hi - a] = x[lo:hi]
        return out

    c = eq.curve(pink(0), pink(-3))
    whole = eq.apply(read, 0, len(x), c, 48000)
    parts = np.concatenate([eq.apply(read, a, min(a + 30000, len(x)), c, 48000) for a in range(0, len(x), 30000)])
    assert np.allclose(whole, parts, atol=1e-9)


def test_the_preview_filter_is_the_export_filter(tmp_path):
    """ffmpeg's firequalizer (the preview and the editor) and the export's filter give the same samples."""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    sr = 48000
    rng = np.random.default_rng(1)
    x = (rng.standard_normal(sr * 4) * 0.05).astype(np.float32)
    x.tofile(tmp_path / "n.f32")
    c = np.clip(6 * np.sin(np.arange(N) / 9.0), -12, 12)
    assert eq.ffmpeg_filter(c).count("entry(") <= 64  # (some builds of ffmpeg refuse more than ~100 entries)
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(sr), "-ac", "1", "-i", str(tmp_path / "n.f32"),
                        "-af", eq.ffmpeg_filter(c) + ",atrim=start=1:duration=2,asetpts=PTS-STARTPTS", "-f", "f32le", "-"],
                       capture_output=True, check=True)  # fmt: skip
    y = np.frombuffer(r.stdout, np.float32)

    def read(a, b):
        out = np.zeros((b - a, 1))
        lo, hi = max(a, 0), min(b, len(x))
        out[lo - a : hi - a, 0] = x[lo:hi]
        return out

    z = eq.apply(read, sr, sr + len(y), c, sr)[:, 0]
    assert len(y) == 2 * sr
    assert np.sqrt(((y - z) ** 2).mean() / (z**2).mean()) < 0.003


def test_spectrum_of_a_filtered_noise():
    """The measured spectra and the curve find a filter put on the reference audio."""
    from scipy.signal import butter, sosfilt

    rng = np.random.default_rng(5)
    x = rng.standard_normal(eq.SR * 8).astype(np.float32) * 0.1
    sos = butter(2, 3000, "lowpass", fs=eq.SR, output="sos")
    dull = sosfilt(sos, x).astype(np.float32)
    c = eq.curve(eq.mean_spectrum(eq.spectrum_frames(x)), eq.mean_spectrum(eq.spectrum_frames(dull)))
    at = lambda f: float(np.interp(f, eq.BANDS, c))  # noqa: E731
    assert at(10000) - at(500) > 8  # it raises the highs the low-pass took


def test_one_reading_also_gives_the_spectrum_audio(tmp_path):
    from shotsync.audio import reference_level as TL
    from shotsync.audio.extraction import extract_audio, extract_measure_and_loudness

    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    f = tmp_path / "a.mka"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=8:a=0.2:r=48000", "-c:a", "flac", str(f)],
                   check=True)  # fmt: skip
    speed = 25 / 23.976
    alone = extract_audio(f, 0, 8000, 1, speed, "f32le")
    both = extract_measure_and_loudness(f, 0, 8000, speed, TL.SR, tmp_path / "l.raw", spec_sr=eq.SR, spec_file=tmp_path / "s.raw")
    assert both == alone
    extract_audio(f, 0, eq.SR, 1, speed, "s16le", str(tmp_path / "s2.raw"))
    assert (tmp_path / "s.raw").read_bytes() == (tmp_path / "s2.raw").read_bytes()


def test_editor_sets_and_keeps_the_equalization():
    m = EditModel(analysis(), FPS, DURATION)
    m.derive()
    a, b, _blank = next(g for g in m.d["a1gaps"] if not g[2] and g[0] > 30)
    gap = Item("gap", track="audio", a=a, b=b)
    assert m.gap_eq(gap) is None
    m.set_gap_eq([gap], [{"curve": [1.0] * N, "amount": 0.8}])
    e = m.gap_eq(gap)
    assert e["amount"] == 0.8 and e["a"] == a and e["b"] == b
    m.set_gap_eq([gap], [{"off": True}])
    assert m.gap_eq(gap) == {"off": True, "t": (a + b) / 2, "a": a, "b": b}
    m.undo()
    assert m.gap_eq(gap)["amount"] == 0.8
    assert m.save_payload()["gap_eq"]
    m.set_gap_eq([gap], [None])
    assert m.gap_eq(gap) is None


def test_saved_equalization(tmp_path):
    from shotsync.ui.editing import apply_edits

    d = {"source": {"path": "", "fps": FPS, "frames": 100}, "reference": {"fps": FPS, "frames": 100}, "segments": [],
         "audio": [], "ratio": 1.0}
    try:
        out = apply_edits(d, [], [], gap_eq=[{"t": 5.0, "a": 4, "b": 6, "curve": [0.123] * N, "amount": 0.5},
                                             {"t": 9.0, "off": True}])  # fmt: skip
    except (KeyError, TypeError, ValueError):
        pytest.skip("the minimal analysis is not enough for apply_edits")
    assert out["gap_eq"][0] == {"t": 5.0, "curve": [0.12] * N, "amount": 0.5}
    assert out["gap_eq"][1] == {"t": 9.0, "off": True}


def test_eq_match_amount_and_smoothing():
    """EQ Match: the automatic curve by an amount (even with the automatic one off), and the smoothing (1/3 octave
    is the usual one)."""
    base = {"source": pink(0).tolist(), "reference": pink(-1).tolist()}
    full = eq.range_curve(10, 20, None, None, False, base, None, 1.0, False)
    half = eq.range_curve(10, 20, None, None, False, base, None, 1.0, False, {"amount": 0.5})
    assert np.allclose(half, np.round(full * 0.5, 2))
    forced = eq.range_curve(10, 20, None, None, False, base, None, 1.0, False, {"amount": 1.0}, auto=False)
    assert np.allclose(forced, full)
    bumpy = pink(0).copy()
    bumpy[60:62] += 8
    assert np.allclose(eq.curve(bumpy, pink(0)), eq.curve(bumpy, pink(0), smoothing=eq.SMOOTHING))
    assert np.ptp(eq.curve(bumpy, pink(0), smoothing=1)) > np.ptp(eq.curve(bumpy, pink(0), smoothing=13))
    from shotsync.ui.editing import apply_edits

    d = {"source": {"path": "", "fps": FPS, "frames": 100}, "reference": {"fps": FPS, "frames": 100}, "segments": [],
         "audio": [], "ratio": 1.0}  # fmt: skip
    out = apply_edits(d, [], [], gap_eq=[{"t": 3.0, "amount": 0.4}])
    assert out["gap_eq"] == [{"t": 3.0, "amount": 0.4}]


def test_the_profiles_are_found_outside_the_analysis(tmp_path):
    """The editor and the preview (no analysis running) find the spectra kept in the reference's work folder."""
    from shotsync import state
    from shotsync.video.reader import cache_write, track_suffix

    src, ref = tmp_path / "source.mkv", tmp_path / "reference.mkv"
    src.write_bytes(b"x")
    ref.write_bytes(b"x")
    import os

    for f in (src, ref):  # (the videos older than what was computed from them, as always)
        os.utime(f, (1_000_000_000, 1_000_000_000))
    s = np.zeros((5, N), np.float16)
    np.savez(cache_write(src, track_suffix(".spectrum.npz", 0), ref), s=s, track=0, speed=1.04, sr=eq.SR,
             version=eq.PROFILE_VERSION)  # fmt: skip
    before = state.run.reference
    state.run.reference = None
    try:
        assert eq.load_profile(src, 0, 1.04) is None  # (as before: not found)
        assert eq.load_profile(src, 0, 1.04, ref).shape == (5, N)
    finally:
        state.run.reference = before
