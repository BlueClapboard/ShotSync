"""Messages for the user: a ``logging`` logger that writes plain lines to the standard output."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("shotsync")


def _utf8_output() -> None:
    """Output redirected to a file or a pipe is written in UTF-8: otherwise Windows uses the local code page
    (cp1252...), which cannot write the symbols of the progress bars and some names, and every such message
    fails. A console needs nothing (Python writes Unicode to it directly)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty() and (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass  # a replaced stream (e.g. in the tests) stays as it is


def setup_logging(level: int = logging.INFO) -> None:
    """Sends the program messages to the standard output, without prefixes (they are read by people)."""
    _utf8_output()
    if not any(getattr(h, "_shotsync", False) for h in log.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        handler._shotsync = True
        log.addHandler(handler)
    log.setLevel(level)
    log.propagate = False


def progress(text: str) -> None:
    """Writes on the current line without ending it (progress bars and 'working...' messages)."""
    sys.stdout.write(text)
    sys.stdout.flush()
