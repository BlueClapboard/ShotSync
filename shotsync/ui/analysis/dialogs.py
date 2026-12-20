"""The windows that open over the main window: the options of an output, the advanced settings (with tabs) and the log with the command."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from ..i18n import T
from ..widgets import FlowLayout, Overlay
from .common import clear, muted
from .compact import COMPACT, CompactHead
from .rows import OptionRow

if TYPE_CHECKING:
    from .window import AnalysisView


FULL_WIDTH = {"mkv_subs"}  # options drawn across both columns (the tracks of the MKV)


class RowsOverlay(Overlay):
    """A window of option rows over the program window (the options of one output; the advanced settings)."""

    def __init__(self, view: AnalysisView, title: str, width: int = 900, drawer: bool = False, columns: int = 1):
        super().__init__(view, title, width, drawer, 0.45 if drawer else 0.6, full_height=False)
        self.view, self.columns = view, columns
        self.top = QVBoxLayout()
        self.top.setContentsMargins(0, 0, 0, 0)
        self.top.setSpacing(0)
        self.lay.addLayout(self.top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        self.inner = QWidget()
        self.body = QGridLayout(self.inner)
        self.body.setContentsMargins(22, 6 if not drawer else 8, 22, 10 if not drawer else 22)
        self.body.setHorizontalSpacing(28)
        self.body.setVerticalSpacing(0)
        for c in range(columns):  # (two columns of the same width)
            self.body.setColumnStretch(c, 1)
        self.scroll.setWidget(self.inner)
        self.lay.addWidget(self.scroll, 1)
        self.rows = []

    def fill(self, ds: list, extra: QWidget | None = None) -> None:
        clear(self.body)
        n = 0
        if extra is not None:
            self.body.addWidget(extra, 0, 0, 1, self.columns)
            n = 1
        cols = self.columns if self.panel_w >= 2 * 380 + 28 + 44 else 1
        self.rows = []
        k = 0
        for d in [d for d in ds if d in self.view.opts.opts]:
            # (a line above every row; in the drawer, not above the first one)
            if d == "mkv_subs":  # (the MKV tracks: the table alone, no title)
                r = OptionRow(self.view, d, card=True)
                r.setContentsMargins(0, 12, 0, 4)
            else:
                r = OptionRow(self.view, d, line=self.columns > 1 or k > 0)
            self.rows.append(r)
            if d in FULL_WIDTH:  # (a row of its own, across the columns)
                k += (cols - k % cols) % cols
                self.body.addWidget(r, n + k // cols, 0, 1, cols, Qt.AlignTop)
                k += cols
            else:
                self.body.addWidget(r, n + k // cols, k % cols, Qt.AlignTop)
                k += 1
        self.body.setRowStretch(n + (k + cols - 1) // cols, 1)
        if self.isVisible():
            self.place()

    def place(self) -> None:
        if self.drawer:
            super().place()
            return
        self.setGeometry(self.host.rect())
        r = self.rect()
        w = min(self.panel_w, r.width() - 48)
        self.inner.setFixedWidth(w - 12)
        body = 0 if self.scroll.isHidden() else self.inner.sizeHint().height()
        need = 64 + self.top.sizeHint().height() + body + self.foot_h()
        self.inner.setMinimumWidth(0)
        self.inner.setMaximumWidth(16777215)
        h = min(need, r.height() - 48)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)

    def foot_h(self) -> int:
        return 0


class OptionsDialog(RowsOverlay):
    """The options of one output: its rows in two columns, "Export this output" and Done."""

    def __init__(self, view: AnalysisView, e: dict):
        compact = e["d"] in COMPACT  # a compact head (the MKV with its tracks; the project with its body)
        width = {"mkv": 1100, "audio": 780}.get(e["d"], 900)
        super().__init__(view, T(e["title"]), width, columns=1 if compact else 2)
        self.e = e
        enable = QWidget()
        enable.setObjectName("enable")
        enable.setAttribute(Qt.WA_StyledBackground, True)
        enable.setStyleSheet(f"QWidget#enable {{ border-bottom:1px solid {theme.BORDER}; }}")
        el = QHBoxLayout(enable)
        el.setContentsMargins(22, 0, 22, 10)
        self.enable = QCheckBox(T("Export this output"))
        self.enable.setStyleSheet("font-weight:500;")
        self.enable.setChecked(bool(view.opts.V[e["d"]]["on"]))
        self.enable.toggled.connect(lambda c: view.switched(e["d"], c))
        el.addWidget(self.enable)
        if compact:  # (its own "Export" box takes the place of this one)
            self.head = CompactHead(view, self, e["d"])
            self.top.addWidget(self.head)
            self.body_w = None
            if e["d"] == "project":
                from .projectmenu import ProjectBody

                self.body_w = ProjectBody(view, self)
                self.top.addWidget(self.body_w)
        else:
            self.top.addWidget(enable)
        foot = QWidget()
        foot.setObjectName("foot")
        foot.setAttribute(Qt.WA_StyledBackground, True)
        foot.setStyleSheet(f"QWidget#foot {{ border-top:1px solid {theme.BORDER}; }}")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(22, 12, 22, 12)
        fl.addStretch(1)
        done = QPushButton(T("Done"))
        done.setProperty("primary", True)
        done.setStyleSheet("min-width:96px; min-height:24px;")
        done.clicked.connect(self.close_overlay)
        fl.addWidget(done)
        self.lay.addWidget(foot)
        if compact:
            self.fill(["mkv_subs"] if e["d"] == "mkv" else [])
            if e["d"] != "mkv":  # (the audio and the project: nothing in the scroll; no empty space)
                self.scroll.hide()
                if e["d"] == "audio":
                    self.head.setStyleSheet("")
            self.rows.insert(0, self.head)  # (drawn again with the others when one of its options changes)
            if self.body_w is not None:
                self.rows.insert(1, self.body_w)
        else:
            self.fill(e["opts"])

    def foot_h(self) -> int:
        return 62


class AdvancedDialog(RowsOverlay):
    """The advanced settings: a panel on the right with tabs."""

    def __init__(self, view: AnalysisView):
        super().__init__(view, T("Advanced settings"), 560, drawer=True)
        self.tab = 0
        tabs = QWidget()
        tabs.setObjectName("tabsrow")
        tabs.setAttribute(Qt.WA_StyledBackground, True)
        tabs.setStyleSheet(f"QWidget#tabsrow {{ border-bottom:1px solid {theme.BORDER}; }}")
        self.tabs = FlowLayout(tabs, 2, 0)
        self.tabs.setContentsMargins(22, 0, 22, 0)
        self.top.addWidget(tabs)
        self.render()

    def render(self) -> None:
        clear(self.tabs)
        o = self.view.opts
        for i, name in enumerate(o.tab_names()):
            dot = any(d in o.opts and o.is_used(d) for d in o.tab_options(i))
            b = QPushButton(T(name) + ("  ●" if dot else ""))
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setChecked(i == self.tab)
            b.clicked.connect(lambda _c=False, i=i: self.select(i))
            self.tabs.addWidget(b)
        names = o.tab_names()
        perf = self.tab < len(names) and names[self.tab] == "Performance"
        self.fill(o.tab_options(self.tab), self.system_box() if perf else None)

    def system_box(self) -> QWidget:
        """What this computer has, and the optional CUDA component."""
        S = self.view.system
        ready = S.get("ready")
        checking = T("checking…")
        hw = [x for x in S.get("decoders") or [] if x not in ("vulkan", "opencl")]
        cuda = checking if S.get("cuda") is None else (T("available ({0})", S["cuda"]) if S.get("cuda") else T("not available (needs an NVIDIA card and CuPy)"))
        rows = [(T("Graphics card"), " · ".join(S.get("gpus") or []) or (T("not found") if ready else checking)),
                (T("Hardware decoders"), ", ".join(hw) or (T("none") if ready else checking)),
                (T("CUDA calculations"), cuda), (T("Logical processors"), str(S.get("processors") or "…"))]  # fmt: skip
        box = QFrame()
        box.setStyleSheet(f"QFrame#sys {{ background:{theme.PANEL2}; border:1px solid {theme.BORDER}; border-radius:8px; }}")
        box.setObjectName("sys")
        grid = QGridLayout(box)
        grid.setContentsMargins(12, 10, 12, 10)
        for i, (k, v) in enumerate(rows):
            grid.addWidget(muted(k, "info"), i, 0)
            val = QLabel(v)
            val.setWordWrap(True)
            grid.addWidget(val, i, 1)
        grid.setColumnStretch(1, 1)
        addon = None
        if ready and S.get("cuda_addon"):
            addon = (T("CUDA component installed in the program folder."), T("Remove"), "remove")
        elif ready and S.get("cuda_offer") and not S.get("cuda"):
            addon = (T("Optional component for NVIDIA cards: measures the audio and compares the signatures on the graphics card. Download of about 1.3 GB."),
                     T("Install CUDA acceleration"), "install")  # fmt: skip
        if addon:
            text = QLabel(addon[0])
            text.setWordWrap(True)
            b = QPushButton(addon[1])
            b.clicked.connect(lambda: self.view.cuda_component(addon[2]))
            grid.addWidget(text, len(rows), 0, 1, 2)
            grid.addWidget(b, len(rows) + 1, 0, 1, 2, Qt.AlignLeft)
        grid.addWidget(self.updates_row(), len(rows) + 2, 0, 1, 2)
        return box

    def updates_row(self) -> QWidget:
        """This version, new versions on GitHub at the start (on / off) and "Check now"."""
        from ... import __version__

        v, S = self.view, self.view.settings
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(muted(T("Version {0}").format(__version__), "info"))
        check = QCheckBox(T("Check for updates at start"))
        check.setChecked(str(S.value("updates/check", "true")).lower() == "true")
        check.toggled.connect(lambda on: S.setValue("updates/check", on))
        lay.addWidget(check, 1)
        now = QPushButton(T("Check now"))
        now.clicked.connect(lambda: v.check_updates(manual=True))
        lay.addWidget(now)
        self.updates_check, self.updates_now = check, now
        return w

    def select(self, i: int) -> None:
        self.tab = i
        self.render()


class LogDialog(Overlay):
    """The command and the log of the program."""

    def __init__(self, view: AnalysisView):
        super().__init__(view, T("Log and command"), 900)
        self.view = view
        body = QVBoxLayout()
        body.setContentsMargins(22, 0, 22, 20)
        body.setSpacing(8)
        self.cmd = QPlainTextEdit()
        self.cmd.setReadOnly(True)
        self.cmd.setStyleSheet(f"QPlainTextEdit {{ background:#101215; border:1px solid {theme.BORDER}; border-radius:6px; padding:5px 7px;"
                               " font-family:Consolas, monospace; font-size:12px; }")  # fmt: skip
        self.cmd.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.cmd.setWordWrapMode(QTextOption.WrapAnywhere)  # (word-break:break-all)
        body.addWidget(self.cmd)
        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.errors = muted("", "error")
        acts.addWidget(self.errors, 1)
        file = QPushButton(T("Log file"))  # (the program's own log: errors and warnings, applog)
        file.setToolTip(T("Opens the folder of the program's log file (errors and warnings), to send it if something goes wrong"))
        file.clicked.connect(self.open_file)
        acts.addWidget(file)
        copy = QPushButton(T("Copy command"))
        copy.clicked.connect(self.copy)
        acts.addWidget(copy)
        reset = QPushButton(T("Reset"))
        reset.setToolTip(T("Back to the default values"))
        reset.clicked.connect(view.reset_all)
        acts.addWidget(reset)
        body.addLayout(acts)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setStyleSheet("QPlainTextEdit { background:#101215; border:0; border-radius:6px; padding:6px; font-family:Consolas, monospace; font-size:12px; }")
        body.addWidget(self.log, 1)
        self.lay.addLayout(body, 1)

    def place(self) -> None:
        self.setGeometry(self.host.rect())
        r = self.rect()
        w, h = min(self.panel_w, r.width() - 48), min(int(r.height() * 0.8), r.height() - 48)
        self.panel.setGeometry((r.width() - w) // 2, (r.height() - h) // 2, w, h)
        self.fit_cmd()

    def set_command(self, text: str) -> None:
        if self.cmd.toPlainText() != text:
            self.cmd.setPlainText(text)
        self.fit_cmd()

    def fit_cmd(self) -> None:
        """As high as the whole command (the box grows with its text)."""
        self.cmd.ensurePolished()
        doc = self.cmd.document()
        fm = self.cmd.fontMetrics()
        # the text width: the box width (panel - margins) - border - padding - document margins
        width = self.panel.width() - 44 - 2 - 14 - 2 * doc.documentMargin()
        lines = 0
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapAnywhere)
        for text in self.cmd.toPlainText().split("\n"):
            layout = QTextLayout(text, self.cmd.font())
            layout.setTextOption(opt)
            layout.beginLayout()
            n = 0
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(max(50, width))
                n += 1
            layout.endLayout()
            lines += max(1, n)
        h = lines * fm.lineSpacing() + 2 * doc.documentMargin() + 12
        self.cmd.setFixedHeight(int(min(self.panel.height() * 0.45, max(34, h))))

    def open_file(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from ... import applog

        applog.folder().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(applog.folder())))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.cmd.toPlainText())
        self.view.toast(T("Command copied"))
