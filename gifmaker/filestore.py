"""Information GifMaker keeps about particular files (markers, captions...), by file.

Each store is a JSON file in %APPDATA%\\GifMaker holding, for each file's path, a
dict of its own along with the file's size and modified time. GifMaker's own
renames and moves carry the record along (files.py calls moved_all / forget); a
file moved or renamed in Explorer is still found by its size and modified time,
which a move or rename doesn't change. The files themselves aren't touched.
"""

import json
import os
import threading

_stores = []


def app_data_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "GifMaker")


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


class PathStore:
    """{file path: dict} kept in app_data_dir()/filename.

    on_drop(record) is called when a file's record goes for good (the file was
    deleted, or put() was given None), e.g. to remove data kept beside the store.
    """

    def __init__(self, filename, on_drop=None):
        self.filename, self.on_drop = filename, on_drop
        self._data = None  # {normcased path: {"size", "mtime", ...the record}}
        self._lock = threading.RLock()
        _stores.append(self)

    def _path(self):
        return os.path.join(app_data_dir(), self.filename)

    def _load(self):
        if self._data is not None:
            return
        self._data = {}
        try:
            with open(self._path(), encoding="utf-8") as f:
                raw = json.load(f)
            self._data = {k: v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            pass

    def _save(self):
        path = self._path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temp = path + ".tmp"
            with open(temp, "w", encoding="utf-8") as f:
                json.dump(self._data, f)
            os.replace(temp, path)  # never a half-written file
        except OSError:
            pass

    def _find(self, path):
        """The key path's record is kept under (adopting a moved file's), or None."""
        key = _key(path)
        if key in self._data:
            return key
        stamp = _stamp(path)
        if not stamp:
            return None
        for old, rec in list(self._data.items()):
            if (rec.get("size"), rec.get("mtime")) == stamp and not os.path.exists(old):
                self._data[key] = self._data.pop(old)  # moved or renamed outside GifMaker
                self._save()
                return key
        return None

    def reload(self):
        """Forget what's in memory (read the file again next time)."""
        with self._lock:
            self._data = None

    def get(self, path):
        """path's record (a dict), or None."""
        if not path:
            return None
        with self._lock:
            self._load()
            key = self._find(path)
            if not key:
                return None
            rec = dict(self._data[key])
            rec.pop("size", None)
            rec.pop("mtime", None)
            return rec

    def put(self, path, record):
        """Keep record (a dict) for path, or drop path's record (None)."""
        with self._lock:
            self._load()
            key = self._find(path) or _key(path)
            old = self._data.pop(key, None)
            if record is not None:
                size, mtime = _stamp(path) or (0, 0)
                self._data[key] = {**record, "size": size, "mtime": mtime}
            elif old and self.on_drop:
                self.on_drop(old)
            self._save()

    def moved_all(self, pairs):
        """Each (src, dst): src is now at dst, and keeps its record."""
        with self._lock:
            self._load()
            records = [(self._data.pop(_key(src), None), dst) for src, dst in pairs]
            changed = False
            for rec, dst in records:  # (after taking them all out, so names can swap round)
                if rec:
                    self._data[_key(dst)] = rec
                    changed = True
            if changed:
                self._save()

    def forget(self, path):
        """path was deleted."""
        with self._lock:
            self._load()
            old = self._data.pop(_key(path), None)
            if old:
                if self.on_drop:
                    self.on_drop(old)
                self._save()


def moved_all(pairs):
    """Files were renamed or moved: every store keeps their records."""
    for store in _stores:
        store.moved_all(pairs)


def moved(src, dst):
    moved_all([(src, dst)])


def forget(path):
    """path was deleted: every store drops its record."""
    for store in _stores:
        store.forget(path)
