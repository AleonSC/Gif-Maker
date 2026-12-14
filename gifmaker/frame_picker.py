"""A strip of frames that slides up over the timeline while the mouse rests on it.

It shows the frames around the point under the mouse (a frame apart to begin with;
the mouse wheel over the strip spreads them out to 5 frames, 1 second or 5 seconds);
clicking one jumps exactly there, and the strip then centres on it, so clicking its
neighbours walks through the video frame by frame. The keyframes the editor keeps for
scrubbing show at once, and the exact frames replace them a moment later.
"""

import bisect
import threading
import tkinter as tk
from operator import itemgetter

from . import ffmpeg_tools as ff
from . import ui_thread

COUNT = 7  # frames in the strip (odd: the middle one is the point under the mouse)
THUMB_W = 112
GAP = 4
PAD = 6
HEAD = 18  # the line above the frames: the step and the middle frame's time
SHOW_AFTER_MS = 300  # resting this long on the timeline brings the strip up
HIDE_AFTER_MS = 350  # off the timeline and the strip this long puts it away
EXACT_AFTER_MS = 120  # the mouse resting this long fetches the exact frames
SLIDE_STEPS, SLIDE_MS = 6, 15
STEPS = (("1 frame", None), ("5 frames", 5), ("1 second", 1.0), ("5 seconds", 5.0))


class FramePicker(tk.Frame):
    def __init__(self, master, app, timeline):
        super().__init__(master, bg="#1b1b1b", highlightthickness=1,
                         highlightbackground="#555")
        self.app, self.timeline = app, timeline
        self.canvas = tk.Canvas(self, bg="#1b1b1b", highlightthickness=0)
        self.canvas.pack(side="bottom")  # (revealed from the bottom as the strip slides up)
        self.step_index = 0
        self.center = None  # the middle frame's time
        self.anchor_x = 0  # timeline x the strip is centred over
        self.shown = False
        self.height = 0
        self.jobs = {}
        self.photos = []
        self.token = 0  # newest request for exact frames
        self.busy = False
        self.want = None
        self.bind("<Enter>", lambda e: self._cancel("hide"))
        self.bind("<Leave>", lambda e: self._later("hide", HIDE_AFTER_MS, self.hide))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(seq, self._wheel)
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Motion>", self._hover_frame)

    # ----------------------------------------------------------- timers
    def _later(self, name, ms, fn):
        self._cancel(name)
        self.jobs[name] = self.after(ms, lambda: (self.jobs.pop(name, None), fn()))

    def _cancel(self, name):
        job = self.jobs.pop(name, None)
        if job:
            self.after_cancel(job)

    # ------------------------------------------------------------ public
    def usable(self):
        app = self.app
        return bool(app.video_path) and not app.is_image and app.duration > 0

    def hover(self, t, x):
        """The mouse is over the timeline at time t (x pixels along it), or left it (None)."""
        if t is None or not self.usable():
            self._cancel("show")
            if self.shown:
                self._later("hide", HIDE_AFTER_MS, self.hide)
            return
        self._cancel("hide")
        self.anchor_x = x
        self.center = self._snap(t)
        if self.shown:
            self._layout()
            self._draw()
        else:
            self._later("show", SHOW_AFTER_MS, self.show)

    def show(self):
        if not self.usable() or self.center is None:
            return
        self.shown = True
        self._layout()
        self._draw()
        self.height = 0
        self._slide(1)

    def hide(self):
        for name in list(self.jobs):
            self._cancel(name)
        self.shown = False
        self.place_forget()

    # ---------------------------------------------------------- geometry
    def _thumb_size(self):
        app = self.app
        w, h = app.video_width or 16, app.video_height or 9
        return THUMB_W, max(30, min(100, round(THUMB_W * h / w)))

    def _size(self):
        tw, th = self._thumb_size()
        return COUNT * tw + (COUNT - 1) * GAP + 2 * PAD, HEAD + th + PAD + 14

    def _layout(self):
        w, h = self._size()
        self.canvas.config(width=w, height=h)
        tl = self.timeline
        x = min(max(0, self.anchor_x - w / 2), max(0, tl.winfo_width() - w))
        self._place(x, self.height if self.height else h)

    def _place(self, x=None, height=None):
        info = self.place_info()
        x = x if x is not None else float(info.get("x", 0))
        self.place(in_=self.timeline, x=x, y=0, anchor="sw", height=height,
                   width=self._size()[0] + 2)
        self.lift()

    def _slide(self, k):
        """Grow upwards from the timeline's top edge, a few steps at a time."""
        full = self._size()[1] + 2
        self.height = round(full * k / SLIDE_STEPS)
        self._place(height=self.height)
        if k < SLIDE_STEPS and self.shown:
            self._later("slide", SLIDE_MS, lambda: self._slide(k + 1))

    # ------------------------------------------------------------- times
    def _frame(self):
        return 1.0 / (self.app.video_fps or 30.0)

    def _snap(self, t):
        f = self._frame()
        return min(max(0.0, round(t / f) * f), max(0.0, self.app.duration - f))

    def _step(self):
        _, value = STEPS[self.step_index]
        if value is None:
            return self._frame()
        return value * self._frame() if isinstance(value, int) else value

    def _times(self):
        step, half = self._step(), COUNT // 2
        last = max(0.0, self.app.duration - self._frame())
        return [min(max(0.0, self.center + (k - half) * step), last) for k in range(COUNT)]

    # ----------------------------------------------------------- drawing
    def _draw(self):
        c = self.canvas
        c.delete("all")
        self.photos = []
        tw, th = self._thumb_size()
        times = self._times()
        top = HEAD
        c.create_text(PAD, HEAD // 2 + 1, anchor="w", fill="#bbbbbb", font=("Segoe UI", 8),
                      text=f"Every {STEPS[self.step_index][0]}  (scroll to change)  ·  "
                           "click a frame to go there")
        now = self.app.position.get()
        for i, t in enumerate(times):
            x = PAD + i * (tw + GAP)
            c.create_rectangle(x, top, x + tw, top + th, fill="#2b2b2b", outline="",
                               tags=("frame", f"f{i}"))
            img = self._cached(t, tw, th)
            if img is not None:
                self.photos.append(img)
                c.create_image(x + tw // 2, top + th // 2, image=img, tags=("img", f"i{i}"))
            middle = i == COUNT // 2
            current = abs(t - now) < self._frame() / 2
            color = "#ffcc33" if current else ("#ffffff" if middle else "")
            if color:
                c.create_rectangle(x - 1, top - 1, x + tw + 1, top + th + 1, outline=color,
                                   width=2)
            c.create_text(x + tw // 2, top + th + 8, fill="#ffffff" if middle else "#999999",
                          font=("Segoe UI", 8), text=ff.format_time(t))
        self._later("exact", EXACT_AFTER_MS, lambda: self._fetch(times))

    def _cached(self, t, tw, th):
        """The keyframe the editor has nearest before t, shrunk to fit, or None."""
        thumbs = self.app.thumbs
        if not thumbs:
            return None
        i = bisect.bisect_right(thumbs, t, key=itemgetter(0)) - 1
        if i < 0:
            return None
        w, h = self.app.thumb_size
        try:
            img = tk.PhotoImage(master=self, data=b"P6 %d %d 255\n" % (w, h) + thumbs[i][1],
                                format="ppm")
        except tk.TclError:
            return None
        k = max(1, -(-w // tw), -(-h // th))  # (rounded up, so it fits)
        return img.subsample(k) if k > 1 else img

    def _fetch(self, times):
        """Get the exact frames at times (the newest request wins; one at a time)."""
        self.token += 1
        self.want = (self.token, list(times), self.app.video_path)
        if not self.busy:
            self._fetch_next()

    def _fetch_next(self):
        if not self.want or not self.shown:
            return
        (token, times, path), self.want = self.want, None
        self.busy = True
        tw, th = self._thumb_size()
        ffmpeg = self.app.ffmpeg

        def work():
            frames = ff.grab_frames(ffmpeg, path, times, tw, th)
            ui_thread.call(lambda: self._fetched(token, times, path, frames))

        threading.Thread(target=work, daemon=True).start()

    def _fetched(self, token, times, path, frames):
        self.busy = False
        if not self.winfo_exists():
            return
        if frames and token == self.token and path == self.app.video_path and self.shown:
            tw, th = self._thumb_size()
            c = self.canvas
            c.delete("img")
            self.photos = []
            for i, data in enumerate(frames):
                try:
                    img = tk.PhotoImage(master=self, data=b"P6 %d %d 255\n" % (tw, th) + data,
                                        format="ppm")
                except tk.TclError:
                    continue
                self.photos.append(img)
                x = PAD + i * (tw + GAP)
                c.create_image(x + tw // 2, HEAD + th // 2, image=img, tags=("img",))
                c.tag_lower("img")
                c.tag_lower("frame")
        self._fetch_next()

    # ------------------------------------------------------------- mouse
    def _index_at(self, x, y):
        tw, th = self._thumb_size()
        if not HEAD <= y <= HEAD + th + 14:
            return None
        i = int((x - PAD) // (tw + GAP))
        return i if 0 <= i < COUNT and x - PAD - i * (tw + GAP) <= tw else None

    def _hover_frame(self, event):
        self.canvas.config(cursor="hand2" if self._index_at(event.x, event.y) is not None
                           else "")

    def _click(self, event):
        i = self._index_at(event.x, event.y)
        if i is None:
            return
        t = self._times()[i]
        self.app._seek(t)
        self.center = t  # centre on it, so its neighbours are a click away
        self._draw()

    def _wheel(self, event):
        up = getattr(event, "delta", 0) > 0 or getattr(event, "num", 0) == 4
        self.step_index = max(0, min(len(STEPS) - 1, self.step_index + (1 if up else -1)))
        self._draw()
        return "break"
