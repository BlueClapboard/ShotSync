"""The editor's timeline: the ruler, the Sync bar, V2 the source picture (its segments), V1 the target, A1 the source audio (its clips, the target audio or silence where there is none, the fades and crossfades) and A2 the target audio, with their waveforms, the track headers, the playhead and the zoom bar under it."""

from .common import GAP, LABEL, RULER, STRIP, rgba, tc
from .wave import Wave
from .widget import Timeline
from .zoombar import ZoomBar

__all__ = ['Timeline', 'ZoomBar', 'Wave', 'tc', 'rgba', 'LABEL', 'RULER', 'GAP', 'STRIP']
