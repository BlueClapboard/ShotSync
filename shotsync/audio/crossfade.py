"""Where a crossfade lies around its cut: the same rule for the export, the player and the editor's timeline.

A crossfade is centred on its cut (as Premiere's "Center at Cut"); in the editor it can be moved (its middle
`shift` seconds after the cut, negative: before), but it always contains the cut. It never takes more than
half of each of the two pieces next to it (so the two crossfades of a short piece never overlap)."""

from __future__ import annotations


def split(length: float, shift: float, left: float, right: float) -> tuple:
    """(before, after): seconds of a crossfade of `length` s before and after its cut, with its middle `shift` s
    after the cut; left / right: the lengths of the pieces before and after the cut."""
    length = max(0.0, float(length or 0.0))
    if length <= 0:
        return 0.0, 0.0
    before = min(max(length / 2 - float(shift or 0.0), 0.0), length)
    after = length - before
    return min(before, max(left, 0.0) / 2), min(after, max(right, 0.0) / 2)
