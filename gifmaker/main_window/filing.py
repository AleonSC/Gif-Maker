"""Renaming, deleting and sorting the open file, and letting go of files (Windows can't
change one that's open). What's done to the files themselves is in file_actions.py."""

import os
from tkinter import ttk

from .. import files
from .. import sort_keys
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
        name = entry.get()
        entry.destroy()
        self.root.focus_set()
        if keep and self.video_path:
            self.actions.rename(self.video_path, name)

    def delete_file(self):
        """Delete the open file (to the Recycle Bin on Windows) after asking, and open the
        next one."""
        if self.video_path:
            after = self._file_after()
            self.actions.delete(self.video_path, then=lambda: self._go_on_to(after))

    def _file_after(self):
        """The file to show once the open one has gone from its folder."""
        return self._neighbour(1) or self._neighbour(-1)

    def _go_on_to(self, path):
        if path and os.path.exists(path):
            self.open_video(path)

    def reveal_current(self):
        """Open the open file's folder in Explorer with the file selected."""
        if not self.video_path:
            self.status.set("Open a video or picture first.")
            return
        if not os.path.exists(self.video_path):
            self.status.set(f"{os.path.basename(self.video_path)} isn't there any more.")
            return
        files.reveal([self.video_path])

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
        path = self.video_path
        if not path:
            return
        if not os.path.isdir(folder):
            self.status.set(f"The folder for {sort_keys.label(key)} isn't there any more: "
                            f"{folder}. Change it in Sort keys.")
            return
        after = self._file_after()

        def moved(done):
            if not done and not self.video_path:  # it's still here, so show it again
                self._go_on_to(path)

        # (The next one opens straight away, without waiting for a big file to be moved.)
        self.actions.move_to(path, folder, meanwhile=lambda: self._go_on_to(after), then=moved)

    def undo_sort(self):
        """Put the last sorted file back where it was, and open it (several files, moved
        together in the library, are just put back)."""
        def put_back(done):
            if len(done) == 1 and not self.busy:
                self._go_on_to(done[0][1])

        one = self.last_sort and len(self.last_sort) == 1
        self.actions.undo_move(then=put_back if one else None)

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
