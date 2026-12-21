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


def test_a_different_picture_between_two_that_match():
    """Between two segments: the same offset, or one so close that nobody notices it (less than 45 ms: a tape
    that lost a frame while its picture failed), is the same film (marked when the offsets differ); a jump that
    can be noticed is not."""
    from shotsync import state
    from shotsync.audio.sync import unverified_gaps

    state.run.confirmed_gaps, state.run.edit_gaps = {}, []
    fps = FPS
    one = [Seg(0, 99, 10.0, None), Seg(197, 300, 10.0 - 1 / FPS, None)]  # (1 frame: 41.7 ms)
    two = [Seg(0, 99, 10.0, None), Seg(198, 300, 10.0 - 2 / FPS, None)]  # (2 frames: 83 ms)
    same = [Seg(0, 99, 10.0, None), Seg(196, 300, 10.0, None)]
    g1, g2, g0 = unverified_gaps(one, fps), unverified_gaps(two, fps), unverified_gaps(same, fps)
    assert len(g1) == 1 and g1[0][4] is True  # (the same film, a different picture between)
    assert g2 == []  # (the jump can be noticed: not the same film)
    assert len(g0) == 1 and g0[0][4] is False  # (the same offset, as always)


def test_the_source_audio_before_and_after_a_range():
    """It keeps the same offset across the range (it confirms), jumps (something cut or added), or cannot be
    measured on both sides (different dubs, silence): it does not count."""
    from shotsync.audio.sync import audio_continues

    left = [(10.0, 2.000, 0.5), (14.0, 2.0005, 0.6)]
    assert audio_continues(left, [(30.0, 2.010, 0.5)], 0.1) is True  # (10 ms: nobody notices it)
    assert audio_continues(left, [(30.0, 2.300, 0.5)], 0.1) is False  # (300 ms: it jumps)
    assert audio_continues(left, [(30.0, 2.300, 0.05)], 0.1) is None  # (below the noise: not measurable)
    assert audio_continues([], [(30.0, 2.0, 0.5)], 0.1) is None


def test_the_audio_goes_on_through_a_different_picture():
    """A picture that does not match between two that do, with the source audio measured on both sides less than
    45 ms apart (only the picture lost a frame): a single clip with a single offset, the one it continues. A clear
    jump, or a side with no measured audio, keeps its own."""
    from shotsync.audio.sync import DIFFERENT_PICTURE, one_offset_per_segment

    def run(A_right, right_measured="waveform"):
        segs = [Seg(0, 99, 10.0, None), Seg(197, 300, 10.0 - 1 / FPS, None)]
        clips = [
            AudioSegment(0.0, 4.0, 10.0, measured="waveform", visual=True),
            AudioSegment(4.0, 197 / FPS, 10.0, measured=DIFFERENT_PICTURE[0], method=DIFFERENT_PICTURE[1]),
            AudioSegment(197 / FPS, 301 / FPS, A_right, measured=right_measured, visual=True),
        ]
        return sorted({round(g.A, 6) for g in one_offset_per_segment(clips, segs, FPS)})

    assert run(10.0007) == [10.0]  # (0.7 ms: the same sound, one clip)
    assert run(10.3) == [10.0, 10.3]  # (300 ms: it jumps)
    assert run(10.0007, "image") == [10.0, 10.0007]  # (not measured on the right)


def test_a_different_picture_is_filled_with_the_clip_before_it():
    """Two clips of picture stay (each with its own offset), but the left one goes on over the different picture
    (marked to review in its audio), with no hole; never over the right one. Without the mark, nothing changes."""
    from shotsync.audio.sync import DIFFERENT_PICTURE
    from shotsync.video.engine import fill_different_picture
    from shotsync.video.segments import Segment

    def run(lost, marked=True):
        L = Segment(0, 99, 0.0, 1, 0.9)
        R = Segment(100 + 96 - lost, 300, float(lost), 1, 0.9)  # (the source lost `lost` frames in between)
        how = DIFFERENT_PICTURE if marked else ("waveform", "x")
        segs = [AudioSegment(100 / FPS, 196 / FPS, 10.0, measured=how[0], method=how[1])]
        n = fill_different_picture([L, R], segs, 1.0, FPS)
        return n, L, R

    n, L, R = run(1)  # (one frame lost: the reference frame just before R is left without source picture)
    assert n == 1 and L.a1 == R.a0 - 1 and L.offset_frames == 0.0 and R.a0 == 195 and L.n(L.a1, 1.0) == 194
    n, L, R = run(-1)  # (one frame more: it stops where the right one starts)
    assert n == 1 and L.n(L.a1, 1.0) == R.n(R.a0, 1.0) - 1 and L.a1 == 195
    n, L, R = run(1, marked=False)
    assert n == 0 and L.a1 == 99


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
