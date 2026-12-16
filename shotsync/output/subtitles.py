"""Retiming of text subtitles (SRT, ASS, VTT) from the source timeline to the target timeline."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import list_tracks
from ..video.reader import Video

TEXT_SUBS = {
    "subrip": "srt",
    "srt": "srt",
    "ass": "ass",
    "ssa": "ass",
    "mov_text": "srt",
    "webvtt": "srt",
    "text": "srt",
}


def map_time(t_old: float):
    """Source time -> target time, following the same plan as the audio (so the subtitles go with the source
    audio). None if that moment is not in the target."""
    for sg in state.run.audio_plan:
        t = t_old * state.run.speed + sg.A
        if sg.start <= t < sg.end:
            return t, sg
    return None, None


def retime(events, *_):
    """events: list of (start, end, data) in the source. Returns the events on the target timeline. A
    subtitle that starts or ends in material that is not in the target is trimmed; if it falls completely
    outside, it is dropped."""
    res, discarded = [], 0
    for start, end, data in events:
        dur = max(end - start, 0.04)
        n_start, s_start = map_time(start)
        n_end, s_end = map_time(max(start, end - 0.001))
        if s_start is None and s_end is None:
            inside = [sg for sg in state.run.audio_plan if start <= (sg.start - sg.A) / state.run.speed < end]
            if not inside:
                discarded += 1
                continue
            sg = inside[0]
            n_start, n_end = sg.start, min(sg.end, end * state.run.speed + sg.A)
        elif s_start is None:
            n_start = s_end.start
        elif s_end is None:
            n_end = s_start.end
        elif s_end is not s_start and n_end - n_start > dur * 1.5 + 0.5:
            n_end = s_start.end
        if n_end <= n_start:
            n_end = n_start + 0.04
        res.append((n_start, n_end + 0.001, data))
    res.sort(key=lambda e: e[0])
    return res, discarded


def _time_srt(txt):
    """Seconds from an SRT timestamp."""
    h, m, rest = txt.strip().replace(".", ",").split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def _srt_time(seg):
    """SRT timestamp from seconds."""
    ms = int(round(max(seg, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _time_ass(txt):
    """Seconds from an ASS timestamp."""
    h, m, s = txt.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _ass_time(seg):
    """ASS timestamp from seconds."""
    cs = int(round(max(seg, 0) * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


LANGUAGES = {
    "es": "spa",
    "spa": "spa",
    "esp": "spa",
    "spanish": "spa",
    "lat": "spa",
    "en": "eng",
    "eng": "eng",
    "english": "eng",
    "fr": "fre",
    "fre": "fre",
    "fra": "fre",
    "it": "ita",
    "ita": "ita",
    "de": "ger",
    "ger": "ger",
    "deu": "ger",
    "pt": "por",
    "por": "por",
    "ca": "cat",
    "cat": "cat",
    "eu": "baq",
    "eus": "baq",
    "gl": "glg",
    "glg": "glg",
    "ja": "jpn",
    "jpn": "jpn",
}


def external_sub_info(path: Path):
    """Language and forced flag from the file name: 'film.spa.forced.srt', 'film.en.forced.srt'... It also
    accepts 'file.srt:language[:forced]' in the option itself."""
    text = str(path)
    language, forced = None, None
    m = re.match(r"^(.*\.(?:srt|ass|ssa|vtt))(?::([a-zA-Z]{2,3}))?(?::(forced))?$", text, re.I)
    if m:
        path = Path(m.group(1))
        language = m.group(2)
        forced = bool(m.group(3))
    chunks = [t.lower() for t in re.split(r"[.\s_\-\[\]()]+", path.stem)]
    if not language:
        language = next((LANGUAGES[t] for t in reversed(chunks) if t in LANGUAGES), "und")
    else:
        language = LANGUAGES.get(language.lower(), language.lower())
    if not forced:
        forced = "forced" in chunks
    return path, dict(n="ext", codec="", language=language, title=path.stem, forced=forced, default=False)


def _retime_text(text: str, ext, segments: list, source: Video, target: Video, out: Path):
    """Retimes an SRT or ASS subtitle (as text) and saves it. Returns (count, dropped)."""
    if ext == "srt":
        events = []
        for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
            lines = block.splitlines()
            for k, text_line in enumerate(lines):
                if "-->" in text_line:
                    a, b = text_line.split("-->")
                    events.append((_time_srt(a), _time_srt(b.split()[0]), "\n".join(lines[k + 1 :])))
                    break
        new_items, desc = retime(events, segments, source, target)
        with open(out, "w", encoding="utf-8") as f:
            for k, (a, b, txt) in enumerate(new_items, 1):
                f.write(f"{k}\n{_srt_time(a)} --> {_srt_time(b)}\n{txt}\n\n")
    else:
        header_lines, events = [], []
        for text_line in text.splitlines():
            if text_line.startswith(("Dialogue:", "Comment:")):
                kind, rest = text_line.split(":", 1)
                field_order = rest.split(",", 9)
                events.append((_time_ass(field_order[1]), _time_ass(field_order[2]), (kind, field_order)))
            else:
                header_lines.append(text_line)
        new_items, desc = retime(events, segments, source, target)
        with open(out, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(header_lines).rstrip() + "\n")
            for a, b, (kind, field_order) in new_items:
                field_order = list(field_order)
                field_order[1], field_order[2] = _ass_time(a), _ass_time(b)
                f.write(f"{kind}:{','.join(field_order)}\n")
    return len(new_items), desc


def read_text(path: Path) -> str:
    """Text of a subtitle file, trying UTF-8 first and then the usual ANSI code pages."""
    data = path.read_bytes()
    for encoding_ in ("utf-8-sig", "cp1252", "latin-1"):  # old SRT files are usually ANSI-encoded
        try:
            return data.decode(encoding_)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def sync_subtitles(
    segments: list,
    source: Video,
    target: Video,
    folder: Path,
    base: str,
    internal: bool = True,
    external=(),
    already_synced=(),
    folder_of=None,
):
    """Retimes the source text subtitles (embedded and/or external files) to the target. Returns a list of
    (file, track info); the track info has its id: 's<n>' embedded track n, 'f<n>' the n-th external file,
    't<n>' the n-th file already synced with the target. folder_of(id): the folder where that one is written,
    or None to leave it out (by default: folder, all of them)."""
    done_list = []
    if folder_of is None:
        folder_of = lambda _id: folder  # noqa: E731

    def report(out: Path, p, n, desc) -> None:
        log.info(
            _t("  {0} ({1}{2}): {3} subtitles -> {4}").format(
                p["title"] if p["n"] == "ext" else _t("track {0}").format(p["n"]),
                p["language"],
                _t(", forced") if p["forced"] else "",
                n,
                out.name,
            )
            + (
                _t("  ({0} dropped: they fell in material that is not in the target)").format(desc)
                if desc
                else ""
            )
        )

    for p in (list_tracks(source.path, "s") if internal else []):
        p["id"] = f"s{p['n']}"
        dest = folder_of(p["id"])
        if dest is None:
            continue
        ext = TEXT_SUBS.get(p["codec"])
        name_ = f"{base}.sub{p['n']}.{p['language']}" + (".forced" if p["forced"] else "")
        if not ext:
            log.info(
                _t(
                    "  track {0} ({1}, {2}): bitmap subtitles (PGS/VobSub) cannot be retimed in parts. Convert them to SRT with OCR first (e.g. Subtitle Edit)."
                ).format(p["n"], p["language"], p["codec"])
            )
            continue
        text = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(source.path),
                "-map",
                f"0:s:{p['n']}",
                "-f",
                "ass" if ext == "ass" else "srt",
                "-",
            ],
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8", "replace")
        out = dest / f"{name_}.{ext}"
        n, desc = _retime_text(text, ext, segments, source, target, out)
        report(out, p, n, desc)
        done_list.append((out, p))

    for k, option in enumerate(external, 1):
        path, p = external_sub_info(Path(option))
        p["id"] = f"f{k}"
        dest = folder_of(p["id"])
        if dest is None:
            continue
        if not path.exists():
            log.info(_t("  {0}: does not exist, skipped").format(path))
            continue
        ext = path.suffix.lower().lstrip(".")
        if ext in ("ass", "ssa"):
            text, ext = read_text(path), "ass"
        elif ext == "srt":
            text = read_text(path)
        else:  # .vtt and others: ffmpeg converts them to SRT
            text = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-f", "srt", "-"], capture_output=True, check=True
            ).stdout.decode("utf-8", "replace")
            ext = "srt"
        out = dest / f"{base}.{path.stem}.{ext}"
        n, desc = _retime_text(text, ext, segments, source, target, out)
        report(out, p, n, desc)
        done_list.append((out, p))

    # the ones that already match the target: copied as UTF-8 without touching their timing
    for k, option in enumerate(already_synced, 1):
        path, p = external_sub_info(Path(option))
        p["id"] = f"t{k}"
        dest = folder_of(p["id"])
        if dest is None:
            continue
        if not path.exists():
            log.info(_t("  {0}: does not exist, skipped").format(path))
            continue
        ext = path.suffix.lower().lstrip(".")
        if ext in ("ass", "ssa", "srt"):
            text, ext = read_text(path), ("srt" if ext == "srt" else "ass")
        else:
            text = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-f", "srt", "-"], capture_output=True, check=True
            ).stdout.decode("utf-8", "replace")
            ext = "srt"
        out = dest / f"{base}.{path.stem}.{ext}"
        out.write_text(text, encoding="utf-8-sig" if ext == "ass" else "utf-8")
        log.info(
            _t("  {0} ({1}{2}): already matches the target, added unchanged -> {3}").format(
                path.name, p["language"], _t(", forced") if p["forced"] else "", out.name
            )
        )
        done_list.append((out, p))
    return done_list


def project_subtitles(base: Path, subs) -> list:
    """Copies the synchronised subtitles next to the project, named after the source video:
    <source>.<format>.<language>[.forced].srt (if there are two of the same language: .2, .3...). base:
    the media name without extension (media_base)."""
    import shutil

    done_list, used = [], set()
    for path, p in subs:
        path = Path(path)
        name_ = f"{p.get('language') or 'und'}" + (".forced" if p.get("forced") else "")
        target, k = Path(f"{base}.{name_}{path.suffix}"), 2
        while target in used:
            target, k = Path(f"{base}.{name_}.{k}{path.suffix}"), k + 1
        used.add(target)
        if path.resolve() != target.resolve():
            shutil.copyfile(path, target)
        done_list.append(target)
    return done_list
