"""CuPy (calculations on an NVIDIA graphics card) when it is installed and works: pip install cupy-cuda12x.
Without it everything is calculated with numpy on the processor, with the same results.
SHOTSYNC_CPU=1 (or SHOTSYNC_CPU_AUDIO=1) turns it off."""

from __future__ import annotations

import os

_XP = None


def gpu():
    """The cupy module if it is installed and a card answers, else None (checked once)."""
    global _XP
    if _XP is None:
        _XP = False
        if not (os.environ.get("SHOTSYNC_CPU") or os.environ.get("SHOTSYNC_CPU_AUDIO")):
            try:
                import cupy

                cupy.zeros(8).sum().item()  # a card and a driver that work
                _XP = cupy
            except Exception:  # noqa: BLE001 - no CuPy, no card or no driver: the processor
                _XP = False
    return _XP or None


def on_card(video, name: str = "signatures"):
    """The array video.<name> kept on the card (uploaded once per video)."""
    xp = gpu()
    key = "_card_" + name
    kept = getattr(video, key, None)
    now = getattr(video, name)
    if kept is None or kept[0] is not now:  # new or replaced array: upload it again
        kept = (now, xp.asarray(now))
        setattr(video, key, kept)
    return kept[1]


def host(a):
    """An array from the card back as a numpy array (a numpy one as it is)."""
    import numpy as np

    return a.get() if hasattr(a, "get") else np.asarray(a)
