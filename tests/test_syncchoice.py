"""The two syncs of each source clip (audio/sync.picture_offsets): the offset of its picture and the waveform one;
a clip with nothing in common to measure takes its picture offset plus the audio-picture difference of the previous
clip validated by the waveform (of the next one at the start); they are kept in the analysis."""

from shotsync.audio.sync import INHERITED_METHOD, AudioSegment, picture_offsets

FPS = 25.0


class Seg:
    """A synced segment: reference frames a0..a1 (n: identity), its picture offset and the audio offset of it."""

    def __init__(self, a0, a1, off_s, A_audio):
        self.a0, self.a1, self.offset_frames, self._A_audio = a0, a1, off_s * FPS, A_audio

    def n(self, a):
        return a


def test_two_offsets_and_inheritance():
    segs_v = [Seg(0, 249, 10.0, 10.012), Seg(250, 499, 11.0, None), Seg(500, 749, 11.0, None), Seg(750, 999, 12.0, 12.02)]
    segs_v[1]._A_audio = segs_v[2]._A_audio = None
    clips = [
        AudioSegment(0.0, 10.0, 10.012, measured="waveform", visual=True),
        AudioSegment(10.0, 20.0, 11.012, measured="image", method=INHERITED_METHOD, visual=True),  # (another picture offset)
        AudioSegment(20.0, 30.0, 11.012, measured="image", method=INHERITED_METHOD, visual=True),
        AudioSegment(30.0, 40.0, 12.02, measured="waveform", visual=True),
        AudioSegment(40.0, 44.0, 12.02, measured="waveform", visual=False),  # (its audio continued after the picture)
        AudioSegment(44.0, 50.0, 3.0, measured="waveform", visual=False),  # (found only by the waveform)
    ]
    out = picture_offsets(clips, segs_v, FPS)
    assert [round(g.A_picture, 6) if g.A_picture is not None else None for g in out] == [10.0, 11.0, 11.0, 12.0, 12.0, None]
    assert abs(out[1].A - 11.012) < 1e-9 and out[1].inherited == "previous"  # (+12 ms of the previous, on its picture)
    assert all(g.A_wave == g.A for g in out)


def test_the_first_inherits_from_the_next_and_the_same_picture_gives_the_same_offset():
    segs_v = [Seg(0, 249, 5.0, None), Seg(250, 499, 5.0, 5.03)]
    clips = [AudioSegment(0.0, 10.0, 5.0, measured="image", method=INHERITED_METHOD, visual=True),
             AudioSegment(10.0, 20.0, 5.03, measured="waveform", visual=True)]
    out = picture_offsets(clips, segs_v, FPS)
    assert out[0].inherited == "next" and abs(out[0].A - out[1].A) < 1e-12  # (the same picture offset: the same)



def test_an_unverified_range_goes_on_with_the_clip_before_it():
    """Two segments with nothing to measure take their offset again at the end (from the next one validated by
    the waveform); the unverified range between them took its offset before that: it takes again the one of the
    clip before it, so the three are one clip in the editor (the case of "Dadme un respiro": +92 ms in the middle)."""
    segs_v = [Seg(0, 64, 29.19583, None), Seg(94, 149, 29.19583, None), Seg(200, 300, 21.98, 22.06333)]
    clips = [
        AudioSegment(0.0, 2.6, 29.18721, measured="image", method=INHERITED_METHOD, visual=True),
        AudioSegment(2.6, 3.76, 29.18721, measured="unverified", method="unverified range", visual=False),
        AudioSegment(3.76, 6.0, 29.18721, measured="image", method=INHERITED_METHOD, visual=True),
        AudioSegment(8.0, 12.0, 22.06333, measured="waveform", visual=True),
    ]
    out = sorted(picture_offsets(clips, segs_v, FPS), key=lambda g: g.start)
    assert out[0].inherited == "next" and abs(out[0].A - (29.19583 + 0.0833)) < 1e-4
    assert abs(out[1].A - out[0].A) < 1e-12 and abs(out[2].A - out[0].A) < 1e-12  # (the same: one clip)
    assert out[1].measured == "unverified" and all(g.A_wave == g.A for g in out)


def test_an_unverified_range_after_a_change_keeps_its_own():
    """Next to a clip with another picture offset (a change of the edit), nothing is taken from it."""
    segs_v = [Seg(0, 99, 5.0, 5.02), Seg(130, 249, 6.0, 6.02)]
    clips = [AudioSegment(0.0, 4.0, 5.02, measured="waveform", visual=True),
             AudioSegment(4.0, 5.2, 6.02, measured="unverified", method="unverified range", visual=False),
             AudioSegment(5.2, 10.0, 6.02, measured="waveform", visual=True)]
    out = sorted(picture_offsets(clips, segs_v, FPS), key=lambda g: g.start)
    assert abs(out[1].A - 6.02) < 1e-12


def test_nothing_to_measure_takes_the_offset_of_its_own_segment():
    """A clip with nothing in common to measure takes the audio-picture difference of the waveform clip of its own
    picture segment (one audio offset per segment: no cut inside it), not of the previous clip of another segment."""
    segs_v = [Seg(0, 249, 10.0, 10.05), Seg(250, 749, 11.0, 11.01)]
    clips = [
        AudioSegment(0.0, 10.0, 10.05, measured="waveform", visual=True),  # (another segment: +50 ms)
        AudioSegment(10.0, 14.0, 11.05, measured="image", method=INHERITED_METHOD, visual=True),
        AudioSegment(14.0, 30.0, 11.01, measured="waveform", visual=True),  # (its own segment: +10 ms)
    ]
    out = picture_offsets(clips, segs_v, FPS)
    assert abs(out[1].A - out[2].A) < 1e-9 and out[1].inherited == "next"



def test_measured_segments_the_measurement_cannot_tell_apart_are_joined():
    """Two segments in a row with measured audio share one offset when each offset falls inside the range of the
    other's windows (the error of the measurement) and that range is narrower than a frame; a lost frame, a side
    that only inherited its offset or a hole the splice does not close keeps both."""
    import numpy as np

    from shotsync import state
    from shotsync.audio.sync import one_offset_per_segment

    sr = 8000
    x_ref = np.random.default_rng(1).standard_normal(70 * sr).astype(np.float32)

    def run(A_right, right="waveform", splice_max=0.5, wobble=3):
        # the source audio: the reference one A earlier, jumping at the cut, wobbling a few samples every 2 s
        # (as the measurement of a real film: its windows do not all give the same)
        A_left, cut = 1.0, 25.0
        t = np.arange(70 * sr) / sr
        jitter = np.random.default_rng(2).integers(-wobble, wobble + 1, 36)[(t // 2).astype(int)] / sr
        idx = np.round((t + np.where(t < cut - A_left, A_left, A_right) + jitter) * sr).astype(int)
        x_src = x_ref[np.clip(idx, 0, len(x_ref) - 1)]
        state.run.measure_audio = {"x_src": x_src, "x_ref": x_ref, "sr": sr, "noise": 0.0}
        segs_v = [Seg(0, 624, A_left, None), Seg(626, 1499, A_left, None)]
        clips = [
            AudioSegment(2.0, 625 / FPS, A_left, measured="waveform", visual=True),
            AudioSegment(626 / FPS, 1500 / FPS, A_right, measured=right, visual=True),
        ]
        try:
            return sorted({round(g.A, 6) for g in one_offset_per_segment(clips, segs_v, FPS, splice_max)})
        finally:
            state.run.measure_audio = {}

    assert run(1.0 + 1 / sr) == [1.0]  # (one sample: the measurement cannot tell them apart)
    assert run(1.0 + 1 / FPS) == [1.0, 1.04]  # (a lost frame)
    assert run(1.0 + 1 / sr, right="image") == [1.0, 1.000125]  # (one side only inherited)
    assert run(1.0 + 1 / sr, splice_max=0.0) == [1.0, 1.000125]  # (a hole the splice does not close)
    assert run(1.0 + 1 / sr, wobble=sr // 25) == [1.0, 1.000125]  # (an error wider than a frame: cannot tell)
