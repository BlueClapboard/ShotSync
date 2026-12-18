"""What the sync bar and the list "To review" show: the model of
the analysis (saved, or growing while the analysis runs, from its @@EVENT lines), the bars of each lane, the
summary and the points to review. Only logic: ui/syncbar.py draws it; tests/test_syncmodel.py checks it
against results recorded before (tests/fixtures)."""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from .i18n import T
from .options import DIFF_KINDS

PHASES = {"read": "Reading the videos…", "video": "Matching the shots…",
          "refine": "Refining the cuts and finding the differences…", "audio": "Measuring the audio…",
          "output": "Writing the outputs…"}  # fmt: skip
# the source audio is validated by the waveform or by the picture (synced picture: its audio is taken as valid)
MEASURED = {"waveform": ("ok", "Source audio, validated by the waveform"), "image": ("ok", "Source audio, validated by the picture"),
            "unverified": ("srcaudio", "Source audio, not validated")}  # fmt: skip
AUDIO_LABEL = {"ok": "Source audio, validated", "srcaudio": "Source audio, not validated", "targetaudio": "Target audio"}


def jround(x: float) -> int:
    return math.floor(x + 0.5)


def js_fixed(x: float, n: int) -> str:
    """x with n decimals: its exact value rounded half up (away from zero), with its sign, as the numbers have
    always been written."""
    d = Decimal(abs(x)).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP)
    out = f"{d:.{n}f}"
    return "-" + out if x < 0 else out


def tc(s, fps=None) -> str:
    """Timecode as the editing applications: h:mm:ss:ff with the nominal frame rate (non-drop); clock time
    while the frame rate is not known."""
    s = max(0.0, s or 0.0)
    if not fps:
        return f"{int(s // 3600)}:{int(s // 60) % 60:02d}:{int(s % 60):02d}"
    nom = jround(fps)
    n = math.floor(s * fps + 1e-6)
    sec, f = n // nom, n % nom
    return f"{sec // 3600}:{(sec // 60) % 60:02d}:{sec % 60:02d}:{f:02d}"


def joined(lst: list) -> list:
    """Touching ranges of the same kind (and the same offset) as one."""
    out = []
    for x in sorted(lst, key=lambda p: p[0]):
        last = out[-1] if out else None
        if last and x[0] - last[1] < 0.01 and x[2] == last[2] and x[3] == last[3]:
            last[1] = max(last[1], x[1])
        else:
            out.append(list(x))
    return out


class SyncModel:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.fps = self.source_fps = None
        self.duration = 0.0
        self.segments, self.provisional, self.refined, self.differences, self.audio = [], [], None, [], []
        self.audio_final = False
        self.cursor = self.phase = self.progress = None
        self.open = None
        self.live = False
        self.markers, self.splices, self.found = [], [], []

    def load(self, j: dict) -> None:
        """A saved analysis (data.analysis_model)."""
        self.reset()
        if j and j.get("ok"):
            self.fps, self.source_fps, self.duration = j["fps"], j["source_fps"], j["duration"]
            self.segments, self.differences, self.audio = j["segments"], j["differences"], j["audio"]
            self.markers, self.splices, self.found = j.get("markers") or [], j.get("splices") or [], j.get("found") or []
            self.audio_final = True

    def apply_event(self, e: dict) -> bool:
        """An @@EVENT line of the running analysis (applyEvent). True when the view goes back to the whole film."""
        k = e.get("kind")
        if k == "start":
            keep = self.live
            self.reset()
            self.live = keep
            self.duration, self.fps, self.source_fps = e.get("duration") or 0.0, e.get("fps") or None, e.get("source_fps") or None
            return True
        if k == "phase":
            self.phase, self.progress = e.get("name"), None
            if e.get("name") == "refine":
                self.cursor = 0
        elif k == "progress":
            self.progress = e
        elif k == "video_position":
            self.cursor, self.open = e.get("at"), e.get("open")
        elif k == "video_segment":
            self.provisional.append(e["segment"])
        elif k == "video_live":
            self.refined, self.cursor = e["segments"], e.get("at")
        elif k == "video":
            self.segments, self.differences, self.provisional, self.refined = e["segments"], e["differences"], [], None
        elif k == "audio":
            self.audio, self.audio_final = e["ranges"], bool(e.get("final"))
        return False

    def tc(self, s) -> str:
        return tc(s, self.fps)

    def known_segments(self) -> list:
        return self.segments if self.segments else (self.refined or self.provisional or [])

    # --- the bars of the two lanes: (class, a, b, tooltip), in drawing order
    def lanes(self):
        D, pic, aud = self.duration, [], []
        if not D:
            return pic, aud
        t = self.tc
        upto = max([self.cursor or 0] + [x[1] for x in self.refined]) if self.refined is not None else None
        if self.refined:
            for a, b, off in self.refined:
                pic.append(("provisional", a, b, f"{t(a)} – {t(b)} · {T('offset')} {js_fixed(off, 3)} s · {T('provisional')}"))
        for a0, b, off in self.provisional:
            a = a0 if upto is None else max(a0, upto)
            if b > a:
                pic.append(("provisional", a, b, f"{t(a0)} – {t(b)} · {T('offset')} {js_fixed(off, 3)} s · {T('provisional')}"))
        if self.live and self.phase == "video" and self.open is not None and (self.cursor or 0) > self.open:
            pic.append(("provisional", self.open, self.cursor, f"{t(self.open)} – {t(self.cursor)} · {T('provisional')}"))
        for a, b, off in self.segments:
            pic.append(("ok", a, b, f"{t(a)} – {t(b)} · {T('offset')} {js_fixed(off, 3)} s"))
        for d in self.differences:
            a, b, kind = d[0], d[1], d[2]
            e = max(b, a + 0.04)
            pic.append(("diff", a, e, f"{t(a)} – {t(e)} · {T(DIFF_KINDS.get(kind, kind))}"))
        for x in self.audio:
            if x[2] == "unverified":
                pic.append(("unverified", x[0], x[1], f"{t(x[0])} – {t(x[1])} · {T('Range not confirmed')}"))
        if self.audio_final or self.audio:
            pos, parts = 0.0, []
            for a, b, m, A in sorted(self.audio, key=lambda x: x[0]):
                if self.audio_final and a - pos > 0.02:
                    parts.append([pos, a, "targetaudio", None])
                parts.append([a, b, MEASURED.get(m, ("ok", m))[0], jround(A * 1000)])
                pos = max(pos, b)
            if self.audio_final and D - pos > 0.02:
                parts.append([pos, D, "targetaudio", None])
            for a, b, cls, A in joined(parts):
                tip = f"{t(a)} – {t(b)} · {T(AUDIO_LABEL.get(cls, cls))}" + ("" if A is None else f" · {T('offset')} {js_fixed(A / 1000, 3)} s")
                aud.append((cls, a, b, tip))
        return pic, aud

    def segment_bars(self) -> list:
        """The "Segments" view: each segment as a numbered block, in both lanes."""
        out = []
        for i, (a, b, off) in enumerate(self.known_segments()):
            out.append(("seg-b" if i % 2 else "seg-a", a, b,
                        f"{T('Segment')} {i + 1} · {self.tc(a)} – {self.tc(b)} · {T('offset')} {js_fixed(off, 3)} s", str(i + 1)))  # fmt: skip
        return out

    def cursor_at(self):
        """Where the running analysis is now (the white line), or None."""
        if not (self.live and self.duration):
            return None
        p = self.progress
        if self.phase == "read" and p:
            return p.get("fraction", 0) * self.duration
        if self.phase in ("video", "refine") and self.cursor is not None:
            return self.cursor
        if self.phase == "audio" and p and p.get("at") is not None:
            return p["at"]
        return None

    def summary(self) -> str:
        D = self.duration
        if D and (self.segments or self.audio):
            covered = sum(x[1] - x[0] for x in self.audio)
            review = sum(x["b"] - x["a"] for x in self.review_items()[0] if x["cls"] != "diff")
            return T("{0} % with source audio · {1} differences · {2} min to review", jround(covered / D * 100), len(self.differences), js_fixed(review / 60, 1))
        return "" if D else T("No analysis yet")

    # --- what to review: a range validated by the picture OR by the waveform is validated and is not listed
    def waveform_over(self, a: float, b: float) -> bool:
        pos = a
        for x0, x1, m, *_ in sorted(self.audio, key=lambda x: x[0]):
            if x1 <= pos + 1e-3:
                continue
            if x0 > pos + 1e-3 or m != "waveform":
                return False
            pos = x1
            if pos >= b - 1e-3:
                return True
        return pos >= b - 1e-3

    def review_items(self):
        items, hidden = [], []
        fps = self.fps or 24
        half = 0.5 / fps

        def dur(s):  # in frames when shorter than a second (0.0 s would look like nothing)
            return T("{0} fr.", max(1, jround(s * fps))) if s < 1 else f"{js_fixed(s, 1)} s"

        for d in self.differences:
            a, b, kind = d[0], d[1], d[2]
            fsrc = d[3] if len(d) > 3 else None
            label = T(DIFF_KINDS.get(kind, kind))
            item = {"a": a, "b": b, "cls": "diff", "type": label, "what": T("{0} s in the target", js_fixed(b - a, 2))}
            small = kind in ("missing_from_source", "extra_in_source") and fsrc is not None and max(b - a, fsrc / fps) <= 0.5 + half
            lo, hi = min(a, b), max(a, b)
            near = [s for s in self.splices if lo - 0.5 - 1 / fps <= s[0] <= hi + 0.5 + 1 / fps]
            audible = any(not s[2] for s in near)
            if small and audible:
                items.append({**item, "cls": "audible", "type": T("Audible splice"),
                              "what": T("{0}: the source audio is spliced at a point that is not silent; listen to it", label)})  # fmt: skip
                continue
            if small and self.waveform_over(lo - 0.02, hi + 0.02):
                hidden.append(item)
                continue
            items.append(item)
        merged = []
        for a, b, m, *_ in sorted(self.audio, key=lambda x: x[0]):
            if m == "waveform":
                continue
            last = merged[-1] if merged else None
            if last and last["m"] == m and a - last["b"] < 0.05:
                last["b"] = b
            else:
                merged.append({"a": a, "b": b, "m": m})
        for x in merged:
            if x["m"] == "unverified":
                items.append({"a": x["a"], "b": x["b"], "cls": "unverified", "type": T("Range not confirmed"),
                              "what": T("Neither the picture nor the audio confirm it; same offset as around it ({0})", dur(x["b"] - x["a"]))})  # fmt: skip
            else:
                hidden.append({"a": x["a"], "b": x["b"], "cls": x["m"], "type": T("Picture only"),
                               "what": T("Synced picture; nothing in common in the audio to measure ({0})", dur(x["b"] - x["a"]))})  # fmt: skip
        for f in self.found:
            a, b = f[0], f[1]
            items.append({"a": a, "b": b, "cls": "found", "type": T("Audio found in its gap"),
                          "what": T("Unused source audio placed here because its waveform matches ({0}); listen to it", dur(b - a))})  # fmt: skip
        return sorted(items, key=lambda x: x["a"]), sorted(hidden, key=lambda x: x["a"])
