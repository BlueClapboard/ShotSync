"""Snapshot images of each difference between the two versions."""

from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np

from ..i18n import _t
from ..log import log
from ..utils import progress_bar
from ..video.reader import Video


def snapshots(folder: Path, diffs: list, source: Video, reference: Video) -> None:
    """For each difference: top row the source, bottom row the reference."""
    folder.mkdir(parents=True, exist_ok=True)

    def frame(video: Video, idx: int):
        if not 0 <= idx < len(video):
            return np.zeros((180, 320, 3), np.uint8)
        out = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(video.path),
                "-vf",
                f"select=eq(n\\,{idx}),scale='trunc(iw*sar/2)*2':ih,scale=-2:180",
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "png",
                "-",
            ],
            capture_output=True,
        )
        img = cv2.imdecode(np.frombuffer(out.stdout, np.uint8), cv2.IMREAD_COLOR)
        return img if img is not None else np.zeros((180, 320, 3), np.uint8)

    def row(video, idxs, label: str):
        imgs = [frame(video, i) for i in idxs]
        height = 180
        imgs = [cv2.resize(i, (int(i.shape[1] * height / i.shape[0]), height)) for i in imgs]
        for img, i in zip(imgs, idxs):
            cv2.putText(img, f"{label} {i}", (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2)
        return np.hstack(imgs)

    for k, d in enumerate(diffs, 1):
        progress_bar(_t("generating snapshots"), k - 1, len(diffs))
        # last common frame before, first and last frame of the difference, first common frame after
        ia = [d["a0"] - 1, d["a0"], d["a1"], d["a1"] + 1] if d["frames_src"] > 0 else [d["a0"] - 1, d["a0"]]
        in_ = [d["n0"] - 1, d["n0"], d["n1"], d["n1"] + 1] if d["frames_dst"] > 0 else [d["n0"] - 1, d["n0"]]
        fa, fn = row(source, ia, _t("SRC")), row(reference, in_, _t("TGT"))
        width = max(fa.shape[1], fn.shape[1])
        fa = cv2.copyMakeBorder(fa, 0, 4, 0, width - fa.shape[1], cv2.BORDER_CONSTANT)
        fn = cv2.copyMakeBorder(fn, 0, 0, 0, width - fn.shape[1], cv2.BORDER_CONSTANT)
        cv2.imwrite(str(folder / f"difference_{k:03d}.jpg"), np.vstack([fa, fn]))
    progress_bar(_t("generating snapshots"), 1, 1)
    log.info("")
