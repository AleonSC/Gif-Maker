"""Markers on a video's timeline: points in time with a note, kept between sessions.

Kept in %APPDATA%\\GifMaker\\markers.json by filestore (by the video's path, size and
modified time), so they follow the video when GifMaker or Explorer renames or moves
it. The video file itself isn't changed.
"""

from .filestore import PathStore

_store = PathStore("markers.json")


def get(path):
    """[(t, text)] of path's markers, in time order."""
    rec = _store.get(path)
    if not rec:
        return []
    try:
        return [(float(t), str(text)) for t, text in rec.get("markers", [])]
    except (TypeError, ValueError):
        return []


def put(path, marks):
    """Replace path's markers with marks ([(t, text)])."""
    marks = sorted(([round(float(t), 3), str(text)] for t, text in marks), key=lambda m: m[0])
    _store.put(path, {"markers": marks} if marks else None)


def add(path, t, text):
    put(path, get(path) + [(t, text)])
