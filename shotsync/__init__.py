"""ShotSync: synchronises the audio and subtitles of one version of a video with another version (different edit, frame rate or source)."""

import os as _os

__version__ = "2.0.0b3"


_ROOT = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))  # (the folder of the program)
TOOLS = ("ffmpeg", "ffprobe", "mkvmerge")


def _norm(p: str) -> str:
    return _os.path.normcase(_os.path.realpath(p or "."))


def own_python() -> bool:
    """This is the portable version (the zip or the installer): it runs on its own Python, the folder 'python'
    next to the program, and uses only what it carries."""
    import sys

    return _norm(sys.base_prefix) == _norm(_os.path.join(_ROOT, "python"))


def tool_folders() -> list:
    """The folders of the tools the portable version carries: ffmpeg and ffprobe in 'tools', MKVToolNix
    (mkvmerge) in 'tools/mkvtoolnix' on Windows."""
    tools = _os.path.join(_ROOT, "tools")
    return [f for f in (tools, _os.path.join(tools, "mkvtoolnix")) if _os.path.isdir(f)]


def missing_tools() -> list:
    """The tools the portable version does not find in its own folder (it never takes those of the system:
    another version could behave differently). Empty when it has them all, and with another Python."""
    import shutil

    if not own_python():
        return []
    where = _os.pathsep.join(tool_folders())
    return [t for t in TOOLS if not (where and shutil.which(t, path=where))]


def _use_bundled_ffmpeg() -> None:
    """The tools the portable version carries go first in the PATH, before any of the system (also when the
    PATH had them further on); without that folder, the ones in the PATH are used, as always."""
    folders = tool_folders()
    if not folders:
        return
    path = _os.environ.get("PATH", "")
    mine = {_norm(f) for f in folders}
    parts = [x for x in (path.split(_os.pathsep) if path else []) if _norm(x) not in mine]
    _os.environ["PATH"] = _os.pathsep.join(folders + parts)


def _use_only_bundled_python() -> None:
    """The portable version carries its own Python (folder 'python' next to the program) with its libraries,
    and uses only those. Python also adds by itself, before them, the packages the user installed for the same
    version (pip install --user: in %APPDATA%\\Python on Windows, ~/.local on Linux, ~/Library/Python on Mac)
    and the folders of PYTHONPATH: another numpy there (1.x, with the scipy made for 2.x) breaks the analysis.
    They are taken out of the search here (before anything imports them) and for the programs it starts (the
    analysis, the editor). On Windows its Python is also isolated from the start (a ._pth file next to it, see
    the build): nothing of that is read at all. With another Python (the one installed in the system), nothing
    changes."""
    import site
    import sys

    if not own_python():
        return
    user = _norm(site.getuserbase())
    outside = {_norm(p) for p in _os.environ.get("PYTHONPATH", "").split(_os.pathsep) if p}

    def foreign(p: str) -> bool:
        n = _norm(p)
        if n == _norm(_ROOT):  # (the program itself: python -m shotsync from its folder)
            return False
        return n in outside or n == user or n.startswith(user + _os.sep)

    sys.path[:] = [p for p in sys.path if not foreign(p)]
    site.ENABLE_USER_SITE = False
    _os.environ["PYTHONNOUSERSITE"] = "1"  # (the programs it starts: the analysis, the editor)
    _os.environ.pop("PYTHONPATH", None)


_use_only_bundled_python()
_use_bundled_ffmpeg()
