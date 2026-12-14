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
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._motion)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: (self._tip(None), self.on_hover(None, None)))

    # ------------------------------------------------------------ public
    def set_duration(self, duration):
        self.duration = max(0.0, duration)
        self.redraw()

    def set_position(self, t):
        self.position = t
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
    def _x(self, t):
        w = self.winfo_width() - 2 * MARGIN
        return MARGIN + (t / self.duration * w if self.duration else 0)

    def _t(self, x):
        w = max(1, self.winfo_width() - 2 * MARGIN)
        return min(self.duration, max(0.0, (x - MARGIN) / w * self.duration))

    def _section_at(self, x):
        t = self._t(x)
        hits = [i for i, (s, e) in enumerate(self.sections) if s <= t <= e]
        # Overlapping sections: prefer the shortest, so small ones stay clickable.
        return min(hits, key=lambda i: self.sections[i][1] - self.sections[i][0]) if hits else None

    def _flag_at(self, x):
        if not self.duration or not self.flags:
            return None
        best = min(range(len(self.flags)), key=lambda i: abs(self._x(self.flags[i][0]) - x))
        return best if abs(self._x(self.flags[best][0]) - x) <= GRAB else None

    def _in_flags(self, y):
        return self.on_flag is not None and y >= self.flag_top - 1

    def _marker_at(self, x):
        if not self.duration:
            return None
        ds, de = abs(x - self._x(self.start)), abs(x - self._x(self.end))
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
                    x = self._x(t)
                    self.create_line(x, 14, x, 30, fill=COLORS["flag"], width=1, dash=(2, 2))
                    self.create_line(x, y + 1, x, y + FLAG_H - 1, fill=COLORS["flag"], width=2)
                    self.create_polygon(x, y + 1, x + 8, y + 4, x, y + 7,
                                        fill=COLORS["flag"], outline=COLORS["flag"])
            for i in order:
                s, e = self.sections[i]
                sel = i == self.selected
                self.create_rectangle(self._x(s), LANE_TOP, max(self._x(e), self._x(s) + 2),
                                      LANE_TOP + 12, width=2 if sel else 1, outline="#7a4a00",
                                      fill=COLORS["section_selected" if sel else "section"])
            xs, xe = self._x(self.start), self._x(self.end)
            self.create_rectangle(xs, 14, xe, 30, fill=theme.colors["range"], width=0)
            for x, color, sign in ((xs, COLORS["start"], 1), (xe, COLORS["end"], -1)):
                self.create_line(x, 6, x, 38, fill=color, width=2)
                # a flag pointing into the loop, easy to grab
                self.create_polygon(x, 30, x, 42, x + 9 * sign, 36, fill=color, outline=color)
                self.create_polygon(x, 2, x, 14, x + 9 * sign, 8, fill=color, outline=color)
        self._draw_playhead()

    def _draw_playhead(self):
        self.delete("playhead")
        if not self.duration:
            return
        x = self._x(self.position)
        self.create_line(x, 10, x, 34, fill=theme.colors["playhead"], width=2, tags="playhead")
        self.create_oval(x - 5, 17, x + 5, 27, fill="white", outline=theme.colors["playhead"],
                         width=2, tags="playhead")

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
