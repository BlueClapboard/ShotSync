"""Retiming of subtitles from the source timeline to the reference timeline: text ones (SRT, ASS, VTT) here,
picture ones (PGS, VobSub) in bitmap_subs with the same rule."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .. import state
from ..i18n import _t
from ..log import log
from ..utils import list_tracks
from ..video.reader import Video
from . import bitmap_subs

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
    """Source time -> reference time, following the same plan as the audio (so the subtitles go with the source
    audio). None if that moment is not in the reference."""
    for sg in state.run.audio_plan:
        t = t_old * state.run.speed + sg.A
        if sg.start <= t < sg.end:
            return t, sg
    return None, None


def retime(events, *_):
    """events: list of (start, end, data) in the source. Returns the events on the reference timeline. A
    subtitle that starts or ends in material that is not in the reference is trimmed; if it falls completely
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
    m = re.match(r"^(.*\.(?:srt|ass|ssa|vtt|sup|idx))(?::([a-zA-Z]{2,3}))?(?::(forced))?$", text, re.I)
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


def _retime_text(text: str, ext, segments: list, source: Video, reference: Video, out: Path):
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
        new_items, desc = retime(events, segments, source, reference)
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
        new_items, desc = retime(events, segments, source, reference)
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


def _retime_bitmap(kind: str, get, out: Path) -> tuple:
    """Retimes a picture subtitle ('sup' or 'idx') read by get() and writes it to out (and the .sub next to
    an .idx). Returns (count, dropped)."""
    if kind == "sup":
        data, n, dropped = bitmap_subs.retime_sup(get(), retime)
        out.write_bytes(data)
        return n, dropped
    header, streams = get()
    streams, n, dropped = bitmap_subs.retime_vobsub(header, streams, retime)
    bitmap_subs.write_vobsub(out, header, streams)
    return n, dropped


def _copy_bitmap(path: Path, out: Path) -> None:
    """A picture subtitle that already matches the reference, copied as it is (an .idx with its .sub)."""
    import shutil

    shutil.copyfile(path, out)
    if path.suffix.lower() == ".idx":
        shutil.copyfile(path.with_suffix(".sub"), out.with_suffix(".sub"))


def sync_subtitles(
    segments: list,
    source: Video,
    reference: Video,
    folder: Path,
    base: str,
    internal: bool = True,
    external=(),
    already_synced=(),
    folder_of=None,
):
    """Retimes the source subtitles, text or picture (embedded and/or external files) to the reference. Returns a list of
    (file, track info); the track info has its id: 's<n>' embedded track n, 'f<n>' the n-th external file,
    't<n>' the n-th file already synced with the reference. folder_of(id): the folder where that one is written,
    or None to leave it out (by default: folder, all of them)."""
    done_list, used = [], set()
    if folder_of is None:
        folder_of = lambda _id: folder  # noqa: E731

    def unique(out: Path) -> Path:
        """The name, or with .2, .3... before its extension if another subtitle of this run already has it
        (two external files called the same in different folders): none is written over another."""
        stem, k = out.with_suffix(""), 2
        while out.resolve() in used:
            out = stem.with_name(f"{stem.name}.{k}{out.suffix}")
            k += 1
        used.add(out.resolve())
        return out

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
                _t("  ({0} dropped: they fell in material that is not in the reference)").format(desc)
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
        kind = bitmap_subs.BITMAP_SUBS.get(p["codec"])
        if kind:  # picture subtitles (PGS, VobSub): only their times change
            out = unique(dest / f"{name_}.{kind}")
            if kind == "sup":
                get = lambda n=p["n"]: bitmap_subs.extract_sup(source.path, n)  # noqa: E731
            else:
                get = lambda n=p["n"]: bitmap_subs.read_vobsub(source.path, f"s:{n}")  # noqa: E731
            n, desc = _retime_bitmap(kind, get, out)
            report(out, p, n, desc)
            done_list.append((out, p))
            continue
        if not ext:
            log.info(
                _t("  track {0} ({1}, {2}): this kind of subtitles cannot be retimed, skipped").format(
                    p["n"], p["language"], p["codec"]
                )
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
        out = unique(dest / f"{name_}.{ext}")
        n, desc = _retime_text(text, ext, segments, source, reference, out)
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
        if ext in ("sup", "idx"):  # picture subtitles: only their times change
            if ext == "idx" and not path.with_suffix(".sub").exists():
                log.info(_t("  {0}: its .sub (the pictures) is not next to it, skipped").format(path))
                continue
            out = unique(dest / f"{base}.{path.stem}.{ext}")
            if ext == "sup":
                get = lambda path=path: path.read_bytes()  # noqa: E731
            else:
                get = lambda path=path: bitmap_subs.read_vobsub(path)  # noqa: E731
            n, desc = _retime_bitmap(ext, get, out)
            report(out, p, n, desc)
            done_list.append((out, p))
            continue
        if ext in ("ass", "ssa"):
            text, ext = read_text(path), "ass"
        elif ext == "srt":
            text = read_text(path)
        else:  # .vtt and others: ffmpeg converts them to SRT
            text = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-f", "srt", "-"], capture_output=True, check=True
            ).stdout.decode("utf-8", "replace")
            ext = "srt"
        out = unique(dest / f"{base}.{path.stem}.{ext}")
        n, desc = _retime_text(text, ext, segments, source, reference, out)
        report(out, p, n, desc)
        done_list.append((out, p))

    # the ones that already match the reference: copied as UTF-8 without touching their timing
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
        if ext in ("sup", "idx"):
            if ext == "idx" and not path.with_suffix(".sub").exists():
                log.info(_t("  {0}: its .sub (the pictures) is not next to it, skipped").format(path))
                continue
            out = unique(dest / f"{base}.{path.stem}.{ext}")
            _copy_bitmap(path, out)
            log.info(
                _t("  {0} ({1}{2}): already matches the reference, added unchanged -> {3}").format(
                    path.name, p["language"], _t(", forced") if p["forced"] else "", out.name
                )
            )
            done_list.append((out, p))
            continue
        if ext in ("ass", "ssa", "srt"):
            text, ext = read_text(path), ("srt" if ext == "srt" else "ass")
        else:
            text = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(path), "-f", "srt", "-"], capture_output=True, check=True
            ).stdout.decode("utf-8", "replace")
            ext = "srt"
        out = unique(dest / f"{base}.{path.stem}.{ext}")
        out.write_text(text, encoding="utf-8-sig" if ext == "ass" else "utf-8")
        log.info(
            _t("  {0} ({1}{2}): already matches the reference, added unchanged -> {3}").format(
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
        if path.suffix.lower() in (".sup", ".idx"):
            log.info(_t("  {0}: picture subtitles are not added to the project (editors do not import them)").format(path.name))
            continue
        name_ = f"{p.get('language') or 'und'}" + (".forced" if p.get("forced") else "")
        reference, k = Path(f"{base}.{name_}{path.suffix}"), 2
        while reference in used:
            reference, k = Path(f"{base}.{name_}.{k}{path.suffix}"), k + 1
        used.add(reference)
        if path.resolve() != reference.resolve():
            shutil.copyfile(path, reference)
        done_list.append(reference)
    return done_list
