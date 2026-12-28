"""Playing in the editor (a part of EditorScreen)."""

from __future__ import annotations

import json
import time

from PySide6.QtCore import QTimer

from .. import i18n, prefs, theme
from ..i18n import T
from ..timeline import SR, tc, tc_samples


class EditorPlayback:
    """The player of the editor: one for the whole session, the clock, seeking and dragging the playhead, playing backwards, the view modes."""

    def set_keep_pitch(self, keep: bool, emit: bool = False) -> None:
        """With or without pitch correction: heard at once, and kept for the next players (edits)."""
        self.keep_pitch = bool(keep)
        box = getattr(self, "pitch_box", None)
        if box is not None and box.currentData() != self.keep_pitch:
            box.blockSignals(True)
            box.setCurrentIndex(0 if self.keep_pitch else 1)
            box.blockSignals(False)
        if self.player is not None:
            self.player.set_keep_pitch(self.keep_pitch)
        if emit:
            self.pitch_changed.emit(self.keep_pitch)

    def player_data(self) -> dict:
        """The analysis as the player plays it, with the edits of the model (and, while the EQ Match window
        changes them, the equalization of the selected ranges as it would be)."""
        M = self.model.model
        gap_eq = M["gap_eq"]
        preview = getattr(self, "eq_preview", None) or {}
        if preview:
            gap_eq = [e for e in gap_eq if not any(a <= e["t"] < b for a, b in preview)]
            gap_eq += [{**e, "t": (a + b) / 2} for (a, b), e in preview.items() if e]
        return {**self.analysis, "segments": M["segments"], "audio": M["audio"], "gap_gains": M["gap_gains"],
                "gap_eq": gap_eq, "eq_auto": self.eq_auto,
                "gap_offsets": M.get("gap_offsets") or [], "ref_cuts": M.get("ref_cuts") or [],
                "polarity_option": self.polarity_option, "blank_ranges": M["blanks"], "reference_levels": self.reference_levels() if hasattr(self, "levels") else [],
                "reference_track_gain_db": getattr(self, "a2_gain_db", 0.0)}  # fmt: skip

    def _new_player(self, t: float, playing: bool = False) -> None:
        from ...playback.viewer import EditorPlayer

        old = self.viewer.player
        view = (old.picture.mode, old.picture.alpha) if old else (self.mode, self.alpha)
        pip = (old.picture.pip_w, old.picture.pip_dx, old.picture.pip_dy, old.picture.wipe) if old else None
        mute = old.mute if old else None
        p = EditorPlayer(self.player_data(), self.source, self.reference, self.keep_pitch, self.silent_gaps, i18n.language(), self.viewer)
        p.set_view(*view)
        if mute is not None:
            p.mute = mute
        if pip:
            p.picture.pip_w, p.picture.pip_dx, p.picture.pip_dy, p.picture.wipe = pip
        self.viewer.set_player(p)
        p.set_tracks(self.track_state())
        p.paused = not playing
        p.start(t)
        self.timer.start(4)
        self._pace()

    @property
    def player(self):
        return self.viewer.player

    def track_state(self) -> dict:
        """What the player shows and plays: the eyes of V2 / V1, M / S of A1 and A2 (a solo silences the other)."""
        trk = self.timeline.trk
        s, t = trk["source"], trk["reference"]
        return {"show_src": trk["picture"]["eye"], "show_ref": trk["frames"]["eye"],
                "mute_src": s["mute"] or (t["solo"] and not s["solo"]), "mute_ref": t["mute"] or (s["solo"] and not t["solo"])}  # fmt: skip

    def _tracks(self) -> None:
        if self.player:
            self.player.set_tracks(self.track_state())

    def _pace(self) -> None:
        """Every 4 ms while it plays (to feed the sound card and show the frames on time), 10 times a second
        paused."""
        want = 100 if self.player is None or self.player.paused else 4
        if self.timer.interval() != want:
            self.timer.setInterval(want)

    def _advance(self) -> None:
        p = self.player
        if p is None:
            return
        p.advance()
        io = self.timeline.in_out()
        if self.loop and io and not p.paused and p.pos >= io[1]:
            p.play_from(io[0])  # the loop from the in point to the out point
        if not p.paused:
            self.model.pos = p.pos
            self.timeline.follow()
            self.timeline.move_playhead()  # (the tracks stay drawn: only the playhead moves)
            self._times()
        self.play_btn.setText("❚❚" if not p.paused else "▶")
        self._pace()

    def _edited(self) -> None:
        self._levels_schedule()
        self._buttons()
        self._info()
        self.rebuild.start()

    def _replay(self) -> None:
        """The player plays the edits from the same point (playing if it was): the same player with the new
        data, so the pictures stay on screen and nothing is measured again."""
        p = self.player
        if p is None:
            self._new_player(self.model.pos)
            return
        p.update_data(self.player_data(), p.pos if not p.paused else self.model.pos)
        self._pace()

    def _times(self) -> None:
        tcf = tc_samples if self.timeline.audio_units else tc  # (the audio units: samples instead of frames)
        now = tcf(self.model.pos, self.model.fps)
        if not self.tc_box.hasFocus() and self.tc_box.text() != now:
            self.tc_box.setText(now)
        st = self.src_state
        src = tcf(st[0], self.analysis["source"]["fps"]) if st and st[0] >= 0 else "–"
        text = (f"<b style='color:{theme.TEXT}'>{T('SOURCE')}</b>&nbsp;&nbsp;{src}&nbsp;&nbsp;&nbsp;&nbsp;"
                f"<b style='color:{theme.TEXT}'>{T('REFERENCE')}</b>&nbsp;&nbsp;{now}")  # fmt: skip
        if self.times.text() != text:  # (only when a frame changes, not every 4 ms)
            self.times.setText(text)

    def _status(self) -> None:
        """Where the source picture is, the note under the pictures and the level meters."""
        p = self.player
        if p is None:
            return
        try:
            st = p.status()
        except Exception:  # noqa: BLE001 (the player is being made again)
            return
        self.src_state = (st.get("src_t", -1), st.get("inside"))
        self.note.setText(T("There is no source picture in this part.") if st.get("inside") is False else "")
        self.meters.update_levels(st.get("levels"), st.get("channels") or [])
        self._times()
        self._forced_picture()
        want = 50 if not p.paused or self.rev_timer else 250
        if self.status_timer.interval() != want:
            self.status_timer.setInterval(want)

    def _seek(self, t: float) -> None:
        self.stop_rev()
        self.model.pos = t
        if self.player:
            self.player.seek(t)
        self._times()

    def go_to_review(self, x: dict) -> None:
        """A point of "To review": the playhead there (the view of the timeline goes with it if it was out of
        it) and its explanation in the information line."""
        t, tl = float(x["a"]), self.timeline
        span = tl.b - tl.a
        if not tl.a <= t <= tl.b:
            tl.a = tl.view_a(t - span / 2, span)
            tl.b = tl.a + span
            tl.view_changed.emit()
            tl.update()
        self._seek(t)
        tl.move_playhead()
        self.info.setText(f"{x['type']} · {self.review.tc(t)} · {x['what']}")

    def _drag_picture(self) -> None:
        """A clip being dragged: if the picture changed (the segments of V2), the source frame at the playhead as
        it would be, at once (paused; the rest of the player takes the change when the mouse lets go)."""
        p = self.player
        if p is None or not p.paused:
            return
        segs = json.loads(json.dumps(self.model.model["segments"]))
        if segs == p.d.get("segments"):
            return
        p.preview_picture({**p.d, "segments": segs}, self.model.pos)

    def _scrub(self, t: float) -> None:
        """The playhead being dragged (like Premiere): playing stops, quick pictures follow the mouse and the
        exact frame comes when the mouse lets go (_seek)."""
        self.stop_rev()
        self.model.pos = t
        p = self.player
        if p:
            if not p.paused:
                p.toggle()
            p.scrub(t)
        self._times()

    def _play_at(self, t: float) -> None:
        self.stop_rev()
        self.model.pos = t
        if self.player:
            self.player.play_from(t)
        self._times()

    def toggle(self) -> None:
        self.stop_rev()
        self.loop = False
        if self.player:
            if self.player.paused:
                self.player.play_from(self.model.pos)
            else:
                self.player.toggle()
                self.model.pos = self._frame(self.player.pos)
                self.player.seek(self.model.pos)
            self._pace()
        self._times()
        self.timeline.update()

    def pause(self) -> None:
        if self.player and not self.player.paused:
            self.toggle()

    def step(self, k: int) -> None:
        self.stop_rev()
        f = 1 / self.model.fps
        u = 1 / SR if self.timeline.audio_units else f  # (a sample in the audio units)
        self.pause()
        self.model.pos = max(0.0, min(self.model.duration - f, round((self.model.pos + k * u) / u) * u))
        if self.player:
            self.player.seek(self.model.pos)
        self.timeline.follow()
        self.timeline.update()
        self._times()

    def _frame(self, t: float) -> float:
        return self.timeline.frame(t)

    def start_rev(self) -> None:
        """J: backwards at normal speed, without sound (the picture every 100 ms)."""
        if self.rev_timer:
            return
        self.pause()
        last = [time.monotonic()]

        def tick():
            now = time.monotonic()
            t = self._frame(max(0.0, self.model.pos - (now - last[0])))
            last[0] = now
            self.model.pos = t
            if self.player:
                self.player.seek(t)
            self.timeline.follow()
            self.timeline.update()
            self._times()
            if t <= 0:
                self.stop_rev()

        self.rev_timer = QTimer(self)
        self.rev_timer.timeout.connect(tick)
        self.rev_timer.start(100)

    def stop_rev(self) -> None:
        if self.rev_timer:
            self.rev_timer.stop()
            self.rev_timer = None

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        prefs.settings().setValue("editor/mode", mode)  # (the next time the editor opens, this view)
        self.modes.choose(mode)
        self.alpha_box.setVisible(mode == "overlay")
        if self.player:
            self.player.set_view(self.mode, self.alpha)
        self.timeline.setFocus()

    def _set_alpha(self, a: float) -> None:
        self.alpha = a
        prefs.settings().setValue("editor/alpha", a)
        if self.player:
            self.player.set_view(self.mode, self.alpha)
