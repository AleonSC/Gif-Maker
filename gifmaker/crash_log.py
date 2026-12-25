"""Notes left behind when something goes wrong: crash.log when GifMaker crashes, and exit.log
when something keeps it from closing."""

import datetime
import faulthandler
import os
import tempfile
import threading
import traceback
from tkinter import messagebox

from .version import __version__


def _path(name):
    return os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(), "GifMaker", name)


def start(root):
    """Write what went wrong to crash.log, instead of the app just vanishing.

    Hard crashes (in Tk or ffmpeg's libraries) get a traceback of every thread;
    errors in the app's own code are logged too, and the first one is shown.
    """
    path = _path("crash.log")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        log = open(path, "a", encoding="utf-8", buffering=1)  # kept open for faulthandler
        faulthandler.enable(file=log, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        return
    shown = []

    def record(kind, exc_type, exc, tb):
        log.write(f"\n--- {datetime.datetime.now():%Y-%m-%d %H:%M:%S} {kind} "
                  f"(GifMaker {__version__}) ---\n")
        log.write("".join(traceback.format_exception(exc_type, exc, tb)))
        log.flush()

    def tk_error(exc_type, exc, tb):
        record("error", exc_type, exc, tb)
        if not shown:  # once is enough to know something's wrong
            shown.append(True)
            messagebox.showerror("GifMaker", f"Something went wrong: {exc}\n\nThe details are "
                                             f"in {path}")

    root.report_callback_exception = tk_error
    threading.excepthook = lambda a: record(f"error in {a.thread.name if a.thread else 'thread'}",
                                            a.exc_type, a.exc_value, a.exc_traceback)


def exit_promptly(grace=5):
    """Make sure the process ends soon after the window closes.

    Background work is told to stop, but if anything still holds the process
    open (a stuck ffmpeg, say), a lingering GifMaker.exe would block updates and
    reinstalls. After `grace` seconds, note what was stuck and force the exit.
    """
    log = _path("exit.log")
    try:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        f = open(log, "w", encoding="utf-8")  # kept open for the watchdog to write to
        faulthandler.dump_traceback_later(grace, exit=True, file=f)
    except (OSError, RuntimeError, ValueError):
        pass
