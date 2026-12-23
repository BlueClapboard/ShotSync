"""The program's own log file: errors, warnings and what the computer has, to find out what went wrong on another
person's computer. One file in the user's folder for application logs, never in the program's folder (it may be
read-only, and the portable version stays clean):

- Windows: %LOCALAPPDATA%\\ShotSync\\shotsync.log
- macOS: ~/Library/Logs/ShotSync/shotsync.log
- Linux: $XDG_STATE_HOME/shotsync/shotsync.log (~/.local/state/shotsync/shotsync.log)

It never grows past 1 MB (then it becomes shotsync.log.1, the one before is deleted): at most 2 MB in all.
What it writes: a line with the versions when the program starts, every error that is not caught (with its
traceback, from any thread), Qt's warnings, the jobs that end with an error (the command and the last lines of
its output) and the warnings of the program (warn()).

A crash of the process itself (Qt or another native library: nothing in Python gets to write) leaves where each
thread was in crash-<process>.log, next to it (faulthandler); the next start copies it into the log and deletes
it."""

from __future__ import annotations

import faulthandler
import logging
import os
import platform
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__

log = logging.getLogger("shotsync.app")
_started = False
_crash_file = None  # (kept open: faulthandler writes to it when the process crashes)


def folder() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ShotSync"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "ShotSync"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "shotsync"


def path() -> Path:
    return folder() / "shotsync.log"


def start() -> None:
    """Opens the log (once) and catches the errors no one catches. Without a writable folder, nothing is written
    and the program works the same."""
    global _started
    if _started:
        return
    _started = True
    log.setLevel(logging.INFO)
    log.propagate = False
    try:
        folder().mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path(), maxBytes=1_000_000, backupCount=1, encoding="utf-8", delay=True)
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    log.info("ShotSync %s started: %s, Python %s (%s)", __version__, platform.platform(), platform.python_version(),
             sys.executable)  # fmt: skip
    threading.Thread(target=_versions, daemon=True).start()

    previous = sys.excepthook

    def on_error(kind, value, tb):
        log.error("Uncaught error", exc_info=(kind, value, tb))
        previous(kind, value, tb)

    def on_thread_error(args):
        if args.exc_type is not SystemExit:
            log.error("Uncaught error in thread %s", getattr(args.thread, "name", "?"),
                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))  # fmt: skip

    sys.excepthook = on_error
    threading.excepthook = on_thread_error
    _crashes()
    _qt_messages()


def _alive(pid: int) -> bool:
    """Whether another process with that number is running (POSIX; on Windows the open file says it: it cannot be
    deleted while its process runs)."""
    if sys.platform == "win32":
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _crashes() -> None:
    """What the crash of a run left in its crash-<process>.log goes into the log (one file per process: the
    launcher, the analysis and the editor run at the same time); then faulthandler writes in this process's
    own file if it crashes. The files of the runs that ended well (empty) are deleted."""
    global _crash_file
    for old in folder().glob("crash-*.log"):
        try:
            pid = int(old.stem.split("-", 1)[1])
            if pid == os.getpid() or (not old.stat().st_size and _alive(pid)):
                continue
            if old.stat().st_size:
                text = old.read_text(encoding="utf-8", errors="replace")[-20000:]
                log.error("A previous run crashed (where each thread was):\n%s", text.rstrip())
            old.unlink()
        except (OSError, ValueError):
            continue  # (on Windows: its process is still running)
    try:
        _crash_file = open(folder() / f"crash-{os.getpid()}.log", "w", encoding="utf-8")  # noqa: SIM115
        faulthandler.enable(_crash_file, all_threads=True)
    except (OSError, RuntimeError):
        _crash_file = None


def _versions() -> None:
    """The versions of the libraries and of ffmpeg (in the background: ffmpeg takes a moment to answer)."""
    parts = []
    for name in ("PySide6", "av", "numpy", "scipy", "cv2"):
        try:
            module = __import__(name)
            parts.append(f"{name} {getattr(module, '__version__', '?')}")
        except Exception:  # noqa: BLE001 - not installed, or it cannot load: that is worth knowing too
            parts.append(f"{name} missing")
    try:
        import subprocess

        r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10,
                           creationflags=0x08000000 if os.name == "nt" else 0)  # fmt: skip
        parts.append((r.stdout.splitlines() or ["ffmpeg ?"])[0])
    except Exception as e:  # noqa: BLE001
        parts.append(f"ffmpeg not found ({e})")
    log.info("Libraries: %s", "; ".join(parts))


def _qt_messages() -> None:
    """Qt's own warnings and errors (a picture it cannot load, an audio device that fails...) into the log."""
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except Exception:  # noqa: BLE001 - the command line program has no Qt
        return
    levels = {QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}  # fmt: skip

    def handler(kind, _context, message):
        level = levels.get(kind)
        if level is not None:
            log.log(level, "Qt: %s", message)
        if kind != QtMsgType.QtDebugMsg and sys.stderr is not None:
            try:
                sys.stderr.write(message + "\n")
            except Exception:  # noqa: BLE001
                pass

    qInstallMessageHandler(handler)


def warn(message: str, *args) -> None:
    log.warning(message, *args)


def error(message: str, *args, exc_info=None) -> None:
    log.error(message, *args, exc_info=exc_info)
