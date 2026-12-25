"""The library's row of subfolders: the folders inside the one shown, to step into."""

import os
from tkinter import ttk

from .tooltip import Tooltip

MAX_NAME = 26  # characters of a folder's name shown
MAX_BUTTONS = 30  # more than ever fit on a line; the rest go straight in the menu


def shorten(name, most=MAX_NAME):
    """name with its middle left out if it's long (names often differ only at the end)."""
    if len(name) <= most:
        return name
    end = most // 3
    return name[:most - end - 1].rstrip() + "…" + name[-end:].lstrip()


class FolderRow(ttk.Frame):
    """As many of the folders as fit on one line, and the others in a menu at its end.
    on_open(folder) is called when one is clicked; make_menu(parent) makes the menu."""

    def __init__(self, master, on_open, make_menu):
        super().__init__(master)
        self.on_open = on_open
        self.folders = []
        self.buttons = []
        self.label = ttk.Label(self, text="Folders", style="Muted.TLabel")
        self.label.pack(side="left", padx=(0, 6))
        self.more = ttk.Menubutton(self)
        self.menu = make_menu(self.more)
        self.more.config(menu=self.menu)
        self.fitted = None  # (width, folders) the buttons were last fitted for
        self.bind("<Configure>", lambda e: self._fit())

    def show(self, folders):
        if folders == self.folders:
            return
        self.folders = list(folders)
        for button in self.buttons:
            button.destroy()
        self.buttons = []
        for folder in self.folders[:MAX_BUTTONS]:
            button = ttk.Button(self, text=shorten(os.path.basename(folder)), style="Toolbutton",
                                command=lambda f=folder: self.on_open(f))
            Tooltip(button, f"Show {folder}")
            self.buttons.append(button)
        self.fitted = None
        self.after_idle(self._fit)

    def _fit(self):
        width = self.winfo_width()
        if width <= 1 or self.fitted == (width, self.folders):
            return
        self.fitted = (width, self.folders)
        self.more.config(text=f"{len(self.folders)} more")  # (as wide as it can get)
        room = width - self.label.winfo_reqwidth() - 6
        widths = [b.winfo_reqwidth() + 2 for b in self.buttons]
        count = len(widths)
        if count < len(self.folders) or sum(widths) > room:
            room -= self.more.winfo_reqwidth() + 4
            while count and sum(widths[:count]) > room:
                count -= 1
        for i, button in enumerate(self.buttons):
            button.pack_forget()
            if i < count:
                button.pack(side="left", padx=(0, 2))
        self.more.pack_forget()
        rest = self.folders[count:]
        if rest:
            self.menu.delete(0, "end")
            for folder in rest:
                self.menu.add_command(label=os.path.basename(folder),
                                      command=lambda f=folder: self.on_open(f))
            self.more.config(text=f"{len(rest)} more")
            self.more.pack(side="left", padx=(4, 0))
