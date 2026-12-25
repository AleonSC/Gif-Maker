"""Opening and closing files: chosen, dropped on the window, handed over by Explorer, or
downloaded from a link."""

import os
import tkinter as tk
from tkinter import filedialog, messagebox

from .. import downloader
from .. import ffmpeg_tools as ff
from .. import picture_edit as pe
from ..file_actions import same
from ..link_dialog import LinkDialog
from .folder import IMAGE_PATTERNS, VIDEO_PATTERNS
from .keys import TYPING_WIDGETS
from .saving import NO_TRANSFORM

try:  # Drag and drop from Explorer needs the tkdnd extension; run without it if missing.
    from tkinterdnd2 import COPY, DND_FILES, DND_TEXT, TkinterDnD
except ImportError:
    TkinterDnD = None

OPEN_TYPES = [("Videos and pictures", f"{VIDEO_PATTERNS} {IMAGE_PATTERNS}"),
              ("Videos", VIDEO_PATTERNS), ("Pictures", IMAGE_PATTERNS), ("All files", "*.*")]


class OpeningMixin:
    def _init_opening(self):
        self.video_path = None
        self.video_stamp = None  # its modified time and size when it was opened
        self.duration = 0.0
        self.video_fps = 0.0
        self.video_width = 0
        self.video_height = 0
        self.has_audio = False
        self.is_image = False  # a still picture is open (no timeline, playing or GIFs)
        self.video_token = 0  # bumped per opened video so stale work is ignored
        self.autoplay = self._setting_var("autoplay", False)
        self.one_window = self._setting_var("one_window", True)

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

    # --------------------------------------------------------- drag & drop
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

    # --------------------------------------------------------------- links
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
        if isinstance(event.widget, TYPING_WIDGETS):
            return
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            return
        if downloader.looks_like_link(text):
            self.open_link(text)
