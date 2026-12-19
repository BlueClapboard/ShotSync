"""The shapes of the fades and crossfades (as Premiere and Audition offer them): one definition for the export
(numpy), the preview and the editor (ffmpeg's afade / acrossfade curves, and ffmpeg expressions), and the
drawing on the timeline.

gain(kind, t): the level of a sound coming in, t from 0 (the start of the fade) to 1 (its end); one going out
follows gain(kind, 1 - t).
"""

from __future__ import annotations

import math

import numpy as np

DEFAULT = "power"
KINDS = ("power", "gain", "exp", "log")  # (the order of the menu)
FFMPEG = {"power": "qsin", "gain": "tri", "exp": "exp", "log": "log"}  # ffmpeg's names of the same curves
NAMES = {"power": "Constant power", "gain": "Constant gain", "exp": "Exponential", "log": "Logarithmic"}


def kind_of(value) -> str:
    return value if value in FFMPEG else DEFAULT


def gain(kind, t):
    """The level at t (0-1) of a sound coming in, as ffmpeg's afade computes it (numbers or numpy arrays)."""
    kind = kind_of(kind)
    t = np.clip(np.asarray(t, dtype=np.float64), 0.0, 1.0)
    if kind == "gain":
        return t
    if kind == "exp":
        return np.exp(-11.512925464970227 * (1 - t))
    if kind == "log":
        with np.errstate(divide="ignore"):
            return np.clip(1 + 0.2 * np.log10(np.maximum(t, 1e-300)), 0.0, 1.0)
    return np.sin(t * math.pi / 2)


def expression(kind, x: str) -> str:
    """The same curve as an ffmpeg expression of x (0-1)."""
    kind = kind_of(kind)
    if kind == "gain":
        return f"max(0,min(1,{x}))"
    if kind == "exp":
        return f"exp(-11.512925464970227*(1-max(0,min(1,{x}))))"
    if kind == "log":
        return f"max(0,min(1,1+0.2*log(max({x},1e-30))/log(10)))"
    return f"sin(max(0,min(1,{x}))*PI/2)"
