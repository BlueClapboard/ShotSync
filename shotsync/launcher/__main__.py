"""Entry point: python -m shotsync.launcher (pythonw on Windows: without a console window, see ShotSync.bat)."""

import os
import subprocess
import sys
import traceback
from pathlib import Path


class _Tail:
    """Instead of a console: keeps the last part of what is written (to show it if the program cannot start)."""

    def __init__(self, size: int = 6000) -> None:
        self.text, self.size = "", size

    def write(self, s: str) -> int:
        self.text = (self.text + s)[-self.size :]
        return len(s)

    def flush(self) -> None:
        pass


def _without_console() -> bool:
    """Started with pythonw (no console): the output goes nowhere and the programs it starts (ffmpeg, the
    analysis) must not open console windows of their own."""
    if sys.stderr is not None and sys.stdout is not None:
        return False
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
    sys.stderr = _Tail()
    if os.name == "nt":
        popen = subprocess.Popen

        class NoWindow(popen):
            def __init__(self, *a, **k) -> None:
                if not k.get("creationflags"):
                    k["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
                super().__init__(*a, **k)

        subprocess.Popen = NoWindow
    return True


def _report(message: str) -> None:
    """The program could not start: the message in a small window and in 'shotsync_error.txt' next to the
    program."""
    try:
        (Path(__file__).resolve().parents[2] / "shotsync_error.txt").write_text(message, encoding="utf-8")
    except OSError:
        pass
    if os.name == "nt":
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, message[-1500:], "ShotSync", 0x10)


if __name__ == "__main__":
    quiet = _without_console()
    from ..ui.analysis import main

    try:
        code = main()
    except SystemExit as e:  # an error in the arguments
        code = e.code if isinstance(e.code, int) else 1
    except Exception:
        if not quiet:
            raise
        sys.stderr.write(traceback.format_exc())
        code = 1
    if quiet and code:
        _report(sys.stderr.text.strip() or "ShotSync could not start.")
    raise SystemExit(code)
