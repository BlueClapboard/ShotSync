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

