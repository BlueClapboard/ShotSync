"""The mkvmerge command of the final MKV: default order (source before reference), and the layout chosen in the
window (--mkv-tracks): order, tracks left out, names, languages and flags."""

from __future__ import annotations

import json

import pytest

from shotsync.errors import ShotSyncError
from shotsync.output.mkv import mkv_command, parse_tracks

REFERENCE = [
    {"id": 0, "type": "video"},
    {"id": 1, "type": "audio"},
    {"id": 2, "type": "audio"},
    {"id": 3, "type": "subtitles"},
    {"id": 4, "type": "buttons"},
]
PA = {"title": "", "language": "spa"}
SUBS = [
    ("/t/a.srt", {"id": "s0", "title": "Castellano", "language": "spa", "default": False, "forced": False}),
    ("/t/b.sup", {"id": "f1", "title": "", "language": "fre", "default": False, "forced": True}),
]


def cmd(layout=()):
    return mkv_command("mkvmerge", "out.mkv", "reference.mkv", REFERENCE, "audio.flac", PA, SUBS, list(layout))


def opt(c, name):
    """The values given to an option, in order."""
    return [c[i + 1] for i, x in enumerate(c) if x == name]


def test_default_order_source_before_reference():
    c = cmd()
    assert opt(c, "--track-order") == ["0:0,1:0,2:0,3:0,0:1,0:2,0:3,0:4"]
    assert "--audio-tracks" not in c and "--subtitle-tracks" not in c  # nothing left out
    assert opt(c, "--default-track-flag")[:2] == ["1:no", "2:no"]  # the reference audio stops being default
    assert "0:Synced source" in opt(c, "--track-name") and "0:spa" in opt(c, "--language")
    assert opt(c, "--sub-charset") == ["0:UTF-8"]  # only the text one


def test_layout_order_names_and_tracks_left_out():
    layout = [
        {"id": "tv0", "name": "Película"},
        {"id": "ta1", "name": "Italiano", "lang": "ita", "default": True},  # (mkvmerge id 2)
        {"id": "sync", "name": "Castellano", "default": False},
        {"id": "f1", "forced": False},
        {"id": "ta0", "on": False},
        {"id": "s0", "on": False},
    ]
    c = cmd(layout)
    assert opt(c, "--audio-tracks") == ["2"]  # the first reference audio (id 1) left out
    order = opt(c, "--track-order")[0].split(",")
    assert order == ["0:0", "0:2", "1:0", "2:0", "0:3", "0:4"]  # the layout first, then the rest by default
    names = opt(c, "--track-name")
    assert "0:Película" in names and "2:Italiano" in names and "0:Castellano" in names
    assert "2:yes" in opt(c, "--default-track-flag") and "0:no" in opt(c, "--default-track-flag")
    assert "/t/a.srt" not in c and "/t/b.sup" in c  # subtitle s0 left out
    assert "0:no" in opt(c, "--forced-display-flag")


def test_no_track_of_a_kind():
    c = cmd([{"id": "ts0", "on": False}])
    assert "--no-subtitles" in c and "0:3" not in opt(c, "--track-order")[0].split(",")


def test_bad_layout_is_an_error():
    with pytest.raises(ShotSyncError):
        parse_tracks("not json")
    with pytest.raises(ShotSyncError):
        parse_tracks(json.dumps([{"name": "x"}]))
    assert parse_tracks(None) == []


# --- the tracks as the window offers them (ui/options.py) -------------------------------------------------


def window_options():
    from shotsync.ui.data import program_options
    from shotsync.ui.options import Options

    o = Options(program_options("en"))
    o.info["source"] = {"audio": [{"n": 0, "codec": "ac3", "channels": 6, "language": "spa", "title": ""}],
                        "sub_tracks": [{"n": 0, "codec": "subrip", "text": True, "language": "spa", "title": "Castellano", "forced": False},
                                       {"n": 1, "codec": "dvd_subtitle", "text": True, "language": "fre", "title": "", "forced": True}]}  # fmt: skip
    o.info["reference"] = {"video": {"codec": "h264", "language": "und", "title": "Film"},
                        "audio": [{"n": 0, "codec": "flac", "channels": 1, "language": "ita", "title": "Italiano"}],
                        "sub_tracks": [{"n": 0, "codec": "hdmv_pgs_subtitle", "language": "eng", "title": "", "forced": False}]}  # fmt: skip
    o.V["source"], o.V["reference"] = "/a.mkv", "/b.mkv"
    o.V["mkv"] = {"on": True, "val": ""}
    return o


def test_window_default_tracks_and_no_option_when_untouched():
    o = window_options()
    assert [it["id"] for it in o.mkv_items()] == ["tv0", "sync", "s0", "s1", "ta0", "ts0"]
    sync = o.mkv_items()[1]
    assert sync["name"] == "Synced source" and sync["lang"] == "spa" and sync["default"]
    assert "--mkv-tracks" not in o.build("export")[0]


def test_window_changes_become_the_option():
    o = window_options()
    o.mkv_move(["tv0", "ta0", "sync", "s1", "s0", "ts0"])
    o.mkv_set("sync", "name", "Castellano")
    o.mkv_set("ta0", "on", False)
    o.mkv_set("s0", "on", False)  # a synced subtitle: also left out of --mkv-subs
    args = o.build("export")[0]
    tracks = json.loads(args[args.index("--mkv-tracks") + 1])
    assert [t["id"] for t in tracks] == ["tv0", "ta0", "sync", "s1", "s0", "ts0"]
    assert tracks[2]["name"] == "Castellano" and tracks[1]["on"] is False and tracks[4]["on"] is False
    assert args[args.index("--mkv-subs") + 1] == "s1"
    o.mkv_reset()
    assert "--mkv-tracks" not in o.build("export")[0] and "--mkv-subs" not in o.build("export")[0]


def test_auto_bitrate_follows_codec_and_channels():
    from shotsync.ui.options import auto_bitrate

    assert auto_bitrate("ac3", 6) == 448 and auto_bitrate("ac3", 2) == 192
    assert auto_bitrate("mp3", 6) == 192  # (MP3: stereo at most)
    assert auto_bitrate("eac3", 8) == 640 and auto_bitrate("flac", 2) is None


def test_audio_format_follows_the_source_until_chosen_by_hand():
    o = window_options()
    a = o.info["source"]["audio"][0]
    a.update(codec="ac3", bitrate=448000)
    o.follow_source_audio()
    assert (o.V["codec_mkv"], o.V["bitrate_mkv"]) == ("ac3", {"on": True, "val": "448k"})
    assert (o.V["codec"], o.V["bitrate"]) == ("ac3", {"on": True, "val": "448k"})
    a.update(codec="flac", bits=24, bitrate=None)
    o.follow_source_audio()
    assert (o.V["codec_mkv"], o.V["bits_mkv"], o.V["bitrate_mkv"]["on"]) == ("flac", "24", False)
    a.update(codec="dts", profile="DTS-HD MA", bitrate=None)  # (DTS-HD: not written again as DTS: WAV 16 bits)
    o.chosen_by_hand("bits")  # the separate audio was chosen by hand: it stays
    o.follow_source_audio()
    assert (o.V["codec_mkv"], o.V["bits_mkv"]) == ("wav", "16")
    assert (o.V["codec"], o.V["bits"]) == ("flac", "24")
    for profile in ("DTS-HD MA + DTS:X", "DTS-HD HRA", "DTS Express", ""):
        a.update(codec="dts", profile=profile, bitrate=1509000)
        o.follow_source_audio()
        assert o.V["codec_mkv"] == "wav", profile
    for profile, kb, expected in (("DTS", 1509000, "1509k"), ("DTS-ES", 1509000, "1509k"), ("DTS 96/24", 754500, "768k")):
        a.update(codec="dts", profile=profile, bitrate=kb)  # the conventional DTS: DTS, at its bitrate
        o.follow_source_audio()
        assert (o.V["codec_mkv"], o.V["bitrate_mkv"]) == ("dts", {"on": True, "val": expected}), profile
    a.update(codec="aac", bitrate=125000)
    o.follow_source_audio()
    assert o.V["bitrate_mkv"]["val"] == "128k"  # (the nearest of the list)
