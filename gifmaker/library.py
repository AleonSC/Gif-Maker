"""The library: GifMaker's home screen. A folder's videos and pictures as a grid,
with filters (seen / unseen, videos / pictures), search and sorting, and the folders
inside it to step into. Several files can be selected, and are then acted on together.

On the left: recent folders, the sort-key folders (click one, or press its key, to
move the selected files there) and the tools. On the right: the selected file playing
silently, with its actions. Double-click (or Enter) opens a file in the editor.
"""

import os
import threading
import tkinter as tk
from tkinter import filedialog, font, simpledialog, ttk

from . import ffmpeg_tools as ff
from . import files
from . import seen
from . import sort_keys
from . import theme
from . import toolbar
from . import ui_thread
from .file_browser import FileBrowser
from .folder_row import FolderRow, shorten
from .player import Player
from .tooltip import Tooltip

SIDEBAR_W = 210
PANEL_W = 320  # the right panel's starting width; drag its left edge to change it
PANEL_MIN_W = 260
PREVIEW_H = 180
MAX_FPS = 30
RECENT = 6  # recent folders remembered
SORTS = ("Name", "Newest first", "Oldest first", "Largest first")


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def default_folder():
    home = os.path.expanduser("~")
    for name in ("Videos", "Pictures"):
        if os.path.isdir(os.path.join(home, name)):
            return os.path.join(home, name)
    return home


def _human_size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


class Preview(tk.Canvas):
    """The selected file, small: a picture, or a video playing silently on a loop."""

    def __init__(self, master, app):
        super().__init__(master, height=PREVIEW_H, bg="#111", highlightthickness=0)
        self.app = app
        self.path = None
        self.info = None
        self.token = 0
        self.photo = None
        self.player = Player(self, app.ffmpeg, self._on_frame, self._on_end)
        self.img = self.create_image(0, 0, anchor="center")
        self.text = self.create_text(0, 0, fill="#888", anchor="center")
        self.bind("<Configure>", lambda e: self._resized())
        self.resize_job = None

    def show(self, path, on_info=None):
        self.stop()
        self.path = path
        self.info = None
        self.photo = None
        self.itemconfig(self.img, image="")
        self.itemconfig(self.text, text="" if path else "Nothing selected")
        if not path:
            return
        token = self.token

        def work():
            try:
                info = ff.probe(self.app.ffmpeg, path)
            except Exception:  # noqa: BLE001 - can't show it: say so
                info = None
            ui_thread.call(lambda: self._probed(token, info, on_info))

        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        self.player.stop()
        self.token += 1

    def _probed(self, token, info, on_info):
        if token != self.token:
            return
        self.info = info
        if on_info:
            on_info(info)
        if info is None:
            self.itemconfig(self.text, text="Can't show this file")
            return
        self._start()

    def _size(self):
        return max(2, self.winfo_width()), max(2, self.winfo_height())

    def _start(self):
        info, path = self.info, self.path
        if not info or not path or not self.winfo_viewable():
            return
        w, h = ff.fit_size(info.width, info.height, *self._size(), upscale=True)
        if info.duration > 0 and not ff.is_image(path):
            self.player.muted = True
            self.player.start(path, 0.0, (w, h), min(info.fps or 25.0, MAX_FPS))
            return
        token = self.token

        def work():
            data = ff.grab_frame(self.app.ffmpeg, path, 0.0, w, h)
            ui_thread.call(lambda: token == self.token and data and self._on_frame(0, data))

        threading.Thread(target=work, daemon=True).start()

    def _on_frame(self, _t, data):
        try:
            self.photo = tk.PhotoImage(master=self, data=data, format="ppm")
        except tk.TclError:
            return
        self.itemconfig(self.img, image=self.photo)

    def _on_end(self):
        token = self.token
        self.after(10, lambda: token == self.token and self._start())  # loop

    def _resized(self):
        w, h = self._size()
        self.coords(self.img, w // 2, h // 2)
        self.coords(self.text, w // 2, h // 2)
        if self.resize_job:
            self.after_cancel(self.resize_job)
        self.resize_job = self.after(200, self._restart)

    def _restart(self):
        self.resize_job = None
        if self.info and self.path:
            self.player.stop()
            self.token += 1
            self._start()


class LibraryView(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.folder = None
        self.listed = []  # every file in the folder (natural order)
        self.paths = []  # what's shown: filtered, searched and sorted
        self.selected = None  # the file shown on the right (with several, the last clicked)
        self.count = 0  # how many are selected
        self.just_seen = set()  # marked by a click: kept in the Unseen list for now
        self.stats = {}  # path -> os.stat_result, for sorting by date or size
        self.mark_filter = tk.StringVar(value="all")
        self.kind_filter = tk.StringVar(value="all")
        self.sort = tk.StringVar(value=theme.load_setting("library_sort", SORTS[0]))
        self.search = tk.StringVar()
        self.auto_seen = tk.BooleanVar(value=bool(theme.load_setting("library_auto_seen", False)))
        self.auto_seen.trace_add("write", lambda *_: theme.save_setting(
            "library_auto_seen", self.auto_seen.get()))
        self.search_job = None
        self.small = font.nametofont("TkDefaultFont").copy()
        self.small.configure(size=max(7, self.small.cget("size") - 1), weight="bold")
        self.bold = font.nametofont("TkDefaultFont").copy()
        self.bold.configure(weight="bold")
        self.big_bold = font.nametofont("TkDefaultFont").copy()
        self.big_bold.configure(weight="bold", size=self.big_bold.cget("size") + 2)
        self._build()
        theme.on_change(self._recolor)
        self.mark_filter.trace_add("write", lambda *_: self.just_seen.clear())
        for var in (self.mark_filter, self.kind_filter):
            var.trace_add("write", lambda *_: self.refilter())
        self.sort.trace_add("write", lambda *_: self._sort_changed())
        self.search.trace_add("write", lambda *_: self._search_soon())

    # ------------------------------------------------------------ layout
    def _build(self):
        head = ttk.Frame(self, padding=(12, 8))
        head.pack(side="top", fill="x")
        keys = ttk.Button(head, text="?", width=3, command=self.app.open_shortcuts)
        keys.pack(side="right", padx=(4, 0))
        Tooltip(keys, "Keyboard shortcuts  (?)")
        settings = ttk.Button(head, text="Settings", command=self.app.open_settings)
        settings.pack(side="right")
        Tooltip(settings, "Dark mode, autoplay, slideshow, sort keys, recording, downloads "
                          "and updates")
        ttk.Label(head, text="GifMaker", font=self.big_bold).pack(side="left")
        self.crumbs = ttk.Frame(head)  # where the folder is: click a part to go there
        self.crumbs.pack(side="left", padx=(16, 16))
        ttk.Label(head, text="Search").pack(side="left", padx=(0, 6))
        search = self.search_entry = ttk.Entry(head, textvariable=self.search, width=34)
        search.pack(side="left")
        Tooltip(search, "Find files in this folder by name")
        search.bind("<Escape>", lambda e: (self.search.set(""), self.browser.canvas.focus_set()))
        search.bind("<Return>", lambda e: self.browser.canvas.focus_set())
        ttk.Separator(self, orient="horizontal").pack(side="top", fill="x")

        status = ttk.Frame(self, padding=(12, 4))
        status.pack(side="bottom", fill="x")
        ttk.Label(status, textvariable=self.app.status, style="Muted.TLabel",
                  width=1).pack(side="left", fill="x", expand=True)
        self.update_btn = ttk.Button(status, command=self.app.install_update)
        self.count_label = ttk.Label(status, style="Muted.TLabel")
        self.count_label.pack(side="right")
        self.cancel_btn = ttk.Button(status, text="Cancel", command=self.app.cancel)
        self.progress = ttk.Progressbar(status, maximum=1.0, length=160,
                                        variable=self.app.save_progress)
        ttk.Separator(self, orient="horizontal").pack(side="bottom", fill="x")

        body = ttk.Frame(self)
        body.pack(side="top", fill="both", expand=True)
        self.sidebar = tk.Frame(body, width=SIDEBAR_W, bd=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        ttk.Separator(body, orient="vertical").pack(side="left", fill="y")
        self.body = body
        self.panel_w = int(theme.load_setting("library_panel_w", PANEL_W) or PANEL_W)
        self.panel = ttk.Frame(body, width=self.panel_w, padding=12)
        self.panel.pack(side="right", fill="y")
        self.panel.pack_propagate(False)
        # A handle on the panel's left edge: drag it to make the panel (and preview) wider.
        handle = self.handle = tk.Frame(body, width=7, cursor="sb_h_double_arrow", bd=0,
                                        bg=theme.colors["bg"])
        handle.pack(side="right", fill="y")
        ttk.Separator(handle, orient="vertical").place(relx=0.5, y=0, relheight=1)
        handle.bind("<B1-Motion>", self._drag_panel)
        handle.bind("<ButtonRelease-1>",
                    lambda e: theme.save_setting("library_panel_w", self.panel_w))
        Tooltip(handle, "Drag to resize the preview")
        main = ttk.Frame(body, padding=(12, 10, 6, 0))
        main.pack(side="left", fill="both", expand=True)

        bar = self.filter_bar = toolbar.Flow(main)
        bar.pack(fill="x", pady=(0, 8))
        g = bar.group()
        self.mark_buttons = {}
        for value, text in (("all", "All"), ("unseen", "Unseen"), ("seen", "Seen")):
            b = ttk.Radiobutton(g, text=text, value=value, variable=self.mark_filter,
                                style="Toolbutton")
            b.pack(side="left", padx=(0, 2))
            self.mark_buttons[value] = (b, text)
        g = bar.group()
        for value, text in (("all", "Videos & pictures"), ("videos", "Videos"),
                            ("pictures", "Pictures")):
            ttk.Radiobutton(g, text=text, value=value, variable=self.kind_filter,
                            style="Toolbutton").pack(side="left", padx=(0, 2))
        auto = ttk.Checkbutton(bar.group(), text="Mark seen on click", variable=self.auto_seen,
                               style="Toolbutton")
        auto.pack(side="left")
        Tooltip(auto, "While this is on, every file you click on (or arrow to) is marked as "
                      "seen. Files you marked as unseen yourself stay unseen.")
        g = bar.group()
        ttk.Label(g, text="Sort").pack(side="left", padx=(0, 4))
        ttk.Combobox(g, textvariable=self.sort, values=SORTS, state="readonly",
                     width=13).pack(side="left")
        ttk.Label(g, text="Size").pack(side="left", padx=(12, 4))
        size = ttk.Scale(g, from_=80, to=320, length=90,
                         command=lambda v: self.browser._size_changed())
        size.pack(side="left")
        Tooltip(size, "Thumbnail size (or Ctrl + mouse wheel over them)")

        self.browser = FileBrowser(main, self.app.ffmpeg, self._picked, None,
                                   on_look=self._look, on_activate=self.open_in_editor,
                                   head=False, empty_text="No videos or pictures here",
                                   several=True)
        self.folder_row = FolderRow(main, self.step_into, self.app._menu)
        self.browser.pack(fill="both", expand=True)
        size.configure(variable=self.browser.size)
        c = self.browser.canvas
        c.bind("<Delete>", lambda e: self._act(self.app.actions.delete))
        c.bind("<F2>", lambda e: self._act(self.rename))
        c.bind("<Control-e>", lambda e: self._act(self.app.actions.reveal))
        c.bind("<Control-z>", lambda e: self.app.actions.undo_move() or "break")
        c.bind("<BackSpace>", lambda e: self.go_up())
        c.bind("<Key>", self._key)

        self._build_panel()
        self._fill_sidebar()
        body.bind("<Configure>", lambda e: self._fit_panel())

    def _widest_panel(self):
        """As wide as the panel can be, keeping room for the files and their filters."""
        room = max(300, self.filter_bar.widest() + 30)
        return max(PANEL_MIN_W, self.body.winfo_width() - SIDEBAR_W - room)

    def _drag_panel(self, event):
        right = self.body.winfo_rootx() + self.body.winfo_width()
        self.panel_w = int(min(max(right - event.x_root, PANEL_MIN_W), self._widest_panel()))
        self._fit_panel()

    def _fit_panel(self):
        """Make the panel the width chosen, or what a smaller window has room for."""
        width = min(self.panel_w, self._widest_panel())
        self.panel.config(width=width)
        wrap = width - 30
        for label in (self.name_label, self.details, self.hint):
            label.config(wraplength=wrap)

    def _build_panel(self):
        # Everything under the preview is packed from the bottom up first, and the preview
        # last, so it takes whatever room is left: bigger panel, bigger preview, and the
        # buttons never get pushed out of sight.
        p = self.panel
        wrap = self.panel_w - 30
        self.hint = ttk.Label(p, style="Muted.TLabel", wraplength=wrap, justify="left",
                              text="Double-click to edit  ·  S / U to mark")
        self.hint.pack(side="bottom", anchor="w", fill="x")
        self.actions_box = tk.Frame(p, bd=0)
        self.actions_box.pack(side="bottom", fill="x")
        marks = ttk.Frame(p)
        marks.pack(side="bottom", fill="x", pady=(8, 8))
        self.open_btn = ttk.Button(p, text="Open in editor  (Enter)",
                                   command=lambda: self.open_in_editor(self.selected))
        self.open_btn.pack(side="bottom", fill="x", ipady=4)
        self.details = ttk.Label(p, style="Muted.TLabel", wraplength=wrap, justify="left")
        self.details.pack(side="bottom", anchor="w", fill="x", pady=(2, 10))
        self.name_label = ttk.Label(p, font=self.bold, wraplength=wrap, justify="left")
        self.name_label.pack(side="bottom", anchor="w", fill="x", pady=(10, 0))
        self.preview = Preview(p, self.app)
        self.preview.pack(side="top", fill="both", expand=True)
        self.preview.bind("<Double-Button-1>", lambda e: self.open_in_editor(self.selected))
        self.mark_btns = {}
        for state, label, key in ((seen.SEEN, "Seen", "S"), (seen.UNSEEN, "Unseen", "U")):
            b = tk.Button(marks, text=f"{label}  ({key})", relief="flat", bd=0, cursor="hand2",
                          command=lambda s=state: self._mark(s))
            b.pack(side="left", fill="x", expand=True, padx=(0, 4) if state == seen.SEEN else 0,
                   ipady=5)
            self.mark_btns[state] = b

    # ------------------------------------------------- sidebar and actions
    def _colors(self):
        c = theme.colors
        return (c.get("bg", "#f0f0f0"), c.get("fg", "#000"), c.get("muted", "#666"),
                c.get("select", "#0078d7"), c.get("select_fg", "#fff"),
                c.get("button_hover", "#dcdcdc" if not theme.dark else "#3a3a3a"),
                c.get("border", "#b0b0b0"))

    def _heading(self, parent, text):
        bg, _, muted, *_ = self._colors()
        tk.Label(parent, text=text.upper(), bg=bg, fg=muted, font=self.small,
                 anchor="w").pack(fill="x", padx=10, pady=(14, 4))

    def _row(self, parent, text, command, badge=None, selected=False, fg=None, tip=None):
        """A clickable line, like a menu item: text, and a key on the right if given."""
        bg, text_fg, muted, sel, sel_fg, hover, border = self._colors()
        base = hover if selected else bg
        row = tk.Frame(parent, bg=base, cursor="hand2", padx=8, pady=5)
        row.pack(fill="x", padx=4)
        widgets = [row]
        if badge:
            b = tk.Label(row, text=badge, bg=base, fg=text_fg, font=self.small, width=3,
                         relief="solid", bd=1, highlightthickness=0)
            b.pack(side="left", padx=(0, 8))
            widgets.append(b)
        label = tk.Label(row, text=text, bg=base, fg=fg or text_fg, anchor="w")
        label.pack(side="left", fill="x", expand=True)
        widgets.append(label)

        def paint(on):
            for w in widgets:
                w.config(bg=hover if on or selected else bg)

        for w in widgets:
            w.bind("<Enter>", lambda e: paint(True))
            w.bind("<Leave>", lambda e: paint(False))
            w.bind("<ButtonRelease-1>", lambda e: command())
        if tip:
            Tooltip(row, tip)
        return row

    def _fill_sidebar(self):
        s = self.sidebar
        bg = self._colors()[0]
        s.config(bg=bg)
        for child in s.winfo_children():
            child.destroy()
        self._heading(s, "Recent folders")
        current = _norm(self.folder) if self.folder else None
        for folder in self._recent():
            name = os.path.basename(os.path.normpath(folder)) or folder
            self._row(s, name, lambda f=folder: self.set_folder(f),
                      selected=_norm(folder) == current, tip=folder)
        self._row(s, "Open folder...", self.choose_folder, fg=self._colors()[2])
        self._heading(s, "Sort into")
        keys = sort_keys.ordered(self.app.sort_keys)
        for key, folder in keys:
            name = os.path.basename(os.path.normpath(folder)) or folder
            self._row(s, name, lambda f=folder: self._act(lambda p: self.app.actions.move_to(p, f)),
                      badge=sort_keys.label(key),
                      tip=f"Move what's selected to {folder}  (press {sort_keys.label(key)})")
        self._row(s, "+ Add sort key" if not keys else "Edit sort keys...",
                  self.app.open_sort_keys, fg=self._colors()[2])
        self._heading(s, "Tools")
        self._row(s, "Slideshow", self.slideshow, tip="Go through the folder's files by themselves")
        for text, command, tip in self.app.tools():
            self._row(s, text, command, tip=tip)

    def _fill_actions(self):
        box = self.actions_box
        bg, _, _, _, _, _, border = self._colors()
        box.config(bg=bg, highlightthickness=1, highlightbackground=border)
        for child in box.winfo_children():
            child.destroy()
        for key, folder in sort_keys.ordered(self.app.sort_keys):
            name = os.path.basename(os.path.normpath(folder)) or folder
            self._row(box, f"Move to {name}",
                      lambda f=folder: self._act(lambda p: self.app.actions.move_to(p, f)),
                      badge=sort_keys.label(key))
        several = self.count > 1
        for text, command, fg in (
                ("Move to folder...", lambda p: self.app.actions.move_or_copy(p, False), None),
                ("Copy to folder...", lambda p: self.app.actions.move_or_copy(p, True), None),
                (None if several else "Rename...   (F2)", self.rename, None),
                ("Show in folder   (Ctrl+E)", self.app.actions.reveal, None),
                ("Copy paths" if several else "Copy path", self.app.actions.copy_path, None),
                ("Delete   (Del)", self.app.actions.delete, theme.colors.get("error"))):
            if text:
                self._row(box, text, lambda c=command: self._act(c), fg=fg)

    def _paint_marks(self):
        # The one that's so is filled in (neither, if some of them are seen and some not).
        are_seen = {seen.is_seen(p) for p in self.selection()}
        green = seen.COLOR if theme.dark else seen.DARKER
        for s, b, color, text in ((seen.SEEN, self.mark_btns[seen.SEEN], seen.COLOR, green),
                                  (seen.UNSEEN, self.mark_btns[seen.UNSEEN], "#6b7280",
                                   theme.colors["fg"])):
            b.config(highlightbackground=theme.colors.get("border", theme.colors["bg"]))
            if are_seen == {s == seen.SEEN}:
                b.config(bg=color, fg="#ffffff", activebackground=color, activeforeground="#ffffff")
            else:
                b.config(bg=theme.colors.get("button", "#e1e1e1"), fg=text,
                         activebackground=theme.colors.get("button_hover", "#d0d0d0"),
                         activeforeground=theme.colors["fg"])
            b.config(state="normal" if self.selected else "disabled")

    def _recolor(self):
        self.handle.config(bg=theme.colors["bg"])
        self._fill_sidebar()
        self._fill_actions()
        self._paint_marks()

    def show_update(self, found):
        """A newer GifMaker is out: offer it in the status bar."""
        self.update_btn.config(text=f"Update to {found['version']}")
        self.update_btn.pack(side="right", padx=(10, 0), before=self.count_label)

    def show_busy(self, busy):
        """A save has started (or ended): show how far it is, and Cancel, here too."""
        for widget in (self.cancel_btn, self.progress):
            if busy:
                widget.pack(side="right", padx=(6, 0), before=self.count_label)
            else:
                widget.pack_forget()

    # ---------------------------------------------------------- folders
    def _recent(self):
        saved = theme.load_setting("recent_folders", [])
        return [f for f in saved if isinstance(f, str) and os.path.isdir(f)][:RECENT]

    def _remember(self, folder):
        recent = [f for f in self._recent() if _norm(f) != _norm(folder)]
        theme.save_setting("recent_folders", [folder] + recent[:RECENT - 1])
        theme.save_setting("library_folder", folder)

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self.app.root, initialdir=self.folder or None,
                                         title="Show this folder")
        if folder:
            self.set_folder(os.path.normpath(folder))

    def start_folder(self):
        saved = theme.load_setting("library_folder", "")
        return saved if isinstance(saved, str) and os.path.isdir(saved) else default_folder()

    def set_folder(self, folder, select=None, stepping=False):
        """Show folder. stepping: into or out of the one shown, which leaves the recent
        folders as they are."""
        folder = os.path.normpath(folder)
        if not self.folder or _norm(folder) != _norm(self.folder):
            self.search.set("")
            self.just_seen.clear()
        self.folder = folder
        if stepping:
            theme.save_setting("library_folder", folder)
        else:
            self._remember(folder)
        self._fill_crumbs()
        self._fill_sidebar()
        self.reload(select=select)

    def step_into(self, folder):
        if os.path.isdir(folder):
            self.set_folder(folder, stepping=True)
            self.browser.canvas.focus_set()
        else:
            self.app.status.set(f"That folder isn't there any more: {folder}")
            self.reload()

    def go_up(self):
        """Backspace: the folder this one is in."""
        parent = os.path.dirname(self.folder) if self.folder else None
        if parent and parent != self.folder:
            self.step_into(parent)
        return "break"

    def _fill_crumbs(self):
        for child in self.crumbs.winfo_children():
            child.destroy()
        parts = [self.folder]
        while len(parts) < 3 and os.path.dirname(parts[0]) != parts[0]:
            parts.insert(0, os.path.dirname(parts[0]))
        for i, folder in enumerate(parts):
            here = i == len(parts) - 1
            name = ttk.Label(self.crumbs, text=shorten(os.path.basename(folder) or folder),
                             style="TLabel" if here else "Muted.TLabel")
            name.pack(side="left")
            Tooltip(name, folder)
            if not here:
                ttk.Label(self.crumbs, text="  ›  ", style="Muted.TLabel").pack(side="left")
                name.config(cursor="hand2")
                name.bind("<Enter>", lambda e, w=name: w.config(style="TLabel"), add="+")
                name.bind("<Leave>", lambda e, w=name: w.config(style="Muted.TLabel"), add="+")
                name.bind("<ButtonRelease-1>", lambda e, f=folder: self.step_into(f))

    def reload(self, select=None):
        """List the folder again (files were added, moved, renamed or deleted)."""
        if not self.folder:
            return
        before = self.selected
        self.app.listing = None
        self.listed = self.app._list_folder(self.folder) if os.path.isdir(self.folder) else []
        self.stats = {}
        folders = files.list_folders(self.folder)
        self.folder_row.show(folders)
        if folders:
            self.folder_row.pack(fill="x", pady=(0, 8), before=self.browser)
        else:
            self.folder_row.pack_forget()
        self.refilter(select=select or before)

    # ---------------------------------------------------------- filters
    def _search_soon(self):
        if self.search_job:
            self.after_cancel(self.search_job)
        self.search_job = self.after(200, self.refilter)

    def _sort_changed(self):
        theme.save_setting("library_sort", self.sort.get())
        self.refilter()

    def refilter(self, select=None):
        """Show the folder's files that pass the filters, in the chosen order."""
        self.search_job = None
        select = select or self.selected
        old_index = self.paths.index(self.selected) if self.selected in self.paths else 0
        kind = self.kind_filter.get()
        text = self.search.get().strip().lower()
        counts = {"all": 0, "seen": 0, "unseen": 0}
        shown = []
        want = self.mark_filter.get()
        for path in self.listed:
            is_pic = ff.is_image(path)
            if kind == "videos" and is_pic or kind == "pictures" and not is_pic:
                continue
            if text and text not in os.path.basename(path).lower():
                continue
            state = "seen" if seen.is_seen(path, look_further=False) else "unseen"
            counts["all"] += 1
            counts[state] += 1
            if want in ("all", state) or path in self.just_seen:
                shown.append(path)
        order = self.sort.get()
        if order != SORTS[0]:
            for path in shown:
                if path not in self.stats:
                    try:
                        self.stats[path] = os.stat(path)
                    except OSError:
                        self.stats[path] = None

            def key(p):
                st = self.stats.get(p)
                if order == "Largest first":
                    return -(st.st_size if st else 0)
                t = st.st_mtime if st else 0
                return -t if order == "Newest first" else t

            shown.sort(key=key)
        self.paths = shown
        for value, (button, label) in self.mark_buttons.items():
            button.config(text=f"{label} {counts[value]}")
        total = len(self.listed)
        self.count_label.config(text=f"{len(shown)} of {total} files" if len(shown) != total
                                else f"{total} file{'' if total == 1 else 's'}")
        if select in shown:
            pick = select
        elif shown:  # the one that took its place
            pick = shown[min(old_index, len(shown) - 1)]
        else:
            pick = None
        self.select(pick)

    # --------------------------------------------------------- selection
    def _picked(self, path):
        """A file was clicked (or arrowed to): select it, and mark it seen if asked to."""
        self.select(path)
        if self.auto_seen.get() and path and seen.get(path) is None:
            self.just_seen.add(path)  # (it shouldn't go from the Unseen list on being clicked)
            self.app.actions.mark(path, seen.SEEN)

    def selection(self):
        """The files selected, in the order they're shown."""
        chosen = self.browser.chosen
        if len(chosen) > 1:
            return [p for p in self.paths if p in chosen]
        return [self.selected] if self.selected else []

    def select(self, path):
        self.browser.show(self.paths, path)
        count = len(self.browser.chosen)
        same_file = path == self.selected and self.preview.path == path
        if same_file and count == self.count:
            self._paint_marks()
            return
        self.selected, self.count = path, count
        self.name_label.config(text=f"{count} files selected" if count > 1 else
                               os.path.basename(path) if path else "No file selected")
        self.open_btn.config(state="normal" if path else "disabled", text=(
            "Back to editor  (Enter)" if self.app.is_open(path) else "Open in editor  (Enter)"))
        self._fill_actions()
        self._paint_marks()
        if same_file:
            self._show_details(self.preview.info)
            return
        self.details.config(text="")
        if self.app.view == "library":
            self.preview.show(path, self._show_details)

    def _show_details(self, info):
        path = self.selected
        parts = [f"Showing {os.path.basename(path)}"] if self.count > 1 else []
        if info:
            if info.width:
                parts.append(f"{info.width} × {info.height}")
            if info.duration and not ff.is_image(path):
                parts.append(ff.format_time(info.duration).split(".")[0])
        try:
            parts.append(_human_size(os.stat(path).st_size))
        except (OSError, TypeError):
            pass
        self.details.config(text="  ·  ".join(parts))

    def _act(self, action):
        """Do action(the selected files), if there are any."""
        paths = self.selection()
        if paths:
            action(paths)
        return "break"

    def _mark(self, state):
        paths = self.selection()
        self.just_seen.difference_update(paths)
        self.app.actions.mark(paths, state)

    def _look(self, path, x, y):
        """Right-click: the pop-up menu, for all the selected files if it's on one of them."""
        paths = self.selection()
        self.app._quick_look(path, x, y, paths if path in paths else None)

    def _key(self, event):
        """S / U mark the selected files; a sort key moves them to its folder."""
        if event.state & 0x4:  # Ctrl+something: not ours
            return None
        sym = event.keysym.lower()
        if sym in ("s", "u") and not event.state & 0x1:
            self._mark(seen.SEEN if sym == "s" else seen.UNSEEN)
            return "break"
        key = sort_keys.key_name(event)
        if key in self.app.sort_keys:
            return self._act(lambda p: self.app.actions.move_to(p, self.app.sort_keys[key]))
        return None

    def rename(self, paths):
        if len(paths) > 1:
            self.app.status.set("Select just one file to rename it, or use Rename files (on the "
                                "left) for the whole folder.")
            return
        path = paths[0]
        stem = os.path.splitext(os.path.basename(path))[0]
        name = simpledialog.askstring("Rename", "New name:", initialvalue=stem,
                                      parent=self.app.root)
        if name:
            self.app.actions.rename(path, name, on_done=lambda new: self.reload(select=new))

    def put_back(self, paths):
        """Files were moved back (Ctrl+Z): select the first, if it's in the folder shown."""
        if self.app.view == "library" and self.folder and \
                _norm(os.path.dirname(paths[0])) == _norm(self.folder):
            self.reload(select=paths[0])

    # ------------------------------------------------------------ hooks
    def open_in_editor(self, path):
        if path:
            self.app.open_video(path)

    def slideshow(self):
        path = self.selected or (self.paths[0] if self.paths else None)
        if not path:
            self.app.status.set("Pick a folder with videos or pictures first.")
            return
        self.app.open_video(path)
        if self.app.video_path and not self.app.slideshow:
            self.app.toggle_slideshow()

    def marks_changed(self, paths):
        """These files were marked seen or unseen."""
        for path in paths:
            self.browser.redraw(path)
        self.refilter(select=self.selected)  # (it may not belong in this list any more)
        self._paint_marks()

    def release(self, keys):
        """Stop reading these files (normcased paths): they're about to be moved, renamed or
        deleted."""
        if self.preview.path and _norm(self.preview.path) in keys:
            self.preview.stop()
            self.preview.path = None

    def shown(self, folder=None, select=None):
        """The library has just been put on screen."""
        folder = folder or self.folder or self.start_folder()
        self.just_seen.clear()
        if self.folder and _norm(folder) == _norm(self.folder):
            self.reload(select=select)
        else:
            self.set_folder(folder, select=select)
        self.browser.redraw_all()  # marks changed in the editor aren't drawn while hidden
        self.preview.path = None  # start it again
        self.select(self.selected)
        self.browser.canvas.focus_set()

    def hidden(self):
        self.preview.stop()

    def close(self):
        """GifMaker is closing: stop playing and making thumbnails."""
        self.preview.stop()
        self.browser.close()
