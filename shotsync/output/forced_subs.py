"""Forced subtitles: of complete subtitles timed to the reference (one of its embedded tracks, or an external file
of the uncut version), only the lines where the reference audio plays, that is, the ranges without source audio
(scenes missing in the source: cut or censored). The editor's S1 track and the export both use this module, so the
file exported is what the track shows.

The analysis keeps only the recipe, ``forced_subs``: where the lines come from (``origin``), the rule for the lines
on the edge of a range (``rule``) and what was changed by hand in single lines (``edits``). The lines themselves
are read again each time, from the reference or from the file.

    origin: {"kind": "track", "n": 3, "codec": "subrip", "language": "spa", "title": "..."}
            {"kind": "file", "path": "...", "language": "spa"}
    rule:   "trim" (default): a line on the edge of a range is cut at its edge
            "half": it is kept if more than half of it falls in the range
            "touch": it is kept whole if it touches the range
    edits:  [{"a": 12.345, "b": 15.678, "on": false}, {"a": ..., "b": ..., "start": ..., "end": ...}]: by the
            times of the line in the subtitles (s, to the millisecond), kept or left out by hand ("on") and its
            edges moved by hand ("start", "end")
"""

from __future__ import annotations

import bisect
import re
import subprocess
from pathlib import Path

from .subtext import (
    LANGUAGES,
    TEXT_SUBS,
    _ass_time,
    _srt_time,
    ass_lines,
    ass_text,
    external_sub_info,
    read_text,
    srt_lines,
)

RULES = ("trim", "half", "touch")
DEFAULT_RULE = "trim"
KEY = "forced_subs"  # (in the analysis)
SUB_ID = "z1"  # its id among the subtitles of the export (s<n>, f<n>, t<n>: output/subtitles)
TOLERANCE = 0.0015  # s: the times of a line are kept to the millisecond


def text_kind(codec: str):
    """'srt' or 'ass' for subtitles of text, None for picture ones (PGS, VobSub...): those cannot be split into
    lines here."""
    return TEXT_SUBS.get(str(codec or "").lower())


def file_origin(path) -> dict:
    """The origin for an external file, with the language its name gives (or 'und')."""
    path, info = external_sub_info(Path(path))
    return {"kind": "file", "path": str(path), "language": info["language"]}


def track_origin(track: dict) -> dict:
    """The origin for one of the reference's embedded tracks (as ui/data.probe lists them)."""
    return {"kind": "track", "n": int(track["n"]), "codec": track.get("codec") or "",
            "language": track.get("language") or "und", "title": track.get("title") or ""}  # fmt: skip


def same_origin(x, y) -> bool:
    if not x or not y or x.get("kind") != y.get("kind"):
        return False
    if x["kind"] == "track":
        return int(x.get("n", -1)) == int(y.get("n", -2))
    return str(x.get("path")) == str(y.get("path"))


# --- reading the lines -------------------------------------------------------------------------------------


def parse(text: str, kind: str) -> dict:
    """The lines of SRT or ASS text: {"kind", "header" (ASS: the rest of the file), "lines"}; each line
    {"a", "b", "text", "raw"} in time order. The ASS comments are not lines."""
    if kind == "ass":
        header, events = ass_lines(text)
        lines = [{"a": a, "b": b, "text": ass_text(raw[1]), "raw": raw} for a, b, raw in events if raw[0] == "Dialogue"]
    else:
        header = None
        lines = [{"a": a, "b": b, "text": t, "raw": None} for a, b, t in srt_lines(text)]
    lines = [x for x in lines if x["b"] > x["a"]]
    lines.sort(key=lambda x: (x["a"], x["b"]))
    return {"kind": "ass" if kind == "ass" else "srt", "header": header, "lines": lines}


def read_origin(origin: dict, reference) -> dict:
    """The lines of the origin (parse). An embedded track of the reference is read with ffmpeg (all the file is
    gone through: in a big file it takes a while); an external file as it is (VTT and others through ffmpeg).
    ValueError if they are picture subtitles; OSError / CalledProcessError if they cannot be read."""
    if origin["kind"] == "track":
        kind = text_kind(origin.get("codec"))
        if not kind:
            raise ValueError("picture subtitles")
        text = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(reference), "-map", f"0:s:{int(origin['n'])}",
             "-f", "ass" if kind == "ass" else "srt", "-"],
            capture_output=True, check=True,
        ).stdout.decode("utf-8", "replace")  # fmt: skip
        return parse(text, kind)
    path = Path(origin["path"])
    ext = path.suffix.lower().lstrip(".")
    if ext in ("sup", "idx", "sub"):
        raise ValueError("picture subtitles")
    if ext in ("ass", "ssa"):
        return parse(read_text(path), "ass")
    if ext == "srt":
        return parse(read_text(path), "srt")
    text = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "srt", "-"], capture_output=True, check=True
    ).stdout.decode("utf-8", "replace")
    return parse(text, "srt")


# --- where the reference audio plays -------------------------------------------------------------------------


def reference_ranges(audio, blanks, duration: float, shortest: float = 0.0) -> list:
    """The ranges where the reference audio plays: the film [0, duration] without the source audio (audio:
    (start, end) of its pieces on the reference timeline) and without the ranges left silent (blanks). shortest:
    a gap between pieces of source audio not longer than that is no range (as the editor sees them: half a
    frame)."""
    cover = sorted((float(a), float(b)) for a, b in audio if float(b) > float(a))
    out, p = [], 0.0
    for a, b in cover:
        if a - p > shortest:
            out.append((p, min(a, duration)))
        p = max(p, b)
    if duration - p > shortest:
        out.append((p, float(duration)))
    for s0, s1 in sorted((float(a), float(b)) for a, b in blanks or []):
        cut = []
        for a, b in out:
            if s1 <= a or s0 >= b:
                cut.append((a, b))
                continue
            if s0 > a:
                cut.append((a, s0))
            if s1 < b:
                cut.append((s1, b))
        out = cut
    return [(a, b) for a, b in out if b - a > 1e-6]


# --- which lines -------------------------------------------------------------------------------------------


def _pieces(a: float, b: float, ranges, ends=None) -> list:
    """The parts of [a, b) in the ranges (sorted, not overlapping; ends: their ends, to start at the first one
    that ends after a)."""
    k = bisect.bisect_right(ends, a) if ends is not None else 0
    out = []
    for r0, r1 in ranges[k:]:
        if r0 >= b:
            break
        if min(b, r1) - max(a, r0) > 1e-9:
            out.append((max(a, r0), min(b, r1)))
    return out


def _edit_of(line: dict, edits) -> dict | None:
    for e in edits or []:
        if abs(float(e["a"]) - line["a"]) <= TOLERANCE and abs(float(e["b"]) - line["b"]) <= TOLERANCE:
            return e
    return None


def choose(lines, ranges, rule: str = DEFAULT_RULE, edits=None, frame: float = 0.04) -> list:
    """Each line, with what the track shows and the export writes: {"a", "b", "text", "raw" (as parse),
    "start", "end" (its times, cut or moved), "place" ("in": all of it in a range; "edge": partly; "out": none),
    "on" (it is kept), "auto" (what the rule says), "edited" (changed by hand)}. frame: the length of a frame
    (s): a line cut shorter than that is not kept."""
    rule = rule if rule in RULES else DEFAULT_RULE
    ranges = sorted((float(r0), float(r1)) for r0, r1 in ranges)
    ends = [r1 for _r0, r1 in ranges]
    out = []
    for x in lines:
        a, b = x["a"], x["b"]
        pieces = _pieces(a, b, ranges, ends)
        inside = sum(q - p for p, q in pieces)
        start, end = a, b
        if not pieces:
            place, auto = "out", False
        elif inside >= (b - a) - 1e-6:
            place, auto = "in", True
        else:
            place = "edge"
            if rule == "touch":
                auto = True
            elif rule == "half":
                auto = inside > (b - a) / 2
            else:
                start, end = max(pieces, key=lambda p: p[1] - p[0])
                auto = end - start >= frame - 1e-9
        e = _edit_of(x, edits)
        on = auto
        if e is not None:
            if "on" in e:
                on = bool(e["on"])
            if e.get("start") is not None:
                start = float(e["start"])
            if e.get("end") is not None:
                end = float(e["end"])
        out.append({**x, "start": start, "end": max(end, start + 0.001), "place": place, "on": on, "auto": auto,
                    "edited": e is not None})  # fmt: skip
    return out


def set_edit(edits, line: dict, **values) -> list:
    """The edits with those values ("on", "start", "end") for that line; a value None removes it, and an entry
    left without values (the line as the rule leaves it) is removed."""
    keep, found = [], False
    for e in edits or []:
        if abs(float(e["a"]) - line["a"]) <= TOLERANCE and abs(float(e["b"]) - line["b"]) <= TOLERANCE:
            found = True
            e = dict(e)
            for k, v in values.items():
                if v is None:
                    e.pop(k, None)
                else:
                    e[k] = round(float(v), 3) if k in ("start", "end") else bool(v)
            if any(k in e for k in ("on", "start", "end")):
                keep.append(e)
        else:
            keep.append(dict(e))
    if not found:
        e = {"a": round(line["a"], 3), "b": round(line["b"], 3)}
        for k, v in values.items():
            if v is not None:
                e[k] = round(float(v), 3) if k in ("start", "end") else bool(v)
        if len(e) > 2:
            keep.append(e)
    keep.sort(key=lambda e: (float(e["a"]), float(e["b"])))
    return keep


def kept(chosen) -> list:
    return [x for x in chosen if x["on"]]


# --- writing ------------------------------------------------------------------------------------------------


def write(chosen, parsed: dict, out: Path) -> int:
    """Writes the lines kept, in the format of the origin (SRT, or ASS with its header and styles). Returns how
    many."""
    lines = sorted(kept(chosen), key=lambda x: (x["start"], x["end"]))
    out = Path(out)
    if parsed["kind"] == "ass":
        with open(out, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(parsed["header"] or []).rstrip() + "\n")
            for x in lines:
                kind, fields = x["raw"]
                fields = list(fields)
                fields[1], fields[2] = _ass_time(x["start"]), _ass_time(x["end"])
                f.write(f"{kind}:{','.join(fields)}\n")
    else:
        with open(out, "w", encoding="utf-8") as f:
            for k, x in enumerate(lines, 1):
                f.write(f"{k}\n{_srt_time(x['start'])} --> {_srt_time(x['end'])}\n{x['text']}\n\n")
    return len(lines)


def language_of(origin: dict) -> str:
    lang = str(origin.get("language") or "und").lower()
    return LANGUAGES.get(lang, lang)


def file_name(base: str, origin: dict, kind: str) -> str:
    """The name of the file exported: '<base>.ref<n>.<language>.forced.<ext>' for an embedded track of the
    reference; '<base>.<file name>.<language>.forced.<ext>' for an external file (its language and 'forced' not
    repeated when its name has them already). The end, '.<language>.forced.<ext>', is what the players read."""
    lang, ext = language_of(origin), ("ass" if kind == "ass" else "srt")
    if origin["kind"] == "track":
        return f"{base}.ref{int(origin['n'])}.{lang}.forced.{ext}"
    stem = Path(origin["path"]).stem
    chunks = [t.lower() for t in re.split(r"[.\s_\-\[\]()]+", stem) if t]
    if "forced" in chunks:
        stem = re.sub(r"[.\s_\-]*forced$", "", stem, flags=re.I) or stem
        chunks = [t.lower() for t in re.split(r"[.\s_\-\[\]()]+", stem) if t]
    tail = "" if chunks and LANGUAGES.get(chunks[-1], chunks[-1]) == lang else f".{lang}"
    return f"{base}.{stem}{tail}.forced.{ext}"


def unique(path: Path, taken) -> Path:
    """The path, or with .2, .3... before its extension if another file of the same export has it."""
    taken = {Path(p).resolve() for p in taken}
    stem, k, out = Path(path).with_suffix(""), 2, Path(path)
    while out.resolve() in taken:
        out = stem.with_name(f"{stem.name}.{k}{Path(path).suffix}")
        k += 1
    return out


def track_info(origin: dict, count: int) -> dict:
    """The track info of the file exported, as output/subtitles gives it for the others (create_mkv, project)."""
    title = origin.get("title") or (Path(origin["path"]).stem if origin["kind"] == "file" else "")
    return dict(n="ext", id=SUB_ID, codec="", language=language_of(origin), title=title, forced=True, default=False,
                lines=count)  # fmt: skip
