"""One option of the program as a row of the window (OptionRow): its label, its control (check box, choice, number, text, file, list) and its help."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import theme
from ..i18n import T
from ..options import (
    BITRATE_CODEC,
    BITRATES,
    CHOICE_NAMES,
    DIALOGS,
    EXPORT_MAIN,
    LABELS,
    NAME_HINTS,
    ON_CARDS,
    SUB_LISTS,
    TRACKS,
    auto_bitrate,
    file_name,
    kind_of,
    split_sub,
)
from .common import clear, combo, muted

if TYPE_CHECKING:
    from .window import AnalysisView


class OptionRow(QWidget):
    """One option: its label and flag, its control, its help.
    ``card``: on a video card (the control alone)."""

    def __init__(self, view: AnalysisView, d: str, card: bool = False, line: bool = True):
        super().__init__()
        self.view, self.d, self.card = view, d, card
        self.setObjectName("row")
        if not card:
            self.setAttribute(Qt.WA_StyledBackground, True)
            self.setStyleSheet("QWidget#row { border-top:1px solid #272b32; }" if line else "")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0 if card else 9, 0, 0 if card else 9)
        self.lay.setSpacing(5)
        self.render()

    def render(self) -> None:
        clear(self.lay)
        v, d = self.view, self.d
        o, V = v.opts.opts[d], v.opts.V
        if not self.card:
            head = QHBoxLayout()
            name = QLabel(T(LABELS.get(d, d)))
            name.setStyleSheet("font-size:13px; font-weight:500;")
            head.addWidget(name)
            head.addStretch(1)
            if o.get("flag"):
                head.addWidget(muted("--mkv-tracks" if d == "mkv_subs" else o["flag"], "flag"))
            self.lay.addLayout(head)
        line = QHBoxLayout()
        line.setSpacing(6)
        self.lay.addLayout(line)
        c, val = kind_of(o), V[d]
        if d == "mkv_subs":  # the MKV: all its tracks (the synced subtitles among them)
            from .mkvtracks import MkvTracks

            self.lay.addWidget(MkvTracks(v))
            self.set_off(not v.opts.is_active(d))
            return
        if d in BITRATE_CODEC:  # a list of the usual bitrates, the automatic one first with its value
            line.addWidget(self._bitrate(val), 1)
        elif d in SUB_LISTS:
            self._sub_list(SUB_LISTS[d])
        elif d == "pitch":  # under the Export title: the choice alone
            line.addWidget(self._combo(val), 1)
            self.setToolTip(o.get("help") or "")
        elif c == "pos":
            line.addWidget(self._text(val, T("video path")), 1)
            line.addWidget(self._pick())
        elif c == "bool":
            box = QCheckBox(T("enable"))
            box.setChecked(bool(val))
            box.toggled.connect(lambda on: v.changed(d, on, render=True))
            line.addWidget(box)
            line.addStretch(1)
        elif c == "value":
            if d in TRACKS:
                line.addWidget(self._tracks(val))  # (as wide as its entries)
                line.addStretch(1)
            elif o.get("choices"):
                line.addWidget(self._combo(val), 1)
            else:
                line.addWidget(self._text(val, "", number=o.get("type") in ("int", "float")), 1)
            if v.opts.changed(d):
                line.addWidget(muted("●", "modified"))
                back = QPushButton(f"↺ {o.get('default')}")
                back.setToolTip(T("Back to the default value"))
                back.clicked.connect(lambda: v.reset(d))
                line.addWidget(back)
        elif c == "toggle":
            line.addWidget(self._on(val["on"]))
            if o.get("choices"):
                line.addWidget(self._combo(val["val"]), 1)
            else:
                hint = T("path") if o.get("type") == "path" else T("value")
                line.addWidget(self._text(val["val"], "" if o.get("type") in ("int", "float") else hint), 1)
                if d in DIALOGS and o.get("type") not in ("int", "float"):
                    line.addWidget(self._pick())
        elif c == "named":
            if d not in EXPORT_MAIN:
                line.addWidget(self._on(val["on"]))
            line.addWidget(self._text(val["val"], T(NAME_HINTS.get(d, "empty = automatic name next to the reference"))), 1)
            if d in DIALOGS:
                line.addWidget(self._pick())
        elif c == "list":
            self._list(line, val)
        if not self.card and d not in ON_CARDS and o.get("help"):
            self.lay.addWidget(muted(o["help"], "help"))
        self.set_off(not v.opts.is_active(d))

    def set_off(self, off: bool) -> None:
        """An option that makes no sense now (.row.off: faded and not usable)."""
        if self.property("off") != off:
            self.setProperty("off", off)
            if off:
                fx = QGraphicsOpacityEffect(self)
                fx.setOpacity(0.4)
                self.setGraphicsEffect(fx)
            else:
                self.setGraphicsEffect(None)
            self.setEnabled(not off)

    # --- controls
    def _combo(self, val) -> QComboBox:
        d, o = self.d, self.view.opts.opts[self.d]
        box = combo(full=True)
        names = CHOICE_NAMES.get(d, {})
        for x in o["choices"]:
            box.addItem(self._choice_text(d, x, names), x)
        box.setCurrentIndex(max(0, box.findData(str(val))))
        box.activated.connect(lambda _i: self.view.changed(d, box.currentData(), render=True))
        return box

    def _choice_text(self, d: str, x: str, names: dict) -> str:
        """The name of a choice; the automatic polarity of the source audio says what the analysis detected."""
        if d == "source_polarity" and x == "auto":
            a = getattr(self.view, "analysis_info", None) or {}
            if a.get("ok"):
                pol = a.get("source_polarity")
                if pol is None:
                    return T("Automatic (not detected: analyse again)")
                return T("Automatic (detected: inverted)" if int(pol) < 0 else "Automatic (detected: normal)")
        return T(names.get(x, x))

    def _bitrate(self, val) -> QComboBox:
        v, d = self.view, self.d
        codec = v.opts.V.get(BITRATE_CODEC[d])
        audio = (v.opts.info.get("source") or {}).get("audio") or []
        try:
            channels = audio[int(v.opts.V.get("source_track") or 0)].get("channels")
        except (ValueError, IndexError):
            channels = None
        auto = auto_bitrate(codec, channels)
        box = combo(full=True)
        box.addItem(T("Automatic ({0} kbps)", auto) if auto else T("Automatic"), "")
        rates = list(BITRATES.get(codec, []))
        try:
            mine = int(float(str(val["val"]).lower().rstrip("kbps/ ").rstrip("k"))) if val["on"] and str(val["val"]).strip() else None
        except ValueError:
            mine = None
        if mine and mine not in rates:  # (a value given by hand earlier: kept)
            rates = sorted(rates + [mine])
        for r in rates:
            box.addItem(f"{r} kbps", f"{r}k")
        box.setCurrentIndex(max(0, box.findData(f"{mine}k")) if mine else 0)

        def chosen(_i: int) -> None:
            value = box.currentData()
            if value:
                v.opts.V[d]["val"] = value
                v.switched(d, True)
            else:
                v.switched(d, False)
            v.update_exports()  # (the summary on the card)

        box.activated.connect(chosen)
        return box

    def _tracks(self, val) -> QWidget:
        info = self.view.opts.info.get(TRACKS[self.d]) or {}
        if not info.get("audio"):
            return self._text(val, "", number=True)
        box = combo()
        for a in info["audio"]:
            text = f"{a['n']} · {a.get('language')} · {a.get('codec')} {a.get('channels') or ''}ch" + (f" · {a['title']}" if a.get("title") else "")
            box.addItem(text, str(a["n"]))
        box.setCurrentIndex(max(0, box.findData(str(val))))
        box.activated.connect(lambda _i: self.view.changed(self.d, box.currentData(), render=True))
        return box

    def _text(self, val, hint: str, number: bool = False) -> QLineEdit:
        box = QLineEdit(str(val))
        box.setCursorPosition(0)  # (the start of a long path is seen)
        box.setPlaceholderText(hint)
        if number:
            box.setMaximumWidth(110)
        # (one line: a pasted line break is dropped)
        box.textEdited.connect(lambda t: self.view.changed(self.d, t.replace("\r", "").replace("\n", ""), render=False))
        box.editingFinished.connect(lambda: self.view.finished(self.d))
        return box

    def _on(self, on: bool) -> QCheckBox:
        box = QCheckBox()
        box.setChecked(bool(on))
        box.setToolTip(T("enable"))
        box.toggled.connect(lambda c: self.view.switched(self.d, c))
        return box

    def _pick(self) -> QPushButton:
        b = QPushButton("…")
        b.setToolTip(T("Choose"))
        b.setFixedWidth(36)
        b.clicked.connect(lambda: self.view.choose(self.d))
        return b

    def _list(self, line, val) -> None:
        v, d = self.view, self.d
        add = QPushButton(T("+ Add file…"))
        add.setToolTip(v.opts.opts[d].get("help") or "")
        add.clicked.connect(lambda: v.choose(d))
        if self.card:  # the button, a note under it, then the files added
            line.addWidget(add)
            line.addStretch(1)
            note = muted(v.card_note(d))
            note.setStyleSheet(f"color:{theme.MUTED}; font-size:12px;")
            note.setContentsMargins(0, 4, 0, 2)
            self.lay.addWidget(note)
        for i, x in enumerate(val):
            path, lang, forced = split_sub(x)
            row = QHBoxLayout()
            if self.card:
                name = QLabel(file_name(path))
                name.setToolTip(path)
                name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                row.addWidget(name, 1)
            else:
                box = QLineEdit(path)
                box.editingFinished.connect(lambda i=i, b=box: v.sub_part(d, i, "path", b.text().strip()))
                row.addWidget(box, 1)
            lg = QLineEdit(lang)
            lg.setPlaceholderText(T("language"))
            lg.setMaxLength(3)
            lg.setFixedWidth(64)
            lg.editingFinished.connect(lambda i=i, b=lg: v.sub_part(d, i, "lang", b.text().strip()))
            row.addWidget(lg)
            fc = QCheckBox(T("forced"))
            fc.setChecked(forced)
            fc.toggled.connect(lambda c, i=i: v.sub_part(d, i, "forced", c))
            row.addWidget(fc)
            rm = QPushButton("✕")
            rm.setToolTip(T("Remove"))
            rm.setFixedWidth(32)
            rm.clicked.connect(lambda _c=False, i=i: v.remove_item(d, i))
            row.addWidget(rm)
            self.lay.addLayout(row)
        if not self.card:
            line.addWidget(add)
            line.addStretch(1)

    def _sub_list(self, which: str) -> None:
        v = self.view
        items, off = v.opts.sub_items(), v.opts.V["subs_off"].get(which) or []
        if not items:
            self.lay.addWidget(muted(T("The source has no subtitles and none have been added.")))
            return
        for it in items:
            if it["text"]:
                box = QCheckBox(it["label"])
                box.setChecked(it["key"] not in off)
                box.toggled.connect(lambda c, k=it["key"]: v.sub_ticked(which, k, c))
                self.lay.addWidget(box)
            else:
                box = QCheckBox(f"{it['label']}  ({T('cannot be synced')})")
                box.setEnabled(False)
                self.lay.addWidget(box)
        text = "The reference's own subtitles always stay in the MKV." if which == "mkv" else "Saved as separate files, each in its own format (SRT/ASS, PGS .sup, VobSub .idx + .sub)."
        self.lay.addWidget(muted(T(text), "help"))
