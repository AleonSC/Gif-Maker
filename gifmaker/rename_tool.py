"""A tool for renaming every file in a folder with a numbered pattern, in a chosen order
(including grouped by colour, so similar-looking videos end up next to each other)."""

import os
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import filedialog, messagebox, ttk

from . import files
from . import raw_photos
from . import similarity as sim
from . import theme
from . import toolbar
from . import ui_thread
from . import windows
from .tooltip import Tooltip

ORDERS = ("Name", "Date modified", "Size", "Colour")
DIGITS = {"None (1, 2 ... 10)": None, "Auto (01 ... 10)": "auto", "2 (01)": 2, "3 (001)": 3,
          "4 (0001)": 4}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"} | raw_photos.RAW_EXTENSIONS
_sigs = None  # file identity -> picture fingerprint; loaded from disk when first needed
MAX_SWATCHES = 400  # different swatch pictures at most (see RenameTool._swatch)


def _coarse(rgb):
    """Round a colour to one of 6 x 6 x 6 shades (plenty for a 10-pixel swatch)."""
    return tuple(min(255, round(c / 51) * 51) for c in rgb)


def _fingerprints():
    global _sigs
    if _sigs is None:
        _sigs = sim.load_cache()
    return _sigs


class RenameTool(tk.Toplevel):
    def __init__(self, app, video_extensions, folder=None):
        super().__init__(app.root)
        self.app = app
        self.media = set(video_extensions) | IMAGE_EXTENSIONS
        self.folder = None
        self.names = []
        self.stats = {}  # name -> stat from the folder listing (size, dates)
        self.keys = {}  # name -> colour cache key (worked out in the background)
        self.renaming = False
        self.swatches = {}
        self.color_token = 0
        self.reading_colors = False
        self.labels = {}  # name -> look-alike group number
        self.order_cache = None  # (what it depends on, ordered names, labels)
        self.sorting = None  # what a background colour sort under way depends on
        self.fill_job = None  # the list is filled in batches, so the window keeps responding
        self.refresh_job = None
        self.title("Rename files")
        self.geometry("860x640")
        self.minsize(640, 420)
        windows.remember(self, "rename")
        theme.style_window(self)

        self.all_files = tk.BooleanVar(value=False)
        self.order = tk.StringVar(value="Name")
        self.reverse = tk.BooleanVar(value=False)
        self.together = tk.BooleanVar(value=True)
        self.pair_raw = tk.BooleanVar(value=theme.load_setting("rename_pair_raw", True))
        self.pair_raw.trace_add("write", lambda *_: theme.save_setting("rename_pair_raw",
                                                                     self.pair_raw.get()))
        self.prefix = tk.StringVar(value="")
        self.separator = tk.StringVar(value="-")
        self.start = tk.StringVar(value="1")
        self.digits = tk.StringVar(value=list(DIGITS)[0])
        self.status = tk.StringVar()
        self._build()
        for var in (self.reverse, self.together, self.digits, self.pair_raw):
            var.trace_add("write", lambda *_: self.refresh())
        for var in (self.prefix, self.separator, self.start):  # typed: wait for a pause
            var.trace_add("write", lambda *_: self._refresh_soon())
        self.protocol("WM_DELETE_WINDOW", self.close)
        if folder:
            self.load(folder)
        self._update_undo()

    # ---------------------------------------------------------------- UI
    def _build(self):
        pad = {"padx": 6, "pady": 3}
        main = ttk.Frame(self, padding=10)
        main.pack(fill="both", expand=True)

        bar = ttk.Frame(main)
        bar.pack(fill="x")
        g = toolbar.group(bar, "Folder")
        toolbar.add(g, ttk.Button(g, text="Choose folder...", command=self.choose_folder))
        self.folder_label = toolbar.add(g, ttk.Label(g, text="No folder chosen",
                                                     style="Muted.TLabel"), gap=10)
        bar = ttk.Frame(main)
        bar.pack(fill="x", pady=(6, 0))
        g = toolbar.group(bar, "Rename")
        for text, value in (("Videos and images", False), ("All files", True)):
            radio = toolbar.add(g, ttk.Radiobutton(g, text=text, value=value,
                                                   variable=self.all_files, command=self.reload),
                                gap=10)
            Tooltip(radio, "Only files directly in the folder; hidden and system files are "
                           "left alone")

        options = ttk.Frame(main)
        options.pack(fill="x", pady=(8, 0))
        order = ttk.LabelFrame(options, text="Order", padding=6)
        order.pack(side="left", fill="y")
        box = ttk.Combobox(order, textvariable=self.order, values=ORDERS, width=14, state="readonly")
        box.grid(row=0, column=0, **pad)
        box.bind("<<ComboboxSelected>>", lambda e: self._order_changed())
        ttk.Checkbutton(order, text="Reverse", variable=self.reverse).grid(row=0, column=1, **pad)
        ttk.Checkbutton(order, text="Keep look-alikes together", variable=self.together).grid(
            row=1, column=0, columnspan=2, sticky="w", **pad)
        pair = ttk.Checkbutton(order, text="RAW photos share their JPG's number",
                               variable=self.pair_raw)
        pair.grid(row=3, column=0, columnspan=2, sticky="w", **pad)
        Tooltip(pair, "A camera RAW file named like a JPG (IMG_0042.CR2 and IMG_0042.JPG) "
                      "gets the same new name as it, so the pair stays matched")
        ttk.Label(order, style="Muted.TLabel", wraplength=250, justify="left",
                  text="Colour: by each picture's main colour (the swatch's left block): "
                       "reds, oranges, yellows, greens, blues, purples, then greys. "
                       "Look-alikes (the same video or photo re-encoded, resized or renamed) "
                       "sit together, marked A, B, C..."
                  ).grid(row=2, column=0, columnspan=2, sticky="w", **pad)

        naming = ttk.LabelFrame(options, text="New names", padding=6)
        naming.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(naming, text="Prefix").grid(row=0, column=0, sticky="e", **pad)
        ttk.Entry(naming, textvariable=self.prefix, width=18).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(naming, text="Separator").grid(row=0, column=2, sticky="e", **pad)
        ttk.Entry(naming, textvariable=self.separator, width=4).grid(row=0, column=3, sticky="w", **pad)
        ttk.Label(naming, text="Start at").grid(row=1, column=0, sticky="e", **pad)
        ttk.Spinbox(naming, from_=0, to=999999, textvariable=self.start, width=8).grid(
            row=1, column=1, sticky="w", **pad)
        ttk.Label(naming, text="Zero-pad").grid(row=1, column=2, sticky="e", **pad)
        ttk.Combobox(naming, textvariable=self.digits, values=list(DIGITS), width=16,
                     state="readonly").grid(row=1, column=3, sticky="w", **pad)
        self.example = ttk.Label(naming, style="Muted.TLabel")
        self.example.grid(row=2, column=0, columnspan=4, sticky="w", **pad)

        table = ttk.Frame(main)
        table.pack(fill="both", expand=True, pady=(10, 0))
        self.tree = ttk.Treeview(table, columns=("alike", "old", "new"), selectmode="none")
        self.tree.heading("#0", text="#")
        self.tree.heading("alike", text="Look-alike")
        self.tree.heading("old", text="Current name")
        self.tree.heading("new", text="New name")
        self.tree.column("#0", width=86, stretch=False)
        self.tree.column("alike", width=95, stretch=False, anchor="center")
        self.tree.column("old", width=320)
        self.tree.column("new", width=320)
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)

        bottom = ttk.Frame(main)
        bottom.pack(fill="x", pady=(10, 0))
        self.rename_btn = ttk.Button(bottom, text="Rename", command=self.apply, state="disabled")
        self.rename_btn.pack(side="right")
        self.undo_btn = ttk.Button(bottom, text="Undo last rename", command=self.undo)
        self.undo_btn.pack(side="right", padx=6)
        self.progress = ttk.Progressbar(bottom, maximum=1.0, length=160)
        self.progress.pack(side="right", padx=6)
        ttk.Label(bottom, textvariable=self.status).pack(side="left")

    # ------------------------------------------------------------ folder
    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self, title="Choose a folder to rename",
                                         initialdir=self.folder)
        if folder:
            self.load(folder)

    def load(self, folder):
        self._set_folder(os.path.abspath(folder))
        self.reload()

    def _set_folder(self, folder):
        self.folder = folder
        shown = folder if len(folder) <= 70 else "\u2026" + folder[-69:]  # keep the end visible
        self.folder_label.config(text=shown, style="TLabel")

    def reload(self):
        if not self.folder:
            return
        stats = {}
        try:
            self.names = files.list_files(self.folder, None if self.all_files.get() else self.media,
                                          stats)
        except OSError as e:
            messagebox.showerror("Couldn't read the folder", str(e), parent=self)
            self.names = []
        self.stats = stats
        self.keys = {}
        if self.order.get() == "Colour":
            self._read_colors()  # shows the list itself
        else:
            self.refresh()

    def _order_changed(self):
        if self.order.get() == "Colour":
            self._read_colors()  # shows the list itself
        else:
            self.refresh()

    # ------------------------------------------------------------ colour
    @staticmethod
    def _color_key(folder, name):
        """Identifies a file's contents but not its name, so fingerprints survive renaming.
        Asks the file itself (for its ID), which is slow on Windows: only from a thread."""
        try:
            stat = os.stat(os.path.join(folder, name))
        except OSError:
            return None
        # Some drives (FAT, network) have no file IDs: fall back to the path then.
        file_id = stat.st_ino or os.path.normcase(os.path.join(folder, name))
        return f"{stat.st_dev}:{file_id}:{stat.st_size}:{stat.st_mtime_ns}"

    def _sig(self, name):
        return _fingerprints().get(self.keys.get(name))

    def _read_colors(self):
        """Find each file's colours in the background: its cache key, then (for files not
        read before) its pictures. Saved for next time."""
        if self.keys and len(self.keys) == len(self.names) and \
                all(key in _fingerprints() for key in self.keys.values() if key):
            self.refresh()  # already known (until the folder is listed again)
            return
        self.color_token += 1
        token, folder, ffmpeg = self.color_token, self.folder, self.app.ffmpeg
        names = list(self.names)
        self.reading_colors = True
        self.rename_btn.config(state="disabled")
        # Fill the list now, before the readers start: while they work, every call to
        # the window waits its turn behind them.
        self.refresh()
        workers = max(2, min(6, (os.cpu_count() or 4) - 1))

        def work():
            cache = _fingerprints()
            keys = {}
            with ThreadPoolExecutor(max_workers=8) as pool:  # waiting on the disk, mostly
                for k, (name, key) in enumerate(
                        zip(names, pool.map(lambda n: self._color_key(folder, n), names))):
                    if token != self.color_token:
                        return  # the window closed (or the folder changed)
                    keys[name] = key
                    if k % 500 == 0:
                        self._from_thread(lambda k=k: token == self.color_token and
                                          self._color_progress(k, len(names), "Checking files"))
            todo = list({keys[n]: n for n in names if keys[n] and keys[n] not in cache}.values())
            done = [0]

            def one(name):
                if token != self.color_token:
                    return  # skip the rest
                cache[keys[name]] = sim.fingerprint(ffmpeg, os.path.join(folder, name))
                done[0] += 1
                if done[0] % 5 == 0 or done[0] == len(todo):
                    self._from_thread(lambda: token == self.color_token and
                                      self._color_progress(done[0], len(todo)))

            with ThreadPoolExecutor(max_workers=workers) as pool:
                for name in todo:
                    if token != self.color_token:
                        break
                    pool.submit(one, name)
            if todo:
                sim.save_cache(cache)
            self._from_thread(lambda: token == self.color_token and self._colors_done(keys))

        threading.Thread(target=work, daemon=True).start()

    def _from_thread(self, fn):
        try:
            ui_thread.call(fn)
        except (RuntimeError, tk.TclError):
            pass

    def _color_progress(self, done, total, what="Reading pictures"):
        self.progress.config(value=done / max(1, total))
        self.status.set(f"{what}... {done} of {total}")

    def _colors_done(self, keys):
        self.keys = keys
        self.reading_colors = False
        self.progress.config(value=0)
        self.refresh()

    def _swatch(self, sig):
        """The main colour on the left, then the picture's palette in proportion.

        Colours are rounded, and there are at most MAX_SWATCHES different pictures
        (then just the main colour): Windows allows a program only about 10,000
        graphics objects, and a swatch for each of 13,000 files ran out of them.
        """
        if not sig:
            key = None
        else:
            main = _coarse(sim.swatch_rgb(sig))
            key = (main, tuple((round(share * 4) / 4, _coarse(sim.to_rgb(color)))
                               for share, color in sig["palette"]))
            if key not in self.swatches and len(self.swatches) >= MAX_SWATCHES:
                key = (main, ())  # just the main colour: at most 216 of these
        if key not in self.swatches:
            image = tk.PhotoImage(master=self, width=34, height=12)
            if key:
                hex_color = lambda rgb: "#%02x%02x%02x" % rgb
                image.put(hex_color(key[0]), to=(0, 0, 10 if key[1] else 34, 12))
                x, total = 12, sum(share for share, _ in key[1]) or 1
                for i, (share, rgb) in enumerate(key[1]):
                    x2 = 34 if i == len(key[1]) - 1 else min(34, x + max(1, round(22 * share / total)))
                    if x2 > x:
                        image.put(hex_color(rgb), to=(x, 0, x2, 12))
                    x = x2
            self.swatches[key] = image
        return self.swatches[key]

    # ----------------------------------------------------------- preview
    def _refresh_soon(self):
        if self.refresh_job:
            self.after_cancel(self.refresh_job)
        self.refresh_job = self.after(200, self.refresh)

    def _ordered(self):
        """The files in the chosen order (remembered: working out a colour order with
        look-alikes takes a while for thousands of files, and the names don't change it)."""
        order, together, reverse = self.order.get(), self.together.get(), self.reverse.get()
        depends = (self.folder, tuple(self.names), order, together, reverse,
                   len(_fingerprints()) if order == "Colour" else 0)
        if self.order_cache and self.order_cache[0] == depends:
            self.labels = self.order_cache[2]
            return list(self.order_cache[1])
        if order == "Colour":  # can take seconds for thousands of files: not in the window
            self._sort_in_background(depends, together, reverse)
            self.labels = {}
            return None
        names = self._compute_order()
        self.order_cache = (depends, list(names), self.labels)
        return names

    def _sort_in_background(self, depends, together, reverse):
        if self.sorting == depends:
            return  # already on it
        self.sorting = depends
        names = list(self.names)
        sigs = {n: self._sig(n) for n in names}

        def work():
            ordered, labels = sim.order(names, sigs, together)
            if reverse:
                ordered.reverse()
            self._from_thread(lambda: self._sorted(depends, ordered, labels))

        threading.Thread(target=work, daemon=True).start()

    def _sorted(self, depends, ordered, labels):
        if self.sorting != depends or not self.winfo_exists():
            return  # something changed meanwhile; a newer sort is coming
        self.sorting = None
        self.order_cache = (depends, ordered, labels)
        self.refresh()

    def _compute_order(self):
        order, folder = self.order.get(), self.folder
        names = list(self.names)
        stats = self.stats  # from the folder listing: asking each file is slow on Windows

        def stat(n, field):
            st = stats.get(n)
            if st is None:
                try:
                    st = stats[n] = os.stat(os.path.join(folder, n))
                except OSError:
                    return 0
            return getattr(st, field)

        if order == "Date modified":
            names.sort(key=lambda n: stat(n, "st_mtime"))
        elif order == "Size":
            names.sort(key=lambda n: stat(n, "st_size"))
        self.labels = {}
        if order == "Colour":
            sigs = {n: self._sig(n) for n in names}
            names, self.labels = sim.order(names, sigs, self.together.get())
        if self.reverse.get():
            names.reverse()
        return names

    def _settings(self):
        try:
            start = int(self.start.get())
        except ValueError:
            start = 1
        return self.prefix.get(), self.separator.get(), max(0, start), DIGITS.get(self.digits.get())

    def plan(self):
        """[(old name, new name)] in the chosen order, or None while it's being worked out."""
        names = self._ordered()
        if names is None:
            return None
        followers = {}  # a picture -> the RAW files that take its number
        if self.pair_raw.get():
            stems = {}
            for name in names:
                if not raw_photos.is_raw(name):
                    stems.setdefault(os.path.splitext(name)[0].lower(), name)
            kept = []
            for name in names:
                partner = raw_photos.is_raw(name) and stems.get(os.path.splitext(name)[0].lower())
                if partner:
                    followers.setdefault(partner, []).append(name)
                else:
                    kept.append(name)
            names = kept
        plan = []
        for old, new in zip(names, files.numbered_names(names, *self._settings())):
            plan.append((old, new))
            stem = os.path.splitext(new)[0]
            plan += [(raw, stem + os.path.splitext(raw)[1]) for raw in followers.get(old, [])]
        return plan

    def refresh(self):
        if self.refresh_job:
            self.after_cancel(self.refresh_job)
            self.refresh_job = None
        prefix, separator, start, digits = self._settings()
        example = files.numbered_names(["clip.mp4"] * 2, prefix, separator, start, digits)
        self.example.config(text=f"For example: {example[0]}, {example[1]} ...")
        if not self.folder:
            self.tree.delete(*self.tree.get_children())
            self.status.set("Choose a folder to start.")
            return
        busy = self.order.get() == "Colour" and self.reading_colors
        plan = None if busy else self.plan()
        sorting = plan is None and not busy
        if plan is None:  # still reading or sorting: list the files as they are for now
            plan = [(n, "") for n in self.names]
        show_color = self.order.get() == "Colour" and not busy and not sorting
        if not sorting:  # (while sorting, the list stays as it was: see _ordered)
            self._fill(plan, show_color)
        changes = sum(1 for old, new in plan if new and old != new)
        if sorting:
            self.status.set(f"Sorting {len(plan)} files by colour...")
        elif not self.reading_colors:
            what = "file" if len(plan) == 1 else "files"
            groups = len(set(self.labels.values()))
            alike = (f" {groups} group{'s' if groups > 1 else ''} of look-alikes."
                     if groups else "")
            self.status.set(f"{len(plan)} {what}; {changes} will be renamed.{alike}" if plan
                            else "No files to rename here.")
        self.rename_btn.config(state="normal" if changes and not self.reading_colors
                               and not self.renaming
                               and not sorting else "disabled")

    def _fill(self, plan, show_color, start=0, batch=400):
        """Put the plan in the list, a batch at a time so the window keeps responding."""
        if start == 0:
            if self.fill_job:
                self.after_cancel(self.fill_job)
            self.tree.delete(*self.tree.get_children())
        for i in range(start, min(start + batch, len(plan))):
            old, new = plan[i]
            image = self._swatch(self._sig(old)) if show_color else ""
            alike = sim.group_label(self.labels[old]) if old in self.labels else ""
            self.tree.insert("", "end", text=f" {i + 1}", image=image, values=(alike, old, new))
        if start + batch < len(plan):
            self.fill_job = self.after(1, lambda: self._fill(plan, show_color, start + batch))
        else:
            self.fill_job = None

    # ------------------------------------------------------------- apply
    def apply(self):
        plan = self.plan()
        if plan is None:
            return  # still sorting
        plan = [(old, new) for old, new in plan if old != new]
        if not plan:
            return
        if not messagebox.askyesno(
                "Rename files",
                f"Rename {len(plan)} files in {self.folder}?\n\nYou can put them back with "
                "Undo last rename.", parent=self):
            return
        self._run(plan, "Renamed", save_undo=True)

    def undo(self):
        last = files.load_undo()
        if not last:
            return
        folder, renamed = last
        if not messagebox.askyesno(
                "Undo last rename",
                f"Put the {len(renamed)} files renamed in {folder} back to their old names?",
                parent=self):
            return
        self._set_folder(folder)
        self._run([(new, old) for old, new in renamed], "Put back", save_undo=False)

    def _run(self, plan, done_word, save_undo):
        if self.renaming:
            return
        reopen = self.app.release_folder(self.folder)  # nothing may be reading these files
        self.renaming = True
        self.rename_btn.config(state="disabled")
        self.undo_btn.config(state="disabled")
        self.status.set(f"Renaming {len(plan)} files...")
        self._rename_when_free(plan, done_word, save_undo, reopen, tries=15)

    def _rename_when_free(self, plan, done_word, save_undo, reopen, tries):
        # Video players take a moment to let go of their files, and Windows won't
        # rename a file that's still open, so retry for a couple of seconds. Renaming
        # thousands of files takes a while, so it's done away from the window.
        folder = self.folder

        def progress(frac):
            self._from_thread(lambda: self.progress.config(value=frac))

        def work():
            try:
                result = files.rename_all(folder, plan, progress)
            except OSError as e:
                result = e
            self._from_thread(lambda: self._renamed(result, plan, done_word, save_undo, reopen,
                                                    tries))

        threading.Thread(target=work, daemon=True).start()

    def _renamed(self, result, plan, done_word, save_undo, reopen, tries):
        if not self.winfo_exists():
            return
        if isinstance(result, OSError) and not isinstance(result, FileExistsError) and tries > 0:
            self.after(150, lambda: self._rename_when_free(plan, done_word, save_undo, reopen,
                                                           tries - 1))
            return
        self.renaming = False
        self.progress.config(value=0)
        if isinstance(result, OSError):
            self._update_undo()
            title = "Can't rename" if isinstance(result, FileExistsError) else "Couldn't rename"
            messagebox.showerror(title, str(result), parent=self)
            self.refresh()
            return
        renamed = result
        if save_undo:
            files.save_undo(self.folder, renamed)
        else:
            files.forget_undo()
        reopen({os.path.normcase(os.path.join(self.folder, old)): os.path.join(self.folder, new)
                for old, new in renamed})
        self._update_undo()
        self.reload()
        self.status.set(f"{done_word} {len(renamed)} files.")

    def _update_undo(self):
        self.undo_btn.config(state="normal" if files.load_undo() else "disabled")

    def close(self):
        if self.renaming:
            self.status.set("Wait for the renaming to finish.")
            return
        self.color_token += 1  # stops reading colours
        self.sorting = None
        if self.fill_job:
            self.after_cancel(self.fill_job)
        self.app.rename_window = None
        self.destroy()
