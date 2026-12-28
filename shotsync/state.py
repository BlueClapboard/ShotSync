"""Run state: the values that are set while the program runs and are shared between modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class RunState:
    """Everything one run of the program decides as it goes (speeds, plan, joins...)."""

    match_threshold: float = 0.80  # minimum similarity for two frames to count as the same frame
    ratio: float = 1.0  # reference frames per source frame, set from the frame rates
    bits: int = 16  # bit depth of the WAV master: the highest one requested by the outputs
    audio_plan: list = field(default_factory=list)  # source audio segments (or video segments without audio)
    speed: float = 1.0  # speed factor from source to reference
    picture_origin: float = 0.0  # what turns a picture offset into an audio offset (video.origin.picture_origin)
    temp_dir: Path | None = None  # temporary folder of this run
    reference: Path | None = None  # reference video: its '<reference>.shotsync' folder keeps what is computed (see video.reader.cache_file)
    splices: list = field(default_factory=list)  # source audio joins moved to a quiet point
    audio_found: list = field(default_factory=list)  # [start, end] of unused source audio placed in its gap
    markers: list = field(default_factory=list)  # the user's markers (editor): {t, text, color}
    clip_markers: list = field(default_factory=list)  # markers of the editor's clips: {kind: video/audio, t, text}
    gap_gains: list = field(default_factory=list)  # level over the automatic one in a reference audio range (editor): {t, gain_db}
    blank_ranges: list = field(default_factory=list)  # [start, end] (s) left silent in the editor where there is no source audio
    forced_subs: dict | None = None  # the forced subtitles made in the editor (S1): their recipe (output/forced_subs)
    measure_audio: dict = field(default_factory=dict)  # source and reference audio at 8 kHz used to measure
    reference_gain_db: float | None = None  # overall reference audio gain measured while building the audio
    loudness: dict | None = None  # the overall baseline of the reference audio level, measured in the analysis
    eq: dict | None = None  # the overall baseline of the reference audio equalization (audio/eq), measured in the analysis
    source_polarity: int | None = None  # the polarity of the source audio against the reference audio, detected in the analysis (audio/polarity)
    gap_offsets: list = field(default_factory=list)  # reference audio clips moved in the editor: {a, b, D} (audio/refpieces)
    ref_cuts: list = field(default_factory=list)  # where the editor cut the reference audio into clips (s)
    gap_eq: list = field(default_factory=list)  # equalization set in the editor for a reference audio range: {t, a, b, curve, amount} or {t, a, b, off}
    mix_plan: dict | None = None  # how the final audio is put together (audio/mixing.build_audio): the levels, fades
    # and crossfades of each range, for the project with its effects (--project-effects)
    # (audio/reference_level): {gain_db, ceiling}; None for an analysis from before it
    soft_pulldown: set = field(default_factory=set)  # 29.97 videos that are 23.976 with flag-based telecine
    confirmed_gaps: dict = field(
        default_factory=dict
    )  # (n0, n1) -> how the picture confirms a same-offset gap
    reframed: set = field(default_factory=set)  # reference shots matched thanks to correcting the framing
    shot_framings: dict = field(
        default_factory=dict
    )  # (first, last reference frame, offset) -> the corrected framing a shot without picture was placed with (video/unmatched)
    doubtful_gap: object = None  # (video/doubtful) the doubtful rule for a range between two segments with the same offset
    detail_level: tuple | None = None  # (video/doubtful) (key of the sure frames, (detail level, separates)) measured
    edit_gaps: list = field(default_factory=list)  # (n0, n1) reference frames between two segments with the same
    # offset kept apart because the picture there is clearly different (an edit difference, see merge_segments)
    chance_level: float | None = None  # what a wrong offset wins by chance in a shot (global alignment)
    audio_copies: dict = field(
        default_factory=dict
    )  # (video, track) -> that audio track copied while reading

    def reset(self) -> None:
        """Back to the initial values (for a new run in the same process)."""
        self.__init__()


run = RunState()
