"""Audio delay measurement: GCC-PHAT combined with an onset envelope, measured in parallel windows."""

from __future__ import annotations

import os

import numpy as np

from ..i18n import _t
from ..log import log
from ..utils import progress_bar


def envelope(x: np.ndarray, sr: int = 8000, jump=80):
    """Onset envelope (spectral flux, 100 values per second): it marks hits, notes and effects. It does not
    have the ambiguity of periodic waveforms."""
    n = 256
    if len(x) < n:
        return np.zeros(1)
    frames_loud = np.lib.stride_tricks.sliding_window_view(x, n)[::jump] * np.hanning(n)
    exp = np.log1p(np.abs(np.fft.rfft(frames_loud, axis=1))[:, 4:128] * 10)  # ~125-4000 Hz
    stream = np.maximum(np.diff(exp, axis=0), 0).sum(axis=1)
    if len(stream) < 25:
        return np.zeros(max(1, len(stream)))
    stream = stream - np.convolve(stream, np.ones(25) / 25, mode="same")  # remove the trend
    return (stream - stream.mean()) / (stream.std() + 1e-9)


def measure_delay(ref: np.ndarray, sig: np.ndarray, max_lag: int, sr: int = 8000):
    """Delay of sig relative to ref (same convention as gcc_phat) and its reliability. It combines two measurements that fail in different cases:
    - GCC-PHAT: sample-accurate, but noise or tonal music can produce false peaks;
    - onset envelope (hits, notes, effects): less precise (10 ms), but not fooled by those false peaks.
    The best GCC-PHAT peaks are taken and the one best supported by the envelope wins."""
    n = 1 << int(np.ceil(np.log2(len(ref) + len(sig))))
    R = np.fft.rfft(ref, n) * np.conj(np.fft.rfft(sig, n))
    cc = np.fft.irfft(R / (np.abs(R) ** 0.8 + 1e-9), n)
    lags = np.arange(-max_lag, max_lag + 1)
    g = cc[lags % n]
    zg = (g - np.median(g)) / (np.std(g) + 1e-12)
    # envelopes
    er, is_ = envelope(ref, sr), envelope(sig, sr)
    m = min(len(er), len(is_))
    L = max_lag // 80 + 1
    if m > 4 * L + 10:
        er, is_ = er[:m], is_[:m]
        ce = (
            np.array(
                [
                    np.dot(er[max(0, k) : m + min(0, k)], is_[max(0, -k) : m - max(0, k)])
                    for k in range(-L, L + 1)
                ]
            )
            / m
        )
        ze = (ce - np.median(ce)) / (np.std(ce) + 1e-12)
        ze_lag = np.interp(lags / 80, np.arange(-L, L + 1), ze)
    else:
        ze_lag = np.zeros_like(zg)
    # candidates: the 8 best GCC peaks, at least 5 ms apart
    order = np.argsort(zg)[::-1]
    cand = []
    for k in order:
        if all(abs(k - c) > 40 for c in cand):
            cand.append(k)
        if len(cand) == 8:
            break
    points = [zg[k] + ze_lag[k] for k in cand]
    best = cand[int(np.argmax(points))]
    return int(lags[best]), float(max(points))


# parallel audio measurement
_MW = {}


def _mw_init(names, shapes, long: int, max_lag: int, sr: int) -> None:
    """Worker process start-up: maps the shared audio buffers."""
    from multiprocessing import shared_memory

    _MW["shm"] = [shared_memory.SharedMemory(name=n) for n in names]
    _MW["x_src"] = np.ndarray(shapes[0], dtype=np.float32, buffer=_MW["shm"][0].buf)
    _MW["x_ref"] = np.ndarray(shapes[1], dtype=np.float32, buffer=_MW["shm"][1].buf)
    _MW.update(long=long, max_lag=max_lag, sr=sr)


def _measure_one(x_src: np.ndarray, x_ref: np.ndarray, p, cands, long: int, max_lag: int, sr: int):
    """One 6 s window: the best of the candidate segments (j, A, reliability, gain)."""
    ref = x_ref[p : p + long]
    if np.std(ref) < 1e-4:
        return None
    best = None
    for j, d in cands:
        q = p - int(round(d * sr))
        if q < 0 or q + long > len(x_src):
            continue
        seg = x_src[q : q + long]
        if np.std(seg) < 1e-4:
            continue
        lag, rel = measure_delay(ref, seg, max_lag, sr)
        if best is None or rel > best[2]:
            best = (j, d + lag / sr, rel, float(np.std(seg) / np.std(ref)))
    return best


def _mw_batch(batch):
    """Worker process: measures a batch of windows."""
    return [
        _measure_one(_MW["x_src"], _MW["x_ref"], p, cands, _MW["long"], _MW["max_lag"], _MW["sr"])
        for p, cands in batch
    ]


def measure_windows(*args, **kw):
    """_measure_windows, counted in the processor use log (cpuuse)."""
    from ..cpuuse import section

    with section(_t("measuring the audio offset")):
        return _measure_windows(*args, **kw)


def _measure_windows(x_src: np.ndarray, x_ref: np.ndarray, jobs, long: int, max_lag: int, sr: int, quiet=False,
                     parallel: bool = True):  # fmt: skip
    """Measures all the windows, spread over the processor cores (the audio is shared in memory, not
    copied). If that is not possible, one at a time as before. quiet: without a progress bar. parallel=False:
    never in other processes (from the window: the same measurement, in this process)."""
    import time

    begin_t = time.time()
    show = (lambda *a, **k: None) if quiet else progress_bar
    end = (lambda: None) if quiet else (lambda: log.info(""))
    total = len(jobs)
    from .gpu import gpu, measure_windows_batched

    xp = gpu()
    if xp is not None and total:
        try:
            out = measure_windows_batched(
                x_src, x_ref, jobs, long, max_lag, sr, xp,
                show=lambda d, n: show(_t("measuring the audio offset (graphics card)"), d, n, begin_t),
            )
            end()
            return out
        except Exception as e:  # noqa: BLE001 - out of card memory, driver...: the processor
            log.info(_t("\n  (graphics card measurement failed: {0}; using the processor)").format(e))
    cores = (os.cpu_count() or 1) if PARALLEL and parallel else 1
    if cores > 1 and total > 200:
        try:
            from concurrent.futures import ProcessPoolExecutor
            from multiprocessing import shared_memory

            shm = [shared_memory.SharedMemory(create=True, size=max(1, x.nbytes)) for x in (x_src, x_ref)]
            try:
                for m, x in zip(shm, (x_src, x_ref)):
                    np.ndarray(x.shape, dtype=np.float32, buffer=m.buf)[:] = x
                size = 40
                batches = [jobs[i : i + size] for i in range(0, total, size)]
                res = [None] * len(batches)
                import multiprocessing

                with ProcessPoolExecutor(
                    cores,
                    mp_context=multiprocessing.get_context("spawn"),
                    initializer=_mw_init,
                    initargs=([m.name for m in shm], [x_src.shape, x_ref.shape], long, max_lag, sr),
                ) as ex:
                    futures = {ex.submit(_mw_batch, batch_): i for i, batch_ in enumerate(batches)}
                    done_list = 0
                    from concurrent.futures import as_completed

                    for f in as_completed(futures):
                        res[futures[f]] = f.result()
                        done_list += len(batches[futures[f]])
                        show(
                            _t("measuring the audio offset ({0} cores)").format(cores),
                            done_list,
                            total,
                            begin_t,
                        )
                end()
                return [r for batch in res for r in batch]
            finally:
                for m in shm:
                    m.close()
                    m.unlink()
        except Exception as e:  # noqa: BLE001
            log.info(_t("\n  (parallel measurement failed: {0}; measuring one at a time)").format(e))
    out = []
    for num, (p, cands) in enumerate(jobs, 1):
        if num % 20 == 0 or num == total:
            show(_t("measuring the audio offset"), num, total, begin_t)
        out.append(_measure_one(x_src, x_ref, p, cands, long, max_lag, sr))
    end()
    return out


PARALLEL = not os.environ.get("SHOTSYNC_NO_PARALLEL")  # to compare with the one-at-a-time measurement
