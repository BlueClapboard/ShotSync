"""Messages for the user: a ``logging`` logger that writes plain lines to the standard output."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("shotsync")


def setup_logging(level: int = logging.INFO) -> None:
    """Sends the program messages to the standard output, without prefixes (they are read by people)."""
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
