"""The portable version with its own Python: the packages of the user (pip install --user) and PYTHONPATH are
not used, neither by the window nor by the programs it starts; with another Python, nothing changes."""

import os
import site
import sys

import shotsync

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(shotsync.__file__)))


def _start(monkeypatch, tmp_path, prefix: str):
    """sys.path as Python leaves it, with the packages of the user and a folder of PYTHONPATH before the
    libraries of the program; the Python running has its folder in ``prefix``."""
    user = tmp_path / "user"
    user_site = user / "Python312" / "site-packages"
    other = tmp_path / "other"
    own = os.path.join(ROOT, "python", "Lib", "site-packages")
    monkeypatch.setattr(sys, "base_prefix", prefix)
    monkeypatch.setattr(site, "getuserbase", lambda: str(user))
    monkeypatch.setattr(site, "ENABLE_USER_SITE", True)
    monkeypatch.setattr(sys, "path", [ROOT, str(other), str(user_site), own])
    monkeypatch.setenv("PYTHONPATH", str(other))
    monkeypatch.setenv("PYTHONNOUSERSITE", "")
    return [ROOT, own]


def test_the_own_python_uses_only_its_libraries(monkeypatch, tmp_path):
    kept = _start(monkeypatch, tmp_path, os.path.join(ROOT, "python"))
    shotsync._use_only_bundled_python()
    assert sys.path == kept  # (the program and its libraries; not the user's nor PYTHONPATH)
    assert site.ENABLE_USER_SITE is False
    assert os.environ["PYTHONNOUSERSITE"] == "1"  # (the programs it starts: the analysis, the editor)
    assert "PYTHONPATH" not in os.environ


def test_another_python_keeps_everything(monkeypatch, tmp_path):
    _start(monkeypatch, tmp_path, str(tmp_path / "Python314"))
    before = list(sys.path)
    shotsync._use_only_bundled_python()
    assert sys.path == before and site.ENABLE_USER_SITE is True
    assert os.environ["PYTHONPATH"] == str(tmp_path / "other") and os.environ["PYTHONNOUSERSITE"] == ""


def _tools(root, names):
    """A portable folder in ``root`` with these tools (ffmpeg and ffprobe in 'tools', mkvmerge in
    'tools/mkvtoolnix'), as the build leaves them."""
    for name in names:
        folder = root / "tools" / ("mkvtoolnix" if name == "mkvmerge" else "")
        folder.mkdir(parents=True, exist_ok=True)
        exe = folder / (name + (".exe" if os.name == "nt" else ""))
        exe.write_bytes(b"")
        exe.chmod(0o755)


def test_the_portable_version_takes_only_its_own_tools(monkeypatch, tmp_path):
    """Its tools go first in the PATH (also when the PATH had them further on); one missing in its folder is
    reported (the window and the analysis stop with a message), never taken from the system; mkvmerge too."""
    from shotsync.output.mkv import find_mkvmerge

    monkeypatch.setattr(shotsync, "_ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "python"))
    system = tmp_path / "system"
    _tools(tmp_path, ["ffmpeg", "ffprobe"])
    _tools(system, ["mkvmerge"])
    mine = [str(tmp_path / "tools"), str(tmp_path / "tools" / "mkvtoolnix")]
    monkeypatch.setenv("PATH", os.pathsep.join([str(system / "tools" / "mkvtoolnix"), mine[0]]))
    shotsync._use_bundled_ffmpeg()
    assert os.environ["PATH"].split(os.pathsep) == [mine[0], str(system / "tools" / "mkvtoolnix")]
    assert shotsync.missing_tools() == ["mkvmerge"]  # (the one of the system does not count)
    assert find_mkvmerge() is None
    _tools(tmp_path, ["mkvmerge"])
    assert shotsync.missing_tools() == []
    assert os.path.dirname(find_mkvmerge()) == mine[1]


def test_another_python_uses_the_tools_of_the_system(monkeypatch, tmp_path):
    monkeypatch.setattr(shotsync, "_ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "Python314"))
    assert shotsync.missing_tools() == []
