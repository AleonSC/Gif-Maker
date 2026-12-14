"""Markers on a video's timeline: points in time with a note, kept between sessions.

Saved in %APPDATA%\\GifMaker\\markers.json by the file's path, with its size and
modified time, like the seen / unseen marks (seen.py): GifMaker's own renames and
moves carry a video's markers along, and a video moved or renamed in Explorer is
still found by its size and modified time. The video file itself isn't changed.
"""

import json
import os
import threading

_data = None  # {normcased path: {"size": int, "mtime": int, "markers": [[t, text], ...]}}
_lock = threading.RLock()


def _path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "GifMaker", "markers.json")


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def _load():
    global _data
    if _data is not None:
        return
    _data = {}
    try:
        with open(_path(), encoding="utf-8") as f:
            raw = json.load(f)
        for key, rec in raw.items():
            marks = [[float(t), str(text)] for t, text in rec.get("markers", [])]
            if marks:
                _data[key] = {"size": int(rec.get("size", 0)),
                              "mtime": int(rec.get("mtime", 0)), "markers": marks}
    except (OSError, ValueError, AttributeError, TypeError):
        pass


def _save():
    path = _path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(_data, f)
        os.replace(temp, path)  # never a half-written file
    except OSError:
        pass


def _find(path):
    """The key path's markers are kept under (adopting a moved file's), or None."""
    key = _key(path)
    if key in _data:
        return key
    stamp = _stamp(path)
    if not stamp:
        return None
    for old, rec in list(_data.items()):
        if (rec["size"], rec["mtime"]) == stamp and not os.path.exists(old):
            _data[key] = _data.pop(old)  # moved or renamed outside GifMaker
            _save()
            return key
    return None


def get(path):
    """[(t, text)] of path's markers, in time order."""
    if not path:
        return []
    with _lock:
        _load()
        key = _find(path)
        return [tuple(m) for m in _data[key]["markers"]] if key else []


def put(path, marks):
    """Replace path's markers with marks ([(t, text)])."""
    with _lock:
        _load()
        key = _find(path) or _key(path)
        marks = sorted(([round(float(t), 3), str(text)] for t, text in marks),
                       key=lambda m: m[0])
        if marks:
            size, mtime = _stamp(path) or (0, 0)
            _data[key] = {"size": size, "mtime": mtime, "markers": marks}
        else:
            _data.pop(key, None)
        _save()


def add(path, t, text):
    put(path, get(path) + [(t, text)])


def moved_all(pairs):
    """Each (src, dst): src is now at dst, and keeps its markers."""
    with _lock:
        _load()
        records = [(_data.pop(_key(src), None), dst) for src, dst in pairs]
        changed = False
        for rec, dst in records:  # (after taking them all out, so names can swap round)
            if rec:
                _data[_key(dst)] = rec
                changed = True
        if changed:
            _save()


def moved(src, dst):
    moved_all([(src, dst)])


def forget(path):
    """path was deleted."""
    with _lock:
        _load()
        if _data.pop(_key(path), None):
            _save()
