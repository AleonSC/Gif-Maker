"""Hover hints for widgets."""

import tkinter as tk
from tkinter import font

from . import theme

_CHECK_MS = 250  # how often a shown hint checks the mouse is still over its widget
_WRAP = 60  # characters (about) in a line of a hint


def hint_window(widget, text, spot):
    """A small window with text (long ones wrap) by spot, (x, y, width, height) on the
    screen: under it, or over or beside it if that would go off the monitor."""
    from .screen_recorder import cursor_monitor  # (here: it imports this module)

    tip = tk.Toplevel(widget)
    tip.wm_overrideredirect(True)
    label = tk.Label(tip, text=text, background=theme.colors["tip"],
                     foreground=theme.colors["tip_fg"], relief="solid", borderwidth=1,
                     padx=6, pady=2, justify="left")
    label.config(wraplength=_WRAP * font.Font(root=widget, font=label.cget("font")).measure("0"))
    label.pack()
    w, h = label.winfo_reqwidth(), label.winfo_reqheight()
    left, top, sw, sh = cursor_monitor(widget.winfo_toplevel())
    right, bottom = left + sw, top + sh
    x, y, spot_w, spot_h = spot
    if y + spot_h + 4 + h <= bottom:
        y += spot_h + 4
    elif y - 4 - h >= top:
        y -= h + 4
    else:  # something as tall as the screen: beside it, level with the mouse
        x = x + spot_w + 4 if x + spot_w + 4 + w <= right else x - w - 4
        y = min(widget.winfo_pointery(), bottom - h)
    tip.wm_geometry(f"+{max(left, min(x, right - w))}+{max(top, y)}")
    return tip


class Tooltip:
    """Shows a small hint next to a widget while the mouse is over it.

    text can be a string or a function returning one (worked out on hover).
    Only one hint shows at a time, and a hint closes itself once the mouse is no
    longer over its widget, even if Tk never sends the <Leave> (which happens).
    """

    _shown = None  # the Tooltip whose hint is up

    def __init__(self, widget, text):
        self.widget, self.text, self.tip, self.check_job = widget, text, None, None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Unmap>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _show(self, _event):
        if Tooltip._shown is not None:
            Tooltip._shown._hide()
        w = self.widget
        try:
            self.tip = hint_window(w, self.text() if callable(self.text) else self.text, (
                w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()))
        except tk.TclError:
            return
        Tooltip._shown = self
        self.check_job = self.widget.after(_CHECK_MS, self._check)

    def _pointer_over(self):
        try:
            w = self.widget.winfo_containing(*self.widget.winfo_pointerxy())
        except (tk.TclError, KeyError):
            return False
        while w is not None:
            if w is self.widget:
                return True
            w = w.master
        return False

    def _check(self):
        self.check_job = None
        if self.tip is None:
            return
        if self._pointer_over():
            self.check_job = self.widget.after(_CHECK_MS, self._check)
        else:
            self._hide()

    def _hide(self, _event=None):
        if self.check_job:
            try:
                self.widget.after_cancel(self.check_job)
            except tk.TclError:
                pass
            self.check_job = None
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None
        if Tooltip._shown is self:
            Tooltip._shown = None
