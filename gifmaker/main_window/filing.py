"""Renaming, deleting and sorting the open file, and letting go of files (Windows can't
change one that's open). What's done to the files themselves is in file_actions.py."""

import os
import sys
import threading
from tkinter import messagebox, ttk

from .. import files
from .. import sort_keys
from .. import ui_thread
from ..file_actions import FileActions, as_list
from .keys import TYPING_WIDGETS


class FilingMixin:
    def _init_filing(self):
        self.actions = FileActions(self)  # delete, move, rename... for any file
        self.rename_entry = None
        self.sort_keys = sort_keys.load()  # {key: folder}
        self.last_sort = None  # [(from, to)] of the files last moved, for Ctrl+Z

    def start_rename(self):
        """Edit the video's name in place of its label; Enter renames the file."""
        if not self.video_path or self.rename_entry is not None:
            return
        stem = os.path.splitext(os.path.basename(self.video_path))[0]
        entry = self.rename_entry = ttk.Entry(self.file_label.master)
        entry.insert(0, stem)
        entry.select_range(0, "end")
        entry.place(in_=self.file_label, x=0, y=0, relwidth=1, relheight=1)
        entry.focus_set()
        entry.bind("<Return>", lambda e: self._finish_rename(True) or "break")
        entry.bind("<Escape>", lambda e: self._finish_rename(False) or "break")
        entry.bind("<FocusOut>", lambda e: self._finish_rename(True))

    def _finish_rename(self, keep):
        entry, self.rename_entry = self.rename_entry, None
        if entry is None:
            return
        name = entry.get().strip().rstrip(".")
        entry.destroy()
        self.root.focus_set()
        if not keep or not self.video_path:
            return
        folder = os.path.dirname(os.path.abspath(self.video_path))
        old = os.path.basename(self.video_path)
        stem, ext = os.path.splitext(old)
        if not name or name == stem:
            return
        if any(c in files.INVALID_NAME_CHARS or ord(c) < 32 for c in name):
            messagebox.showerror("Can't rename", "A file name can't contain any of these: "
                                 + " ".join(files.INVALID_NAME_CHARS))
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before renaming.")
            return
        new = name + ext
        if os.path.exists(os.path.join(folder, new)) and \
                os.path.normcase(new) != os.path.normcase(old):
            messagebox.showerror("Can't rename", f"\u201c{new}\u201d already exists in this folder.")
            return
        key = os.path.normcase(os.path.abspath(self.video_path))
        reopen = self._release(lambda path: os.path.normcase(os.path.abspath(path)) == key)
        self._rename_when_free(folder, old, new, reopen, tries=15)

    def _rename_when_free(self, folder, old, new, reopen, tries):
        # The players take a moment to let go of the file, and Windows won't rename
        # a file that's still open, so retry for a couple of seconds.
        try:
            files.rename_all(folder, [(old, new)])
        except OSError as e:
            if tries > 0 and not isinstance(e, FileExistsError):
                self.root.after(150, lambda: self._rename_when_free(folder, old, new, reopen,
                                                                    tries - 1))
                return
            reopen({})  # open it again under its old name
            messagebox.showerror("Couldn't rename", str(e))
            return
        reopen({os.path.normcase(os.path.join(folder, old)): os.path.join(folder, new)})
        if self.rename_window is not None:
            self.rename_window.reload()
        self.status.set(f"Renamed to {new}")

    def delete_file(self):
        """Delete the open video (to the Recycle Bin on Windows) after asking."""
        if not self.video_path:
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before deleting.")
            return
        path = self.video_path
        message = f"Delete \u201c{os.path.basename(path)}\u201d?\n\n{files.where_it_goes()}"
        if self.sections:
            message += f"\n\nYour {len(self.sections)} section(s) will be lost too."
        if not messagebox.askyesno("Delete file", message, icon="warning"):
            return
        after = self._neighbour(1) or self._neighbour(-1)
        self.sections = []  # already confirmed, so don't ask again when opening the next one
        self.clear_video()  # stops playback and everything else reading the file
        self._delete_when_free(path, after, tries=15)

    def _delete_when_free(self, path, after, tries):
        # ffmpeg processes reading the file take a moment to exit, and Windows won't
        # delete a file that's still open, so retry for a couple of seconds.
        try:
            files.send_to_trash(path)
        except OSError as e:
            if tries > 0 and os.path.exists(path):
                self.root.after(150, lambda: self._delete_when_free(path, after, tries - 1))
                return
            messagebox.showerror("Couldn't delete", f"{os.path.basename(path)} wasn't deleted:\n{e}")
            return
        self.listing = None  # it's gone: list the folder again (for the arrows and Files)
        if after and os.path.exists(after):
            self.open_video(after)
        else:
            self._update_nav()
        recycled = " (it's in the Recycle Bin)" if sys.platform == "win32" else ""
        self.status.set(f"Deleted {os.path.basename(path)}{recycled}.")

    def reveal_current(self):
        """Open the open file's folder in Explorer with the file selected."""
        if not self.video_path:
            self.status.set("Open a video or picture first.")
            return
        if not os.path.exists(self.video_path):
            self.status.set(f"{os.path.basename(self.video_path)} isn't there any more.")
            return
        files.reveal(self.video_path)

    # ----------------------------------------------------------- sort keys
    def _sort_keys_changed(self, keys):
        self.sort_keys = keys
        self.library._fill_sidebar()
        self.library._fill_actions()

    def _key_sort(self, event):
        if isinstance(event.widget, TYPING_WIDGETS):
            return None
        key = sort_keys.key_name(event)
        if key in self.sort_keys:
            self.sort_to(self.sort_keys[key], key)
            return "break"
        return None

    def sort_to(self, folder, key=""):
        """Move the open file into folder and open the next one in its own folder."""
        if not self.video_path:
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before sorting.")
            return
        if not os.path.isdir(folder):
            self.status.set(f"The folder for {sort_keys.label(key)} isn't there any more: "
                            f"{folder}. Change it in Sort keys.")
            return
        path = self.video_path
        if os.path.normcase(os.path.dirname(os.path.abspath(path))) == \
                os.path.normcase(os.path.abspath(folder)):
            self.status.set(f"It's already in {folder}.")
            return
        if self.sections and not messagebox.askyesno(
                "Sort file", f"Moving it clears your {len(self.sections)} section(s). Move it anyway?"):
            return
        dst = files.free_name(folder, os.path.basename(path))
        after = self._neighbour(1) or self._neighbour(-1)
        self.sections = []  # already asked
        self._release(lambda p: os.path.normcase(os.path.abspath(p)) ==
                      os.path.normcase(os.path.abspath(path)))  # closes it here and in the grid
        self._move(path, dst, after, f"Moved {os.path.basename(path)} to "
                                     f"{os.path.basename(os.path.normpath(folder)) or folder}"
                                     "  (Ctrl+Z puts it back).", undo=(path, dst))

    def undo_sort(self):
        """Put the last sorted file back where it was, and open it (several files, moved
        together in the library, are just put back)."""
        if not self.last_sort:
            return
        if len(self.last_sort) > 1:
            self.actions.undo_move()
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) first.")
            return
        src, dst = self.last_sort[0]  # it went from src to dst
        if not os.path.exists(dst):
            self.last_sort = None
            self.status.set(f"{os.path.basename(dst)} isn't in {os.path.dirname(dst)} any more.")
            return
        back = src if not os.path.lexists(src) else files.free_name(
            os.path.dirname(src), os.path.basename(src))
        self.last_sort = None
        self._release(lambda p: os.path.normcase(os.path.abspath(p)) ==
                      os.path.normcase(os.path.abspath(dst)))
        self._move(dst, back, back, f"Put {os.path.basename(back)} back.", undo=None)

    def _move(self, src, dst, after, done_text, undo):
        """Move src to dst in the background (big files may be copied to another drive),
        opening after straight away if it's another file, or once moved if it's dst."""
        if after and after != dst and os.path.exists(after):
            self.open_video(after)
        else:
            self._update_nav()
        self.status.set(f"Moving {os.path.basename(src)}...")

        def work():
            try:
                files.move_file(src, dst)
                error = None
            except OSError as e:
                error = e
            ui_thread.call(lambda: self._moved(src, dst, after, done_text, undo, error))

        threading.Thread(target=work, daemon=True).start()

    def _moved(self, src, dst, after, done_text, undo, error):
        self.listing = None  # list the folder again (for the arrows and Files)
        if error:
            messagebox.showerror("Couldn't move", f"{os.path.basename(src)} wasn't moved:\n{error}")
            if not self.video_path and os.path.exists(src):
                self.open_video(src)
            else:
                self._update_nav()
            return
        if undo:
            self.last_sort = [undo]
        if after == dst and not self.busy:
            self.open_video(dst)
        else:
            self._update_nav()
        if not self.status.get() or self.status.get().startswith("Moving "):
            self.status.set(done_text)

    # ------------------------------------------------- letting go of files
    def let_go(self, paths):
        """Stop everything reading a file (or a list of them), about to be moved, renamed or
        deleted. Returns a function to call afterwards with {old path (normcased): new path}."""
        keys = {os.path.normcase(os.path.abspath(p)) for p in as_list(paths)}
        self.library.release(keys)
        return self._release(lambda p: os.path.normcase(os.path.abspath(p)) in keys)

    def release_folder(self, folder):
        """Let go of any video from folder that's open (Windows can't rename open files).

        Returns a function to call afterwards with {old path (normcased): new path};
        it reopens the main window's video under its new name, with its sections.
        """
        key = os.path.normcase(os.path.abspath(folder))
        return self._release(
            lambda path: os.path.normcase(os.path.dirname(os.path.abspath(path))) == key)

    def _release(self, matches):
        """release_folder() for the open videos whose paths matches(path) picks."""
        if self.grid_window is not None:
            for tile in list(self.grid_window.tiles):
                if tile.path and matches(tile.path):
                    self.grid_window.remove(tile)
        if self.sequence_window is not None:
            self.sequence_window.uses(matches)
        job = self.caption_job
        if job and matches(job.path):  # (what's done is kept, and found again by Continue)
            job.cancel()
        if not self.video_path or not matches(self.video_path):
            return lambda mapping: None
        path, position = self.video_path, self.position.get()
        sections, start, end = list(self.sections), self.start_text.get(), self.end_text.get()
        self.sections = []  # kept above; don't ask about losing them
        self.clear_video()

        def reopen(mapping):
            self.listing = None  # files were renamed: list the folder again
            new = mapping.get(os.path.normcase(os.path.abspath(path)), path)
            if not os.path.exists(new):
                return
            self.open_video(new, show=False)  # (staying in the library if that's showing)
            if self.video_path == new:  # put the work back as it was
                self.sections = sections
                self._sections_changed()
                self.start_text.set(start)
                self.end_text.set(end)
                self._seek(position)

        return reopen

    def files_changed(self):
        """Files were moved, renamed, copied or deleted: list the folders again."""
        self.listing = None
        self._update_nav()
        if self.rename_window is not None:
            try:
                self.rename_window.reload()
            except Exception:  # noqa: BLE001 - the rename tool refreshing is a nicety
                pass
        if self.view == "library":
            self.library.reload()

    def marks_changed(self, paths):
        """These files were marked seen or unseen."""
        for path in paths:
            self.browser.redraw(path)
        if self.view == "library":
            self.library.marks_changed(paths)
