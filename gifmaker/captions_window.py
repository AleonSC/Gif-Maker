"""The list of a video's captions: search them, jump to one, fix its words or delete it.

The owner gives path() (the video), seek(t) and changed() (the captions changed).
"""

import os
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from . import captions
from . import ffmpeg_tools as ff
from . import theme
from . import windows
from .tooltip import Tooltip


class CaptionsWindow(tk.Toplevel):
    def __init__(self, master, path, seek, changed):
        super().__init__(master)
        self.get_path, self.seek, self.changed = path, seek, changed
        self.title("Captions")
        self.geometry("640x520")
        self.minsize(480, 300)
        windows.remember(self, "captions")
        theme.style_window(self)
        self.transient(master.winfo_toplevel())
        self.shown_path = None
        self.segments = []
        self.following = None  # the row showing the caption that's playing

        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)
        top = ttk.Frame(main)
        top.pack(fill="x", pady=(0, 6))
        self.name_label = ttk.Label(top, style="Muted.TLabel", width=1)
        self.name_label.pack(side="left", fill="x", expand=True)
        ttk.Label(top, text="Find").pack(side="left", padx=(8, 4))
        self.search = tk.StringVar()
        entry = ttk.Entry(top, textvariable=self.search, width=22)
        entry.pack(side="left")
        Tooltip(entry, "Show only the captions with these words in them")
        self.search.trace_add("write", lambda *_: self._fill())

        box = ttk.Frame(main)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("start", "end", "text"), show="headings",
                                 selectmode="browse")
        for col, title, width, stretch in (("start", "Start", 90, False),
                                           ("end", "End", 90, False),
                                           ("text", "Words", 400, True)):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=stretch, anchor="w")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.config(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<ButtonRelease-1>", lambda e: self.go())
        self.tree.bind("<Return>", lambda e: self.go())
        self.tree.bind("<Double-Button-1>", lambda e: self.edit())
        self.tree.bind("<F2>", lambda e: self.edit())
        self.tree.bind("<Delete>", lambda e: self.delete())

        buttons = ttk.Frame(main)
        buttons.pack(fill="x", pady=(8, 0))
        b = ttk.Button(buttons, text="Edit words", command=self.edit)
        b.pack(side="left")
        Tooltip(b, "Fix the chosen caption's words  (F2 or double-click)")
        b = ttk.Button(buttons, text="Delete", command=self.delete)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "Delete the chosen caption  (Delete key)")
        self.follow = tk.BooleanVar(value=True)
        b = ttk.Checkbutton(buttons, text="Follow the video", variable=self.follow)
        b.pack(side="left", padx=(12, 0))
        Tooltip(b, "Pick out the caption that's showing as the video plays")
        ttk.Label(main, style="Muted.TLabel", wraplength=600, justify="left",
                  text="Click a caption to jump to it. Captions are kept with the video, so "
                       "they're back whenever you open it.").pack(fill="x", pady=(8, 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self.reload()

    def reload(self):
        if not self.winfo_exists():
            return
        path = self.get_path()
        self.shown_path = path
        self.segments = captions.get(path) if path else []
        if path:
            n = len(self.segments)
            self.name_label.config(text=f"{os.path.basename(path)}  ·  {n} caption"
                                        f"{'s' * (n != 1)}")
        else:
            self.name_label.config(text="No video open")
        self._fill()

    def _fill(self):
        self.tree.delete(*self.tree.get_children())
        self.following = None
        words = self.search.get().lower().split()
        for i, (s, e, text) in enumerate(self.segments):
            if all(w in text.lower() for w in words):
                self.tree.insert("", "end", iid=str(i),
                                 values=(ff.format_time(s), ff.format_time(e), text))

    def show_time(self, t):
        """The video is at t: pick out its caption (if following)."""
        if not self.follow.get() or not self.segments or self.search.get().strip():
            return
        i = captions.index_at(self.segments, t)
        if i is None:
            return
        iid = str(i)
        if iid != self.following and self.tree.exists(iid):
            self.following = iid
            self.tree.selection_set(iid)
            self.tree.see(iid)

    def _chosen(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _store(self):
        captions.put(self.shown_path, self.segments)
        self.changed()
        top = self.tree.yview()[0]
        sel = self.tree.selection()
        self.reload()
        self.tree.yview_moveto(top)
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])

    def go(self):
        i = self._chosen()
        if i is not None and i < len(self.segments):
            self.following = str(i)
            self.seek(self.segments[i][0] + 0.01)

    def edit(self):
        i = self._chosen()
        if i is None:
            return
        s, e, old = self.segments[i]
        text = simpledialog.askstring("Edit caption",
                                      f"Words shown from {ff.format_time(s)} to "
                                      f"{ff.format_time(e)}:", initialvalue=old, parent=self)
        if text is not None and text.strip():
            self.segments[i] = (s, e, text.strip())
            self._store()

    def delete(self):
        i = self._chosen()
        if i is None:
            return
        s, _, text = self.segments[i]
        if messagebox.askyesno("Delete caption", f"Delete the caption at {ff.format_time(s)} "
                               f"(“{text[:60]}”)?", parent=self):
            del self.segments[i]
            self._store()
