"""The window's jobs (shotsync/ui/jobs.py): output line by line, progress redrawn in place, analysis events,
one job at a time, and Cancel ending the program and what it started."""

import sys
import time
from pathlib import Path

from shotsync.ui import jobs

SCRIPT = r"""
import sys, time, subprocess
print("starting", flush=True)
for p in (10, 50, 100):
    sys.stdout.write(f"progress {p}%\r"); sys.stdout.flush(); time.sleep(0.05)
print()
print('@@EVENT {"kind": "segment", "n": 3}', flush=True)
print("café ✓", flush=True)
if len(sys.argv) > 1:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    print("child", child.pid, flush=True)
    time.sleep(60)
"""


def run(args=(), cancel_after=None):
    got = []
    job = jobs.Job([sys.executable, "-c", SCRIPT, *args], on_line=lambda t, r: got.append((t, r)))
    assert job.start()
    if cancel_after:
        time.sleep(cancel_after)
        job.cancel()
    job.wait(30)
    return job, got


def test_output_progress_and_events():
    job, got = run()
    assert job.code == 0
    assert ("starting", False) in got and ("café ✓", False) in got
    assert ("progress 50%", True) in got  # redrawn in place
    assert job.events == [{"kind": "segment", "n": 3}]
    assert not any(t.startswith("@@EVENT") for t, _ in got)


def test_one_at_a_time_and_cancel_ends_the_children():
    got = []
    job = jobs.Job([sys.executable, "-c", SCRIPT, "child"], on_line=lambda t, r: got.append(t))
    assert job.start()
    assert not jobs.Job([sys.executable, "-c", "pass"]).start()  # another one is running
    for _ in range(100):
        if any(t.startswith("child ") for t in got):
            break
        time.sleep(0.05)
    pid = int(next(t for t in got if t.startswith("child ")).split()[1])
    job.cancel()
    job.wait(30)
    assert jobs.CANCELLED in got and job.cancelled and jobs.running() is None
    time.sleep(0.3)
    import os

    try:
        os.kill(pid, 0)
        alive = True
        status = Path(f"/proc/{pid}/status")
        if status.exists() and "State:\tZ" in status.read_text():
            alive = False  # ended, only waiting to be collected
    except OSError:
        alive = False
    assert not alive  # the program's own child went with it


def test_program_command_checks_the_videos(tmp_path):
    cmd, cwd, err = jobs.program_command([str(tmp_path / "missing.mkv"), "--lang", "es"])
    assert cmd is None and err[0] == "Video not found: {0}"
    a, b = tmp_path / "a.mkv", tmp_path / "b.mkv"
    a.write_bytes(b""), b.write_bytes(b"")
    cmd, cwd, err = jobs.program_command([str(a), str(b), "--analysis-only"])
    assert err is None and cwd == str(tmp_path) and cmd[1:3] == ["-u", str(jobs.PACKAGE_DIR)] and cmd[-1] == "--analysis-only"


TEMP_SCRIPT = r"""
import json, os, sys, tempfile, time
from pathlib import Path
base, work = Path(sys.argv[1]), Path(sys.argv[2])
tmp = Path(tempfile.mkdtemp(prefix=".shotsync_tmp_", dir=base))
(tmp / "source_audio.mka").write_bytes(b"x" * 1000)
work.mkdir(exist_ok=True)
(work / f"film.signatures.npz.part{os.getpid()}.npz").write_bytes(b"half")
(work / "film.signatures.npz").write_bytes(b"whole")
print("@@EVENT " + json.dumps({"kind": "temp_dir", "path": str(tmp), "work": str(work), "pid": os.getpid()}), flush=True)
print("ready", flush=True)
time.sleep(60)
"""


def test_cancel_deletes_the_temporary_files(tmp_path):
    """Cancelled (the program ended at once, without cleaning): the window deletes its temporary folder and the
    files it left half written in the work folder; what was whole stays."""
    work = tmp_path / "film.shotsync"
    got = []
    job = jobs.Job([sys.executable, "-c", TEMP_SCRIPT, str(tmp_path), str(work)], on_line=lambda t, r: got.append(t))
    assert job.start()
    for _ in range(200):
        if "ready" in got:
            break
        time.sleep(0.05)
    assert job.temp and Path(job.temp["path"]).is_dir()
    assert not any(e.get("kind") == "temp_dir" for e in job.events)  # (not for the window)
    job.cancel()
    job.wait(30)
    assert not list(tmp_path.glob(".shotsync_tmp_*"))
    assert [f.name for f in work.iterdir()] == ["film.signatures.npz"]


def test_files_are_written_whole(tmp_path, monkeypatch):
    """A cut while a kept file is written never leaves half of it under its real name."""
    import numpy as np

    from shotsync import utils

    target = tmp_path / "x.signatures.npz"
    real = np.savez

    def broken(path, **arrays):
        Path(path).write_bytes(b"PK\x03\x04half")
        raise OSError("cut")

    monkeypatch.setattr(np, "savez", broken)
    try:
        utils.save_npz(target, a=np.arange(3))
    except OSError:
        pass
    assert not target.exists() and not list(tmp_path.iterdir())
    monkeypatch.setattr(np, "savez", real)
    utils.save_npz(target, a=np.arange(3))
    with np.load(target) as d:
        assert list(d["a"]) == [0, 1, 2]
    assert [f.name for f in tmp_path.iterdir()] == ["x.signatures.npz"]
    utils.write_text_whole(tmp_path / "a.json", "{}")
    assert (tmp_path / "a.json").read_text() == "{}"


def test_leftovers_of_runs_that_ended_without_cleaning(tmp_path):
    """The temporary folders and half-written files of a program that is no longer running are deleted; those
    of a running one stay."""
    import subprocess

    from shotsync import utils

    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    dead, alive = p.pid, __import__("os").getpid()
    for name, pid in (("dead", dead), ("alive", alive)):
        d = tmp_path / f".shotsync_tmp_{name}"
        d.mkdir()
        (d / utils.OWNER).write_text(str(pid))
        (tmp_path / f"film.wave.npz.part{pid}.npz").write_bytes(b"x")
    utils.clean_temp_dirs(tmp_path)
    utils.clean_parts(tmp_path)
    left = sorted(f.name for f in tmp_path.iterdir())
    assert left == [f".shotsync_tmp_alive", f"film.wave.npz.part{alive}.npz"]


def test_a_damaged_cache_is_read_again(tmp_path, monkeypatch):
    """A kept file that cannot be read (damaged, incomplete) is made again instead of failing."""
    import os
    import shutil
    import subprocess

    import numpy as np
    import pytest

    from shotsync import state
    from shotsync.video import reader

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    video = tmp_path / "film.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=1",
                    "-c:v", "libx264", str(video)], check=True)  # fmt: skip
    os.utime(video, (1_000_000_000, 1_000_000_000))
    monkeypatch.setattr(state.run, "reference", video)
    cache = reader.cache_write(video, ".signatures.npz")
    cache.write_bytes(b"PK\x03\x04damaged")
    v = reader.read_video(video)
    assert len(v) == 25
    with np.load(cache) as d:  # (made again, whole)
        assert len(d["frames"]) == 25


def test_a_real_analysis_cancelled_leaves_nothing(tmp_path):
    """The program itself, cancelled in the middle of the reading: nothing temporary stays next to the videos,
    in the work folder or in the system temporary folder."""
    import shutil
    import subprocess
    import tempfile

    import pytest

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg is not installed")
    for name, rate in (("source", 25), ("reference", 24)):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate={rate}:duration=240",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=240:sample_rate=48000", "-c:v", "libx264",
                        "-preset", "ultrafast", "-c:a", "flac", "-shortest", str(tmp_path / f"{name}.mkv")], check=True)  # fmt: skip
    before = set(Path(tempfile.gettempdir()).iterdir())
    cmd, cwd, err = jobs.program_command([tmp_path / "source.mkv", tmp_path / "reference.mkv", "--analysis-only"])
    assert err is None
    got = []
    job = jobs.Job(cmd, cwd, on_event=got.append)
    assert job.start()
    for _ in range(600):
        if job.temp and any(e.get("kind") == "progress" for e in got):
            break
        time.sleep(0.05)
    assert job.temp, "the program said where its temporary folder is"
    time.sleep(0.5)
    assert job.is_running
    job.cancel()
    job.wait(60)
    assert job.cancelled
    assert not list(tmp_path.glob(".shotsync_tmp_*"))
    work = tmp_path / "reference.shotsync"
    assert not [f for f in (work.iterdir() if work.exists() else []) if ".part" in f.name]
    new = {p for p in set(Path(tempfile.gettempdir()).iterdir()) - before if p.name.startswith((".shotsync_tmp_", "tmp"))}
    assert not new
