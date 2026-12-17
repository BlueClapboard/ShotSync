"""The audio measurement (measure.measure_delay) for many windows at once, written for an array module `xp`:
CuPy on the graphics card when it is installed and works (pip install cupy-cuda12x, NVIDIA), numpy otherwise.
Same results as measuring the windows one by one (measure._measure_one), but the heavy part (the FFTs of every
window) runs on the card in a few large batches instead of on every core of the processor.
SHOTSYNC_CPU=1 turns it off (see cuda)."""

from __future__ import annotations

import numpy as np

from ..cuda import gpu  # noqa: F401 - used by measure.measure_windows

# single precision: consumer graphics cards run double precision 32 to 64 times slower, and the offsets and
# the chosen candidates come out the same (checked against the processor measurement)
DTYPE = np.float32


def _envelopes(x, xp, sr: int = 8000, jump: int = 80):
    """measure.envelope of each row of x (B, N)."""
    n = 256
    B, N = x.shape
    starts = xp.arange(0, N - n + 1, jump)
    frames = x[:, starts[:, None] + xp.arange(n)[None, :]] * xp.asarray(np.hanning(n), dtype=x.dtype)
    spec = xp.log1p(xp.abs(xp.fft.rfft(frames, axis=2))[:, :, 4:128] * 10)
    stream = xp.maximum(xp.diff(spec, axis=1), 0).sum(axis=2)  # (B, F-1)
    F = stream.shape[1]
    if F < 25:
        return None
    # minus the moving mean of 25 (np.convolve(..., "same"): centred, the edges with zeros)
    c = xp.concatenate([xp.zeros((B, 1), stream.dtype), xp.cumsum(stream, axis=1)], axis=1)
    i = xp.arange(F)
    lo, hi = xp.clip(i - 12, 0, F), xp.clip(i + 13, 0, F)
    stream = stream - (c[:, hi] - c[:, lo]) / 25
    return (stream - stream.mean(axis=1, keepdims=True)) / (stream.std(axis=1, keepdims=True) + 1e-9)


def _delays(ref, sig, max_lag: int, xp, sr: int = 8000):
    """measure.measure_delay of each pair of rows: [(lag, reliability)]."""
    B, N = ref.shape
    n = 1 << int(np.ceil(np.log2(2 * N)))
    R = xp.fft.rfft(ref, n, axis=1) * xp.conj(xp.fft.rfft(sig, n, axis=1))
    cc = xp.fft.irfft(R / (xp.abs(R) ** 0.8 + 1e-9), n, axis=1)
    lags = np.arange(-max_lag, max_lag + 1)
    g = cc[:, xp.asarray(lags % n)]
    zg = (g - xp.median(g, axis=1, keepdims=True)) / (g.std(axis=1, keepdims=True) + 1e-12)
    er, es = _envelopes(ref, xp, sr), _envelopes(sig, xp, sr)
    L = max_lag // 80 + 1
    ze_lag = xp.zeros_like(zg)
    if er is not None and es is not None:
        m = min(er.shape[1], es.shape[1])
        if m > 4 * L + 10:
            er, es = er[:, :m], es[:, :m]
            ce = xp.stack(
                [(er[:, max(0, k) : m + min(0, k)] * es[:, max(0, -k) : m - max(0, k)]).sum(axis=1) for k in range(-L, L + 1)],
                axis=1,
            ) / m
            ze = (ce - xp.median(ce, axis=1, keepdims=True)) / (ce.std(axis=1, keepdims=True) + 1e-12)
            # np.interp(lags / 80, arange(-L, L + 1), ze), the same for every row
            pos = lags / 80 + L
            i0 = np.clip(np.floor(pos).astype(int), 0, 2 * L)
            i1 = np.clip(i0 + 1, 0, 2 * L)
            w = (pos - i0)[None, :]
            ze_lag = ze[:, xp.asarray(i0)] * xp.asarray(1 - w) + ze[:, xp.asarray(i1)] * xp.asarray(w)
    zg, ze_lag = _host(zg, xp), _host(ze_lag, xp)
    out = []
    for r in range(B):  # the 8 best GCC peaks at least 5 ms apart; the one the envelope supports best wins
        order = np.argsort(zg[r])[::-1]
        cand = []
        for k in order:
            if all(abs(k - c) > 40 for c in cand):
                cand.append(k)
            if len(cand) == 8:
                break
        points = [zg[r][k] + ze_lag[r][k] for k in cand]
        best = cand[int(np.argmax(points))]
        out.append((int(lags[best]), float(max(points))))
    return out


def _host(a, xp):
    return a.get() if hasattr(a, "get") else np.asarray(a)


def measure_windows_batched(x_src, x_dst, jobs, long: int, max_lag: int, sr: int, xp=None, batch: int = 256, show=None):
    """measure._measure_one of every job (p, candidates), in batches of window pairs on `xp`."""
    xp = xp or np
    pairs, owners = [], []  # (job number, j, d, target start, source start)
    for num, (p, cands) in enumerate(jobs):
        for j, d in cands:
            q = p - int(round(d * sr))
            if q < 0 or q + long > len(x_src) or p + long > len(x_dst):
                continue
            pairs.append((num, j, d, p, q))
    best = [None] * len(jobs)
    std_ref = {}
    for i in range(0, len(pairs), batch):
        part = pairs[i : i + batch]
        R = np.stack([x_dst[p : p + long] for _, _, _, p, _ in part]).astype(DTYPE)
        S = np.stack([x_src[q : q + long] for _, _, _, _, q in part]).astype(DTYPE)
        sr_, ss_ = R.std(axis=1), S.std(axis=1)
        keep = (sr_ >= 1e-4) & (ss_ >= 1e-4)
        if keep.any():
            res = _delays(xp.asarray(R[keep]), xp.asarray(S[keep]), max_lag, xp, sr)
        else:
            res = []
        k = 0
        for (num, j, d, p, q), ok, a, b in zip(part, keep, sr_, ss_):
            std_ref[num] = a
            if not ok:
                continue
            lag, rel = res[k]
            k += 1
            cand = (j, d + lag / sr, rel, float(b / a))
            if best[num] is None or rel > best[num][2]:
                best[num] = cand
        if show:
            show(min(i + batch, len(pairs)), len(pairs))
    return best
