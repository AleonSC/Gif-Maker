"""A strip of frames that slides up over the timeline while the mouse rests on it.

It shows the frames around the point under the mouse, a frame apart to begin with.
The mouse wheel over the strip scrolls along it, loading more frames on either side
(up to MAX_MORE more in all); Ctrl or Shift with the wheel spaces them out to 5
frames, 1 second or 5 seconds. Resting the mouse on a frame shows it in the preview
above; clicking it jumps exactly there. The keyframes the editor keeps for scrubbing
show at once, and the exact frames replace them a moment later (and are kept, so
scrolling back is instant).
"""

import bisect
import threading
import tkinter as tk
from operator import itemgetter

from . import ffmpeg_tools as ff
from . import ui_thread

COUNT = 7  # frames in view (odd: the middle one is the point under the mouse at first)
MAX_MORE = 100  # frames the wheel can load beyond the first COUNT, either way in all
THUMB_W = 112
GAP = 4
PAD = 6
HEAD = 18  # the line above the frames
FOOT = 22  # the times under the frames and the scroll bar
SHOW_AFTER_MS = 300  # resting this long on the timeline brings the strip up
HIDE_AFTER_MS = 350  # off the timeline and the strip this long puts it away
EXACT_AFTER_MS = 120  # the strip resting this long fetches the exact frames
PEEK_END_MS = 120  # off the frames this long puts the preview back
SLIDE_STEPS, SLIDE_MS = 6, 15
STEPS = (("1 frame", None), ("5 frames", 5), ("1 second", 1.0), ("5 seconds", 5.0))
MAX_CACHED = 240  # exact frames kept for scrolling back


class FramePicker(tk.Frame):
    def __init__(self, master, app, timeline):
        super().__init__(master, bg="#1b1b1b", highlightthickness=1,
                         highlightbackground="#555")
        self.app, self.timeline = app, timeline
        self.canvas = tk.Canvas(self, bg="#1b1b1b", highlightthickness=0)
        self.canvas.pack(side="bottom")  # (revealed from the bottom as the strip slides up)
        self.step_index = 0
        self.center = None  # the time of frame 0 (the point under the mouse)
        self.lo = self.hi = 0  # frames loaded, as steps from the centre (lo..hi)
        self.first = 0  # the leftmost frame in view, as steps from the centre
        self.anchor_x = 0  # timeline x the strip is centred over
        self.shown = False
        self.height = 0
        self.jobs = {}
        self.photos = []  # placeholders in view (kept alive)
        self.exact = {}  # (path, rounded time) -> PhotoImage of the exact frame
        self.peeking = None  # the frame index the preview is showing
        self.busy = False
        self.want = None
        self.bind("<Enter>", lambda e: self._cancel("hide"))
        self.bind("<Leave>", lambda e: (self._later("hide", HIDE_AFTER_MS, self.hide),
                                        self._end_peek()))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Shift-MouseWheel>",
                    "<Control-MouseWheel>", "<Shift-Button-4>", "<Shift-Button-5>",
                    "<Control-Button-4>", "<Control-Button-5>"):
            self.canvas.bind(seq, self._wheel)
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Motion>", self._hover_frame)
        self.canvas.bind("<Leave>", lambda e: self._end_peek())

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
        self._recentre(self._snap(t))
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
        self._end_peek(now=True)
        self.shown = False
        self.place_forget()


    # ---------------------------------------------------------- geometry
    def _thumb_size(self):
        app = self.app
        w, h = app.video_width or 16, app.video_height or 9
        return THUMB_W, max(30, min(100, round(THUMB_W * h / w)))

    def _size(self):
        tw, th = self._thumb_size()
        return COUNT * tw + (COUNT - 1) * GAP + 2 * PAD, HEAD + th + FOOT

    def _layout(self):
        w, h = self._size()
        self.canvas.config(width=w, height=h)
        x = min(max(0, self.anchor_x - w / 2), max(0, self.timeline.winfo_width() - w))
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

    def _last(self):
        return max(0.0, self.app.duration - self._frame())

    def _snap(self, t):
        f = self._frame()
        return min(max(0.0, round(t / f) * f), self._last())

    def _step(self):
        _, value = STEPS[self.step_index]
        if value is None:
            return self._frame()
        return value * self._frame() if isinstance(value, int) else value

    def _time(self, k):
        return self.center + k * self._step()

    def _in_video(self, k):
        t = self._time(k)
        return -1e-6 <= t <= self._last() + 1e-6

    def _recentre(self, center):
        """Start again around center: COUNT frames, the middle one at center (moved in
        from the ends of the video so the view is full where it can be)."""
        self.center = center
        half = COUNT // 2
        self.first = -half
        while self.first < 0 and not self._in_video(self.first):  # at the start
            self.first += 1
        while self.first > -(COUNT - 1) and not self._in_video(self.first + COUNT - 1):
            self.first -= 1  # at the end
        self.lo, self.hi = self.first, self.first + COUNT - 1

    def _visible(self):
        """[(k, time)] of the frames in view (those inside the video)."""
        return [(k, self._time(k)) for k in range(self.first, self.first + COUNT)
                if self._in_video(k)]

    def _more(self):
        return (self.hi - self.lo + 1) - COUNT

    def _scroll(self, by):
        """Move the view by `by` frames, loading more where there's room for them."""
        first = self.first + by
        if by > 0:
            last = first + COUNT - 1
            while not self._in_video(last) and last > self.first + COUNT - 1:
                last -= 1
            room = self.lo + COUNT - 1 + MAX_MORE  # the furthest hi can go
            last = min(last, max(self.hi, room))
            first = last - COUNT + 1
            self.hi = max(self.hi, last)
        else:
            while not self._in_video(first) and first < self.first:
                first += 1
            room = self.hi - (COUNT - 1) - MAX_MORE  # the furthest lo can go
            first = max(first, min(self.lo, room))
            self.lo = min(self.lo, first)
        if first != self.first:
            self.first = first
            self._draw()

    # ----------------------------------------------------------- drawing
    def _draw(self):
        c = self.canvas
        c.delete("all")
        self.photos = []
        tw, th = self._thumb_size()
        w = self._size()[0]
        more = self._more()
        c.create_text(PAD, HEAD // 2 + 1, anchor="w", fill="#bbbbbb", font=("Segoe UI", 8),
                      text=f"Every {STEPS[self.step_index][0]}  ·  wheel: more frames"
                           f"{f' ({more} of {MAX_MORE} more)' if more else ''}  ·  "
                           "Ctrl+wheel: spacing  ·  click to go there")
        now = self.app.position.get()
        path = self.app.video_path
        missing = []
        for slot, k in enumerate(range(self.first, self.first + COUNT)):
            if not self._in_video(k):
                continue
            t = self._time(k)
            x = PAD + slot * (tw + GAP)
            c.create_rectangle(x, HEAD, x + tw, HEAD + th, fill="#2b2b2b", outline="",
                               tags=("frame",))
            img = self.exact.get((path, round(t, 4)))
            if img is None:
                missing.append(t)
                img = self._cached(t, tw, th)
                if img is not None:
                    self.photos.append(img)
            if img is not None:
                c.create_image(x + tw // 2, HEAD + th // 2, image=img, tags=("img",))
            color = ("#ffcc33" if abs(t - now) < self._frame() / 2 else
                     "#ffffff" if k == 0 else "")
            if color:
                c.create_rectangle(x - 1, HEAD - 1, x + tw + 1, HEAD + th + 1,
                                   outline=color, width=2)
            c.create_text(x + tw // 2, HEAD + th + 8, font=("Segoe UI", 8),
                          fill="#ffffff" if k == 0 else "#999999", text=ff.format_time(t))
        # Where the view is among the frames loaded.
        y = HEAD + th + FOOT - 5
        c.create_line(PAD, y, w - PAD, y, fill="#3a3a3a", width=3)
        span = self.hi - self.lo + 1
        if span > COUNT:
            a = PAD + (w - 2 * PAD) * (self.first - self.lo) / span
            b = PAD + (w - 2 * PAD) * (self.first - self.lo + COUNT) / span
            c.create_line(a, y, b, y, fill="#999999", width=3)
        if missing:
            self._later("exact", EXACT_AFTER_MS, lambda: self._fetch(missing))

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
        self.want = (list(times), self.app.video_path)
        if not self.busy:
            self._fetch_next()

    def _fetch_next(self):
        if not self.want or not self.shown:
            return
        (times, path), self.want = self.want, None
        self.busy = True
        tw, th = self._thumb_size()
        ffmpeg = self.app.ffmpeg

        def work():
            frames = ff.grab_frames(ffmpeg, path, times, tw, th)
            ui_thread.call(lambda: self._fetched(times, path, frames))

        threading.Thread(target=work, daemon=True).start()

    def _fetched(self, times, path, frames):
        self.busy = False
        if not self.winfo_exists():
            return
        if frames and path == self.app.video_path:
            tw, th = self._thumb_size()
            for t, data in zip(times, frames):
                try:
                    self.exact[(path, round(t, 4))] = tk.PhotoImage(
                        master=self, data=b"P6 %d %d 255\n" % (tw, th) + data, format="ppm")
                except tk.TclError:
                    pass
            while len(self.exact) > MAX_CACHED:  # the oldest go first
                self.exact.pop(next(iter(self.exact)))
            if self.shown:
                self._draw()
        self._fetch_next()

    # ------------------------------------------------------------- mouse
    def _k_at(self, x, y):
        """The frame (as steps from the centre) under the mouse, or None."""
        tw, th = self._thumb_size()
        if not HEAD <= y <= HEAD + th + 14:
            return None
        slot = int((x - PAD) // (tw + GAP))
        if not 0 <= slot < COUNT or x - PAD - slot * (tw + GAP) > tw:
            return None
        k = self.first + slot
        return k if self._in_video(k) else None

    def _hover_frame(self, event):
        k = self._k_at(event.x, event.y)
        self.canvas.config(cursor="hand2" if k is not None else "")
        if k is None:
            if self.peeking is not None:
                self._later("unpeek", PEEK_END_MS, self._end_peek)
            return
        self._cancel("unpeek")
        if k != self.peeking:
            self.peeking = k
            self.app.peek(self._time(k))  # shown in the preview, without moving there

    def _end_peek(self, now=False):
        self._cancel("unpeek")
        if self.peeking is not None:
            self.peeking = None
            self.app.end_peek()

    def _click(self, event):
        k = self._k_at(event.x, event.y)
        if k is None:
            return
        self.peeking = None
        self.app.end_peek(restore=False)
        self.app._seek(self._time(k))
        self._draw()

    def _wheel(self, event):
        up = getattr(event, "delta", 0) > 0 or getattr(event, "num", 0) == 4
        if event.state & 0x5:  # Shift or Ctrl: the spacing
            middle = self._time(self.first + COUNT // 2)
            self.step_index = max(0, min(len(STEPS) - 1, self.step_index + (1 if up else -1)))
            self._recentre(self._snap(middle))
            self._draw()
        else:  # along the strip: up / away is earlier, like scrolling back
            self._scroll(-1 if up else 1)
        k = self._k_at(event.x, event.y)  # the frame now under the mouse
        if k is not None and self.peeking is not None and k != self.peeking:
            self.peeking = k
            self.app.peek(self._time(k))
        return "break"
