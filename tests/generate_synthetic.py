"""Generates a pair of synthetic videos (source/reference) whose expected result is known in advance.

Reference (23.976 fps, 320x180, original version): shots P1..P12.
Source (25 fps PAL speed-up, 256x144, different colour, noise, dubbed with another voice and another EQ):
  P1 P2 P3 | X (replaces D: same length, similar but different picture, different audio)
  P5 P6 P7 | P8 trimmed by 6 frames at the end | P9 | Y (extra shot only in the source) | P10
  | R (replaces P11: different picture, SAME audio) | P12
The reference also has D (with a musical motif that plays twice elsewhere in the source).

Expected (reference times):
  visual segments: P1-P3, P5-P7 (not P8: different length), P9, P10 (different offset: Y), P12
  audio: D -> reference audio (neither picture nor audio match; the repeated motif must not match)
         P8 -> source audio in the common part (the last 6 reference frames do not exist in the source)
         P11/R -> source audio validated by the audio only (different picture, same audio)
         a 3 s silence inside R -> source audio by continuity (same offset on both sides)

Usage: python generate_synthetic.py [OUTPUT_FOLDER] [SOURCE_CHANNELS]
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np

FPS_REFERENCE = 24000 / 1001
FPS_SOURCE = 25.0
SR = 48000

# (name, frames, video source)
REFERENCE_SHOTS = [
    ("P1", 120, "img:1:1.0"),
    ("P2", 96, "img:2:-1.0"),
    ("P3", 144, "img:3:0.8"),
    ("D", 200, "img:4:1.0"),
    ("P5", 130, "img:5:-0.7"),
    ("P6", 110, "img:6:1.2"),
    ("P7", 150, "img:7:-1.0"),
    ("P8", 90, "img:8:1.0"),
    ("P9", 160, "img:9:-1.0"),
    ("P10", 120, "img:10:0.9"),
    ("P11", 240, "img:11:1.0"),
    ("P12", 100, "img:12:-1.1"),
]
SHOT_SOURCE = {n: f for n, _, f in REFERENCE_SHOTS}
# source: (name, frames, video source). X: similar to D (same pattern, other moment). R: other picture.
SOURCE_SHOTS = [
    ("P1", 120, None),
    ("P2", 96, None),
    ("P3", 144, None),
    ("X", 200, "img:4:-1.0"),
    ("P5", 130, None),
    ("P6", 110, None),
    ("P7", 150, None),
    ("P8", 84, None),
    ("P9", 160, None),
    ("Y", 70, "img:13:1.0"),
    ("P10", 120, None),
    ("R", 240, "img:14:1.0"),
    ("P12", 100, None),
]


def image(seed: int, path: Path) -> None:
    """A smooth 'cinematic' image, different for each seed (large colour blobs)."""
    import cv2

    r = np.random.default_rng(seed)
    img = np.zeros((360, 640, 3), np.float32)
    for c in range(3):
        z = r.normal(0, 1, (12, 20)).astype(np.float32)
        img[:, :, c] = cv2.resize(z, (640, 360), interpolation=cv2.INTER_CUBIC)
    img += 0.6 * cv2.GaussianBlur(r.normal(0, 1, (360, 640, 3)).astype(np.float32), (0, 0), 6)
    img = (img - img.min()) / (img.max() - img.min()) * 255
    cv2.imwrite(str(path), img.astype(np.uint8))


def clip(source: str, frames: int, out: Path, transform: bool) -> None:
    """source: 'img:seed:dx' -> slow pan over the image of that seed."""
    _, seed, dx = source.split(":")
    png = out.with_suffix(".png")
    image(int(seed), png)
    dx = float(dx)
    x = f"if(gte({dx},0),n*{dx},320+n*{dx})"
    vf = f"crop=320:180:'{x}':'90+40*sin(n/40)'"
    if transform:  # different resolution, colour, contrast, noise and compression
        vf += ",scale=256:144,eq=contrast=1.25:brightness=0.06:saturation=0.6,noise=alls=8:allf=t"
    vf += ",format=yuv420p"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-framerate", f"{FPS_REFERENCE:.6f}", "-i", str(png),
         "-frames:v", str(frames), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "30" if transform else "20", str(out)],
        check=True,
    )  # fmt: skip


def concat(clips: list, out: Path, fps: float) -> None:
    """Joins the clips; the frames are reinterpreted at fps (PAL: the same frames, faster)."""
    listing = out.with_suffix(".txt")
    listing.write_text("".join(f"file '{c.resolve()}'\n" for c in clips))
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-vf", f"setpts=N/({fps:.6f}*TB)", "-r", f"{fps:.6f}", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "22", str(out)],
        check=True,
    )  # fmt: skip


def music_and_effects(seconds: float, seed: int) -> np.ndarray:
    """Music and effects: irregular (non-periodic) onsets of filtered noise."""
    r = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = np.zeros(n)
    t = 0
    while t < n:
        dur = int(r.uniform(0.05, 0.4) * SR)
        f = r.uniform(200, 3000)
        k = np.arange(min(dur, n - t))
        env = np.exp(-k / (dur / 4))
        x[t : t + len(k)] += env * np.sin(2 * np.pi * f * k / SR + r.uniform(0, 6)) * r.uniform(0.2, 0.6)
        x[t : t + len(k)] += env * r.normal(0, 0.15, len(k))
        t += int(r.uniform(0.08, 0.5) * SR)
    return x


def voice(seconds: float, seed: int) -> np.ndarray:
    """'Dialogue': tones with changing formants, different in each language."""
    r = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = np.zeros(n)
    t = 0
    while t < n:
        dur = int(r.uniform(0.1, 0.35) * SR)
        k = np.arange(min(dur, n - t))
        f0 = r.uniform(110, 220)
        s = sum(np.sin(2 * np.pi * f0 * h * k / SR) / h for h in range(1, 6))
        x[t : t + len(k)] += s * np.hanning(len(k)) * 0.25
        t += dur + int(r.uniform(0.02, 0.3) * SR)
    return x


def write_flac(x: np.ndarray, path: Path, channels: int = 1) -> None:
    """Writes x as FLAC: mono, mono duplicated in 2 channels, or a 5.1 with the mix mostly in the centre."""
    y = np.clip(x, -1, 1).astype(np.float32)
    if channels == 2:
        y = np.stack([y, y], 1)
    elif channels == 6:
        z = np.zeros((len(y), 6), np.float32)
        z[:, 2] = y
        z[:, 0] = z[:, 1] = 0.5 * y
        y = z
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", str(channels), "-i", "-",
         "-c:a", "flac", str(path)],
        input=y.tobytes(),
        check=True,
    )  # fmt: skip


def generate(out: Path, source_channels: int = 6) -> Path:
    """Creates source.mkv, reference.mkv and expected.json in out. Returns out."""
    from scipy.signal import butter, lfilter

    out.mkdir(parents=True, exist_ok=True)
    # --- audio: music and effects per shot (shared by both versions), different voices
    me = {
        n: music_and_effects(n_frames / FPS_REFERENCE, 100 + i)
        for i, (n, n_frames, _) in enumerate(REFERENCE_SHOTS)
    }
    me["X"] = music_and_effects(200 / FPS_REFERENCE, 900)
    me["Y"] = music_and_effects(70 / FPS_REFERENCE, 901)
    me["R"] = me["P11"].copy()  # R: other picture, same audio
    motif = music_and_effects(5.0, 555)  # repeated musical motif
    d_start = int(1.5 * SR)
    me["D"][d_start : d_start + len(motif)] = motif  # in the reference, in D
    for name in ("P2", "P9"):  # in the source (and the reference) twice
        m = min(len(motif), len(me[name]))
        me[name][:m] = motif[:m]
    sil0, sil1 = int(4.0 * SR), int(7.0 * SR)  # 3 s silence inside P11 / R
    me["P11"][sil0:sil1] *= 0.0005
    me["R"][sil0:sil1] *= 0.0005

    reference_audio = np.concatenate([me[n] for n, _, _ in REFERENCE_SHOTS])
    starts, t = {}, 0
    for n, n_frames, _ in REFERENCE_SHOTS:
        starts[n] = t / FPS_REFERENCE
        t += n_frames
    source_me = np.concatenate([me[n][: int(n_frames / FPS_REFERENCE * SR)] for n, n_frames, _ in SOURCE_SHOTS])
    reference_audio = reference_audio + 0.8 * voice(len(reference_audio) / SR, 1)
    source_audio = source_me + 0.8 * voice(len(source_me) / SR, 2)
    i11 = int(starts["P11"] * SR)
    reference_audio[i11 + sil0 : i11 + sil1] *= 0.0005
    r_start = int(sum(n_frames for _, n_frames, _ in SOURCE_SHOTS[:11]) / FPS_REFERENCE * SR)
    source_audio[sil0 + r_start :][: sil1 - sil0] *= 0.0005
    # the dub: different level and different EQ
    b, a = butter(2, 5000 / (SR / 2))
    source_audio = 0.5 * lfilter(b, a, source_audio)
    reference_audio *= 0.9 / np.abs(reference_audio).max()
    source_audio *= 0.45 / np.abs(source_audio).max()

    tmp = out / "tmp"
    tmp.mkdir(exist_ok=True)
    reference_clips = []
    for n, n_frames, f in REFERENCE_SHOTS:
        c = tmp / f"reference_{n}.mp4"
        clip(f, n_frames, c, False)
        reference_clips.append(c)
    source_clips = []
    for n, n_frames, f in SOURCE_SHOTS:
        c = tmp / f"source_{n}.mp4"
        clip(f or SHOT_SOURCE[n], n_frames, c, True)
        source_clips.append(c)
    concat(reference_clips, tmp / "reference_video.mp4", FPS_REFERENCE)
    concat(source_clips, tmp / "source_video.mp4", FPS_SOURCE)
    write_flac(reference_audio, tmp / "reference_audio.flac", 2)
    # source audio sped up like the video (PAL): the same samples at 48000*25/23.976
    write_flac(source_audio, tmp / "source_audio_slow.flac", source_channels)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(tmp / "source_audio_slow.flac"),
         "-af", f"asetrate={SR * FPS_SOURCE / FPS_REFERENCE:.4f},aresample={SR}", "-c:a", "flac",
         str(tmp / "source_audio.flac")],
        check=True,
    )  # fmt: skip
    for video, audio, result, language in (
        (tmp / "reference_video.mp4", tmp / "reference_audio.flac", out / "reference.mkv", "eng"),
        (tmp / "source_video.mp4", tmp / "source_audio.flac", out / "source.mkv", "spa"),
    ):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(video), "-i", str(audio), "-map", "0:v", "-map", "1:a",
             "-c", "copy", "-metadata:s:a:0", f"language={language}", str(result)],
            check=True,
        )  # fmt: skip

    # --- the expected result, in reference seconds
    shots, t = {}, 0
    for n, n_frames, _ in REFERENCE_SHOTS:
        shots[n] = (t / FPS_REFERENCE, (t + n_frames) / FPS_REFERENCE)
        t += n_frames
    expected = dict(
        shots=shots,
        visual_segments=[["P1", "P3"], ["P5", "P7"], ["P9", "P9"], ["P10", "P10"], ["P12", "P12"]],
        reference_audio=["D"],
        audio_only=["P11"],
        partial="P8",
        silence_p11=[shots["P11"][0] + 4.0, shots["P11"][0] + 7.0],
    )
    (out / "expected.json").write_text(json.dumps(expected, indent=1))
    return out


if __name__ == "__main__":
    folder = generate(
        Path(sys.argv[1] if len(sys.argv) > 1 else "synthetic"), int(sys.argv[2]) if len(sys.argv) > 2 else 6
    )
    print("done:", folder)
