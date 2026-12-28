"""The plain text of subtitle files: their timestamps, reading them whatever their encoding, the language and
forced flag in a file name, and splitting SRT and ASS into lines. Nothing here reads a video, so the editor and
the forced subtitles (forced_subs) use it as well as the retiming (subtitles)."""

from __future__ import annotations

import re
from pathlib import Path

TEXT_SUBS = {
    "subrip": "srt",
    "srt": "srt",
    "ass": "ass",
    "ssa": "ass",
    "mov_text": "srt",
    "webvtt": "srt",
    "text": "srt",
}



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


def read_text(path: Path) -> str:
    """Text of a subtitle file, trying UTF-8 first and then the usual ANSI code pages."""
    data = path.read_bytes()
    for encoding_ in ("utf-8-sig", "cp1252", "latin-1"):  # old SRT files are usually ANSI-encoded
        try:
            return data.decode(encoding_)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def srt_lines(text: str) -> list:
    """The lines of an SRT: [(start, end, text)] (s), in the order of the file."""
    out = []
    for block in re.split(r"\r?\n\s*\r?\n", text.strip()):
        rows = block.splitlines()
        for k, row in enumerate(rows):
            if "-->" in row:
                a, b = row.split("-->")
                out.append((_time_srt(a), _time_srt(b.split()[0]), "\n".join(rows[k + 1 :])))
                break
    return out


def ass_lines(text: str) -> tuple:
    """The lines of an ASS: (the lines before and between them, as they are; [(start, end, (kind, fields))]),
    the fields of each event split as the retiming splits them (the text is the tenth)."""
    header, events = [], []
    for row in text.splitlines():
        if row.startswith(("Dialogue:", "Comment:")):
            kind, rest = row.split(":", 1)
            fields = rest.split(",", 9)
            events.append((_time_ass(fields[1]), _time_ass(fields[2]), (kind, fields)))
        else:
            header.append(row)
    return header, events


def ass_text(fields) -> str:
    """What an ASS event shows: its text without the override tags, its line breaks as such."""
    t = re.sub(r"\{[^}]*\}", "", fields[9] if len(fields) > 9 else "")
    return t.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ").strip()
