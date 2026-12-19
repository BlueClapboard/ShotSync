"""The pieces of reference audio of A1 and their offsets (the editor: a reference audio clip moved, or what plays in
it slipped). The ranges without source audio where the reference audio plays are cut into pieces at the cuts made
in the editor (ref_cuts, s); each piece plays the reference audio shifted by its offset D (s, 0: at its own time):
at timeline time t, the reference audio of time t - D. The offsets are kept as ranges (gap_offsets: {a, b, D}); a
piece takes the offset of the one that overlaps it most (so it follows the piece when its edges move, and a piece
cut in two keeps it in both). One calculation for the editor, the preview, the export and the projects."""

from __future__ import annotations

EPS = 1e-6


def offset_of(a: float, b: float, offsets) -> float:
    """The offset of the piece [a, b): that of the range of offsets that overlaps it most (0 if none)."""
    best, D = 0.0, 0.0
    for e in offsets or []:
        ov = min(b, float(e["b"])) - max(a, float(e["a"]))
        if ov > best + EPS:
            best, D = ov, float(e["D"])
    return D


def split(ranges, cuts, offsets) -> list:
    """The pieces [(a, b, D)] of the ranges [(a, b)] cut at the cuts inside them, each with its offset."""
    out = []
    cuts = sorted(float(c) for c in cuts or [])
    for a, b in ranges:
        p = a
        for c in cuts:
            if p + EPS < c < b - EPS:
                out.append((p, c, offset_of(p, c, offsets)))
                p = c
        out.append((p, b, offset_of(p, b, offsets)))
    return out
