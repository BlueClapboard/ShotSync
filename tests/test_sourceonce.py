"""A source frame is used only once (video/engine.source_used_once): when two segments take the same source
frames, the one where they look less like the reference loses them; when both look alike (the same picture),
the one out of the order of the film, and on a tie the shorter one."""

import numpy as np

from shotsync.video.engine import source_used_once
from shotsync.video.reader import Video
from shotsync.video.segments import Segment

N = 400


def videos(seed=1, mix=None):
    """A reference with its own picture in each frame, and a source whose frame a is reference frame a + 50.
    mix: {source frame: (reference frame, weight)} makes those source frames partly look like other frames
    (titles with the same frame and background)."""
    rng = np.random.default_rng(seed)
    ref = rng.normal(size=(N, 256)).astype(np.float32)
    src = np.zeros((N, 256), np.float32)
    for a in range(N):
        src[a] = ref[a + 50] if a + 50 < N else rng.normal(size=256)
        if mix and a in mix:
            f, w = mix[a]
            src[a] = (1 - w) * src[a] + w * ref[f]
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    mk = lambda s: Video(path=None, fps=25.0, frames=np.zeros((N, 2, 2), np.uint8), signatures=norm(s),
                         valid=np.ones(N, bool))  # fmt: skip
    return mk(src), mk(ref)


def test_the_frames_go_where_they_look_like_the_reference():
    """Two short segments of similar titles took frames of the long right one: they lose them, even if the
    order of the film would make the long one look out of place (as in "Dadme un respiro")."""
    mix = {a: (a - 10, 0.4) for a in range(30, 61)} | {a: (a - 20, 0.4) for a in range(80, 101)}
    source, reference = videos(mix=mix)
    wrong1 = Segment(30, 60, -10.0, shots=3)  # (reference 20-50)
    wrong2 = Segment(80, 100, -20.0, shots=1)  # (reference 60-80)
    right = Segment(40, 340, 50.0, shots=105)  # (reference 90-390: the same source frames 40-100)
    out = source_used_once([wrong1, wrong2, right], source, reference, 1.0)
    assert out == [right]


def test_the_same_picture_in_both_places_goes_by_the_order_of_the_film():
    """A logo at the start and at the end (the same picture in both places): the one out of order loses."""
    source, reference = videos()
    start = Segment(0, 99, 50.0, shots=5)
    middle = Segment(150, 299, 50.0, shots=5)
    late = Segment(0, 30, 50.0 + 300, shots=1)  # (source 0-30 again, at reference 350-380: out of order)
    reference.signatures[350:381] = reference.signatures[50:81]  # (the same picture there)
    out = source_used_once([start, middle, late], source, reference, 1.0)
    assert late not in out and start in out and middle in out


def _with_picture(*vs):
    """Frames with picture (not flat) and their active area, for the comparisons of video/rescale."""
    rng = np.random.default_rng(9)
    for v in vs:
        v.frames = rng.integers(0, 255, size=(len(v.signatures), 8, 8), dtype=np.uint8)
        v.trim, v.mode = (0, 8, 0, 8), "full"
    return vs


def _plain_scores(monkeypatch):
    """The comparisons of video/rescale with the signatures only (no video files to read)."""
    from shotsync import state
    from shotsync.video import rescale

    monkeypatch.setattr(state.run, "match_threshold", 0.7, raising=False)

    def score(self, n, full=False):
        a = self.a(n)
        if not (0 <= a < len(self.S) and 0 <= n < len(self.T)):
            return -2.0
        return float(self.S.signatures[a] @ self.T.signatures[n])

    monkeypatch.setattr(rescale._Matcher, "score", score)
    return rescale


def test_going_backwards_the_right_segment_takes_the_frames_of_a_wrong_one(monkeypatch):
    """A short segment of a similar title holds source frames that the long right segment needs: going backwards
    the right one takes them (they look more like the reference at its offset) and goes on over the gap before
    it while its picture matches; the wrong one disappears."""
    rescale = _plain_scores(monkeypatch)
    source, reference = videos(mix={a: (a - 30, 0.4) for a in range(60, 81)})
    wrong = Segment(60, 80, -30.0, shots=2)  # (reference 30-50: another title)
    right = Segment(120, 340, 50.0, shots=105)  # (reference 170-390; its frames before are in the gap)
    _with_picture(source, reference)
    out = rescale._continue_back([wrong, right], source, reference, 1.0)
    assert out == [right] and right.a0 == 0  # (back to the first source frame: reference 50)


def test_going_backwards_a_right_segment_keeps_its_frames(monkeypatch):
    """Two right segments in a row (a change of offset): the one after goes backwards only over frames that look
    more like the reference at its offset; the one before keeps its own."""
    rescale = _plain_scores(monkeypatch)
    rng = np.random.default_rng(3)
    ref = rng.normal(size=(N, 256)).astype(np.float32)
    src = rng.normal(size=(N, 256)).astype(np.float32)
    src[:150] = ref[50:200]  # (source 0-149 at offset +50)
    src[150:300] = ref[220:370]  # (source 150-299 at offset +70: a change of edit)
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    mk = lambda s: Video(path=None, fps=25.0, frames=np.zeros((N, 2, 2), np.uint8), signatures=norm(s),
                         valid=np.ones(N, bool))  # fmt: skip
    source, reference = mk(src), mk(ref)
    first = Segment(0, 149, 50.0, shots=10)  # (reference 50-199)
    second = Segment(160, 250, 70.0, shots=10)  # (reference 230-320: source 150-159 also belongs here)
    _with_picture(source, reference)
    out = rescale._continue_back([first, second], source, reference, 1.0)
    assert out == [first, second] and first.a1 == 149 and second.a0 == 150


def test_going_backwards_a_shot_is_not_split(monkeypatch):
    """The last shot of the segment before: half of its frames would look more like the reference at the offset
    of the segment after, but the whole shot looks more like it at its own: it keeps the whole shot (the change
    stays at its cut). Frame by frame, the segment after would have taken half the shot."""
    rescale = _plain_scores(monkeypatch)
    rng = np.random.default_rng(5)
    ref = rng.normal(size=(N, 256)).astype(np.float32)
    src = rng.normal(size=(N, 256)).astype(np.float32)
    src[:150] = ref[50:200]  # (source 0-149 at offset +50)
    src[150:300] = ref[220:370]  # (source 150-299 at offset +70)
    src[140:150] = 0.3 * ref[190:200] + 0.7 * ref[210:220]  # (the end of the last shot looks like the other place)
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    mk = lambda s, cuts=None: Video(path=None, fps=25.0, frames=np.zeros((N, 2, 2), np.uint8), signatures=norm(s),
                                    valid=np.ones(N, bool), cuts=cuts)  # fmt: skip
    source, reference = mk(src), mk(ref, np.array([50, 120, 180, 230]))  # (the last shot of the first: 180-199)
    first = Segment(0, 149, 50.0, shots=3)
    second = Segment(160, 250, 70.0, shots=2)
    _with_picture(source, reference)
    out = rescale._continue_back([first, second], source, reference, 1.0)
    assert out == [first, second] and first.a1 == 149 and second.a0 == 150


def _cards(seed=7):
    """Titles with empty frames between them: the titles match at offset +50; the empty frames are the same
    picture in both versions, but the source shows it so differently (thin lines, blurred) that it looks like it
    only a little (0.38): no source frame looks like it more."""
    rng = np.random.default_rng(seed)
    ref = rng.normal(size=(N, 256)).astype(np.float32)
    src = ref[50:].copy()
    src = np.vstack([src, rng.normal(size=(N - len(src), 256)).astype(np.float32)])
    empty_ref = rng.normal(size=256).astype(np.float32)
    empty_src = 0.38 * empty_ref / np.linalg.norm(empty_ref) + 0.925 * (lambda v: v / np.linalg.norm(v))(rng.normal(size=256))
    for a0, a1 in ((50, 69), (150, 169)):  # (reference 100-119 and 200-219: the empty frames)
        ref[a0 + 50 : a1 + 51] = empty_ref
        src[a0 : a1 + 1] = empty_src
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    mk = lambda s: Video(path=None, fps=25.0, frames=np.zeros((N, 2, 2), np.uint8), signatures=norm(s),
                         valid=np.ones(N, bool))  # fmt: skip
    return _with_picture(mk(src), mk(ref)), src, ref


def test_frames_that_look_like_nothing_do_not_stop_a_segment(monkeypatch):
    """Going backwards over empty frames that look like no source frame: no proof against the offset, the
    segment goes on because past them the titles match again at its offset."""
    rescale = _plain_scores(monkeypatch)
    (source, reference), _, _ = _cards()
    right = Segment(200, 340, 50.0, shots=20)
    out = rescale._continue_back([Segment(345, 349, 30.0, shots=1), right], source, reference, 1.0)
    assert right in out and right.a0 == 0


def test_a_replaced_picture_stops_a_segment(monkeypatch):
    """A replaced picture (another shot of the same length, the same offset on both sides) looks like nothing,
    but its own source frame looks like it even less than some other frame by chance: it is a proof, the
    segment stops there."""
    rescale = _plain_scores(monkeypatch)
    (source, reference), src, ref = _cards()
    rng = np.random.default_rng(11)
    src[150:170] = rng.normal(size=(20, 256))  # (the source has another picture there: reference 200-219)
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    source.signatures = norm(src)
    right = Segment(200, 340, 50.0, shots=20)
    rescale._continue_back([Segment(345, 349, 30.0, shots=1), right], source, reference, 1.0)
    assert right.a0 == 170  # (it keeps reference 220 on: the replaced frames 200-219 are not passed)


def _still_shot_with_a_lost_frame(lost_at):
    """Shots with cuts at reference 100 and 250; the shot 100-249 is nearly still. The source (offset +50) loses a
    frame inside that shot, at reference frame lost_at: from there on its offset is +51."""
    rng = np.random.default_rng(13)
    ref = rng.normal(size=(N, 256)).astype(np.float32)
    still = rng.normal(size=256).astype(np.float32)
    ref[100:250] = still + 0.05 * rng.normal(size=(150, 256))
    src = rng.normal(size=(N, 256)).astype(np.float32)
    for n in range(50, N):
        a = n - 50 if n < lost_at else n - 51
        if 0 <= a < N:
            src[a] = ref[n] + 0.05 * rng.normal(size=256)
    norm = lambda x: x / np.linalg.norm(x, axis=1, keepdims=True)
    mk = lambda s, cuts=None: Video(path=None, fps=25.0, frames=np.zeros((N, 2, 2), np.uint8), signatures=norm(s),
                                    valid=np.ones(N, bool), cuts=cuts)  # fmt: skip
    return _with_picture(mk(src), mk(ref, np.array([100, 250])))


def test_an_offset_change_inside_a_shot_goes_to_a_cut(monkeypatch):
    """The tape lost a frame in the middle of a nearly still shot: the segments change offset there (inside the
    shot). The change goes to a cut: the whole shot with one offset, the frame left over out at its edge."""
    rescale = _plain_scores(monkeypatch)
    source, reference = _still_shot_with_a_lost_frame(180)
    left = Segment(0, 129, 50.0, shots=2)  # (reference 50-179)
    right = Segment(130, 330, 51.0, shots=2)  # (reference 181-381: reference 180 has no source frame)
    out = rescale.changes_at_cuts([left, right], source, reference, 1.0)
    edges = (out[0].n(out[0].a1, 1.0), out[1].n(out[1].a0, 1.0))
    # (the whole shot with one of them: the change at the cut 100 or 250, one frame left out at that edge)
    assert len(out) == 2 and edges in ((99, 101), (248, 250))
    assert out[0].a1 < out[1].a0  # (no source frame twice)


def test_a_frame_lost_near_the_end_of_a_shot_goes_to_its_last_cut(monkeypatch):
    """Most of the shot is at the first offset: the whole shot goes with it, the change at the cut after it."""
    rescale = _plain_scores(monkeypatch)
    source, reference = _still_shot_with_a_lost_frame(240)
    out = rescale.changes_at_cuts([Segment(0, 189, 50.0), Segment(190, 330, 51.0)], source, reference, 1.0)
    assert (out[0].n(out[0].a1, 1.0), out[1].n(out[1].a0, 1.0)) == (248, 250)


def test_a_dissolve_or_a_fade_is_a_change_of_shot():
    """The offset may change at a hard cut and at any frame of a dissolve or a fade between two shots."""
    import numpy as np

    from shotsync.video.rescale import shot_changes
    from shotsync.video.shots import Shot

    class V:
        cuts = np.array([50])
        shots = [Shot(0, 49, "start", "cut"), Shot(50, 89, "cut", "fade"), Shot(95, 139, "fade", "dissolve"),
                 Shot(143, 200, "dissolve", "end")]  # fmt: skip

    assert shot_changes(V()).tolist() == [50, 90, 91, 92, 93, 94, 95, 140, 141, 142, 143]
