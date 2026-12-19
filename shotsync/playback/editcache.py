"""What the editor works out from the two videos when it opens (the waveform it draws, the picture area without
black bars, where the source sits on the reference frame, the peaks of the raised ranges), kept in the reference's work
folder so that opening the editor again (also after closing the program) reads it instead of working it out.

The first time, those jobs run one after another (HEAVY), not all at once: opening the editor is then a little
slower to show everything, but the processor is not loaded all at the same time."""

from __future__ import annotations

import json
import threading
from pathlib import Path

HEAVY = threading.Lock()  # the editor's one-off jobs: one at a time


def _stamp(path: str) -> list:
    st = Path(path).stat()
    return [st.st_mtime, st.st_size]


def read(video: str, suffix: str, reference: str, also: str | None = None):
    """What was kept for this video (and, if given, also the other one, unchanged), or None."""
    from ..video.reader import cache_file

    try:
        f = cache_file(Path(video), suffix, Path(reference))
        if not f.is_file():
            return None
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("stamp") != _stamp(video) or (also and d.get("also") != _stamp(also)):
            return None
        return d.get("value")
    except (OSError, ValueError):
        return None


def write(video: str, suffix: str, reference: str, value, also: str | None = None) -> None:
    from ..video.reader import cache_write

    try:
        d = {"stamp": _stamp(video), "value": value}
        if also:
            d["also"] = _stamp(also)
        from ..utils import write_text_whole

        write_text_whole(cache_write(Path(video), suffix, Path(reference)), json.dumps(d))
    except (OSError, ValueError, TypeError):
        pass
