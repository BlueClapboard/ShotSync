"""ShotSync: synchronises the audio and subtitles of one version of a video with another version (different edit, frame rate or source)."""

import os as _os

__version__ = "2.0.0"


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


_use_bundled_ffmpeg()


def _early_resources() -> None:
    """The processor thread limit for the numeric libraries, before numpy is loaded (resources)."""
    from . import resources

    resources.early()


_early_resources()
