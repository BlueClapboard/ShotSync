"""The long jobs of the window (the analysis, the exports, installing the CUDA component), started from the
window: the program run in its own process with the options of the window, exactly as from the command line,
so the results are the same.

The program runs in its own process; its output arrives line by line (a progress bar redrawn with \\r
replaces its last line) and the "@@EVENT {json}" lines (what the analysis has found so far, for the sync
bar) as events. Cancel ends the program and every ffmpeg it started.

``Job`` works without Qt (callbacks from its reading thread); ``qt_job`` wraps it in Qt signals, which
reach the window's thread.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # shotsync/
CANCELLED = "Cancelled (ShotSync and the ffmpeg processes it was running)."
_one_at_a_time = threading.Lock()
_running: list = []  # the job that is running (one at a time)


def console_python() -> str:
    """The Python for the programs the window starts: python.exe next to pythonw.exe when the window was
    started without a console (its children would otherwise open console windows)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        return str(exe.with_name("python.exe"))
    return sys.executable


def kill_tree(p: subprocess.Popen) -> None:
    """Ends the program AND everything it started (ffmpeg in the foreground and in the background, even if
    paused): ending only Python would leave orphan ffmpeg processes writing."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=0x08000000)  # fmt: skip
    else:
        import signal

        try:
            os.killpg(p.pid, signal.SIGKILL)  # its process group: the program and its ffmpeg processes
        except OSError:
            p.kill()


def running():
    """The job that is running, or None."""
    return _running[0] if _running else None


def program_command(args: list):
    """The command that runs ShotSync with these options (the analysis, an export), the folder it runs in,
    and the error to show instead (None when it can run)."""
    if not PACKAGE_DIR.is_dir():
        return None, None, ("The program folder is missing: {0}", str(PACKAGE_DIR))
    args = [str(x) for x in args]
    videos = [x for x in args if not x.startswith("--")][:2]
    for x in videos:
        if not Path(x).is_file():
            return None, None, ("Video not found: {0}", x)
    cwd = str(Path(videos[-1]).parent) if videos else None
    return [console_python(), "-u", str(PACKAGE_DIR), *args], cwd, None


class Job:
    """One run of a program in the background, its output kept (lines, events) and passed on as it comes."""

    def __init__(self, cmd: list, cwd: str | None = None, on_line=None, on_event=None, on_done=None, env: dict | None = None):
        self.cmd, self.cwd = [str(c) for c in cmd], cwd
        self.on_line, self.on_event, self.on_done = on_line, on_event, on_done
        # the log of the program always in English (the window translates the labels it shows itself)
        self.env = dict(os.environ, PYTHONIOENCODING="utf-8", SHOTSYNC_EVENTS="1", SHOTSYNC_LANG="en", **(env or {}))
        self.lines: list = []
        self.events: list = []
        self.code = None
        self.proc = None
        self.cancelled = False
        self.temp = None  # where the program keeps its temporary files (its event temp_dir): deleted if cancelled
        self._thread = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Starts it; False when another job is running (one at a time)."""
        with _one_at_a_time:
            if _running:
                return False
            _running.append(self)
        self._line("> " + " ".join(f'"{c}"' if " " in c else c for c in self.cmd), False)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def wait(self, timeout: float | None = None) -> int | None:
        if self._thread:
            self._thread.join(timeout)
        return self.code

    def cancel(self) -> None:
        p = self.proc
        if p and p.poll() is None:
            self.cancelled = True
            kill_tree(p)
            self._line(CANCELLED, False)

    def _line(self, text: str, replace: bool) -> None:
        """replace: a progress line redrawn in place (it ended with \\r), which takes the place of the
        previous progress line in the window."""
        self.lines.append(text)
        if self.on_line:
            self.on_line(text, replace)

    def _run(self) -> None:
        try:
            self.proc = subprocess.Popen(self.cmd, cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, env=self.env,
                                         **({"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}))  # fmt: skip
            rest = b""
            while True:
                chunk = self.proc.stdout.read1(4096)
                if not chunk:
                    break
                rest += chunk
                parts = re.split(rb"(\r\n|\r|\n)", rest)
                rest = parts.pop()
                for text_b, sep in zip(parts[0::2], parts[1::2]):
                    self._handle(text_b, sep == b"\r")
            if rest.strip():
                self._handle(rest, False)
            self.code = self.proc.wait()
        except Exception as e:  # noqa: BLE001 (shown in the log)
            self._line(f"ERROR: {e}", False)
            self.code = -1
        finally:
            self.proc = None
            if self.cancelled:
                self._clean()
            if self.code not in (0, None) and not self.cancelled:  # (in the log file: to find out later why)
                from .. import applog

                applog.error("Job ended with code %s: %s\n  %s", self.code, " ".join(self.cmd),
                             "\n  ".join(self.lines[-30:]))  # fmt: skip
            with _one_at_a_time:
                if self in _running:
                    _running.remove(self)
            if self.on_done:
                self.on_done(self.code)

    def _clean(self) -> None:
        """After a cancel (the program ended at once, without cleaning): its temporary folder and the files it
        left half written in the work folder. (On Windows a file can stay locked a moment after the end of the
        processes: it tries again for a few seconds.)"""
        import shutil
        import time

        from ..utils import clean_parts

        t = self.temp
        if not t:
            return
        for _ in range(20):
            if t.get("path"):
                shutil.rmtree(t["path"], ignore_errors=True)
            if t.get("work") and t.get("pid"):
                clean_parts(Path(t["work"]), int(t["pid"]))
            if not (t.get("path") and Path(t["path"]).exists()):
                break
            time.sleep(0.25)

    def _handle(self, raw: bytes, replace: bool) -> None:
        text = raw.decode("utf-8", "replace").rstrip()
        if text.startswith("@@EVENT "):  # what the analysis has found so far: for the sync bar
            try:
                ev = json.loads(text[8:])
            except ValueError:
                return
            if ev.get("kind") == "temp_dir":
                self.temp = ev
                return
            self.events.append(ev)
            if self.on_event:
                self.on_event(ev)
        elif text:
            self._line(text, replace)


def qt_job(cmd: list, cwd: str | None = None, env: dict | None = None):
    """A Job whose output arrives as Qt signals in the window's thread: ``line(str, bool)``,
    ``event(object)``, ``done(int)``. Call ``.start()`` and ``.cancel()`` on it as on a Job."""
    from PySide6.QtCore import QObject, Signal

    class QtJob(QObject):
        line = Signal(str, bool)
        event = Signal(object)
        done = Signal(int)

        def __init__(self):
            super().__init__()
            self.job = Job(cmd, cwd, on_line=lambda t, r: self.line.emit(t, r), on_event=self.event.emit,
                           on_done=lambda c: self.done.emit(-1 if c is None else int(c)), env=env)  # fmt: skip

        def start(self) -> bool:
            return self.job.start()

        def cancel(self) -> None:
            self.job.cancel()

    return QtJob()
