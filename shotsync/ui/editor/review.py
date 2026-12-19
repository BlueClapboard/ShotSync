"""The "To review" list in the editor: a narrow panel at the right of the pictures, shown and hidden with its button
above the timeline (it remembers how it was left). A click on a row takes the playhead and the view of the timeline
to that point; its box marks it as checked (kept in the analysis, apart from the edits: no undo, nothing to save)."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import prefs, theme
from ..i18n import T
from ..syncbar import CHIP

DONE_COLOR = "#6b717c"  # (a point already checked: grey and crossed out)


def review_key(x: dict) -> str:
    """How a point is known again (the analysis keeps the checked ones by it): its kind and its time."""
    return f"{x['cls']}@{float(x['a']):.3f}"


class ReviewRow(QFrame):
    """A point: its box (checked), its time and its kind; the explanation, on the row under the mouse."""

    def __init__(self, panel: ReviewPanel, x: dict, tc: str, done: bool):
        super().__init__()
        self.panel, self.x = panel, x
        self.setObjectName("rrow")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(x["what"])
        h = QHBoxLayout(self)
        h.setContentsMargins(6, 4, 6, 4)
        h.setSpacing(8)
        self.box = QCheckBox()
        self.box.setChecked(done)
        self.box.setToolTip(T("Checked"))
        self.box.toggled.connect(lambda on: panel.set_done(self, on))
        self.time = QLabel(tc)
        self.time.setFixedWidth(74)
        self.kind = QLabel(x["type"])
        h.addWidget(self.box)
        h.addWidget(self.time)
        h.addWidget(self.kind)
        h.addStretch(1)
        self.style(done, False)

    def style(self, done: bool, current: bool) -> None:
        self.setStyleSheet(
            f"QFrame#rrow {{ background:{'#2a3140' if current else 'transparent'}; border-radius:5px; }}"
        )
        self.time.setStyleSheet(f"color:{DONE_COLOR if done else '#c9ced6'}; font-size:12px;")
        col = DONE_COLOR if done else CHIP.get(self.x["cls"], "#c9ced6")
        self.kind.setStyleSheet(f"color:{col}; font-size:12px; font-weight:600;"
                                + (" text-decoration: line-through;" if done else ""))  # fmt: skip

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self.panel.go(self)


class ReviewPanel(QFrame):
    """The panel. ``ed``: the editor (its analysis, the timeline, _seek and the information line)."""

    def __init__(self, ed):
        super().__init__()
        self.ed, self.rows, self.current = ed, [], None
        from ..syncmodel import SyncModel

        sm = SyncModel()
        sm.load(ed.data)
        self.tc = sm.tc
        self.items = sm.review_items(bool(ed.silent_gaps))[0] if (sm.audio_final or sm.segments) else []
        self.done = set(ed.analysis.get("review_checked") or [])
        self.setObjectName("review")
        self.setStyleSheet(
            f"QFrame#review {{ background:#1b1f26; border:1px solid {theme.BORDER}; border-radius:8px; }}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 8, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        self.title = QLabel()
        head.addWidget(self.title, 1)
        close = QPushButton("✕")
        close.setFlat(True)
        close.setFocusPolicy(Qt.NoFocus)
        close.setToolTip(T("Hide the list"))
        close.setStyleSheet(
            f"QPushButton {{ border:0; background:transparent; color:{theme.MUTED}; padding:0 4px; }}"
        )
        close.clicked.connect(lambda: self.set_shown(False))
        head.addWidget(close)
        lay.addLayout(head)
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 6, 0)
        col.setSpacing(1)
        for x in self.items:
            r = ReviewRow(self, x, sm.tc(x["a"]), review_key(x) in self.done)
            self.rows.append(r)
            col.addWidget(r)
        if not self.items:
            empty = QLabel(T("Nothing to review"))
            empty.setStyleSheet(f"color:{theme.MUTED};")
            col.addWidget(empty)
        col.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidget(inner)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        lay.addWidget(self.scroll, 1)
        # as wide as its rows (nothing more: the pictures keep the room)
        self.setFixedWidth(
            inner.sizeHint().width() + 12 + 8 + self.scroll.verticalScrollBar().sizeHint().width() + 4
        )
        self.button = QPushButton()
        self.button.setCheckable(True)
        self.button.setFocusPolicy(Qt.NoFocus)
        self.button.setToolTip(
            T("The points to review of the analysis: a click takes you there; tick them as you check them")
        )
        self.button.toggled.connect(self.set_shown)
        self.counts()
        self.set_shown(prefs.settings().value("editor/review", "false") in (True, "true"))

    def counts(self) -> None:
        n, d = len(self.items), sum(1 for x in self.items if review_key(x) in self.done)
        self.title.setText(
            f"<b style='color:{theme.TEXT}'>{T('To review')}</b> <span style='color:{theme.MUTED}'>{d}/{n}</span>"
        )
        self.button.setText(f"☰ {T('To review')} · {d}/{n}")

    def set_shown(self, on: bool) -> None:
        on = bool(on)
        self.setVisible(on)
        if self.button.isChecked() != on:
            self.button.blockSignals(True)
            self.button.setChecked(on)
            self.button.blockSignals(False)
        prefs.settings().setValue("editor/review", "true" if on else "false")

    def go(self, row: ReviewRow) -> None:
        """The playhead and the view of the timeline to the point; its explanation in the information line."""
        if self.current is not None and self.current in self.rows:
            self.current.style(review_key(self.current.x) in self.done, False)
        self.current = row
        row.style(review_key(row.x) in self.done, True)
        self.ed.go_to_review(row.x)

    def set_done(self, row: ReviewRow, on: bool) -> None:
        """Checked (or not): kept in the analysis at once, apart from the edits."""
        k = review_key(row.x)
        (self.done.add if on else self.done.discard)(k)
        row.style(on, row is self.current)
        self.counts()
        p = Path(self.ed.data["raw"]["path"])
        try:
            from ...utils import write_text_whole

            d = json.loads(p.read_text(encoding="utf-8"))
            keys = {review_key(x) for x in self.items}
            kept = sorted(
                self.done | (set(d.get("review_checked") or []) - keys)
            )  # (others of the file stay)
            if kept:
                d["review_checked"] = kept
            else:
                d.pop("review_checked", None)
            write_text_whole(p, json.dumps(d, ensure_ascii=False, indent=1))
            self.ed.analysis["review_checked"] = kept
        except (OSError, ValueError) as e:
            self.ed._message(T("The analysis cannot be saved now.") + f" ({e})")
