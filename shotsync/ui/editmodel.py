"""The editor's model: what the analysis keeps that the editor changes (picture segments, source audio clips,
markers, levels of the reference audio, ranges left silent), the derived plan the timeline draws, and every
editing operation, with undo and redo.

Every operation keeps the arithmetic it has always had (its rounding and tolerances), so that the same edits
give the same saved analysis: tests/test_editmodel.py checks it against results recorded before
(tests/fixtures). The editor draws ``derived`` and calls these operations; the file is written by
ui/editing.py.

Items are the dicts of the model, compared by identity: a segment
is one dict of ``model["segments"]``; an audio clip is a run of pieces of ``model["audio"]`` (pieces in a row
with the same offset, unless one starts a cut), named by its first piece.
"""

from __future__ import annotations

import copy
import json
import math

from ..audio import fadecurve

CROSSFADE_MS = 10  # between two different source clips (as the export)
REFERENCE_FADE_MS = 80  # with the reference audio or a silent range
GAIN_LIMIT = 20.0  # dB, either way
SAMPLE_RATE = 48000  # what the audio moves snap to


def jround(x: float) -> int:
    """Rounding with halves going up, as the saved edits have always been rounded (Python's round() takes them
    to the even number)."""
    return math.floor(x + 0.5)


def _index(items: list, obj) -> int:
    """indexOf by identity, -1 when missing."""
    for i, x in enumerate(items):
        if x is obj:
            return i
    return -1


def _has(items: list, obj) -> bool:
    return _index(items, obj) >= 0


def _remove(items: list, obj) -> None:
    i = _index(items, obj)
    if i >= 0:
        del items[i]


class Item:
    """A selection: a segment, a clip (its first piece), a range without source item (gap), a crossfade or
    a marker; ``blank`` for an A1 range left silent."""

    __slots__ = ("kind", "obj", "track", "a", "b", "blank", "i", "key", "clip")

    def __init__(self, kind, obj=None, track=None, a=None, b=None, blank=False, i=None, key=None, clip=None):
        self.kind, self.obj, self.track, self.a, self.b = kind, obj, track, a, b
        self.blank, self.i, self.key, self.clip = blank, i, key, clip

    def same(self, other) -> bool:
        if other is None or self.kind != other.kind:
            return False
        if self.kind == "gap":  # (a range with nothing: by its place)
            return self.track == other.track and abs(self.a - other.a) < 1e-6 and abs(self.b - other.b) < 1e-6
        if self.kind in ("xfade", "fade"):  # (by its clip and its side)
            return self.i == other.i and self.key == other.key
        if self.kind == "ref":  # (the clip of V1 or A2: by its track)
            return self.track == other.track
        return self.obj is other.obj

    def __repr__(self) -> str:
        return f"Item({self.kind}, {self.track or ''} {self.a if self.a is not None else ''})"


REFS = ("frames", "reference")  # V1 and A2: the reference's picture and audio, one clip each for the whole film


def refs_of(saved) -> dict:
    """The clips of V1 and A2 (they cannot change: only their markers, at a time of the film)."""
    out = {k: {"markers": []} for k in REFS}
    for m in saved or []:
        if m.get("row") in out:
            out[m["row"]]["markers"].append({k: m[k] for k in ("t", "text", "color") if k in m})
    return out


class EditModel:
    NEW_FADE_MS = 500  # a fade made by dropping a fade type on a clip (Effects panel)
    drag_leaves_silence = True  # what a drag leaves without source audio is silence (False: the reference audio)
    levels_follow_ranges = True  # the level set for a reference range follows it (False: kept at its time, as before)
    sample_units = False  # the audio moves by samples (the editor's audio units; Alt in a drag: the other one), not frames
    forced_parsed = None  # the lines of the S1 track as read (output/forced_subs.read_origin, with its "origin"): not saved
    forced_sel = None  # the line of S1 selected: (a, b), its times in the subtitles

    def __init__(self, raw: dict, fps: float, duration: float):
        """``raw``: the "raw" part of the editor's data (data.analysis_model): ratio, frames, segments,
        audio, markers, gap_gains, blanks."""
        self.fps, self.duration = float(fps), float(duration)
        self.ratio = float(raw["ratio"])
        self.source_frames, self.reference_frames = int(raw["source_frames"]), int(raw["reference_frames"])
        self.model = copy.deepcopy({"segments": raw["segments"], "audio": raw["audio"],
                                    "markers": raw.get("markers") or [], "gap_gains": raw.get("gap_gains") or [],
                                    "gap_eq": raw.get("gap_eq") or [],
                                    "gap_offsets": raw.get("gap_offsets") or [], "ref_cuts": raw.get("ref_cuts") or [],
                                    "blanks": raw.get("blanks") or []})  # fmt: skip
        self.model["refs"] = refs_of(raw.get("ref_markers"))
        if raw.get("forced_subs"):  # the S1 track: where its lines come from, its rule, the lines changed by hand
            self.model["forced_subs"] = copy.deepcopy(raw["forced_subs"])
        # the unverified ranges of the picture (between two segments with the same offset, where the picture does
        # not look alike enough), where the analysis found them on the reference timeline: they belong to the
        # picture, so they stay there when the audio clip marked unverified is moved
        self.unverified_picture = sorted((float(g["start"]), float(g["end"])) for g in raw["audio"]
                                         if g.get("measured") == "unverified" and g["end"] > g["start"])  # fmt: skip
        self.groups: list = []
        self.d: dict = {}
        self.sel: Item | None = None
        self.msel: list = []
        self.pos = 0.0  # the playhead (s)
        self.undo_stack: list = []
        self.redo_stack: list = []
        self.derive()
        self.saved = self.snapshot()

    # --- state ---------------------------------------------------------------------------------------

    def snapshot(self) -> str:
        return json.dumps(self.model, separators=(",", ":"))

    @property
    def dirty(self) -> bool:
        return self.snapshot() != self.saved

    def restore(self, snap: str) -> None:
        self.model = json.loads(snap)
        self.derive()

    def do(self, fn, *args):
        """One undoable change: None when it went through (or changed nothing), the message when it could not."""
        before = self.snapshot()
        msg = fn(*args)
        if isinstance(msg, str):
            return msg
        if self.snapshot() == before:
            return None
        self.undo_stack.append(before)
        self.redo_stack = []
        self.derive()
        return None

    def undo(self) -> None:
        if not self.undo_stack:
            return
        self.redo_stack.append(self.snapshot())
        self.model = json.loads(self.undo_stack.pop())
        self.sel, self.msel = None, []
        self.derive()

    def redo(self) -> None:
        if not self.redo_stack:
            return
        self.undo_stack.append(self.snapshot())
        self.model = json.loads(self.redo_stack.pop())
        self.sel, self.msel = None, []
        self.derive()

    # --- what the timeline draws -------------------------------------------------------------------------

    def n(self, s: dict, a: float) -> int:
        """The reference frame where source frame ``a`` of segment ``s`` is shown."""
        return jround(self.ratio * a + s["offset_frames"])

    def sort(self) -> None:
        self.model["segments"].sort(key=lambda s: self.n(s, s["a0"]))
        self.model["audio"].sort(key=lambda g: g["start"])

    def derive(self) -> None:
        M, fps, d = self.model, self.fps, self.d
        self.sort()
        M["markers"] = M.get("markers") or []
        M["markers"].sort(key=lambda m: m["t"])
        M["gap_gains"] = M.get("gap_gains") or []
        M["gap_eq"] = M.get("gap_eq") or []
        M["refs"] = M.get("refs") or refs_of(None)
        d["segments"] = [[self.n(s, s["a0"]) / fps, (self.n(s, s["a1"]) + 1) / fps, s["offset_frames"] / fps]
                         for s in M["segments"]]  # fmt: skip
        d["segments_edited"] = [bool(s.get("edited")) for s in M["segments"]]
        groups: list = []
        for g in M["audio"]:
            G = groups[-1] if groups else None
            p = G["frags"][-1] if G else None
            if p and abs(g["start"] - p["end"]) < 1e-6 and abs(g["A"] - p["A"]) <= 1e-6 and not g.get("cut"):
                G["frags"].append(g)
            else:
                groups.append({"frags": [g]})
        self.groups = groups

        def kind(f):
            if any(x.get("measured") == "waveform" for x in f):
                return "waveform"
            if all(x.get("measured") == "unverified" for x in f):
                return "unverified"
            return next((x for x in f if x.get("measured") != "unverified"), f[0]).get("measured")

        d["audio"] = [[G["frags"][0]["start"], G["frags"][-1]["end"], kind(G["frags"]), G["frags"][0]["A"]] for G in groups]
        d["audio_edited"] = [any(x.get("edited") for x in G["frags"]) for G in groups]
        d["audio_gain"] = [float(G["frags"][0].get("gain_db") or 0) for G in groups]
        d["audio_fades"] = [[G["frags"][0].get("fade_in"), G["frags"][-1].get("fade_out")] for G in groups]
        M["blanks"] = self._trim_blanks(M.get("blanks") or [])
        gaps = []
        for p0, p1 in self.gaps(d["audio"]):
            p = p0
            for s0, s1 in M["blanks"]:
                a, b = max(s0, p), min(s1, p1)
                if b - a <= 1e-6:
                    continue
                if a - p > 1e-6:
                    gaps.append([p, a, False])
                gaps.append([a, b, True])
                p = b
            if p1 - p > 1e-6:
                gaps.append([p, p1, False])
        # the reference audio clips: cut where the editor cut them (a clip moved), each with its offset
        # (audio/refpieces)
        from ..audio import refpieces

        plain = [(a, b) for a, b, blank in gaps if not blank]
        M["ref_cuts"] = sorted(c for c in (M.get("ref_cuts") or []) if any(a + 1e-6 < c < b - 1e-6 for a, b in plain))
        offsets = M.get("gap_offsets") or []
        cut = []
        for a, b, blank in gaps:
            if blank:
                cut.append([a, b, True])
            else:
                cut += [[p, q, False] for p, q, _D in refpieces.split([(a, b)], M["ref_cuts"], offsets)]
        gaps = cut
        M["gap_offsets"] = [{"a": p, "b": q, "D": D} for p, q, D in refpieces.split(plain, M["ref_cuts"], offsets)
                            if abs(D) > 1e-9]  # fmt: skip
        d["a1gaps"] = gaps
        if self.levels_follow_ranges:
            self._anchor_gap_gains()
            self._anchor_gap_eq()
        d["xfades"] = self._xfades()
        d["forced"] = self._forced()
        diffs, segs = [], M["segments"]
        for k in range(len(segs) + 1):
            L = segs[k - 1] if k > 0 else None
            R = segs[k] if k < len(segs) else None
            fa = ((R["a0"] - 1) if R else self.source_frames - 1) - ((L["a1"] + 1) if L else 0) + 1
            n0 = self.n(L, L["a1"]) + 1 if L else 0
            fn = ((self.n(R, R["a0"]) - 1) if R else self.reference_frames - 1) - n0 + 1
            if fa <= 0 and fn == 0:
                continue
            kd = ("repeated_in_source" if fn < 0 else "missing_from_source" if fa <= 0
                  else "extra_in_source" if fn <= 0 else "replaced")  # fmt: skip
            diffs.append([n0 / fps, (n0 + max(fn, 0)) / fps, kd])
        d["differences"] = diffs

    def unverified_picture_ranges(self) -> list:
        """The unverified ranges of the picture (Sync bar, upper lane), where no segment of V2 is now."""
        out = []
        for a, b in self.unverified_picture:
            parts = [(a, b)]
            for s0, s1, *_r in self.d["segments"]:
                parts = [x for p, q in parts for x in ((p, min(q, s0)), (max(p, s1), q)) if x[1] - x[0] > 1e-6]
            out += parts
        return out

    def gaps(self, items) -> list:
        """The ranges of a track with nothing on it (longer than half a frame)."""
        out, half, pos = [], 0.5 / self.fps, 0.0
        for a, b in sorted(([x[0], x[1]] for x in items), key=lambda x: x[0]):
            if a - pos > half:
                out.append([pos, a])
            pos = max(pos, b)
        if self.duration - pos > half:
            out.append([pos, self.duration])
        return out

    def _trim_blanks(self, blanks) -> list:
        joined: list = []
        for a, b in sorted(([float(x[0]), float(x[1])] for x in blanks if float(x[1]) - float(x[0]) > 1e-6),
                           key=lambda x: x[0]):  # fmt: skip
            if joined and a <= joined[-1][1] + 1e-6:
                joined[-1][1] = max(joined[-1][1], b)
            else:
                joined.append([a, b])
        out = []
        for a, b in joined:
            for s, e, *_ in self.d["audio"]:
                if e <= a or s >= b:
                    continue
                if s > a:
                    out.append([a, s])
                a = max(a, e)
                if a >= b:
                    break
            if b - a > 1e-6:
                out.append([a, b])
        return out

    def _xfades(self) -> list:
        """The fades and crossfades of A1 as the export makes them: a crossfade centred on its cut, or where it was
        moved to (audio/crossfade), never more than half of each piece next to it."""
        from ..audio.crossfade import split

        d, out, f = self.d, [], 1e-3

        def gap_after(t):
            p = next((g for g in d["a1gaps"] if abs(g[0] - t) < f), None)
            return p[1] - p[0] if p else 0

        def gap_before(t):
            p = next((g for g in d["a1gaps"] if abs(g[1] - t) < f), None)
            return p[1] - p[0] if p else 0

        def xf(t, auto, i, key, left, right):
            frags = self.groups[i]["frags"]
            fr = frags[0] if key == "xfade_in" else frags[-1]
            user = fr.get(key) is not None
            curve = fadecurve.kind_of(fr.get(key + "_curve"))
            ms = float(fr[key]) if user else auto
            shift = float(fr.get(key + "_shift") or 0)
            mx = max(0, math.floor((left + right) / 2 * 1000))  # (no fixed limit: half of each piece next to it)
            pre, post = split(min(ms, mx) / 1000, shift / 1000, left, right)
            return {"t0": t - pre, "t1": t + post, "cut": t, "kind": "x", "i": i, "key": key, "auto": auto,
                    "ms": round((pre + post) * 1000, 3), "user": user or bool(shift), "max": mx, "shift": shift,
                    "left": left, "right": right, "curve": curve}  # fmt: skip

        A_ = d["audio"]
        for i, (a, b, _m, A) in enumerate(A_):
            fi, fo = d["audio_fades"][i]
            prev = A_[i - 1] if i > 0 else None
            nxt = A_[i + 1] if i + 1 < len(A_) else None
            G = self.groups[i]
            if fi:
                out.append({"t0": a, "t1": min(b, a + fi / 1000), "kind": "in", "i": i, "key": "in",
                            "curve": fadecurve.kind_of(G["frags"][0].get("fade_in_curve"))})  # fmt: skip
            if fo:
                out.append({"t0": max(a, b - fo / 1000), "t1": b, "kind": "out", "i": i, "key": "out",
                            "curve": fadecurve.kind_of(G["frags"][-1].get("fade_out_curve"))})  # fmt: skip
            if prev and abs(prev[1] - a) < f:
                same = abs(prev[3] - A) < 1e-6 and d["audio_gain"][i - 1] == d["audio_gain"][i]
                if not same and not d["audio_fades"][i - 1][1] and not fi:
                    out.append(xf(a, CROSSFADE_MS, i, "xfade_in", prev[1] - prev[0], b - a))
            elif a > 0.02 and not fi:
                out.append(xf(a, REFERENCE_FADE_MS, i, "xfade_in", gap_before(a), b - a))
            if not (nxt and abs(nxt[0] - b) < f) and self.duration - b > 0.02 and not fo:
                out.append(xf(b, REFERENCE_FADE_MS, i, "xfade_out", b - a, gap_after(b)))
        return out

    def xfade_place(self, sel, t0: float, t1: float):
        """A crossfade dragged in the editor to [t0, t1]: its length and where its middle is, always containing
        its cut and within half of each piece next to it. Returns (ms, shift ms) or None."""
        b, fr = self.xfade_of(sel), self.xfade_frag(sel.i, sel.key) if sel else None
        if not b or fr is None:
            return None
        cut = b["cut"]
        t0 = max(cut - b["left"] / 2, min(cut, t0))
        t1 = min(cut + b["right"] / 2, max(cut, t1))
        ms = jround(min(b["max"], (t1 - t0) * 1000))
        shift = jround(((t0 + t1) / 2 - cut) * 1000) if ms else 0
        fr[sel.key] = ms
        if shift:
            fr[sel.key + "_shift"] = shift
        else:
            fr.pop(sel.key + "_shift", None)
        return ms, shift

    def xfade_move(self, sel, t0: float, t1: float, dt: float):
        """A crossfade [t0, t1] dragged by its inside dt s: it keeps its length and stops when one of its edges
        reaches its cut or half of the piece next to it (only its edges change its length). Returns (ms, shift ms)
        or None."""
        b = self.xfade_of(sel)
        if not b:
            return None
        cut, length = b["cut"], t1 - t0
        lo, hi = max(cut - length, cut - b["left"] / 2), min(cut, cut + b["right"] / 2 - length)
        a = min(max(t0 + dt, lo), hi) if lo <= hi else t0
        return self.xfade_place(sel, a, a + length)

    # --- items -------------------------------------------------------------------------------------------

    def group_index(self, frag) -> int:
        return next((i for i, G in enumerate(self.groups) if _has(G["frags"], frag)), -1)

    def group(self, frag) -> dict:
        return self.groups[self.group_index(frag)]

    def span(self, row: str, i: int) -> list:
        it = (self.d["segments"] if row == "picture" else self.d["audio"])[i]
        return [it[0], it[1]]

    def objs(self, row: str, idx) -> list:
        return [self.model["segments"][i] for i in idx] if row == "picture" else [x for i in idx for x in self.groups[i]["frags"]]

    def items_from(self, row: str, t: float) -> list:
        items, f = (self.d["segments"] if row == "picture" else self.d["audio"]), 0.5 / self.fps
        return [i for i, x in enumerate(items) if x[0] >= t - f]

    def valid(self, it: Item) -> bool:
        if it.kind == "segment":
            return _has(self.model["segments"], it.obj)
        if it.kind == "clip":
            gi = self.group_index(it.obj)
            return gi >= 0 and self.groups[gi]["frags"][0] is it.obj
        if it.kind == "gap" and it.track == "audio" and not it.blank:  # (a range with the reference audio)
            return any(not k and abs(a - it.a) < 1e-6 and abs(b - it.b) < 1e-6 for a, b, k in self.d["a1gaps"])
        return False

    def sel_range(self, sel: Item | None = None):
        s = sel or self.sel
        if not s:
            return None
        if s.kind in ("xfade", "fade"):
            return None
        if s.kind == "segment":
            i = _index(self.model["segments"], s.obj)
            return self.span("picture", i) if i >= 0 else None
        if s.kind == "clip":
            i = self.group_index(s.obj)
            return self.span("source", i) if i >= 0 else None
        if s.kind == "gap":
            return [s.a, s.b]
        return None

    def sel_list(self) -> list:
        m = [it for it in self.msel if self.valid(it)]
        if len(m) > 1 and self.sel and any(q.same(self.sel) for q in m):
            return m
        return [self.sel] if self.sel and self.sel.kind in ("segment", "clip") and self.valid(self.sel) else []

    def sel_idx(self, items) -> dict:
        """The segments and clips of a selection, by track (the ranges with the reference audio do not move)."""
        o = {"picture": [], "source": []}
        for it in items:
            if it.kind == "segment":
                o["picture"].append(_index(self.model["segments"], it.obj))
            elif it.kind == "clip":
                o["source"].append(self.group_index(it.obj))
        return o

    def set_multi(self, items) -> None:
        self.msel = list(items) if len(items) > 1 else []
        self.sel = items[-1] if items else None

    def select_all(self, picture: bool = True, audio: bool = True) -> None:
        """Everything on the tracks given (Ctrl+A): the segments of V2; on A1 the source audio clips and the reference
        audio clips (not the ranges left silent: they are no clips)."""
        items = [Item("segment", s) for s in self.model["segments"]] if picture else []
        if audio:
            items += [Item("clip", G["frags"][0]) for G in self.groups]
            items += [Item("gap", track="audio", a=a, b=b, blank=False) for a, b, blank in self.d["a1gaps"] if not blank]
        self.set_multi(items)

    def item_at(self, row: str, t: float):
        """What a click at time ``t`` on a track selects (a segment, a clip, or the range with nothing)."""
        if row == "picture":
            i = next((k for k, (a, b, *_r) in enumerate(self.d["segments"]) if a <= t < b), -1)
            if i >= 0:
                return Item("segment", self.model["segments"][i])
            g = next((x for x in self.gaps(self.d["segments"]) if x[0] <= t < x[1]), None)
            return Item("gap", track="picture", a=g[0], b=g[1]) if g else None
        i = next((k for k, (a, b, *_r) in enumerate(self.d["audio"]) if a <= t < b), -1)
        if i >= 0:
            return Item("clip", self.groups[i]["frags"][0])
        g = next((x for x in self.d["a1gaps"] if x[0] <= t < x[1]), None)
        return Item("gap", track="audio", a=g[0], b=g[1], blank=g[2]) if g else None

    # --- blanks ------------------------------------------------------------------------------------------

    def blank_add(self, a: float, b: float) -> None:
        self.model["blanks"].append([a, b])  # (joined and trimmed by derive)

    def blank_remove(self, a: float, b: float) -> None:
        out = []
        for s, e in self.model["blanks"]:
            if e <= a or s >= b:
                out.append([s, e])
                continue
            if s < a:
                out.append([s, a])
            if e > b:
                out.append([b, e])
        self.model["blanks"] = out

    def blank_edge_to(self, t0: float, right: bool, t: float) -> None:
        """The edge between a range with the reference audio and a silence (right: the silence after it), from t0 to
        t: the reference audio grows into the silence, or the silence into it."""
        if right:
            self.blank_add(t, t0) if t < t0 else self.blank_remove(t0, t)
        else:
            self.blank_add(t0, t) if t > t0 else self.blank_remove(t, t0)
        self.derive()

    # --- splitting ---------------------------------------------------------------------------------------

    def _split_marks(self, left: dict, right: dict, row: str) -> None:
        if not left.get("markers"):
            return
        allm = left["markers"]
        if row == "picture":
            left["markers"] = [m for m in allm if m["a"] <= left["a1"]]
            right["markers"] = copy.deepcopy([m for m in allm if m["a"] >= right["a0"]])
        else:
            left["markers"] = [m for m in allm if m["s"] + left["A"] < right["start"]]
            right["markers"] = copy.deepcopy([m for m in allm if m["s"] + right["A"] >= right["start"]])

    def split_at(self, kind: str, obj: dict, t0: float):
        fps, M = self.fps, self.model
        t = jround(t0 * fps) / fps
        if kind == "segment":
            s, r = obj, self.ratio
            n = jround(t * fps)
            a = jround((n - s["offset_frames"]) / r)
            if not (s["a0"] < a <= s["a1"]):
                return "Place the playhead inside the segment to split it."
            right = copy.deepcopy(s)
            s["a1"] = a - 1
            right["a0"] = a
            s["edited"] = right["edited"] = True
            self._split_marks(s, right, "picture")
            for k in ("non_matching_shots", "different_length_shots"):
                if s.get(k):
                    lo, hi = self.n(s, s["a0"]), self.n(s, s["a1"])
                    s[k] = [v for v in s[k] if lo <= v[0] <= hi]
                    lo, hi = self.n(right, right["a0"]), self.n(right, right["a1"])
                    right[k] = [v for v in right[k] if lo <= v[0] <= hi]
            M["segments"].append(right)
        elif kind == "clip":
            G = self.group(obj)
            a, b = G["frags"][0]["start"], G["frags"][-1]["end"]
            if not (a + 0.5 / fps < t < b - 0.5 / fps):
                return "Place the playhead inside the clip to split it."
            at = next((x for x in G["frags"] if abs(x["start"] - t) < 0.5 / fps), None)
            if at:
                at["cut"] = True
                at["edited"] = True
            else:
                g = next(x for x in G["frags"] if x["start"] < t < x["end"])
                right = {**g, "start": t, "edited": True, "cut": True}
                g["end"] = t
                g["edited"] = True
                right.pop("xfade_in", None)
                right.pop("xfade_in_shift", None)
                right.pop("xfade_in_curve", None)
                g.pop("xfade_out", None)
                g.pop("xfade_out_shift", None)
                g.pop("xfade_out_curve", None)
                self._split_marks(g, right, "source")
                M["audio"].append(right)
        return None

    def split_active(self, picture: bool, source: bool):
        """Ctrl+K: what lies under the playhead on the active tracks, split there."""
        t, f, jobs = self.pos, 0.5 / self.fps, []
        if picture:
            i = next((k for k, (a, b, *_r) in enumerate(self.d["segments"]) if a < t - f and t < b - f), -1)
            if i >= 0:
                jobs.append(("segment", self.model["segments"][i]))
        if source:
            i = next((k for k, (a, b, *_r) in enumerate(self.d["audio"]) if a < t - f and t < b - f), -1)
            if i >= 0:
                jobs.append(("clip", self.groups[i]["frags"][0]))
        if not jobs:
            return "The playhead is not inside a clip of the active tracks."

        def run():
            for k, o in jobs:
                self.split_at(k, o, t)

        return self.do(run)

    # --- operations on the selection ------------------------------------------

    def op_slip(self, k: int):
        s = self.sel.obj
        if s["a0"] - k < 0 or s["a1"] - k > self.source_frames - 1:
            return "The source has no more frames there."
        s["a0"] -= k
        s["a1"] -= k
        s["offset_frames"] += k * self.ratio
        s["edited"] = True
        return None

    def op_shift(self, sec: float):
        if self.sel.kind == "gap":  # (a reference audio clip: what plays in it)
            if self.sel.track == "audio" and not self.sel.blank:
                self.ref_slip(self.sel, sec)
            return None
        for g in self.group(self.sel.obj)["frags"]:
            g["A"] += sec
            g["edited"] = True

    def op_split(self):
        return self.split_at(self.sel.kind, self.sel.obj, self.pos)

    def op_remove(self):
        M, s = self.model, self.sel
        if s.kind == "marker":
            lst = s.clip[1]["markers"] if s.clip else M["markers"]
            _remove(lst, s.obj)
            self.sel = None
            return None
        if s.kind == "xfade":
            fr = self.xfade_frag(s.i, s.key)
            if fr is not None:
                fr[s.key] = 0
                fr.pop(s.key + "_shift", None)
            return None
        if s.kind == "fade":  # (the fade goes; the clip stays selected)
            x = self.fade_frag(s)
            if x is not None:
                x.pop("fade_" + s.key, None)
                x.pop("fade_" + s.key + "_curve", None)
                x["edited"] = True
                self.sel = Item("clip", self.groups[s.i]["frags"][0])
            return None
        r = self.sel_range()
        track = "picture" if s.kind == "segment" else "audio"
        if s.kind == "gap":
            self.blank_add(r[0], r[1])
            self.sel = Item("gap", track=track, a=r[0], b=r[1], blank=True)
            return None
        if s.kind == "segment":
            _remove(M["segments"], s.obj)
        else:
            for x in list(self.group(s.obj)["frags"]):
                _remove(M["audio"], x)
            if r:
                self.blank_add(r[0], r[1])
        self.sel = Item("gap", track=track, a=r[0], b=r[1], blank=track == "audio") if r else None
        return None

    def op_clipreference(self):
        r = self.sel_range()
        for x in list(self.group(self.sel.obj)["frags"]):
            _remove(self.model["audio"], x)
        if r:
            self.blank_remove(r[0], r[1])
            self.sel = Item("gap", track="audio", a=r[0], b=r[1], blank=False)
        else:
            self.sel = None

    def op_reference(self):
        a, b = self.sel.a, self.sel.b
        self.blank_remove(a, b)
        self.sel = Item("gap", track="audio", a=a, b=b, blank=False)

    def op_fill(self):
        M, a, b = self.model, self.sel.a, self.sel.b
        if not M["audio"]:
            return "There is no source audio clip to take the offset from."
        near, best = None, None
        for g in M["audio"]:
            dd = min(abs(g["end"] - a), abs(g["start"] - b))
            if best is None or dd < best:
                near, best = g, dd
        clip = {"start": a, "end": b, "A": near["A"], "measured": "unverified", "method": "added in the editor",
                "confidence": 0, "visual": False, "edited": True}  # fmt: skip
        M["audio"].append(clip)
        self.sel = Item("clip", clip)
        return None

    def op(self, name: str, *args):
        """An operation on the selection, as the editor's buttons, menus and keys call it."""
        if not self.sel:
            return None
        if len(self.sel_list()) > 1:
            return self._multi_op(name, *args)
        s = self.sel
        if s.kind == "ref":
            return "This track belongs to the reference: it cannot be changed."
        if name in ("slip", "shift"):
            return self.do(getattr(self, "op_" + name), *args)
        if name == "remove" and s.kind == "gap" and (s.track != "audio" or s.blank):
            return None
        if name == "curve":  # the shape of the selected fade or crossfade (audio/fadecurve)
            if s.kind not in ("fade", "xfade"):
                return None
            fr = self.fade_frag(s) if s.kind == "fade" else self.xfade_frag(s.i, s.key)
            if fr is None:
                return None
            key = ("fade_" + s.key if s.kind == "fade" else s.key) + "_curve"

            def run():
                if fadecurve.kind_of(args[0]) == fadecurve.DEFAULT:
                    fr.pop(key, None)
                else:
                    fr[key] = args[0]
                fr["edited"] = True

            return self.do(run)
        if name in ("xfset", "xfauto"):
            if s.kind != "xfade":
                return None
            b, fr = self.xfade_of(s), self.xfade_frag(s.i, s.key)
            if not b or fr is None:
                return None

            def run():
                if name == "xfauto":
                    fr.pop(s.key, None)
                    fr.pop(s.key + "_shift", None)
                else:
                    fr[s.key] = max(0, min(b["max"], jround(args[0])))

            return self.do(run)
        if name in ("gain", "gainset"):
            if not (s.kind == "clip" or (s.kind == "gap" and s.track == "audio")):
                return None
            now = float(self.group(s.obj)["frags"][0].get("gain_db") or 0) if s.kind == "clip" else self.gap_gain(s)
            return self.do(self.set_gain, now + args[0] if name == "gain" else args[0])
        if name == "fade":
            return self.do(self.set_fade, *args) if s.kind == "clip" else None
        if name == "fadetoggle":
            if s.kind != "clip":
                return None
            side = "out" if args[0] else "in"
            G = self.group(s.obj)
            x = G["frags"][0] if side == "in" else G["frags"][-1]
            return self.do(self.set_fade, side, None if x.get("fade_" + side) else 500)
        before = self.sel

        def run():
            r = getattr(self, "op_" + name)(*args)
            if isinstance(r, str):
                self.sel = before
            return r

        return self.do(run)

    def _multi_op(self, name: str, *args):
        items = self.sel_list()
        if name == "remove":
            return self.multi_remove(False)
        if name == "ripple":
            return self.multi_remove(True)
        clips = [it for it in items if it.kind == "clip"]
        segs = [it for it in items if it.kind == "segment"]
        if name in ("gain", "gainset"):
            gaps = [it for it in items if it.kind == "gap"]
            if not clips and not gaps:
                return None

            def run():
                for it in gaps:  # (the level set here over the automatic one)
                    now = self.gap_gain(it)
                    self._set_gap_gain(it, now + args[0] if name == "gain" else args[0])
                for it in clips:
                    fr = self.group(it.obj)["frags"]
                    now = float(fr[0].get("gain_db") or 0)
                    v = now + args[0] if name == "gain" else args[0]
                    v = jround(max(-GAIN_LIMIT, min(GAIN_LIMIT, v)) * 10) / 10
                    for x in fr:
                        if v:
                            x["gain_db"] = v
                        else:
                            x.pop("gain_db", None)
                        x["edited"] = True

            return self.do(run)
        if name in ("slip", "shift"):

            def run():
                k = args[0]
                if name == "slip":
                    for it in segs:
                        s = it.obj
                        if s["a0"] - k < 0 or s["a1"] - k > self.source_frames - 1:
                            continue
                        s["a0"] -= k
                        s["a1"] -= k
                        s["offset_frames"] += k * self.ratio
                        s["edited"] = True
                else:
                    for it in clips:
                        for g in self.group(it.obj)["frags"]:
                            g["A"] += k
                            g["edited"] = True

            return self.do(run)
        return None

    # --- levels and fades --------------------------------------------------------------------------------

    def reference_ranges(self) -> list:
        """The ranges where the reference audio plays (not left silent), with what their level depends on, as the
        export takes it (audio/reference_level.range_level): (a, b, left clip, right clip, level set here, at the
        start or end of the film). A clip: (start, end, A, gain dB) of the piece of source audio right next to
        the range, or None."""
        frags = self.model["audio"]

        def side(g):
            return (g["start"], g["end"], g["A"], float(g.get("gain_db") or 0.0)) if g else None

        out = []
        for a, b, blank in self.d["a1gaps"]:
            if blank:
                continue
            left = next((g for g in frags if abs(g["end"] - a) < 1e-6), None)
            right = next((g for g in frags if abs(g["start"] - b) < 1e-6), None)
            user = sum(float(e["gain_db"]) for e in self.model["gap_gains"] if a <= e["t"] < b)
            out.append((a, b, side(left), side(right), user, a <= 1e-6 or b >= self.duration - 1e-6,
                        self.gap_offset_at(a, b)))  # fmt: skip
        return out

    # --- the reference audio clips: moved, or what plays in them slipped (audio/refpieces) -----------------

    def gap_offset_at(self, a: float, b: float) -> float:
        """The offset of the reference audio clip [a, b) (s): it plays the reference audio of time t - D."""
        from ..audio import refpieces

        return refpieces.offset_of(a, b, self.model.get("gap_offsets"))

    def gap_offset(self, gap: Item) -> float:
        return self.gap_offset_at(gap.a, gap.b)

    def _set_offset(self, a: float, b: float, D: float) -> None:
        M = self.model
        keep = []
        for e in M.get("gap_offsets") or []:  # (what [a, b) covers of the others is taken out of them)
            if not (e["a"] < b - 1e-9 and e["b"] > a + 1e-9):
                keep.append(e)
                continue
            keep += [{**e, "a": p, "b": q} for p, q in ((e["a"], a), (b, e["b"])) if q - p > 1e-9]
        M["gap_offsets"] = keep
        if abs(D) > 1e-9:
            M["gap_offsets"].append({"a": a, "b": b, "D": jround(D * SAMPLE_RATE) / SAMPLE_RATE})

    def ref_slip(self, gap: Item, dD: float) -> float:
        """What plays in a reference audio clip moves by dD (s), the clip stays (the tool Y, Alt+arrows).
        Returns its offset now. (In a drag: from the model as it was at its start.)"""
        D = self.gap_offset(gap) + dD
        self._set_offset(gap.a, gap.b, D)
        self.derive()
        self.sel = Item("gap", track="audio", a=gap.a, b=gap.b)
        return self.gap_offset(self.sel)

    def ref_move(self, gap: Item, dt: float) -> Item:
        """A reference audio clip moved by dt (s), with its audio (as a source clip): where it was is left
        silent; where it lands it covers what was there (source clips cut back, split or gone). Its level, its
        equalization and its offset go with it. (In a drag: from the model as it was at its start.)"""
        M = self.model
        a, b = gap.a, gap.b
        dt = max(-a, min(self.duration - b, dt))
        dt = self.unit_round(dt)
        a2, b2 = a + dt, b + dt
        D = self.gap_offset(gap)
        gains = [e for e in M["gap_gains"] if a <= float(e["t"]) < b]
        eqs = [e for e in M["gap_eq"] if a <= float(e["t"]) < b]
        self.overwrite("source", [], a2, b2)
        self.blank_remove(a2, b2)
        for p, q in ((a, min(b, a2)), (max(a, b2), b)):  # (where it was: silence)
            if q - p > 1e-9:
                self.blank_add(p, q)
        cuts = [c for c in M.get("ref_cuts") or [] if not (a2 - 1e-9 <= c <= b2 + 1e-9)]
        M["ref_cuts"] = sorted(cuts + [c for c in (a2, b2) if 1e-6 < c < self.duration - 1e-6])
        self._set_offset(a, b, 0.0)
        self._set_offset(a2, b2, D + dt)
        mid = (a2 + b2) / 2
        M["gap_gains"] = [e for e in M["gap_gains"] if not any(e is x for x in gains) and not a2 <= float(e["t"]) < b2]
        M["gap_gains"] += [{**e, "t": mid, "a": a2, "b": b2} for e in gains]
        M["gap_eq"] = [e for e in M["gap_eq"] if not any(e is x for x in eqs) and not a2 <= float(e["t"]) < b2]
        M["gap_eq"] += [{**e, "t": mid, "a": a2, "b": b2} for e in eqs]
        self.derive()
        self.sel, self.msel = Item("gap", track="audio", a=a2, b=b2), []
        return self.sel

    def _set_gap_gain(self, gap: Item, v: float) -> None:
        v = jround(max(-GAIN_LIMIT, min(GAIN_LIMIT, v)) * 10) / 10
        M = self.model
        M["gap_gains"] = [e for e in M["gap_gains"] if not (gap.a <= e["t"] < gap.b)]
        if v:
            e = {"t": (gap.a + gap.b) / 2, "gain_db": v}
            if self.levels_follow_ranges:
                e.update(a=gap.a, b=gap.b)
            M["gap_gains"].append(e)

    def _anchor_gap_gains(self) -> None:
        """The level set for a range with the reference audio follows that range when its edges move: each one is
        kept in the middle of the range it falls in now or, if it fell out of all of them, of the one that
        overlaps most the range it belonged to (a, b). Two in the same range: the one of the larger range
        stays. One whose range is gone (covered by source clips or left silent) goes."""
        M = self.model
        ranges = [(a, b) for a, b, blank in self.d["a1gaps"] if not blank]
        if not M.get("gap_gains") or not ranges:
            M["gap_gains"] = [] if not ranges else M.get("gap_gains") or []
            return
        best = {}
        for e in M["gap_gains"]:
            t, a0, b0 = float(e["t"]), float(e.get("a", e["t"])), float(e.get("b", e["t"]))
            r = next((r for r in ranges if r[0] <= t < r[1]), None)
            if r is None:
                over = [(min(b0, r[1]) - max(a0, r[0]), r) for r in ranges]
                ov, r = max(over, key=lambda x: x[0]) if over else (0, None)
                if r is None or ov <= 0:
                    continue
            size = b0 - a0
            if r not in best or size > best[r][0]:
                best[r] = (size, e["gain_db"])
        M["gap_gains"] = [{"t": (a + b) / 2, "gain_db": g, "a": a, "b": b} for (a, b), (_s, g) in sorted(best.items())]

    def _anchor_gap_eq(self) -> None:
        """The equalization set for a range follows it, as its level does (see _anchor_gap_gains)."""
        M = self.model
        ranges = [(a, b) for a, b, blank in self.d["a1gaps"] if not blank]
        if not M.get("gap_eq") or not ranges:
            M["gap_eq"] = [] if not ranges else M.get("gap_eq") or []
            return
        best = {}
        for e in M["gap_eq"]:
            t, a0, b0 = float(e["t"]), float(e.get("a", e["t"])), float(e.get("b", e["t"]))
            r = next((r for r in ranges if r[0] <= t < r[1]), None)
            if r is None:
                over = [(min(b0, r[1]) - max(a0, r[0]), r) for r in ranges]
                ov, r = max(over, key=lambda x: x[0]) if over else (0, None)
                if r is None or ov <= 0:
                    continue
            if r not in best or b0 - a0 > best[r][0]:
                best[r] = (b0 - a0, e)
        M["gap_eq"] = [{**e, "t": (a + b) / 2, "a": a, "b": b} for (a, b), (_s, e) in sorted(best.items())]

    def gap_eq(self, gap: Item):
        """What was set here for the equalization of a reference audio range ({"off": True} or {"curve", "amount"}),
        or None (the automatic one)."""
        return next((e for e in self.model["gap_eq"] if gap.a <= e["t"] < gap.b), None)

    def set_gap_eq(self, gaps: list, entries: list):
        """The equalization of reference audio ranges (one step to undo): each to {"off": True}, {"curve": [...],
        "amount": 0-1} or None (the automatic one)."""

        def run():
            M = self.model
            for gap, e in zip(gaps, entries):
                M["gap_eq"] = [x for x in M["gap_eq"] if not (gap.a <= x["t"] < gap.b)]
                if e:
                    M["gap_eq"].append({**e, "t": (gap.a + gap.b) / 2, "a": gap.a, "b": gap.b})

        return self.do(run)

    def set_mixed_gains(self, clips: list, values: list, gaps: list, gap_values: list):
        """The Audio gain window over clips and ranges with the reference audio at once (one step to undo): each
        clip (its first piece) to its gain, each range to its level set here (dB)."""

        def run():
            for first, v in zip(clips, values):
                for x in self.group(first)["frags"]:
                    if v:
                        x["gain_db"] = v
                    else:
                        x.pop("gain_db", None)
                    x["edited"] = True
            for gap, v in zip(gaps, gap_values):
                self._set_gap_gain(gap, v)

        return self.do(run)

    def gap_gain(self, gap: Item) -> float:
        return sum(float(e["gain_db"]) for e in self.model["gap_gains"] if gap.a <= e["t"] < gap.b)

    def set_gain(self, v: float) -> None:
        v = jround(max(-GAIN_LIMIT, min(GAIN_LIMIT, v)) * 10) / 10
        s = self.sel
        if s.kind == "clip":
            for x in self.group(s.obj)["frags"]:
                if v:
                    x["gain_db"] = v
                else:
                    x.pop("gain_db", None)
                x["edited"] = True
        elif s.kind == "gap" and s.track == "audio":
            self._set_gap_gain(s, v)

    def set_gains(self, clips: list, values: list):
        """The Audio gain window: each clip (its first piece) to its value (dB)."""

        def run():
            for first, v in zip(clips, values):
                for x in self.group(first)["frags"]:
                    if v:
                        x["gain_db"] = v
                    else:
                        x.pop("gain_db", None)
                    x["edited"] = True

        return self.do(run)

    def set_fade(self, side: str, v) -> None:
        G = self.group(self.sel.obj)
        x = G["frags"][0] if side == "in" else G["frags"][-1]
        k = "fade_" + side
        if v is None:
            x.pop(k, None)
            x.pop(k + "_curve", None)
        else:
            x[k] = max(0, min(self._fade_room(G, side), jround(v)))
        x["edited"] = True

    @staticmethod
    def _fade_room(G: dict, side: str) -> int:
        """The longest a fade of a clip may be (ms): the whole clip, less its fade on the other side (they do not
        overlap). No fixed limit."""
        a, b = G["frags"][0]["start"], G["frags"][-1]["end"]
        other = G["frags"][-1].get("fade_out") if side == "in" else G["frags"][0].get("fade_in")
        return max(0, jround((b - a) * 1000) - jround(float(other or 0)))

    def xfade_of(self, sel: Item):
        if not sel or sel.kind != "xfade":
            return None
        return next((x for x in self.d["xfades"] if x["kind"] == "x" and x["i"] == sel.i and x["key"] == sel.key), None)

    def apply_shape(self, reference: tuple, kind: str):
        """A fade type dropped on the timeline (Effects panel), one step to undo: ("x", clip, key) a crossfade of
        that shape (a hard cut gets its automatic length back), ("fade", clip, side) the fade in or out of a clip
        of that shape (NEW_FADE_MS if it had none). Selects what it changed."""
        kind = fadecurve.kind_of(kind)
        what, i, key = reference
        if not (0 <= i < len(self.groups)):
            return None
        G = self.groups[i]

        def shape(fr, k):
            if kind == fadecurve.DEFAULT:
                fr.pop(k, None)
            else:
                fr[k] = kind
            fr["edited"] = True

        def run():
            if what == "x":
                fr = G["frags"][0] if key == "xfade_in" else G["frags"][-1]
                if fr.get(key) is not None and float(fr[key]) <= 0:
                    fr.pop(key, None)  # (a hard cut: a crossfade again)
                shape(fr, key + "_curve")
                self.sel = Item("xfade", i=i, key=key)
            else:
                fr = G["frags"][0] if key == "in" else G["frags"][-1]
                if not fr.get("fade_" + key):
                    room = self._fade_room(G, key)
                    if room <= 0:
                        return "There is no room in this clip for that fade."
                    fr["fade_" + key] = min(self.NEW_FADE_MS, room)
                shape(fr, "fade_" + key + "_curve")
                self.sel = Item("fade", i=i, key=key)
            self.msel = []
            return None

        return self.do(run)

    def fade_of(self, sel: Item):
        """The fade (in or out) of a clip that is selected, as the timeline draws it, or None."""
        if not sel or sel.kind != "fade":
            return None
        return next((x for x in self.d["xfades"] if x["kind"] == sel.key and x.get("i") == sel.i), None)

    def fade_frag(self, sel: Item):
        """The piece of the clip that keeps a selected fade (the first one: fade in; the last one: fade out)."""
        if not sel or sel.i is None or not (0 <= sel.i < len(self.groups)):
            return None
        G = self.groups[sel.i]
        return G["frags"][0] if sel.key == "in" else G["frags"][-1]

    def xfade_frag(self, i: int, key: str):
        if i is None or not (0 <= i < len(self.groups)):
            return None
        G = self.groups[i]
        return G["frags"][0] if key == "xfade_in" else G["frags"][-1]

    # --- dragging ---------------------------------------------------------------------------------------

    def drag(self, base: str, fn, *args):
        """One step of a drag (move, trim, slip, fade): the model as it was when the drag started (``base``),
        then the change; what it changed is marked as edited. The editor
        pushes ``base`` on the undo stack when the drag ends with a change (end_drag)."""
        self.restore(base)
        covered = [(a, b) for a, b, *_r in self.d["audio"]]
        before = [(o, json.dumps(o, sort_keys=True)) for o in self.model["segments"] + self.model["audio"]]
        r = fn(*args)
        for o, j in before:
            if (_has(self.model["segments"], o) or _has(self.model["audio"], o)) and json.dumps(o, sort_keys=True) != j:
                o["edited"] = True
        self.derive()
        # what the drag left without source audio is silence, not the reference audio (as a gap in an editor)
        opened = [(max(a, p0), min(b, p1)) for a, b in covered for p0, p1 in self.gaps(self.d["audio"])]
        opened = [(a, b) for a, b in opened if b - a > 1e-6]
        if isinstance(r, Item) and r.kind == "gap":  # (a reference audio clip moved there: it plays, not silence)
            opened = [x for a, b in opened for x in ((a, min(b, r.a)), (max(a, r.b), b)) if x[1] - x[0] > 1e-6]
        if opened and self.drag_leaves_silence:
            for a, b in opened:
                self.blank_add(a, b)
            self.derive()
        return r

    def end_drag(self, base: str) -> None:
        if self.snapshot() != base:
            self.undo_stack.append(base)
            self.redo_stack = []
            self.derive()

    # --- moving items --------------------------------------------------------------------------------------

    def shift_items(self, row: str, idx, dt: float) -> None:
        """Items moved by dt (their place and what plays in them; the picture by whole frames)."""
        if row == "picture":
            k = jround(dt * self.fps)
            for s in [self.model["segments"][i] for i in idx]:
                s["offset_frames"] += k
        else:
            for x in self.objs(row, idx):
                x["start"] += dt
                x["end"] += dt
                x["A"] += dt

    def overwrite(self, row: str, keep: list, a: float, b: float) -> None:
        """What is moved over another item covers it, as in Premiere: the other one is cut back, split or gone."""
        M, fps = self.model, self.fps
        if row == "picture":
            n0, n1, r = jround(a * fps), jround(b * fps) - 1, self.ratio

            def a_of(s, n):
                return jround((n - s["offset_frames"]) / r)

            for s in list(M["segments"]):
                if _has(keep, s):
                    continue
                s0, s1 = self.n(s, s["a0"]), self.n(s, s["a1"])
                if s1 < n0 or s0 > n1:
                    continue
                if s0 >= n0 and s1 <= n1:
                    _remove(M["segments"], s)
                    continue
                if s0 < n0 and s1 > n1:
                    right = copy.deepcopy(s)
                    a0 = a_of(right, n1 + 1)
                    while self.n(right, a0) <= n1:
                        a0 += 1
                    right["a0"] = min(right["a1"], a0)
                    right["edited"] = True
                    M["segments"].append(right)
                    a1 = a_of(s, n0 - 1)
                    while self.n(s, a1) >= n0:
                        a1 -= 1
                    s["a1"] = max(s["a0"], a1)
                    self._split_marks(s, right, "picture")
                    continue
                if s0 < n0:
                    a1 = a_of(s, n0 - 1)
                    while self.n(s, a1) >= n0:
                        a1 -= 1
                    s["a1"] = max(s["a0"], a1)
                else:
                    a0 = a_of(s, n1 + 1)
                    while self.n(s, a0) <= n1:
                        a0 += 1
                    s["a0"] = min(s["a1"], a0)
        else:
            for x in list(M["audio"]):
                if _has(keep, x) or x["end"] <= a + 1e-9 or x["start"] >= b - 1e-9:
                    continue
                if x["start"] >= a - 1e-9 and x["end"] <= b + 1e-9:
                    _remove(M["audio"], x)
                    continue
                if x["start"] < a and x["end"] > b:
                    right = {**x, "start": b, "cut": True, "edited": True}
                    M["audio"].append(right)
                    x["end"] = a
                    self._split_marks(x, right, "source")
                    continue
                if x["start"] < a:
                    x["end"] = a
                else:
                    x["start"] = b
                    x["cut"] = True

    def clamp_film(self, row: str) -> None:
        """Nothing beyond the end of the film (after a ripple)."""
        M = self.model
        if row == "picture":
            last = self.reference_frames - 1
            for s in list(M["segments"]):
                if self.n(s, s["a0"]) > last:
                    _remove(M["segments"], s)
                    continue
                while s["a1"] > s["a0"] and self.n(s, s["a1"]) > last:
                    s["a1"] -= 1
        else:
            for x in list(M["audio"]):
                if x["start"] >= self.duration - 1e-6:
                    _remove(M["audio"], x)
                elif x["end"] > self.duration:
                    x["end"] = self.duration

    def move(self, idx: dict, dt: float) -> list:
        """Items of one or both tracks moved by the same time (the picture by whole frames, the audio to the
        sample), covering what they land on; ``idx`` = {"picture": [...], "source": [...]} at the start of
        the move. Returns the moved items as selections. (The editor restores the model to how it was at the
        start of the drag and moves again on each mouse move: give ``dt`` from that start.)"""
        rows = [r for r in ("picture", "source") if idx.get(r)]
        spans = {r: [self.span(r, i) for i in idx[r]] for r in rows}
        allspans = [s for r in rows for s in spans[r]]
        s0, s1 = min(s[0] for s in allspans), max(s[1] for s in allspans)

        def clamp(v):
            return max(-s0, min(self.duration - s1, v))

        dt = clamp(dt)
        dt = jround(dt * self.fps) / self.fps if "picture" in rows else self.unit_round(dt)
        dt = clamp(dt)
        moved = []
        for r in rows:
            objs = self.objs(r, idx[r])
            for i in idx[r]:
                moved.append(Item("segment", self.model["segments"][i]) if r == "picture" else Item("clip", self.groups[i]["frags"][0]))
            self.shift_items(r, idx[r], dt)
            for a, b in spans[r]:
                self.overwrite(r, objs, a + dt, b + dt)
        if len(moved) > 1:
            self.msel = moved
        self.sel = moved[-1] if moved else None
        return moved

    def snap_move(self, dt: float, spans: list, excl: dict, snap: bool, px_per_s: float, near_px: float = 8.0,
                  points: tuple = ()) -> float:  # fmt: skip
        """A move snaps one of the edges of what moves (or one of its clip markers, ``points``) to the cuts, the
        playhead or the markers."""
        if not snap:
            return dt
        cands = [self.pos] + [m["t"] for m in self.model["markers"]]
        for i, (a, b, *_r) in enumerate(self.d["segments"]):
            if i not in excl.get("picture", []):
                cands += [a, b]
        for i, (a, b, *_r) in enumerate(self.d["audio"]):
            if i not in excl.get("source", []):
                cands += [a, b]
        best = None
        for e in [e for a, b in spans for e in (a, b)] + list(points):
            for c in cands:
                dd = abs((e + dt - c) * px_per_s)
                if dd <= near_px and (best is None or dd < best[0]):
                    best = (dd, c - e)
        return best[1] if best else dt

    def slip(self, row: str, i: int, dt: float) -> float:
        """The tool Y: what plays in the item moves, the item stays; returns how far it went (s)."""
        if row == "picture":
            s, r = self.model["segments"][i], self.ratio
            k = jround(dt * self.fps / r)
            k = max(s["a1"] - (self.source_frames - 1), min(s["a0"], k))
            s["a0"] -= k
            s["a1"] -= k
            s["offset_frames"] += k * r
            self.sel = Item("segment", s)
            return k * r / self.fps
        dt = self.unit_round(dt)
        for f in self.groups[i]["frags"]:
            f["A"] += dt
        self.sel = Item("clip", self.groups[i]["frags"][0])
        return dt

    def fade_to(self, i: int, side: str, t: float, at_edge: bool):
        """Dragging a fade handle of clip i to time t; at_edge: back at the clip's edge, no fade.
        Returns the fade (ms) or None."""
        G = self.groups[i]
        a, b = G["frags"][0]["start"], G["frags"][-1]["end"]
        ms = jround((t - a if side == "in" else b - t) * 100) * 10
        x = G["frags"][0 if side == "in" else -1]
        ms = max(0, min(self._fade_room(G, side), ms))
        k = "fade_" + side
        if at_edge:
            x.pop(k, None)
            x.pop(k + "_curve", None)
        else:
            x[k] = ms
        self.sel = Item("clip", G["frags"][0])
        return None if at_edge else ms

    def ripple_trim(self, side: str, row: str):
        """Q / W: the start or the end of the item under the playhead to the playhead, the rest of the track
        following."""
        items, f = (self.d["segments"] if row == "picture" else self.d["audio"]), 0.5 / self.fps
        t = jround(self.pos * self.fps) / self.fps
        i = next((k for k, (a, b, *_r) in enumerate(items) if a < t - f and t < b - f), -1)
        if i < 0:
            return "The playhead is not inside a clip of that track."
        a = items[i][0]

        def run():
            self.ripple(row, i, side, t)
            self.derive()
            self.sel = Item("segment" if row == "picture" else "clip", self._obj_at(row, i, "start"))

        r = self.do(run)
        if r is None and side == "start":
            self.pos = a
        return r

    def cuts(self, picture: bool = True, source: bool = True) -> list:
        """The edit points of the active tracks (↑ / ↓), and always the start and the last frame of the film."""
        c = {0.0, max(0.0, self.duration - 1 / self.fps)}
        if picture:
            for a, b, *_r in self.d["segments"]:
                c.update((a, b))
        if source:
            for a, b, *_r in self.d["audio"]:
                c.update((a, b))
            for a, b in self.model["blanks"]:
                c.update((a, b))
        return sorted(c)

    # --- edges -------------------------------------------------------------------------------------------

    def move_edge_only(self, track: str, side: str, obj: dict, t: float, roll_ok: bool = True) -> dict:
        """An edge of a segment or a clip to time t; with roll_ok, the neighbour touching it moves with it
        (rolling edit). Returns the piece that now holds the edge."""
        fps, M = self.fps, self.model
        if track == "picture":
            s = obj
            i = _index(M["segments"], s)
            prev = M["segments"][i - 1] if i > 0 else None
            nxt = M["segments"][i + 1] if i + 1 < len(M["segments"]) else None
            r = self.ratio

            def a_of(seg, n):
                return jround((n - seg["offset_frames"]) / r)

            if side == "start":
                roll = roll_ok and prev is not None and self.n(prev, prev["a1"]) + 1 == self.n(s, s["a0"])
                a = a_of(s, jround(t * fps))
                lo = self.n(prev, prev["a0"]) if roll else (self.n(prev, prev["a1"]) if prev else -1)
                while self.n(s, a) <= lo:
                    a += 1
                a = max(0, min(s["a1"], a))
                s["a0"] = a
                if roll:
                    b = a_of(prev, self.n(s, a) - 1)
                    while self.n(prev, b) >= self.n(s, a):
                        b -= 1
                    prev["a1"] = max(prev["a0"], b)
            else:
                roll = roll_ok and nxt is not None and self.n(s, s["a1"]) + 1 == self.n(nxt, nxt["a0"])
                a = a_of(s, jround(t * fps) - 1)
                hi = self.n(nxt, nxt["a1"]) if roll else (self.n(nxt, nxt["a0"]) if nxt else self.reference_frames)
                while self.n(s, a) >= hi:
                    a -= 1
                a = min(self.source_frames - 1, max(s["a0"], a))
                s["a1"] = a
                if roll:
                    b = a_of(nxt, self.n(s, a) + 1)
                    while self.n(nxt, b) <= self.n(s, a):
                        b += 1
                    nxt["a0"] = min(nxt["a1"], b)
            return obj
        gi = self.group_index(obj)
        G = self.groups[gi]
        P = self.groups[gi - 1] if gi > 0 else None
        N = self.groups[gi + 1] if gi + 1 < len(self.groups) else None
        f = 1 / fps

        def first(X):
            return X["frags"][0]

        def last(X):
            return X["frags"][-1]

        def set_start(X, v):
            cut = first(X).get("cut")
            for x in list(X["frags"]):
                if x["end"] <= v + 1e-9 and x is not last(X):
                    _remove(M["audio"], x)
            y = next((x for x in X["frags"] if _has(M["audio"], x) and x["end"] > v + 1e-9), last(X))
            y["start"] = v
            if cut:
                y["cut"] = True
            return y

        def set_end(X, v):
            for x in list(X["frags"]):
                if x["start"] >= v - 1e-9 and x is not first(X):
                    _remove(M["audio"], x)
            y = next((x for x in reversed(X["frags"]) if _has(M["audio"], x) and x["start"] < v - 1e-9), first(X))
            y["end"] = v
            return y

        if side == "start":
            roll = roll_ok and P is not None and abs(last(P)["end"] - first(G)["start"]) < 1e-6
            v = max(first(P)["start"] + f if roll else (last(P)["end"] if P else 0), min(last(G)["end"] - f, t))
            out = set_start(G, v)
            if roll:
                set_end(P, v)
        else:
            roll = roll_ok and N is not None and abs(first(N)["start"] - last(G)["end"]) < 1e-6
            v = min(last(N)["end"] - f if roll else (first(N)["start"] if N else self.duration), max(first(G)["start"] + f, t))
            out = set_end(G, v)
            if roll:
                set_start(N, v)
        return out

    def _obj_at(self, row: str, i: int, side: str):
        if row == "picture":
            return self.model["segments"][i]
        frags = self.groups[i]["frags"]
        return frags[-1] if side == "end" else frags[0]

    def picture_only_cuts(self, a: float, b: float) -> list:
        """The cuts of the picture (between two segments in a row: the middle of the frames between them) that
        fall inside the audio clip a..b: there the picture changes and the sound goes on as it was (the text over
        the clip, mouse._picture_only_tip)."""
        segs = sorted(self.d["segments"], key=lambda s: s[0])
        f = 1 / self.fps
        return [(s0[1] + s1[0]) / 2 for s0, s1 in zip(segs, segs[1:]) if a + f / 2 < (s0[1] + s1[0]) / 2 < b - f / 2]

    def unit_round(self, dt: float) -> float:
        """A move of the audio rounded to its unit: a sample in the audio units (sample_units), a frame otherwise."""
        return jround(dt * SAMPLE_RATE) / SAMPLE_RATE if self.sample_units else jround(dt * self.fps) / self.fps

    def snap_time(self, t: float, obj=None, snap: bool = False, px_per_s: float = 1.0, near_px: float = 8.0,
                  sample: bool = False) -> float:  # fmt: skip
        """Where a dragged edge lands: on a cut, the playhead or another edge within ``near_px`` when snapping,
        else on a frame (``sample``, an edge of the audio in audio units: on a sample)."""
        frame = jround(t * SAMPLE_RATE) / SAMPLE_RATE if sample else jround(t * self.fps) / self.fps
        if not snap:
            return frame
        cands = [self.pos]
        for i, (a, b, *_r) in enumerate(self.d["segments"]):
            if self.model["segments"][i] is not obj:
                cands += [a, b]
        for i, (a, b, *_r) in enumerate(self.d["audio"]):
            if not _has(self.groups[i]["frags"], obj):
                cands += [a, b]
        best = None
        for c in cands:
            dd = abs(c - t) * px_per_s
            if dd <= near_px and (best is None or dd < best[0]):
                best = (dd, c)
        return best[1] if best else frame

    def edge_to(self, row: str, i: int, side: str, t: float, roll: bool = False, ripple: bool = False) -> None:
        """Dragging the edge of item i (row "picture" or "source") to time t: normal, rolling (roll) or
        ripple. The model is restored to the start of the drag before each call."""
        track = "picture" if row == "picture" else "audio"
        if not ripple:
            self.move_edge_only(track, side, self._obj_at(row, i, side), t, roll)
        else:
            self.ripple(row, i, side, t)
        self.derive()
        self.sel = Item("segment" if row == "picture" else "clip", self._obj_at(row, i, "start"))

    def ripple(self, row: str, i: int, side: str, t: float) -> None:
        """A ripple edit: the edge moves and everything after it on the track moves with it."""
        track = "picture" if row == "picture" else "audio"
        span = self.span(row, i)
        later = [j for j in self.items_from(row, span[1]) if j != i]
        if side == "end":
            d = t - span[1]
            if d > 0:
                self.shift_items(row, later, d)
            self.move_edge_only(track, "end", self._obj_at(row, i, "end"), t, False)
            self.derive()
            actual = self.span(row, i)[1] - span[1]
            if abs(actual - max(d, 0)) > 1e-6:
                self.shift_items(row, later, actual - max(d, 0))
        else:
            d = t - span[0]
            if d > 0:
                self.move_edge_only(track, "start", self._obj_at(row, i, "start"), t, False)
                self.derive()
                actual = self.span(row, i)[0] - span[0]
                self.shift_items(row, [i, *later], -actual)
            else:
                self.shift_items(row, [i, *later], -d)
                self.derive()
                self.move_edge_only(track, "start", self._obj_at(row, i, "start"), span[0], False)
        self.clamp_film(row)

    # --- deleting ----------------------------------------------------------------------------------------

    def _row_of(self, sel: Item):
        if sel.kind == "segment" or (sel.kind == "gap" and sel.track == "picture"):
            return "picture"
        if sel.kind == "clip" or (sel.kind == "gap" and sel.track == "audio"):
            return "source"
        return None

    def ripple_delete(self):
        """Shift+Delete: the selection goes and what comes after it on its track moves back."""
        s = self.sel
        if not s:
            return None
        if len(self.sel_list()) > 1:
            return self.multi_remove(True)
        if s.kind == "marker":
            return self.op("remove")
        row, r = self._row_of(s), self.sel_range()
        if not row or not r:
            return None
        later = [j for j in self.items_from(row, r[1]) if self.span(row, j)[0] >= r[0] + 0.5 / self.fps]

        def run():
            self.shift_items(row, later, -(r[1] - r[0]))
            if row == "source":
                d = r[1] - r[0]
                self.blank_remove(r[0], r[1])
                self.model["blanks"] = [[a - d, b - d] if a >= r[1] - 1e-6 else [a, b] for a, b in self.model["blanks"]]
            if s.kind == "segment":
                _remove(self.model["segments"], s.obj)
            elif s.kind == "clip":
                for x in list(self.group(s.obj)["frags"]):
                    _remove(self.model["audio"], x)
            self.sel = None
            self.derive()
            self.clamp_film(row)

        return self.do(run)

    def multi_remove(self, ripple: bool):
        items = self.sel_list()

        def run():
            if not ripple:  # (the ranges with the reference audio: silence)
                for it in items:
                    if it.kind == "gap":
                        self.blank_add(it.a, it.b)
                self.derive()
            for row in ("picture", "source"):
                mine = [it for it in items if it.kind != "gap" and (it.kind == "segment") == (row == "picture")]

                def at(it):
                    i = _index(self.model["segments"], it.obj) if row == "picture" else self.group_index(it.obj)
                    return self.span(row, i)

                mine.sort(key=lambda it: -at(it)[0])
                for it in mine:
                    r = at(it)
                    if ripple:
                        later = [j for j in self.items_from(row, r[1]) if self.span(row, j)[0] >= r[0] + 0.5 / self.fps]
                        self.shift_items(row, later, -(r[1] - r[0]))
                        if row == "source":
                            d = r[1] - r[0]
                            self.blank_remove(r[0], r[1])
                            self.model["blanks"] = [[a - d, b - d] if a >= r[1] - 1e-6 else [a, b]
                                                    for a, b in self.model["blanks"]]  # fmt: skip
                    if row == "picture":
                        _remove(self.model["segments"], it.obj)
                    else:
                        for x in list(self.group(it.obj)["frags"]):
                            _remove(self.model["audio"], x)
                        if not ripple:
                            self.blank_add(r[0], r[1])
                    self.derive()
                if ripple:
                    self.clamp_film(row)
            self.sel, self.msel = None, []

        return self.do(run)

    # --- markers -----------------------------------------------------------------------------------------

    def add_marker(self, t: float, text: str = "", color: str = "") -> dict:
        m = {"t": t}
        if text:
            m["text"] = text
        if color:
            m["color"] = color
        self.do(lambda: self.model["markers"].append(m))
        return m

    MARKER_COLOR = "#f2c94c"

    def clip_marker_t(self, row: str, obj: dict, m: dict) -> float:
        if row in REFS:
            return m["t"]
        return self.n(obj, m["a"]) / self.fps if row == "picture" else m["s"] + obj["A"]

    def marker_t(self, sel: Item) -> float:
        return self.clip_marker_t(sel.clip[0], sel.clip[1], sel.obj) if sel.clip else sel.obj["t"]

    def clip_under(self, sel, t: float):
        """The piece of the selected item under time t, where a marker of it goes: (row, piece) or None."""
        if not sel:
            return None
        f = 0.5 / self.fps
        if sel.kind == "segment":
            s = sel.obj
            return ("picture", s) if self.n(s, s["a0"]) / self.fps - f <= t < (self.n(s, s["a1"]) + 1) / self.fps else None
        if sel.kind == "clip":
            G = self.group(sel.obj)
            x = next((x for x in G["frags"] if x["start"] - f <= t < x["end"]), None) if G else None
            return ("source", x) if x else None
        if sel.kind == "ref":  # (V1, A2: the whole film; found again by its track, also after an undo)
            return (sel.track, self.model["refs"][sel.track]) if 0 <= t < self.duration else None
        return None

    def moving_marks(self, idx: dict) -> list:
        """The times of the clip markers of what a move takes (idx: rows and their items)."""
        objs = [o for r in ("picture", "source") for o in self.objs(r, idx.get(r) or [])]
        return [t for t, _m, _r, x in self.clip_marks() if _has(objs, x)]

    def clip_marks(self) -> list:
        """Every marker of a clip that can be seen (inside its clip): (t, marker, row, piece)."""
        out = []
        for s in self.model["segments"]:
            for m in s.get("markers") or []:
                if s["a0"] <= m["a"] <= s["a1"]:
                    out.append((self.clip_marker_t("picture", s, m), m, "picture", s))
        for x in self.model["audio"]:
            for m in x.get("markers") or []:
                t = self.clip_marker_t("source", x, m)
                if x["start"] - 1e-9 <= t < x["end"]:
                    out.append((t, m, "source", x))
        for row in REFS:
            x = self.model["refs"][row]
            out += [(m["t"], m, row, x) for m in x["markers"]]
        return out

    def all_markers(self) -> list:
        """The markers of the film and of the clips, in time order: (t, selection)."""
        out = [(m["t"], Item("marker", m)) for m in self.model["markers"]]
        out += [(t, Item("marker", m, clip=(row, x))) for t, m, row, x in self.clip_marks()]
        return sorted(out, key=lambda e: e[0])

    def mark(self, t: float) -> Item:
        """M: with a clip selected and the playhead inside it, a marker of the clip (it goes
        with what is seen or heard); else a marker of the film. An existing one there is selected."""
        f = 0.5 / self.fps
        cl = self.clip_under(self.sel, t)
        if cl:
            row, obj = cl
            m = next((x for x in obj.get("markers") or [] if abs(self.clip_marker_t(row, obj, x) - t) < f), None)
            if m is None:
                m = ({"a": jround((jround(t * self.fps) - obj["offset_frames"]) / self.ratio)} if row == "picture"
                     else {"t": t} if row in REFS else {"s": jround((t - obj["A"]) * 1e6) / 1e6})  # fmt: skip
                m.update(text="", color=self.MARKER_COLOR)
                self.do(lambda: obj.setdefault("markers", []).append(m))
            self.sel = Item("marker", m, clip=(row, obj))
            return self.sel
        m = next((x for x in self.model["markers"] if abs(x["t"] - t) < f), None)
        if m is None:
            m = {"t": t, "text": "", "color": self.MARKER_COLOR}
            self.do(lambda: self.model["markers"].append(m))
        self.sel = Item("marker", m)
        return self.sel

    def move_clip_marker(self, row: str, obj: dict, m: dict, t: float) -> None:
        if row in REFS:
            m["t"] = max(0.0, min(self.duration - 1 / self.fps, t))
        elif row == "picture":
            a = jround((jround(t * self.fps) - obj["offset_frames"]) / self.ratio)
            m["a"] = max(obj["a0"], min(obj["a1"], a))
        else:
            m["s"] = jround((max(obj["start"], min(obj["end"] - 1 / self.fps, t)) - obj["A"]) * 1e6) / 1e6

    def fit(self, A: float, deviation: float):
        """Adjust to the waveform: the offset the measurement found, for the whole selected clip."""

        def run():
            for g in self.group(self.sel.obj)["frags"]:
                g["A"] = A + deviation
                g["edited"] = True

        return self.do(run)

    # --- the sync of the source audio: Original (its picture) / Waveform -----------------------------------

    @staticmethod
    def sync_of(frag) -> str | None:
        """How a piece of a source clip is synced: "waveform" (the offset the analysis found by the waveform,
        measured or inherited), "original" (the offset of its picture: the sync the source audio had with the
        source picture), "manual" (moved or slipped in the editor) or None (nothing to choose: only one of
        them, e.g. an analysis without waveform sync, or audio found only by the waveform)."""
        w, p = frag.get("A_wave"), frag.get("A_picture")
        if w is None or p is None:
            return None
        A = frag["A"]
        if abs(A - w) <= 1e-9:
            return "waveform"
        if abs(A - p) <= 1e-9:
            return "original"
        return "manual"

    def sync_state(self) -> str | None:
        """The sync of the whole film (the editor's selector): "waveform", "original", "mixed" (some of each) or
        None (nothing to choose). The clips moved or slipped by hand do not count."""
        some = [g for g in self.model["audio"] if self.sync_of(g) is not None]
        if not some:
            return None
        modes = {self.sync_of(g) for g in some if self.sync_of(g) != "manual" and abs(g["A_wave"] - g["A_picture"]) > 1e-9}
        if not modes:  # (where it can be chosen, both are the same)
            return "waveform"
        return modes.pop() if len(modes) == 1 else "mixed"

    def set_sync(self, mode: str, items=None):
        """The sync of the source audio: "original" (each clip at the offset of its picture) or "waveform" (at
        the one the analysis found by the waveform). items=None: the whole film, but not the clips moved or
        slipped by hand (they keep what was done); with items (selected clips): those, also if moved by hand.
        The clips stay where they are on the timeline: only what plays in them changes. Undoable."""
        key = "A_picture" if mode == "original" else "A_wave"
        if items is None:
            groups = [G for G in self.groups if all(self.sync_of(x) != "manual" for x in G["frags"])]
        else:
            groups = [G for G in (self.group(q.obj) for q in items if q.kind == "clip") if G]

        def run():
            for G in groups:
                for x in G["frags"]:
                    if self.sync_of(x) is None:
                        continue
                    x["A"] = x[key]
                    if items is not None:
                        x["edited"] = True

        return self.do(run)

    # --- saving ------------------------------------------------------------------------------------------

    # --- the forced subtitles (track S1): output/forced_subs ------------------------------------------------

    def forced_ranges(self) -> list:
        """Where the reference audio plays (the A1 ranges without source audio, not left silent), the pieces
        of a reference clip cut by the editor joined again."""
        out = []
        for a, b, blank in self.d.get("a1gaps") or []:
            if blank:
                continue
            if out and abs(out[-1][1] - a) < 1e-6:
                out[-1] = (out[-1][0], b)
            else:
                out.append((a, b))
        return out

    def _forced(self) -> list:
        from ..output import forced_subs

        F, P = self.model.get("forced_subs"), self.forced_parsed
        if not F or not P or not forced_subs.same_origin(P.get("origin"), F.get("origin")):
            return []
        return forced_subs.choose(P["lines"], self.forced_ranges(), F.get("rule"), F.get("edits"), 1.0 / self.fps)

    def forced_line(self, key):
        """The line of S1 of those times (a, b) in the subtitles, as derive left it, or None."""
        if key is None:
            return None
        return next((x for x in self.d.get("forced") or [] if abs(x["a"] - key[0]) < 1e-6 and abs(x["b"] - key[1]) < 1e-6), None)

    def forced_new(self, origin: dict) -> None:
        """The S1 track from those subtitles (or the same track from others: the changes by hand go)."""
        from ..output import forced_subs

        F = self.model.get("forced_subs")
        if F and forced_subs.same_origin(F.get("origin"), origin):
            return
        self.model["forced_subs"] = {"origin": dict(origin), "rule": (F or {}).get("rule") or forced_subs.DEFAULT_RULE,
                                     "edits": []}  # fmt: skip
        self.forced_sel = None

    def forced_rule(self, rule: str) -> None:
        F = self.model.get("forced_subs")
        if F:
            F["rule"] = rule

    def forced_remove(self) -> None:
        self.model.pop("forced_subs", None)
        self.forced_sel = None

    def forced_toggle(self, key, on: bool) -> None:
        """A line kept or left out by hand (what the rule says again: no change by hand)."""
        from ..output import forced_subs

        F, x = self.model.get("forced_subs"), self.forced_line(key)
        if not F or x is None:
            return
        F["edits"] = forced_subs.set_edit(F.get("edits"), x, on=None if bool(on) == x["auto"] else bool(on))

    def forced_edges(self, key, start: float, end: float) -> None:
        """The edges of a line moved by hand (to where the rule leaves them: no change by hand)."""
        from ..output import forced_subs

        F, x = self.model.get("forced_subs"), self.forced_line(key)
        if not F or x is None:
            return
        auto = forced_subs.choose([{k: x[k] for k in ("a", "b", "text", "raw")}], self.forced_ranges(), F.get("rule"),
                                  None, 1.0 / self.fps)[0]  # fmt: skip
        start, end = round(float(start), 3), round(float(end), 3)
        F["edits"] = forced_subs.set_edit(F.get("edits"), x,
                                          start=None if abs(start - auto["start"]) < 1e-6 else start,
                                          end=None if abs(end - auto["end"]) < 1e-6 else end)  # fmt: skip

    def save_payload(self) -> dict:
        """What ui/editing.save_edits takes."""
        M = self.model
        return {"segments": M["segments"], "audio": M["audio"], "markers": M["markers"],
                "gap_gains": M["gap_gains"], "blanks": M["blanks"], "gap_eq": M["gap_eq"],
                "gap_offsets": M.get("gap_offsets") or [], "ref_cuts": M.get("ref_cuts") or [],
                "ref_markers": [{"row": row, **m} for row in REFS for m in M["refs"][row]["markers"]],
                "forced_subs": M.get("forced_subs")}  # fmt: skip
