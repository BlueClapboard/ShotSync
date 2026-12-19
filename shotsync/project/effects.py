"""The audio effects of the project (--project-effects): the level, the fades and the crossfades of each audio clip,
as the final audio has them (audio/mixing.build_audio leaves its plan in state.run.mix_plan). The equalization is
not carried: no project format has a common way of describing it.

Each clip of the project gets, in seconds:
  gain_db: its level (the source clips: the one set in the editor; the reference audio in the gaps: the whole one of
      the final audio, its overall level, the local correction and the one set in the editor);
  fade_in / fade_out (+ their curves, audio/fadecurve): the fades set in the editor and, where it meets a clip of
      another track (source audio against reference audio, or silence), the crossfade of the final audio: each clip
      fades over the whole crossfade, so the clip is extended (ext_in / ext_out) under the other one;
  x_in: (before, after, curve) the crossfade with the previous clip of the same track (two source clips, or two
      reference audio clips): a transition of the editor, `before` s before the cut and `after` s after it.
"""

from __future__ import annotations

KINDS = ("source", "reference", "silence")


def _kind(b: dict) -> str:
    return "silence" if b.get("blank") else ("source" if b.get("A") is not None else "reference")


class Effects:
    """The plan of the final audio, looked up by the clips of the project (in seconds; tol: how far a clip edge
    may be from the cut of the plan, e.g. half a frame where the project places clips on whole frames)."""

    def __init__(self, plan: dict, tol: float):
        self.blocks, self.cuts, self.tol = plan.get("blocks") or [], plan.get("cuts") or [], float(tol)

    def _block(self, t0: float, t1: float, kind: str):
        """The block of the plan of this kind where the clip [t0, t1) plays most."""
        best, bb = 0.0, None
        for b in self.blocks:
            if _kind(b) != kind:
                continue
            ov = min(t1, b["end"]) - max(t0, b["start"])
            if ov > best:
                best, bb = ov, b
        return bb

    def _cut(self, t: float):
        """The cut of the plan at time t (within tol), as (index, cut)."""
        best = None
        for i, c in enumerate(self.cuts):
            d = abs(c["t"] - t)
            if d <= self.tol and (best is None or d < best[0]):
                best = (d, i)
        return None if best is None else (best[1], self.cuts[best[1]])

    def clip(self, t0: float, t1: float, kind: str) -> dict:
        """The effects of a project clip of this kind (source / reference) that plays [t0, t1) of the timeline."""
        out = dict(gain_db=0.0, fade_in=0.0, fade_out=0.0, fade_in_curve="power", fade_out_curve="power",
                   ext_in=0.0, ext_out=0.0, x_in=None)  # fmt: skip
        b = self._block(t0, t1, kind)
        if b is None:
            return out
        out["gain_db"] = float(b.get("gain_db") or 0.0)
        # its start
        cut = self._cut(t0)
        first = self.blocks[cut[0] + 1] if cut else None
        if cut and first is not None and _kind(first) == kind:
            prev, c = self.blocks[cut[0]], cut[1]
            length = c["pre"] + c["post"]
            if first.get("fade_in"):  # (a fade set in the editor: from silence, inside the clip)
                out["fade_in"], out["fade_in_curve"] = float(first["fade_in"]), first.get("fade_in_curve") or "power"
            elif length > 0 and not (_kind(prev) == kind and kind == "source" and prev.get("A") == first.get("A")
                                     and abs(float(prev.get("gain_db") or 0) - float(first.get("gain_db") or 0)) < 1e-9):
                if _kind(prev) == kind:  # (the same track: a transition between the two clips)
                    out["x_in"] = (float(c["pre"]), float(c["post"]), c.get("curve") or "power")
                else:  # (another track, or silence: this clip fades in under it, from `pre` before the cut)
                    out["ext_in"], out["fade_in"] = float(c["pre"]), float(length)
                    out["fade_in_curve"] = c.get("curve") or "power"
        elif b.get("fade_in") and abs(b["start"] - t0) <= self.tol:
            out["fade_in"], out["fade_in_curve"] = float(b["fade_in"]), b.get("fade_in_curve") or "power"
        # its end
        cut = self._cut(t1)
        last = self.blocks[cut[0]] if cut else None
        if cut and last is not None and _kind(last) == kind:
            nxt, c = self.blocks[cut[0] + 1], cut[1]
            length = c["pre"] + c["post"]
            if last.get("fade_out"):
                out["fade_out"], out["fade_out_curve"] = float(last["fade_out"]), last.get("fade_out_curve") or "power"
            elif length > 0 and _kind(nxt) != kind:  # (the same track: the next clip carries the transition)
                out["ext_out"], out["fade_out"] = float(c["post"]), float(length)
                out["fade_out_curve"] = c.get("curve") or "power"
        elif b.get("fade_out") and abs(b["end"] - t1) <= self.tol:
            out["fade_out"], out["fade_out_curve"] = float(b["fade_out"]), b.get("fade_out_curve") or "power"
        return out


def none() -> dict:
    """A clip without effects (the project without --project-effects)."""
    return dict(gain_db=0.0, fade_in=0.0, fade_out=0.0, fade_in_curve="power", fade_out_curve="power",
                ext_in=0.0, ext_out=0.0, x_in=None)  # fmt: skip


def overlapped(clips: list) -> list:
    """For the formats without transitions between the clips of a track (FCPXML connected clips): the crossfade
    with the previous clip of the same track as two overlapping clips, each fading over the whole crossfade, the
    second one on the other lane of the pair (alt: True). clips: dicts with fx, in time order; copies."""
    out, alt = [], False
    for c in clips:
        c = dict(c, fx=dict(c["fx"]) if c.get("fx") else None, alt=False)
        x = c["fx"] and c["fx"].get("x_in")
        if x and out:
            pre, post, curve = x
            prev = out[-1]["fx"]
            prev["ext_out"], prev["fade_out"], prev["fade_out_curve"] = prev["ext_out"] + post, pre + post, curve
            c["fx"].update(ext_in=c["fx"]["ext_in"] + pre, fade_in=pre + post, fade_in_curve=curve, x_in=None)
            alt = not alt
        c["alt"] = alt
        out.append(c)
    return out
