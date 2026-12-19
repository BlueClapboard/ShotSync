"""The polarity of the source audio (audio/polarity): detected, applied in the preview, and drawn inverted."""

import numpy as np

from shotsync.audio import polarity

SR = 8000


def pair(n_windows=20, invert=False, offset=0.3, seed=2):
    rng = np.random.default_rng(seed)
    n = SR * 8 * n_windows
    x_ref = rng.standard_normal(n).astype(np.float32)
    k = int(offset * SR)
    x_src = np.concatenate([x_ref[k:], np.zeros(k, np.float32)])  # reference time t plays source time t - offset
    x_src = x_src + 0.3 * rng.standard_normal(n).astype(np.float32)
    return (-x_src if invert else x_src), x_ref


def windows(n_windows=20, offset=0.3):
    return [(SR * 8 * i + SR, offset) for i in range(n_windows - 1)]


def test_a_window_votes_by_the_sign_of_its_peak():
    x_src, x_ref = pair()
    p, A = windows()[3]
    q = p - int(round(A * SR))
    L = 6 * SR
    assert polarity.window_vote(x_ref[p : p + L], x_src[q : q + L], SR // 2) == 1
    assert polarity.window_vote(x_ref[p : p + L], -x_src[q : q + L], SR // 2) == -1
    assert polarity.window_vote(x_ref[p : p + L], np.zeros(L, np.float32), SR // 2) == 0


def test_detect_the_whole_film():
    for invert in (False, True):
        x_src, x_ref = pair(invert=invert)
        r = polarity.detect(x_src, x_ref, windows(), 6 * SR, SR // 2, SR)
        assert r["sign"] == (-1 if invert else 1) and r["inverted"] + r["same"] >= polarity.MIN_VOTES
    rng = np.random.default_rng(9)  # nothing in common: normal (it is never inverted by chance)
    r = polarity.detect(rng.standard_normal(SR * 160).astype(np.float32), pair()[1], windows(), 6 * SR, SR // 2, SR)
    assert r["sign"] == 1


def test_the_option_decides_what_is_heard():
    assert polarity.effective("auto", -1) == -1 and polarity.effective("auto", 1) == 1
    assert polarity.effective("auto", None) == 1  # an analysis from before it
    assert polarity.effective("normal", -1) == 1 and polarity.effective("inverted", 1) == -1


def test_the_preview_inverts_the_source_pieces(monkeypatch):
    from shotsync.playback import graphs

    info = {"audio": [(1, 48000)], "video": [0], "start": 0.0}
    monkeypatch.setattr(graphs, "_probe", lambda path: info)
    d = {"reference": {"frames": 750, "fps": 25}, "audio_speed": 1.0, "options": {}, "reference_gain": 1.0,
         "audio": [{"start": 0, "end": 10, "A": 0.0}, {"start": 20, "end": 30, "A": 0.0}]}  # fmt: skip
    normal, _ = graphs.build_graph(d, "s.mkv", "t.mkv", 0.0, False, False)
    inverted, _ = graphs.build_graph({**d, "source_polarity": -1}, "s.mkv", "t.mkv", 0.0, False, False)
    forced, _ = graphs.build_graph({**d, "source_polarity": -1, "polarity_option": "normal"}, "s.mkv", "t.mkv", 0.0, False, False)
    assert "volume=-1.000000" not in normal and normal == forced
    src = [x for x in inverted.split(";\n") if "s.mkv" in x]
    assert src and all("volume=-1.000000" in x for x in src)
    assert all("volume=-1" not in x for x in inverted.split(";\n") if "t.mkv" in x)


def test_the_waveform_is_drawn_inverted():
    import pytest

    pytest.importorskip("PySide6")
    from shotsync.ui.timeline.wave import _flip_peaks, _flip_samples

    mm = np.array([[-10, 20], [-127, 127], [0, 0]], np.int8)
    assert _flip_peaks(mm).tolist() == [[-20, 10], [-127, 127], [0, 0]]
    assert _flip_samples(np.array([-32768, -5, 7, 32767], np.int16)).tolist() == [32767, 5, -7, -32767]
