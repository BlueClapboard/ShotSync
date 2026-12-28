"""The synced audio in DTS (output/audio_export): ffmpeg's encoder takes only some channel layouts (its surrounds
are the side ones) and sample rates; the audio is fitted to them: 5.1 stays 5.1, 7.1 is mixed down to 5.1 and
96 kHz is written at 48 kHz."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shotsync.output import audio_export  # noqa: E402
from shotsync.output.audio_export import dts_layout, encode_audio  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is not installed")


def test_the_channel_layouts_ffmpeg_takes_for_dts():
    assert dts_layout(1, "mono") == "mono" and dts_layout(2, "stereo") == "stereo"
    assert dts_layout(6, "5.1") == "5.1(side)" and dts_layout(6, "5.1(side)") == "5.1(side)"
    assert dts_layout(8, "7.1") == "5.1(side)" and dts_layout(3, "2.1") == "5.1(side)"
    assert dts_layout(5, "5.0") == "5.0(side)" and dts_layout(3, "3.0") == "5.0(side)"
    assert dts_layout(4, "quad") == "quad(side)" and dts_layout(4, "4.0") == "5.0(side)"
    assert dts_layout(6, "") == "5.1(side)" and dts_layout(4, "") == "quad(side)"


def wav(path: Path, layout: str, rate: int = 48000) -> Path:
    n = {"stereo": 2, "5.1": 6, "7.1": 8}[layout]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration=2",
                    "-af", f"aformat=channel_layouts=mono,pan={layout}|" + "|".join(f"c{i}=c0" for i in range(n)),
                    "-c:a", "pcm_s24le", str(path)], check=True)  # fmt: skip
    return path


def stream(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                          "stream=codec_name,channels,channel_layout,sample_rate", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return json.loads(out)["streams"][0]


@needs_ffmpeg
@pytest.mark.parametrize(
    "layout, rate, channels, out_rate",
    [("5.1", 48000, 6, 48000), ("stereo", 48000, 2, 48000), ("7.1", 48000, 6, 48000), ("stereo", 96000, 2, 48000)],
)
def test_the_audio_is_written_in_dts(tmp_path, layout, rate, channels, out_rate):
    audio_export.check_encoders("dts")  # (the program's own ffmpeg has the encoder)
    src = wav(tmp_path / "master.wav", layout, rate)
    out = encode_audio(src, "dts", None, 24, argparse.Namespace(audio_language="spa"), tmp_path / "out.dts")
    s = stream(out)
    assert s["codec_name"] == "dts" and int(s["channels"]) == channels and int(s["sample_rate"]) == out_rate


@needs_ffmpeg
def test_each_channel_of_a_5_1_stays_where_it_was(tmp_path):
    """5.1 with back surrounds: in DTS they are the side ones, each channel with its own sound."""
    import numpy as np

    tones = [300, 400, 500, 60, 700, 800]  # FL FR FC LFE BL BR
    inputs = sum((["-f", "lavfi", "-i", f"sine=frequency={f}:sample_rate=48000:duration=2"] for f in tones), [])
    src = tmp_path / "master.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex",
                    "".join(f"[{i}:a]" for i in range(6)) + "join=inputs=6:channel_layout=5.1",
                    "-c:a", "pcm_s24le", str(src)], check=True)  # fmt: skip
    out = encode_audio(src, "dts", None, 24, argparse.Namespace(audio_language="spa"), tmp_path / "out.dts")

    def peaks(path):  # the tone of each channel, in the order of the file
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "f32le", "-acodec", "pcm_f32le", "-"],
                             capture_output=True, check=True).stdout  # fmt: skip
        x = np.frombuffer(raw, np.float32).reshape(-1, 6)[4800:-4800]
        return [round(np.argmax(np.abs(np.fft.rfft(x[:, c]))) * 48000 / len(x)) for c in range(6)]

    before, after = peaks(src), peaks(out)
    assert sorted(before) == sorted(tones) and after == before
    assert stream(out)["channel_layout"] == "5.1(side)"
