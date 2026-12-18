"""The editor's open decoders (shotsync.video.stills) give the same frames as 'ffmpeg -ss t': at any time, going
on forward without seeking, going back, and the key frame alone for the playhead being dragged."""

import os
import shutil
import subprocess

import numpy as np
import pytest

from shotsync.video import stills

pytestmark = pytest.mark.skipif(not stills.available() or not shutil.which("ffmpeg"), reason="needs PyAV and ffmpeg")

FPS, GOP, SECONDS, W, H = 24, 48, 12, 320, 180


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("stills") / "v.mkv")
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={W}x{H}:rate={FPS}", "-t", str(SECONDS),
                    "-c:v", "libx264", "-g", str(GOP), "-pix_fmt", "yuv420p", "-y", path], check=True)  # fmt: skip
    return path


def ffmpeg_gray(path, t, extra=()):
    r = subprocess.run(["ffmpeg", "-v", "error", *extra, "-ss", f"{t:.4f}", "-i", path, "-frames:v", "1",
                        "-vf", "format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True)  # fmt: skip
    return np.frombuffer(r.stdout, np.uint8).reshape(H, W)


def gray(frame):
    return frame.to_ndarray(format="gray")


def close(a, b):  # (the same frame: tiny differences only from the conversion to grey)
    return np.abs(a.astype(int) - b.astype(int)).mean() < 1.0


@pytest.fixture()
def reader(video, monkeypatch):
    monkeypatch.setenv("SHOTSYNC_CPU_DECODE", "1")  # (the test's frames on the processor, on any machine)
    stills._READERS.clear()
    stills._BROKEN.clear()
    r = stills.reader(video)
    assert r is not None
    yield r
    r.close()


def test_exact_frames_match_ffmpeg(video, reader):
    for n in (0, 1, 5, 47, 48, 49, 100, 200, 287):  # frames, in order and then back
        t = (n - 0.5) / FPS if n else 0.0
        assert close(gray(reader.exact(t)), ffmpeg_gray(video, t)), n
    for n in (150, 20, 260, 3):
        t = (n - 0.5) / FPS
        assert close(gray(reader.exact(t)), ffmpeg_gray(video, t)), n


def test_forward_steps_do_not_seek(video, reader, monkeypatch):
    reader.exact((60 - 0.5) / FPS)
    seeks = []
    original = reader._seek
    monkeypatch.setattr(reader, "_seek", lambda t: (seeks.append(t), original(t)))
    for n in range(61, 70):
        t = (n - 0.5) / FPS
        assert close(gray(reader.exact(t)), ffmpeg_gray(video, t)), n
    assert not seeks


def test_quick_gives_the_key_frame_before(video, reader):
    for n in (10, 50, 130):
        t = (n - 0.5) / FPS
        key = (n // GOP) * GOP  # the key frame at or before frame n
        assert close(gray(reader.quick(t)), ffmpeg_gray(video, (key - 0.5) / FPS if key else 0.0)), n
    t = (90 - 0.5) / FPS  # an exact frame after a quick one (the decoder seeks again)
    assert close(gray(reader.exact(t)), ffmpeg_gray(video, t))


def test_no_pyav_no_reader(monkeypatch):
    monkeypatch.setattr(stills, "available", lambda: False)
    stills._READERS.clear()
    assert stills.reader(os.devnull) is None
