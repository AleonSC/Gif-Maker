"""What the tests share: the app running on a folder of its own, with its dialogs answered."""

import atexit
import os
import shutil
import subprocess
import tempfile
import time
import tkinter as tk
import traceback
import unittest
from tkinter import filedialog, messagebox, simpledialog

TEMP = tempfile.mkdtemp(prefix="gifmaker-tests-")
atexit.register(shutil.rmtree, TEMP, ignore_errors=True)
for name in ("APPDATA", "LOCALAPPDATA"):  # before GifMaker reads any settings
    os.environ[name] = os.path.join(TEMP, name)

from gifmaker import ffmpeg_tools as ff  # noqa: E402
from gifmaker import theme  # noqa: E402
from gifmaker.app import GifMakerApp  # noqa: E402

try:
    from tkinterdnd2 import TkinterDnD
except ImportError:
    TkinterDnD = None

FFMPEG = ff.find_ffmpeg()
SHIFT, CTRL = 0x1, 0x4  # Tk's event.state bits
SECONDS = 4  # how long the videos are
VIDEOS = ("a 1.mp4", "a 2.mp4", "a 10.mp4")  # in the order they're listed; the last is silent
PICTURES = ("b 1.png", "b 2.jpg")
FILES = VIDEOS + PICTURES
_ASKED = {  # each dialog, and what it answers unless a test says otherwise
    messagebox: {"askyesno": True, "askyesnocancel": True, "showinfo": "ok", "showerror": "ok"},
    filedialog: {"askopenfilename": "", "asksaveasfilename": "", "askdirectory": ""},
    simpledialog: {"askstring": None},
}


def _make(name, *args):
    path = os.path.join(TEMP, "media", name)
    subprocess.run([FFMPEG, "-y", "-loglevel", "error", *args, path], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def media():
    """The folder the files are copied from, made the first time."""
    folder = os.path.join(TEMP, "media")
    if not os.path.isdir(folder):
        os.makedirs(folder)
        for i, name in enumerate(VIDEOS):
            sound = [] if name == VIDEOS[-1] else ["-f", "lavfi", "-i", f"sine={300 + 200 * i}"]
            _make(name, "-f", "lavfi", "-i", f"testsrc2=size={320 + 32 * i}x180:rate=25", *sound,
                  "-t", str(SECONDS), "-pix_fmt", "yuv420p", "-g", "25")
        for i, name in enumerate(PICTURES):
            _make(name, "-f", "lavfi", "-i", f"testsrc2=size={200 + 40 * i}x120", "-frames:v", "1")
    return folder


class AppTest(unittest.TestCase):
    """The app, open on the library of a new folder (self.folder) with FILES in it.

    One app does for a whole class. A test fails if anything goes wrong in a callback, or
    if a message box says something the test didn't expect (see says()).
    """

    dark = True

    @classmethod
    def setUpClass(cls):
        cls.root = TkinterDnD.Tk() if TkinterDnD else tk.Tk()
        cls.errors = []
        cls.root.report_callback_exception = lambda *e: cls.errors.append(
            "".join(traceback.format_exception(*e)))
        cls.asked = []  # (dialog, title, text) of each one shown
        cls.answers = {}
        for module, dialogs in _ASKED.items():
            for name, usual in dialogs.items():
                cls._fake(module, name, usual)
        theme.apply(cls.root, cls.dark)
        cls.app = GifMakerApp(cls.root, FFMPEG)
        cls.addClassCleanup(cls._close)

    @classmethod
    def _fake(cls, module, name, usual):
        def dialog(title="", text="", **options):
            cls.asked.append((name, options.get("title", title), text))
            answer = cls.answers.get(name, usual)
            return answer(options) if callable(answer) else answer

        cls.addClassCleanup(setattr, module, name, getattr(module, name))
        setattr(module, name, dialog)

    @classmethod
    def _is_open(cls):
        try:
            return bool(cls.root.winfo_exists())
        except tk.TclError:
            return False  # a test closed it

    @classmethod
    def _close(cls):
        if cls._is_open():
            cls.app.close()

    def setUp(self):
        self.asked.clear()
        self.answers.clear()
        self.errors.clear()
        self.folder = os.path.realpath(tempfile.mkdtemp(dir=TEMP))
        for name in FILES:
            shutil.copy2(os.path.join(media(), name), self.folder)
        self.app.sections, self.app.last_sort = [], None  # (nothing to undo from the last test)
        self.app.clear_video()
        self.app.show_library(self.folder)
        self.app.library.set_folder(self.folder)
        self.app.library.mark_filter.set("all")
        self.app.library.kind_filter.set("all")
        self.until(lambda: len(self.library.paths) == len(FILES), "listed")
        self.app.status.set("")

    def tearDown(self):
        if self._is_open():
            self.pump(0.05)
            for window in self.windows():
                getattr(window, "close", window.destroy)()
        self.assertEqual(self.errors, [])
        unexpected = [a for a in self.asked if a[0] == "showerror"]
        self.assertEqual(unexpected, [])

    # --------------------------------------------------------- using the app
    @property
    def library(self):
        return self.app.library

    @property
    def status(self):
        return self.app.status.get()

    def path(self, name):
        return os.path.join(self.folder, name)

    def names(self, paths=None):
        """The names of paths, or of the files in the folder now."""
        paths = os.listdir(self.folder) if paths is None else paths
        return sorted(os.path.basename(p) for p in paths)

    @property
    def open_name(self):
        """The name of the file open in the editor."""
        return os.path.basename(self.app.video_path) if self.app.video_path else None

    def pump(self, seconds):
        """Let the app run for a while."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.004)

    def until(self, done, what, seconds=15):
        """Let the app run until done()."""
        end = time.monotonic() + seconds
        while not done():
            if time.monotonic() > end:
                self.fail(f"never {what} (status: {self.status!r}, asked: {self.asked}, "
                          f"errors: {self.errors})")
            self.root.update()
            time.sleep(0.004)
        self.root.update()

    def open(self, name):
        """Open a file in the editor and wait until its picture is up. (It's drawn again a
        moment after opening or resizing, which would restart whatever a test plays.)"""
        self.app.open_video(self.path(name))
        self.assertEqual(self.open_name, name)
        self.root.update()
        self.until(lambda: self.app.shown_t is not None and not self.app.resize_job
                   and not self.app.zoom_job, f"showed {name}")

    def press(self, key, widget=None):
        """Press a key ("space", "Control-z", "s", "1") in the editor, the library or widget."""
        if widget is None:
            widget = self.library.browser.canvas if self.app.view == "library" else self.root
        widget.focus_force()
        self.root.update()
        widget.event_generate(f"<{key}>" if "-" in key and len(key) > 1 else f"<Key-{key}>")
        self.root.update()

    def click(self, name, state=0, button=1):
        """Click a file in the library (state: SHIFT or CTRL held)."""
        grid = self.library.browser
        x, y = grid._cell_xy(grid.index[self.path(name)])
        w, h, _ = grid._metrics()
        grid.canvas.event_generate(f"<Button-{button}>", x=x + w // 2,
                                   y=y + h // 2 - int(grid.canvas.canvasy(0)), state=state)
        self.root.update()

    def says(self, dialog, text):
        """That dialog (e.g. "showerror") was shown once, with text in it; forgets it."""
        shown = [a for a in self.asked if a[0] == dialog]
        self.assertEqual(len(shown), 1, self.asked)
        self.assertIn(text, " ".join(map(str, shown[0][1:])))
        self.asked.remove(shown[0])

    def remove(self, *paths):
        """Delete files behind the app's back, once nothing is reading them (Windows won't
        delete an open file, and their thumbnails may still be being made)."""
        def gone(path):
            try:
                os.remove(path)
            except PermissionError:
                return False
            return True

        for path in paths:
            self.until(lambda: gone(path), f"deleted {path}")

    def windows(self, kind=tk.Toplevel):
        return [w for w in self.root.winfo_children() if isinstance(w, kind) and w.winfo_viewable()]

    def probe(self, path):
        return ff.probe(FFMPEG, path)
