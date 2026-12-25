"""The slideshow: going through the folder's files by themselves."""

import os
import random
import tkinter as tk

from .. import theme

SLIDE_SECONDS = (2, 3, 5, 10, 20, 30, 60)  # slideshow intervals offered


class SlideshowMixin:
    def _init_slideshow(self):
        self.slideshow = False
        self.slide_job = None
        self.slide_seconds = tk.IntVar(value=int(theme.load_setting("slide_seconds", 5)))
        self.slide_seconds.trace_add("write", lambda *_: self._slide_setting_changed())
        self.slide_videos = self._setting_var("slide_videos", True)
        self.slide_shuffle = self._setting_var("slide_shuffle", False)
        self.slide_loop = self._setting_var("slide_loop", True)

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
