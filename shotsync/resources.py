"""Use of the computer's resources (the "Performance" settings), the same on any computer:

- hardware decoding: ffmpeg decodes long runs of video (the analysis, playback) on the graphics card's video
  decoder when it supports the format, and on the processor when not (video.hwdec);
- GPU calculations (CUDA): the audio measurement and the signature search on an NVIDIA card through CuPy,
  when it is installed and works (cuda);
- processor threads: the most threads the analysis uses at the same time, in every part (worker processes,
  the numeric libraries, ffmpeg); by default half of the computer's logical processors;
- priority: the analysis runs below normal priority by default, so the computer keeps responding.

The settings travel as environment variables (SHOTSYNC_*), so the processes the analysis starts (ffmpeg, the
measurement workers) follow them too. Nothing here imports numpy: early() must run before it is imported."""

from __future__ import annotations

import os
import sys

DECODE, COMPUTE, THREADS, PRIORITY = "SHOTSYNC_HW_DECODE", "SHOTSYNC_GPU_COMPUTE", "SHOTSYNC_THREADS", "SHOTSYNC_PRIORITY"
_LIBRARY_THREADS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS")


def logical_processors() -> int:
    """Logical processors this process may use."""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def auto_threads() -> int:
    """The default: half of the logical processors (at least 1)."""
    return max(1, logical_processors() // 2)


def threads() -> int:
    """The most threads to use at the same time (the setting, or the default)."""
    try:
        n = int(os.environ.get(THREADS, "0"))
    except ValueError:
        n = 0
    return min(n, logical_processors()) if n > 0 else auto_threads()


def hw_decode() -> bool:
    """Hardware decoding on (the default) or off."""
    return os.environ.get(DECODE, "auto") != "off" and not os.environ.get("SHOTSYNC_CPU_DECODE")


def gpu_compute() -> bool:
    """GPU calculations on (the default, if CuPy works) or off."""
    return os.environ.get(COMPUTE, "auto") != "off" and not (os.environ.get("SHOTSYNC_CPU") or os.environ.get("SHOTSYNC_CPU_AUDIO"))


def _limit_libraries(n: int) -> None:
    """Thread limit of the numeric libraries (BLAS/OpenMP read it when they load) and OpenCV."""
    for name in _LIBRARY_THREADS:
        os.environ[name] = str(n)
    cv2 = sys.modules.get("cv2")
    if cv2 is not None:
        try:
            cv2.setNumThreads(n)
        except Exception:  # noqa: BLE001
            pass


def _argv_value(flag: str):
    """The value of a command-line option, read before the parser (numpy must not be loaded yet)."""
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return None


def early() -> None:
    """At the start of the program, before numpy: the thread limit of the numeric libraries, from the command line
    (--threads) or the environment."""
    v = _argv_value("--threads")
    if v is not None:
        os.environ[THREADS] = v
    _limit_libraries(threads())


def configure(args) -> None:
    """The Performance settings of a run (the command-line options), for this process and the ones it starts."""
    os.environ[DECODE] = getattr(args, "hw_decode", None) or "auto"
    os.environ[COMPUTE] = getattr(args, "gpu_compute", None) or "auto"
    os.environ[THREADS] = str(getattr(args, "threads", 0) or 0)
    os.environ[PRIORITY] = getattr(args, "priority", None) or "low"
    _limit_libraries(threads())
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


def ffmpeg_threads(workers: int = 1) -> list:
    """ffmpeg options so that `workers` ffmpeg processes running at the same time share the thread limit."""
    n = max(1, threads() // max(1, workers))
    return ["-threads", str(n), "-filter_threads", str(n)]
