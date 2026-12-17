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
