"""The windows, without a person in front of them (Qt's "offscreen" platform: nothing appears on the screen):
the main window reads a pair of small made-up videos and their analysis, changes language, opens and closes its
windows; the editor opens, shows the frames of both videos, follows the playhead dragged with the mouse, edits,
undoes, plays the edits and saves them in the analysis. The person's own settings are never touched
(SHOTSYNC_SETTINGS: a file in the test's folder)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
pytest.importorskip("av")
if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
    pytest.skip("needs ffmpeg and ffprobe", allow_module_level=True)

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

FT, FS, SECONDS = 24000 / 1001, 24.0, 12  # reference and source frame rates, length


def make_video(path: Path, fps: float, size: str, hue: int, freq: int) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}:duration={SECONDS}",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={SECONDS}",
                    "-vf", f"hue=h={hue}", "-c:v", "libx264", "-g", "24", "-pix_fmt", "yuv420p", "-c:a", "flac",
                    "-ac", "2", "-y", str(path)], check=True)  # fmt: skip


def analysis_json(source: Path, reference: Path) -> dict:
    """An analysis of the pair as the program saves it: two picture segments, two audio clips."""
    nt, ns = round(SECONDS * FT), round(SECONDS * FS)
    segs = []
    for a0, a1, off in ((0, 119, 0.0), (130, ns - 10, 3.0)):
        segs.append({"a0": a0, "a1": a1, "offset_frames": off, "shots": 2, "confidence": 0.9,
                     "source_start": a0 / FS, "source_end": (a1 + 1) / FS, "reference_start": (a0 + off) / FT,
                     "reference_end": (a1 + 1 + off) / FT, "frames": a1 - a0 + 1, "offset_seconds": off / FT,
                     "non_matching_shots": [], "different_length_shots": []})  # fmt: skip
    audio = [{"start": 0.0, "end": 5.0, "A": 0.0, "measured": "waveform", "confidence": 9.0, "visual": True,
              "source_start": 0.0, "source_end": 5.0},
             {"start": 5.6, "end": 11.0, "A": 0.125, "measured": "picture", "confidence": 0.0, "visual": True,
              "source_start": 5.475, "source_end": 10.875}]  # fmt: skip
    video = lambda p, fps, n: {"path": str(p), "name": p.name, "size": p.stat().st_size, "fps": fps, "frames": n, "ivtc": False}  # noqa: E731
    return {"format": "shotsync.analysis", "version": 2, "source": video(source, FS, ns), "reference": video(reference, FT, nt),
            "options": {"source_track": 0, "reference_track": 0, "framing": "auto", "speed": "auto", "ivtc": "auto",
                        "analog": False, "no_audio": False, "splice_max": 0.5, "splice_search": 0.5,
                        "no_unverified": False, "correct_drift": True},
            "speed": 1.0, "audio_speed": 1.0, "ratio": 1.0, "reference_gain": 1.0, "audio_analysed": True,
            "segments": segs, "audio": audio,
            "differences": [{"kind": "missing_from_source", "a0": 120, "a1": 119, "n0": 120, "n1": 132,
                             "frames_src": 0, "frames_ref": 13}],
            "splices": [], "audio_found": [], "markers": [], "gap_gains": []}  # fmt: skip


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ui")
    source, reference = folder / "source.mkv", folder / "reference.mkv"
    make_video(source, FS, "256x144", 90, 440)
    make_video(reference, FT, "320x180", 0, 660)
    from shotsync.analysis_store import analysis_path

    path = analysis_path(argparse.Namespace(source=source, reference=reference))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(analysis_json(source, reference), indent=1), encoding="utf-8")
    return {"source": source, "reference": reference, "analysis": path, "folder": folder}


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    os.environ["SHOTSYNC_SETTINGS"] = str(tmp_path_factory.mktemp("settings") / "settings.ini")
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from shotsync.ui import prefs

    prefs.settings().setValue("cuda/offered", True)  # (the first-time CUDA question would stop the tests)
    prefs.settings().setValue("updates/check", False)  # (the tests never ask GitHub)
    from shotsync.ui import theme

    theme.apply(application)
    yield application


def wait_for(condition, timeout=20.0, what="the condition"):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QTest.qWait(50)
        if condition():
            return
    raise AssertionError(f"timed out waiting for {what}")


@pytest.fixture()
def window(app, pair):
    from shotsync.ui import i18n
    from shotsync.ui.analysis import AnalysisView, read_options
    from shotsync.ui.data import PACKAGE_DIR, console_python

    before = i18n.language()  # given back at the end: the other tests expect the language they had
    i18n.set_language("es")
    w = AnalysisView(read_options("es"), str(PACKAGE_DIR), console_python())
    w.resize(1400, 900)
    w.show()
    for side in ("source", "reference"):
        w.changed(side, str(pair[side]), True)
        w.finished(side)
    wait_for(lambda: len(w.probed) == 2, what="both videos read")
    yield w
    if w.editor is not None:
        w.editor.model.saved = w.editor.model.snapshot()  # (no question about changes not saved)
        w.editor.stop()
    w.close()
    w.deleteLater()
    QTest.qWait(100)
    i18n.set_language(before)


# --- the main window ------------------------------------------------------------------------------------


def test_window_reads_the_videos_and_finds_the_analysis(window):
    assert window.opts.has_analysis
    assert window.model.duration == pytest.approx(round(SECONDS * FT) / FT, abs=0.01)
    assert "24 fps" in window.cards["source"].info.text() and "0:00:12" in window.cards["reference"].info.text()


def test_language_changes_in_place_and_keeps_everything(window):
    from shotsync.ui import i18n

    page = window.stack.widget(0)
    window.set_language("en")
    assert i18n.language() == "en" and window.stack.widget(0) is not page  # (the page made again)
    assert window.opts.V["source"] and window.opts.has_analysis and len(window.probed) == 2
    window.set_language("es")
    assert i18n.language() == "es"


def test_windows_open_and_close(window):
    window.open_advanced()
    assert window.advanced_dlg.isVisible()
    window.advanced_dlg.close_overlay()
    window.open_log()
    assert window.log_dlg.isVisible() and "source.mkv" in window.log_dlg.cmd.toPlainText()
    window.log_dlg.close_overlay()
    window.options_window(next(iter(window.export_cards)))
    assert window.options_dlg.isVisible()
    window.options_dlg.close_overlay()
    assert not window.options_dlg.isVisible()


def test_settings_stay_in_the_test_file(window):
    window.save()
    assert Path(os.environ["SHOTSYNC_SETTINGS"]).is_file()


# --- the editor -----------------------------------------------------------------------------------------


@pytest.fixture()
def editor(window):
    window.open_editor()
    e = window.editor
    assert e is not None and window.stack.currentWidget() is e
    wait_for(lambda: e.player is not None and e.player.picture.reference is not None, what="the first reference frame")
    return e


def test_editor_shows_both_videos(editor):
    pic = editor.player.picture
    assert editor.mode == "pip" and pic.mode == "pip"  # (the view of the pictures the first time)
    wait_for(lambda: pic.source is not None, what="the source frame")
    assert pic.reference.width() == 1280 and not pic.reference.isNull()


def test_dragging_the_playhead_moves_the_pictures(editor):
    tl, pic = editor.timeline, editor.player.picture
    from shotsync.ui.timeline import LABEL, RULER

    y = RULER - 8
    x0, x1 = round(tl.x(1.0)), round(tl.x(8.0))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x0, y))
    first = None
    for x in range(x0, x1, max(1, (x1 - x0) // 10)):
        QTest.mouseMove(tl, QPoint(x, y))
        QTest.qWait(60)
        if first is None and pic.reference is not None:
            first = pic.reference.cacheKey()
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x1, y))
    assert x0 > LABEL
    assert editor.model.pos == pytest.approx(8.0, abs=0.2)
    wait_for(lambda: pic.reference.cacheKey() != first, what="a new frame after dragging")


def test_dragging_past_the_edge_moves_the_view(editor):
    """Dragging the playhead past the right edge: the view moves by itself and the playhead stays at the edge;
    back inside, it stops."""
    from shotsync.ui.timeline import LABEL, RULER

    tl = editor.timeline
    tl.zoom(0.2, 1.0)  # (a short part of the film shown)
    a0, b0 = tl.a, tl.b
    y, right = RULER - 8, LABEL + tl.track_width()
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(round(tl.x((a0 + b0) / 2)), y))
    QTest.mouseMove(tl, QPoint(round(right + 60), y))
    # (however fast the computer is: until the view has gone on, not a fixed time)
    wait_for(lambda: tl.a > a0 + 0.5 and editor.model.pos > b0, timeout=5.0, what="the view going on")
    assert abs(tl.x(editor.model.pos) - right) < 0.05 * tl.track_width()  # (at the edge)
    QTest.mouseMove(tl, QPoint(round(LABEL + tl.track_width() / 2), y))
    a1 = tl.a
    QTest.qWait(300)
    assert tl.a == a1  # (inside again: it stopped)
    QTest.mouseMove(tl, QPoint(round(right + 200), y))  # far past the edge, long enough to reach the end
    wait_for(lambda: tl.b >= editor.model.duration - 1e-6, what="the end of the film")
    QTest.qWait(200)
    assert tl.b <= editor.model.duration + 1e-6  # (it stops at the end of the film)
    assert tl.a <= editor.model.pos <= tl.b  # (and the playhead is seen)
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(round(LABEL + tl.track_width() / 2), y))
    tl.fit()


def test_the_view_of_the_pictures_is_remembered(editor):
    editor._set_mode("wipe")
    assert editor._saved_view()[0] == "wipe" and editor.player.picture.mode == "wipe"
    editor._set_mode("pip")


def test_edit_undo_and_save_in_the_analysis(editor, pair):
    from shotsync.ui.editmodel import Item

    m = editor.model
    before = pair["analysis"].read_text(encoding="utf-8")
    m.sel, m.msel = Item("clip", m.groups[0]["frags"][0]), []
    editor._op("gain", 2)
    assert m.dirty and editor.save_btn.isEnabled()
    m.undo()
    editor._after()
    assert not m.dirty
    m.redo()
    editor._after()
    assert m.dirty
    editor._edited()
    wait_for(lambda: not editor.rebuild.isActive(), what="the player to take the edit")
    assert editor.save()
    after = json.loads(pair["analysis"].read_text(encoding="utf-8"))
    assert after != json.loads(before) and after["audio"][0].get("gain_db") == pytest.approx(2.0)
    original = pair["analysis"].with_name(pair["analysis"].name[: -len(".json")] + ".original.json")
    assert original.is_file() and json.loads(original.read_text(encoding="utf-8")) == json.loads(before)
    pair["analysis"].write_text(before, encoding="utf-8")  # (the next tests start from the analysis as it was)
    original.unlink()


def test_edits_keep_the_same_player_and_picture(editor):
    p = editor.player
    from shotsync.ui.editmodel import Item

    m = editor.model
    m.sel, m.msel = Item("clip", m.groups[1]["frags"][0]), []
    editor._op("gain", -1)
    editor._edited()
    wait_for(lambda: not editor.rebuild.isActive(), what="the player to take the edit")
    assert editor.player is p and p.picture.reference is not None


def test_playing_shows_frames_in_step(editor):
    from PySide6.QtMultimedia import QMediaDevices

    if not QMediaDevices.audioOutputs():
        pytest.skip("no sound card: playing needs one (the clock is the sound)")
    p = editor.player
    editor._seek(2.0)
    editor.toggle()
    try:
        wait_for(lambda: p.shown >= 20, timeout=15, what="frames while playing")
    except AssertionError:
        if p.sink is None or p.sink.processedUSecs() == 0:  # (the clock is the sound: the card never played)
            editor.toggle()
            pytest.skip("the sound card did not play (in use by another program?)")
        raise
    editor.toggle()
    assert p.paused and p.dropped <= p.shown // 2


def test_paused_sound_is_prepared_and_taken_over(editor):
    """Paused, the sound of that point is started in advance; play takes it over (it starts at once)."""
    p = editor.player
    wait_for(lambda: p.peaks_ready, what="the peaks of the raised ranges")
    editor._seek(4.0)
    wait_for(lambda: p.prep is not None and p.prep["key"] == p._sound_key(p.paused_at)
             and not p.prep["holder"]["q"].empty(), what="the prepared sound")  # fmt: skip
    prepared = p.prep["proc"]
    editor.toggle()
    assert p.prep is None and p.procs == [prepared]  # (the same ffmpeg process, not a new one)
    editor.toggle()
    editor._seek(6.0)  # another point: prepared again, the old one discarded
    wait_for(lambda: p.prep is not None and p.prep["proc"] is not prepared, what="the sound prepared again")
    assert prepared.poll() is not None


def test_back_returns_to_the_main_window(editor, window):
    editor.go_back()
    QTest.qWait(100)
    assert window.editor is None and window.stack.currentIndex() == 0



def test_pitch_is_one_choice_for_the_editor_and_the_window(editor, window):
    """The pitch list of the editor and the window's option are the same choice, changed in either."""
    editor.set_keep_pitch(False, emit=True)  # (as if chosen in its list)
    assert window.opts.V["pitch"] == "speed" and editor.player.keep_pitch is False
    window.changed("pitch", "keep", render=True)
    assert editor.pitch_box.currentData() is True and editor.player.keep_pitch is True


def test_eq_match_learns_previews_and_applies(editor):
    """EQ Match: opened from the Effects panel, it learns from a source clip, lets the selected reference range be
    heard with the EQ (and without it, to compare) and keeps it only with Apply (one step to undo)."""
    from shotsync.ui.editmodel import Item

    m, tl = editor.model, editor.timeline
    a, b, _blank = next(g for g in m.d["a1gaps"] if not g[2] and g[0] > 1)
    gap = Item("gap", track="audio", a=a, b=b)
    m.sel, m.msel = None, []
    editor._info()
    assert not editor.effects.eq_btn.isEnabled()  # (only with reference audio clips selected)
    m.sel = gap
    editor._info()
    assert editor.effects.eq_btn.isEnabled()
    editor.effects.eq_btn.click()
    dlg = editor.eq_dialog
    assert dlg is not None and dlg.isVisible() and tl.tool == "range"  # (the Range tool, to mark what to learn from)
    m.sel, m.msel = Item("clip", m.groups[0]["frags"][0]), []  # (the window keeps the clips it was opened with)
    dlg.learn()
    assert editor.eq_learnt is not None and len(editor.eq_learnt) == 121 and dlg.mode == "learn"
    assert [(g.a, g.b) for g in dlg.ranges()] == [(a, b)]
    dlg.refresh()
    wait_for(lambda: dlg.spectra.get((a, b)) is not None, what="the spectrum of the range")
    dlg.amount.setValue(80)
    assert dlg.apply_btn.isEnabled() and "1" in dlg.apply_btn.text()
    pre = editor.eq_preview.get((a, b))
    assert pre and pre["amount"] == 0.8 and editor.player_data()["gap_eq"]  # (heard before Apply)
    dlg.listen.setChecked(False)
    assert editor.eq_preview[(a, b)] == {"off": True}  # (to compare: without it)
    dlg.listen.setChecked(True)
    assert m.gap_eq(gap) is None  # (nothing kept yet)
    dlg.apply()
    e = m.gap_eq(gap)
    assert e and e["amount"] == 0.8 and len(e["curve"]) == 121
    assert dlg.remove_btn.isEnabled() and dlg.remove_btn.property("primary")  # (blue: there is an EQ to remove)
    assert "80 %" in dlg.status.text()
    m.sel = gap
    editor._after()
    assert "80 %" in editor.info.text()
    dlg.close()
    assert editor.eq_preview == {} and tl.tool == "select"  # (the tool there was comes back)
    m.undo()
    editor._after()
    assert m.gap_eq(gap) is None and not m.dirty

def test_the_source_wave_follows_the_polarity(editor):
    """The polarity of the source audio (audio/polarity): its waveform is drawn as it is heard."""
    import numpy as np

    w = editor.timeline.waves["source"]
    w.set_sign(1)
    with w.lock:  # (the test videos have no audio of an analysis: a made-up wave)
        w.mm = np.array([[-10, 20], [-127, 127], [0, 5]], np.int8)
        w.fine = {0: (0.0, np.array([-32768, 3, 32767], np.int16))}
    before = w.mm.copy()
    w.set_sign(-1)
    assert (w.mm[:, 0] == -before[:, 1]).all() and (w.mm[:, 1] == -before[:, 0]).all()
    assert w.fine[0][1].tolist() == [32767, -3, -32767]
    w.set_sign(1)
    assert (w.mm == before).all()
    assert editor.player_data()["polarity_option"] == "auto"


def test_the_automatic_polarity_says_what_was_detected(window):
    """The automatic polarity of the source audio (Advanced) says what the open analysis detected."""
    from PySide6.QtWidgets import QComboBox

    from shotsync.ui.analysis.rows import OptionRow

    def first_text():
        row = OptionRow(window, "source_polarity")
        text = row.findChild(QComboBox).itemText(0)
        row.deleteLater()
        return text

    saved = window.analysis_info
    try:
        window.analysis_info = {**(saved or {}), "ok": True, "source_polarity": -1}
        assert first_text() == "Automática (detectada: invertida)"
        window.analysis_info["source_polarity"] = 1
        assert first_text() == "Automática (detectada: normal)"
        window.analysis_info["source_polarity"] = None
        assert first_text() == "Automática (sin detectar: vuelve a analizar)"
        window.analysis_info = {"ok": False}
        assert first_text() == "Automática (según detecte el análisis)"
    finally:
        window.analysis_info = saved


def test_a_fade_is_selected_and_its_shape_chosen(editor):
    """Clicking a fade selects it; its menu offers the shapes with the one it has ticked; a shape chosen is drawn
    and played (one step to undo)."""
    from PySide6.QtWidgets import QMenu

    from shotsync.ui.editmodel import Item

    m, tl = editor.model, editor.timeline
    m.sel, m.msel = Item("clip", m.groups[0]["frags"][0]), []
    editor._done(m.op("fade", "in", 2000))
    tl.fit()
    f = next(x for x in m.d["xfades"] if x["kind"] == "in")
    r = tl.rows()["source"]
    it = tl.item_at(tl.x((f["t0"] + f["t1"]) / 2), r["y"] + r["h"] - 6)
    assert it is not None and it.kind == "fade" and it.key == "in"
    m.sel = it
    menu = QMenu(editor)
    editor._curve_menu(menu, m.fade_of(it), False)
    ticked = [a.text() for a in menu.actions() if a.isChecked()]
    assert ticked == ["Potencia constante"]
    editor._op("curve", "exp")
    assert m.fade_of(it)["curve"] == "exp"
    editor._after()
    assert "Exponencial" in editor.info.text()
    editor._edited()
    wait_for(lambda: not editor.rebuild.isActive(), what="the player to take the edit")
    m.undo()
    m.undo()
    editor._after()
    assert not m.dirty


def test_the_effects_panel_drops_a_fade_type(editor):
    """A fade type dropped from the Effects panel on a clip gives it a fade of that shape, with the blue mark while
    it is dragged; double-clicking a type changes the selected fade."""
    from PySide6.QtCore import QMimeData, QPointF
    from PySide6.QtGui import QDragMoveEvent, QDropEvent

    from shotsync.ui.timeline.drops import MIME

    m, tl = editor.model, editor.timeline
    assert [b.kind for b in editor.effects.buttons] == ["power", "gain", "exp", "log"]
    tl.fit()
    a, b = m.d["audio"][0][0], m.d["audio"][0][1]
    r = tl.rows()["source"]
    pos = QPointF(tl.x(a + (b - a) * 0.2), r["y"] + r["h"] - 8)
    md = QMimeData()
    md.setData(MIME, b"log")
    tl.dragMoveEvent(QDragMoveEvent(pos.toPoint(), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))
    assert tl.drop_hint and tl.drop_hint["reference"] == ("fade", 0, "in")
    tl.dropEvent(QDropEvent(pos, Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier))
    assert tl.drop_hint is None and m.sel.kind == "fade" and m.fade_of(m.sel)["curve"] == "log"
    editor._shape_to_selection("gain")
    assert m.fade_of(m.sel)["curve"] == "gain"
    m.undo()
    m.undo()
    editor._after()
    assert not m.dirty


def test_the_range_tool_selects_a_fragment_to_learn_from(editor):
    """The Range tool (R): dragging on A2 selects a fragment of audio; EQ Match learns from it; a click clears it."""
    from shotsync.ui.editmodel import Item

    m, tl = editor.model, editor.timeline
    tl.fit()
    a, b, _blank = next(g for g in m.d["a1gaps"] if not g[2] and g[0] > 1)
    m.sel, m.msel = Item("gap", track="audio", a=a, b=b), []
    editor._info()
    editor.effects.eq_btn.click()
    dlg = editor.eq_dialog
    assert tl.tool == "range"
    r = tl.rows()["reference"]
    y = r["y"] + r["h"] / 2
    x0, x1 = round(tl.x(2.0)), round(tl.x(6.0))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x0, int(y)))
    for x in range(x0, x1, max(1, (x1 - x0) // 8)):
        QTest.mouseMove(tl, QPoint(x, int(y)))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x1, int(y)))
    assert tl.range_sel and tl.range_sel[0] == "reference" and tl.range_sel[2] - tl.range_sel[1] > 3
    dlg.learn()
    assert editor.eq_learnt is not None and dlg.learnt_what.startswith("Rango A2")
    QTest.mouseClick(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x0, int(y)))
    assert tl.range_sel is None
    dlg.close()
    assert tl.tool == "select"


def test_track_heights_and_the_timeline_height(editor):
    """As in Premiere: the lower edge of a header changes its track (1:1); a double click on the empty part of a
    header, normal / expanded (Shift: all of its kind); Alt + wheel on the headers, one track, Shift + wheel all
    (Ctrl finer); Shift+= / Shift+-; the handle above only gives the panel room (the tracks do not change), double
    click: as high as its tracks."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent

    from shotsync.ui.editor.widgets import SplitHandle
    from shotsync.ui.timeline.common import LABEL
    from shotsync.ui.timeline.heights import FINE, MIN_H, STEP, default_heights, expanded_heights

    tl = editor.timeline
    tl.reset_heights()
    r = tl.rows()["source"]
    h0, total0 = r["h"], tl.height()
    y = int(r["y"] + r["h"] + 1)
    assert tl.track_edge_at(20, y) == "source"
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(20, y))
    QTest.mouseMove(tl, QPoint(20, y + 60))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(20, y + 60))
    assert tl.rows()["source"]["h"] == h0 + 60 and tl.height() == total0 + 60
    tl.load_heights()  # (kept in the settings)
    assert tl.track_h["source"] == h0 + 60
    tl.set_heights({"picture": 1})
    assert tl.track_h["picture"] == MIN_H["picture"]
    tl.reset_heights()

    def wheel(row, mods, notches=1):
        rr = tl.rows()[row]
        pos = QPointF(30, rr["y"] + rr["h"] / 2)
        ev = QWheelEvent(pos, tl.mapToGlobal(pos), QPoint(), QPoint(0, 120 * notches), Qt.NoButton, mods,
                         Qt.NoScrollPhase, False)  # fmt: skip
        tl.wheelEvent(ev)

    wheel("reference", Qt.AltModifier)
    assert tl.track_h["reference"] == default_heights()["reference"] + STEP
    assert tl.track_h["source"] == default_heights()["source"]
    wheel("reference", Qt.AltModifier | Qt.ControlModifier, -1)
    assert tl.track_h["reference"] == default_heights()["reference"] + STEP - FINE
    wheel("source", Qt.ShiftModifier)
    assert tl.track_h["picture"] == default_heights()["picture"] + STEP
    tl.reset_heights()
    a = tl.a
    wheel("source", Qt.NoModifier)  # (no zoom on the headers)
    assert tl.a == a and tl.track_h == {**tl.track_h, **default_heights()}

    def dclick(row, mods=Qt.NoModifier):
        rr = tl.rows()[row]
        xs = [x for x in range(4, LABEL - 5) if tl.header_at(x, rr["y"] + rr["h"] - 4) is None]
        QTest.mouseDClick(tl, Qt.LeftButton, mods, QPoint(xs[-1], int(rr["y"] + rr["h"] - 4)))

    dclick("source")
    assert tl.track_h["source"] == expanded_heights()["source"]
    assert tl.track_h["reference"] == default_heights()["reference"]
    dclick("source")
    assert tl.track_h["source"] == default_heights()["source"]
    dclick("reference", Qt.ShiftModifier)
    assert tl.track_h["source"] == expanded_heights()["source"] and tl.track_h["reference"] == expanded_heights()["reference"]
    assert tl.track_h["picture"] == default_heights()["picture"]
    QTest.keyClick(tl, Qt.Key_Underscore, Qt.ShiftModifier)
    assert all(tl.track_h[k] == MIN_H[k] for k in MIN_H)
    QTest.keyClick(tl, Qt.Key_Asterisk, Qt.ShiftModifier)
    assert all(tl.track_h[k] == expanded_heights()[k] for k in MIN_H)
    tl.reset_heights()

    handle = editor.findChild(SplitHandle)
    area = editor.timeline_area
    before, pic, h = dict(tl.track_h), editor.stage.height(), area.height()
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, QPoint(5, 4))
    QTest.mouseMove(handle, QPoint(5, -36))
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, QPoint(5, -36))
    wait_for(lambda: area.height() > h, what="the panel to follow the mouse")
    assert editor.stage.height() < pic and tl.track_h == before
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, QPoint(5, 4))
    QTest.mouseMove(handle, QPoint(5, 104))
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, QPoint(5, 104))
    wait_for(lambda: area.height() == h - 60, what="the panel to get smaller")
    assert area.verticalScrollBar().maximum() > 0 and tl.track_h == before  # (the tracks scroll)
    QTest.mouseDClick(handle, Qt.LeftButton, Qt.NoModifier, QPoint(5, 4))
    wait_for(lambda: area.height() == tl.rows()["height"], what="the panel as high as its tracks")
    assert area.want is None


def test_the_razor_tool_shows_a_razor(editor):
    """With the Razor tool, the cursor over the tracks is the razor of its button, not a cross."""
    tl = editor.timeline
    tl.set_tool("cut")
    r = tl.rows()["source"]
    tl._hover((tl.x((tl.a + tl.b) / 2), r["y"] + r["h"] / 2))
    assert tl.cursor().shape() == Qt.BitmapCursor and not tl.cursor().pixmap().isNull()
    tl.set_tool("select")


def test_the_clips_of_v1_and_a2_are_selected_for_markers(editor):
    """A click on V1 or A2 selects its clip (it says what it is); dragging it only says it cannot move; M puts a
    marker of that clip, which can be dragged."""
    tl, m = editor.timeline, editor.model
    said = []
    tl.message.connect(said.append)
    for row in ("frames", "reference"):
        QTest.qWait(600)  # (not a double click)
        r = tl.rows()[row]
        x, y = int(tl.x((tl.a + tl.b) / 2)), int(r["y"] + r["h"] / 2)
        QTest.mouseClick(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        assert m.sel is not None and m.sel.kind == "ref" and m.sel.track == row
        assert editor.info.text()
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        QTest.mouseMove(tl, QPoint(x + 40, y))
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x + 40, y))
        assert said and ("reference" in said[-1].lower() or "referencia" in said[-1].lower())
        assert m.sel.kind == "ref"  # (still selected)
        QTest.keyClick(tl, Qt.Key_M)
        assert m.sel.kind == "marker" and m.sel.clip[0] == row
        t0 = m.marker_t(m.sel)
        mx, my = int(tl.x(t0)), int(r["y"] + 5)
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(mx, my))
        QTest.mouseMove(tl, QPoint(mx + 30, my))
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(mx + 30, my))
        assert m.marker_t(m.sel) > t0
    assert len(m.save_payload()["ref_markers"]) == 2


def test_trimming_at_a_crossfade_and_at_a_silence(editor):
    """Inside a wide crossfade, right at its cut the clips are trimmed (the crossfade keeps its length); the edge
    between the reference audio and a silence is dragged both ways."""
    m, tl = editor.model, editor.timeline
    r = tl.rows()["source"]
    y = int(r["y"] + r["h"] - 8)  # (the lower part, where the crossfade box is)
    xf = next((x for x in m.d["xfades"] if x["kind"] == "x" and x["ms"] >= 20), None)
    if xf is not None:
        span = (xf["t1"] - xf["t0"]) * 8
        tl.a, tl.b = xf["cut"] - span / 2, xf["cut"] + span / 2
        tl.update()
        cut, ms = xf["cut"], xf["ms"]
        x = int(round(tl.x(cut)))
        tl._hover((x, y))
        assert tl.edge is not None and tl.cursor().shape() == Qt.SizeHorCursor
        dx = max(3, int(round(x - tl.x(cut - (xf["t1"] - xf["t0"]) / 6))))  # (a sixth of the crossfade, any width)
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        QTest.mouseMove(tl, QPoint(x - dx, y))
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x - dx, y))
        b = next(q for q in m.d["xfades"] if q["kind"] == "x" and abs(q["cut"] - cut) < (xf["t1"] - xf["t0"]) * 4)
        assert b["cut"] != cut and abs(b["ms"] - ms) < 1.5
        m.undo()
        xm = int(tl.x(xf["t0"] + (xf["t1"] - xf["t0"]) * 0.25))  # (inside, off the cut)
        if abs(xm - x) > 6 and xm - tl.x(xf["t0"]) > 4:
            tl._hover((xm, y))
            assert tl.edge is None and tl.cursor().shape() == Qt.SizeAllCursor
    a, b2, _k = next(g for g in m.d["a1gaps"] if not g[2] and g[1] - g[0] > 1)
    mid = round((a + b2) / 2 * m.fps) / m.fps
    snap, tl.snap = tl.snap, False
    m.blank_add(mid, b2)
    m.derive()
    tl.a, tl.b = mid - 2, mid + 2
    tl.update()
    x = int(round(tl.x(mid)))
    yy = int(r["y"] + r["h"] / 2)
    tl._hover((x, yy))
    assert tl.bedge is not None and tl.cursor().shape() == Qt.SizeHorCursor
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, yy))
    QTest.mouseMove(tl, QPoint(x + 60, yy))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x + 60, yy))
    edge = next(g[1] for g in m.d["a1gaps"] if not g[2] and g[0] <= a + 1e-6 < g[1])
    assert edge > mid + 0.05
    m.undo()
    assert any(abs(g[1] - mid) < 1e-6 and not g[2] for g in m.d["a1gaps"])
    m.blank_remove(0, m.duration)
    m.derive()
    tl.snap = snap


def test_the_keyboard_shortcuts_button_and_the_sync_bar_height(editor):
    """Keyboard shortcuts, left above the timeline: a window by groups with each key (only to read); the Sync bar
    changes its height as the other tracks."""
    from PySide6.QtWidgets import QPushButton

    from shotsync.ui.timeline.heights import MIN_H

    b = next(x for x in editor.findChildren(QPushButton) if x.text() == "Atajos de teclado")
    assert b.menu() is None
    b.click()
    w = editor.shortcuts_window
    assert w is not None and w.isVisible() and not w.isModal()
    assert [h.text() for h in w.heads] == ["REPRODUCCIÓN", "NAVEGACIÓN", "HERRAMIENTAS", "VISTA", "EDICIÓN", "MARCADORES", "PISTAS"]
    from PySide6.QtWidgets import QLabel

    texts = [x.text() for x in w.findChildren(QLabel)]
    assert "Reproducir / pausa" in texts and "Espacio" in texts and "Mayús+→" in texts
    assert "Arrastrar la barra de encima" in texts  # (done with the mouse: text, not keys)
    QTest.keyClick(w, Qt.Key_Escape)
    assert not w.isVisible()
    tl = editor.timeline
    r = tl.rows()["sync"]
    h0 = r["h"]
    y = int(r["y"] + r["h"] + 1)
    assert tl.track_edge_at(20, y) == "sync"
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(20, y))
    QTest.mouseMove(tl, QPoint(20, y + 20))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(20, y + 20))
    assert tl.rows()["sync"]["h"] == h0 + 20
    tl.set_heights({"sync": 1})
    assert tl.track_h["sync"] == MIN_H["sync"]
    tl.grab()  # (drawn at its least)
    tl.reset_heights()


def test_the_arrows_move_the_playhead_over_the_timeline(editor):
    """← / → (and Shift) reach the editor with the focus on the timeline (inside its scroll panel)."""
    tl, m = editor.timeline, editor.model
    tl.setFocus()
    editor._seek(1.0)
    p0 = m.pos
    QTest.keyClick(tl, Qt.Key_Right)
    wait_for(lambda: m.pos > p0, what="the playhead one frame later")
    p1 = m.pos
    QTest.keyClick(tl, Qt.Key_Left)
    wait_for(lambda: m.pos < p1, what="the playhead one frame earlier")


def test_the_sync_bar_has_whole_pixels_at_any_screen_scale(editor):
    """At any screen scale (100, 125, 150, 175, 200 %), the Sync bar is drawn in whole device pixels and without
    smoothing: no background mixed in where two ranges meet, and the marks of the same time (a difference, the
    reference audio) take the same pixels."""
    from PySide6.QtGui import QColor, QImage, QPainter

    from shotsync.ui import theme
    from shotsync.ui.timeline.draw import TimelineDrawing

    span = TimelineDrawing.sync_span
    for dpr in (1.0, 1.25, 1.5, 1.75, 2.0):
        for x in (200.0, 200.3, 200.5, 333.7):
            a, b = span(x - 40, x, dpr), span(x, x + 40, dpr)
            assert a[1] == b[0]  # (touching ranges share their edge)
            assert span(x, x + 0.01, dpr, True) == span(x, x + 0.02, dpr, True)  # (the same time, the same pixels)
            m = span(x, x, dpr, True)
            assert m[1] - m[0] == TimelineDrawing.MARK_PX
    tl = editor.timeline
    tl.fit()
    C = theme.SYNC_COLORS
    allowed = {QColor(c).rgb() for c in (C["ok"], C["diff"], C["unverified"], C["srcaudio"], C["referenceaudio"],
                                          theme.EDITOR["track_sync"])}  # fmt: skip
    r = tl.rows()["sync"]
    for dpr in (1.0, 1.25, 1.5, 2.0):
        img = QImage(round(tl.width() * dpr), round(tl.height() * dpr), QImage.Format_RGB32)
        img.setDevicePixelRatio(dpr)
        g = QPainter(img)
        tl.paint_scene(g)
        g.end()
        lh = max(4.0, (r["h"] - 8) / 2)
        x0, x1 = round((tl.x(0) + 1) * dpr), round((tl.x(tl.m.duration) - 1) * dpr)
        for top in (r["y"] + 3, r["y"] + 5 + lh):
            y = round((top + lh / 2) * dpr)
            bad = {img.pixel(x, y) for x in range(max(x0, round(170 * dpr)), min(x1, img.width() - round(10 * dpr)))} - allowed
            assert not bad, f"{dpr}: mixed colours {[hex(c) for c in list(bad)[:5]]}"


def test_a_reference_audio_clip_is_moved_and_slipped(editor):
    """A reference audio clip of A1 dragged with Selection moves with its audio (its offset: how far it went); with
    Slip (Y) it stays and what plays in it moves; Alt+Shift+→ moves what plays 1 ms. Its offset is written on it
    and in the information line."""
    m, tl = editor.model, editor.timeline
    tl.set_tool("select")
    snap, tl.snap = tl.snap, False
    a, b, _k = max((g for g in m.d["a1gaps"] if not g[2]), key=lambda g: g[1] - g[0])
    tl.a, tl.b = max(0.0, a - 2), b + 4
    tl.update()
    r = tl.rows()["source"]
    y = int(r["y"] + r["h"] - 8)
    x = int(tl.x((a + b) / 2))
    sgn = -1 if b > m.duration - 0.5 else 1  # (at the end of the film it can only go back)
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
    QTest.mouseMove(tl, QPoint(x + 15 * sgn, y))
    QTest.mouseMove(tl, QPoint(x + 30 * sgn, y))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x + 30 * sgn, y))
    g = m.sel
    assert g is not None and g.kind == "gap" and (g.a - a) * sgn > 1e-3
    D = m.gap_offset(g)
    assert abs(D - (g.a - a)) < 1e-6
    editor._after()
    assert "desfase" in editor.info.text().lower()
    tl.set_tool("slip")
    x = int(tl.x((g.a + g.b) / 2))
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
    QTest.mouseMove(tl, QPoint(x - 10, y))
    QTest.mouseMove(tl, QPoint(x - 20, y))
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x - 20, y))
    g2 = m.sel
    assert abs(g2.a - g.a) < 1e-9 and m.gap_offset(g2) < D
    D2 = m.gap_offset(g2)
    tl.set_tool("select")
    QTest.keyClick(tl, Qt.Key_Right, Qt.AltModifier | Qt.ShiftModifier)
    assert abs(m.gap_offset(m.sel) - (D2 + 0.001)) < 1e-6
    for _ in range(3):
        m.undo()
    assert abs(m.gap_offset_at(a, b)) < 1e-9
    tl.snap = snap
    editor._after()


def test_select_all_takes_the_reference_audio_clips_too(editor):
    """Ctrl+A selects the segments, the source audio clips and the reference audio clips of A1 (not the ranges left
    silent); Ctrl+Shift+A, nothing."""
    m, tl = editor.model, editor.timeline
    tl.setFocus()
    QTest.keyClick(tl, Qt.Key_A, Qt.ControlModifier)
    items = m.sel_list()
    refs = [(round(a, 6), round(b, 6)) for a, b, blank in m.d["a1gaps"] if not blank]
    assert refs, "the analysis of the test has reference audio clips"
    got = sorted((round(q.a, 6), round(q.b, 6)) for q in items if q.kind == "gap")
    assert got == sorted(refs) and all(q.track == "audio" and not q.blank for q in items if q.kind == "gap")
    assert sum(q.kind == "segment" for q in items) == len(m.model["segments"])
    assert sum(q.kind == "clip" for q in items) == len(m.groups)
    QTest.keyClick(tl, Qt.Key_A, Qt.ControlModifier | Qt.ShiftModifier)
    assert not m.sel_list()
    editor._after()


def test_shift_snaps_the_dragged_playhead_to_the_cuts(editor):
    """Dragging the playhead on the ruler with Shift (as in Premiere): near a cut it lands on it; without Shift, where
    the mouse is."""
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    m, tl = editor.model, editor.timeline
    a = m.d["segments"][1][0]
    tl.a, tl.b = a - 1.0, a + 1.0  # (a frame is wider than the 10 px it snaps from)
    tl.update()
    y = int(tl.rows()["picture"]["y"] - 4)  # (the ruler)
    x = int(tl.x(a) - 8)  # (8 px before the cut: the frame before it)

    def move(mods):
        tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(x, y), QPointF(x, y), Qt.NoButton, Qt.LeftButton, mods))

    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x - 40, y))
    move(Qt.NoModifier)
    assert abs(m.pos - tl.frame(tl.t(x))) < 1e-9 and m.pos < a - 1e-6
    move(Qt.ShiftModifier)
    assert abs(m.pos - tl.frame(a)) < 1e-9
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.ShiftModifier, QPoint(x, y))
    editor._after()


def test_the_sync_selector_original_and_waveform(editor, pair):
    """The selector above the timeline: Original puts each clip at the offset of its picture, Waveform back; the
    information line says how a clip is synced (inherited: from which clip, by how much); both offsets are saved."""
    from shotsync.ui.editmodel import Item

    m = editor.model
    before = pair["analysis"].read_text(encoding="utf-8")
    assert not editor.sync_box.isEnabled()  # (this analysis has one sync only)
    for g, pic in zip(m.model["audio"], (-0.002, 0.125)):
        g["A_wave"], g["A_picture"] = g["A"], pic
    m.model["audio"][1].update(A=0.123, A_wave=0.123, inherited="previous")
    m.derive()
    m.saved = None
    editor._sync_box()
    assert editor.sync_box.isEnabled() and editor.sync_box.currentData() == "waveform"
    m.sel, m.msel = Item("clip", m.groups[1]["frags"][0]), []
    editor._after()
    assert "sincronía: forma de onda · heredada del clip anterior (-2,0 ms)" in editor.info.text()
    editor.sync_box.setCurrentIndex(1)
    editor.sync_box.activated.emit(1)
    assert [g["A"] for g in m.model["audio"]] == [-0.002, 0.125] and editor.sync_box.currentData() == "original"
    m.sel, m.msel = Item("clip", m.groups[1]["frags"][0]), []
    editor._after()
    assert "sincronía: original" in editor.info.text()
    assert editor.save()
    after = json.loads(pair["analysis"].read_text(encoding="utf-8"))
    assert [(g["A"], g["A_picture"], g["A_wave"]) for g in after["audio"]] == [(-0.002, -0.002, 0.0), (0.125, 0.125, 0.123)]
    assert after["audio"][1]["inherited"] == "previous"
    m.undo()
    editor._after()
    assert [g["A"] for g in m.model["audio"]] == [0.0, 0.123] and editor.sync_box.currentData() == "waveform"
    original = pair["analysis"].with_name(pair["analysis"].name[: -len(".json")] + ".original.json")
    pair["analysis"].write_text(before, encoding="utf-8")  # (the next tests start from the analysis as it was)
    original.unlink(missing_ok=True)
    m.model = json.loads(json.dumps(m.model))
    for g in m.model["audio"]:
        for k in ("A_wave", "A_picture", "inherited"):
            g.pop(k, None)
    m.model["audio"][1]["A"] = 0.125
    m.derive()
    m.saved = m.snapshot()
    editor._after()


def test_analysing_again_asks_before_losing_the_edits(window, pair):
    """Analyse again with an analysis edited in the editor: it asks first (Cancel: nothing starts); without edits,
    nothing to ask."""
    before = pair["analysis"].read_text(encoding="utf-8")
    assert window.opts.has_analysis and not window.edited_analysis()
    d = json.loads(before)
    d["edited"] = {"time": "2026-12-19 22:40:00", "by": "ShotSync editor"}
    pair["analysis"].write_text(json.dumps(d), encoding="utf-8")
    asked = []
    window.confirm = lambda *a: (asked.append(a), False)[1]
    try:
        assert window.edited_analysis()
        window.launch("analyse")
        assert asked and asked[0][0] == "Volver a analizar" and "Se perderán los cambios" in asked[0][1]
        assert window.job is None
    finally:
        del window.confirm
        pair["analysis"].write_text(before, encoding="utf-8")


def test_dragging_a_picture_clip_shows_the_source_frame_at_once(editor):
    """Dragging a clip of V2 (paused): the source frame at the playhead follows it before the mouse lets go."""
    m, tl = editor.model, editor.timeline
    wait_for(lambda: editor.player is not None, what="the player")
    p = editor.player
    if not p.paused:
        editor.toggle()
    a, b, *_r = m.d["segments"][1]
    editor._seek((a + b) / 2)
    tl.set_tool("select")
    snap, tl.snap = tl.snap, False
    tl.a, tl.b = a - 2, b + 2
    tl.update()
    r = tl.rows()["picture"]
    y, x = int(r["y"] + r["h"] / 2), int(tl.x((a + b) / 2))
    before, req = json.dumps(p.d["segments"]), p.still_req
    QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
    QTest.mouseMove(tl, QPoint(x + 20, y))
    QTest.mouseMove(tl, QPoint(x + 40, y))
    wait_for(lambda: json.dumps(p.d["segments"]) != before and p.still_req > req, what="the picture during the drag")
    QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x + 40, y))
    m.undo()
    tl.snap = snap
    editor._after()
    editor._edited()


def test_shift_snaps_the_dragged_playhead_to_the_markers(editor):
    """With Shift, the playhead dragged on the ruler also snaps to the markers (of the film and of the clips)."""
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    from shotsync.ui.editmodel import Item

    m, tl = editor.model, editor.timeline
    a, b, *_r = m.d["segments"][1]
    t = tl.frame(a + (b - a) / 2)  # (far from any cut)
    for kind in ("film", "clip"):
        if kind == "film":
            m.add_marker(t)
        else:
            m.pos = t
            m.sel, m.msel = Item("segment", m.model["segments"][1]), []
            m.mark(t)
        tl.a, tl.b = t - 1.0, t + 1.0
        tl.update()
        y = int(tl.rows()["picture"]["y"] - 4)
        x = int(tl.x(t) - 8)

        def move(mods):
            tl.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(x, y), QPointF(x, y), Qt.NoButton, Qt.LeftButton, mods))

        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x - 60, y))
        move(Qt.NoModifier)
        assert m.pos < t - 1e-6
        move(Qt.ShiftModifier)
        assert abs(m.pos - t) < 1e-9, kind
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.ShiftModifier, QPoint(x, y))
        m.undo()
    editor._after()


def test_the_review_list_in_the_editor(editor, pair):
    """"To review" in the editor: its button shows and hides it; a click on a row takes the playhead there (and its
    explanation to the information line); its box marks it checked, kept in the analysis at once."""
    p, before = editor.review, pair["analysis"].read_text(encoding="utf-8")
    assert p.items and len(p.rows) == len(p.items)
    p.button.setChecked(True)
    assert p.isVisible() and p.width() < editor.width() * 0.4  # (narrow: as wide as its rows)
    r = p.rows[0]
    QTest.mouseClick(r, Qt.LeftButton, Qt.NoModifier, QPoint(r.width() - 8, r.height() // 2))
    assert abs(editor.model.pos - float(r.x["a"])) < 1e-6 and r.x["type"] in editor.info.text()
    try:
        r.box.setChecked(True)
        d = json.loads(pair["analysis"].read_text(encoding="utf-8"))
        assert len(d["review_checked"]) == 1 and f"1/{len(p.items)}" in p.button.text()
        r.box.setChecked(False)
        assert "review_checked" not in json.loads(pair["analysis"].read_text(encoding="utf-8"))
        p.button.setChecked(False)
        assert not p.isVisible()
    finally:
        pair["analysis"].write_text(before, encoding="utf-8")


def test_a_dragged_clip_snaps_its_markers(editor):
    """With snap on, a clip dragged near the playhead puts its clip marker right on it (not only its edges)."""
    from shotsync.ui.editmodel import Item

    m, tl = editor.model, editor.timeline
    a, b, *_r = m.d["segments"][1]
    t = tl.frame(a + (b - a) / 2)
    m.pos = t
    m.sel, m.msel = Item("segment", m.model["segments"][1]), []
    m.mark(t)
    ph = tl.frame(t + 0.2)
    m.pos = ph
    snap, tl.snap = tl.snap, True
    tl.set_tool("select")
    tl.a, tl.b = t - 1.0, t + 1.0
    tl.update()
    r = tl.rows()["picture"]
    y, x = int(r["y"] + r["h"] / 2), int(tl.x(t)) + 40
    dx = int(tl.x(ph) - tl.x(t)) - 4  # (4 px short of the playhead)
    try:
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
        QTest.mouseMove(tl, QPoint(x + dx // 2, y))
        QTest.mouseMove(tl, QPoint(x + dx, y))
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(x + dx, y))
        marks = [mt for mt, _mk, row, s in m.clip_marks() if row == "picture" and s is m.model["segments"][1]]
        assert marks and abs(marks[0] - ph) < 1e-6
    finally:
        m.undo()
        m.undo()
        tl.snap = snap
        editor._after()
        editor._edited()


def test_cuda_is_offered_once_the_first_time(window, monkeypatch):
    """With an NVIDIA card that can use it and no CUDA component, the first start offers it once; later never
    again (it stays in the Performance settings). Without such a card nothing is asked."""
    from shotsync.ui.i18n import T

    asked, installs = [], []
    monkeypatch.setattr(window, "confirm", lambda *a: asked.append(a) or True)
    monkeypatch.setattr(window, "cuda_component", lambda action, asked=False: installs.append((action, asked)))
    window.settings.remove("cuda/offered")
    try:
        window.system = {"ready": True, "cuda_offer": False, "cuda": "", "cuda_addon": False}
        window.offer_cuda()
        assert not asked  # (no card for it)
        window.system["cuda_offer"] = True
        window.offer_cuda()
        assert len(asked) == 1 and asked[0][3] == T("Later") and installs == [("install", True)]
        window.offer_cuda()
        assert len(asked) == 1  # (only once)
    finally:
        window.settings.setValue("cuda/offered", True)


def test_the_connection_to_github_uses_the_encryption_of_windows(window):
    """On Windows the updates go with the encryption of Windows (Schannel), never with an OpenSSL found in the
    system (with the one of Python, the two mixed close the program); the connection is made once."""
    from PySide6.QtNetwork import QSslSocket

    net = window._network()
    assert window._network() is net
    if sys.platform == "win32":
        assert QSslSocket.activeBackend() == "schannel"


def test_a_new_version_is_shown_on_its_bar(window, monkeypatch):
    """A newer release on GitHub: its bar under the top bar (also after a change of language); "Download" opens
    its page (a copy not installed with the installer); "Skip this version" hides it until a newer one."""
    from shotsync import __version__, updates
    from shotsync.ui.analysis import updating

    opened = []
    monkeypatch.setattr(updating.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(updates, "installed", lambda: False)
    k = updates.parse(__version__)
    newer = "v{}.{}.{}".format(k[0][0], k[0][1], k[0][2] + 1)
    rs = [{"tag_name": newer, "html_url": "https://example.org/rel", "assets": []}]
    try:
        window.found_update([{"tag_name": "v" + __version__, "assets": []}], manual=False)
        assert window.update_bar.isHidden()
        window.found_update(rs, manual=False)
        assert not window.update_bar.isHidden() and newer[1:] in window.update_text.text()
        lang = i18n_language()
        window.set_language("es" if lang == "en" else "en")
        assert not window.update_bar.isHidden() and newer[1:] in window.update_text.text()
        window.set_language(lang)
        window.update_btns[1].click()
        assert opened == ["https://example.org/rel"]
        window.update_btns[2].click()
        assert window.update_bar.isHidden() and window.settings.value("updates/skip") == newer[1:]
        window.found_update(rs, manual=False)
        assert window.update_bar.isHidden()  # (skipped)
        window.found_update(rs, manual=True)
        assert not window.update_bar.isHidden()  # ("Check now" shows it anyway)
    finally:
        window.settings.remove("updates/skip")
        window.update_found = None
        window.show_update()


def i18n_language():
    from shotsync.ui import i18n

    return i18n.language()


# --- the forced subtitles (S1) ---------------------------------------------------------------------------------


FORCED_SRT = """1
00:00:01,000 --> 00:00:02,000
Fuera.

2
00:00:04,800 --> 00:00:05,300
Borde.

3
00:00:11,200 --> 00:00:11,800
Dentro.
"""
# the analysis of the pair has source audio in [0, 5) and [5.6, 11): the reference audio plays in [5, 5.6) and
# from 11 to the end


def test_the_forced_track_is_made_edited_saved_and_exported(editor, pair, window):
    from shotsync.output import forced_subs

    tl, m = editor.timeline, editor.model
    before = pair["analysis"].read_text(encoding="utf-8")
    srt = pair["folder"] / "completos.spa.srt"
    srt.write_text(FORCED_SRT, encoding="utf-8")
    h0 = tl.height()
    assert "subs" not in tl.rows() and editor.effects.forced_btn.isEnabled()
    editor._forced_use(forced_subs.file_origin(srt))
    wait_for(lambda: m.d.get("forced"), what="the lines of the forced subtitles")
    rows = tl.rows()
    assert rows["subs"]["y"] < rows["sync"]["y"] and tl.height() == h0 + rows["subs"]["h"] + 2  # (above all)
    c = {x["text"]: x for x in m.d["forced"]}
    assert not c["Fuera."]["on"] and c["Dentro."]["on"]
    assert c["Borde."]["on"] and (c["Borde."]["start"], c["Borde."]["end"]) == pytest.approx((5.0, 5.3), abs=1e-3)
    assert m.dirty and editor.save_btn.isEnabled()
    # a click on a line leaves it out (and selects it: the information line says what it is)
    r = rows["subs"]
    x = c["Dentro."]
    QTest.mouseClick(tl, Qt.LeftButton, Qt.NoModifier, QPoint(round((tl.x(x["start"]) + tl.x(x["end"])) / 2), round(r["y"] + r["h"] / 2)))
    assert not m.forced_line((x["a"], x["b"]))["on"] and m.forced_sel == (x["a"], x["b"])
    assert editor.info.text()
    m.undo()
    editor._done(None)
    assert m.forced_line((x["a"], x["b"]))["on"]
    # the line under the playhead over the picture, while the eye of S1 is on
    editor._seek(11.5)
    editor._forced_picture()
    assert editor.player.picture.subtitle == "Dentro."
    tl.subs_eye = False
    editor._forced_picture()
    assert editor.player.picture.subtitle == ""
    tl.subs_eye = True
    # saved in the analysis: only its recipe
    assert editor.save()
    saved = json.loads(pair["analysis"].read_text(encoding="utf-8"))
    assert saved["forced_subs"]["origin"]["path"] == str(srt) and saved["forced_subs"]["rule"] == "trim"
    # the main window: one more subtitle to export, in the files and in the MKV, forced
    window.check_analysis()
    items = window.opts.sub_items()
    assert any(it["id"] == "z1" for it in items)
    mk = next(t for t in window.opts.mkv_items() if t["id"] == "z1")
    assert mk["forced"] and mk.get("editor")
    # the track removed: the timeline as high as before
    editor._forced_edit(m.forced_remove)
    assert "subs" not in tl.rows() and tl.height() == h0
    m.saved = m.snapshot()
    pair["analysis"].write_text(before, encoding="utf-8")  # (the next tests start from the analysis as it was)
    original = pair["analysis"].with_name(pair["analysis"].name[: -len(".json")] + ".original.json")
    if original.is_file():
        original.unlink()
    window.check_analysis()


def test_the_export_writes_the_forced_subtitles(pair, tmp_path):
    """main.forced_subtitles: the lines where the reference audio plays, in a file of its own name."""
    from types import SimpleNamespace

    from shotsync import main, state

    srt = tmp_path / "completos.spa.srt"
    srt.write_text(FORCED_SRT, encoding="utf-8")
    seg = lambda a, b: SimpleNamespace(start=a, end=b)  # noqa: E731
    reference = type("R", (), {"fps": FT, "__len__": lambda self: round(SECONDS * FT)})()
    args = argparse.Namespace(reference=pair["reference"])
    state.run.forced_subs = {"origin": {"kind": "file", "path": str(srt), "language": "spa"}, "rule": "trim",
                             "edits": [{"a": 11.2, "b": 11.8, "on": False}]}  # fmt: skip
    old_blank = list(state.run.blank_ranges)
    state.run.blank_ranges[:] = []
    try:
        out, info = main.forced_subtitles(args, reference, [seg(0.0, 5.0), seg(5.6, 11.0)], tmp_path, [])
    finally:
        state.run.forced_subs = None
        state.run.blank_ranges[:] = old_blank
    assert out.name == "reference.synced.completos.spa.forced.srt"
    assert info["id"] == "z1" and info["forced"] and info["language"] == "spa" and info["lines"] == 1
    text = out.read_text(encoding="utf-8")
    assert "00:00:05,000 --> 00:00:05,300\nBorde." in text and "Dentro" not in text and "Fuera" not in text
