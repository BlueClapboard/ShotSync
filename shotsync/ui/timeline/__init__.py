"""The editor's timeline: the ruler, the Sync bar, V2 the source picture (its segments), V1 the reference, A1 the source audio (its clips, the reference audio or silence where there is none, the fades and crossfades) and A2 the reference audio, with their waveforms, the track headers, the playhead and the zoom bar under it."""

from .common import GAP, LABEL, RULER, SR, STRIP, rgba, tc, tc_samples
from .wave import Wave
from .widget import Timeline
from .zoombar import ZoomBar

__all__ = ['Timeline', 'ZoomBar', 'Wave', 'tc', 'tc_samples', 'rgba', 'LABEL', 'RULER', 'GAP', 'STRIP', 'SR']
