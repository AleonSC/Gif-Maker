"""A seek bar with a playhead and draggable start/end loop markers."""

import tkinter as tk

from . import theme
from .ffmpeg_tools import format_time

MARGIN = 12  # pixels left/right of the track, so the markers can be grabbed at the ends
GRAB = 8  # how close (pixels) the mouse must be to grab a marker
# The track, range and playhead colours come from the theme (light or dark).
COLORS = {
    "start": "#2e9e44",
    "end": "#d03a3a",
    "section": "#f2b75a",
    "section_selected": "#e07b00",
    "flag": "#3a8ee6",
}
LANE_TOP = 47  # the strip under the track that shows the saved sections
FLAG_H = 14  # the strip at the bottom that shows the video's markers
ZOOM_MIN_SECONDS = 1.0  # the narrowest stretch of video the track can be zoomed in to
ZOOM_STEP = 1.25  # how much one wheel notch zooms
SHIFT = 0x1  # Tk's event.state bit for the Shift key


class Timeline(tk.Canvas):
    """Click or drag anywhere to seek; drag the green/red markers to set the loop.

    Saved sections are drawn in a strip underneath; clicking one selects it.

    Callbacks:
      on_seek(t)            while seeking (also called on the initial click)
      on_seek_end()         when the mouse is released after seeking
      on_marker(which, t, final)  which is "start" or "end"; final on release
      on_section(index)     a section was clicked (None: an empty part of the strip)
      on_flag(index)        one of the video's markers (set_flags) was clicked
      on_hover(t, x)        the mouse rests over the track at time t, x pixels along
                            (None, None: it left the track, or a button went down)

    The video's markers (notes at points in time) show as blue flags in a strip at the
    bottom, with their text on hover, when on_flag is given.

    The mouse wheel zooms in on the part under the mouse (to tell apart markers that
    are close together on a long video); Shift + wheel scrolls along. While zoomed in,
    a thin bar under the track shows which part of the video is in view, and the view
    follows the playhead.
    """

    def __init__(self, master, on_seek, on_seek_end, on_marker, on_section=None,
                 on_flag=None, on_hover=None, **kw):
        # Without on_section there's no sections strip, which makes it more compact.
        height = LANE_TOP + 14 if on_section else LANE_TOP - 2
        self.flag_top = height
        if on_flag:
            height += FLAG_H
        super().__init__(master, height=height, highlightthickness=0, **kw)
        self.on_seek = on_seek
        self.on_seek_end = on_seek_end
        self.on_marker = on_marker
        self.on_section = on_section
        self.on_flag = on_flag
        self.on_hover = on_hover or (lambda t, x: None)
        self.flags = []
        self.flag_tip = None
        self.config(bg=theme.colors["bg"])
        theme.on_change(lambda: (self.config(bg=theme.colors["bg"]), self.redraw()))
        self.sections = []
        self.selected = None
        self.duration = 0.0
        self.position = 0.0
        self.start = 0.0
        self.end = 0.0
        self.dragging = None  # None, "seek", "start" or "end"
        self.view = None  # (from, to) in seconds while zoomed in; None shows it all
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: (self._tip(None), self.on_hover(None, None)))
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.bind(seq, self._wheel)

    # ------------------------------------------------------------ public
    def set_duration(self, duration):
        self.duration = max(0.0, duration)
        self.view = None
        self.redraw()

    def set_position(self, t):
        self.position = t
        if self.view and self.dragging is None and not self.view[0] <= t <= self.view[1]:
            # The playhead went out of view: page along so it's near the left again.
            v0, v1 = self.view
            n = v1 - v0
            v0 = min(max(0.0, t - n * 0.05), self.duration - n)
            self.view = (v0, v0 + n)
            self.redraw()
        else:
            self._draw_playhead()

    def set_range(self, start, end):
        self.start, self.end = start, end
        self.redraw()

    def set_sections(self, sections, selected):
        self.sections, self.selected = list(sections), selected
        self.redraw()

    def set_flags(self, flags):
        """The video's markers: [(t, text)]."""
        self.flags = list(flags)
        self.redraw()

    # ---------------------------------------------------------- geometry
    def _span(self):
        return self.view or (0.0, self.duration)

    def _x(self, t):
        w = self.winfo_width() - 2 * MARGIN
        v0, v1 = self._span()
        return MARGIN + ((t - v0) / (v1 - v0) * w if v1 > v0 else 0)

    def _t(self, x):
        w = max(1, self.winfo_width() - 2 * MARGIN)
        v0, v1 = self._span()
        return min(v1, max(v0, v0 + (x - MARGIN) / w * (v1 - v0)))

    def _in_view(self, t):
        v0, v1 = self._span()
        return v0 <= t <= v1

    def _clamp_x(self, x):
        return min(self.winfo_width() - MARGIN, max(MARGIN, x))

    def _section_at(self, x):
        t = self._t(x)
        hits = [i for i, (s, e) in enumerate(self.sections) if s <= t <= e]
        # Overlapping sections: prefer the shortest, so small ones stay clickable.
        return min(hits, key=lambda i: self.sections[i][1] - self.sections[i][0]) if hits else None

    def _flag_at(self, x):
        if not self.duration or not self.flags:
            return None
        shown = [i for i in range(len(self.flags)) if self._in_view(self.flags[i][0])]
        if not shown:
            return None
        best = min(shown, key=lambda i: abs(self._x(self.flags[i][0]) - x))
        return best if abs(self._x(self.flags[best][0]) - x) <= GRAB else None

    def _in_flags(self, y):
        return self.on_flag is not None and y >= self.flag_top - 1

    def _marker_at(self, x):
        if not self.duration:
            return None
        far = float("inf")
        ds = abs(x - self._x(self.start)) if self._in_view(self.start) else far
        de = abs(x - self._x(self.end)) if self._in_view(self.end) else far
        if min(ds, de) > GRAB:
            return None
        if ds == de:  # markers on top of each other: pick by side
            return "start" if x < self._x(self.start) else "end"
        return "start" if ds < de else "end"

    # ----------------------------------------------------------- drawing
    def redraw(self):
        self.delete("all")
        w = self.winfo_width()
        self.create_rectangle(MARGIN, 18, w - MARGIN, 26, fill=theme.colors["track"], width=0)
        if self.on_section:
            self.create_rectangle(MARGIN, LANE_TOP, w - MARGIN, LANE_TOP + 12, fill=theme.colors["lane"], width=0)
        if self.duration:
            order = [i for i in range(len(self.sections)) if i != self.selected]
            if self.selected is not None:
                order.append(self.selected)  # drawn last, on top
            if self.on_flag:
                y = self.flag_top
                for t, _text in self.flags:
                    if not self._in_view(t):
                        continue
                    x = self._x(t)
                    self.create_line(x, 14, x, 30, fill=COLORS["flag"], width=1, dash=(2, 2))
                    self.create_line(x, y + 1, x, y + FLAG_H - 1, fill=COLORS["flag"], width=2)
                    self.create_polygon(x, y + 1, x + 8, y + 4, x, y + 7,
                                        fill=COLORS["flag"], outline=COLORS["flag"])
            for i in order:
                s, e = self.sections[i]
                v0, v1 = self._span()
                if e < v0 or s > v1:
                    continue
                sel = i == self.selected
                xs, xe = self._clamp_x(self._x(s)), self._clamp_x(self._x(e))
                self.create_rectangle(xs, LANE_TOP, max(xe, xs + 2),
                                      LANE_TOP + 12, width=2 if sel else 1, outline="#7a4a00",
                                      fill=COLORS["section_selected" if sel else "section"])
            xs, xe = self._x(self.start), self._x(self.end)
            if xe >= MARGIN and xs <= w - MARGIN:
                self.create_rectangle(self._clamp_x(xs), 14, self._clamp_x(xe), 30,
                                      fill=theme.colors["range"], width=0)
            for x, color, sign in ((xs, COLORS["start"], 1), (xe, COLORS["end"], -1)):
                if not MARGIN - 1 <= x <= w - MARGIN + 1:
                    continue  # zoomed in, and this marker is out of view
                self.create_line(x, 6, x, 38, fill=color, width=2)
                # a flag pointing into the loop, easy to grab
                self.create_polygon(x, 30, x, 42, x + 9 * sign, 36, fill=color, outline=color)
                self.create_polygon(x, 2, x, 14, x + 9 * sign, 8, fill=color, outline=color)
            if self.view:  # which part of the whole video is in view
                full = w - 2 * MARGIN
                a = MARGIN + self.view[0] / self.duration * full
                b = MARGIN + self.view[1] / self.duration * full
                self.create_rectangle(MARGIN, 43, w - MARGIN, 45, fill=theme.colors["track"], width=0)
                self.create_rectangle(a, 42, max(b, a + 3), 46, fill=theme.colors["playhead"], width=0)
        self._draw_playhead()

    def _draw_playhead(self):
        self.delete("playhead")
        if not self.duration or not self._in_view(self.position):
            return
        x = self._x(self.position)
        self.create_line(x, 10, x, 34, fill=theme.colors["playhead"], width=2, tags="playhead")
        self.create_oval(x - 5, 17, x + 5, 27, fill="white", outline=theme.colors["playhead"],
                         width=2, tags="playhead")

    # ------------------------------------------------------------- zoom
    def _wheel(self, event):
        if not self.duration or self.dragging:
            return "break"
        up = event.num == 4 or getattr(event, "delta", 0) > 0
        v0, v1 = self._span()
        n = v1 - v0
        if event.state & SHIFT:  # scroll along
            if self.view:
                shift = n * 0.2 * (-1 if up else 1)
                v0 = min(max(0.0, v0 + shift), self.duration - n)
                self.view = (v0, v0 + n)
        else:  # zoom in or out around the mouse
            t = self._t(event.x)
            new = n / ZOOM_STEP if up else n * ZOOM_STEP
            new = min(self.duration, max(min(ZOOM_MIN_SECONDS, self.duration), new))
            if new >= self.duration * 0.999:
                self.view = None
            else:
                a = min(max(0.0, t - (t - v0) * new / n), self.duration - new)
                self.view = (a, a + new)
        self._tip(None)
        self.on_hover(None, None)
        self.redraw()
        return "break"

    # ------------------------------------------------------------- mouse
    def _tip(self, text, x=0):
        if self.flag_tip:
            self.flag_tip.destroy()
            self.flag_tip = None
        if text:
            self.flag_tip = tip = tk.Toplevel(self)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{self.winfo_rootx() + int(x) + 8}"
                            f"+{self.winfo_rooty() + self.winfo_height() + 2}")
            tk.Label(tip, text=text, background=theme.colors["tip"],
                     foreground=theme.colors["tip_fg"], relief="solid", borderwidth=1,
                     padx=6, pady=2, wraplength=360, justify="left").pack()

    def _hover(self, event):
        over_track = self.dragging is None and self.duration and event.y < LANE_TOP - 2
        self.on_hover(self._t(event.x) if over_track else None, event.x)
        if self.dragging is None and self._in_flags(event.y):
            i = self._flag_at(event.x)
            self.config(cursor="hand2" if i is not None else "")
            if i is None:
                self._tip(None)
            elif self.flag_tip is None or getattr(self.flag_tip, "index", None) != i:
                t, text = self.flags[i]
                self._tip(f"{format_time(t)}  {text}" if text else format_time(t),
                          self._x(t))
                self.flag_tip.index = i
            return
        self._tip(None)
        if self.dragging is None:
            if self.on_section and self.flag_top > event.y >= LANE_TOP - 2:
                cursor = "hand2" if self._section_at(event.x) is not None else ""
            else:
                cursor = "sb_h_double_arrow" if self._marker_at(event.x) else ""
            self.config(cursor=cursor)

    def _press(self, event):
        self.on_hover(None, None)
        if not self.duration:
            return
        if self._in_flags(event.y):
            i = self._flag_at(event.x)
            if i is not None:
                self._tip(None)
                self.on_flag(i)
            return
        if self.on_section and event.y >= LANE_TOP - 2:
            self.on_section(self._section_at(event.x))
            return
        self.dragging = self._marker_at(event.x) or "seek"
        self._motion(event)

    def _motion(self, event):
        if not self.dragging:
            return
        t = self._t(event.x)
        if self.dragging == "seek":
            self.on_seek(t)
        else:
            self.on_marker(self.dragging, t, False)

    def _release(self, event):
        which, self.dragging = self.dragging, None
        if which == "seek":
            self.on_seek_end()
        elif which:
            self.on_marker(which, self._t(event.x), True)
