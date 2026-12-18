"""Retiming of picture subtitles: PGS (Blu-ray, .sup) and VobSub (DVD, .idx + .sub).

Only the times change, never the pictures, so nothing is converted or recognised (no OCR). Each subtitle is
moved, trimmed or dropped with the same rule as the text subtitles (subtitles.retime: the plan of the source
audio).

- PGS: a .sup is a series of display sets (one shows a subtitle, the next one clears it), each made of
  segments with their own time (90 kHz). Every subtitle is written again as a complete display set of its own
  (the window, the palette and the pictures it uses, which in the original may come from earlier sets), at its
  new time, followed by the set that clears it at its new end. A subtitle that is dropped therefore never
  leaves another one without its picture.
- VobSub: the .idx lists the time of each subtitle and where it is in the .sub (MPEG program stream with the
  pictures). How long each one is on screen is written inside it (the delay of its 'stop' command), so it is
  adjusted too when the speed changes or the subtitle is trimmed. The .sub is written again with the same
  pictures in the same order.

The embedded tracks are read with ffmpeg / ffprobe like the text ones (any container), so their times are
measured from the same origin as the text subtitles."""

from __future__ import annotations

import json
import re
import struct
import subprocess
from pathlib import Path

PGS_CODEC, VOBSUB_CODEC = "hdmv_pgs_subtitle", "dvd_subtitle"
BITMAP_SUBS = {PGS_CODEC: "sup", VOBSUB_CODEC: "idx"}  # codec -> extension of the file written
CLOCK = 90000  # ticks per second of PGS and of the MPEG timestamps
LAST_SECONDS = 5.0  # how long the last subtitle lasts when nothing says when it ends


# --- PGS ---------------------------------------------------------------------------------------------------

PDS, ODS, PCS, WDS, END = 0x14, 0x15, 0x16, 0x17, 0x80


def read_sup(data: bytes) -> list:
    """The segments of a .sup: [(pts in s, type, payload)]."""
    out, i = [], 0
    while i + 13 <= len(data):
        if data[i : i + 2] != b"PG":
            raise ValueError(f"not a PGS (.sup) file: no segment at byte {i}")
        pts = struct.unpack(">I", data[i + 2 : i + 6])[0]
        kind, size = data[i + 10], struct.unpack(">H", data[i + 11 : i + 13])[0]
        out.append((pts / CLOCK, kind, data[i + 13 : i + 13 + size]))
        i += 13 + size
    return out


def pgs_events(segments: list) -> list:
    """The subtitles of a PGS: [(start, end, display set)], where the display set is complete by itself:
    {"pcs": payload, "wds": payload, "pds": payload, "ods": [payloads]}. Ends at the next display set."""
    sets, cur = [], None
    for t, kind, payload in segments:
        if kind == PCS:
            cur = {"t": t, "pcs": payload, "seg": []}
        elif cur is None:
            continue
        if kind == END:
            sets.append(cur)
            cur = None
        elif kind != PCS:
            cur["seg"].append((kind, payload))
    windows, palettes, objects, events = b"", {}, {}, []
    for k, ds in enumerate(sets):
        pcs = ds["pcs"]
        if pcs[7] & 0x80:  # epoch start: nothing before it is used any more
            windows, palettes, objects = b"", {}, {}
        building = {}
        for kind, payload in ds["seg"]:
            if kind == WDS:
                windows = payload
            elif kind == PDS:  # a palette may only update some of its entries
                entries = palettes.setdefault(payload[0], {})
                for j in range(2, len(payload) - 4, 5):
                    entries[payload[j]] = payload[j + 1 : j + 5]
            elif kind == ODS:  # a picture may come in several segments (first ... last)
                oid, flags = struct.unpack(">H", payload[:2])[0], payload[3]
                if flags & 0x80:
                    building[oid] = []
                building.setdefault(oid, []).append(payload)
                if flags & 0x40:
                    objects[oid] = building.pop(oid)
        n_obj, palette_id = pcs[10], pcs[9]
        if not n_obj:
            continue  # a set that clears the screen: it only ends the previous subtitle
        ids, j = [], 11
        for _ in range(n_obj):
            ids.append(struct.unpack(">H", pcs[j : j + 2])[0])
            j += 16 if pcs[j + 3] & 0x80 else 8  # cropped objects carry 8 more bytes
        if not windows or any(i not in objects for i in ids):
            continue  # it refers to something never defined (damaged file): it cannot be shown alone
        entries = palettes.get(palette_id, {})
        pds = bytes([palette_id, 0]) + b"".join(bytes([e]) + v for e, v in sorted(entries.items()))
        end = sets[k + 1]["t"] if k + 1 < len(sets) else ds["t"] + LAST_SECONDS
        events.append(
            (
                ds["t"],
                end,
                {"pcs": pcs, "wds": windows, "pds": pds, "ods": [p for i in ids for p in objects[i]]},
            )
        )
    return events


def _segment(t: float, kind: int, payload: bytes) -> bytes:
    pts = round(max(0.0, t) * CLOCK) & 0xFFFFFFFF
    return b"PG" + struct.pack(">IIBH", pts, 0, kind, len(payload)) + payload


def write_sup(events: list) -> bytes:
    """A .sup from [(start, end, display set)] sorted by time: each subtitle as an epoch start with everything it
    uses, and a set that clears it at its end (unless the next one starts there)."""
    out, number = bytearray(), 0
    for k, (start, end, ds) in enumerate(events):
        nxt = events[k + 1][0] if k + 1 < len(events) else None
        if nxt is not None and end > nxt:
            end = nxt
        pcs = bytearray(ds["pcs"])
        pcs[5:7] = struct.pack(">H", number & 0xFFFF)
        pcs[7], pcs[8] = 0x80, 0  # epoch start, no palette-only update
        number += 1
        out += _segment(start, PCS, bytes(pcs)) + _segment(start, WDS, ds["wds"])
        out += _segment(start, PDS, ds["pds"])
        for p in ds["ods"]:
            out += _segment(start, ODS, p)
        out += _segment(start, END, b"")
        if nxt is not None and nxt - end < 0.002:
            continue  # the next subtitle replaces it right there
        clear = bytearray(ds["pcs"][:11])
        clear[5:7] = struct.pack(">H", number & 0xFFFF)
        clear[7], clear[8], clear[10] = 0, 0, 0  # normal, no objects: the screen is cleared
        number += 1
        out += _segment(end, PCS, bytes(clear)) + _segment(end, WDS, ds["wds"]) + _segment(end, END, b"")
    return bytes(out)


def retime_sup(data: bytes, retime) -> tuple:
    """Retimes a .sup: returns (new .sup, count, dropped)."""
    events, dropped = retime(pgs_events(read_sup(data)))
    return write_sup(events), len(events), dropped


def extract_sup(path: Path, n: int) -> bytes:
    """Embedded PGS track n of a video as a .sup (ffmpeg, without decoding)."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:s:{n}", "-c", "copy", "-f", "sup", "-"]
    return subprocess.run(cmd, capture_output=True, check=True).stdout


# --- VobSub ------------------------------------------------------------------------------------------------

PACK = 2048  # size of every pack of the .sub
PACK_HEADER = b"\x00\x00\x01\xba\x44\x00\x04\x00\x04\x01\x01\x89\xc3\xf8"  # MPEG-2 pack header, SCR 0


def spu_commands(spu: bytes):
    """The control sequences of a subtitle picture: [(offset of its delay, delay, commands)]."""
    out, seen = [], set()
    if len(spu) < 4:
        return out
    off = struct.unpack(">H", spu[2:4])[0]
    while off + 4 <= len(spu) and off not in seen:
        seen.add(off)
        delay, nxt = struct.unpack(">HH", spu[off : off + 4])
        cmds, j = [], off + 4
        while j < len(spu):
            c = spu[j]
            cmds.append(c)
            if c == 0xFF:
                break
            j += 1 + {0x03: 2, 0x04: 2, 0x05: 6, 0x06: 4}.get(c, 0)
            if c == 0x07 and j + 1 < len(spu):  # colour changes: its own length
                j += struct.unpack(">H", spu[j : j + 2])[0]
        out.append((off, delay, cmds))
        if nxt == off:
            break
        off = nxt
    return out


def spu_duration(spu: bytes):
    """Seconds on screen (the delay of its 'stop' command), or None if it has none."""
    for _off, delay, cmds in spu_commands(spu):
        if 0x02 in cmds:
            return delay * 1024 / CLOCK
    return None


def spu_scaled(spu: bytes, factor: float) -> bytes:
    """The same picture with the delays of its commands multiplied by factor (its duration with them)."""
    out = bytearray(spu)
    for off, delay, _cmds in spu_commands(spu):
        out[off : off + 2] = struct.pack(">H", max(0, min(0xFFFF, round(delay * factor))))
    return bytes(out)


def _hexdump(text: str) -> bytes:
    """Bytes from the hex dump of ffprobe -show_data."""
    return bytes.fromhex("".join(line[10:49].replace(" ", "") for line in text.splitlines() if line.strip()))


def read_vobsub(path: Path, streams: str = "s") -> tuple:
    """Header (.idx text before the subtitles) and streams [(language, [(time, picture)])] of an embedded
    VobSub track ('s:<n>') or of the streams of an .idx file, read with ffprobe."""
    probe = ["ffprobe", "-v", "error", "-select_streams", streams, "-show_data", "-of", "json"]
    info = json.loads(
        subprocess.run(
            probe + ["-show_streams", "-show_format", str(path)], capture_output=True, check=True
        ).stdout
    )
    origin = float(info.get("format", {}).get("start_time") or 0)  # (like the text ones: from the file start)
    packets = json.loads(
        subprocess.run(
            probe + ["-show_entries", "packet=stream_index,pts_time,data", str(path)],
            capture_output=True,
            check=True,
        ).stdout
    ).get("packets", [])
    header, out = "", []
    for st in info.get("streams", []):
        if st.get("codec_name") != VOBSUB_CODEC:
            continue
        if not header and st.get("extradata"):
            header = _hexdump(st["extradata"]).decode("latin-1", "replace")
        language = (st.get("tags") or {}).get("language", "und")
        items = [
            (float(p["pts_time"]) - origin, _hexdump(p.get("data", "")))
            for p in packets
            if p.get("stream_index") == st["index"] and p.get("pts_time") not in (None, "N/A")
        ]
        out.append((language, sorted(items, key=lambda x: x[0])))
    return header, out


def vobsub_events(items: list) -> list:
    """[(start, end, picture)]: the end from the picture's own duration, or the next one if it has none."""
    events = []
    for k, (t, spu) in enumerate(items):
        dur = spu_duration(spu)
        if dur is None or dur <= 0:
            dur = (items[k + 1][0] - t) if k + 1 < len(items) else LAST_SECONDS
        events.append((t, t + max(dur, 0.04), spu))
    return events


def _pts(t: float) -> bytes:
    v = round(max(0.0, t) * CLOCK) & 0x1FFFFFFFF
    return bytes(
        [
            0x21 | ((v >> 29) & 0x0E),
            (v >> 22) & 0xFF,
            ((v >> 14) & 0xFE) | 1,
            (v >> 7) & 0xFF,
            ((v << 1) & 0xFE) | 1,
        ]
    )


def _packs(t: float, stream: int, spu: bytes) -> bytes:
    """One subtitle picture as 2048-byte packs of an MPEG program stream (private stream 1, substream 0x20+n)."""
    out, pos, first = bytearray(), 0, True
    while first or pos < len(spu):
        head = 5 if first else 0
        room = PACK - len(PACK_HEADER) - 9 - head - 1
        chunk = spu[pos : pos + room]
        pos += len(chunk)
        spare = room - len(chunk)
        stuffing = spare if spare < 6 else 0  # a few bytes: in the header; more: a padding packet after it
        pes = bytes([0x81, 0x80 if first else 0x00, head + stuffing]) + (_pts(t) if first else b"")
        pes += b"\xff" * stuffing + bytes([0x20 + stream]) + chunk
        out += PACK_HEADER + b"\x00\x00\x01\xbd" + struct.pack(">H", len(pes)) + pes
        if spare >= 6:
            out += b"\x00\x00\x01\xbe" + struct.pack(">H", spare - 6) + b"\xff" * (spare - 6)
        first = False
    return bytes(out)


def _idx_time(t: float) -> str:
    ms = round(max(0.0, t) * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}:{ms:03d}"


def _idx_language(language: str) -> str:
    """The .idx names languages with two letters (ISO 639-1)."""
    from .subtitles import LANGUAGES

    language = (language or "").lower()
    if len(language) == 2:
        return language
    two = {v: k for k, v in LANGUAGES.items() if len(k) == 2}
    return two.get(language, language or "und")


def write_vobsub(idx: Path, header: str, streams: list) -> None:
    """Writes idx (and the .sub next to it) from the header and [(language, [(time, picture)])]."""
    keep = [
        line
        for line in header.replace("\r", "").split("\n")
        if line.strip() and not re.match(r"\s*(#|id:|timestamp:|delay:|langidx:)", line, re.I)
    ]
    if not any(line.lower().startswith("size:") for line in keep):
        keep.insert(0, "size: 720x576")  # (no header in the source: the usual DVD one)
    sub, lines = bytearray(), ["# VobSub index file, v7 (do not modify this line!)", *keep, "langidx: 0", ""]
    index = []
    for k, (language, items) in enumerate(streams):
        for t, spu in items:
            index.append((t, k, spu))
    pos_of = {}
    for t, k, spu in sorted(index, key=lambda x: (x[0], x[1])):
        pos_of[(k, t, id(spu))] = len(sub)
        sub += _packs(t, k, spu)
    for k, (language, items) in enumerate(streams):
        lines.append(f"id: {_idx_language(language)}, index: {k}")
        for t, spu in items:
            lines.append(f"timestamp: {_idx_time(t)}, filepos: {pos_of[(k, t, id(spu))]:09x}")
        lines.append("")
    idx.write_text("\n".join(lines), encoding="latin-1", errors="replace")
    idx.with_suffix(".sub").write_bytes(bytes(sub))


def retime_vobsub(header: str, streams: list, retime) -> tuple:
    """Retimes the streams of a VobSub: (new streams, count, dropped). The duration written in each picture
    follows its new length (speed change, trimmed at a cut)."""
    out, count, dropped = [], 0, 0
    for language, items in streams:
        events, d = retime(vobsub_events(items))
        new = []
        for start, end, spu in events:
            old = spu_duration(spu)
            length = end - start - 0.001  # (retime adds 1 ms to the end)
            new.append((start, spu_scaled(spu, length / old) if old else spu))
        out.append((language, new))
        count, dropped = count + len(new), dropped + d
    return out, count, dropped
