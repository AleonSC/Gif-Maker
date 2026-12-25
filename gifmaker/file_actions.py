"""What can be done to files from the library or its right-click menu: mark them seen or
unseen, rename, move or copy them, show them in Explorer, copy their paths, delete them.

Each takes a file's path, or a list of them (but for rename). Anything reading a file (the
editor, the library's preview, the grid player...) lets go of it first (app.let_go), and
app.files_changed() is called afterwards so every list of the folder is refreshed.
"""

import os
import shutil
import sys
import threading
from tkinter import filedialog, messagebox

from . import files
from . import seen
from . import theme
from . import ui_thread

LISTED = 5  # files named in a question or a message; the rest are counted


def same(a, b):
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == \
        os.path.normcase(os.path.abspath(b))


def as_list(paths):
    return [paths] if isinstance(paths, str) else list(paths or ())


def described(paths):
    """The file's name, or how many there are: "clip.mp4", "5 files"."""
    return os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} files"


class FileActions:
    def __init__(self, app):
        self.app = app
        self.working = False  # going through several files, which shouldn't be changed now

    def _status(self, text):
        self.app.status.set(text)

    def usable(self, paths):
        """The ones of paths that can be changed now, as a list ([], with the reason shown,
        if there are none)."""
        paths = as_list(paths)
        if not paths:
            return []
        if self.app.busy:
            self._status("Wait for the save to finish (or cancel it) first.")
            return []
        if self.working:
            self._status("Wait for the other files to be done first.")
            return []
        there = [p for p in paths if os.path.exists(p)]
        if not there:
            self._status(f"{os.path.basename(paths[0])} isn't there any more."
                         if len(paths) == 1 else "Those files aren't there any more.")
        return there

    # ------------------------------------------------------------- marks
    def mark(self, paths, state):
        """Mark files seen or unseen; kept between sessions."""
        paths = as_list(paths)
        if paths:
            seen.mark_all(paths, state)
            self.app.marks_changed(paths)
            self._status(f"Marked {described(paths)} as {state}.")

    # ------------------------------------------------------------ simple
    def reveal(self, paths):
        paths = self.usable(paths)
        if paths:
            files.reveal(paths)

    def copy_path(self, paths):
        paths = as_list(paths)
        if paths:
            root = self.app.root
            root.clipboard_clear()
            root.clipboard_append("\n".join(os.path.abspath(p) for p in paths))
            self._status(f"Copied the path of {described(paths)}." if len(paths) == 1
                         else f"Copied the paths of {described(paths)}.")

    def _is_open(self, paths):
        return any(same(p, self.app.video_path) for p in paths)

    def _failed(self, title, was_not, failed, total):
        """Say which files something couldn't be done to: [(path, error)]."""
        if len(failed) == total == 1:
            text = f"{os.path.basename(failed[0][0])} {was_not[0]}:\n{failed[0][1]}"
        else:
            text = f"{len(failed)} of {total} files {was_not[1]}:\n\n" + "\n".join(
                f"{os.path.basename(p)}: {e}" for p, e in failed[:LISTED])
            if len(failed) > LISTED:
                text += f"\nand {len(failed) - LISTED} more"
        messagebox.showerror(title, text, parent=self.app.root)

    # ------------------------------------------------------------ delete
    def delete(self, paths, ask=True):
        paths = self.usable(paths)
        if not paths:
            return
        if ask:
            if len(paths) == 1:
                text = f"Delete “{os.path.basename(paths[0])}”?"
            else:
                text = f"Delete these {len(paths)} files?\n\n" + "\n".join(
                    os.path.basename(p) for p in paths[:LISTED])
                if len(paths) > LISTED:
                    text += f"\nand {len(paths) - LISTED} more"
            text += f"\n\n{files.where_it_goes(len(paths))}"
            if self._is_open(paths) and self.app.sections:
                text += f"\n\nYour {len(self.app.sections)} section(s) will be lost too."
            if not messagebox.askyesno("Delete file" if len(paths) == 1 else "Delete files",
                                       text, icon="warning", parent=self.app.root):
                return
        if self._is_open(paths):
            self.app.sections = []  # already confirmed
        self.app.let_go(paths)
        self.working = len(paths) > 1
        self._delete_next(paths, 0, [], tries=15)

    def _delete_next(self, paths, i, failed, tries):
        """Delete paths[i] and then the rest, one at a time so the window doesn't freeze."""
        if i == len(paths):
            self._deleted(paths, failed)
            return
        if len(paths) > 1:
            self._status(f"Deleting {i + 1} of {len(paths)}...")
        try:
            files.send_to_trash(paths[i], note=False)
        except OSError as e:
            if os.path.exists(paths[i]):
                if tries > 0:  # still being let go of
                    self.app.root.after(150, lambda: self._delete_next(paths, i, failed, tries - 1))
                    return
                failed.append((paths[i], e))
        if len(paths) == 1:
            self._deleted(paths, failed)
        else:
            self.app.root.after(1, lambda: self._delete_next(paths, i + 1, failed, tries=3))

    def _deleted(self, paths, failed):
        self.working = False
        kept = {path for path, _ in failed}
        gone = [p for p in paths if p not in kept]
        files.note_deleted(gone)
        self.app.files_changed()
        if gone:
            it = "it's" if len(gone) == 1 else "they're"
            recycled = f" ({it} in the Recycle Bin)" if sys.platform == "win32" else ""
            self._status(f"Deleted {described(gone)}{recycled}.")
        if failed:
            self._failed("Couldn't delete", ("wasn't deleted", "weren't deleted"),
                         failed, len(paths))

    # ------------------------------------------------------ move and copy
    def _each(self, paths, doing, do, on_done):
        """do(path) for each path in the background, saying how far it is; then
        on_done([(path, what do returned)], [(path, error)])."""
        several = len(paths) > 1
        self.working = self.working or several

        def work():
            done, failed = [], []
            for i, path in enumerate(paths):
                at = f"{i + 1} of {len(paths)}" if several else os.path.basename(path)
                ui_thread.call(lambda at=at: self._status(f"{doing} {at}..."))
                try:
                    done.append((path, do(path)))
                except Exception as e:  # noqa: BLE001 - shown at the end, and the rest go on
                    failed.append((path, e))
            ui_thread.call(lambda: finish(done, failed))

        def finish(done, failed):
            if several:
                self.working = False
            on_done(done, failed)

        threading.Thread(target=work, daemon=True).start()

    def move_or_copy(self, paths, copy):
        """Ask for a folder, then move (or copy) paths there."""
        paths = self.usable(paths)
        if not paths:
            return
        last = theme.load_setting("quick_look_folder", "") or os.path.dirname(paths[0])
        folder = filedialog.askdirectory(parent=self.app.root, initialdir=last,
                                         title=("Copy" if copy else "Move") + " to this folder")
        if not folder:
            return
        theme.save_setting("quick_look_folder", folder)
        (self.copy_to if copy else self.move_to)(paths, folder)

    def move_to(self, paths, folder):
        paths = self.usable(paths)
        if not paths:
            return
        if not os.path.isdir(folder):
            self._status(f"That folder isn't there any more: {folder}")
            return
        elsewhere = [p for p in paths if not same(os.path.dirname(os.path.abspath(p)), folder)]
        if not elsewhere:
            self._status("It's already in that folder." if len(paths) == 1
                         else "They're already in that folder.")
            return
        if self._is_open(elsewhere):
            if self.app.sections and not messagebox.askyesno(
                    "Move file", f"Moving {os.path.basename(self.app.video_path)} clears your "
                    f"{len(self.app.sections)} section(s). Move it anyway?", parent=self.app.root):
                return
            self.app.sections = []
        self.app.let_go(elsewhere)

        def move(path):
            dst = files.free_name(folder, os.path.basename(path))
            files.move_file(path, dst, note=False)
            return dst

        self._each(elsewhere, "Moving", move, lambda done, failed: self._moved(
            done, failed, os.path.basename(os.path.normpath(folder)) or folder))

    def _moved(self, done, failed, where):
        files.note_moved(done)
        if done:
            self.app.last_sort = done  # Ctrl+Z puts them back
        self.app.files_changed()
        if done:
            them = "it" if len(done) == 1 else "them"
            self._status(f"Moved {described([src for src, _ in done])} to {where}  "
                         f"(Ctrl+Z puts {them} back).")
        if failed:
            self._failed("Couldn't move", ("wasn't moved", "weren't moved"), failed,
                         len(done) + len(failed))

    def undo_move(self):
        """Ctrl+Z: put the files that were last moved back where they were."""
        if not self.app.last_sort or not self.usable([dst for _, dst in self.app.last_sort]):
            return
        was = {dst: src for src, dst in self.app.last_sort if os.path.exists(dst)}
        self.app.last_sort = None
        self.app.let_go(list(was))

        def put_back(path):
            src = was[path]
            back = files.free_name(os.path.dirname(src), os.path.basename(src))
            files.move_file(path, back, note=False)
            return back

        self._each(list(was), "Putting back", put_back, self._put_back)

    def _put_back(self, done, failed):
        files.note_moved(done)
        self.app.files_changed()
        if done:
            back = [dst for _, dst in done]
            self.app.library.put_back(back)
            self._status(f"Put {described(back)} back.")
        if failed:
            self._failed("Couldn't put back", ("wasn't put back", "weren't put back"), failed,
                         len(done) + len(failed))

    def copy_to(self, paths, folder):
        paths = self.usable(paths)
        if not paths:
            return

        def copy(path):
            return shutil.copy2(path, files.free_name(folder, os.path.basename(path)))

        self._each(paths, "Copying", copy, lambda done, failed: self._copied(done, failed, folder))

    def _copied(self, done, failed, folder):
        self.app.files_changed()
        if done:
            self._status(f"Copied {described([src for src, _ in done])} to {folder}.")
        if failed:
            self._failed("Couldn't copy", ("wasn't copied", "weren't copied"), failed,
                         len(done) + len(failed))

    # ------------------------------------------------------------ rename
    def rename(self, path, name, on_done=None):
        """Rename path to name (without the extension, which stays). on_done(new path)
        runs once it's renamed."""
        if not self.usable(path):
            return
        name = name.strip().rstrip(".")
        folder = os.path.dirname(os.path.abspath(path))
        old = os.path.basename(path)
        stem, ext = os.path.splitext(old)
        if not name or name == stem:
            return
        if any(c in files.INVALID_NAME_CHARS or ord(c) < 32 for c in name):
            messagebox.showerror("Can't rename", "A file name can't contain any of these: "
                                 + " ".join(files.INVALID_NAME_CHARS), parent=self.app.root)
            return
        new = name + ext
        if os.path.exists(os.path.join(folder, new)) and \
                os.path.normcase(new) != os.path.normcase(old):
            messagebox.showerror("Can't rename", f"“{new}” already exists in this "
                                 "folder.", parent=self.app.root)
            return
        reopen = self.app.let_go(path)
        self._rename_when_free(folder, old, new, reopen, on_done, tries=15)

    def _rename_when_free(self, folder, old, new, reopen, on_done, tries):
        try:
            files.rename_all(folder, [(old, new)])
        except OSError as e:
            if tries > 0 and not isinstance(e, FileExistsError):
                self.app.root.after(150, lambda: self._rename_when_free(
                    folder, old, new, reopen, on_done, tries - 1))
                return
            reopen({})
            messagebox.showerror("Couldn't rename", str(e), parent=self.app.root)
            return
        new_path = os.path.join(folder, new)
        reopen({os.path.normcase(os.path.join(folder, old)): new_path})
        self.app.files_changed()
        self._status(f"Renamed to {new}")
        if on_done:
            on_done(new_path)
