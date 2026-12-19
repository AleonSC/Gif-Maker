"""Hover hints for widgets."""

import tkinter as tk

from . import theme

_CHECK_MS = 250  # how often a shown hint checks the mouse is still over its widget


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
        try:
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.tip = tk.Toplevel(self.widget)
        except tk.TclError:
            return
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        text = self.text() if callable(self.text) else self.text
        tk.Label(self.tip, text=text, background=theme.colors["tip"],
                 foreground=theme.colors["tip_fg"], relief="solid",
                 borderwidth=1, padx=6, pady=2).pack()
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
