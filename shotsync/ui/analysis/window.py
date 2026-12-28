"""The main window (AnalysisView): the two videos, the sync bar, the points to review and the outputs; it runs the analysis and the exports, and opens the preview and the editor in its place."""

from __future__ import annotations

import json

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QMainWindow,
    QStackedWidget,
)

from .. import i18n, prefs
from ..i18n import T
from ..options import (
    Options,
    file_name,
    q,
)
from ..syncmodel import SyncModel
from ..widgets import Toast
from .common import EXTRA_STYLE, read_options
from .options_logic import WindowOptions
from .page import WindowPage
from .running import WindowRunning
from .updating import WindowUpdates


class AnalysisView(WindowPage, WindowOptions, WindowRunning, WindowUpdates, QMainWindow):
    """The main window: the videos, the sync bar, the points to review, the outputs, the settings."""

    _probed = Signal(str, object, object)  # side, info (or error text), thumbnail bytes

    def __init__(self, options: list, program: str, python: str):
        super().__init__()
        self.opts = Options(options)
        self.program, self.python = program, python
        self.settings = prefs.settings()
        try:
            self.opts.load(json.loads(self.settings.value("options", "null") or "null"))
        except ValueError:
            self.opts.load(None)
        for side in ("source", "reference"):
            self.opts.V[side] = str(self.opts.V.get(side) or "").replace("\r", "").replace("\n", "")
        self.analysis_info = None
        self.model = SyncModel()
        self.job = None  # the analysis or export running
        self.lines = []
        self.last_replace = False
        self.analysed = False
        self.preview = None
        self.editor = None
        self.system = {}  # what this computer has (data.system_info), for Performance
        self.cuda_job = False
        self.perf_sent = None
        self.options_dlg = self.advanced_dlg = self.log_dlg = None
        self.update_found = None  # a newer version on GitHub (updating.py)
        self.previous = {s: (self.opts.V.get(s) or "").strip() for s in ("source", "reference")}
        self._probed.connect(self._show_probe)
        self.probed = {}  # what was read of each video (info, frame), to draw its card again (language)
        self.setWindowTitle("ShotSync")
        self.setStyleSheet(EXTRA_STYLE)
        self.stack = QStackedWidget()  # the analysis view, and the editor in its place while it is open
        self.stack.addWidget(self._build_page())
        self.setCentralWidget(self.stack)
        self.toast_label = Toast(self)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.setInterval(400)
        self.save_timer.timeout.connect(self.save)
        self.review_timer = QTimer(self)  # the list "To review" made again at most twice a second while it runs
        self.review_timer.setSingleShot(True)
        self.review_timer.setInterval(500)
        self.review_timer.timeout.connect(lambda: self.review.render())
        self.player_timer = QTimer(self)  # where the preview is playing (the blue line)
        self.player_timer.setInterval(400)
        self.player_timer.timeout.connect(self._poll_player)
        self.opts.update_auto_names()
        for s in ("source", "reference"):
            if self.opts.V.get(s):
                self.probe(s)
        self.check_analysis()
        self.refresh()
        self.load_system()
        QTimer.singleShot(4000, self.auto_update_check)  # (new versions: at most once a day, in the background)



























    # --- the saved analysis
    def check_analysis(self) -> None:
        from ..data import find_analysis

        V, o = self.opts.V, self.opts
        o.has_analysis, self.analysis_info, o.forced = False, None, None
        if V.get("reference"):
            try:
                j = find_analysis(o.analysis_path(), V.get("reference") or "", V.get("source") or "", *o.audio_tracks())
                o.has_analysis, self.analysis_info = bool(j.get("ok")), j
                o.forced = j.get("forced") if j.get("ok") else None  # (the S1 track of the editor: one more subtitle)
            except Exception:  # noqa: BLE001
                pass
        self.update_subtitle()
        self.render("source_polarity")  # (its automatic choice says what this analysis detected)
        if self.job is None:  # the saved analysis on the bar
            from ..data import analysis_model

            try:
                j = analysis_model(o.analysis_path(), V.get("reference") or "", V.get("source") or "", *o.audio_tracks()) if V.get("reference") else {"ok": False}
            except Exception:  # noqa: BLE001
                j = {"ok": False}
            self.sync.bar.mark = None
            self.model.load(j)
            self.review.render()
        self.redraw()
        self.refresh()

    def update_subtitle(self) -> None:
        """What is open, next to the name of the program."""
        V, o = self.opts.V, self.opts
        name = file_name(V.get("reference") or "")
        a = self.analysis_info or {}
        if not V.get("reference"):
            text = T("Choose the two versions")
        elif o.has_analysis:
            text = (T("{0} · analysis saved {1} (source: {2})", name, a.get("date"), a.get("source")) if a.get("source")
                    else T("{0} · analysis saved {1}", name, a.get("date")))  # fmt: skip
        else:
            text = T("{0} · not analysed yet", name)
        self.subtitle.setText(text)

    # --- buttons, command, saving
    def refresh(self) -> None:
        o = self.opts
        for r in self.all_rows():
            r.set_off(not o.is_active(r.d))
        exp, ana = o.build("export"), o.build("analyse")
        n = len(o.selected_exports())
        if n == 0:
            text = T("Choose what to export")
        elif o.has_analysis:
            text = T("Export 1 item" if n == 1 else "Export {0} items", n)
        else:
            text = T("Analyse and export 1 item" if n == 1 else "Analyse and export {0} items", n)
        self.export_btn.setText(text)
        running = self.job is not None
        self.export_btn.setEnabled(not exp[1] and not running)
        self.analyse_btn.setText(T("Analyse again" if o.has_analysis else "Analyse"))
        self.analyse_btn.setEnabled(not ana[1] and not running)
        self.edit_btn.setEnabled(o.has_analysis and not running)
        self.cancel_btn.setEnabled(running)
        args, errors = exp if n else ana
        self.command = " ".join(q(x) for x in [self.python, self.program] + args)
        self.errors = " · ".join(errors)
        self.log_btn.set_dot(bool(self.errors))
        self.adv_btn.set_dot(o.advanced_changed())
        if self.log_dlg is not None:
            self.log_dlg.set_command(self.command)
            self.log_dlg.errors.setText(self.errors)
        self.save_timer.start()
        self.send_performance()

    def save(self) -> None:
        self.settings.setValue("options", json.dumps(self.opts.V))

    def set_language(self, code: str) -> None:
        """The language, changed in this same window: its contents are made again with the texts (and the help
        of the options) of the other language, with the screen frozen meanwhile, so nothing flickers. What is
        open stays: the videos, the bar (zoom, view, marker), the list, the preview, a job running."""
        if code == i18n.language():
            return
        self.save()
        self.settings.setValue("lang", code)
        i18n.set_language(code)
        self.setUpdatesEnabled(False)
        try:
            for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
                if dlg is not None:
                    dlg.hide()
                    dlg.deleteLater()
            self.options_dlg = self.advanced_dlg = self.log_dlg = None
            old = Options(read_options(code))  # the same values, the help texts of the other language
            old.V, old.info, old.has_analysis, old.auto_project = self.opts.V, self.opts.info, self.opts.has_analysis, self.opts.auto_project
            old.auto_names = self.opts.auto_names
            self.opts = old
            bar = self.sync.bar
            keep = (bar.view, bar.mark, bar.playhead, self.review.show_all, self.sync.status.text(), self.sync.status.styleSheet())
            page = self.stack.widget(0)
            self.stack.insertWidget(0, self._build_page())
            self.stack.removeWidget(page)
            page.deleteLater()
            self.stack.setCurrentWidget(self.editor if self.editor is not None else self.stack.widget(0))
            bar = self.sync.bar
            bar.view, bar.mark, bar.playhead, self.review.show_all = keep[:4]
            if self.job is not None:  # (the next line of the program writes it in the new language)
                self.sync.status.setText(keep[4])
                self.sync.status.setStyleSheet(keep[5])
            for side, (info, img) in self.probed.items():
                self._show_probe(side, info, img)
            self.update_subtitle()
            self.review.render()
            self.redraw()
            self.refresh()
        finally:
            self.setUpdatesEnabled(True)

    def toast(self, text: str, ms: int = 2500) -> None:
        self.toast_label.show_text(text, ms)

    def closeEvent(self, e) -> None:
        if self.editor is not None:  # the editor open: its changes not saved first
            if not self.editor.confirm_leave():
                e.ignore()
                return
            self.editor.stop()
        if self.job is not None:
            self.job.cancel()
        if self.preview is not None:
            self.preview.close()
        self.save()
        for dlg in (self.options_dlg, self.advanced_dlg, self.log_dlg):
            if dlg is not None:
                dlg.close_overlay()
        super().closeEvent(e)
