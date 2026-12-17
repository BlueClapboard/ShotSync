"""How much processor each part of the analysis uses: wall time and the average load of the whole processor
(all programs, as the Task Manager shows it) while that part runs. Written to the log at the end of the run,
to know with data which parts load the processor (and what the graphics card changes)."""

from __future__ import annotations

import contextlib
import sys
import time

_SECTIONS: dict = {}  # name -> [seconds, busy processor-seconds, total processor-seconds, times]


def _counters():
    """(busy, total) processor time counters of the whole computer since it started, or None."""
    try:
        if sys.platform == "win32":
            import ctypes

            idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return None
            total = kernel.value + user.value  # kernel time includes the idle time
            return total - idle.value, total
        with open("/proc/stat") as f:
            v = [int(x) for x in f.readline().split()[1:]]
        idle = v[3] + (v[4] if len(v) > 4 else 0)
        return sum(v) - idle, sum(v)
    except Exception:  # noqa: BLE001 - only for the log
        return None


@contextlib.contextmanager
def section(name: str):
    """Measures the block as part `name` (several blocks with the same name add up)."""
    t0, c0 = time.monotonic(), _counters()
    try:
        yield
    finally:
        t1, c1 = time.monotonic(), _counters()
        s = _SECTIONS.setdefault(name, [0.0, 0, 0, 0])
        s[0] += t1 - t0
        s[3] += 1
        if c0 and c1:
            s[1] += c1[0] - c0[0]
            s[2] += c1[1] - c0[1]


def report() -> list:
    """Lines for the log ("name: time, average processor %"), and starts over."""
    out = []
    for name, (sec, busy, total, n) in sorted(_SECTIONS.items(), key=lambda kv: -kv[1][0]):
        load = f"{100 * busy / total:.0f} %" if total else "?"
        out.append((name, sec, load, n))
    _SECTIONS.clear()
    return out
