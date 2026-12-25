"""File chores: deleting to the Recycle Bin on Windows, and renaming in bulk."""

import json
import os
import re
import sys
import uuid

from . import captions  # noqa: F401  (its store, so captions follow their videos)
from . import filestore
from . import markers  # noqa: F401  (likewise)
from . import seen


def where_it_goes(count=1):
    """A sentence saying where a deleted file (or count of them) ends up, for messages."""
    if sys.platform == "win32":
        return "It goes to the Recycle Bin, so you can get it back from there." \
            if count == 1 else "They go to the Recycle Bin, so you can get them back from there."
    return "It's deleted permanently." if count == 1 else "They're deleted permanently."


def note_moved(pairs):
    """Each (src, dst): src is now at dst. Its marks, captions... go with it."""
    seen.moved_all(pairs)
    filestore.moved_all(pairs)


def note_deleted(paths):
    """These files were deleted: so are their marks, captions..."""
    seen.forget_all(paths)
    for path in paths:
        filestore.forget(path)


def send_to_trash(path, note=True):
    """Move path to the Recycle Bin on Windows; elsewhere, delete it. With note=False, call
    note_deleted() after: once for many files, as it saves all the marks each time.

    Raises OSError if it couldn't be done (e.g. the file is still in use).
    """
    if sys.platform != "win32":
        os.remove(path)
        if note:
            note_deleted([path])
        return
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 0x4, 0x10, 0x40, 0x400
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"  # the list ends with a second NUL
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted or os.path.exists(path):
        raise OSError(f"Windows couldn't move it to the Recycle Bin (code {result}).")
    if note:
        note_deleted([path])


def find_by_stamp(folder, stamp):
    """The file in folder with this (size, modified time in ns), or None."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return None
    for entry in entries:
        try:
            st = entry.stat()
        except OSError:
            continue
        if entry.is_file() and (st.st_size, st.st_mtime_ns) == tuple(stamp):
            return entry.path
    return None


def free_name(folder, name):
    """A path in folder for a file called name, adding " (2)", " (3)"... if it's taken."""
    stem, ext = os.path.splitext(name)
    path, n = os.path.join(folder, name), 2
    while os.path.lexists(path):
        path, n = os.path.join(folder, f"{stem} ({n}){ext}"), n + 1
    return path


def move_file(src, dst, tries=20, wait=0.15, note=True):
    """Move src to dst (which must not exist), even to another drive. Retries for a few
    seconds while the file is still open (Windows won't move an open file). Raises
    OSError if it couldn't; then src is still where it was. With note=False, call
    note_moved() after: once for many files, as it saves all the marks each time."""
    import shutil
    import time

    for attempt in range(tries):
        try:
            if os.path.lexists(dst):
                raise FileExistsError(f"{os.path.basename(dst)} is already there.")
            os.rename(src, dst)
            if note:
                note_moved([(src, dst)])
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)
        except OSError as e:
            if isinstance(e, FileExistsError) or not os.path.exists(src):
                raise
            break  # another drive: copy it over, then remove the original
    shutil.copy2(src, dst)
    for attempt in range(tries):
        try:
            os.remove(src)
            if note:
                note_moved([(src, dst)])
            return
        except OSError:
            if attempt == tries - 1:
                try:
                    os.remove(dst)  # leave things as they were
                except OSError:
                    pass
                raise
            time.sleep(wait)


def reveal(paths):
    """Open the folder of paths in Explorer with those files selected (highlighted).

    Uses the shell's own SHOpenFolderAndSelectItems, which reuses a window already
    showing that folder; `explorer /select,` often just opens the folder. All the
    paths must be in the same folder. Returns False if it couldn't be done.
    """
    paths = [os.path.normpath(os.path.abspath(p)) for p in paths if p]
    if not paths:
        return False
    if sys.platform != "win32":
        import subprocess

        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", "-R", paths[0]])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(paths[0])])
            return True
        except OSError:
            return False
    import threading

    def work():
        if _select_in_explorer(paths) != 0:
            # The shell call failed: fall back to Explorer's command line (one file).
            import subprocess

            subprocess.Popen(f'explorer /select,"{paths[0]}"')

    # In its own thread: the shell call can take a moment and needs COM set up.
    threading.Thread(target=work, daemon=True).start()
    return True


def _select_in_explorer(paths):
    """SHOpenFolderAndSelectItems for paths (all in one folder). Returns its HRESULT."""
    import ctypes

    shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
    shell32.ILCreateFromPathW.restype = ctypes.c_void_p
    shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
    shell32.ILFindLastID.restype = ctypes.c_void_p
    shell32.ILFindLastID.argtypes = [ctypes.c_void_p]
    shell32.ILFree.argtypes = [ctypes.c_void_p]
    shell32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
    shell32.SHOpenFolderAndSelectItems.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p), ctypes.c_ulong]
    ole32.CoInitializeEx(None, 2)  # apartment-threaded, as the shell expects
    folder = shell32.ILCreateFromPathW(os.path.dirname(paths[0]))
    items = [shell32.ILCreateFromPathW(p) for p in paths]
    try:
        children = [shell32.ILFindLastID(i) for i in items if i]
        if not folder or not children:
            return -1
        array = (ctypes.c_void_p * len(children))(*children)
        return shell32.SHOpenFolderAndSelectItems(folder, len(children), array, 0)
    finally:
        for pidl in items + [folder]:
            if pidl:
                shell32.ILFree(pidl)
        ole32.CoUninitialize()


# ------------------------------------------------------------ renaming
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
TEMP_PREFIX = ".gifmaker-rename-"
INVALID_NAME_CHARS = '<>:"/\\|?*'


def natural_key(name):
    """Sort key that puts "clip 2" before "clip 10", like Explorer."""
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]


def list_files(folder, extensions=None, stats=None):
    """Names of the (non-hidden) files directly in folder, in natural order.

    extensions limits it to those (lower-case, with the dot), e.g. {".mp4"}. stats, if
    given, is filled with {name: os.stat_result} (size and dates; on Windows no file
    ID). On Windows all of it comes with the folder listing: asking each file opened it
    (and let antivirus scan it), which froze the window for a folder of 15,000 videos.
    """
    names = []
    with os.scandir(folder) as entries:
        for entry in entries:
            name = entry.name
            if name.startswith(".") or name.lower() in SKIP_NAMES:
                continue
            if extensions is not None and os.path.splitext(name)[1].lower() not in extensions:
                continue
            try:
                if not entry.is_file():
                    continue
                st = entry.stat()
            except OSError:
                continue
            if getattr(st, "st_file_attributes", 0) & 0x6:  # hidden or system
                continue
            names.append(name)
            if stats is not None:
                stats[name] = st
    return sorted(names, key=natural_key)


def list_folders(folder):
    """The paths of the (non-hidden) folders directly in folder, in natural order."""
    names = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.name.startswith(".") or not entry.is_dir() or \
                            getattr(entry.stat(), "st_file_attributes", 0) & 0x6:
                        continue  # (0x6: hidden or system)
                except OSError:
                    continue
                names.append(entry.name)
    except OSError:
        pass
    return [os.path.join(folder, name) for name in sorted(names, key=natural_key)]


def clean_prefix(text):
    """A prefix that's safe in a Windows file name."""
    text = "".join(c for c in text if c not in INVALID_NAME_CHARS and ord(c) >= 32)
    return text.strip().rstrip(".")


def numbered_names(names, prefix="", separator="-", start=1, digits=None):
    """New names for files in the given order: 'prefix-1.ext', or '1.ext' with no prefix.

    digits pads the numbers with zeros ("auto" pads to the widest number), which
    keeps the order in apps that don't sort numbers the way Explorer does.
    """
    prefix = clean_prefix(prefix)
    separator = clean_prefix(separator) if prefix else ""
    last = start + len(names) - 1
    width = len(str(last)) if digits == "auto" else (digits or 0)
    result = []
    for i, name in enumerate(names):
        number = str(start + i).zfill(width)
        result.append(f"{prefix}{separator}{number}{os.path.splitext(name)[1]}")
    return result


def rename_all(folder, plan, on_progress=None):
    """Rename files in folder: plan is a list of (old name, new name).

    Everything is first moved to temporary names and then to the new ones, so
    names can swap around. If anything fails, what was done is put back and
    OSError is raised. Returns the (old, new) pairs that changed. on_progress(0..1)
    is called now and then (from this thread).
    """
    plan = [(old, new) for old, new in plan if old != new]
    sources = {os.path.normcase(old) for old, _ in plan}
    targets = [os.path.normcase(new) for _, new in plan]
    if len(set(targets)) != len(targets):
        raise OSError("Two files would get the same name.")
    existing = {os.path.normcase(n) for n in os.listdir(folder)}  # one listing, not a check each
    for _, new in plan:
        if os.path.normcase(new) in existing and os.path.normcase(new) not in sources:
            raise FileExistsError(f"“{new}” already exists and isn't one of the files "
                                  "being renamed.")
    tag = uuid.uuid4().hex[:8]
    done = []  # (from, to) names, in the order they happened
    originals = {}  # temporary name -> the file's original name, for messages

    def move(src, dst):
        os.rename(os.path.join(folder, src), os.path.join(folder, dst))
        done.append((src, dst))
        if on_progress and len(done) % 200 == 0:
            on_progress(len(done) / (2 * len(plan)))

    try:
        temps = []
        for i, (old, new) in enumerate(plan):
            temp = f"{TEMP_PREFIX}{tag}-{i}{os.path.splitext(new)[1]}"
            originals[temp] = old
            move(old, temp)
            temps.append((temp, new))
        for temp, new in temps:
            move(temp, new)
    except OSError as e:
        for src, dst in reversed(done):
            try:
                os.rename(os.path.join(folder, dst), os.path.join(folder, src))
            except OSError:
                pass
        name = os.path.basename(getattr(e, "filename", None) or "")
        detail = f" ({originals.get(name, name)})" if name else ""
        raise OSError(f"{e.strerror or e}{detail}. Nothing was renamed.") from e
    # seen / unseen marks go with the files
    note_moved([(os.path.join(folder, old), os.path.join(folder, new)) for old, new in plan])
    return plan


def _undo_path():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "GifMaker", "last_rename.json")


def save_undo(folder, renamed):
    """Remember a rename so it can be undone, even after restarting."""
    try:
        os.makedirs(os.path.dirname(_undo_path()), exist_ok=True)
        with open(_undo_path(), "w", encoding="utf-8") as f:
            json.dump({"folder": folder, "renamed": renamed}, f)
    except OSError:
        pass


def load_undo():
    """(folder, [(old, new), ...]) of the last rename, or None."""
    try:
        with open(_undo_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data["folder"], [tuple(pair) for pair in data["renamed"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def forget_undo():
    try:
        os.remove(_undo_path())
    except OSError:
        pass
