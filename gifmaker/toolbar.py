"""Toolbars in labelled groups, the same in every tool window: each group has a small
heading over its buttons, and a thin line between groups."""

from tkinter import ttk


def group(bar, title, side="left"):
    """A group on bar, headed title; put its buttons in the frame this returns
    (packed side by side)."""
    count = getattr(bar, "_groups", {}).get(side, 0)
    bar._groups = {**getattr(bar, "_groups", {}), side: count + 1}
    if count:  # a line between this group and the one before it on this side
        ttk.Separator(bar, orient="vertical").pack(side=side, fill="y", padx=10, pady=2)
    box = ttk.Frame(bar)
    box.pack(side=side, fill="y")
    ttk.Label(box, text=title, style="Muted.TLabel").pack(anchor="w")
    inner = ttk.Frame(box)
    inner.pack(anchor="w", pady=(2, 0))
    return inner


def add(frame, widget, gap=4):
    """Pack widget into a group made by group(), with a small gap before it. Buttons
    are made only as wide as their text needs."""
    if isinstance(widget, ttk.Button) and not str(widget.cget("width")):
        widget.config(width=max(3, len(str(widget.cget("text")))))
    widget.pack(side="left", padx=(gap if frame.winfo_children()[0] is not widget else 0, 0))
    return widget


class Flow(ttk.Frame):
    """Groups of controls side by side, carrying on on another line when there isn't room
    for them all, so none is ever cut off. The last group keeps to the right."""

    GAP = 14  # between groups
    LINE_GAP = 4

    def __init__(self, master):
        super().__init__(master)
        self.groups = []
        self.bind("<Configure>", lambda e: self._arrange())

    def group(self):
        """A frame for the next group's controls."""
        box = ttk.Frame(self)
        box.bind("<Configure>", lambda e: self._arrange())  # it needs more room, or less
        self.groups.append(box)
        return box

    def widest(self):
        """The room the bar can't do without."""
        return max((g.winfo_reqwidth() for g in self.groups), default=0)

    def _arrange(self):
        room = self.winfo_width()
        if room <= 1:
            return  # not on screen yet
        lines, used = [], 0
        for g in self.groups:
            w = g.winfo_reqwidth()
            if not lines or used + self.GAP + w > room:
                lines.append([])
                used = -self.GAP
            lines[-1].append(g)
            used += self.GAP + w
        y = 0
        for line in lines:
            x, h = 0, max(g.winfo_reqheight() for g in line)
            for g in line:
                w = g.winfo_reqwidth()
                if g is self.groups[-1]:
                    x = max(x, room - w)
                g.place(x=x, y=y + (h - g.winfo_reqheight()) // 2)
                x += w + self.GAP
            y += h + self.LINE_GAP
        self.config(height=max(1, y - self.LINE_GAP))
