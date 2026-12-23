"""The icons of the window as SVG text, and their tooltips."""

BRAND = '<svg width="26" height="26" viewBox="0 0 100 100" aria-hidden="true"><rect width="100" height="100" rx="22" fill="#1b2230"/><rect x="14" y="30" width="30" height="16" rx="4" fill="var(--source)"/><rect x="48" y="30" width="38" height="16" rx="4" fill="var(--source)" fill-opacity="0.55"/><rect x="14" y="54" width="44" height="16" rx="4" fill="var(--reference)"/><rect x="62" y="54" width="24" height="16" rx="4" fill="var(--reference)" fill-opacity="0.55"/><rect x="45" y="20" width="6" height="60" rx="3" fill="#ffffff"/></svg>'
LOG = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M7 9l3 3-3 3M12 15h5"></path></svg>'
SETTINGS = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="3"></circle><path d="M19 12a7 7 0 0 0-.1-1l2-1.6-2-3.4-2.4 1a7 7 0 0 0-1.7-1L14.5 3h-5l-.3 2.6a7 7 0 0 0-1.7 1l-2.4-1-2 3.4 2 1.6a7 7 0 0 0 0 2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 1.7 1l.3 2.6h5l.3-2.6a7 7 0 0 0 1.7-1l2.4 1 2-3.4-2-1.6a7 7 0 0 0 .1-1z"></path></svg>'
SNAP = '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 3v5a4.5 4.5 0 0 0 9 0V3h-3v5a1.5 1.5 0 0 1-3 0V3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/><path d="M3.5 5.2h3M9.5 5.2h3" stroke="currentColor" stroke-width="1.4"/></svg>'
SNAP_TIP = 'Snap to the cuts, the playhead and the markers (S)'
AUDIO_UNITS = '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M1.5 8h1.5M4.5 5v6M7 2.5v11M9.5 5.5v5M12 4v8M14.5 7v2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>'
AUDIO_UNITS_TIP = 'Audio units: the audio clips, their edges and the playhead move by samples, not by frames, and the time counts samples (Alt while dragging: the other unit)'
SHORTCUTS = [  # (group, [(what, keys)]): the window of the editor's Keyboard shortcuts button (only to read)
    ('Playback', [
        ('Play / pause', 'Space'),
        ('Back / stop / play', 'J / K / L'),
        ('1 frame back / forward, stopped', 'K+J / K+L'),
        ('Play from in to out in a loop', 'Ctrl+Shift+Space'),
    ]),
    ('Navigation', [
        ('1 frame back / forward', '← / →'),
        ('1 second back / forward', 'Shift+← / Shift+→'),
        ('Previous / next cut', '↑ / ↓'),
        ('Start / end of the film', 'Home / End'),
        ('Next / previous item', 'Tab / Shift+Tab'),
        ('Go to the in / out point', 'Shift+I / Shift+O'),
        ('Playhead snapped to the cuts and markers', 'Shift + drag on the ruler'),
    ]),
    ('Tools', [
        ('Selection', 'V'),
        ('Track select forward', 'A'),
        ('Ripple edit', 'B'),
        ('Razor', 'C'),
        ('Slip', 'Y'),
        ('Range', 'R'),
        ('Hand', 'H'),
        ('Zoom', 'Z'),
        ('Snap on / off', 'S'),
    ]),
    ('Editing', [
        ('Split at the playhead', 'Ctrl+K'),
        ('Delete (silence)', 'Del'),
        ('Delete and close the gap', 'Shift+Delete'),
        ('Ripple trim the start / end to the playhead', 'Q / W'),
        ('Offset of the selection, 1 frame', 'Alt+← / Alt+→'),
        ('Offset of the selection, 1 ms', 'Alt+Shift+← / Alt+Shift+→'),
        ('Audio by samples (by frames in audio units)', 'Alt + drag'),
        ('Audio gain…', 'G'),
        ('Gain +1 / −1 dB', 'Ctrl++ / Ctrl+−'),
        ('Select all', 'Ctrl+A'),
        ('Select nothing', 'Ctrl+Shift+A'),
        ('Add to or take out of the selection', 'Shift or Ctrl + click'),
        ('Menu of the selection', 'Right button'),
        ('Undo / redo', 'Ctrl+Z / Ctrl+Y'),
        ('Save', 'Ctrl+S'),
    ]),
    ('Markers', [
        ('Marker (of the selected clip, or of the film)', 'M'),
        ('Previous / next marker', ', / .'),
        ('In / out point', 'I / O'),
        ('Clear the in and out points', 'Ctrl+Shift+X'),
    ]),
    ('View', [
        ('Zoom in / out', '+ / −'),
        ('Show the whole film', '\\'),
        ('Zoom to the selection', 'F'),
        ('Views of the pictures', '1–5'),
        ('Back (leave the editor)', 'Esc'),
    ]),
    ('Tracks', [
        ('Height of a track', 'Drag the lower edge of its header'),
        ('Height of the track under the mouse', 'Alt + wheel on the headers'),
        ('Height of all the tracks', 'Shift + wheel on the headers'),
        ('Finer steps', 'Add Ctrl to Alt + wheel or Shift + wheel'),
        ('Normal / expanded height', 'Double click on a header'),
        ('All of the same kind', 'Shift + double click on a header'),
        ('All the tracks expanded / at their least', 'Shift+= / Shift+−'),
        ('Room of the timeline', 'Drag the bar above it'),
    ]),
]
MOUSE_SHORTCUTS = {  # (done with the mouse: shown as text, not as keys)
    'Drag the lower edge of its header', 'Alt + wheel on the headers', 'Shift + wheel on the headers',
    'Add Ctrl to Alt + wheel or Shift + wheel', 'Double click on a header', 'Shift + double click on a header',
    'Drag the bar above it', 'Shift + drag on the ruler',
}
TOOLS = [  # (tool, tooltip, svg): the tool column of the editor
    ('select', 'Selection tool (V): click to select; drag a clip to move it; drag an edge to trim it (Ctrl: rolling edit)',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2v11l2.8-2.7 1.9 4.2 1.7-.8-1.9-4.1h4z" fill="currentColor" stroke="currentColor" stroke-width=".8" stroke-linejoin="round"/></svg>'),
    ('track', 'Track select forward tool (A): drag to move everything from there to the end of the track',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h4M2 8h4M2 12h4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><path d="M8.5 3l5 5-5 5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/></svg>'),
    ('ripple', 'Ripple edit tool (B): drag an edge; everything after it moves with it',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M6.5 2.5v11M6.5 2.5h-3M6.5 13.5h-3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M9 8h5m0 0-2-2m2 2-2 2" fill="none" stroke="#f2c94c" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'),
    ('cut', 'Razor tool (C): a click on a segment or a clip cuts it there',  # noqa: E501
     '<svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true"><g transform="rotate(45 12 12)"><path d="M3.2 6.5h17.6c.5 0 .9.4.9.9v2.6a2 2 0 0 0 0 4v2.6c0 .5-.4.9-.9.9H3.2c-.5 0-.9-.4-.9-.9V14a2 2 0 0 0 0-4V7.4c0-.5.4-.9.9-.9z" fill="#fff" stroke="#111" stroke-width="1.1"/><path d="M3.6 8.1h16.8M3.6 15.9h16.8" stroke="#9aa1ad" stroke-width=".6"/><path d="M6.6 12h10.8" stroke="#111" stroke-width="1.5" stroke-linecap="round"/><circle cx="12" cy="12" r="1.5" fill="#111"/><path d="M6 10.6 7.4 12 6 13.4 4.6 12zM18 10.6 19.4 12 18 13.4 16.6 12z" fill="#111"/></g></svg>'),
    ('slip', 'Slip tool (Y): drag inside a clip to move what plays in it, without moving the clip',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 2.5v11M12.5 2.5v11" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M5.5 8h5m-5 0 1.6-1.6M5.5 8l1.6 1.6m3.4-1.6-1.6-1.6M10.5 8l-1.6 1.6" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>'),
    ('range', 'Range tool (R): drag on A1 or A2 to select a fragment of audio (EQ Match learns from it)',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><rect x="3.5" y="4" width="9" height="8" rx="1" fill="currentColor" fill-opacity=".25" stroke="currentColor" stroke-width="1.2" stroke-dasharray="2 1.4"/><path d="M2 2.5v11M14 2.5v11" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>'),
    ('hand', 'Hand tool (H): drag to move along the timeline',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M5 8.5V4.2a1 1 0 0 1 2 0V8m0-4.8a1 1 0 0 1 2 0V8m0-3.8a1 1 0 0 1 2 0V9m0-3a1 1 0 0 1 2 0v4.2c0 2.4-1.7 4.3-4.2 4.3-1.9 0-2.8-.8-3.8-2.2L3 9.6c-.5-.8.6-1.7 1.3-1z" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linejoin="round"/></svg>'),
    ('zoom', 'Zoom tool (Z): click to zoom in, Alt+click to zoom out',  # noqa: E501
     '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.3" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.2 10.2 14 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/><path d="M5 7h4M7 5v4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>'),
]
