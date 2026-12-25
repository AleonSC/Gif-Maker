"""The library: listing, choosing, marks, filters and folders; and starting and closing."""

import os
import shutil
import tkinter as tk
from unittest import mock

from gifmaker import seen, ui_thread

from .ui import CTRL, FILES, PICTURES, SHIFT, VIDEOS, AppTest


class LibraryTest(AppTest):
    def listed(self):
        return [os.path.basename(p) for p in self.library.paths]

    def test_in_order(self):
        self.assertEqual(self.app.view, "library")
        self.assertEqual(self.listed(), list(FILES))

    def test_choose(self):
        self.click("a 1.mp4")
        self.click("a 10.mp4", SHIFT)
        self.assertEqual(self.names(self.library.selection()), sorted(VIDEOS))
        self.click("a 2.mp4", CTRL)
        self.assertEqual(self.names(self.library.selection()), ["a 1.mp4", "a 10.mp4"])
        self.press("Control-a")
        self.assertEqual(len(self.library.selection()), len(FILES))
        self.click("b 1.png")
        self.assertEqual(self.names(self.library.selection()), ["b 1.png"])

    def test_open_with_a_key(self):
        self.click("a 2.mp4")
        self.press("Return")
        self.assertEqual((self.app.view, self.open_name), ("editor", "a 2.mp4"))

    def test_marks(self):
        self.click("a 1.mp4")
        self.click("a 2.mp4", CTRL)
        self.press("s")
        self.assertTrue(seen.is_seen(self.path("a 1.mp4")))
        self.assertTrue(seen.is_seen(self.path("a 2.mp4")))
        self.library.mark_filter.set("unseen")
        self.root.update()
        self.assertNotIn("a 2.mp4", self.listed())
        self.assertIn("b 1.png", self.listed())

    def test_only_pictures(self):
        self.library.kind_filter.set("pictures")
        self.root.update()
        self.assertEqual(self.listed(), list(PICTURES))

    def test_folders(self):
        inner = self.path("inner")
        os.mkdir(inner)
        shutil.copy2(self.path("b 1.png"), inner)
        self.library.reload()
        self.library.step_into(inner)
        self.assertEqual(self.library.folder, inner)
        self.assertEqual(self.listed(), ["b 1.png"])
        self.library.go_up()
        self.assertEqual(self.library.folder, self.folder)

    def test_a_file_added_outside(self):
        shutil.copy2(self.path("b 1.png"), self.path("c.png"))
        self.app.files_changed()
        self.assertIn("c.png", self.listed())

    def test_drop_files(self):
        self.app._on_drop(mock.Mock(data=f"{{{self.path('a 2.mp4')}}}"))
        self.until(lambda: self.open_name == "a 2.mp4", "opened")


class ClosingTest(AppTest):
    def test_close(self):
        self.open("a 1.mp4")
        self.app.toggle_play()
        self.app.open_grid()
        self.app.open_sequence()
        self.root.update()
        self.app.close()
        with self.assertRaises(tk.TclError):
            self.root.winfo_exists()


class ClosingEarlyTest(AppTest):
    def test_late_thumbnails_are_dropped(self):
        late = []
        with mock.patch.object(ui_thread, "call", late.append):
            for name in FILES:
                shutil.copy2(self.path(name), self.path(f"new {name}"))
            self.app.files_changed()
            self.until(lambda: late, "made one")
            self.app.close()
        for thumbnail_ready in late:
            thumbnail_ready()  # (it would fail if it still tried to draw)
