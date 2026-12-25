"""The list of a video's markers: browse them, jump to one, rename or delete it.

Used by the main editor and Timeline edit. The owner gives:
  path()      the video whose markers to show (None: nothing open)
  position()  the playhead's time, for adding a marker
  seek(t)     jump the playhead to t
  changed()   the markers changed (redraw the timeline's flags)
"""

import os
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from . import ffmpeg_tools as ff
from . import markers
from . import theme
from . import windows
from .tooltip import Tooltip


def ask_and_add(parent, path, t, changed):
    """Ask for the marker's note and add it at t. Returns True if added."""
    if not path:
        return False
    text = simpledialog.askstring("Add marker", f"Note for the marker at {ff.format_time(t)}:",
                                  parent=parent)
    if text is None:
        return False
    markers.add(path, t, text.strip())
    changed()
    return True


class MarkersWindow(tk.Toplevel):
    def __init__(self, master, path, position, seek, changed):
        super().__init__(master)
        self.get_path, self.get_position, self.seek, self.changed = path, position, seek, changed
        self.title("Markers")
        self.geometry("540x420")
        self.minsize(500, 240)
        windows.remember(self, "markers")
        theme.style_window(self)
        self.transient(master.winfo_toplevel())
        self.shown_path = None
        self.marks = []

        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)
        self.name_label = ttk.Label(main, style="Muted.TLabel")
        self.name_label.pack(fill="x", pady=(0, 6))
        box = ttk.Frame(main)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("time", "note"), show="headings",
                                 selectmode="browse")
        self.tree.heading("time", text="Time")
        self.tree.heading("note", text="Note")
        self.tree.column("time", width=90, stretch=False, anchor="w")
        self.tree.column("note", width=280, stretch=True, anchor="w")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.config(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.go())
        self.tree.bind("<Double-Button-1>", lambda e: self.rename())
        self.tree.bind("<F2>", lambda e: self.rename())
        self.tree.bind("<Delete>", lambda e: self.delete())

        buttons = ttk.Frame(main)
        buttons.pack(fill="x", pady=(8, 0))
        self.add_btn = ttk.Button(buttons, text="+ Add at playhead", command=self.add)
        self.add_btn.pack(side="left")
        Tooltip(self.add_btn, "Add a marker with a note where the playhead is  (M)")
        self.rename_btn = ttk.Button(buttons, text="Edit note", command=self.rename)
        self.rename_btn.pack(side="left", padx=(4, 0))
        Tooltip(self.rename_btn, "Change the chosen marker's note  (F2 or double-click)")
        self.move_btn = ttk.Button(buttons, text="Move here", command=self.move_here)
        self.move_btn.pack(side="left", padx=(4, 0))
        Tooltip(self.move_btn, "Move the chosen marker to the playhead")
        self.delete_btn = ttk.Button(buttons, text="Delete", command=self.delete)
        self.delete_btn.pack(side="left", padx=(4, 0))
        Tooltip(self.delete_btn, "Delete the chosen marker  (Delete key)")
        ttk.Label(main, style="Muted.TLabel", wraplength=500, justify="left",
                  text="Click a marker to jump to it. Markers are kept with the video, "
                       "so they're back whenever you open it.").pack(fill="x", pady=(8, 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self.reload()

    # ------------------------------------------------------------ list
    def reload(self, select_time=None):
        """Show the markers of the owner's current video."""
        if not self.winfo_exists():
            return
        path = self.get_path()
        self.shown_path = path
        self.marks = markers.get(path) if path else []
        if path:
            n = len(self.marks)
            self.name_label.config(text=f"{os.path.basename(path)}  ·  "
                                        f"{n} marker{'s' * (n != 1)}")
        else:
            self.name_label.config(text="No video open")
        self.tree.delete(*self.tree.get_children())
        pick = None
        for i, (t, text) in enumerate(self.marks):
            self.tree.insert("", "end", iid=str(i), values=(ff.format_time(t), text))
            if select_time is not None and abs(t - select_time) < 1e-3 and pick is None:
                pick = str(i)
        if pick is not None:
            self._quiet_select(pick)
        state = "normal" if path else "disabled"
        self.add_btn.config(state=state)

    def _quiet_select(self, iid):
        """Select a row without jumping to it."""
        self.tree.unbind("<<TreeviewSelect>>")
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.after_idle(lambda: self.tree.bind("<<TreeviewSelect>>", lambda e: self.go()))

    def _chosen(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _store(self, select_time=None):
        markers.put(self.shown_path, self.marks)
        self.changed()
        self.reload(select_time)

    # --------------------------------------------------------- actions
    def go(self):
        i = self._chosen()
        if i is not None and i < len(self.marks):
            self.seek(self.marks[i][0])

    def add(self):
        path = self.get_path()
        if not path:
            return
        if path != self.shown_path:
            self.reload()
        t = self.get_position()
        if ask_and_add(self, path, t, self.changed):
            self.reload(t)

    def rename(self):
        i = self._chosen()
        if i is None:
            return
        t, old = self.marks[i]
        text = simpledialog.askstring("Edit note", f"Note for the marker at {ff.format_time(t)}:",
                                      initialvalue=old, parent=self)
        if text is not None:
            self.marks[i] = (t, text.strip())
            self._store(t)

    def move_here(self):
        i = self._chosen()
        if i is None:
            return
        t = self.get_position()
        self.marks[i] = (t, self.marks[i][1])
        self._store(t)

    def delete(self):
        i = self._chosen()
        if i is None:
            return
        t, text = self.marks[i]
        if not messagebox.askyesno("Delete marker", f"Delete the marker at {ff.format_time(t)}"
                                   + (f" (“{text}”)?" if text else "?"), parent=self):
            return
        del self.marks[i]
        self._store()
