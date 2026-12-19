"""The analysis, the exports, the preview and the editor of the main window (a part of AnalysisView)."""

from __future__ import annotations

import json
from pathlib import Path

from .. import i18n
from ..i18n import T
from ..options import (
    EXPORTS,
    q,
)
from ..syncbar import FramesDialog
from ..syncmodel import PHASES
from .dialogs import AdvancedDialog, LogDialog, OptionsDialog


class WindowRunning:
    """What the main window runs and opens: the analysis and the exports (their lines and events), the preview, the frames, the editor and the windows over it."""

    # --- running the analysis or the export (launch, poll)
    def launch(self, mode: str) -> None:
        from ..jobs import program_command, qt_job

        args, errors = self.opts.build(mode)
        if errors:
            self.toast(" · ".join(errors), 5000)
            return
        if mode == "analyse" and self.opts.has_analysis and self.edited_analysis():
            if not self.confirm(T("Analyse again"), T("The changes made in the editor will be lost (the edits and the points of "
                                                      "To review checked): the new analysis replaces this one."), T("Analyse again")):  # fmt: skip
                return
        cmd, cwd, err = program_command(args)
        if err:
            self.toast(T(err[0], *err[1:]), 5000)
            return
        job = qt_job(cmd, cwd)
        job.line.connect(self._line)
        job.event.connect(self._event)
        job.done.connect(self._done)
        self.analysed = mode == "analyse" or not self.opts.has_analysis
        self.command = " ".join(q(x) for x in [self.python, self.program] + args)
        self.lines = []
        if self.log_dlg is not None:
            self.log_dlg.log.setPlainText("")
        if not job.start():
            self.toast(T("a process is already running"), 5000)
            return
        self.job = job
        if self.analysed:
            self.model.reset()
            self.sync.bar.view = None
            self.review.render()
        self.model.live = True
        self.sync.set_status(T("Running…"), "running")
        self.redraw()
        self.refresh()

    def edited_analysis(self) -> bool:
        """The saved analysis of these videos has changes made in the editor (analysing again loses them)."""
        from ..data import find_analysis

        V = self.opts.V
        if not V.get("reference"):
            return False
        found = find_analysis(self.opts.analysis_path(), V["reference"], V.get("source") or "", *self.opts.audio_tracks())
        if not found.get("ok"):
            return False
        try:
            d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
            return bool(d.get("edited") or d.get("review_checked"))  # (the edits, or points of "To review" checked)
        except (OSError, ValueError):
            return False

    def cancel(self) -> None:
        if self.job is not None:
            self.job.cancel()

    def _line(self, text: str, replace: bool) -> None:
        """A line of the program: a progress line (same step, with %) takes the place of the previous one."""

        def step(x):
            return x.split(":")[0] if "%" in x else None

        last = self.lines[-1] if self.lines else None
        if last is not None and ((replace and self.last_replace) or (step(text) and step(text) == step(last))):
            self.lines[-1] = text
        else:
            self.lines.append(text)
        self.last_replace = replace
        if self.log_dlg is not None and self.log_dlg.isVisible():
            lg = self.log_dlg.log
            bar = lg.verticalScrollBar()
            at_bottom = bar.value() >= bar.maximum() - 30
            lg.setPlainText("\n".join(self.lines))
            if at_bottom:
                bar.setValue(bar.maximum())

    def _event(self, ev: dict) -> None:
        if self.model.apply_event(ev):
            self.sync.bar.view = None
        m = self.model
        if m.progress and m.progress.get("fraction") is None:  # (a step without a percentage)
            self.sync.set_status(f"{i18n.program_text(m.progress.get('label') or '')}…", "running")
        elif m.progress and (m.progress.get("fraction") or 0) < 1:
            label = i18n.program_text(m.progress.get("label") or "")
            self.sync.set_status(f"{label} · {round((m.progress.get('fraction') or 0) * 100)} %", "running")
        elif m.phase in PHASES:
            self.sync.set_status(T(PHASES[m.phase]), "running")
        if ev.get("kind") in ("video", "audio", "start"):
            self.review_timer.start()
        self.redraw()

    def _done(self, code: int) -> None:
        self.job = None
        self.model.live = False
        if self.cuda_job:
            self.cuda_job = False
            self.sync.set_status(T("Finished") if code == 0 else T("Finished with an error (code {0})", code), "ok" if code == 0 else "bad")
            self.toast(T("CUDA component installed." if code == 0 else "The CUDA component could not be installed: see the log."), 6000)
            self.load_system(True)
            self.refresh()
            return
        if code == 0:
            self.sync.set_status(T("Finished"), "ok")
        else:
            self.sync.set_status(T("Finished with an error (code {0})", code), "bad")
        self.check_analysis()
        self.refresh()

    # --- the bar, the preview, See and Listen
    def redraw(self) -> None:
        m, s = self.model, self.sync
        s.summary.setText(m.summary())
        s.play.setEnabled(bool(m.duration) and self.opts.has_analysis)
        s.whole.setEnabled(s.bar.view is not None)
        s.bar.update()

    def bar_changed(self) -> None:
        self.sync.whole.setEnabled(self.sync.bar.view is not None)

    def highlight(self, a, b) -> None:
        self.sync.bar.highlight = None if a is None else (a, b)
        self.sync.bar.update()

    def show_frames(self, t: float) -> None:
        V = self.opts.V
        FramesDialog(self, t, V.get("source") or "", V.get("reference") or "", self.opts.analysis_path(), self.model).open()

    def listen(self, t: float) -> None:
        self.sync.bar.mark = t
        self.play(t)

    def play(self, t: float) -> None:
        """The preview window plays the synced film from the original files, from t."""
        from ..data import find_analysis

        V = self.opts.V
        if not V.get("reference"):
            return
        found = find_analysis(self.opts.analysis_path(), V["reference"], V.get("source") or "", *self.opts.audio_tracks())
        if not found.get("ok"):
            self.toast(T("There is no analysis for these videos yet."), 6000)
            return
        d = json.loads(Path(found["path"]).read_text(encoding="utf-8"))
        source = V.get("source") if V.get("source") and Path(V["source"]).is_file() else d["source"]["path"]
        reference = V["reference"] if Path(V["reference"]).is_file() else d["reference"]["path"]
        d["eq_auto"] = V.get("reference_eq", "auto") != "off"
        d["polarity_option"] = V.get("source_polarity", "auto")  # (the polarity of the source audio)  # (the automatic equalization of the reference audio)
        if self.preview is None:
            from ...playback.preview import PreviewWindow

            self.preview = PreviewWindow(self)
        self.preview.open(d, source, reference, max(0.0, t), V.get("pitch", "keep") == "keep", bool(V.get("silent_gaps")), i18n.language())
        self.sync.bar.playhead = max(0.0, t)
        self.player_timer.start()
        self._poll_player()

    def _poll_player(self) -> None:
        p = self.preview
        on = p is not None and p.running()
        bar = self.sync.bar
        bar.playhead = p.player.pos if on else None
        if not on:
            self.player_timer.stop()
            bar.mark = None  # the preview window closed: the marker goes too
        bar.update()

    def open_editor(self) -> None:
        """The editor, as a screen of this window in place of the analysis view (← Back / Esc returns)."""
        from ..data import analysis_model
        from ..editor import EditorScreen

        if self.editor is not None:
            self.stack.setCurrentWidget(self.editor)
            return
        V = self.opts.V
        data = analysis_model(self.opts.analysis_path(), V.get("reference") or "", V.get("source") or "", *self.opts.audio_tracks())
        if not data.get("ok"):
            self.toast(T("There is no analysis for these videos yet."), 5000)
            return
        if self.preview is not None:
            self.preview.close()  # one sound at a time
        for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
            if dlg is not None:
                dlg.close_overlay()
        w = EditorScreen(data, V.get("pitch", "keep") == "keep", bool(V.get("silent_gaps")), V.get("reference_eq", "auto") != "off",
                         V.get("source_polarity", "auto"))  # fmt: skip
        w.saved.connect(self.check_analysis)
        w.back.connect(self.close_editor)
        w.pitch_changed.connect(lambda keep: self.changed("pitch", "keep" if keep else "speed", render=True))
        self.editor = w
        self.stack.addWidget(w)
        self.stack.setCurrentWidget(w)
        w.timeline.setFocus()

    def close_editor(self) -> None:
        w, self.editor = self.editor, None
        if w is None:
            return
        self.stack.setCurrentIndex(0)
        self.stack.removeWidget(w)
        w.deleteLater()
        self.check_analysis()

    def options_window(self, d: str) -> None:
        e = next(x for x in EXPORTS if x["d"] == d)
        if self.options_dlg is not None:
            self.options_dlg.close_overlay()
            self.options_dlg.deleteLater()
        self.options_dlg = OptionsDialog(self, e)
        self.options_dlg.open()

    def open_advanced(self) -> None:
        if self.advanced_dlg is None:
            self.advanced_dlg = AdvancedDialog(self)
        else:
            self.advanced_dlg.render()
        self.advanced_dlg.open()

    def open_log(self) -> None:
        if self.log_dlg is None:
            self.log_dlg = LogDialog(self)
        self.log_dlg.set_command(self.command)
        self.log_dlg.errors.setText(self.errors)
        self.log_dlg.log.setPlainText("\n".join(self.lines))
        self.log_dlg.open()
        self.log_dlg.log.verticalScrollBar().setValue(self.log_dlg.log.verticalScrollBar().maximum())
