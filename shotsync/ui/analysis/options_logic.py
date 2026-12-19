"""The options of the main window (a part of AnalysisView)."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QFileDialog,
)

from .. import i18n, theme
from ..i18n import T
from ..options import (
    AUDIO_EXT,
    DIALOGS,
    EXPORT_MAIN,
    EXPORTS,
    LABELS,
    SUB_LISTS,
    file_name,
    join_sub,
    kind_of,
    split_sub,
)
from .common import tc_plain
from .rows import OptionRow


class WindowOptions:
    """The options in the window: a value changed, a row drawn again, a video read, a file chosen."""

    # --- changes: a value typed, a field left, a box ticked
    def all_rows(self) -> list:
        rows = [r for c in self.cards.values() for r in c.rows.values()]
        if isinstance(self.pitch, OptionRow):
            rows.append(self.pitch)
        for dlg in (self.options_dlg, self.advanced_dlg):
            if dlg is not None and dlg.isVisible():
                rows += dlg.rows
        return rows

    def render(self, d: str) -> None:
        for r in self.all_rows():
            if r.d == d or d in getattr(r, "ds", ()):  # (a compact head shows several options)
                r.render()

    def changed(self, d: str, value, render: bool) -> None:
        o = self.opts
        o.chosen_by_hand(d)
        if kind_of(o.opts[d]) == "bool":
            o.V[d] = bool(value)
        else:
            o.set_value(d, value)
        if d == "pitch":  # (the lists of the editor and the preview follow the window)
            keep = o.V.get("pitch", "keep") == "keep"
            if self.preview is not None and self.preview.player is not None:
                self.preview.player.set_keep_pitch(keep)
            if self.editor is not None:
                self.editor.set_keep_pitch(keep)
        if d == "source_track":  # (a different source audio: its format, unless chosen by hand)
            for k in o.follow_source_audio():
                self.render(k)
            self._project_path()
        if d in ("source_track", "reference_track"):  # (each pair of audio tracks has its own analysis)
            self.check_analysis()
        if render:
            self.render(d)
            if d in ("codec", "codec_mkv", "source_track", "audio_language"):  # (their bitrates, the MKV tracks)
                for k in ("bitrate", "bitrate_mkv", "mkv_subs"):
                    self.render(k)
            if d in ("project_format", "codec", "source_track", "audio_language"):
                self._project_path()
            if any(d in e["opts"] for e in EXPORTS):
                self.update_exports()
            if self.advanced_dlg is not None and self.advanced_dlg.isVisible():
                self.advanced_dlg.render()
        self.refresh()

    def finished(self, d: str) -> None:
        """A text field left (change): the row drawn again; a new video is read."""
        if d in ("source", "reference"):
            self.render(d)
            self.probe(d)
            self.video_changed(d)
            if d == "reference":
                self._project_path()
            return
        if d in ("mkv", "audio", "subs_output", "project"):  # (left empty: the automatic one again)
            self._project_path()
        self.render(d)
        self.update_exports()
        if d == "analysis":
            self.check_analysis()
        self.refresh()

    def switched(self, d: str, on: bool) -> None:
        self.opts.V[d]["on"] = on
        self.opts.chosen_by_hand(d)
        if d in EXPORT_MAIN:
            if d == "project":
                self._project_path()
            self.update_exports()
            if self.options_dlg is not None and self.options_dlg.e["d"] == d:
                self.options_dlg.enable.blockSignals(True)
                self.options_dlg.enable.setChecked(on)
                self.options_dlg.enable.blockSignals(False)
        else:
            self.render(d)
            if d == "audio_language":
                self._project_path()
        if d == "analysis":
            self.check_analysis()
        self.refresh()

    def reset(self, d: str) -> None:
        self.opts.reset(d)
        self.render(d)
        if d in ("project_format", "codec", "source_track", "audio_language"):
            self._project_path()
        self.update_exports()
        self.refresh()

    def reset_all(self) -> None:
        self.opts.reset_all()
        self.render_all()

    def sub_part(self, d: str, i: int, key: str, value) -> None:
        lst = self.opts.V[d]
        if i >= len(lst):
            return
        path, lang, forced = split_sub(lst[i])
        n = {"path": path, "lang": lang, "forced": forced}
        n[key] = value
        lst[i] = join_sub(n["path"], n["lang"], n["forced"])
        self.update_exports()
        self.refresh()

    def remove_item(self, d: str, i: int) -> None:
        del self.opts.V[d][i]
        self.render(d)
        self.update_exports()
        self.refresh()

    # --- the tracks of the MKV
    def mkv_set(self, track_id: str, key: str, value, render: bool) -> None:
        self.opts.mkv_set(track_id, key, value)
        if render:  # (not while a name is typed)
            self.render("mkv_subs")
            self.update_exports()
        self.refresh()

    def mkv_move(self, ids: list) -> None:
        self.opts.mkv_move(ids)
        self.refresh()

    def mkv_reset(self) -> None:
        self.opts.mkv_reset()
        self.render("mkv_subs")
        self.update_exports()
        self.refresh()

    def sub_ticked(self, which: str, key: str, on: bool) -> None:
        self.opts.toggle_sub(which, key, on)
        self.update_exports()
        self.refresh()

    def card_note(self, d: str) -> str:
        if d == "sub":  # the embedded subtitles: which ones go into each output is chosen in its options
            info = self.opts.info.get("source")
            n = info and info.get("text_subs")  # (the ones that can be synced: text, PGS and VobSub)
            if info and not n:
                return T("no embedded subtitles that can be synced")
            return T("{0} embedded · chosen in each output", n) if n else T("embedded ones · chosen in each output")
        return T("already synced with the reference")

    def _project_path(self) -> None:
        """The files and folders of the outputs still automatic: shown with the current ones."""
        for d in self.opts.update_auto_names():
            self.render(d)

    def update_exports(self) -> None:
        for c in self.export_cards.values():
            c.update_card()
        if self.options_dlg is not None and self.options_dlg.isVisible():
            for r in self.options_dlg.rows:
                r.set_off(not self.opts.is_active(r.d))
                if r.d in SUB_LISTS and r.d != "mkv_subs":  # (the MKV tracks: drawn again when they change)
                    r.render()

    def render_all(self) -> None:
        for r in self.all_rows():
            r.render()
        self.update_exports()
        if self.advanced_dlg is not None and self.advanced_dlg.isVisible():
            self.advanced_dlg.render()
        self.refresh()

    # --- the videos
    def probe(self, side: str) -> None:
        """What the video has and a frame of it, read in the background (videoInfo)."""
        path = (self.opts.V.get(side) or "").strip()
        self.opts.info[side] = None
        self.probed.pop(side, None)
        card = self.cards[side]
        if not path:
            card.info.setText("")
            card.thumb.clear()
            self._probe_done(side)
            return
        card.info.setText("…")
        lang = i18n.language()

        def run():
            from ..data import probe, thumbnail

            try:
                info = probe(Path(path), lang)
            except Exception as e:  # noqa: BLE001 (shown on the card)
                self._probed.emit(side, str(e), None)
                return
            try:
                img = thumbnail(path)
            except Exception:  # noqa: BLE001
                img = None
            self._probed.emit(side, info, img)

        threading.Thread(target=run, daemon=True).start()

    def _show_probe(self, side: str, info, img) -> None:
        self.probed[side] = (info, img)
        card = self.cards[side]
        if isinstance(info, str):
            card.info.setText(T("Cannot read: {0}", info))
            card.info.setStyleSheet(f"color:{theme.BAD};")
            card.thumb.clear()
        else:
            self.opts.info[side] = info
            v = info.get("video") or {}
            n_a, n_s = len(info.get("audio") or []), info.get("subs", 0)
            fps = v.get("fps")
            fps = (int(fps) if isinstance(fps, float) and fps.is_integer() else fps) or "?"  # (24, 23.976)
            dur = tc_plain(info.get("duration") or 0)  # (h:mm:ss)
            text = (f"<b>{v.get('codec') or '?'}</b> · {v.get('width') or '?'}×{v.get('height') or '?'} · {fps} fps · "
                    f"{dur} · {T('1 audio' if n_a == 1 else '{0} audio tracks', n_a)} · "
                    f"{T('1 subtitle' if n_s == 1 else '{0} subtitles', n_s)}")  # fmt: skip
            card.info.setStyleSheet("")
            card.info.setText(text)
            card.info.setToolTip(text.replace("<b>", "").replace("</b>", ""))
            if img:
                pm = QPixmap.fromImage(QImage.fromData(img))
                card.thumb.setPixmap(pm.scaled(card.thumb.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))
        self._probe_done(side)

    def _probe_done(self, side: str) -> None:
        self.render(side + "_track")
        if side == "source":
            for k in self.opts.follow_source_audio():  # (the outputs take the format of the source audio)
                self.render(k)
            self._project_path()  # (the audio name: the language and format of the source audio)
            self.render("sub")
            self.update_exports()
        self.refresh()

    def video_changed(self, side: str) -> None:
        value = (self.opts.V.get(side) or "").strip()
        if value == self.previous.get(side):
            return
        self.previous[side] = value
        for k in self.opts.video_changed(side):
            self.render(k)
            self.toast(T("{0}: back to the default value", T(LABELS.get(k, k))))
        if side == "reference":  # (the outputs go next to the new film, not where the previous one's went)
            for k in self.opts.forget_output_names():
                self.render(k)
            self._project_path()
            self.update_exports()
        self.check_analysis()

    def choose(self, d: str) -> None:
        """The dialog of a path option (choose): a video, a saved analysis, a file to save, a folder…"""
        o, V = self.opts, self.opts.V
        kind = DIALOGS.get(d, "any")
        if d == "audio":
            kind = "save:" + AUDIO_EXT.get(V.get("codec"), ".wav")
        cur = V[d] if isinstance(V[d], str) else (V[d].get("val") if isinstance(V[d], dict) else "") or ""
        initial = cur or V.get("reference") or V.get("source") or ""
        if kind.startswith("save") and not cur and V.get("reference"):
            initial = o.auto_name(d)  # (the automatic name: with the source audio track)
            if not initial:
                t = V["reference"]
                initial = (t[: t.rfind(".")] if "." in file_name(t) else t) + ".synced" + kind.split(":")[1]
        from ..data import SUBTITLE_PATTERNS, VIDEO_PATTERNS

        start = initial if Path(initial).is_dir() else str(Path(initial).parent) if initial else ""
        if kind.startswith("save"):
            ext = kind.split(":")[1]
            path, _ = QFileDialog.getSaveFileName(self, T("Save as"), initial, f"*{ext} (*{ext});;{T('All files')} (*)")
        elif kind == "folder":
            path = QFileDialog.getExistingDirectory(self, T("Choose folder"), start)
        else:
            filters = {"video": (T("Choose video"), f"{T('Video')} ({VIDEO_PATTERNS})"),
                       "sub": (T("Choose subtitles"), f"{T('Subtitles')} ({SUBTITLE_PATTERNS})"),
                       "analysis": (T("Choose a saved analysis"), f"{T('Saved analysis')} (*.json)")}  # fmt: skip
            title, flt = filters.get(kind, (T("Choose file"), ""))
            path, _ = QFileDialog.getOpenFileName(self, title, start, (flt + ";;" if flt else "") + f"{T('All files')} (*)")
        if not path:
            return
        path = str(Path(path))  # with the separators of this system
        if kind_of(o.opts[d]) == "list":
            V[d].append(path)
            self.update_exports()
        else:
            o.set_value(d, path)
        self.render(d)
        if d in ("source", "reference"):
            self.probe(d)
            self.video_changed(d)
        if d == "reference":
            self._project_path()
        if d == "analysis":
            V["analysis"]["on"] = True
            self.render(d)
            self.check_analysis()
        self.refresh()
