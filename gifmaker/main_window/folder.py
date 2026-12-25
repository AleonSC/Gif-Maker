"""The rest of the open file's folder: going to the next or previous file, pictures loaded
ahead for that, and the Files panel beside the video."""

import collections
import os
import re
import threading
import time

from .. import ffmpeg_tools as ff
from .. import theme
from .. import ui_thread
from ..quick_look import QuickLook

LISTING_MAX_AGE = 5  # seconds a folder listing is trusted for (see _folder_videos)
PREFETCH_KEEP = 8  # pictures loaded ahead for the arrows (each up to a few MB)
VIDEO_PATTERNS = "*.mp4 *.mkv *.mov *.avi *.webm *.wmv *.flv *.m4v *.mpg *.mpeg *.ts *.gif"
IMAGE_PATTERNS = " ".join("*" + ext for ext in sorted(ff.IMAGE_EXTENSIONS))
VIDEO_EXTENSIONS = {pattern[1:] for pattern in VIDEO_PATTERNS.split()}
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | ff.IMAGE_EXTENSIONS  # what folder browsing shows


class FolderMixin:
    def _init_folder(self):
        self.listing = None  # (folder, its modified time, paths, {normcased path: index}, when)
        self.prefetched = collections.OrderedDict()  # (path, mtime) -> (info, size, ppm)
        self.files_shown = False
        self.quick_look = None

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

    # ------------------------------------------------ pictures ready ahead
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

    # --------------------------------------------------------- files panel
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
