"""End-to-end checks of the ShotSync engines on a synthetic case with a known result.

1) Synthetic case (generate_synthetic.py): it is analysed and compared with the expected result.
2) Assembly of the audio ranges (gaps, continuity, duplicates, overlaps).
3) Channel layout and loudness of the final audio (stereo, duplicated mono, 5.1).

Usage:
    python tests/test_engines.py [SYNTHETIC_FOLDER]     (generated there if it does not exist)
    pytest tests                                       (generated in a temporary folder)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from shotsync.analysis_store import analysis_path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from generate_synthetic import generate  # noqa: E402

from shotsync.audio.extraction import _analyse_mix, audio_info  # noqa: E402
from shotsync.audio.sync import _consensus  # noqa: E402

PROGRAM = ROOT / "shotsync"
# Checks that are known to fail (reported, but they do not make the test run fail).
KNOWN_FAILURES: set = set()


def near(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def run_program(folder: Path, *args: str) -> None:
    subprocess.run([sys.executable, str(PROGRAM), "source.mkv", "reference.mkv", *args], cwd=folder,
                   capture_output=True, check=True)  # fmt: skip


def run_checks(synthetic: Path) -> list:
    """Runs every check. Returns a list of (number, description, ok, detail)."""
    results = []

    def check(n: int, name: str, ok: bool, detail: str = "") -> None:
        results.append((n, name, bool(ok), detail))
        print(f"  [{'OK  ' if ok else 'FAIL'}] {n:>2}. {name}" + (f" - {detail}" if detail else ""))

    # ------------------------------------------------------------------ 1) synthetic case
    print(
        "1) Synthetic case (reference 23.976 fps / source 25 fps PAL, other resolution, colour, noise, EQ and level)"
    )
    analysis = analysis_path(argparse.Namespace(source=synthetic / "source.mkv", reference=synthetic / "reference.mkv"))
    # video engine: with --no-unverified the segments are seen as formed (segments with the same offset are
    # not merged)
    run_program(synthetic, "--analysis-only", "--no-unverified")
    d = json.loads(analysis.read_text(encoding="utf-8"))
    expected = json.loads((synthetic / "expected.json").read_text())
    P = expected["shots"]
    fps = d["reference"]["fps"]
    segments = [(t["reference_start"], t["reference_end"], t) for t in d["segments"]]
    tol = 1.5 / fps

    # P8 has 6 frames fewer in the source: it does not match as a whole shot, but its common part (the first 84
    # frames) is covered frame by frame by the previous segment; its last 6 reference frames do not exist in the
    # source, so the next segment starts at P9. The D/X gap is not covered.
    p8 = P["P8"]
    p8_cut = p8[0] + 84 / fps
    wanted = [(P["P1"][0], P["P3"][1]), (P["P5"][0], p8_cut), (P["P9"][0], P["P9"][1]),
              (P["P10"][0], P["P10"][1]), (P["P12"][0], P["P12"][1])]  # fmt: skip
    found = [(a, b) for a, b, _ in segments]
    match = len(wanted) == len(found) and all(
        near(x[0], y[0], tol) and near(x[1], y[1], tol) for x, y in zip(wanted, found)
    )
    check(17, "new segments when matching shots appear again", match,
          f"expected {[(round(a, 2), round(b, 2)) for a, b in wanted]}, found {[(round(a, 2), round(b, 2)) for a, b in found]}")  # fmt: skip
    check(16, "shot changes that break the match close the segment (D/X)",
          near(found[0][1], P["P3"][1], tol) and near(found[1][0], P["P5"][0], tol))  # fmt: skip
    check(18, "shots recognised with other resolution, colour, contrast, noise and compression",
          all(t["confidence"] >= 0.8 for _, _, t in segments),
          f"confidences {[round(t['confidence'], 2) for _, _, t in segments]}")  # fmt: skip
    check(19, "P8 (6 frames fewer in the source) does not match whole: only its common part, frame by frame "
             "(the segment holds P5, P6, P7 and that part of P8)",
          len(found) > 2 and near(found[1][1], p8_cut, tol) and segments[1][2]["shots"] == 4)  # fmt: skip
    pd_ = P["D"]
    check(20, "a similar shot (X: the same picture panned backwards, same length) is not mistaken for D",
          not any(a < pd_[1] - tol and b > pd_[0] + tol for a, b in found))  # fmt: skip
    jump = segments[3][2]["offset_seconds"] - segments[2][2]["offset_seconds"] if len(segments) > 3 else 0
    check(21, "the match is recovered after an extra shot in the source (Y) and a replaced one (D/X)",
          len(segments) > 3 and near(jump, -70 / fps, 2 / fps),
          f"offset jump {jump:+.3f} s (expected {-70 / fps:+.3f})")  # fmt: skip
    total = d["reference"]["frames"] / fps
    # the rest, with the default behaviour (unverified ranges and merged segments)
    run_program(synthetic, "--analysis-only")
    d = json.loads(analysis.read_text(encoding="utf-8"))
    audio = [(g["start"], g["end"], g) for g in d["audio"]]
    # segments with the same offset are merged across a low-match range, but not across a clearly different
    # picture (D/X and R/P11: replaced shots, edit differences), which stays apart as a replaced range
    replaced = [x for x in d["differences"] if x["kind"] == "replaced"]
    check(17, "by default, segments with the same offset are merged, except across a clearly different picture (D, R)",
          len(d["segments"]) == 5 and len(replaced) == 2, f"{len(d['segments'])} segments, {len(replaced)} replaced ranges")  # fmt: skip

    def audio_at(t: float):
        for a, b, g in audio:
            if a <= t < b:
                return g
        return None

    # D: same length and same offset on both sides, a clearly different picture (X): the picture matches before
    # and after it, and the source audio does not jump across it, so it is the same film (a damaged picture, a
    # different title...): the source audio, unverified (to review). Near its end the source audio of the next
    # segment may start a little earlier (the splice between both, at the quietest point)
    gd = [audio_at(t) for t in np.arange(pd_[0] + 1.5, pd_[1] - 0.05, 0.1)]
    check(4, "a different picture between two that match (D, same offset): the same film, source audio unverified",
          all(g is not None and (g["measured"] == "unverified" or g["visual"]) for g in gd)
          and any(g["measured"] == "unverified" for g in gd), str([g and g["measured"] for g in gd][:5]))  # fmt: skip
    check(5, "repeated music (the D motif plays in the source in P2 and P9): its offset is not used",
          all(g is None or abs(g["A"] - audio_at(P["P3"][0] + 1)["A"]) < 0.002 for g in gd))  # fmt: skip
    check(25, "no false matches from repeated fragments",
          all(g is None or g["measured"] != "waveform" or g["visual"] for g in gd))  # (the segment's own audio: the splice)
    # the source audio covers it all, outside the picture; most of it validated by the waveform (the edge between
    # two extensions may leave a short stretch flagged as unverified, with the same offset)
    p11 = [audio_at(t) for t in np.arange(P["P11"][0] + 0.1, P["P11"][1] - 0.1, 0.25)]
    check(6, "different picture/credits with the same audio (P11/R): source audio validated by the audio only",
          all(g is not None and not g["visual"] and g["measured"] in ("waveform", "unverified") for g in p11)
          and sum(g["measured"] == "waveform" for g in p11) > len(p11) / 2)  # fmt: skip
    check(3, "the video does not match but the audio does", audio_at(P["P11"][0] + 2)["visual"] is False)
    g7 = [g for a, b, g in audio if a < P["P12"][0] and b > P["P10"][0]]
    check(7, "one audio match spans several visual segments (P10 -> R -> P12, same offset)",
          len({round(g["A"], 4) for g in g7}) == 1 and len(g7) >= 2)  # fmt: skip
    a_p8 = audio_at(P["P8"][0] + 1)
    check(8, "partial audio match (trimmed P8): source audio in the common part",
          a_p8 is not None and near(a_p8["A"], audio_at(P["P7"][0] + 1)["A"], 0.002))  # fmt: skip
    check(9, "part of the range validated and the rest not (P8: the common part validated by the audio)",
          audio_at(P["P8"][0] + 1)["measured"] == "waveform")  # fmt: skip
    offsets = sorted({round(g["A"], 3) for _, _, g in audio})
    check(11, "offset changes between matches", len(offsets) >= 3, f"offsets {offsets}")
    # the editor measures a clip as the analysis does (audio.sync.measure_clips): an untouched clip has nothing to
    # fit to the waveform (Fit to the waveform is offered from 0.5 ms)
    from shotsync.ui.editing import audio_match

    groups = []
    for a, b, g in sorted(audio, key=lambda x: x[0]):
        if groups and abs(groups[-1][1] - a) < 1e-6 and abs(groups[-1][2] - g["A"]) < 1e-9:
            groups[-1][1] = b
        else:
            groups.append([a, b, g["A"]])
    devs = []
    for a, b, A in groups:
        r = audio_match(d, str(synthetic / "source.mkv"), str(synthetic / "reference.mkv"), a, b, A)
        if r.get("deviation") is not None:
            devs.append(r["deviation"] * 1000)
    check(34, "the editor's waveform check finds nothing to fit in the clips of the analysis",
          devs and all(abs(v) < 0.5 for v in devs), f"deviations (ms) {[round(v, 2) for v in devs]}")
    # the two syncs of each clip for the editor (Original / Waveform): the waveform one is its offset, the one of
    # its picture is near it; a clip with nothing to measure takes the difference of the previous validated one
    vis = [g for _, _, g in audio if g.get("visual")]
    inh = [g for _, _, g in audio if g.get("inherited")]
    ok_inh = all(abs((g["A"] - g["A_picture"]) - next((p["A"] - p["A_picture"]) for p in reversed(
        [p for _, _, p in audio if p["measured"] == "waveform" and "A_picture" in p and p["start"] < g["start"]]))) < 1e-9
        for g in inh if g["inherited"] == "previous")  # fmt: skip
    check(35, "every clip keeps its waveform offset and its picture one (the editor's Original / Waveform)",
          all(g.get("A_wave") == g["A"] for _, _, g in audio) and vis and
          all("A_picture" in g and abs(g["A"] - g["A_picture"]) < 0.2 for g in vis) and ok_inh,
          f"{len(vis)} clips with picture, {len(inh)} inherited")  # fmt: skip
    a_y = audio_at(P["P10"][0] + 1)["A"]
    check(13, "the previous offset stops applying (extra shot Y) and the new one is validated",
          near(a_y, audio_at(P["P9"][0] + 1)["A"] - 70 / fps, 0.02), f"{a_y * 1000:+.1f} ms")  # fmt: skip
    check(23, "the source ranges are placed by waveform",
          sum(b - a for a, b, g in audio if g["measured"] == "waveform") > 0.75 * sum(b - a for a, b, _ in audio))  # fmt: skip
    check(24, "valid comparison with another level (-6 dB), another EQ (5 kHz low-pass), PAL and another voice",
          all(g["confidence"] >= 5 for _, _, g in audio if g["measured"] == "waveform"))  # fmt: skip
    check(26, "continuity checked along each range (reliability per block/window)",
          all("confidence" in g for _, _, g in audio))  # fmt: skip
    check(
        15,
        "no overlaps in the reference",
        all(audio[i][1] <= audio[i + 1][0] + 1e-6 for i in range(len(audio) - 1)),
    )
    uses = sorted((g["source_start"], g["source_end"]) for _, _, g in audio)
    check(
        15,
        "source audio is not duplicated",
        all(uses[i][1] <= uses[i + 1][0] + 0.6 for i in range(len(uses) - 1)),
    )
    gaps = sum(
        b - a for a, b in zip([0] + [x[1] for x in audio], [x[0] for x in audio] + [total]) if b - a > 1e-3
    )
    # everything has a source, D too (a different picture between two that match: the same film)
    check(14, "complete coverage without gaps (here everything has a source, D too)",
          gaps < 0.1, f"{gaps:.2f} s with the reference audio")  # fmt: skip
    check(1, "video and audio match in P1-P3 (visual segment with its validated audio)",
          audio_at(1)["visual"] and audio_at(1)["measured"] == "waveform")  # fmt: skip
    check(
        2,
        "the video matches and so does the audio (P5-P7)",
        audio_at(P["P6"][0] + 1)["measured"] == "waveform",
    )

    # ------------------------------------------------------------------ 2) audio ranges
    print("\n2) Assembly of the audio ranges")
    offsets_v = [t["offset_seconds"] for t in d["segments"]]
    check(10, "audio is not searched without a matching picture: each audio range has the offset of a segment",
          all(any(abs(g["A"] - x) < 0.5 for x in offsets_v) for g in d["audio"]))  # fmt: skip
    groups = []
    for g in sorted(d["audio"], key=lambda g: g["start"]):
        if groups and abs(g["start"] - groups[-1][1]) < 1e-6 and abs(g["A"] - groups[-1][2]) < 1e-6:
            groups[-1][1] = g["end"]
        else:
            groups.append([g["start"], g["end"], g["A"]])
    # each segment inside a single audio range (two segments with the same offset can share one, when the
    # audio goes on between them: R, other picture with the same audio)
    # (the joins move up to --splice-search, 0.5 s, to a quiet point)
    per_seg = [sum(1 for a, b, _ in groups if a < t["reference_end"] - 0.55 and b > t["reference_start"] + 0.55)
               for t in d["segments"]]  # fmt: skip
    check(15, "a single audio range per visual segment (no gaps or overlaps)",
          all(k == 1 for k in per_seg), f"audio ranges per segment: {per_seg}")  # fmt: skip
    r = _consensus([(c, 1.0 + np.random.default_rng(c).normal(0, 0.002), 6) for c in range(8)]
                   + [(9, 1.37, 6.5), (10, 0.81, 6.2)], 5.0)  # fmt: skip
    check(12, "consensus: isolated different measurements (noise) do not change the offset",
          r is not None and abs(r[0] - 1.0) < 0.005)  # fmt: skip

    # ------------------------------------------------------------------ 3) channels and loudness
    print("\n3) Channels and loudness of the final audio")

    def prepare(folder: Path, source_filter: str | None = None, reference_filter: str | None = None) -> Path:
        folder.mkdir(exist_ok=True)
        for name, flt in (("source", source_filter), ("reference", reference_filter)):
            out = folder / f"{name}.mkv"
            if flt is None:
                if not out.exists():
                    out.symlink_to(synthetic / f"{name}.mkv")
            else:
                language = "spa" if name == "source" else "eng"
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-i", str(synthetic / f"{name}.mkv"), "-filter_complex",
                     f"[0:a]{flt}[a]", "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "flac",
                     "-metadata:s:a:0", f"language={language}", str(out)],
                    check=True,
                )  # fmt: skip
            cache = synthetic / "reference.shotsync" / f"{name}.mkv.signatures.npz"
            (folder / "reference.shotsync").mkdir(exist_ok=True)
            if cache.exists() and not (folder / "reference.shotsync" / cache.name).exists():
                (folder / "reference.shotsync" / cache.name).symlink_to(cache)
        return folder

    real_stereo = "pan=stereo|c0=c2|c1=0.6*c2+0.4*c0,aecho=0.8:0.5:23:0.3"
    # The final track has the source layout; the reference audio is adapted to it in channels and mix.
    configs = [
        (27, "source 5.1, reference 2 channels with duplicated mono", synthetic, 6),
        (28, "real stereo source, reference 2 channels with duplicated mono",
         prepare(synthetic / "c_stereo", real_stereo), 2),
        (29, "real stereo source, reference 5.1",
         prepare(synthetic / "c_51", real_stereo, "pan=5.1|c0=0.5*c0|c1=0.5*c1|c2=c0|c3=0*c0|c4=0.3*c0|c5=0.3*c1"), 2),
    ]  # fmt: skip
    for n, name, folder, wanted_channels in configs:
        out = folder / "final.wav"
        # with --no-unverified, D plays with the reference audio: this tests the source <-> reference transitions
        run_program(folder, "--audio", str(out), "--no-unverified")
        info = audio_info(out, 0)
        mix_src = _analyse_mix(folder / "source.mkv", 0)
        mix_ref = _analyse_mix(folder / "reference.mkv", 0)
        check(n, f"{name}: the whole final track with a single layout (the source one)",
              info[1] == wanted_channels,
              f"{info[1]} channels; source: {mix_src.description}; reference: {mix_ref.description}")  # fmt: skip
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(out), "-f", "f32le", "-ar", "48000", "-"],
                             capture_output=True, check=True).stdout  # fmt: skip
        x = np.frombuffer(raw, np.float32).reshape(-1, info[1]).astype(np.float64)
        peak = float(np.abs(x).max())
        check(32, f"{name}: no clipping", peak < 1.0, f"peak {20 * np.log10(peak + 1e-12):.1f} dBFS")
        mono = x.mean(axis=1)

        def rms(a: float, b: float) -> float:
            y = mono[int(a * 48000) : int(b * 48000)]
            return 20 * np.log10(np.sqrt((y**2).mean()) + 1e-12)

        before, inside, after = (
            rms(pd_[0] - 4, pd_[0] - 0.2),
            rms(pd_[0] + 0.2, pd_[1] - 0.2),
            rms(pd_[1] + 0.2, pd_[1] + 4),
        )
        check(31, f"{name}: consistent loudness between the source ranges and the reference ones",
              max(abs(inside - before), abs(inside - after)) < 4.0,
              f"{before:.1f} / {inside:.1f} / {after:.1f} dB (before / gap with the reference / after)")  # fmt: skip
        rms_c = [20 * np.log10(np.sqrt((x[:, c] ** 2).mean()) + 1e-12) for c in range(info[1])]
        used = [c for c in range(info[1]) if rms_c[c] > -60]
        check(33, f"{name}: the conversion neither cancels phases nor mutes the channels with signal",
              len(used) >= min(2, info[1]) and min(rms_c[c] for c in used) > -40,
              "channels (dB): " + ", ".join(f"{v:.0f}" for v in rms_c))  # fmt: skip
    check(30, "stereo and 5.1 combined in both directions", all(r[2] for r in results if r[0] in (27, 29)))
    return results


def summary(results: list) -> int:
    """Prints the summary. Returns the number of unexpected failures."""
    ok = sum(1 for r in results if r[2])
    unexpected = [r for r in results if not r[2] and r[0] not in KNOWN_FAILURES]
    print(
        f"\n{ok} of {len(results)} checks passed"
        + (f"; unexpected failures: {[r[0] for r in unexpected]}" if unexpected else "")
    )
    return len(unexpected)


def test_engines(tmp_path_factory) -> None:
    """pytest: generates the synthetic case and runs every check."""
    folder = generate(tmp_path_factory.mktemp("synthetic"))
    assert summary(run_checks(folder)) == 0


if __name__ == "__main__":
    synthetic = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "tests" / "synthetic").resolve()
    if not (synthetic / "expected.json").exists():
        print(f"Generating the synthetic case in {synthetic}...")
        generate(synthetic)
    raise SystemExit(1 if summary(run_checks(synthetic)) else 0)
