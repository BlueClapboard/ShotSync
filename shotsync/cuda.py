"""CuPy (calculations on an NVIDIA graphics card) when it is installed and works. It is an optional component
(more than 1 GB with NVIDIA's CUDA libraries, and only for NVIDIA cards): the Performance settings install it in
the program's own folder (addons/cuda, so the portable version stays portable), or it can be installed in the
Python of the system (pip install "cupy-cuda12x[ctk]"). Without it everything is calculated with numpy on the
processor, with the same results.
The Performance setting "GPU calculations" turns it off (resources)."""

from __future__ import annotations

import os
import sys

from .resources import gpu_compute

ADDON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "addons", "cuda")
PACKAGE = "cupy-cuda12x[ctk]"  # CUDA 12: the cards of the last ten years (CUDA 13 leaves out Pascal and older)


def install_command(python: str) -> list:
    """The pip command that installs the component in the program's folder (--target: pip's own option)."""
    return [python, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--upgrade",
            "--target", str(ADDON), PACKAGE]  # fmt: skip


_XP = None


def use_addon() -> None:
    """The component installed in the program's folder, if it is there, before the Python of the system. NVIDIA's
    library finder (cuda.pathfinder) looks for the CUDA headers and libraries only in the Python package folders
    (site.getsitepackages), so the component's folder is added to that list too. numpy is loaded first, so that
    the program keeps its own numpy and not the copy pip put in the component."""
    if not os.path.isdir(ADDON) or ADDON in sys.path:
        return
    import site

    import numpy  # noqa: F401

    sys.path.insert(0, ADDON)
    original = site.getsitepackages

    def with_addon(*args, **kwargs):
        return [ADDON] + [p for p in original(*args, **kwargs) if p != ADDON]

    site.getsitepackages = with_addon


def gpu():
    """The cupy module if it is installed and a card answers, else None (checked once)."""
    global _XP
    if _XP is None:
        _XP = False
        if gpu_compute():
            try:
                import warnings

                use_addon()
                with warnings.catch_warnings():  # CuPy warns when it cannot find a CUDA toolkit: the test decides
                    warnings.simplefilter("ignore")
                    import cupy

                    _works(cupy)
                _XP = cupy
            except Exception:  # noqa: BLE001 - no CuPy, no card, no driver or no CUDA libraries: the processor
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


def _works(cupy) -> None:
    """A small calculation with everything ShotSync uses on the card (matrix product, FFT, compiled element
    operations): a CuPy without NVIDIA's CUDA libraries loads, but fails here."""
    x = cupy.arange(64, dtype=cupy.float32).reshape(8, 8)
    y = x @ x.T
    f = cupy.abs(cupy.fft.rfft(x, axis=1))
    z = cupy.where(x > 3, x, -1).argmax(axis=1)
    float(y.sum() + f.sum() + z.sum() + cupy.median(x))


def device_name() -> str:
    """Name of the card CuPy calculates on ("" without CuPy)."""
    xp = gpu()
    if xp is None:
        return ""
    try:
        name = xp.cuda.runtime.getDeviceProperties(0)["name"]
        return name.decode() if isinstance(name, bytes) else str(name)
    except Exception:  # noqa: BLE001
        return "CUDA"
