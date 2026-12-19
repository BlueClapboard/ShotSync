"""Picture subtitles (PGS .sup and VobSub .idx/.sub): made-up subtitles with known times are retimed and read
back with ffmpeg/ffprobe (decoded), so the files written are valid and every subtitle is where it should be.
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from types import SimpleNamespace

import pytest

from shotsync import state
from shotsync.output import bitmap_subs as bs
from shotsync.output.subtitles import retime

pytestmark = pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs ffmpeg/ffprobe")


# --- made-up subtitles -------------------------------------------------------------------------------------


def pgs_set(t, number, state_, objects, palette=True, picture=True, oid=0):
    """One display set: shows object oid (objects=1) or clears the screen (objects=0)."""
    pcs = struct.pack(">HHBHBBBB", 1920, 1080, 0x10, number, state_, 0, 0, objects)
    if objects:
        pcs += struct.pack(">HBBHH", oid, 0, 0, 800, 900)
    out = bs._segment(t, bs.PCS, pcs) + bs._segment(t, bs.WDS, struct.pack(">BBHHHH", 1, 0, 800, 900, 16, 2))
    if palette:
        out += bs._segment(t, bs.PDS, bytes([0, 0, 1, 235, 128, 128, 255]))
    if picture:
        rle = b"\x00\x90\x01\x00\x00" * 2  # two lines of 16 pixels of colour 1
        ods = (
            struct.pack(">HBB", oid, 0, 0xC0)
            + (len(rle) + 4).to_bytes(3, "big")
            + struct.pack(">HH", 16, 2)
            + rle
        )
        out += bs._segment(t, bs.ODS, ods)
    return out + bs._segment(t, bs.END, b"")


def make_sup(times):
    """[(start, end)] -> .sup, each subtitle an epoch start and a clearing set."""
    out, n = b"", 0
    for a, b in times:
        out += pgs_set(a, n, 0x80, 1) + pgs_set(b, n + 1, 0x00, 0, palette=False, picture=False)
        n += 2
    return out


def make_spu(seconds):
    """A VobSub picture of 16x2 pixels shown for `seconds`."""
    rle = b"\x04\x10" + b"\x04\x10"  # top field line, bottom field line
    x1, x2, y1, y2 = 100, 115, 400, 401
    coords = bytes(
        [x1 >> 4, ((x1 & 15) << 4) | (x2 >> 8), x2 & 255, y1 >> 4, ((y1 & 15) << 4) | (y2 >> 8), y2 & 255]
    )
    first = bytes([0x01, 0x03, 0x32, 0x10, 0x04, 0xFF, 0xF0, 0x05]) + coords + bytes([0x06, 0, 4, 0, 6, 0xFF])
    d1 = 4 + len(rle)
    d2 = d1 + 4 + len(first)
    body = (
        rle
        + struct.pack(">HH", 0, d2)
        + first
        + struct.pack(">HH", round(seconds * bs.CLOCK / 1024), d2)
        + b"\x02\xff"
    )
    return struct.pack(">HH", 4 + len(body), d1) + body


HEADER = "size: 720x576\npalette: 000000, f0f0f0, cccccc, 999999, 3333fa, 1111bb, fa3333, bb1111, 33fa33, 11bb11, fafa33, bbbb11, fa33fa, bb11bb, 33fafa, 11bbbb\n"


def frames(path, streams="s"):
    """The subtitles as ffprobe decodes them: [(start, end, pictures)]."""
    cmd = ["ffprobe", "-v", "error", "-select_streams", streams, "-show_frames", "-of", "json", str(path)]
    out = []
    for f in json.loads(subprocess.run(cmd, capture_output=True, check=True).stdout).get("frames", []):
        t = float(f.get("pts_time") or f.get("best_effort_timestamp_time") or 0)
        start = t + int(f.get("start_display_time", 0)) / 1000
        end = t + int(f.get("end_display_time", 0)) / 1000
        out.append((round(start, 2), round(end, 2), int(f.get("num_rects", 0) or 0)))
    return out


def shown(fr):
    """Only the frames that show a picture, as (start, end)."""
    return [(a, b) for a, b, n in fr if n]


@pytest.fixture()
def plan():
    """A plan like the audio one: source 0-10 s -> reference +2 s; source 20-30 s -> reference -5 s (10 s missing)."""
    old = (state.run.audio_plan, state.run.speed)
    state.run.audio_plan = [
        SimpleNamespace(start=2.0, end=12.0, A=2.0),
        SimpleNamespace(start=15.0, end=25.0, A=-5.0),
    ]
    state.run.speed = 1.0
    yield
    state.run.audio_plan, state.run.speed = old


# --- PGS ---------------------------------------------------------------------------------------------------


def test_pgs_written_again_unchanged_is_read_the_same(tmp_path):
    sup = make_sup([(1.0, 3.5), (5.0, 6.0), (6.0, 8.0)])
    events = bs.pgs_events(bs.read_sup(sup))
    assert [(round(a, 3), round(b, 3)) for a, b, _ in events] == [(1.0, 3.5), (5.0, 6.0), (6.0, 8.0)]
    (tmp_path / "a.sup").write_bytes(bs.write_sup(events))
    assert [a for a, _ in shown(frames(tmp_path / "a.sup"))] == [1.0, 5.0, 6.0]
    clears = [a for a, _, n in frames(tmp_path / "a.sup") if not n]
    assert clears == [3.5, 8.0]  # (5-6 s is replaced at 6 s by the next one: no clearing set in between)


def test_pgs_moved_trimmed_and_dropped(tmp_path, plan):
    sup = make_sup([(1.0, 3.0), (9.0, 11.0), (12.0, 14.0), (21.0, 23.0)])
    new, n, dropped = bs.retime_sup(sup, retime)
    assert (n, dropped) == (3, 1)  # 12-14 s is not in the reference
    (tmp_path / "b.sup").write_bytes(new)
    starts = [a for a, _ in shown(frames(tmp_path / "b.sup"))]
    assert starts == [3.0, 11.0, 16.0]  # +2 s, +2 s (trimmed at 12 s), -5 s
    ev = bs.pgs_events(bs.read_sup(new))
    assert [round(b, 2) for _, b, _ in ev] == [5.0, 12.0, 18.0]


def test_pgs_picture_defined_in_a_dropped_set_still_shown(tmp_path, plan):
    """The second subtitle uses the picture and palette of the first one (a 'normal' set without them): if the
    first is dropped, the second is written with everything it needs."""
    sup = pgs_set(13.0, 0, 0x80, 1) + pgs_set(14.0, 1, 0x00, 0, False, False)
    sup += pgs_set(21.0, 2, 0x00, 1, palette=False, picture=False) + pgs_set(23.0, 3, 0x00, 0, False, False)
    new, n, dropped = bs.retime_sup(sup, retime)
    assert (n, dropped) == (1, 1)
    (tmp_path / "c.sup").write_bytes(new)
    assert [a for a, _ in shown(frames(tmp_path / "c.sup"))] == [16.0]


# --- VobSub ------------------------------------------------------------------------------------------------


def test_vobsub_written_and_read_back(tmp_path):
    items = [(1.0, make_spu(2.5)), (5.0, make_spu(1.0)), (10.0, make_spu(2.0))]
    bs.write_vobsub(tmp_path / "a.idx", HEADER, [("spa", items)])
    assert (tmp_path / "a.sub").stat().st_size % bs.PACK == 0
    header, streams = bs.read_vobsub(tmp_path / "a.idx")
    assert "size: 720x576" in header and len(streams) == 1
    assert [round(t, 3) for t, _ in streams[0][1]] == [1.0, 5.0, 10.0]
    assert shown(frames(tmp_path / "a.idx")) == [(1.0, 3.5), (5.0, 6.0), (10.0, 12.0)]


def test_vobsub_retimed_with_speed_change(tmp_path, plan):
    """PAL source (25 fps) into a 23.976 reference: times and durations x1.0427; one dropped, one trimmed."""
    state.run.speed = 25 / (24000 / 1001)
    state.run.audio_plan = [
        SimpleNamespace(start=0.0, end=12.0, A=0.0),
        SimpleNamespace(start=20.0, end=40.0, A=0.0),
    ]
    items = [(1.0, make_spu(2.0)), (11.0, make_spu(1.0)), (14.0, make_spu(2.0)), (20.0, make_spu(2.0))]
    new, n, dropped = bs.retime_vobsub(HEADER, [("spa", items)], retime)
    assert (n, dropped) == (3, 1)  # 14 s x1.0427 falls between the two ranges
    bs.write_vobsub(tmp_path / "b.idx", HEADER, new)
    got = shown(frames(tmp_path / "b.idx"))
    k = state.run.speed
    tick = 0.02  # (a VobSub duration is counted in steps of 11.4 ms)
    assert got[0] == pytest.approx((1.0 * k, 3.0 * k), abs=tick)  # moved, and lasting 2 s x1.0427 (not 2 s)
    assert got[1][0] == pytest.approx(11.0 * k, abs=tick) and got[1][1] == pytest.approx(
        12.0, abs=tick
    )  # trimmed
    assert got[-1] == pytest.approx((20.0 * k, 22.0 * k), abs=tick)


def test_vobsub_embedded_in_a_video_is_read(tmp_path):
    items = [(1.0, make_spu(2.5)), (5.0, make_spu(1.0))]
    bs.write_vobsub(tmp_path / "a.idx", HEADER, [("spa", items)])
    mkv = tmp_path / "v.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=320x240:d=8", "-i", str(tmp_path / "a.idx"),
         "-map", "0", "-map", "1", "-c:v", "mpeg4", "-c:s", "copy", str(mkv)],
        check=True,
    )  # fmt: skip
    header, streams = bs.read_vobsub(mkv, "s:0")
    assert "size:" in header
    assert [round(t, 2) for t, _ in streams[0][1]] == [1.0, 5.0]
    assert [round(bs.spu_duration(p), 2) for _, p in streams[0][1]] == [2.5, 1.0]
