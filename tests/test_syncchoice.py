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


def test_a_frame_lost_only_in_the_picture_does_not_move_unmeasured_audio():
    """A clip with nothing to measure between two waveform clips with the same audio offset (none of a frame
    apart) takes that offset, whatever its picture does (a frame lost or repeated only in the picture); when the
    measured audio does move between them, it follows its picture as before."""
    def run(A_after):
        segs_v = [Seg(0, 249, 10.0, None), Seg(251, 499, 10.0 + 1 / FPS, None), Seg(501, 749, 10.0, None)]
        clips = [
            AudioSegment(0.0, 10.0, 10.0, measured="waveform", visual=True),
            AudioSegment(10.0, 20.0, 10.0, measured="image", method=INHERITED_METHOD, visual=True),
            AudioSegment(20.0, 30.0, A_after, measured="waveform", visual=True),
        ]
        return picture_offsets(clips, segs_v, FPS)[1]

    g = run(10.0006)  # (the measured audio the same on both sides: the picture lost a frame, the audio did not)
    assert abs(g.A - 10.0) < 1e-9 and g.inherited == "both"
    g = run(10.0 + 1 / FPS)  # (the measured audio moved a frame too: it follows its picture)
    assert abs(g.A - (10.0 + 1 / FPS)) < 1e-9 and g.inherited == "previous"


def test_the_audio_of_a_segment_follows_a_short_sound_past_its_edge():
    """Past the edge of a segment, the two waveforms compared directly in short pieces: the edge moves while they
    still match at its offset (a sound that goes on less than a window), stops at the first piece that does not,
    and never takes source audio that another segment uses."""
    import numpy as np

    from shotsync.audio.sync import EDGE_STEP, _direct_tail

    sr, A = 8000, 2.0
    rng = np.random.default_rng(3)
    x_ref = rng.standard_normal(40 * sr).astype(np.float32)
    x_src = rng.standard_normal(40 * sr).astype(np.float32)  # (nothing in common...)
    t, more = 20.0, 0.5
    x_src[: int((t + more - A) * sr)] = x_ref[int(A * sr) : int((t + more) * sr)]  # (... but up to 0.5 s past t)
    margin = 80
    end = _direct_tail(x_src, x_ref, sr, A, t, 30.0, True, 0.2, margin)
    assert abs(end - (t + 2 * EDGE_STEP)) < 1e-9  # (the two pieces that match)
    used = [(t + EDGE_STEP - A, 30.0)]  # (another segment uses the source audio from there)
    assert abs(_direct_tail(x_src, x_ref, sr, A, t, 30.0, True, 0.2, margin, used) - (t + EDGE_STEP)) < 1e-9
    assert _direct_tail(x_src, x_ref, sr, A, t, t + 0.3, True, 0.2, margin) == t + EDGE_STEP  # (up to its limit)
    start = _direct_tail(x_src, x_ref, sr, A, 10.0, 0.0, False, 0.2, margin)  # (towards the start, all of it)
    assert abs(start - A) < EDGE_STEP + 1e-9


def test_an_extension_goes_with_the_clip_whose_offset_it_follows_and_is_measured_with_it():
    """An extension of the audio of a segment between two clips with different offsets goes with the one whose
    offset its sound follows (measured directly in short pieces), takes exactly its offset and is measured with
    it as one clip; when nothing in it can be measured, it stays with the segment it extends."""
    import numpy as np

    from shotsync import state
    from shotsync.audio.sync import EXTENDED_METHODS, unify_clips

    sr, A1, A2 = 8000, 1.0, 1.0 + 0.0125
    rng = np.random.default_rng(5)
    x_ref = rng.standard_normal(60 * sr).astype(np.float32)

    def run(follows, silent=False):
        t = np.arange(60 * sr) / sr  # (source time t: reference time t + A)
        A_of = np.where(t < 30.0 - A1 + (0.5 if follows == "left" else 0.0), A1, A2)
        idx = np.clip(np.round((t + A_of) * sr).astype(int), 0, len(x_ref) - 1)
        x_src = x_ref[idx].copy()
        if silent:
            x_src[int((30.0 - A1) * sr) : int((30.5 - A1) * sr)] = 0
        state.run.measure_audio = {"x_src": x_src, "x_ref": x_ref, "sr": sr, "noise": 0.0, "noise_direct": 0.2}
        clips = [AudioSegment(5.0, 30.0, A1, measured="waveform", visual=True),
                 AudioSegment(30.0, 30.5, A1, measured="waveform", method=EXTENDED_METHODS[1]),
                 AudioSegment(30.5, 55.0, A2, measured="waveform", visual=True)]  # fmt: skip
        try:
            out = sorted(unify_clips(clips, FPS), key=lambda g: g.start)
        finally:
            state.run.measure_audio = {}
        return out

    left, ext, right = run("left")
    assert ext.A == left.A and abs(left.A - A1) < 1e-3 and abs(right.A - A2) < 1e-3
    left, ext, right = run("right")
    assert ext.A == right.A and abs(right.A - A2) < 1e-3
    left, ext, right = run("left", silent=True)  # (nothing to measure in it: with the segment it extends)
    assert ext.A == left.A
