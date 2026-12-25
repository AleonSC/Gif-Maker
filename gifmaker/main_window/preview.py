"""The still frame shown at the playhead: thumbnails while the timeline is dragged, then the
exact frame, fetched in the background."""

import bisect
import queue
import threading
import tkinter as tk
from operator import itemgetter

from .. import ffmpeg_tools as ff
from .view import PREVIEW_H, PREVIEW_W

MAX_THUMBNAILS = 300  # cached keyframes for instant scrubbing (~65 MB at most)
SCRUB_SETTLE_MS = 120  # fetch the exact frame once the slider rests this long


class PreviewMixin:
    def _init_preview(self):
        self.position = tk.DoubleVar(value=0.0)  # of the playhead, in seconds
        self.preview_image = None
        self.raw_image, self.raw_region = None, None  # the still frame as decoded, and its part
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

    def _show_time(self, t):
        self.pos_label.config(text=f"{ff.format_time(t)} / {ff.format_time(self.duration)}")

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
