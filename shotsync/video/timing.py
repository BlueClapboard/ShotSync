"""Speed between the versions (from the metadata) and coarse map of matching scenes."""

from bisect import bisect_left

import numpy as np

from ..cuda import gpu, host, on_card
from ..errors import ShotSyncError
from ..i18n import _t
from ..log import log
from ..utils import ANCHOR_THRESHOLD, progress_bar
from .reader import Video


def _anchors_on_card(source: Video, reference: Video, indices, window: int, xp) -> list:
    """global_anchors' search on the graphics card: the same, but only the best match of each source frame,
    its value and the best one outside its window come back from the card."""
    fn = on_card(reference) * xp.asarray(reference.valid[:, None])
    src = on_card(source)
    cols = xp.arange(fn.shape[0])
    anchors = []
    for k in range(0, len(indices), 256):
        batch = indices[k : k + 256]
        sim = src[xp.asarray(batch)] @ fn.T
        j = sim.argmax(axis=1)
        best = sim[xp.arange(len(batch)), j]
        near = xp.abs(cols[None, :] - j[:, None]) <= window
        second = xp.where(near, -1, sim).max(axis=1)
        j, best, second = host(j), host(best), host(second)
        for row, i in enumerate(batch):
            if best[row] >= ANCHOR_THRESHOLD and best[row] - second[row] >= 0.04:  # not repeated or ambiguous
                anchors.append((i, int(j[row])))
        progress_bar(
            _t("coarse map (searching each scene in the other version)"),
            min(k + 256, len(indices)),
            len(indices),
        )
    return anchors


def global_anchors(source: Video, reference: Video, every_s: float = 0.5):
    """Searches the WHOLE reference for the twin of a source frame every half second. Used to find the coarse
    map even if scenes have been cut or moved."""
    step = max(1, round(source.fps * every_s))
    indices = [i for i in range(0, len(source), step) if source.valid[i]]
    window = int(reference.fps * 2)
    xp = gpu()
    if xp is not None:
        try:
            anchors = _anchors_on_card(source, reference, indices, window, xp)
            log.info("")
            return increasing_chain(anchors)
        except Exception as e:  # noqa: BLE001 - out of card memory, driver...: the processor
            log.info(_t("\n  (graphics card failed: {0}; using the processor)").format(e))
    fn = np.where(reference.valid[:, None], reference.signatures, 0)
    anchors = []
    for k in range(0, len(indices), 256):
        batch = indices[k : k + 256]
        sim = source.signatures[batch] @ fn.T
        for row, i in enumerate(batch):
            s = sim[row]
            j = int(s.argmax())
            best = s[j]
            if best < ANCHOR_THRESHOLD:
                continue
            s[max(0, j - window) : j + window + 1] = -1
            if best - s.max() >= 0.04:  # discard repeated or ambiguous shots
                anchors.append((i, j))
        progress_bar(
            _t("coarse map (searching each scene in the other version)"),
            min(k + 256, len(indices)),
            len(indices),
        )
    log.info("")
    return increasing_chain(anchors)


def increasing_chain(anchors):
    """Longest sequence of anchors in the same order in both versions."""
    anchors = sorted(anchors)
    queues, idx, prev_item = [], [], [-1] * len(anchors)
    for n, (_, j) in enumerate(anchors):
        pos = bisect_left(queues, j)
        if pos == len(queues):
            queues.append(j)
            idx.append(n)
        else:
            queues[pos] = j
            idx[pos] = n
        prev_item[n] = idx[pos - 1] if pos > 0 else -1
    res, n = [], idx[-1] if idx else -1
    while n != -1:
        res.append(anchors[n])
        n = prev_item[n]
    return res[::-1]


FILM_RATES = (24000 / 1001, 24.0, 25.0)


def time_scale(coarse, fps_src: float, fps_ref: float):
    """Speed of the source relative to the reference ACCORDING TO THE METADATA (fps_src / fps_ref), for the
    video and for the audio. A measured speed is never used.

    Only exception: if the frame rates differ only by the 0.1 % of NTSC (23.976 vs 24, 29.97 vs 30), the
    metadata is not enough: a 24 fps video may be the same 23.976 master with duplicated frames. The
    video then chooses between those two possibilities, both taken from the metadata.

    Returns (scale, description): t_reference = scale * t_source + offset."""
    meta = fps_src / fps_ref
    if abs(meta - 1) < 1e-6:
        return 1.0, _t("same speed (metadata)")
    ntsc = abs(abs(meta - 1) - 0.001) <= 0.0002
    if ntsc:
        dup = _t("the reference") if fps_ref > fps_src else _t("the source")
        candidates = {
            _t("same speed: {0} has 1 duplicated frame every 1000 to go from {1:.3f} to {2:.3f} fps").format(
                dup, min(fps_src, fps_ref), max(fps_src, fps_ref)
            ): 1.0,
            _t("according to the metadata x{0:.5f}").format(meta): meta,
        }
    else:
        # PAL (25 vs 23.976/24) or another large difference: normally it is sped up, but there is PAL video at
        # real speed (converted by repeating or blending fields, like NTSC telecine). The video decides
        # between those two possibilities.
        faster = _t("the source") if fps_src > fps_ref else _t("the reference")
        candidates = {
            _t("according to the metadata x{0:.5f} (e.g. PAL speed-up)").format(meta): meta,
            _t(
                "same speed: {0} runs at {1:.3f} fps without speed-up (repeated fields or frames, like a telecine)"
            ).format(faster, max(fps_src, fps_ref)): 1.0,
        }
    a = np.array([x for x, _ in coarse], float) / fps_src
    n = np.array([y for _, y in coarse], float) / fps_ref
    da_l, dn_l = [], []
    for jump in (1, 2, 4, 8, 16, 32, 64, 128, 256, 512):
        if jump >= len(a):
            break
        da, dn = a[jump:] - a[:-jump], n[jump:] - n[:-jump]
        ok = da >= 3
        da_l.append(da[ok])
        dn_l.append(dn[ok])
    if not da_l or sum(len(x) for x in da_l) < 10:
        return meta, _t("according to the metadata x{0:.5f}").format(meta)
    da, dn = np.concatenate(da_l), np.concatenate(dn_l)
    tol = 1.5 / fps_ref
    votes = {k: int(np.sum(np.abs(dn - c * da) < tol)) for k, c in candidates.items()}
    for k, v in votes.items():
        log.info(
            _t("    x{0:.5f}: explains {1:.0f} % of the scene pairs").format(candidates[k], 100 * v / len(da))
        )
    name_ = max(votes, key=votes.get)
    if not ntsc:
        n_meta, n_same = list(votes.values())
        if not (n_same > 2 * n_meta and n_same >= 0.25 * len(da)):
            name_ = list(votes)[0]  # when in doubt, the metadata
    return candidates[name_], name_


def forced_speed(param_value: str, fps_src: float, fps_ref: float):
    """--speed: 'same', 'fps' (from the metadata, e.g. PAL 25/23.976) or a number."""
    if param_value == "same":
        return 1.0, _t("same speed (forced with --speed)")
    if param_value == "fps":
        return fps_src / fps_ref, _t("according to the frame rates x{0:.5f} (forced with --speed)").format(
            fps_src / fps_ref
        )
    try:
        if "/" in param_value:
            x, y = param_value.split("/")
            v = float(x.replace(",", ".")) / float(y.replace(",", "."))
        else:
            v = float(param_value.replace(",", "."))
    except ValueError:
        raise ShotSyncError(
            _t("--speed {0}: use auto, fps, same or a number (1.04271 or 25/23.976)").format(param_value)
        )
    return v, _t("x{0:.5f} (forced with --speed)").format(v)
