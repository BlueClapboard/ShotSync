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
    ref = rng.normal(size=(N, 32)).astype(np.float32)
    src = np.zeros((N, 32), np.float32)
    for a in range(N):
        src[a] = ref[a + 50] if a + 50 < N else rng.normal(size=32)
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
