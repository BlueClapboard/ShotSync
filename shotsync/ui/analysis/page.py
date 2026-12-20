"""The page of the main window and the Performance settings (a part of AnalysisView)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import i18n, icons, theme
from ..i18n import T
from ..options import (
    EXPORTS,
)
from ..syncbar import ReviewPanel, SyncPanel
from ..widgets import IconButton, Overlay, Segmented, svg_pixmap
from .cards import ExportCard, VideoCard
from .rows import OptionRow


class WindowPage:
    """The page of the main window: the top bar, the two videos, the sync bar, the list and the outputs; and the Performance settings (what this computer has, the CUDA component)."""

    def _build_page(self) -> QWidget:
        """The analysis view: the top bar, the two videos, the sync bar, the list To review and the outputs
        (made again, in the same window, when the language changes)."""
        page = QWidget()
        page.setObjectName("page")
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._top_bar())
        root.addWidget(self._update_bar())
        body = QHBoxLayout()
        body.setSpacing(0)
        root.addLayout(body, 1)
        main = QVBoxLayout()
        main.setContentsMargins(24, 16, 24, 16)
        main.setSpacing(14)
        body.addLayout(main, 1)
        videos = QGridLayout()
        videos.setSpacing(16)
        self.cards = {s: VideoCard(self, s) for s in ("source", "reference")}
        videos.addWidget(self.cards["source"], 0, 0)
        videos.addWidget(self.cards["reference"], 0, 1)
        videos.setColumnStretch(0, 1)
        videos.setColumnStretch(1, 1)
        main.addLayout(videos)
        self.sync = SyncPanel(self, self.model)
        self.sync.bar.mark_changed.connect(self.redraw)
        self.sync.play.clicked.connect(lambda: self.play(self.sync.bar.mark or 0.0))
        main.addWidget(self.sync)
        self.review = ReviewPanel(self, self.model)
        main.addWidget(self.review, 1)
        body.addWidget(self._side())
        return page

    # --- layout
    def _top_bar(self) -> QWidget:
        """the mark and name of the program, what is open; the language, the log and the settings."""
        bar = QFrame()
        bar.setObjectName("topbar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 12, 24, 12)
        lay.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(svg_pixmap(icons.BRAND, 26))
        lay.addWidget(mark)
        brand = QLabel("ShotSync")
        brand.setObjectName("brand")
        lay.addWidget(brand)
        self.subtitle = QLabel()
        self.subtitle.setStyleSheet(f"color:{theme.MUTED}; font-size:13px;")
        self.subtitle.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.subtitle, 1)
        lay.addSpacing(4)
        self.langs = Segmented([("en", "EN"), ("es", "ES")], i18n.language(), "lang")
        self.langs.setToolTip("Language / Idioma")
        self.langs.chosen.connect(self.set_language)
        lay.addWidget(self.langs)
        lay.setSpacing(10)
        self.log_btn = IconButton(icons.LOG, T("Log and command"), theme.BAD)
        self.log_btn.clicked.connect(self.open_log)
        lay.addWidget(self.log_btn)
        self.adv_btn = IconButton(icons.SETTINGS, T("Advanced settings"), theme.WARN)
        self.adv_btn.clicked.connect(self.open_advanced)
        lay.addWidget(self.adv_btn)
        return bar

    def _side(self) -> QWidget:
        """(aside#export) the pitch, the outputs and the buttons."""
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(340)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(20, 16, 20, 20)
        lay.setSpacing(12)
        head = QLabel(T("Export"))
        head.setProperty("heading", True)
        head.setStyleSheet("min-height:22px;")  # (the height of its line of text)
        pitch = QVBoxLayout()
        pitch.setSpacing(4)
        lab = QLabel(T("Pitch of the source audio"))
        lab.setStyleSheet("color:#c9ced6; font-size:12px; min-height:17px;")
        pitch.addWidget(lab)
        self.pitch = OptionRow(self, "pitch", card=True) if "pitch" in self.opts.opts else QWidget()
        pitch.addWidget(self.pitch)
        lay.addLayout(pitch)  # (above the outputs: the preview and the editor sound with it too)
        lay.addSpacing(6)
        lay.addWidget(head)
        self.export_cards = {e["d"]: ExportCard(self, e) for e in EXPORTS if e["d"] in self.opts.opts}
        for c in self.export_cards.values():
            lay.addWidget(c)
        lay.addStretch(1)

        def pair(a, b):
            row = QHBoxLayout()
            row.setSpacing(10)
            for w in (a, b):  # (.run-buttons button: 38 px high; min-height in the sheet = the text part)
                w.setStyleSheet("min-height:24px;")
                row.addWidget(w)
            lay.addLayout(row)

        self.cancel_btn = QPushButton(T("Cancel"))
        self.cancel_btn.setProperty("danger", True)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        self.analyse_btn = QPushButton()
        self.analyse_btn.clicked.connect(lambda: self.launch("analyse"))
        pair(self.cancel_btn, self.analyse_btn)
        self.edit_btn = QPushButton(T("Edit"))
        self.edit_btn.setToolTip(T("Opens the editor: the analysis on a timeline down to single frames, with the source and reference frames side by side"))
        self.edit_btn.setStyleSheet("font-size:14px; min-height:24px;")
        self.edit_btn.clicked.connect(self.open_editor)
        lay.addWidget(self.edit_btn)
        self.export_btn = QPushButton()
        self.export_btn.setProperty("primary", True)
        self.export_btn.setStyleSheet("font-size:15px; min-height:34px;")
        self.export_btn.clicked.connect(lambda: self.launch("export"))
        lay.addWidget(self.export_btn)
        return side

    # --- Performance: this computer, the CUDA component, the setting of what the window decodes itself
    def load_system(self, refresh: bool = False) -> None:
        from .. import data as server

        if refresh:
            server.SYSTEM.clear()
        self.system = server.system_info()
        d = self.advanced_dlg
        if d is not None and d.isVisible():
            names = self.opts.tab_names()
            if d.tab < len(names) and names[d.tab] == "Performance":
                d.render()
        if not self.system.get("ready"):
            QTimer.singleShot(1500, self.load_system)
        else:
            QTimer.singleShot(0, self.offer_cuda)

    def offer_cuda(self) -> None:
        """The first time: with an NVIDIA card that can use it and the CUDA component not there, it is offered
        once (it can be installed later in Settings > Performance)."""
        S = self.system
        if not (S.get("ready") and S.get("cuda_offer")) or S.get("cuda") or S.get("cuda_addon"):
            return
        if str(self.settings.value("cuda/offered", "false")).lower() == "true":
            return
        if self.job is not None:  # (a process is running: asked when it is free)
            QTimer.singleShot(10000, self.offer_cuda)
            return
        self.settings.setValue("cuda/offered", True)
        if self.confirm(T("CUDA acceleration"),
                        T("Your NVIDIA graphics card can speed up the analysis. It needs an optional component, a "
                          "download of about 1.3 GB.") + "\n\n" + T("You can install it whenever you want in "
                                                                     "Advanced settings > Performance."),
                        T("Install now"), T("Later")):  # fmt: skip
            self.cuda_component("install", asked=True)

    def send_performance(self) -> None:
        if "hw_decode" not in self.opts.V or self.opts.V["hw_decode"] == self.perf_sent:
            return
        from ..data import set_performance

        self.perf_sent = self.opts.V["hw_decode"]
        set_performance({"hw_decode": self.perf_sent})

    def confirm(self, title: str, text: str, ok: str, cancel: str | None = None) -> bool:
        """A question in the program's own style: True with the confirm button, False otherwise."""
        from PySide6.QtCore import QEventLoop

        dlg = Overlay(self, title, 480, closable=False)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setStyleSheet(f"color:{theme.MUTED};")
        body.setContentsMargins(22, 0, 22, 16)
        dlg.lay.addWidget(body)
        foot = QWidget()
        foot.setObjectName("foot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        foot.setStyleSheet(f"QWidget#foot {{ border-top:1px solid {theme.BORDER}; }}")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(22, 12, 22, 12)
        fl.setSpacing(8)
        fl.addStretch(1)
        result, loop = [False], QEventLoop()
        no = QPushButton(cancel or T("Cancel"))
        no.setStyleSheet("min-width:96px; min-height:24px;")
        no.clicked.connect(dlg.close_overlay)
        yes = QPushButton(ok)
        yes.setProperty("primary", True)
        yes.setStyleSheet("min-width:96px; min-height:24px;")
        yes.clicked.connect(lambda: (result.__setitem__(0, True), dlg.close_overlay()))
        fl.addWidget(no)
        fl.addWidget(yes)
        dlg.lay.addWidget(foot)
        dlg.closed.connect(loop.quit)
        dlg.open()
        yes.setFocus()
        loop.exec()
        dlg.deleteLater()
        return result[0]

    def cuda_component(self, action: str, asked: bool = False) -> None:
        """Installs or removes the optional CUDA component (in the program's folder); the installation runs
        as a job, with its progress in the log."""
        import shutil

        from ... import cuda
        from ..data import ROOT_DIR, console_python
        from ..jobs import qt_job

        ask = ((T("Install CUDA acceleration"), T("ShotSync will download CuPy and the NVIDIA CUDA libraries (about 1.3 GB, 2.5 GB once installed) into the program folder. The progress is shown in the log."),
                T("Download and install")) if action == "install" else
               (T("Remove the CUDA component"), T("The CUDA component will be deleted from the program folder. The calculations will be done on the processor."), T("Remove")))  # fmt: skip
        if not asked and not self.confirm(*ask):
            return
        if self.job is not None:
            self.toast(T("a process is already running"), 5000)
            return
        if action == "remove":
            try:
                shutil.rmtree(cuda.ADDON)
            except OSError as e:
                self.toast(str(e), 5000)
                return
            self.load_system(True)
            return
        cmd = [console_python(), "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--upgrade",
               "--reference", cuda.ADDON, cuda.PACKAGE]  # fmt: skip
        job = qt_job(cmd, str(ROOT_DIR))
        job.line.connect(self._line)
        job.done.connect(self._done)
        self.lines = []
        if not job.start():
            self.toast(T("a process is already running"), 5000)
            return
        self.job, self.cuda_job = job, True
        self.sync.set_status(T("Running…"), "running")
        self.toast(T("Installing the CUDA component… The progress is in the log."), 6000)
        self.refresh()
