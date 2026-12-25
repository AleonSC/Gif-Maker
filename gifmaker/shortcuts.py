"""The Keyboard shortcuts window (? or the ? button): every key, in one place."""

import os
import tkinter as tk
from tkinter import ttk

from . import sort_keys
from . import theme

LIBRARY = (
    ("Arrow keys", "Go to another file"),
    ("Enter", "Open it in the editor"),
    ("Backspace", "Go up a folder"),
    ("Ctrl+click", "Select one more file"),
    ("Shift+click, Shift+arrows", "Select all the files up to there"),
    ("Ctrl+A", "Select every file"),
    ("S  /  U", "Mark as seen / unseen"),
    ("F2", "Rename"),
    ("Del", "Delete"),
    ("Ctrl+E", "Show in folder"),
    ("Ctrl+Z", "Put back what was last moved"),
    ("Ctrl+mouse wheel", "Bigger or smaller thumbnails"),
)
EDITOR = (
    ("Space", "Play or pause"),
    ("←  /  →", "Previous / next file"),
    ("Shift+←  /  Shift+→", "Back / forward one frame"),
    ("[  /  ]", "Start / end the clip here"),
    ("Home  /  End", "Go to the clip's start / end"),
    ("M  /  Shift+M", "Add a marker / list them"),
    ("Mouse wheel", "Zoom in on the picture or timeline"),
    ("F11", "Fullscreen"),
    ("F3", "Show or hide the folder's files"),
    ("F5", "Start or stop the slideshow"),
    ("Ctrl+R  /  Ctrl+Shift+R", "Turn a picture right / left"),
    ("Ctrl+S", "Apply the turning and cropping to it"),
    ("F2,  Del,  Ctrl+E,  Ctrl+Z", "As in the library"),
    ("Esc", "Back to the library"),
)
ANYWHERE = (
    ("Ctrl+O", "Open a file"),
    ("Ctrl+L", "Download a link"),
    ("Ctrl+V", "Download the link you copied"),
    ("?", "This list"),
)
MOST_SORT_KEYS = 10  # listed here


class ShortcutsWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.title("Keyboard shortcuts")
        self.transient(app.root)
        self.resizable(False, False)
        theme.style_window(self)
        box = ttk.Frame(self, padding=(18, 14))
        box.pack(fill="both", expand=True)
        sorting = [(sort_keys.label(key), f"Move to {os.path.basename(folder) or folder}")
                   for key, folder in sort_keys.ordered(app.sort_keys)]
        if len(sorting) > MOST_SORT_KEYS:
            sorting = sorting[:MOST_SORT_KEYS] + [("...", "The rest: Settings › Sort keys")]
        columns = ((("Library", LIBRARY),), (("Editor", EDITOR),),
                   (("Anywhere", ANYWHERE),
                    ("Sort keys", sorting or [("None yet", "Settings › Sort keys")])))
        for i, groups in enumerate(columns):
            column = ttk.Frame(box)
            column.grid(row=0, column=i, sticky="n", padx=(28 if i else 0, 0))
            row = 0
            for title, keys in groups:
                ttk.Label(column, text=title, style="Head.TLabel").grid(
                    row=row, column=0, columnspan=2, sticky="w", pady=(14 if row else 0, 6))
                row += 1
                for key, what in keys:
                    ttk.Label(column, text=key).grid(row=row, column=0, sticky="w", pady=2)
                    ttk.Label(column, text=what, style="Muted.TLabel").grid(
                        row=row, column=1, sticky="w", padx=(12, 0), pady=2)
                    row += 1
        for key in ("<Escape>", "<question>"):
            self.bind(key, lambda e: self.destroy())
        self.focus_set()
