"""Use of the computer's resources (the "Performance" settings), the same on any computer:

- hardware decoding: ffmpeg decodes long runs of video (the analysis, playback) on the graphics card's video
  decoder when it supports the format, and on the processor when not (video.hwdec);
- GPU calculations (CUDA): the audio measurement and the signature search on an NVIDIA card through CuPy,
  when it is installed and works (cuda);
- priority: normal by default; low makes the analysis give way to the other programs.

The settings travel as environment variables (SHOTSYNC_*), so the processes the analysis starts (ffmpeg, the
measurement workers) follow them too. How many cores each part uses is left to it (ffmpeg, numpy and the
measurement workers use the processor's cores) and to the system, which shares them out."""

from __future__ import annotations

import os
import sys

DECODE, COMPUTE, PRIORITY = "SHOTSYNC_HW_DECODE", "SHOTSYNC_GPU_COMPUTE", "SHOTSYNC_PRIORITY"


def logical_processors() -> int:
    """Logical processors this process may use."""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def hw_decode() -> bool:
    """Hardware decoding on (the default) or off."""
    return os.environ.get(DECODE, "auto") != "off" and not os.environ.get("SHOTSYNC_CPU_DECODE")


def gpu_compute() -> bool:
    """GPU calculations on (the default, if CuPy works) or off."""
    return os.environ.get(COMPUTE, "auto") != "off" and not (os.environ.get("SHOTSYNC_CPU") or os.environ.get("SHOTSYNC_CPU_AUDIO"))


def configure(args) -> None:
    """The Performance settings of a run (the command-line options), for this process and the ones it starts."""
    os.environ[DECODE] = getattr(args, "hw_decode", None) or "auto"
    os.environ[COMPUTE] = getattr(args, "gpu_compute", None) or "auto"
    os.environ[PRIORITY] = getattr(args, "priority", None) or "normal"
    if os.environ[PRIORITY] == "low":
        lower_priority()


def lower_priority() -> None:
    """This process (and the ones it starts, which inherit it) below normal priority."""
    try:
        if sys.platform == "win32":
            import ctypes

            BELOW_NORMAL = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), BELOW_NORMAL)
        else:
            os.nice(10)
    except Exception:  # noqa: BLE001 - not allowed or not available: normal priority
        pass
