"""ShotSync: synchronises the audio and subtitles of one version of a video with another version (different edit, frame rate or source)."""

import os as _os

__version__ = "2.0.0b2"


def _use_bundled_ffmpeg() -> None:
    """The portable version carries its tools in a folder 'tools' next to the program: ffmpeg and ffprobe,
    and MKVToolNix (mkvmerge, in 'tools/mkvtoolnix' on Windows). They are used before the ones
    installed in the system; without that folder, the ones in the PATH are used, as always."""
    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    tools = _os.path.join(root, "tools")
    folders = [f for f in (tools, _os.path.join(tools, "mkvtoolnix")) if _os.path.isdir(f)]
    path = _os.environ.get("PATH", "")
    parts = path.split(_os.pathsep) if path else []
    new = [f for f in folders if f not in parts]
    if new:
        _os.environ["PATH"] = _os.pathsep.join(new + parts)


def _use_only_bundled_python() -> None:
    """The portable version carries its own Python (folder 'python' next to the program) with its libraries,
    and uses only those. Python also adds by itself, before them, the packages the user installed for the same
    version (pip install --user: in %APPDATA%\\Python on Windows, ~/.local on Linux, ~/Library/Python on Mac)
    and the folders of PYTHONPATH: another numpy there (1.x, with the scipy made for 2.x) breaks the analysis.
    They are taken out of the search here (before anything imports them) and for the programs it starts (the
    analysis, the editor). With another Python (the one installed in the system), nothing changes."""
    import site
    import sys

    def norm(p: str) -> str:
        return _os.path.normcase(_os.path.realpath(p or "."))

    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    if norm(sys.base_prefix) != norm(_os.path.join(root, "python")):
        return
    user = norm(site.getuserbase())
    outside = {norm(p) for p in _os.environ.get("PYTHONPATH", "").split(_os.pathsep) if p}

    def foreign(p: str) -> bool:
        n = norm(p)
        if n == norm(root):  # (the program itself: python -m shotsync from its folder)
            return False
        return n in outside or n == user or n.startswith(user + _os.sep)

    sys.path[:] = [p for p in sys.path if not foreign(p)]
    site.ENABLE_USER_SITE = False
    _os.environ["PYTHONNOUSERSITE"] = "1"  # (the programs it starts: the analysis, the editor)
    _os.environ.pop("PYTHONPATH", None)


_use_only_bundled_python()
_use_bundled_ffmpeg()
