"""Encoding of the final audio (WAV, FLAC, AC-3, E-AC-3, DTS, AAC, Opus, MP3)."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

from .. import state
from ..audio.extraction import DITHER_16, audio_info, output_codec_args
from ..errors import ShotSyncError
from ..i18n import _t
from ..log import log
from ..utils import duration, ffmpeg_with_progress, list_tracks

CODECS = {
    # name: extension, ffmpeg encoder, default bitrate by channel count, maximum (kb/s)
    "wav": dict(ext=".wav", enc=None, desc=_t("uncompressed PCM")),
    "flac": dict(ext=".flac", enc="flac", desc=_t("lossless FLAC")),
    "ac3": dict(ext=".ac3", enc="ac3", br={1: 96, 2: 192, 6: 448}, max=640, desc="Dolby Digital"),
    "eac3": dict(ext=".eac3", enc="eac3", br={1: 96, 2: 224, 6: 640}, max=6144, desc="Dolby Digital Plus"),
    # DTS: ffmpeg's own encoder (experimental, the core only: no DTS-HD or DTS:X), up to 5.1 and 48 kHz
    "dts": dict(ext=".dts", enc="dca", br={1: 384, 2: 768, 6: 1509}, max=1509, desc="DTS"),
    "aac": dict(ext=".m4a", enc="aac", br={1: 96, 2: 192, 6: 384}, max=1536, desc="AAC"),
    "opus": dict(ext=".opus", enc="libopus", br={1: 64, 2: 128, 6: 256}, max=1536, desc="Opus"),
    "mp3": dict(ext=".mp3", enc="libmp3lame", br={1: 128, 2: 192}, max=320, maxch=2, desc="MP3"),
}


def check_encoders(*codecs) -> None:
    """Checks before starting that the installed ffmpeg has the requested encoders."""
    items_list = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True
    ).stdout
    for c in codecs:
        enc = CODECS[c]["enc"]
        if enc and not re.search(rf"^\s*A\S*\s+{re.escape(enc)}\s", items_list, re.M):
            raise ShotSyncError(
                _t(
                    "Your ffmpeg does not have the '{0}' encoder needed for {1}. Install a full ffmpeg build (e.g. from gyan.dev) or choose another codec."
                ).format(enc, c)
            )


DTS_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)  # (the ones ffmpeg's DTS encoder takes)


def dts_layout(channels: int, layout: str) -> str:
    """The channel layout ffmpeg's DTS encoder takes for audio with those channels: mono, stereo, quad(side),
    5.0(side) or 5.1(side) (its surrounds are the side ones: 5.1 with back surrounds goes to them; 7.1 is mixed
    down to 5.1)."""
    layout = str(layout or "").lower()
    if channels <= 1:
        return "mono"
    if channels == 2:
        return "stereo"
    if ".1" in layout or (not layout and channels == 6):  # (with LFE: 2.1, 3.1, 4.1, 5.1, 6.1, 7.1...)
        return "5.1(side)"
    if layout.startswith("quad") or (not layout and channels == 4):
        return "quad(side)"
    return "5.0(side)"


def _kbps(text: str) -> int:
    """Bitrate in kb/s from a text such as '448k'."""
    t = str(text).strip().lower().rstrip("bps").rstrip("/s")
    return int(float(t[:-1]) * 1000) if t.endswith("m") else int(float(t.rstrip("k")))


def encode_audio(
    wav: Path, codec: str, bitrate, bits: int, args: argparse.Namespace, reference: Path, flac_level: int = 5
) -> Path:
    """Encodes the WAV master (or converts its bit depth), keeping the channels of the source audio. bits:
    bit depth of the result if it is WAV or FLAC (the master may have more: it is reduced with dither)."""
    info = CODECS[codec]
    _, channels, _ = audio_info(wav, 0)
    filters, n_out = [], channels
    if info["enc"] is None or codec == "flac":
        if bits == 16 and state.run.bits > 16:
            filters.append(DITHER_16)
    if info.get("maxch") and n_out > info["maxch"]:
        filters.append("aresample=ochl=stereo")
        log.info(_t("  {0} supports at most {1} channels: downmixed to stereo").format(codec, info["maxch"]))
        n_out = info["maxch"]
    if info.get("sr"):
        filters.append(f"aresample={info['sr']}")
    if codec == "dts":  # (its channel layouts and sample rates)
        rate, _ch, layout = audio_info(wav, 0)
        target = dts_layout(n_out, layout)
        n_target = {"mono": 1, "stereo": 2, "quad(side)": 4, "5.0(side)": 5, "5.1(side)": 6}[target]
        if n_target < n_out:
            log.info(_t("  DTS supports at most 5.1: downmixed to {0}").format(target))
        resample = "out_sample_rate=48000:" if rate not in DTS_RATES else ""
        if resample:
            log.info(_t("  DTS supports at most 48 kHz: the audio is written at 48 kHz"))
        filters.append(f"aresample={resample}ochl={target}")
        n_out = n_target
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-map", "0:a:0"]
    if filters:
        cmd += ["-af", ",".join(filters)]
    if info["enc"] is None:
        cmd += output_codec_args(
            reference if reference.suffix.lower() in (".wav", ".flac") else reference.with_suffix(".wav"), bits
        )
    elif codec == "flac":
        cmd += ["-c:a", "flac", "-sample_fmt", "s16" if bits == 16 else "s32", "-compression_level", str(flac_level)]
    else:
        kb = (
            _kbps(bitrate)
            if bitrate
            else info["br"].get(n_out, info["br"][max(k for k in info["br"] if k <= max(n_out, 1))])
        )
        if kb > info["max"]:
            log.info(_t("  {0}: the maximum is {1} kb/s; using that").format(codec, info["max"]))
            kb = info["max"]
        cmd += ["-c:a", info["enc"], "-b:a", f"{kb}k"]
        if codec == "dts":
            cmd += ["-strict", "-2"]  # (ffmpeg's DTS encoder is marked experimental)
        if codec == "opus" and n_out > 2:
            cmd += ["-mapping_family", "1"]
    language = args.audio_language or list_tracks(args.source, "a")[args.source_track]["language"]
    cmd += ["-metadata:s:a:0", f"language={language}", str(reference)]
    label = _t("encoding to {0}").format(info["desc"]) + (
        f" ({cmd[cmd.index('-b:a') + 1]})" if "-b:a" in cmd else ""
    )
    ffmpeg_with_progress(cmd, label, duration(wav))
    return reference
