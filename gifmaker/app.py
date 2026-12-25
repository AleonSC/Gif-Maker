"""GifMaker: pick a section of a video and turn it into a GIF."""

import bisect
import collections
import os
import queue
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from operator import itemgetter
from tkinter import filedialog, font, messagebox, ttk

from . import ffmpeg_tools as ff
from . import downloader
from . import captions
from . import files
from . import markers
from .markers_window import MarkersWindow, ask_and_add
from .captions_window import CaptionsWindow
from . import picture_edit as pe
from . import raw_photos
from . import single_instance
from . import sort_keys
from . import theme
from . import toolbar
from . import updater
from . import ui_thread
from . import windows
from .export_dialog import ANIMATION_DEFAULTS, ExportDialog
from .file_browser import FileBrowser
from .frame_picker import FramePicker
from .grid_player import GridPlayer
from .link_dialog import LinkDialog
from .rename_tool import RenameTool
from . import hotkey
from .screen_recorder import RecorderWindow, cursor_monitor, default_folder, take_screenshot
from .sequence_editor import SequenceEditor
from .player import Player
from .quick_look import QuickLook
from .library import LibraryView
from .settings_window import SettingsWindow
from .shortcuts import ShortcutsWindow
from .file_actions import FileActions, as_list, same
from .timeline import Timeline
from .tooltip import Tooltip
from .version import __version__

try:  # Drag and drop from Explorer needs the tkdnd extension; run without it if missing.
    from tkinterdnd2 import COPY, DND_FILES, DND_TEXT, TkinterDnD
except ImportError:
    TkinterDnD = None

PREVIEW_W, PREVIEW_H = 720, 405  # starting size of the video area
START_VIEW_H = 480  # as tall as the video area starts out, if the screen has room
MIN_VIEW_H = 180  # the window can be shrunk until the video area is this tall
VIEW_RESIZE_MS = 150  # re-render at the new size once resizing pauses this long
MAX_GIF_SECONDS = 30
MAX_PLAYBACK_FPS = 30
PLAY_SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)
MAX_BOOST = 400  # percent
LOUDEST = 150  # the volume slider's end: up to 100 is the volume, and past it the boost
EDIT_TABS = ("Sections", "Markers", "Captions")
MAX_THUMBNAILS = 300  # cached keyframes for instant scrubbing (~65 MB at most)
SLIDE_SECONDS = (2, 3, 5, 10, 20, 30, 60)  # slideshow intervals offered
LISTING_MAX_AGE = 5  # seconds a folder listing is trusted for (see _folder_videos)
PREFETCH_KEEP = 8  # pictures loaded ahead for the arrows (each up to a few MB)
MAX_ZOOM = 16  # times bigger than fitting the view
ZOOM_STEP = 1.25  # per notch of the mouse wheel
ZOOM_SETTLE_MS = 90  # re-render the zoomed picture once the wheel or drag pauses this long
SCRUB_SETTLE_MS = 120  # fetch the exact frame once the slider rests this long
_VIDEO_PATTERNS = "*.mp4 *.mkv *.mov *.avi *.webm *.wmv *.flv *.m4v *.mpg *.mpeg *.ts *.gif"
_IMAGE_PATTERNS = " ".join("*" + ext for ext in sorted(ff.IMAGE_EXTENSIONS))
OPEN_TYPES = [("Videos and pictures", f"{_VIDEO_PATTERNS} {_IMAGE_PATTERNS}"),
              ("Videos", _VIDEO_PATTERNS), ("Pictures", _IMAGE_PATTERNS), ("All files", "*.*")]
NO_TRANSFORM = {"rotate": 0, "flip": False, "crop": (0.0, 0.0, 1.0, 1.0)}
VIDEO_EXTENSIONS = {pattern[1:] for pattern in _VIDEO_PATTERNS.split()}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | ff.IMAGE_EXTENSIONS  # what folder browsing shows
# Keyboard shortcuts are ignored while one of these has focus.
_NO_SHORTCUT_WIDGETS = (ttk.Entry, tk.Entry, ttk.Combobox, ttk.Spinbox, ttk.Button, ttk.Checkbutton)
# The arrow keys go between files unless a box is being typed in (a focused button is fine).
SHIFT = 0x1  # Tk's event.state bit for the Shift key
DOT = "  \u00B7  "  # between a file's details
_TYPING_WIDGETS = (ttk.Entry, tk.Entry, ttk.Combobox, ttk.Spinbox)


class GifMakerApp:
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
        self.video_path = None
        self.video_stamp = None  # its modified time and size when it was opened
        self.duration = 0.0
        self.video_fps = 0.0
        self.video_width = 0
        self.video_height = 0
        self.has_audio = False
        self.is_image = False  # a still picture is open (no timeline, playing or GIFs)
        self.transform = dict(NO_TRANSFORM)  # rotate/flip/crop last used for saving
        self.sections = []  # (start, end) parts to keep when saving a video
        self.section_sel = None  # index of the section the clip's start and end are editing
        self._loading_section = False
        self.video_token = 0  # bumped per opened video so stale work is ignored
        self.preview_image = None
        self.shown_t = None  # video time of the frame currently in the preview
        self.peek_t = None  # a frame picker frame shown in the preview without going there
        self.thumbs = []  # (seconds, rgb24 bytes), filled in by a background thread
        self.thumbs_done = False
        self.thumb_size = (0, 0)
        self.frame_busy = False
        self.frame_want = None
        self.frame_queue = queue.Queue()
        self.settle_job = None
        self.resume_play = None  # (end, clip) to carry on playing after a timeline drag
        self.busy = False
        self.save_progress = tk.DoubleVar(value=0.0)  # how far the save under way is, 0..1
        self.cancel_requested = False
        self.fullscreen = False
        self.grid_window = None
        self.rename_window = None
        self.markers_window = None
        self.recorder_window = None
        saved_key = theme.load_setting("screenshot_key", None)
        self.screenshot_key = saved_key if hotkey.valid(saved_key) else None
        self.screenshot_hotkey = hotkey.GlobalHotkey(self.take_screenshot)
        self.screenshot_hotkey.set(self.screenshot_key)
        self.sequence_window = None
        self.view_w, self.view_h = PREVIEW_W, PREVIEW_H  # size of the video area
        self.resize_job = None
        self.listing = None  # (folder, its modified time, paths, {normcased path: index}, when)
        self.prefetched = collections.OrderedDict()  # (path, mtime) -> (info, size, ppm)
        self.slideshow = False
        self.slide_job = None
        self.slide_seconds = tk.IntVar(value=int(theme.load_setting("slide_seconds", 5)))
        self.slide_seconds.trace_add("write", lambda *_: self._slide_setting_changed())
        self.slide_videos = self._setting_var("slide_videos", True)
        self.slide_shuffle = self._setting_var("slide_shuffle", False)
        self.slide_loop = self._setting_var("slide_loop", True)
        self.zoom = None  # (x, y, magnification): see _region()
        self.sort_keys = sort_keys.load()  # {key: folder}
        self.settings_window = None
        self.shortcuts_window = None
        self.last_sort = None  # [(from, to)] of the files last moved, for Ctrl+Z
        self.zoom_job = None
        self.pan = None
        self.pic_edit = dict(pe.NO_EDIT)  # rotate / flip / crop shown, not yet saved
        self.crop_box = None  # a picture_edit.CropBox while cropping

        self.player = Player(root, ffmpeg, self._on_play_frame, self._on_play_end)
        self.play_clip = False  # looping the start..end range rather than playing on
        self.play_image = None
        self.play_shown = None
        self.play_region = None
        self.raw_image, self.raw_region = None, None  # the still frame as decoded, and its part

        self.position = tk.DoubleVar(value=0.0)
        self.start_text = tk.StringVar(value="0:00.000")
        self.end_text = tk.StringVar(value="0:00.000")
        self.formats = ff.available_formats(ffmpeg)
        # Format, direction, fps, size... of animations: set in the Make GIF window.
        saved = theme.load_setting("animation", {})
        self.anim_options = dict(ANIMATION_DEFAULTS)
        if isinstance(saved, dict):
            self.anim_options.update((k, v) for k, v in saved.items() if k in ANIMATION_DEFAULTS)
        self.show_folder = self._setting_var("show_folder", False)
        self.autoplay = self._setting_var("autoplay", False)
        self.one_window = self._setting_var("one_window", True)
        self.loop_video = self._setting_var("loop_video", False)
        self.show_captions = self._setting_var("captions_show", True)
        self.burn_captions = self._setting_var("captions_burn", False)
        self.captions = []  # the open video's: [(start, end, text)]
        self.caption_job = None  # captions.Job making captions in the background
        self.captions_window = None
        self.after_save = {}  # saved path -> what to do once it's saved
        self.dark_mode = tk.BooleanVar(value=theme.dark)
        self.sound = tk.BooleanVar(value=True)
        self.play_speed = tk.StringVar(value="1\u00D7")
        self.loudness = tk.DoubleVar(value=100)  # 0..LOUDEST; not saved, so it never starts loud
        self.status = tk.StringVar()  # results and problems; empty otherwise
        self.view = "editor"  # or "library": which of the two screens is showing
        self.actions = FileActions(self)  # delete, move, rename... for any file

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
        self.new_release = None  # a newer release, once found
        self.running_mutex = updater.mark_running()
        self._report_last_update()
        if updater.can_update():
            threading.Thread(target=self._check_for_update, daemon=True).start()
        test_setup = os.environ.get("GIFMAKER_TEST_UPDATE")
        if test_setup:  # the build's update test: install this setup as if clicked
            root.after(3000, lambda: self._run_installer(test_setup, "test"))

    def _setting_var(self, name, default):
        """A BooleanVar that's remembered between runs."""
        var = tk.BooleanVar(value=bool(theme.load_setting(name, default)))
        var.trace_add("write", lambda *_: theme.save_setting(name, var.get()))
        return var

    def _toggle_dark(self):
        theme.apply(self.root, self.dark_mode.get())
        theme.save_dark_setting(self.dark_mode.get())

    def open_grid(self):
        """Open the grid player (starting with the current video), or bring it to the front."""
        if self.grid_window is not None:
            self.grid_window.lift()
            return
        self.stop_playback()
        self.grid_window = GridPlayer(self, OPEN_TYPES)
        if self.video_path:
            self.grid_window.after(100, lambda: self.grid_window and self.grid_window.add(self.video_path))

    def open_sequence(self):
        """Open the timeline editor (or bring it to the front)."""
        if self.sequence_window is not None:
            self.sequence_window.lift()
            return
        self.stop_playback()
        self.sequence_window = SequenceEditor(self, OPEN_TYPES)
        if self.video_path:
            self.sequence_window.after(100, lambda: self.sequence_window and
                                       self.sequence_window.add_current())

    def open_saved(self, path):
        """Open a video another window made (a recording, a timeline edit) in this one."""
        self.root.deiconify()
        self.root.lift()
        self.open_video(path)

    def open_recorder(self):
        if self.recorder_window is not None and self.recorder_window.winfo_exists():
            self.recorder_window.deiconify()
            self.recorder_window.lift()
            return
        self.recorder_window = RecorderWindow(self, self._recorded)

    def apply_screenshot_key(self, key):
        """Bind (or with None, remove) the screenshot hotkey; returns an error sentence or None."""
        error = self.screenshot_hotkey.set(key)
        if error:
            self.screenshot_hotkey.set(self.screenshot_key)  # keep the old one
            return error
        self.screenshot_key = key
        theme.save_setting("screenshot_key", key)
        return None

    def take_screenshot(self):
        """The screenshot hotkey was pressed: save the screen the mouse is on."""
        folder = theme.load_setting("record_folder", "") or default_folder()
        take_screenshot(self.ffmpeg, cursor_monitor(self.root), folder, self._screenshot_done)

    def _screenshot_done(self, path, error):
        if error:
            self.status.set(f"Screenshot failed: {error}")
        else:
            self.status.set(f"Saved screenshot {path}")

    def _recorded(self, path, note):
        self.open_saved(path)
        if not self.busy:  # (else it says to wait for the save)
            self.status.set(f"Recorded {os.path.basename(path)}{note}.")

    def open_rename_tool(self, folder=None):
        """Open the folder renaming tool (on folder, else the current video's), or bring
        it forward."""
        if self.rename_window is not None:
            self.rename_window.lift()
            return
        if folder is None and self.video_path:
            folder = os.path.dirname(os.path.abspath(self.video_path))
        self.rename_window = RenameTool(self, VIDEO_EXTENSIONS, folder)

    def release_folder(self, folder):
        """Let go of any video from folder that's open (Windows can't rename open files).

        Returns a function to call afterwards with {old path (normcased): new path};
        it reopens the main window's video under its new name, with its sections.
        """
        key = os.path.normcase(os.path.abspath(folder))
        return self._release(
            lambda path: os.path.normcase(os.path.dirname(os.path.abspath(path))) == key)

    def _release(self, matches):
        """release_folder() for the open videos whose paths matches(path) picks."""
        if self.grid_window is not None:
            for tile in list(self.grid_window.tiles):
                if tile.path and matches(tile.path):
                    self.grid_window.remove(tile)
        if self.sequence_window is not None:
            self.sequence_window.uses(matches)
        job = self.caption_job
        if job and matches(job.path):  # (what's done is kept, and found again by Continue)
            job.cancel()
        if not self.video_path or not matches(self.video_path):
            return lambda mapping: None
        path, position = self.video_path, self.position.get()
        sections, start, end = list(self.sections), self.start_text.get(), self.end_text.get()
        self.sections = []  # kept above; don't ask about losing them
        self.clear_video()

        def reopen(mapping):
            self.listing = None  # files were renamed: list the folder again
            new = mapping.get(os.path.normcase(os.path.abspath(path)), path)
            if not os.path.exists(new):
                return
            self.open_video(new, show=False)  # (staying in the library if that's showing)
            if self.video_path == new:  # put the work back as it was
                self.sections = sections
                self._sections_changed()
                self.start_text.set(start)
                self.end_text.set(end)
                self._seek(position)

        return reopen

    # ------------------------------------------------------------ rename
    def start_rename(self):
        """Edit the video's name in place of its label; Enter renames the file."""
        if not self.video_path or self.rename_entry is not None:
            return
        stem = os.path.splitext(os.path.basename(self.video_path))[0]
        entry = self.rename_entry = ttk.Entry(self.file_label.master)
        entry.insert(0, stem)
        entry.select_range(0, "end")
        entry.place(in_=self.file_label, x=0, y=0, relwidth=1, relheight=1)
        entry.focus_set()
        entry.bind("<Return>", lambda e: self._finish_rename(True) or "break")
        entry.bind("<Escape>", lambda e: self._finish_rename(False) or "break")
        entry.bind("<FocusOut>", lambda e: self._finish_rename(True))

    def _finish_rename(self, keep):
        entry, self.rename_entry = self.rename_entry, None
        if entry is None:
            return
        name = entry.get().strip().rstrip(".")
        entry.destroy()
        self.root.focus_set()
        if not keep or not self.video_path:
            return
        folder = os.path.dirname(os.path.abspath(self.video_path))
        old = os.path.basename(self.video_path)
        stem, ext = os.path.splitext(old)
        if not name or name == stem:
            return
        if any(c in files.INVALID_NAME_CHARS or ord(c) < 32 for c in name):
            messagebox.showerror("Can't rename", "A file name can't contain any of these: "
                                 + " ".join(files.INVALID_NAME_CHARS))
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before renaming.")
            return
        new = name + ext
        if os.path.exists(os.path.join(folder, new)) and \
                os.path.normcase(new) != os.path.normcase(old):
            messagebox.showerror("Can't rename", f"\u201c{new}\u201d already exists in this folder.")
            return
        key = os.path.normcase(os.path.abspath(self.video_path))
        reopen = self._release(lambda path: os.path.normcase(os.path.abspath(path)) == key)
        self._rename_when_free(folder, old, new, reopen, tries=15)

    def _rename_when_free(self, folder, old, new, reopen, tries):
        # The players take a moment to let go of the file, and Windows won't rename
        # a file that's still open, so retry for a couple of seconds.
        try:
            files.rename_all(folder, [(old, new)])
        except OSError as e:
            if tries > 0 and not isinstance(e, FileExistsError):
                self.root.after(150, lambda: self._rename_when_free(folder, old, new, reopen,
                                                                    tries - 1))
                return
            reopen({})  # open it again under its old name
            messagebox.showerror("Couldn't rename", str(e))
            return
        reopen({os.path.normcase(os.path.join(folder, old)): os.path.join(folder, new)})
        if self.rename_window is not None:
            self.rename_window.reload()
        self.status.set(f"Renamed to {new}")

    # ----------------------------------------------------------- updates
    def _check_for_update(self):
        try:
            found = updater.check()
        except (OSError, ValueError, KeyError):
            return  # offline, or GitHub is busy: try again next time
        if found:
            ui_thread.call(lambda: self._update_found(found))

    def _update_found(self, found):
        self.new_release = found
        self.library.show_update(found)
        self.update_btn.config(text=f"Update to {found['version']}")
        self.update_btn.pack(side="right", padx=(10, 0))
        Tooltip(self.update_btn, "A newer GifMaker is out: click to install it "
                                 "(GifMaker restarts)" if updater.is_installed() else
                                 "A newer GifMaker is out: click to open its download page")

    def install_update(self):
        """Download the new installer and run it; it replaces and restarts the app."""
        found = self.new_release
        if not updater.is_installed() or not found["setup_url"]:
            webbrowser.open(found["page"])  # a portable copy: download it by hand
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before updating.")
            return
        lost = f"\n\nYour {len(self.sections)} section(s) will be lost." if self.sections else ""
        if not messagebox.askyesno("Update GifMaker",
                                   f"Download and install GifMaker {found['version']}? It closes "
                                   f"and opens again when it's done.{lost}"):
            return
        self.update_btn.config(state="disabled")

        def progress(frac):
            ui_thread.call(lambda: self.status.set(f"Downloading the update... {frac:.0%}"))

        def work():
            try:
                path = updater.download(found, progress)
            except OSError as e:
                ui_thread.call(lambda e=e: self._update_failed(e))
                return
            ui_thread.call(lambda: self._run_installer(path))

        self.status.set("Downloading the update...")
        threading.Thread(target=work, daemon=True).start()

    def _update_failed(self, error):
        self.update_btn.config(state="normal")
        self.status.set(f"Couldn't download the update: {error}")

    def _run_installer(self, path, version=None):
        version = version or (self.new_release or {}).get("version", "")
        theme.save_setting("pending_update", {"from": __version__, "to": version})
        try:
            updater.install(path)
        except OSError as e:
            theme.save_setting("pending_update", None)
            self._update_failed(e)
            return
        self.close()

    def _report_last_update(self):
        """Say how the update started last time went (it runs while the app is closed)."""
        pending = theme.load_setting("pending_update", None)
        if not isinstance(pending, dict):
            return
        theme.save_setting("pending_update", None)
        if __version__ != pending.get("from"):
            self.status.set(f"Updated to {__version__}.")
            return
        detail = ""
        try:
            with open(updater.log_path(), encoding="utf-8", errors="replace") as f:
                lines = [l.strip() for l in f if l.strip()]
            errors = [l for l in lines if "error" in l.lower() or "abort" in l.lower()]
            detail = (errors or lines or [""])[-1].split(" ", 2)[-1].strip()[:160]
        except OSError:
            pass
        self.status.set(f"The update to {pending.get('to') or 'the new version'} didn't install"
                        + (f" ({detail})" if detail else "") + ". Click Update to try again.")

    def _handed_over(self, path):
        """Another copy of GifMaker passed us a video: come to the front and open it."""
        if self.root.state() == "iconic":
            self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)  # Windows won't always let a window come forward
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it), then open "
                            f"{os.path.basename(path)} again.")
            return
        self.open_video(path)

    def close(self):
        self._remember_files_width()
        self.browser.close()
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

    @property
    def playing(self):
        return self.player.playing

    # ---------------------------------------------------------------- UI
    def _styles(self):
        """Fonts for this window's own styles (redone when the theme changes)."""
        style = ttk.Style(self.root)
        base = font.nametofont("TkDefaultFont")
        nav = base.copy()
        nav.configure(size=20, weight="bold")
        bold = base.copy()
        bold.configure(weight="bold")
        title = base.copy()
        title.configure(weight="bold", size=base.cget("size") + 2)
        small = base.copy()
        small.configure(size=max(7, base.cget("size") - 1), weight="bold")
        self._fonts = (nav, bold, title, small)  # Tk forgets fonts Python stops referring to
        style.configure("Nav.TButton", font=nav, padding=(2, 0))
        style.configure("Head.TLabel", font=bold)
        style.configure("Title.TLabel", font=title)
        # Small capitals over a group of controls, like the library's sidebar headings.
        style.configure("Section.TLabel", font=small, foreground=theme.colors["muted"])

    def _build_ui(self):
        self._styles()
        theme.on_change(self._styles)
        main = self.main = ttk.Frame(self.root)
        main.pack(fill="both", expand=True)

        # Header, like the library's: back to it, the file's name and details, then
        # the file's actions, the views and Settings on the right.
        top = ttk.Frame(main, padding=(12, 8))
        back = ttk.Button(top, text="‹ Library", command=self.show_library)
        back.pack(side="left")
        Tooltip(back, "Back to the folder's files, with the tools  (Esc)")
        keys = ttk.Button(top, text="?", width=3, command=self.open_shortcuts)
        keys.pack(side="right", padx=(4, 0))
        Tooltip(keys, "Keyboard shortcuts  (?)")
        settings = ttk.Button(top, text="Settings", command=self.open_settings)
        settings.pack(side="right")
        Tooltip(settings, lambda: "Dark mode, autoplay, slideshow, sort keys, recording, "
                                  "downloads and updates\n\nSort keys:\n"
                                  + sort_keys.summary(self.sort_keys))
        ttk.Separator(top, orient="vertical").pack(side="right", fill="y", padx=10, pady=3)
        self.slide_btn = ttk.Menubutton(top, text="Slideshow", menu=self._slideshow_menu(top))
        tools = ttk.Menubutton(top, text="Tools", width=6)
        tools.config(menu=self._tools_menu(tools))
        tools.pack(side="right", padx=(4, 0))
        Tooltip(tools, "Download link, Record screen, Grid player, Timeline edit and Rename files")
        self.slide_btn.pack(side="right")
        Tooltip(self.slide_btn, "Go through the folder's files by themselves  (F5 to start "
                                "or stop, Esc to stop)")
        self.files_btn = ttk.Button(top, text="Files", width=7, command=self.toggle_files)
        self.files_btn.pack(side="right", padx=(0, 4))
        Tooltip(self.files_btn, "Show the videos in this folder as thumbnails beside the "
                                "player  (F3)")
        ttk.Separator(top, orient="vertical").pack(side="right", fill="y", padx=10, pady=3)
        more = ttk.Menubutton(top, text="More", width=6)
        more.config(menu=self._file_menu(more))
        more.pack(side="right", padx=(4, 0))
        Tooltip(more, "Rename or delete the file, or copy its path")
        for text, command, tip in reversed((
                ("Open...", self.open_video, "Open a video  (Ctrl+O, or drag one onto the window)"),
                ("Show in folder", self.reveal_current,
                 "Open its folder in Explorer with it selected  (Ctrl+E)"))):
            button = ttk.Button(top, text=text, command=command)
            button.pack(side="right", padx=(4, 0))
            Tooltip(button, tip)
        # The name, bold like the library's title, and its details muted beside it.
        # width=1 on the details: a long name leaves them less room, not a wider window.
        self.file_label = ttk.Label(top, text="No file open", style="Muted.TLabel")
        self.file_label.pack(side="left", padx=(16, 0))
        Tooltip(self.file_label, lambda: f"{self.video_path}\nDouble-click to rename it"
                if self.video_path else "No file open")
        self.file_label.bind("<Double-Button-1>", lambda e: self.start_rename())
        self.file_info = ttk.Label(top, style="Muted.TLabel", width=1)
        self.file_info.pack(side="left", fill="x", expand=True, padx=(16, 12))
        self.file_info.bind("<Configure>", lambda e: self._fit_details())
        self.file_details = []  # the length, size...: as many as fit are shown
        Tooltip(self.file_info, lambda: DOT.join(self.file_details) or "No file open")
        self.rename_entry = None
        top_line = ttk.Separator(main, orient="horizontal")

        # The video, with back/next buttons for the other videos in its folder. It
        # takes whatever room the window has, and the picture is scaled to fit.
        # The video and (when shown) the folder's files beside it, with a draggable
        # divider between them.
        self.split = ttk.PanedWindow(main, orient="horizontal")
        view = ttk.Frame(self.split)
        self.split.add(view, weight=1)
        self.browser = FileBrowser(self.split, self.ffmpeg, self._browser_open,
                                   lambda: self.toggle_files(False), self._quick_look)
        self.quick_look = None
        self.files_shown = False
        self.back_btn = ttk.Button(view, text="‹", width=2, style="Nav.TButton",
                                   command=lambda: self.open_neighbour(-1))
        self.back_btn.pack(side="left", fill="y", padx=(0, 4))
        Tooltip(self.back_btn, lambda: self._neighbour_tip(-1))
        self.next_btn = ttk.Button(view, text="›", width=2, style="Nav.TButton",
                                   command=lambda: self.open_neighbour(1))
        self.next_btn.pack(side="right", fill="y", padx=(4, 0))
        Tooltip(self.next_btn, lambda: self._neighbour_tip(1))
        self.canvas = tk.Canvas(view, width=PREVIEW_W, height=PREVIEW_H,
                                bg="#111", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Double-Button-1>", self.toggle_fullscreen)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(seq, self._wheel_zoom)
        self.canvas.bind("<ButtonPress-1>", self._pan_start)
        self.canvas.bind("<B1-Motion>", self._pan)
        self.canvas.bind("<ButtonRelease-1>", self._pan_end)
        self.canvas.bind("<Motion>", self._canvas_hover)
        self.canvas.bind("<Button-2>", lambda e: self.reset_zoom())
        self.canvas.bind("<Configure>", self._on_view_resize)
        self.canvas_text = self.canvas.create_text(
            PREVIEW_W // 2, PREVIEW_H // 2, fill="#888",
            text="Open a video, or drag and drop one here.")
        self.canvas_img = self.canvas.create_image(PREVIEW_W // 2, PREVIEW_H // 2)
        self.zoom_text = self.canvas.create_text(10, 8, anchor="nw", fill="#dddddd", text="")
        # The caption: white words over black copies of them, so it reads on anything.
        self.caption_items = [self.canvas.create_text(0, 0, anchor="s", justify="center",
                                                      fill="black", text="")
                              for _ in range(8)]
        self.caption_items.append(self.canvas.create_text(0, 0, anchor="s", justify="center",
                                                          fill="white", text=""))
        self.caption_shown = None

        # Timeline across the full width, with the time and fullscreen on the right.
        scrub = self.scrub_bar = ttk.Frame(main)
        self.timeline = Timeline(scrub, on_seek=self._on_drag, on_seek_end=self._seek_end,
                                 on_marker=self._on_marker, on_section=self._select_section,
                                 on_flag=self._goto_flag,
                                 on_hover=lambda t, x: self.frame_picker.hover(t, x))
        self.timeline.pack(side="left", fill="x", expand=True)
        # Resting the mouse on the timeline slides up the frames around that point.
        self.frame_picker = FramePicker(main, self, self.timeline)
        self.position.trace_add("write", lambda *_: self.timeline.set_position(self.position.get()))
        self.position.trace_add("write", lambda *_: self._show_caption(self.position.get()))
        self.pos_label = ttk.Label(scrub, width=19, anchor="e")
        self.pos_label.pack(side="left", padx=(6, 0), anchor="n", pady=(4, 0))
        fs = ttk.Button(scrub, text="⛶", width=3, command=self.toggle_fullscreen)
        fs.pack(side="left", padx=(6, 0), anchor="n")
        Tooltip(fs, "Fullscreen  (F11 or double-click the video; Esc to leave)")
        self._show_time(0)

        # Play bar, in headed groups like the other tool windows' toolbars: playing,
        # stepping, marking and sound on the left, saving on the right.
        bar = self.play_bar = ttk.Frame(main)
        g = toolbar.group(bar, "PLAYBACK")
        self.play_btn = toolbar.add(g, ttk.Button(g, text="▶ Play", width=9,
                                                  command=self.toggle_play))
        Tooltip(self.play_btn, "Play or pause  (Space)")
        self.clip_btn = toolbar.add(g, ttk.Button(g, text="↻ Play clip", width=11,
                                                  command=self.toggle_play_clip))
        Tooltip(self.clip_btn, "Play just the clip, over and over")
        speed = toolbar.add(g, ttk.Combobox(g, textvariable=self.play_speed, width=5,
                                            state="readonly",
                                            values=[f"{v:g}×" for v in PLAY_SPEEDS]), gap=6)
        speed.bind("<<ComboboxSelected>>", lambda e: self._restart_playback())
        Tooltip(speed, "Playback speed (sound keeps its pitch)")
        loop = toolbar.add(g, ttk.Checkbutton(g, text="Loop", variable=self.loop_video), gap=8)
        Tooltip(loop, "Play starts the video again from the beginning when it reaches the end")
        g = toolbar.group(bar, "STEP")
        for label, delta, tip in (("-1s", -1, "Back 1 second"),
                                  ("-1f", "-f", "Back 1 frame  (Shift+\u2190)"),
                                  ("+1f", "+f", "Forward 1 frame  (Shift+\u2192)"),
                                  ("+1s", 1, "Forward 1 second")):
            button = toolbar.add(g, ttk.Button(g, text=label, width=3,
                                               command=lambda d=delta: self.step(d)), gap=1)
            Tooltip(button, tip)
        # While watching: clip start, clip end, and keep as a section.
        g = toolbar.group(bar, "SET CLIP")
        for text, command, tip in (
                ("[", self.set_start, "Start the clip here  ( [ key )"),
                ("]", self.set_end, "End the clip here  ( ] key )")):
            button = toolbar.add(g, ttk.Button(g, text=text, width=2, command=command), gap=1)
            Tooltip(button, tip)
        self.section_btn = toolbar.add(g, ttk.Button(g, text="+ Section", width=9,
                                                     command=self._section_button))
        Tooltip(self.section_btn, "Keep the clip as a section of the video you save "
                                  "(or finish changing the section you're editing)")
        g = toolbar.group(bar, "SOUND")
        self.sound_check = toolbar.add(g, ttk.Checkbutton(g, text="On", variable=self.sound,
                                                          command=self._sound_toggled))
        Tooltip(self.sound_check, "Play the sound")
        vol = toolbar.add(g, ttk.Scale(g, from_=0, to=LOUDEST, variable=self.loudness, length=105,
                                       command=lambda v: self._volume_changed()), gap=6)
        Tooltip(vol, f"Volume. Past 100% it makes quiet videos louder, up to {MAX_BOOST}% "
                     "(loud parts may distort).")
        self.volume_label = toolbar.add(g, ttk.Label(g, text="100%", width=5))
        g = toolbar.group(bar, "SAVE", side="right")
        g.master.pack_configure(padx=(14, 0))  # clear of the sound in a narrow window
        self.snap_btn = toolbar.add(g, ttk.Button(g, text="Snapshot...", width=11,
                                                  command=self.save_snapshot))
        Tooltip(self.snap_btn, "Save the frame you're looking at as a picture")
        self.video_btn = toolbar.add(g, ttk.Button(g, text="Save video...",
                                                   command=self.save_clip_video))
        Tooltip(self.video_btn, "Save the sections (or just the clip) as a new video")
        self.make_btn = toolbar.add(g, ttk.Button(g, text="Make GIF...", style="Accent.TButton",
                                                  command=self.make_gif))
        self.make_btn.pack_configure(fill="y")  # as tall as the others, which the theme draws
        Tooltip(self.make_btn, "Make a GIF, WebP or animated PNG of the clip (or of each "
                               "section), with a live preview of the options")
        for box in bar.winfo_children():  # group headings like the library's sidebar
            if isinstance(box, ttk.Frame):
                box.winfo_children()[0].config(style="Section.TLabel")

        # The clip; and under it the sections, markers and captions, which share a row:
        # tabs with how many there are, and the chosen one's controls beside them.
        edit = self.edit_frame = ttk.Frame(main)
        clip = ttk.Frame(edit)
        clip.pack(fill="x", pady=3)
        ttk.Label(clip, text="CLIP", style="Section.TLabel").pack(side="left", padx=(0, 12))
        tabs = self.tab_row = ttk.Frame(edit)
        tabs.pack(fill="x", pady=3)
        tabs.columnconfigure(len(EDIT_TABS), weight=1)
        self.edit_tab = tk.StringVar()
        self.tab_buttons, self.tab_controls = {}, {}
        for i, name in enumerate(EDIT_TABS):
            button = ttk.Radiobutton(tabs, text=name, value=name, variable=self.edit_tab,
                                     style="Toolbutton", width=13,
                                     command=lambda n=name: self._show_tab(n, remember=True))
            button.grid(row=0, column=i, padx=(0, 2))
            self.tab_buttons[name] = button
            self.tab_controls[name] = ttk.Frame(tabs)
        sec, marks, caps = self.tab_controls.values()

        for text, var, tip, go, key in (
                ("Start", self.start_text, "green handle; or press [ at the playhead",
                 self.goto_start, "Home"),
                ("End", self.end_text, "red handle; or press ] at the playhead",
                 self.goto_end, "End")):
            ttk.Label(clip, text=text).pack(side="left", padx=(0, 4))
            entry = ttk.Entry(clip, textvariable=var, width=10)
            entry.pack(side="left", padx=(0, 2))
            entry.bind("<Return>", lambda e, v=var: self.goto(v))
            Tooltip(entry, f"Seconds or m:ss.sss (Enter jumps there). Or drag the {tip}.")
            button = ttk.Button(clip, text="Go", width=4, command=go)
            button.pack(side="left", padx=(0, 12))
            Tooltip(button, f"Move the playhead to the clip's {text.lower()}  ({key})")
        self.length_label = ttk.Label(clip)
        self.length_label.pack(side="left")
        for var in (self.start_text, self.end_text):
            var.trace_add("write", lambda *_: self._range_changed())

        # (Each tab's tools show once there's something to use them on.)
        self.section_tools = ttk.Frame(sec)
        self.remove_section_btn = ttk.Button(self.section_tools, text="Remove",
                                             command=self.remove_section, state="disabled")
        self.remove_section_btn.pack(side="left")
        Tooltip(self.remove_section_btn, "Remove the section you're editing")
        self.clear_sections_btn = ttk.Button(self.section_tools, text="Clear all...",
                                             command=self.ask_clear_sections)
        self.clear_sections_btn.pack(side="left", padx=(4, 0))
        self.section_label = ttk.Label(sec, style="Muted.TLabel", width=1)
        self.section_label.pack(side="left", fill="x", expand=True)

        button = ttk.Button(marks, text="+ Marker", command=self.add_marker)
        button.pack(side="left", padx=(0, 10))
        Tooltip(button, "Put a marker with a note at the playhead  (M). It's kept with the "
                        "video, so it's there whenever you open it again.")
        self.marker_tools = ttk.Frame(marks)
        button = ttk.Button(self.marker_tools, text="List...", command=self.show_markers)
        button.pack(side="left")
        Tooltip(button, "All this video's markers: click one to jump to it, or change or "
                        "delete it  (Shift+M)")
        self.markers_label = ttk.Label(marks, style="Muted.TLabel", width=1)
        self.markers_label.pack(side="left", fill="x", expand=True)

        self.caption_btn = ttk.Button(caps, text="Make captions", width=16,
                                      command=self.caption_button)
        self.caption_btn.pack(side="left", padx=(0, 10))
        Tooltip(self.caption_btn, lambda: self._caption_tip())
        tools = self.caption_tools = ttk.Frame(caps)
        b = ttk.Button(tools, text="List...", command=self.show_captions_list)
        b.pack(side="left")
        Tooltip(b, "All the captions: search them, click one to jump to it, fix their words")
        b = ttk.Button(tools, text="Export .srt...", command=self.export_srt)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "Save the captions as a subtitle file (.srt) that other players can show")
        b = ttk.Checkbutton(tools, text="Show", variable=self.show_captions,
                            command=lambda: self._show_caption(self.position.get()))
        b.pack(side="left", padx=(10, 0))
        Tooltip(b, "Show the captions over the video as it plays")
        b = ttk.Checkbutton(tools, text="Burn into saves", variable=self.burn_captions)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "Draw the captions into the picture of the GIFs and videos you save "
                   "(Make GIF, Save video, and Timeline edit)")
        self.captions_label = ttk.Label(caps, style="Muted.TLabel", width=1)
        self.captions_label.pack(side="left", fill="x", expand=True)

        # Turning, cropping and saving a picture (shown in place of the play bar and clip rows).
        pic = self.pic_bar = ttk.Frame(main)
        ttk.Label(pic, text="PICTURE", style="Section.TLabel", width=10).pack(
            side="left", padx=(0, 12))
        self.pic_tools = ttk.Frame(pic)
        self.pic_tools.pack(side="left")
        for text, command, tip in (
                ("⟲ Left", lambda: self.rotate_picture(-90),
                 "Turn it a quarter to the left  (Ctrl+Shift+R)"),
                ("⟳ Right", lambda: self.rotate_picture(90),
                 "Turn it a quarter to the right  (Ctrl+R)"),
                ("Flip", self.flip_picture, "Mirror it left to right"),
                ("Crop", self.start_crop, "Drag a box on the picture to keep just that part"),
                ("Reset", self.reset_picture_edits, "Undo the turning and cropping")):
            button = ttk.Button(pic, text=text, command=command)
            button.pack(in_=self.pic_tools, side="left", padx=(0, 4))
            Tooltip(button, tip)
        self.crop_tools = ttk.Frame(pic)  # shown instead while cropping
        ttk.Label(self.crop_tools, text="Shape").pack(side="left", padx=(0, 4))
        self.crop_aspect = tk.StringVar(value="Free")
        aspect = ttk.Combobox(self.crop_tools, textvariable=self.crop_aspect, state="readonly",
                              values=list(pe.ASPECTS), width=9)
        aspect.pack(side="left", padx=(0, 8))
        aspect.bind("<<ComboboxSelected>>",
                    lambda e: self.crop_box and self.crop_box.set_aspect(self.crop_aspect.get()))
        done = ttk.Button(self.crop_tools, text="✓ Done", command=self.finish_crop)
        done.pack(side="left", padx=(0, 4))
        Tooltip(done, "Keep this crop  (Enter)")
        ttk.Button(self.crop_tools, text="Cancel", command=self.cancel_crop).pack(side="left")
        self.apply_btn = ttk.Button(pic, text="Apply to file", command=self.apply_picture_edits)
        self.apply_btn.pack(side="right")
        Tooltip(self.apply_btn, lambda: (
            "Camera RAW photos can't be changed; use Save copy instead"
            if self.video_path and raw_photos.is_raw(self.video_path) else
            "Save the turned / cropped picture over the file  (Ctrl+S). "
            + ("The original goes to the Recycle Bin." if sys.platform == "win32"
               else "The original is replaced.")))
        self.copy_btn = ttk.Button(pic, text="Save copy...", command=self.save_snapshot)
        self.copy_btn.pack(side="right", padx=(0, 4))
        Tooltip(self.copy_btn, "Rotate, flip or crop the picture and save a copy")
        self.pic_label = ttk.Label(pic, style="Muted.TLabel", width=1)
        self.pic_label.pack(side="left", fill="x", expand=True, padx=(10, 10))

        # Status line; the progress bar and Cancel only show while saving.
        statusbar = ttk.Frame(main, padding=(12, 4))
        status_line = ttk.Separator(main, orient="horizontal")
        self.cancel_btn = ttk.Button(statusbar, text="Cancel", command=self.cancel)
        self.progress = ttk.Progressbar(statusbar, maximum=1.0, length=160,
                                        variable=self.save_progress)
        self.update_btn = ttk.Button(statusbar, command=self.install_update)
        self.status_label = ttk.Label(statusbar, textvariable=self.status, style="Muted.TLabel",
                                      width=1)
        self.status_label.pack(side="left", fill="x", expand=True)

        # The video is packed last so that it's what shrinks when the window does.
        top.pack(side="top", fill="x")
        top_line.pack(side="top", fill="x")
        statusbar.pack(side="bottom", fill="x")
        status_line.pack(side="bottom", fill="x", pady=(10, 0))
        edit.pack(side="bottom", fill="x", padx=12, pady=(10, 0))
        pic.pack(side="bottom", fill="x", padx=12, pady=(10, 0))
        bar.pack(side="bottom", fill="x", padx=12, pady=(4, 0))
        scrub.pack(side="bottom", fill="x", padx=12)
        self.split.pack(side="top", fill="both", expand=True, padx=12, pady=(10, 6))
        # Hidden in fullscreen, which keeps just the video, timeline and play bar.
        self._windowed_only = [top, top_line, edit, pic, status_line, statusbar]
        self._rows = [(w, w.pack_info()) for w in main.pack_slaves()]
        self._repack()  # no file yet: hide the picture tools

        self._bind_editor("<space>", lambda e: self._key_set(e, self.toggle_play))
        # A clicked button keeps the focus, and Space would press it again: in the
        # editor's own window Space plays or pauses instead.
        for cls in ("TButton", "TCheckbutton", "TRadiobutton"):
            self.root.bind_class(cls, "<space>", self._space_on_button)
        self._bind_editor("<Left>", lambda e: self._key_file(e, -1))
        self._bind_editor("<Right>", lambda e: self._key_file(e, 1))
        self._bind_editor("<Shift-Left>", lambda e: self._key_step(e, "-f"))
        self._bind_editor("<Shift-Right>", lambda e: self._key_step(e, "+f"))
        self._bind_editor("<bracketleft>", lambda e: self._key_set(e, self.set_start))
        self._bind_editor("<bracketright>", lambda e: self._key_set(e, self.set_end))
        self._bind_editor("<Home>", lambda e: self._key_set(e, self.goto_start))
        self._bind_editor("<End>", lambda e: self._key_set(e, self.goto_end))
        # (With Caps Lock on, a plain M arrives as "M": only Shift opens the list.)
        self._bind_editor("<m>", lambda e: self._key_marker(e, self.add_marker))
        self._bind_editor("<M>", lambda e: self._key_marker(
            e, self.show_markers if e.state & SHIFT else self.add_marker))
        self._bind_editor("<Prior>", lambda e: self._key_set(e, lambda: self.open_neighbour(-1)))
        self._bind_editor("<Next>", lambda e: self._key_set(e, lambda: self.open_neighbour(1)))
        self._bind_editor("<Delete>", lambda e: self._key_set(e, self.delete_file))
        self.root.bind("<Control-o>", lambda e: self.open_video())
        self.root.bind("<Control-l>", lambda e: self.open_link())
        self.root.bind("<Control-v>", self._paste_link)
        self._bind_editor("<F2>", lambda e: self.start_rename())
        self._bind_editor("<F11>", self.toggle_fullscreen)
        self._bind_editor("<F3>", lambda e: self.toggle_files())
        self.root.bind("<question>", lambda e: None if isinstance(e.widget, _TYPING_WIDGETS)
                       else self.open_shortcuts())
        self.root.bind("<Escape>", self._escape)
        self._bind_editor("<F5>", lambda e: self.toggle_slideshow())
        self._bind_editor("<Key>", self._key_sort)  # the sort keys (more specific keys win)
        self._bind_editor("<Control-z>", lambda e: self._key_set(e, self.undo_sort))
        self._bind_editor("<Control-e>", lambda e: self.reveal_current())
        self._bind_editor("<Control-r>", lambda e: self._key_set(e, lambda: self.rotate_picture(90)))
        self._bind_editor("<Control-R>", lambda e: self._key_set(e, lambda: self.rotate_picture(-90)))
        self._bind_editor("<Control-s>", lambda e: self._key_set(e, self.apply_picture_edits))
        self._bind_editor("<Return>", lambda e: self._key_set(e, self.finish_crop)
                       if self.crop_box else None)
        # The library: the home screen, shown instead of all the above.
        self.library = LibraryView(self.root, self)
        self._update_nav()
        self.root.update_idletasks()
        tab = theme.load_setting("edit_tab", EDIT_TABS[0])
        self._show_tab(tab if tab in EDIT_TABS else EDIT_TABS[0])
        # Let the window be shrunk until the video is small, but no narrower than
        # the play bar (and keep its size from now on, whatever the labels say).
        self.root.update_idletasks()
        others = main.winfo_reqheight() - PREVIEW_H  # everything but the video
        self.root.minsize(bar.winfo_reqwidth() + 24, others + MIN_VIEW_H)
        height = min(others + START_VIEW_H, self.root.winfo_screenheight() - 100)
        self.root.geometry(f"{self.root.winfo_reqwidth()}x{max(height, others + MIN_VIEW_H)}")
        windows.remember(self.root, "main")

    def _fit_details(self):
        """Show as many of the open file's details as there's room for."""
        measure = font.nametofont("TkDefaultFont").measure
        shown = list(self.file_details)
        while shown and measure(DOT.join(shown)) > self.file_info.winfo_width() - 2:
            shown.pop()
        self.file_info.config(text=DOT.join(shown))

    def _show_tab(self, name, remember=False):
        """Show the sections', markers' or captions' controls (remember: next time too)."""
        self.edit_tab.set(name)
        for other, controls in self.tab_controls.items():
            if other != name:
                controls.grid_forget()
        self.tab_controls[name].grid(row=0, column=len(EDIT_TABS), sticky="ew", padx=(12, 0))
        # As tall as a button, also when the tab has none: the video keeps its size.
        self.tab_row.rowconfigure(0, minsize=self.caption_btn.winfo_reqheight())
        if remember:
            theme.save_setting("edit_tab", name)

    def _count_tab(self, name, count):
        self.tab_buttons[name].config(text=f"{name} {count}" if count else name)

    @staticmethod
    def _show_tools(tools, label, show):
        """Show (or hide) a tab's tools, before its label."""
        if show:
            tools.pack(side="left", padx=(0, 10), before=label)
        else:
            tools.pack_forget()

    def _space_on_button(self, event):
        if self.view == "editor" and event.widget.winfo_toplevel() is self.root:
            self.toggle_play()
        else:
            event.widget.tk.call("ttk::button::activate", event.widget)  # Tk's usual press
        return "break"

    def _bind_editor(self, sequence, fn):
        """A key for the editor only: in the library it does nothing here (the library
        handles its own keys)."""
        self.root.bind(sequence, lambda e: fn(e) if self.view == "editor" else None)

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

    def let_go(self, paths):
        """Stop everything reading a file (or a list of them), about to be moved, renamed or
        deleted. Returns a function to call afterwards with {old path (normcased): new path}."""
        keys = {os.path.normcase(os.path.abspath(p)) for p in as_list(paths)}
        self.library.release(keys)
        return self._release(lambda p: os.path.normcase(os.path.abspath(p)) in keys)

    def files_changed(self):
        """Files were moved, renamed, copied or deleted: list the folders again."""
        self.listing = None
        self._update_nav()
        if self.rename_window is not None:
            try:
                self.rename_window.reload()
            except Exception:  # noqa: BLE001 - the rename tool refreshing is a nicety
                pass
        if self.view == "library":
            self.library.reload()

    def marks_changed(self, paths):
        """These files were marked seen or unseen."""
        for path in paths:
            self.browser.redraw(path)
        if self.view == "library":
            self.library.marks_changed(paths)

    def _show_time(self, t):
        self.pos_label.config(text=f"{ff.format_time(t)} / {ff.format_time(self.duration)}")

    # ------------------------------------------------------ drag & drop
    def _enable_drop(self):
        if not hasattr(self.root, "drop_target_register"):
            return

        def register(widget):
            widget.drop_target_register(DND_FILES, DND_TEXT)
            widget.dnd_bind("<<DropEnter>>", self._on_drop_enter)
            widget.dnd_bind("<<DropLeave>>", self._on_drop_leave)
            widget.dnd_bind("<<Drop>>", self._on_drop)
            for child in widget.winfo_children():
                register(child)

        try:
            register(self.root)
        except tk.TclError:
            pass

    def _on_drop_enter(self, event):
        self.canvas.config(highlightthickness=3, highlightbackground="#3a7bd5")
        return event.action

    def _on_drop_leave(self, event):
        self.canvas.config(highlightthickness=0)
        return event.action

    def _on_drop(self, event):
        self.canvas.config(highlightthickness=0)
        text = (event.data or "").strip()
        if downloader.looks_like_link(text):  # a link dragged from a browser
            self.root.after(10, lambda: self.open_link(text.split()[0]))
            return COPY
        dropped = self.root.tk.splitlist(event.data)
        files = [f for f in dropped if os.path.isfile(f)]
        folders = [f for f in dropped if os.path.isdir(f)]
        if not files and folders and not self.busy:  # a folder: show it in the library
            self.root.after(10, lambda: self._show_dropped_folder(folders[0]))
            return COPY
        if not files:
            return event.action
        if self.busy:
            self.status.set("Wait for the GIF to finish before opening another video.")
        else:
            # Open after the drop completes so Explorer isn't left waiting on dialogs.
            self.root.after(10, lambda: self.open_video(files[0]))
        return COPY

    def _show_dropped_folder(self, folder):
        if self.view == "library":
            self.library.set_folder(folder)
        else:
            self.show_library(folder)

    # ------------------------------------------------------------- links
    def open_link(self, url=""):
        """Download a video from a site (with yt-dlp) and open it."""
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        existing = [w for w in self.root.winfo_children() if isinstance(w, LinkDialog)]
        if existing:
            existing[0].lift()
            if url and not existing[0].busy:
                existing[0].url.set(url)
            return
        if self.fullscreen:
            self.toggle_fullscreen()
        LinkDialog(self, url, on_done=self._downloaded)

    def _downloaded(self, path):
        self.listing = None  # a new file in the folder
        self.open_video(path)
        if self.video_path == path:
            self.status.set(f"Downloaded to {path}")

    def _paste_link(self, event):
        """Ctrl+V with a link copied (and not typing in a box): download it."""
        if isinstance(event.widget, (ttk.Entry, tk.Entry, ttk.Combobox, ttk.Spinbox)):
            return
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        if downloader.looks_like_link(text):
            self.open_link(text)

    # ----------------------------------------------------------- loading
    def open_video(self, path=None, show=True):
        """Open path (or ask for a file) in the editor; show=False stays in the library
        if that's showing. From the library, the file that's still open is shown again
        as it was left, with its clip and sections."""
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it), then open "
                            + (f"{os.path.basename(path)} again." if path else "the file."))
            return
        self.stop_playback()
        path = path or filedialog.askopenfilename(title="Open a video or picture",
                                                  filetypes=OPEN_TYPES)
        if not path:
            return
        if show and self.view == "library" and self.is_open(path):
            self.show_editor()
            self._update_nav()
            self.status.set("")
            return
        if not self._leave_picture(path):
            return
        if self.sections and not messagebox.askyesno(
                "Open another video",
                f"Opening another video clears your {len(self.sections)} "
                f"section{'s' if len(self.sections) > 1 else ''}. Open it anyway?"):
            return
        ready = self._prefetched(path)
        try:
            info = ready[0] if ready else ff.probe(self.ffmpeg, path)
        except Exception as e:
            messagebox.showerror("Could not open video", str(e))
            return
        if show:
            self.show_editor()
        self.video_path = path
        self.video_stamp = self._file_stamp(path)
        self.pic_edit = dict(pe.NO_EDIT)
        if self.crop_box:
            self._end_crop()
        self.zoom = None
        self._zoom_changed()
        self.is_image = ff.is_image(path)
        if self.is_image:
            info = info._replace(duration=0.0, has_audio=False)
        self.duration = duration = info.duration
        self.video_fps = info.fps or 30.0
        self.video_width, self.video_height = w, h = info.width, info.height
        self.has_audio = info.has_audio
        self.sound_check.config(state="normal" if info.has_audio else "disabled")
        self.transform = dict(NO_TRANSFORM)
        self.clear_sections()
        if self.is_image:
            details = [f"{w}\u00D7{h}", "picture"]
        else:
            details = [ff.format_time(duration), f"{w}\u00D7{h}", f"{self.video_fps:g} fps"]
            if not info.has_audio:
                details.append("no sound")
        self.file_label.config(text=os.path.basename(path), style="Title.TLabel")
        self.file_details = details
        self._fit_details()
        self.timeline.set_duration(duration)
        self._markers_changed()
        self.video_token += 1
        self.shown_t = None
        self.peek_t = None
        if not self.is_image:
            self._build_thumbs()
        self.start_text.set(ff.format_time(0))
        self.end_text.set(ff.format_time(min(duration, 3.0)))
        self.status.set("")
        self._apply_media_mode()
        self._update_nav()
        ready = self._prefetched(path) or ready  # now the zoom is reset and the view settled
        if ready and ready[1]:
            self.position.set(0.0)
            self._show_time(0)
            self._display(tk.PhotoImage(data=ready[1], format="ppm"), 0.0)
        else:
            self._seek(0.0)
        if self.autoplay.get() and not self.is_image:
            self._start_playback(0.0, None, clip=False)
        if self.is_image:
            self._prefetch_neighbours()
        if self.slideshow:
            self._slide_schedule()

    @staticmethod
    def _file_stamp(path):
        try:
            stat = os.stat(path)
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def is_open(self, path):
        """Whether path is the file open in the editor (and hasn't changed since)."""
        return same(path, self.video_path) and self.video_stamp is not None and \
            self._file_stamp(path) == self.video_stamp

    # ------------------------------------------------- folder navigation
    def _folder_videos(self):
        """Videos and pictures in the current one's folder, in Explorer-like (natural)
        order. Remembered until the folder changes (adding, deleting or renaming a file
        changes its modified time): listing thousands of files each time was slow."""
        return self._list_folder(os.path.dirname(os.path.abspath(self.video_path)))

    def _list_folder(self, folder):
        """_folder_videos() for any folder."""
        try:
            stamp = os.stat(folder).st_mtime_ns
        except OSError:
            return []
        cached = self.listing
        # Windows doesn't always update a folder's time straight away when a file
        # goes, so a listing is also never trusted for longer than a few seconds.
        if cached and cached[0] == folder and cached[1] == stamp and \
                time.monotonic() - cached[4] < LISTING_MAX_AGE:
            return cached[2]

        def natural(name):  # "clip 2" before "clip 10"
            return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name.lower())]

        try:
            with os.scandir(folder) as entries:  # file types come with the listing
                # "._" files are macOS metadata stubs (AppleDouble), not real media.
                names = [e.name for e in entries
                         if not e.name.startswith("._")
                         and os.path.splitext(e.name)[1].lower() in MEDIA_EXTENSIONS and e.is_file()]
        except OSError:
            return []
        paths = [os.path.join(folder, n) for n in sorted(names, key=natural)]
        index = {os.path.normcase(p): i for i, p in enumerate(paths)}
        self.listing = (folder, stamp, paths, index, time.monotonic())
        return paths

    def _neighbour(self, step, files=None):
        """The video `step` places away in the folder (-1 back, 1 next), or None."""
        if not self.video_path:
            return None
        files = self._folder_videos() if files is None else files
        index = self.listing[3] if self.listing and self.listing[2] is files else \
            {os.path.normcase(f): i for i, f in enumerate(files)}
        i = index.get(os.path.normcase(os.path.abspath(self.video_path)))
        if i is None:
            return None
        i += step
        return files[i] if 0 <= i < len(files) else None

    # --------------------------------------------------------- slideshow
    def _slideshow_menu(self, parent):
        menu = self.slide_menu = self._menu(parent)
        menu.add_command(label="Start slideshow", accelerator="F5", command=self.toggle_slideshow)
        menu.add_separator()
        for seconds in SLIDE_SECONDS:
            menu.add_radiobutton(label=f"Every {seconds} s" if seconds < 60 else
                                 f"Every {seconds // 60} min", value=seconds,
                                 variable=self.slide_seconds)
        menu.add_separator()
        menu.add_checkbutton(label="Play videos to the end", variable=self.slide_videos)
        menu.add_checkbutton(label="Shuffle", variable=self.slide_shuffle)
        menu.add_checkbutton(label="Start over at the end", variable=self.slide_loop)
        return menu

    def _menu(self, parent, **options):
        """A drop-down menu in the theme's colours."""
        menu = tk.Menu(parent, tearoff=False, **options)

        def color():
            c = theme.colors
            menu.config(bg=c.get("field", "#ffffff"), fg=c["fg"], activebackground=c["select"],
                        activeforeground=c["select_fg"], selectcolor=c["fg"],
                        disabledforeground=c["muted"])

        theme.on_change(color)
        color()
        return menu

    def tools(self):
        """[(name, command, what it does)] of the tools, for the library and the editor."""
        return (
            ("Download link", self.open_link,
             "Download a video from YouTube or another site and open it  (Ctrl+L)"),
            ("Record screen", self.open_recorder,
             "Record the screen (or part of it), with the computer's sound"),
            ("Grid player", self.open_grid, "Play several videos at once"),
            ("Timeline edit", self.open_sequence,
             "Join parts of several videos and pictures into one video"),
            ("Rename files", lambda: self.open_rename_tool(
                self.library.folder if self.view == "library" else None),
             "Rename everything in this folder with a numbered pattern"))

    def _tools_menu(self, parent):
        menu = self._menu(parent)
        for name, command, _ in self.tools():
            menu.add_command(label=name, command=command,
                             accelerator="Ctrl+L" if name == "Download link" else "")
        return menu

    def open_shortcuts(self):
        if self.shortcuts_window is not None and self.shortcuts_window.winfo_exists():
            self.shortcuts_window.lift()
            self.shortcuts_window.focus_set()
        else:
            self.shortcuts_window = ShortcutsWindow(self)

    def _file_menu(self, parent):
        """The More menu: what else can be done with the open file."""
        def opening():
            for i in (0, 1, 3):
                menu.entryconfig(i, state="normal" if self.video_path else "disabled")

        menu = self._menu(parent, postcommand=opening)
        # (Renaming starts once the menu has gone, and given the focus back.)
        menu.add_command(label="Rename", accelerator="F2",
                         command=lambda: self.root.after(50, self.start_rename))
        menu.add_command(label="Copy path",
                         command=lambda: self.actions.copy_path(self.video_path))
        menu.add_separator()
        menu.add_command(label="Delete...", accelerator="Del", command=self.delete_file)
        return menu

    def toggle_slideshow(self):
        if self.slideshow:
            self.stop_slideshow()
            return
        if not self.video_path:
            self.status.set("Open a file first: the slideshow goes through its folder.")
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        self.slideshow = True
        self.slide_btn.config(text="\u25A0 Slideshow")
        self.slide_menu.entryconfig(0, label="Stop slideshow")
        self._slide_status()
        self._slide_schedule()

    def stop_slideshow(self, why="Slideshow stopped."):
        if not self.slideshow:
            return
        self.slideshow = False
        if self.slide_job:
            self.root.after_cancel(self.slide_job)
            self.slide_job = None
        self.slide_btn.config(text="Slideshow")
        self.slide_menu.entryconfig(0, label="Start slideshow")
        self.status.set(why)

    def _slide_status(self):
        seconds = self.slide_seconds.get()
        every = f"{seconds} s" if seconds < 60 else f"{seconds // 60} min"
        videos = ", videos play to the end" if self.slide_videos.get() else ""
        self.status.set(f"Slideshow: a new file every {every}{videos}.  F5 or Esc stops it.")

    def _slide_setting_changed(self):
        theme.save_setting("slide_seconds", self.slide_seconds.get())
        if self.slideshow:
            self._slide_status()
            self._slide_schedule()

    def _slide_schedule(self):
        """Show the current file for its time (a video plays), then the next one."""
        if self.slide_job:
            self.root.after_cancel(self.slide_job)
            self.slide_job = None
        if not self.slideshow or not self.video_path:
            return
        if not self.is_image:
            if not self.playing:
                self._start_playback(self.position.get() if self.position.get() <
                                     self.duration - 0.1 else 0.0, None, clip=False)
            if self.slide_videos.get():
                return  # _on_play_end moves on
        self.slide_job = self.root.after(self.slide_seconds.get() * 1000, self._slide_next)

    def _slide_next(self):
        self.slide_job = None
        if not self.slideshow:
            return
        folder = self._folder_videos() if self.video_path else []
        here = os.path.normcase(os.path.abspath(self.video_path)) if self.video_path else None
        if self.slide_shuffle.get():
            # Pick at random and check just that one (checking all of a folder of
            # thousands of files, on Windows, held the window up).
            path = None
            for _ in range(20):
                pick = random.choice(folder) if folder else None
                if pick and os.path.normcase(pick) != here and os.path.exists(pick):
                    path = pick
                    break
        else:
            path = self._neighbour(1, folder)
            if path and not os.path.exists(path):
                self.listing = None
                path = self._neighbour(1)
            if path is None and self.slide_loop.get() and folder:
                path = folder[0]
        if path is None or os.path.normcase(os.path.abspath(path)) == here:
            self.stop_slideshow("Slideshow finished: that was the last file.")
            return
        self.open_video(path)
        if self.video_path != path:  # it couldn't be opened: try the one after
            self.slide_job = self.root.after(500, self._slide_next)

    def _escape(self, _event=None):
        if self.view != "editor":
            return
        if self.crop_box:
            self.cancel_crop()
            return
        if not self.slideshow and not self.fullscreen and \
                not isinstance(_event and _event.widget, _TYPING_WIDGETS):
            self.show_library()  # nothing else to step out of: back to the library
            return
        if self.slideshow:
            self.stop_slideshow()
        if self.fullscreen:
            self.toggle_fullscreen()

    # ---------------------------------------------- pictures ready ahead
    @staticmethod
    def _prefetch_key(path):
        """The file and its modified time, so an edited picture isn't shown stale."""
        try:
            return os.path.normcase(os.path.abspath(path)), os.stat(path).st_mtime_ns
        except OSError:
            return None

    def _prefetched(self, path):
        """(info, ppm at the view's size) of a picture loaded ahead, or None.
        ppm is None if the view has changed size since."""
        key = self._prefetch_key(path)
        found = self.prefetched.get(key) if key else None
        if not found:
            return None
        info, size, ppm = found
        want = ff.fit_size(info.width, info.height, self.view_w, self.view_h, upscale=True)
        return info, (ppm if size == want and not self.zoom else None)

    def _prefetch_neighbours(self):
        """Load the next two pictures and the previous one in the background, at the
        view's size, so the arrows show them at once."""
        folder = self._folder_videos()
        view = (self.view_w, self.view_h)
        for step in (1, -1, 2):
            path = self._neighbour(step, folder)
            if not path or not ff.is_image(path):
                continue
            key = self._prefetch_key(path)
            if not key or key in self.prefetched:
                continue
            self.prefetched[key] = None  # being loaded
            threading.Thread(target=self._load_ahead, args=(path, key, view),
                             daemon=True).start()

    def _load_ahead(self, path, key, view):
        try:
            info = ff.probe(self.ffmpeg, path)
        except Exception:
            ui_thread.call(lambda: self.prefetched.pop(key, None))
            return
        size = ff.fit_size(info.width, info.height, *view, upscale=True)
        ppm = ff.grab_frame(self.ffmpeg, path, 0, *size, pre_vf=f"scale={size[0]}:{size[1]}")

        def store():
            if ppm:
                self.prefetched[key] = (info, size, ppm)
                self.prefetched.move_to_end(key)
                while len(self.prefetched) > PREFETCH_KEEP:
                    self.prefetched.popitem(last=False)
            else:
                self.prefetched.pop(key, None)

        ui_thread.call(store)

    def _neighbour_tip(self, step):
        path = self._neighbour(step)
        if path:
            word, arrow, page = ("Next", "\u2192", "Down") if step > 0 else ("Previous", "\u2190", "Up")
            return f"{word}: {os.path.basename(path)}  ({arrow} or Page {page})"
        return "No more videos in this folder" if self.video_path else "Open a video first"

    def open_neighbour(self, step):
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        path = self._neighbour(step)
        if path and not os.path.exists(path):  # gone since the folder was listed
            self.listing = None
            path = self._neighbour(step)
        if path:
            self.open_video(path)
        elif self.video_path:
            self.status.set(f"This is the {'last' if step > 0 else 'first'} video in the folder.")

    def _update_nav(self):
        # List the folder once (it can hold thousands of files) for both jobs.
        folder = self._folder_videos() if self.video_path else []
        for button, step in ((self.back_btn, -1), (self.next_btn, 1)):
            button.config(state="normal" if self._neighbour(step, folder) else "disabled")
        if self.files_shown:
            if self.video_path:
                paths = folder
            else:  # closed (or deleted): keep showing the folder, minus what's gone
                paths = self._list_folder(os.path.dirname(self.browser.paths[0])) \
                    if self.browser.paths else []
            self.browser.show(paths, self.video_path)

    # ------------------------------------------------------- files panel
    def toggle_files(self, show=None):
        """Show or hide the thumbnails of the folder's videos beside the player."""
        show = not self.files_shown if show is None else show
        if show == self.files_shown:
            return
        if show:
            width = int(theme.load_setting("files_width", 370))
            self.split.add(self.browser, weight=0)
            self.files_shown = True
            self.root.update_idletasks()
            total = self.split.winfo_width()
            self.split.sashpos(0, max(200, total - width))
            self._update_nav()
        else:
            self._remember_files_width()
            self.split.forget(self.browser)
            self.files_shown = False
        self.files_btn.config(text="Files \u2713" if show else "Files")
        if not self.fullscreen:  # fullscreen hides it for the moment, not for good
            theme.save_setting("files_shown", show)

    def _remember_files_width(self):
        if self.files_shown and self.browser.winfo_width() > 50:
            theme.save_setting("files_width", self.browser.winfo_width())

    def _browser_open(self, path):
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        self.open_video(path)

    def _quick_look(self, path, x, y, paths=None):
        """Right-click in Files: a pop-up menu with a big preview of the file (paths: all the
        files the menu is for, if there are more)."""
        if self.quick_look is None or not self.quick_look.winfo_exists():
            self.quick_look = QuickLook(self)
        self.quick_look.show(path, x, y, paths)

    # -------------------------------------------------------- fullscreen
    def toggle_fullscreen(self, _event=None):
        """Just the video, timeline and play bar, filling the screen (and back)."""
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self._files_before_fullscreen = self.files_shown
            self.toggle_files(False)
            for widget in self._windowed_only:
                widget.pack_forget()
            self.root.attributes("-fullscreen", True)
        else:
            self.root.attributes("-fullscreen", False)
            self._repack()
            if getattr(self, "_files_before_fullscreen", False):
                self.root.after(50, lambda: self.toggle_files(True))

    def _repack(self):
        """Pack the window's rows in their order, leaving out the ones that don't
        apply now (fullscreen keeps only the video's; a picture has no timeline)."""
        for widget, _ in self._rows:
            widget.pack_forget()
        for widget, packing in self._rows:
            if self.fullscreen and widget in self._windowed_only:
                continue
            if self.is_image and widget in (self.scrub_bar, self.play_bar, self.edit_frame):
                continue
            if not self.is_image and widget is self.pic_bar:
                continue
            widget.pack(packing)

    def _apply_media_mode(self):
        """Show the video controls for a video, and step them aside for a picture."""
        shown = self.scrub_bar.winfo_manager() == "pack"
        if shown == self.is_image:
            self._repack()
        if not self.is_image:
            self.sound_check.state(["!disabled"] if self.has_audio or not self.video_path
                                   else ["disabled"])
        self._update_picture_bar()

    def _on_view_resize(self, event):
        """The video area changed size: centre the picture now, re-render it shortly."""
        if (event.width, event.height) == (self.view_w, self.view_h):
            return
        self.view_w, self.view_h = event.width, event.height
        self.caption_shown = None  # placed for the new size
        self._show_caption(self.position.get())
        self.canvas.coords(self.canvas_img, event.width // 2, event.height // 2)
        self.canvas.coords(self.canvas_text, event.width // 2, event.height // 2)
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(VIEW_RESIZE_MS, self._view_resized)

    def _view_resized(self):
        self.resize_job = None
        if not self.video_path:
            return
        if self.playing:  # carry on playing at the new size
            self._restart_playback()
        else:
            self.shown_t = None
            self._settle()

    def gain_settings(self):
        """(volume 0..1, boost 1..4) for every player in the app."""
        level = self.loudness.get()
        past = max(0.0, level - 100) / (LOUDEST - 100)
        return min(level, 100) / 100, 1 + past * (MAX_BOOST / 100 - 1)

    def _volume_changed(self):
        """Apply the volume slider straight away to everything playing."""
        if 96 <= self.loudness.get() <= 104:  # it catches at 100%, where the boost starts
            self.loudness.set(100)
        volume, boost = self.gain_settings()
        self.volume_label.config(text=f"{(boost if boost > 1 else volume) * 100:.0f}%")
        players = [self.player]
        if self.grid_window is not None:
            players += [tile.player for tile in self.grid_window.tiles]
        if self.sequence_window is not None:
            players.append(self.sequence_window.player)
        players += [w.player for w in self.root.winfo_children() if isinstance(w, ExportDialog)]
        for player in players:
            player.volume, player.boost = volume, boost

    def _play_speed(self):
        try:
            return float(self.play_speed.get().rstrip("\u00D7"))
        except ValueError:
            return 1.0

    def _restart_playback(self):
        """Pick up a new size or speed while playing, carrying on from the same place."""
        if self.playing:
            pos, end, clip = self.position.get(), self.player.end, self.play_clip
            self.player.stop()
            self._start_playback(pos, end, clip)

    # -------------------------------------------------------------- zoom
    # The zoom is (x, y, magnification): the top-left of the part shown, in the
    # picture's own pixels, and how much bigger than "fit to the view" it is. Once
    # zoomed in, the part shown has the view's shape, so it fills the whole area.
    # Each wheel step or drag first crops and enlarges the picture already on screen
    # (instant, if a bit soft), then ffmpeg renders the part sharply once it settles.
    def _region(self, zoom="current"):
        """((x, y, w, h) of the picture shown, in its pixels, (width, height) on screen)."""
        zoom = self.zoom if zoom == "current" else zoom
        shown_w, shown_h = self._shown_size()
        src_w, src_h = max(2, shown_w or 2), max(2, shown_h or 2)
        fit = min(self.view_w / src_w, self.view_h / src_h)
        scale = fit * (zoom[2] if zoom else 1.0)
        w, h = min(src_w, self.view_w / scale), min(src_h, self.view_h / scale)
        x = min(max(0.0, zoom[0] if zoom else 0.0), src_w - w)
        y = min(max(0.0, zoom[1] if zoom else 0.0), src_h - h)
        size = (max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2))
        return (x, y, w, h), size

    def _zoom_vf(self):
        """The crop filter for the zoomed-in part (empty when not zoomed)."""
        if not self.zoom:
            return ""
        x, y, w, h = self._region()[0]
        return f"crop={max(2, round(w))}:{max(2, round(h))}:{round(x)}:{round(y)}"

    def _wheel_zoom(self, event):
        """Zoom in or out around the mouse pointer (it stays on the same spot)."""
        if not self.video_path or self.crop_box:
            return
        zoom_in = getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0
        mag = self.zoom[2] if self.zoom else 1.0
        new = min(MAX_ZOOM, mag * ZOOM_STEP if zoom_in else mag / ZOOM_STEP)
        if new <= 1.001:
            self.reset_zoom()
            return
        # The picture pixel under the pointer now...
        (x, y, w, h), (ow, oh) = self._region()
        scale = ow / w
        px = x + min(max(0.0, event.x - (self.view_w - ow) / 2), ow) / scale
        py = y + min(max(0.0, event.y - (self.view_h - oh) / 2), oh) / scale
        # ...stays under it at the new size.
        (_, _, w2, h2), (ow2, oh2) = self._region((0, 0, new))
        scale2 = ow2 / w2
        zoom = (px - (event.x - (self.view_w - ow2) / 2) / scale2,
                py - (event.y - (self.view_h - oh2) / 2) / scale2, new)
        (x2, y2, _, _), _ = self._region(zoom)
        self.zoom = (x2, y2, new)
        self._zoom_changed()

    def reset_zoom(self):
        if self.zoom:
            self.zoom = None
            self._zoom_changed()

    def _pan_start(self, event):
        if self.crop_box:
            self.crop_box.press(event)
            return
        self.pan = (event.x, event.y, self.zoom) if self.zoom else None

    def _pan_end(self, event):
        self.pan = None
        if self.crop_box:
            self.crop_box.release(event)

    def _canvas_hover(self, event):
        if self.crop_box:
            cursor = self.crop_box.cursor(event)
            if cursor is not None:
                self.canvas.config(cursor=cursor)

    def _pan(self, event):
        """Drag the zoomed-in picture around."""
        if self.crop_box:
            self.crop_box.motion(event)
            return
        if not self.pan or not self.zoom:
            return
        x0, y0, (zx, zy, mag) = self.pan
        (_, _, w, _), (ow, _) = self._region()
        scale = ow / w
        (x, y, _, _), _ = self._region((zx - (event.x - x0) / scale, zy - (event.y - y0) / scale, mag))
        self.zoom = (x, y, mag)
        self._zoom_changed()

    def _zoom_changed(self):
        z = self.zoom
        self.canvas.itemconfig(self.zoom_text, text=(
            f"{z[2]:.1f}\u00D7   scroll to zoom \u00B7 drag to move \u00B7 middle-click to reset"
            if z else ""))
        self.canvas.config(cursor="fleur" if z else "")
        if not self.playing and self.raw_image is not None:  # the instant version
            shown = self._fitted(self.raw_image, self.raw_region)
            if shown is not None:
                self._display(shown, self.shown_t, keep_raw=True)
        if self.zoom_job:
            self.root.after_cancel(self.zoom_job)
        self.zoom_job = self.root.after(ZOOM_SETTLE_MS, self._apply_zoom)

    def _apply_zoom(self):
        """The zoom has settled: render it sharply."""
        self.zoom_job = None
        if not self.video_path:
            return
        if self.playing:
            self._restart_playback()
        else:
            t = self.shown_t if self.shown_t is not None else self.position.get()
            self._request_frame(t, exact=True)

    def _fitted(self, image, region):
        """image (showing region of the picture) cropped and scaled to show the zoom's
        region, quickly (Tk picks pixels). None if it can't be done from this image."""
        target, (ow, oh) = self._region()
        if region is None:
            return None
        if all(abs(a - b) < 0.5 for a, b in zip(region, target)) and \
                (image.width(), image.height()) == (ow, oh):
            return image
        sx, sy, sw, sh = region
        tx, ty, tw, th = target
        kx, ky = image.width() / sw, image.height() / sh  # image pixels per picture pixel
        x1, y1 = max(0, int((tx - sx) * kx)), max(0, int((ty - sy) * ky))
        x2 = min(image.width(), int(round((tx + tw - sx) * kx)))
        y2 = min(image.height(), int(round((ty + th - sy) * ky)))
        if x2 - x1 < 2 or y2 - y1 < 2:
            return None
        zoom, sub = _ratio(ow / (tw * kx))
        out = tk.PhotoImage(master=self.root)
        try:
            self.root.tk.call(out, "copy", image, "-from", x1, y1, x2, y2,
                              "-zoom", zoom, zoom, "-subsample", sub, sub)
        except tk.TclError:
            return None
        return out

    def _frame_size(self):
        """Size to decode frames at: as big as fits in the video area (the zoomed-in
        part, when zoomed)."""
        if not self.zoom:
            return ff.fit_size(*self._shown_size(), self.view_w, self.view_h, upscale=True)
        return self._region()[1]

    def clear_video(self):
        """Close the current video and put the window back as it was at startup."""
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before clearing.")
            return
        self.stop_playback()
        self.video_token += 1  # stops the thumbnail pass and drops pending frames
        if self.settle_job:
            self.root.after_cancel(self.settle_job)
            self.settle_job = None
        self.video_path = None
        self.pic_edit = dict(pe.NO_EDIT)
        if self.crop_box:
            self._end_crop()
        self.zoom = None
        self._zoom_changed()
        self.duration = 0.0
        self.video_fps = 0.0
        self.video_width = self.video_height = 0
        self.has_audio = False
        self.is_image = False
        self._apply_media_mode()
        self.transform = dict(NO_TRANSFORM)
        self.clear_sections()
        self.thumbs = []
        self.thumbs_done = False
        self.frame_want = None
        self.shown_t = None
        self.peek_t = None
        self.preview_image = None
        self.canvas.itemconfig(self.canvas_img, image="")
        self.canvas.itemconfig(self.canvas_text, text="Open a video, or drag and drop one here.")
        self.file_label.config(text="No file open", style="Muted.TLabel")
        self.file_details = []
        self._fit_details()
        self.sound_check.config(state="normal")
        self.position.set(0.0)
        self._show_time(0)
        self.start_text.set(ff.format_time(0))
        self.end_text.set(ff.format_time(0))
        self.timeline.set_duration(0)
        self._markers_changed()
        self._update_nav()
        self.status.set("")

    def delete_file(self):
        """Delete the open video (to the Recycle Bin on Windows) after asking."""
        if not self.video_path:
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before deleting.")
            return
        path = self.video_path
        message = f"Delete \u201c{os.path.basename(path)}\u201d?\n\n{files.where_it_goes()}"
        if self.sections:
            message += f"\n\nYour {len(self.sections)} section(s) will be lost too."
        if not messagebox.askyesno("Delete file", message, icon="warning"):
            return
        after = self._neighbour(1) or self._neighbour(-1)
        self.sections = []  # already confirmed, so don't ask again when opening the next one
        self.clear_video()  # stops playback and everything else reading the file
        self._delete_when_free(path, after, tries=15)

    def reveal_current(self):
        """Open the open file's folder in Explorer with the file selected."""
        if not self.video_path:
            self.status.set("Open a video or picture first.")
            return
        if not os.path.exists(self.video_path):
            self.status.set(f"{os.path.basename(self.video_path)} isn't there any more.")
            return
        show_in_folder(self.video_path)

    # -------------------------------------------------------- sort keys
    def open_sort_keys(self):
        self.open_settings("Sort keys")

    def open_settings(self, page=None):
        """Open the Settings window (on page, if given), or bring it forward."""
        window = self.settings_window
        if window is not None and window.winfo_exists():
            if page:
                window.show(page)
            window.lift()
            window.focus_force()
            return
        self.settings_window = SettingsWindow(self, page or "General")

    def _sort_keys_changed(self, keys):
        self.sort_keys = keys
        self.library._fill_sidebar()
        self.library._fill_actions()

    def _key_sort(self, event):
        if isinstance(event.widget, _TYPING_WIDGETS):
            return None
        key = sort_keys.key_name(event)
        if key in self.sort_keys:
            self.sort_to(self.sort_keys[key], key)
            return "break"
        return None

    def sort_to(self, folder, key=""):
        """Move the open file into folder and open the next one in its own folder."""
        if not self.video_path:
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before sorting.")
            return
        if not os.path.isdir(folder):
            self.status.set(f"The folder for {sort_keys.label(key)} isn't there any more: "
                            f"{folder}. Change it in Sort keys.")
            return
        path = self.video_path
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) == \
                os.path.normcase(os.path.abspath(folder)):
            self.status.set(f"It's already in {folder}.")
            return
        if self.sections and not messagebox.askyesno(
                "Sort file", f"Moving it clears your {len(self.sections)} section(s). Move it anyway?"):
            return
        dst = files.free_name(folder, os.path.basename(path))
        after = self._neighbour(1) or self._neighbour(-1)
        self.sections = []  # already asked
        self._release(lambda p: os.path.normcase(os.path.abspath(p)) ==
                      os.path.normcase(os.path.abspath(path)))  # closes it here and in the grid
        self._move(path, dst, after, f"Moved {os.path.basename(path)} to "
                                     f"{os.path.basename(os.path.normpath(folder)) or folder}"
                                     "  (Ctrl+Z puts it back).", undo=(path, dst))

    def undo_sort(self):
        """Put the last sorted file back where it was, and open it (several files, moved
        together in the library, are just put back)."""
        if not self.last_sort:
            return
        if len(self.last_sort) > 1:
            self.actions.undo_move()
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        src, dst = self.last_sort[0]  # it went from src to dst
        if not os.path.exists(dst):
            self.last_sort = None
            self.status.set(f"{os.path.basename(dst)} isn't in {os.path.dirname(dst)} any more.")
            return
        back = src if not os.path.lexists(src) else files.free_name(
            os.path.dirname(src), os.path.basename(src))
        self.last_sort = None
        self._release(lambda p: os.path.normcase(os.path.abspath(p)) ==
                      os.path.normcase(os.path.abspath(dst)))
        self._move(dst, back, back, f"Put {os.path.basename(back)} back.", undo=None)

    def _move(self, src, dst, after, done_text, undo):
        """Move src to dst in the background (big files may be copied to another drive),
        opening after straight away if it's another file, or once moved if it's dst."""
        if after and after != dst and os.path.exists(after):
            self.open_video(after)
        else:
            self._update_nav()
        self.status.set(f"Moving {os.path.basename(src)}...")

        def work():
            try:
                files.move_file(src, dst)
                error = None
            except OSError as e:
                error = e
            ui_thread.call(lambda: self._moved(src, dst, after, done_text, undo, error))

        threading.Thread(target=work, daemon=True).start()

    def _moved(self, src, dst, after, done_text, undo, error):
        self.listing = None  # list the folder again (for the arrows and Files)
        if error:
            messagebox.showerror("Couldn't move", f"{os.path.basename(src)} wasn't moved:\n{error}")
            if not self.video_path and os.path.exists(src):
                self.open_video(src)
            else:
                self._update_nav()
            return
        if undo:
            self.last_sort = [undo]
        if after == dst and not self.busy:
            self.open_video(dst)
        else:
            self._update_nav()
        if not self.status.get() or self.status.get().startswith("Moving "):
            self.status.set(done_text)

    def _delete_when_free(self, path, after, tries):
        # ffmpeg processes reading the file take a moment to exit, and Windows won't
        # delete a file that's still open, so retry for a couple of seconds.
        try:
            files.send_to_trash(path)
        except OSError as e:
            if tries > 0 and os.path.exists(path):
                self.root.after(150, lambda: self._delete_when_free(path, after, tries - 1))
                return
            messagebox.showerror("Couldn't delete", f"{os.path.basename(path)} wasn't deleted:\n{e}")
            return
        self.listing = None  # it's gone: list the folder again (for the arrows and Files)
        if after and os.path.exists(after):
            self.open_video(after)
        else:
            self._update_nav()
        recycled = " (it's in the Recycle Bin)" if sys.platform == "win32" else ""
        self.status.set(f"Deleted {os.path.basename(path)}{recycled}.")

    # ----------------------------------------------------------- preview
    # While dragging, the preview shows cached keyframe thumbnails instantly (or a
    # quick keyframe grab where the cache hasn't reached yet), then the exact frame
    # once the slider rests. Only one ffmpeg frame grab runs at a time; the newest
    # request wins, and whichever image is closest to the slider is shown.
    def _build_thumbs(self):
        token = self.video_token
        thumbs = self.thumbs = []
        self.thumbs_done = False
        pw, ph = ff.fit_size(self.video_width, self.video_height, PREVIEW_W, PREVIEW_H)
        w, h = self.thumb_size = (max(2, pw // 2), max(2, ph // 2))
        gap = self.duration / MAX_THUMBNAILS
        path = self.video_path

        def work():
            for item in ff.iter_keyframes(self.ffmpeg, path, w, h, gap,
                                          lambda: token != self.video_token):
                thumbs.append(item)
            if token == self.video_token:
                self.thumbs_done = True

        threading.Thread(target=work, daemon=True).start()

    def _on_drag(self, t):
        if not self.video_path:
            return
        if self.playing:  # carry on playing from wherever the mouse is let go
            self.resume_play = (self.player.end, self.play_clip)
        self.stop_playback()
        self.position.set(t)
        self._show_time(t)
        if not self._show_thumb(t):
            self._request_frame(t, exact=False)
        if self.settle_job:
            self.root.after_cancel(self.settle_job)
        self.settle_job = self.root.after(SCRUB_SETTLE_MS, self._settle)

    def _settle(self, _event=None):
        if self.settle_job:
            self.root.after_cancel(self.settle_job)
            self.settle_job = None
        if self.video_path and not self.playing:
            self._request_frame(self.position.get(), exact=True)

    def _seek_end(self):
        """The timeline was let go: carry on playing if it was playing."""
        resume, self.resume_play = self.resume_play, None
        if resume and self.video_path and self.position.get() < self.duration - 0.05:
            self._start_playback(self.position.get(), *resume)
        else:
            self._settle()

    def _seek(self, t, keep_playing=False):
        resume = (self.player.end, self.play_clip) if keep_playing and self.playing else None
        self.stop_playback()
        t = min(self.duration, max(0.0, t))
        self.position.set(t)
        self._show_time(t)
        if resume and t < self.duration - 0.05:
            self._start_playback(t, *resume)
        else:
            self._settle()

    def _show_thumb(self, t):
        """Show the cached keyframe for time t. Returns False if it isn't cached yet."""
        if self.zoom:
            return False  # the cached keyframes are the whole picture
        thumbs = self.thumbs
        i = bisect.bisect_right(thumbs, t, key=itemgetter(0)) - 1
        if i < 0 or (not self.thumbs_done and thumbs[-1][0] < t):
            return False
        thumb_t, data = thumbs[i]
        if self.shown_t is None or abs(thumb_t - t) < abs(self.shown_t - t):
            w, h = self.thumb_size
            img = tk.PhotoImage(data=b"P6 %d %d 255\n" % (w, h) + data, format="ppm")
            fw, fh = self._frame_size()
            self._display(img.zoom(max(1, min(fw // w, fh // h))), thumb_t)
        return True

    def _display(self, img, t, region="full", keep_raw=False):
        """Show img (a still frame). region is the part of the picture it shows (for
        zooming it instantly); "full" means all of it."""
        if not keep_raw:
            self.raw_image = img
            self.raw_region = self._region(None)[0] if region == "full" else region
            if self.zoom and self.raw_region != self._region()[0]:
                fitted = self._fitted(img, self.raw_region)
                img = fitted if fitted is not None else img
        self.preview_image = img
        self.shown_t = t
        self.canvas.itemconfig(self.canvas_img, image=img)
        self.canvas.itemconfig(self.canvas_text, text="")
        if self.crop_box:
            self.crop_box.set_box(self._picture_box())

    def _request_frame(self, t, exact):
        self.frame_want = (self.video_token, self.video_path, t, exact)
        if not self.frame_busy:
            self._launch_frame()

    def peek(self, t):
        """Show the frame at t in the preview without moving there (end_peek puts it back)."""
        if not self.video_path or self.is_image or self.playing:
            return
        self.peek_t = t
        self.shown_t = None
        self._request_frame(t, exact=True)
        self._show_caption(t)

    def end_peek(self, restore=True):
        if self.peek_t is None:
            return
        self.peek_t = None
        if restore and self.video_path and not self.playing:
            self.shown_t = None
            self._request_frame(self.position.get(), exact=True)
            self._show_caption(self.position.get())

    def _launch_frame(self):
        token, path, t, exact = self.frame_want
        self.frame_want = None
        fw, fh = self._frame_size()
        zoom_vf = ff.chain(self._edit_vf(), self._zoom_vf())
        region = self._region()[0]
        self.frame_busy = True

        def work():
            data = ff.grab_frame(self.ffmpeg, path, t, fw, fh, fast=not exact,
                                 pre_vf=ff.chain(zoom_vf, f"scale={fw}:{fh}"))
            self.frame_queue.put((token, t, data, region))

        threading.Thread(target=work, daemon=True).start()

    def _poll_frame_queue(self):
        try:
            while True:
                token, t, data, region = self.frame_queue.get_nowait()
                self.frame_busy = False
                if not data or token != self.video_token or self.playing:
                    continue
                pos = self.peek_t if self.peek_t is not None else self.position.get()
                if self.shown_t is None or abs(t - pos) <= abs(self.shown_t - pos):
                    try:
                        self._display(tk.PhotoImage(data=data, format="ppm"), t, region)
                    except tk.TclError:
                        pass
        except queue.Empty:
            pass
        if self.frame_want and not self.frame_busy:
            self._launch_frame()
        self.root.after(15, self._poll_frame_queue)

    # ---------------------------------------------------------- playback
    def toggle_play(self):
        if self.is_image:
            return
        if self.playing and not self.play_clip:
            self.stop_playback()
            return
        if not self.video_path:
            return
        start = self.position.get()
        if start >= self.duration - 0.05:
            start = 0.0
        self._start_playback(start, None, clip=False)

    def toggle_play_clip(self):
        if self.is_image:
            return
        if self.playing and self.play_clip:
            self.stop_playback()
            return
        if not self.video_path:
            return
        rng = self._valid_range()
        if rng:
            self._start_playback(*rng, clip=True)

    def _start_playback(self, start, end, clip):
        self.peek_t = None
        self.play_clip = clip
        size = self._frame_size()
        fps = min(self.video_fps, MAX_PLAYBACK_FPS)
        self.player.muted = not self.sound.get()
        self.player.volume, self.player.boost = self.gain_settings()
        self.play_region = self._region()[0]
        self.player.start(self.video_path, start, size, fps, end=end, pre_vf=self._zoom_vf(),
                          speed=self._play_speed(), sound=self.has_audio)
        if self.has_audio and self.player.no_sound_device:
            self.status.set("No sound device found, so playing without sound.")
        if self.play_image is None:
            self.play_image = tk.PhotoImage()
        self.canvas.itemconfig(self.canvas_img, image=self.play_image)
        self.canvas.itemconfig(self.canvas_text, text="")
        if clip:
            self.play_btn.config(text="\u25B6 Play")
            self.clip_btn.config(text="\u25A0 Stop clip")
        else:
            self.play_btn.config(text="\u275A\u275A Pause")
            self.clip_btn.config(text="\u21BB Play clip")

    def stop_playback(self):
        if self.playing:
            self.player.stop()
            self._playback_stopped()

    def _playback_stopped(self):
        self.play_btn.config(text="\u25B6 Play")
        self.clip_btn.config(text="\u21BB Play clip")
        self.shown_t = None  # the preview is showing a playback frame

    def _sound_toggled(self):
        self.player.muted = not self.sound.get()

    def _on_play_frame(self, t, data):
        try:
            self.play_image.configure(data=data, format="ppm")
        except tk.TclError:
            pass
        else:
            # Zoomed since this stream started: show it zoomed until the sharp one comes.
            shown = self.play_image
            if self.play_region != self._region()[0]:
                shown = self._fitted(self.play_image, self.play_region) or self.play_image
            self.play_shown = shown
            self.canvas.itemconfig(self.canvas_img, image=shown)
        self.position.set(min(t, self.duration))
        self._show_time(t)

    def _on_play_end(self):
        self._playback_stopped()
        if self.slideshow and self.slide_videos.get() and not self.play_clip:
            self._slide_next()  # this video has played: on to the next file
        elif self.play_clip:
            self.toggle_play_clip()  # go round the loop again
        elif self.loop_video.get() and self.video_path:
            self._start_playback(0.0, None, clip=False)  # the whole video, from the top
        else:
            self._settle()

    # ---------------------------------------------------------- snapshot
    def save_snapshot(self):
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        self.stop_playback()
        if self.fullscreen:  # so the preview window isn't hidden behind the video
            self.toggle_fullscreen()
        t = self.position.get()
        if self.crop_box:
            self.finish_crop()
        start = dict(self.pic_edit) if self.is_image and pe.is_edited(self.pic_edit) \
            else self.transform
        ExportDialog(self, "snapshot", start,
                     lambda transform, choice, rendered, options: self._save_snapshot(
                         t, transform, options.get("replace")),
                     time=t, replace=self.is_image)

    def _save_snapshot(self, t, transform, replace=False):
        self.transform = transform
        if replace:
            self._replace_picture(transform)
            return
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        dst = filedialog.asksaveasfilename(
            title="Save snapshot as", defaultextension=".png",
            initialfile=f"{base} copy.png" if self.is_image else f"{base}_{t:.2f}s.png",
            initialdir=theme.save_folder("snapshot", os.path.dirname(self.video_path)),
            filetypes=[("PNG image", "*.png"), ("JPEG image", "*.jpg *.jpeg")])
        if not dst:
            return
        theme.remember_save_folder("snapshot", dst)
        self.status.set(f"Saving snapshot at {ff.format_time(t)}...")
        path, vf = self.video_path, ff.transform_filters(**transform)

        def work():
            err = ff.save_frame(self.ffmpeg, path, t, dst, vf)
            ui_thread.call(lambda: self._snapshot_done(err, dst))

        threading.Thread(target=work, daemon=True).start()

    def _snapshot_done(self, err, dst):
        if err:
            self.status.set("Snapshot failed.")
            messagebox.showerror("Snapshot failed", err[-1500:])
        else:
            self.status.set(f"Saved snapshot {dst}")
            if self.show_folder.get():
                show_in_folder(dst)

    # ------------------------------------------------- replace a picture
    def _replace_picture(self, transform, confirm=True, then=None):
        """Save the rotated / cropped picture over the original (which is recycled).
        then() runs once it's saved (instead of showing the new version)."""
        path = self.video_path
        name = os.path.basename(path)
        if raw_photos.is_raw(path):
            messagebox.showinfo("Replace original", f"\u201c{name}\u201d is a camera RAW "
                                "photo, which GifMaker can't write. Use Save copy instead.")
            return
        where = ("The original goes to the Recycle Bin, so you can get it back."
                 if sys.platform == "win32" else "The original is replaced for good.")
        if confirm and not messagebox.askyesno(
                "Replace original", f"Save the edited picture over \u201c{name}\u201d?\n\n{where}"):
            return
        folder = os.path.dirname(os.path.abspath(path))
        stem, ext = os.path.splitext(name)
        temp = os.path.join(folder, f"{stem}.gifmaker-edit{ext}")
        vf = ff.transform_filters(**transform)
        self.status.set(f"Saving {name}...")

        def work():
            err = ff.save_frame(self.ffmpeg, path, 0, temp, vf)
            ui_thread.call(lambda: self._picture_saved(err, path, temp, then))

        threading.Thread(target=work, daemon=True).start()

    def _picture_saved(self, err, path, temp, then=None):
        if err or not os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass
            self.status.set("Couldn't save the picture.")
            messagebox.showerror("Replace original", (err or "Nothing was written.")[-1500:])
            return
        self._swap_when_free(path, temp, tries=15, then=then)

    def _swap_when_free(self, path, temp, tries, then=None):
        # The original may still be open for a moment (a thumbnail being made, say),
        # and Windows won't recycle an open file, so retry for a couple of seconds.
        try:
            if os.path.exists(path):
                files.send_to_trash(path)
            os.replace(temp, path)
        except OSError as e:
            if tries > 0:
                self.root.after(150, lambda: self._swap_when_free(path, temp, tries - 1, then))
                return
            kept = f"\n\nThe edited picture is saved as {os.path.basename(temp)}." \
                if os.path.exists(temp) else ""
            messagebox.showerror("Replace original",
                                 f"Couldn't replace {os.path.basename(path)}: {e}{kept}")
            self.status.set("The picture wasn't replaced.")
            return
        self.transform = dict(NO_TRANSFORM)
        if self.video_path == path:
            self.pic_edit = dict(pe.NO_EDIT)  # it's in the file now
            if then is None:
                self.open_video(path)  # show the new version
        if self.files_shown:
            self.browser.refresh(path)
        if then is not None:
            then()
        recycled = " (the original is in the Recycle Bin)" if sys.platform == "win32" else ""
        self.status.set(f"Replaced {os.path.basename(path)}{recycled}.")

    # ------------------------------------------- turning and cropping
    def _shown_size(self):
        """Pixel size of the picture as shown: after the turn and crop not yet saved."""
        if self.is_image and pe.is_edited(self.pic_edit):
            return pe.edited_size(self.video_width, self.video_height, self.pic_edit,
                                  crop=not self.crop_box)
        return self.video_width, self.video_height

    def _edit_vf(self):
        if not self.is_image or not pe.is_edited(self.pic_edit):
            return ""
        edit = self.pic_edit
        return ff.transform_filters(edit["rotate"], edit["flip"],
                                    None if self.crop_box else edit["crop"])

    def _picture_box(self):
        """(x, y, w, h) of the picture on the canvas (when not zoomed)."""
        fw, fh = self._frame_size()
        return (self.view_w - fw) / 2, (self.view_h - fh) / 2, fw, fh

    def _picture_edit_changed(self):
        """Show the picture with the edit (re-rendered, at the new shape)."""
        self.zoom = None
        self.raw_image = None  # the old shape can't be reused for the instant version
        self._zoom_changed()
        self._update_picture_bar()

    def _update_picture_bar(self):
        edited = self.is_image and pe.is_edited(self.pic_edit)
        raw = bool(self.video_path) and raw_photos.is_raw(self.video_path)
        self.apply_btn.state(["!disabled"] if edited and not raw and not self.busy
                             and not self.crop_box else ["disabled"])
        if self.crop_box:
            text = "Drag a box on the picture; drag its corners to resize it, or inside it " \
                   "to move it."
        elif edited:
            text = pe.describe(self.video_width, self.video_height, self.pic_edit) + \
                ("  (preview only: RAW photos can be saved as a copy)" if raw
                 else "  \u2013 not saved yet")
        else:
            text = ""
        self.pic_label.config(text=text[:1].upper() + text[1:])

    def rotate_picture(self, degrees):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.pic_edit = pe.rotated(self.pic_edit, degrees)
        self._picture_edit_changed()

    def flip_picture(self):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.pic_edit = pe.flipped(self.pic_edit)
        self._picture_edit_changed()

    def reset_picture_edits(self):
        if self.crop_box:
            self.cancel_crop()
        if pe.is_edited(self.pic_edit):
            self.pic_edit = dict(pe.NO_EDIT)
            self._picture_edit_changed()

    def start_crop(self):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.stop_slideshow()
        size = pe.edited_size(self.video_width, self.video_height, self.pic_edit, crop=False)
        self.crop_box = pe.CropBox(self.canvas, self.pic_edit["crop"], size, self.canvas_img)
        self.crop_box.set_aspect(self.crop_aspect.get())
        self.pic_tools.pack_forget()
        self.crop_tools.pack(side="left", before=self.pic_label)
        self.canvas.config(cursor="crosshair")
        self._picture_edit_changed()  # shows the whole picture, with the box over it

    def _end_crop(self):
        box, self.crop_box = self.crop_box, None
        if box:
            box.clear()
        self.crop_tools.pack_forget()
        self.pic_tools.pack(side="left", before=self.pic_label)
        self.canvas.config(cursor="")
        return box

    def finish_crop(self):
        box = self._end_crop()
        if not box:
            return
        crop = tuple(box.crop)
        if all(abs(a - b) < 1e-4 for a, b in zip(crop, pe.FULL)):
            crop = pe.FULL
        self.pic_edit = dict(self.pic_edit, crop=crop)
        self._picture_edit_changed()

    def cancel_crop(self):
        if self._end_crop():
            self._picture_edit_changed()

    def apply_picture_edits(self, confirm=True, then=None):
        """Save the turn / crop over the picture's file."""
        if self.crop_box:
            self.finish_crop()
        if not self.is_image or not pe.is_edited(self.pic_edit) or self.busy:
            return
        self._replace_picture(dict(self.pic_edit), confirm=confirm, then=then)

    def _leave_picture(self, path):
        """About to show another file: offer to save the turn / crop first.
        Returns False to stay on this picture."""
        if self.crop_box:
            self._end_crop()
        if not (self.is_image and pe.is_edited(self.pic_edit) and self.video_path
                and path != self.video_path and os.path.exists(self.video_path)
                and not raw_photos.is_raw(self.video_path)):
            return True
        answer = messagebox.askyesnocancel(
            "Save your changes?",
            f"Save the turned / cropped picture over "
            f"\u201c{os.path.basename(self.video_path)}\u201d before moving on?")
        if answer is None:
            return False
        if answer:
            self.stop_slideshow()
            self.apply_picture_edits(confirm=False, then=lambda: self.open_video(path))
            return False
        self.pic_edit = dict(pe.NO_EDIT)
        return True

    def step(self, delta):
        if self.is_image:
            return
        if not self.video_path:
            return
        if delta == "-f":
            delta = -1.0 / self.video_fps
        elif delta == "+f":
            delta = 1.0 / self.video_fps
        self._seek(self.position.get() + delta, keep_playing=True)

    def goto(self, var):
        try:
            t = ff.parse_time(var.get())
        except ValueError:
            return
        self._seek(t)

    def _key_step(self, event, delta):
        if not isinstance(event.widget, _NO_SHORTCUT_WIDGETS):
            self.step(delta)

    def _key_file(self, event, step):
        if not isinstance(event.widget, _TYPING_WIDGETS):
            self.open_neighbour(step)
            return "break"

    def _key_set(self, event, fn):
        if not isinstance(event.widget, _NO_SHORTCUT_WIDGETS):
            fn()

    # ------------------------------------------------------------- range
    def set_start(self):
        if self.is_image:
            return
        t = self.position.get()
        try:
            _, end = self._range()
        except ValueError:
            end = self.duration
        if end <= t:  # past the clip's end: move that out of the way
            self.end_text.set(ff.format_time(self.duration))
        self.start_text.set(ff.format_time(t))

    def set_end(self):
        if self.is_image:
            return
        t = self.position.get()
        try:
            start, _ = self._range()
        except ValueError:
            start = 0.0
        if start >= t:  # before the clip's start: move that out of the way
            self.start_text.set(ff.format_time(0))
        self.end_text.set(ff.format_time(t))

    def goto_start(self):
        """Move the playhead to the clip's start."""
        try:
            self._goto_time(max(0.0, self._range()[0]))
        except ValueError:
            pass

    def goto_end(self):
        """Move the playhead to the clip's end."""
        try:
            self._goto_time(min(self._range()[1], self.duration))
        except ValueError:
            pass

    def _range(self):
        start = ff.parse_time(self.start_text.get())
        end = ff.parse_time(self.end_text.get())
        return start, end

    def _valid_range(self):
        """Return (start, end), or show what's wrong and return None."""
        try:
            start, end = self._range()
        except ValueError:
            messagebox.showerror("GifMaker", "Start and End must be times like 12.5 or 1:02.25")
            return None
        end = min(end, self.duration)
        if end <= start:
            messagebox.showerror("GifMaker", "End must be after Start.")
            return None
        return start, end

    def _range_changed(self):
        try:
            start, end = self._range()
        except ValueError:
            pass
        else:
            self.timeline.set_range(start, min(end, self.duration))
            if self.playing and self.play_clip and end > start:
                self.player.end = end  # the loop picks up a new end straight away
            if self.section_sel is not None and not self._loading_section and end > start:
                self.sections[self.section_sel] = (start, min(end, self.duration))
                self._sections_changed()
        self._update_length()

    # ----------------------------------------------------------- markers
    def _key_marker(self, event, fn):
        if isinstance(event.widget, _TYPING_WIDGETS):
            return None
        if sort_keys.key_name(event) in self.sort_keys:  # a sort key wins
            return self._key_sort(event)
        fn()
        return "break"

    def add_marker(self):
        if not self.video_path or self.is_image:
            return
        t = self.position.get()
        if ask_and_add(self.root, self.video_path, t, self._markers_changed):
            self._show_tab("Markers")
            self.status.set(f"Marker added at {ff.format_time(t)}")
            if self.markers_window is not None:
                self.markers_window.reload(t)

    def show_markers(self):
        if self.markers_window is not None and self.markers_window.winfo_exists():
            self.markers_window.reload()
            self.markers_window.deiconify()
            self.markers_window.lift()
            return
        self.markers_window = MarkersWindow(
            self.root, path=lambda: None if self.is_image else self.video_path,
            position=self.position.get, seek=self._goto_time, changed=self._markers_changed)
        self.markers_window.bind("<Destroy>", lambda e: e.widget is self.markers_window and
                                 setattr(self, "markers_window", None), add="+")

    def _goto_time(self, t):
        if self.video_path and not self.is_image:
            self._seek(t)

    def _goto_flag(self, i):
        flags = self.timeline.flags
        if i < len(flags):
            self._goto_time(flags[i][0])

    def _markers_changed(self):
        """The open video's markers changed (or another video opened): redraw them."""
        self.frame_picker.hide()  # (its frames may be another video's)
        path = self.video_path if self.video_path and not self.is_image else None
        self._captions_changed()
        flags = markers.get(path)
        self.timeline.set_flags(flags)
        n = len(flags)
        self._count_tab("Markers", n)
        self._show_tools(self.marker_tools, self.markers_label, n)
        self.markers_label.config(text=(
            f"{n} marker{'s' * (n != 1)}. Click a blue flag under the timeline to jump to it, "
            "or hover over it to read its note." if n else
            "None. Mark moments with a note (M); they're kept with the video."))
        window = self.markers_window
        if window is not None and window.winfo_exists() and window.shown_path != path:
            window.reload()

    # ---------------------------------------------------------- captions
    def _caption_path(self):
        return self.video_path if self.video_path and not self.is_image else None

    def _caption_model(self):
        return theme.load_setting("captions_model", captions.DEFAULT_MODEL)

    def _caption_language(self):
        return captions.LANGUAGES.get(theme.load_setting("captions_language", "Detect it"),
                                      "auto")

    def _caption_options(self):
        return {"fast": bool(theme.load_setting("captions_fast", True)),
                "gpu": bool(theme.load_setting("captions_gpu", True))}

    def _caption_tip(self):
        job = self.caption_job
        if job and job.path == self._caption_path():
            return "Stop making captions. What's done is kept: Make captions carries on " \
                   "from there."
        label = self._caption_model()
        tip = ("Turn the speech into captions, on this computer (nothing is uploaded). "
               "Long videos are done a few minutes at a time, so you can stop and carry on "
               "later.")
        if not captions.ready(label):
            mb = captions.model_choice(label)[1]
            tip += f"\n\nThe first time, it downloads the speech model ({mb} MB)."
        if self._caption_options()["gpu"] and captions.has_nvidia() and \
                not captions.find_whisper(gpu=True):
            tip += (f"\n\nThe first time, it downloads the graphics card version "
                    f"({captions.WHISPER_GPU_MB} MB), which is much faster.")
        tip += "\n\nModel and language: Settings › Captions"
        return tip

    def caption_button(self):
        path = self._caption_path()
        if not path:
            return
        job = self.caption_job
        if job and job.path == path:
            job.cancel()
            self.captions_label.config(text="Stopping...")
            return
        if job:
            messagebox.showinfo("Captions", "Captions are being made for "
                                f"{os.path.basename(job.path)}. Wait for it, or open it "
                                "and stop it.")
            return
        if self.has_audio is False:
            self.captions_label.config(text="This video has no sound to make captions from.")
            return
        if self.captions and not messagebox.askyesno(
                "Make captions again", "Make this video's captions again? The ones it has "
                "(with any changes you made) are replaced."):
            return
        try:
            st = os.stat(path)
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        self.caption_job = captions.Job(
            self.ffmpeg, path, self._caption_model(), self._caption_language(),
            lambda text, f: ui_thread.call(lambda: self._caption_progress(path)),
            lambda segs, lang, err: ui_thread.call(
                lambda: self._captions_made(path, segs, lang, err, stamp)),
            **self._caption_options())
        self._captions_changed()

    def _caption_progress(self, path):
        job = self.caption_job
        if job and path == self._caption_path() and not job.cancel_requested:
            self.captions_label.config(text=job.status)
            self._count_tab("Captions", f"{(job.fraction or 0) * 100:.0f}%")

    def _captions_made(self, path, segments, lang, err, stamp=None):
        self.caption_job = None
        if not os.path.exists(path) and stamp:  # renamed or moved outside GifMaker meanwhile
            path = files.find_by_stamp(os.path.dirname(path), stamp) or path
        name = os.path.basename(path)
        if err == "cancelled":
            msg = f"Stopped making captions for {name}. Make captions carries on from there."
        elif err:
            msg = f"Couldn't make captions for {name}."
            messagebox.showerror("Captions", f"{msg}\n\n{err[-1500:]}")
        else:
            captions.put(path, segments, lang, captions.model_choice(self._caption_model())[0])
            msg = (f"Made {len(segments)} captions for {name}." if segments else
                   f"No speech was found in {name}.")
        self.status.set(msg)
        self._captions_changed()
        if err == "cancelled" and path == self._caption_path():
            self.captions_label.config(text=msg)

    def _captions_changed(self):
        """The open video's captions changed (or another video opened)."""
        path = self._caption_path()
        self.captions = captions.get(path)
        self.caption_shown = None
        self._show_caption(self.position.get())
        job = self.caption_job
        self._count_tab("Captions", len(self.captions))
        self._show_tools(self.caption_tools, self.captions_label, self.captions)
        if job and job.path == path:
            self._caption_progress(path)
            self.caption_btn.config(text="■ Stop")
            self.captions_label.config(text=job.status)
        else:
            left = captions.unfinished(path, self._caption_model(),
                                       self._caption_language()) if path else None
            if left is not None and not self.captions:
                self.caption_btn.config(text=f"Continue ({left * 100:.0f}%)")
            else:
                self.caption_btn.config(text="Make again" if self.captions else "Make captions")
            if self.captions:
                n, lang = len(self.captions), (captions.info(path) or {}).get("lang")
                self.captions_label.config(text=f"{n} caption{'s' * (n != 1)}"
                                                + (f" ({lang})" if lang else "")
                                                + ". Kept with the video.")
            elif job:
                self.captions_label.config(text=f"Making captions for "
                                                f"{os.path.basename(job.path)}...")
            else:
                self.captions_label.config(text="None. Make captions turns the speech into "
                                                "text, on this computer.")
        window = self.captions_window
        if window is not None and window.winfo_exists() and window.shown_path != path:
            window.reload()

    def _show_caption(self, t):
        seg = captions.at(self.captions, t) if self.show_captions.get() and \
            self.captions and not self.is_image else None
        window = self.captions_window
        if window is not None and seg is not None:
            try:
                window.show_time(t)
            except tk.TclError:
                pass
        if seg is self.caption_shown:
            return
        self.caption_shown = seg
        text = seg[2] if seg else ""
        w, h = max(100, self.canvas.winfo_width()), max(60, self.canvas.winfo_height())
        size = max(11, min(30, round(h * 0.045)))
        font = ("Segoe UI", size, "bold")
        x, y = w // 2, h - max(8, round(h * 0.05))
        d = max(1, size // 10)
        offsets = [(-d, -d), (0, -d), (d, -d), (-d, 0), (d, 0), (-d, d), (0, d), (d, d), (0, 0)]
        for item, (dx, dy) in zip(self.caption_items, offsets):
            self.canvas.coords(item, x + dx, y + dy)
            self.canvas.itemconfigure(item, text=text, font=font, width=int(w * 0.86))
            self.canvas.tag_raise(item)

    def show_captions_list(self):
        if self.captions_window is not None and self.captions_window.winfo_exists():
            self.captions_window.reload()
            self.captions_window.deiconify()
            self.captions_window.lift()
            return
        self.captions_window = CaptionsWindow(self.root, path=self._caption_path,
                                              seek=self._goto_time,
                                              changed=self._captions_changed)
        self.captions_window.bind("<Destroy>", lambda e: e.widget is self.captions_window and
                                  setattr(self, "captions_window", None), add="+")

    def export_srt(self):
        path = self._caption_path()
        if not path or not self.captions:
            self.status.set("This video has no captions yet: Make captions first.")
            return
        dst = filedialog.asksaveasfilename(
            title="Save captions as", defaultextension=".srt",
            initialfile=os.path.splitext(os.path.basename(path))[0] + ".srt",
            initialdir=os.path.dirname(path), filetypes=[("Subtitles", "*.srt")])
        if not dst:
            return
        try:
            with open(dst, "w", encoding="utf-8") as f:
                f.write(captions.to_srt(self.captions))
        except OSError as e:
            messagebox.showerror("Couldn't save", str(e))
            return
        self.status.set(f"Saved {dst}")

    def _burn(self, pieces, transform, speed=1.0):
        """The filter that draws the captions over pieces, or "" (not wanted / none)."""
        if not self.burn_captions.get() or not self.captions:
            return ""
        size = pe.edited_size(self.video_width, self.video_height, transform)
        return captions.write_burn_files(self.captions, pieces, size, speed)

    def _keep_with_save(self, dst, pieces):
        """Once dst (made of pieces of the open video, joined) is saved, give it the
        markers and captions of those pieces."""
        marks = markers.get(self.video_path)
        # (Captions drawn into the picture aren't kept as well: they'd show twice.)
        caps = [] if self.burn_captions.get() else list(self.captions)

        def carry():
            offset, out_marks, out_caps = 0.0, [], []
            for start, end in pieces:
                out_marks += [(offset + t - start, text) for t, text in marks
                              if start <= t < end]
                out_caps += [(offset + max(s, start) - start, offset + min(e, end) - start, x)
                             for s, e, x in caps if e > start and s < end]
                offset += end - start
            markers.put(dst, out_marks)
            captions.put(dst, out_caps)

        self.after_save[os.path.normcase(os.path.abspath(dst))] = carry

    # ---------------------------------------------------------- sections
    def _section_button(self):
        if self.is_image:
            return
        if self.section_sel is not None:  # "Done editing"
            self._select_section(None)
            return
        rng = self._valid_range()
        if rng:
            self.sections.append(rng)
            self._show_tab("Sections")
            self._sections_changed()

    def remove_section(self):
        if self.section_sel is not None:
            del self.sections[self.section_sel]
            self.section_sel = None
            self._sections_changed()

    def ask_clear_sections(self):
        """The Clear all button."""
        n = len(self.sections)
        if n and messagebox.askyesno(
                "Clear sections", f"Clear your {n} section{'s' if n > 1 else ''}? "
                "This can't be undone.", icon="warning"):
            self.clear_sections()

    def clear_sections(self):
        self.sections, self.section_sel = [], None
        self._sections_changed()

    def _select_section(self, index):
        """Edit a section with the clip's start and end (index None: stop editing)."""
        self.section_sel = index
        if index is not None:
            self._show_tab("Sections")
            start, end = self.sections[index]
            self._loading_section = True
            self.start_text.set(ff.format_time(start))
            self.end_text.set(ff.format_time(end))
            self._loading_section = False
            if not (self.playing and self.play_clip):
                self._seek(start)
        self._sections_changed()

    def _sections_changed(self):
        self.timeline.set_sections(self.sections, self.section_sel)
        n = len(self.sections)
        editing = self.section_sel is not None
        self.section_btn.config(text="\u2713 Done" if editing else "+ Section")
        self.remove_section_btn.config(state="normal" if editing else "disabled")
        self._count_tab("Sections", n)
        self._show_tools(self.section_tools, self.section_label, n)
        if not n:
            text = ("None. To keep several parts in one video, set the clip and click + Section; "
                    "Save video cuts out the rest.")
        elif editing:
            text = (f"Editing {self.section_sel + 1} of {n}: the clip's start and end move it. "
                    "Click \u2713 Done when it's right.")
        else:
            total = sum(e - s for s, e in ff.merge_sections(self.sections))
            text = (f"{n} section{'s' if n > 1 else ''}, {total:.2f} s in all. "
                    "Click one under the timeline to change it.")
        self.section_label.config(text=text)

    def _on_marker(self, which, t, final):
        """The clip's start or end was dragged to t on the timeline."""
        if not self.video_path:
            return
        try:
            start, end = self._range()
        except ValueError:
            start, end = 0.0, self.duration
        gap = 1.0 / self.video_fps  # keep the loop at least one frame long
        if which == "start":
            t = max(0.0, min(t, end - gap))
            self.start_text.set(ff.format_time(t))
        else:
            t = min(self.duration, max(t, start + gap))
            self.end_text.set(ff.format_time(t))
        if self.playing and self.play_clip:
            return  # adjusting a playing loop: keep playing
        if final:
            self._seek(t)
        else:
            self._on_drag(t)  # show the frame under the marker

    def _update_length(self):
        try:
            start, end = self._range()
        except ValueError:
            self.length_label.config(text="Length: ?", style="TLabel")
            return
        length = max(0.0, min(end, self.duration or end) - start)
        text = f"Length {length:.2f} s"
        over = length > MAX_GIF_SECONDS
        if over:
            text += f"  \u2013 over {MAX_GIF_SECONDS} s, so a GIF of it needs a higher speed"
        self.length_label.config(text=text, style="Error.TLabel" if over else "TLabel")

    # -------------------------------------------------------------- make
    def make_gif(self):
        """Make an animation (GIF, WebP or PNG) of the clip or of each section."""
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if self.busy or self.is_image:
            return
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        choices = []
        rng = self._loop_range_quiet()
        if rng:
            choices.append(("The clip", [rng], False))
        if self.sections:
            sections = sorted(self.sections)
            choices.append((f"Each section as its own file ({len(sections)})", sections, True))
        if not choices:
            self._valid_range()  # explains what's wrong with the clip
            return
        self.stop_playback()
        if self.fullscreen:  # so the window isn't hidden behind the video
            self.toggle_fullscreen()
        path = self.video_path

        def render(transform, start, end, dst, o):
            return ff.build_animation_command(
                self.ffmpeg, path, dst, start, end, o["fps"], o["width"], o["speed"], o["fmt"],
                o["direction"], o["colors"], o["loop"], pre_vf=ff.transform_filters(**transform),
                captions=self._burn([(start, end)], transform))

        # The options start as they were last time; the length limit is checked there.
        ExportDialog(self, "gif", self.transform,
                     lambda transform, choice, rendered, options: self._save_animation(
                         render, choices[choice], transform, rendered, options),
                     choices=choices, options=self.anim_options, render=render,
                     formats=self.formats, max_seconds=MAX_GIF_SECONDS)

    def _loop_range_quiet(self):
        """The clip's range if it's usable, else None (without complaining)."""
        try:
            start, end = self._range()
        except ValueError:
            return None
        end = min(end, self.duration)
        return (start, end) if end > start else None

    def _save_animation(self, render, choice, transform, rendered, options):
        self.transform = transform
        _, sections, separate = choice
        fmt, direction = options["fmt"], options["direction"]
        self.anim_options = options  # remembered for next time
        theme.save_setting("animation", options)
        ext, kind = ff.ANIMATION_FORMATS[fmt]
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        if separate:
            default = f"{base}_section{ext}"
        else:
            default = f"{base}_{sections[0][0]:.1f}-{sections[0][1]:.1f}{ext}"
        dst = filedialog.asksaveasfilename(
            title=f"Save {kind} as" if not separate else f"Save {kind}s as (numbered)",
            defaultextension=ext, initialfile=default,
            initialdir=theme.save_folder("animation", os.path.dirname(self.video_path)),
            filetypes=[(kind, "*" + ext)])
        if not dst or self._is_source(dst):
            return
        theme.remember_save_folder("animation", dst)
        what = "GIF" if fmt == "GIF" else fmt
        if rendered:  # the preview already made exactly this: just copy it
            shutil.copyfile(rendered, dst)
            self._done(None, [dst], what)
            return
        targets = self._numbered(dst, len(sections)) if separate else [dst]
        if targets is None:
            return
        jobs = [(render(transform, s, e, path, options),
                 ff.animation_seconds(s, e, options["speed"], direction), path)
                for (s, e), path in zip(sections, targets)]
        self._run(jobs, what)

    def _numbered(self, dst, count):
        """'clip.gif' -> ['clip 1.gif', 'clip 2.gif', ...], asking before overwriting."""
        stem, ext = os.path.splitext(dst)
        paths = [f"{stem} {i}{ext}" for i in range(1, count + 1)]
        existing = [p for p in paths if os.path.exists(p)]
        if existing and not messagebox.askyesno(
                "Replace files?",
                f"{len(existing)} of these files already exist, e.g. "
                f"{os.path.basename(existing[0])}. Replace them?"):
            return None
        if any(self._is_source(p) for p in paths):
            return None
        return paths

    # ------------------------------------------------------------- video
    def save_clip_video(self):
        """Save the sections (or the clip if there are none) as a new video."""
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if self.busy or self.is_image:
            return
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        if self.sections:
            n = len(self.sections)
            choices = [("Joined into one video", ff.merge_sections(self.sections), False),
                       (f"Each section as its own video ({n})", sorted(self.sections), True)]
        else:
            rng = self._valid_range()
            if not rng:
                return
            choices = [("The clip", [rng], False)]
        self.stop_playback()
        if self.fullscreen:
            self.toggle_fullscreen()
        ExportDialog(self, "video", self.transform,
                     lambda transform, choice, *_: self._save_video(choices[choice], transform),
                     choices=choices, fps=min(self.video_fps, MAX_PLAYBACK_FPS),
                     sound=self.has_audio)

    def _save_video(self, choice, transform):
        self.transform = transform
        _, sections, separate = choice
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        if separate:
            name = f"{base}_section.mp4"
        elif len(sections) == 1:
            name = f"{base}_{sections[0][0]:.1f}-{sections[0][1]:.1f}.mp4"
        else:
            name = f"{base}_edit.mp4"
        dst = filedialog.asksaveasfilename(
            title="Save videos as (numbered)" if separate else "Save video as",
            defaultextension=".mp4", initialfile=name,
            initialdir=theme.save_folder("video", os.path.dirname(self.video_path)),
            filetypes=[("MP4 video", "*.mp4")])
        if not dst or self._is_source(dst):
            return
        theme.remember_save_folder("video", dst)
        vf = ff.transform_filters(**transform)
        if separate:
            targets = self._numbered(dst, len(sections))
            if targets is None:
                return
            jobs = [(ff.build_clip_command(self.ffmpeg, self.video_path, path, [sec],
                                           self.has_audio, pre_vf=vf,
                                           captions=self._burn([sec], transform)),
                     sec[1] - sec[0], path)
                    for sec, path in zip(sections, targets)]
            for sec, path in zip(sections, targets):
                self._keep_with_save(path, [sec])
        else:
            jobs = [(ff.build_clip_command(self.ffmpeg, self.video_path, dst, sections,
                                           self.has_audio, pre_vf=vf,
                                           captions=self._burn(sections, transform)),
                     sum(e - s for s, e in sections), dst)]
            self._keep_with_save(dst, sections)
        self._run(jobs, "Video")

    # -------------------------------------------------------------- save
    def _is_source(self, dst):
        """Refuse to write over the video being read (ffmpeg would destroy it)."""
        same = os.path.normcase(os.path.abspath(dst)) == os.path.normcase(
            os.path.abspath(self.video_path))
        if same:
            messagebox.showerror("GifMaker", "Choose a different file name: that's the video "
                                             "you're making it from.")
        return same

    def _run(self, jobs, what):
        """Run ffmpeg saves one after another in the background, with progress and Cancel.

        jobs is a list of (command, output seconds, output path).
        """
        self._set_busy(True)
        n = len(jobs)
        self.status.set(f"Saving {what if what != 'Video' else 'video'}...")

        def work():
            done = []
            err = None
            for k, (cmd, seconds, dst) in enumerate(jobs):
                if n > 1:
                    ui_thread.call(lambda k=k: self.status.set(f"Saving {k + 1} of {n}..."))

                def progress(frac, k=k):
                    ui_thread.call(lambda: self.save_progress.set((k + frac) / n))

                err = ff.run_with_progress(cmd, seconds, progress, lambda: self.cancel_requested)
                if err:
                    break
                done.append(dst)
            ui_thread.call(lambda: self._done(err, done, what))

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self.cancel_requested = True
        self.status.set("Cancelling...")

    def _set_busy(self, busy):
        self.busy = busy
        self.cancel_requested = False
        for button in (self.make_btn, self.video_btn, self.snap_btn, self.copy_btn):
            button.config(state="disabled" if busy else "normal")
        self.save_progress.set(0.0)
        self.library.show_busy(busy)
        if busy:
            self.cancel_btn.pack(side="right")
            self.progress.pack(side="right", padx=6)
        else:
            self.cancel_btn.pack_forget()
            self.progress.pack_forget()

    def _done(self, err, saved, what):
        """Report how a save went; `saved` lists the files that were finished."""
        self._set_busy(False)
        carry, self.after_save = self.after_save, {}
        for path in saved:
            fn = carry.get(os.path.normcase(os.path.abspath(path)))
            if fn:
                fn()
        if err == "cancelled":
            self.status.set("Cancelled." + (f" {len(saved)} file(s) were saved first." if saved else ""))
            return
        if err:
            self.status.set("Failed.")
            messagebox.showerror(f"{what} failed", err[-1500:])
            return
        size_mb = sum(os.path.getsize(p) for p in saved) / (1024 * 1024)
        if len(saved) == 1:
            self.status.set(f"Saved {saved[0]}  ({size_mb:.2f} MB)")
        else:
            self.status.set(f"Saved {len(saved)} files in {os.path.dirname(saved[0])}  "
                            f"({size_mb:.2f} MB in all)")
        if self.show_folder.get():
            show_in_folder(*saved)


def _ratio(scale):
    """Small whole numbers (zoom, subsample) whose ratio is closest to scale."""
    best = None
    for sub in range(1, 7):
        zoom = max(1, round(scale * sub))
        error = abs(zoom / sub - scale) / scale
        if best is None or error < best[0] - 1e-9:
            best = (error, zoom, sub)
    return best[1], best[2]


def asset(name):
    """Path of a file in the assets folder (bundled into the exe when built)."""
    base = getattr(sys, "_MEIPASS", os.path.join(os.path.dirname(__file__), os.pardir))
    return os.path.join(base, "assets", name)


def show_in_folder(*paths):
    """Open the folder in Explorer with the saved file(s) highlighted."""
    files.reveal(paths)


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
    _log_crashes(root)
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
    _exit_promptly()


def _crash_log_path():
    return os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
                        "GifMaker", "crash.log")


def _log_crashes(root):
    """Write what went wrong to crash.log, instead of the app just vanishing.

    Hard crashes (in Tk or ffmpeg's libraries) get a traceback of every thread;
    errors in the app's own code are logged too, and the first one is shown.
    """
    import faulthandler
    import traceback

    path = _crash_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        log = open(path, "a", encoding="utf-8", buffering=1)  # kept open for faulthandler
        faulthandler.enable(file=log, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        return
    shown = []

    def record(kind, exc_type, exc, tb):
        import datetime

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


def _exit_promptly(grace=5):
    """Make sure the process ends soon after the window closes.

    Background work is told to stop, but if anything still holds the process
    open (a stuck ffmpeg, say), a lingering GifMaker.exe would block updates and
    reinstalls. After `grace` seconds, note what was stuck and force the exit.
    """
    import faulthandler

    log = os.path.join(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir(),
                       "GifMaker", "exit.log")
    try:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        f = open(log, "w", encoding="utf-8")  # kept open for the watchdog to write to
        faulthandler.dump_traceback_later(grace, exit=True, file=f)
    except (OSError, RuntimeError, ValueError):
        pass


if __name__ == "__main__":
    main()
