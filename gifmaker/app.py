"""The app: GifMaker's window, with the library and the editor in it, and starting it up.

What the editor does is in main_window/, a module for each subject.
"""

import os
import sys
import tkinter as tk
from tkinter import messagebox

from . import captions
from . import crash_log
from . import ffmpeg_tools as ff
from . import single_instance
from . import theme
from . import ui_thread
from .main_window.caption_tab import CaptionTabMixin
from .main_window.clip import ClipMixin
from .main_window.filing import FilingMixin
from .main_window.folder import FolderMixin
from .main_window.keys import KeysMixin
from .main_window.layout import LayoutMixin
from .main_window.marker_tab import MarkerTabMixin
from .main_window.opening import OpeningMixin, TkinterDnD
from .main_window.picture import PictureMixin
from .main_window.playback import PlaybackMixin
from .main_window.preview import PreviewMixin
from .main_window.saving import SavingMixin
from .main_window.slideshow import SlideshowMixin
from .main_window.tools import ToolsMixin
from .main_window.updates import UpdatesMixin
from .main_window.view import ViewMixin
from .version import __version__


class GifMakerApp(LayoutMixin, KeysMixin, OpeningMixin, FolderMixin, FilingMixin, SlideshowMixin,
                  ViewMixin, PreviewMixin, PlaybackMixin, PictureMixin, ClipMixin, MarkerTabMixin,
                  CaptionTabMixin, SavingMixin, ToolsMixin, UpdatesMixin):
    def __init__(self, root, ffmpeg):
        self.root = root
        self.ffmpeg = ffmpeg
        ui_thread.start(root)  # background work reports back through this
        ff.GPU.update(encode=bool(theme.load_setting("gpu_encode", True)),
                      decode=bool(theme.load_setting("gpu_decode", True)))
        ff.warm_up(ffmpeg)  # (whether the graphics card can encode, found out once)
        root.title("GifMaker" if __version__ == "dev" else f"GifMaker {__version__}")
        try:
            self.icon = tk.PhotoImage(file=asset("gifmaker.png"))
            root.iconphoto(True, self.icon)
        except tk.TclError:
            pass
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.view = "editor"  # or "library": which of the two screens is showing
        self.fullscreen = False
        self.status = tk.StringVar()  # results and problems; empty otherwise

        self._init_opening()
        self._init_folder()
        self._init_filing()
        self._init_slideshow()
        self._init_view()
        self._init_preview()
        self._init_playback()
        self._init_picture()
        self._init_clip()
        self._init_captions()
        self._init_saving()
        self._init_tools()

        self._build_ui()
        self._sections_changed()
        self._enable_drop()
        self._poll_frame_queue()
        if theme.load_setting("files_shown", False):
            root.after(50, lambda: self.toggle_files(True))
        try:  # take videos opened from Explorer while this window is open
            self.listener = single_instance.Listener(
                lambda path: ui_thread.call(lambda: self._handed_over(path)))
        except OSError:
            self.listener = None
        self._init_updates()

    def _setting_var(self, name, default):
        """A BooleanVar that's remembered between runs."""
        var = tk.BooleanVar(value=bool(theme.load_setting(name, default)))
        var.trace_add("write", lambda *_: theme.save_setting(name, var.get()))
        return var

    # ------------------------------------------------- library and editor
    def show_library(self, folder=None):
        """Switch to the library (on the open file's folder, with it selected)."""
        if self.view == "library":
            return
        if self.fullscreen:
            self.toggle_fullscreen()
        self.stop_slideshow()
        self.stop_playback()
        self._remember_files_width()
        self.view = "library"
        self.main.pack_forget()
        self.library.pack(fill="both", expand=True)
        current = self.video_path if self.video_path and os.path.exists(self.video_path) else None
        if folder is None and current:
            folder = os.path.dirname(os.path.abspath(current))
        self.library.shown(folder, select=current)

    def show_editor(self):
        if self.view == "editor":
            return
        self.view = "editor"
        self.library.hidden()
        self.library.pack_forget()
        self.main.pack(fill="both", expand=True)

    def close(self):
        self._remember_files_width()
        self.browser.close()
        self.library.close()
        if self.listener:
            self.listener.close()
        # Stop the sound before Tk and Python shut down, or PortAudio can crash on exit.
        if self.grid_window is not None:
            self.grid_window.close()
        if self.rename_window is not None:
            self.rename_window.close()  # stops it reading pictures' colours
        if self.recorder_window is not None:
            self.recorder_window.shutdown()  # stops ffmpeg recording
        if self.sequence_window is not None:
            self.sequence_window.cancel_requested = True
            self.sequence_window.busy = False
            self.sequence_window.close()
        captions.stop_all()  # whisper mustn't carry on after GifMaker has gone
        self.screenshot_hotkey.clear()
        self.player.close()
        self.root.destroy()


def asset(name):
    """Path of a file in the assets folder (bundled into the exe when built)."""
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), os.pardir))
    return os.path.join(base, "assets", name)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        from .selftest import run

        sys.exit(run(sys.argv[2]))
    video = sys.argv[1] if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]) else None
    if video and theme.load_setting("one_window", True) and single_instance.hand_over(video):
        return  # the GifMaker that's already open has it
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = None
    if TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
        except (RuntimeError, tk.TclError):
            root = None
    if root is None:
        root = tk.Tk()
    crash_log.start(root)
    theme.apply(root, theme.load_dark_setting())
    try:
        ffmpeg = ff.find_ffmpeg()
    except RuntimeError as e:
        root.withdraw()
        messagebox.showerror("GifMaker", str(e))
        return
    app = GifMakerApp(root, ffmpeg)
    if video:
        root.after(100, lambda: app.open_video(video))
    else:
        app.show_library()  # start on the library
    root.mainloop()
    app.player.close()
    crash_log.exit_promptly()


if __name__ == "__main__":
    main()
