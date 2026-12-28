"""The forced subtitles in the editor (a part of EditorScreen): the "+ Forced track" button of the Effects panel and
its menu (the reference's subtitle tracks, or an external file timed to the reference), the menu of the header of
S1 (other subtitles, the rule for the lines on the edge of a range, remove the track), the lines read in the
background, the line under the playhead over the picture and in the information line. The track and its lines:
ui/timeline/subs; what is chosen and written: output/forced_subs."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QFileDialog, QMenu

from ...output import forced_subs
from ..i18n import T
from ..timeline.common import tc

TEXT_PATTERNS = "*.srt *.ass *.ssa *.vtt"  # (subtitles of text: the picture ones cannot be split into lines)
RULE_NAMES = {"trim": "Cut at the edge of the range", "half": "Kept if more than half falls in the range",
              "touch": "Kept whole if it touches the range"}  # fmt: skip


class EditorForced:
    """The editor's part for S1."""

    _forced_reading = None  # the origin being read in the background
    _ref_tracks = None  # the subtitle tracks of the reference (ui/data.probe), once asked

    def _forced_setup(self) -> None:
        tl = self.timeline
        tl.forced_menu.connect(self._forced_header_menu)
        tl.forced_changed.connect(self._forced_changed)
        self._forced_ready.connect(self._forced_read, Qt.QueuedConnection)
        F = self.model.model.get("forced_subs")
        if F:
            self._forced_load(F["origin"])

    # --- the subtitles that can be used --------------------------------------------------------------------

    def _reference_tracks(self) -> list:
        if self._ref_tracks is None:
            from ..data import probe

            try:
                self._ref_tracks = probe(self.reference).get("sub_tracks") or []
            except (OSError, RuntimeError, ValueError):
                self._ref_tracks = []
        return self._ref_tracks

    def _origins_menu(self, menu: QMenu) -> None:
        """The reference's tracks (the picture ones greyed: they cannot be split into lines) and "External
        file…"."""
        F = self.model.model.get("forced_subs") or {}
        tracks = self._reference_tracks()
        menu.addSection(T("Subtitles of the reference"))
        if not tracks:
            a = menu.addAction(T("The reference has no subtitles"))
            a.setEnabled(False)
        for t in tracks:
            origin = forced_subs.track_origin(t)
            parts = [f"#{t['n']}", t.get("language") or "und", t.get("codec") or ""]
            if t.get("title"):
                parts.append(f"«{t['title']}»")
            if t.get("forced"):
                parts.append(T("forced"))
            if t.get("lines"):
                parts.append(T("{0} lines", t["lines"]))
            a = menu.addAction(" · ".join(p for p in parts if p))
            if not forced_subs.text_kind(t.get("codec")):
                a.setText(a.text() + "  —  " + T("picture subtitles: they cannot be used"))
                a.setEnabled(False)
                continue
            a.setCheckable(True)
            a.setChecked(forced_subs.same_origin(F.get("origin"), origin))
            a.triggered.connect(lambda _c=False, o=origin: self._forced_use(o))
        menu.addSeparator()
        a = menu.addAction(T("External file… (timed to the reference)"))
        a.triggered.connect(self._forced_file)

    def _forced_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T("Choose subtitles"), str(Path(self.reference).parent),
                                              f"{T('Subtitles')} ({TEXT_PATTERNS});;{T('All files')} (*)")  # fmt: skip
        if path:
            self._forced_use(forced_subs.file_origin(path))

    def _forced_button(self) -> None:
        """"+ Forced track": the menu of the subtitles, under the button."""
        b = self.effects.forced_btn
        menu = QMenu(self)
        self._origins_menu(menu)
        menu.exec(b.mapToGlobal(b.rect().bottomLeft()))

    def _forced_header_menu(self, gpos) -> None:
        F = self.model.model.get("forced_subs")
        if not F:
            return
        menu = QMenu(self)
        sub = menu.addMenu(T("Other subtitles"))
        self._origins_menu(sub)
        menu.addSection(T("Lines on the edge of a range"))
        group = QActionGroup(menu)
        for rule in forced_subs.RULES:
            a = menu.addAction(T(RULE_NAMES[rule]))
            a.setCheckable(True)
            a.setChecked((F.get("rule") or forced_subs.DEFAULT_RULE) == rule)
            group.addAction(a)
            a.triggered.connect(lambda _c=False, r=rule: self._forced_edit(self.model.forced_rule, r))
        menu.addSeparator()
        menu.addAction(T("Remove the track")).triggered.connect(lambda _c=False: self._forced_edit(self.model.forced_remove))
        menu.exec(gpos)

    # --- changes ---------------------------------------------------------------------------------------------

    def _forced_edit(self, fn, *args) -> None:
        had = self.timeline.has_subs()
        self.model.do(fn, *args)
        if self.timeline.has_subs() != had:
            self.timeline.subs_layout()
        self._forced_changed()

    def _forced_use(self, origin: dict) -> None:
        self._forced_edit(self.model.forced_new, origin)
        P = self.model.forced_parsed
        if not (P and forced_subs.same_origin(P.get("origin"), origin)):
            self._forced_load(origin)

    def _forced_load(self, origin: dict) -> None:
        """The lines of the origin, read in the background (a track of the reference: all the file is gone
        through, which can take a while in a big one)."""
        self._forced_reading = origin
        self.timeline.forced_status = T("Reading the subtitles…")
        self.timeline.update()

        def work():
            try:
                parsed, error = forced_subs.read_origin(origin, self.reference), ""
            except ValueError:
                parsed, error = None, T("Picture subtitles cannot be used.")
            except Exception as e:  # noqa: BLE001 (any reason: it is said on the track)
                said = getattr(e, "stderr", None)
                said = (said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said or e)).strip().splitlines()
                parsed, error = None, T("The subtitles cannot be read: {0}", said[-1] if said else type(e).__name__)
            try:
                self._forced_ready.emit((origin, parsed, error))
            except RuntimeError:  # (the editor was closed meanwhile)
                pass

        threading.Thread(target=work, daemon=True).start()

    def _forced_read(self, result) -> None:
        origin, parsed, error = result
        if not forced_subs.same_origin(origin, self._forced_reading):
            return  # (other subtitles were chosen meanwhile)
        self._forced_reading = None
        if parsed is not None:
            self.model.forced_parsed = {"origin": origin, **parsed}
            self.model.derive()
            self.timeline.forced_status = ""
            if not parsed["lines"]:
                self.timeline.forced_status = T("There are no lines in these subtitles.")
        else:
            self.timeline.forced_status = error
        self._forced_changed()

    def _forced_changed(self) -> None:
        self._buttons()
        self._info()
        self._forced_picture()
        self.timeline.update()

    # --- the line under the playhead ---------------------------------------------------------------------------

    def _forced_now(self) -> str:
        t = self.model.pos
        if not self.timeline.has_subs() or not self.timeline.subs_eye:
            return ""
        return "\n".join(x["text"] for x in self.model.d.get("forced") or [] if x["on"] and x["start"] <= t < x["end"])

    def _forced_picture(self) -> None:
        """The line under the playhead over the picture (while the eye of S1 is on)."""
        p = self.player
        if p is None:
            return
        text = self._forced_now()
        if getattr(p.picture, "subtitle", "") != text:
            p.picture.subtitle = text
            p.picture.update()

    def _forced_info(self) -> str:
        m, fps = self.model, self.model.fps
        x = m.forced_line(m.forced_sel)
        if x is None:
            return ""
        whole = x["b"] - x["a"]
        inside = sum(min(x["b"], b) - max(x["a"], a) for a, b in m.forced_ranges() if min(x["b"], b) > max(x["a"], a))
        state = T("kept") if x["on"] else T("left out")
        return (f"{T('Subtitle')} · {tc(x['start'], fps)} – {tc(x['end'], fps)} · "
                f"{T('{0} % with the reference audio', round(100 * inside / whole) if whole > 0 else 0)} · {state}"
                + (f" · {T('edited')}" if x["edited"] else "") + f" · {T('click: keep it or leave it out')}")  # fmt: skip
