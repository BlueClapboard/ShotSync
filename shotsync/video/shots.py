"""Shot detection: hard cuts, dissolves and fades."""

from dataclasses import dataclass

import numpy as np

from ..i18n import _t
from .reader import Video


@dataclass
class Shot:
    """A shot: first and last frame and how it starts and ends."""

    start: int  # first frame with the shot's own image
    end: int  # last one
    transition_in: str  # how it starts: start, cut, dissolve, fade
    transition_out: str  # how it ends: end, cut, dissolve, fade


def detect_shots(v: Video):
    """Splits the video into shots. Besides hard cuts it detects:
    - dissolves: frames that mix one shot with the next (each frame is explained as a·(frame before) + b·(frame after), with a and b clearly positive);
    - fades: black or nearly black frames (no image to compare).
    Returns (shots, transition) with transition[i] = "" | "dissolve" | "fade"."""
    N = len(v)
    F, val = v.signatures, v.valid
    K = max(3, int(round(v.fps * 0.25)))
    trans = np.array([""] * N, dtype=object)
    trans[~val] = "fade"
    if N > 2 * K + 1:
        A, X, B = F[: -2 * K], F[K:-K], F[2 * K :]
        s_ab = np.einsum("ij,ij->i", A, B)
        x_src = np.einsum("ij,ij->i", X, A)
        xb = np.einsum("ij,ij->i", X, B)
        det = np.maximum(1 - s_ab**2, 1e-6)
        ca = (x_src - s_ab * xb) / det
        cb = (xb - s_ab * x_src) / det
        rest = 1 - (ca * x_src + cb * xb)  # what the mix does not explain
        ok3 = val[: -2 * K] & val[K:-K] & val[2 * K :]
        mix = ok3 & (s_ab < 0.6) & (rest < 0.06) & (ca > 0.15) & (cb > 0.15)
        # no hard cut inside the window (that is not a mix)
        cuts = np.zeros(N, bool)
        cuts[v.cuts] = True
        accum = np.concatenate([[0], np.cumsum(cuts)])
        idx = np.arange(K, N - K)
        no_cut = (accum[idx + K + 1] - accum[idx - K + 1]) == 0
        mix &= no_cut
        # only runs of 3 frames or more
        m = np.zeros(N, bool)
        m[K : N - K] = mix
        i = 0
        while i < N:
            if m[i]:
                j = i
                while j < N and m[j]:
                    j += 1
                if j - i >= 3:
                    trans[i:j][trans[i:j] == ""] = "dissolve"
                i = j
            else:
                i += 1
    cuts = set(int(c) for c in v.cuts)
    shots, i = [], 0
    previous = "start"
    while i < N:
        if trans[i]:
            kind = trans[i]
            while i < N and trans[i]:
                if trans[i] == "dissolve":
                    kind = "dissolve"
                i += 1
            previous = kind
            continue
        start = i
        i += 1
        while i < N and not trans[i] and i not in cuts:
            i += 1
        out = "end" if i >= N else ("cut" if i in cuts and not trans[i] else trans[i] or "cut")
        shots.append(Shot(start, i - 1, previous, out))
        previous = "cut" if out == "cut" else previous
    return shots, trans


def shot_summary(shots):
    """Short text with the number of shots and transitions."""
    n_dis = sum(1 for p in shots if p.transition_out == "dissolve")
    n_fade = sum(1 for p in shots if p.transition_out == "fade")
    n_cut = sum(1 for p in shots if p.transition_out == "cut")
    return _t("{0} shots ({1} cuts, {2} dissolves, {3} fades)").format(len(shots), n_cut, n_dis, n_fade)
