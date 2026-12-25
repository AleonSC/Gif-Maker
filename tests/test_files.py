"""Renaming, moving and deleting: the open file from the editor, and files in the library."""

import os
import unittest
from unittest import mock

from gifmaker import files, markers, seen, sort_keys

from .ui import CTRL, FILES, SHIFT, AppTest


class FileTest(AppTest):
    def setUp(self):
        super().setUp()
        self.sorted = os.path.join(self.folder, "Sorted")
        os.mkdir(self.sorted)
        self.app._sort_keys_changed({"1": self.sorted})
        self.library.reload()

    def files(self):
        return [n for n in self.names() if n != "Sorted"]

    def keep_section(self):
        self.app.start_text.set("0:01.000")
        self.app.end_text.set("0:02.000")
        self.app.section_btn.invoke()
        self.assertEqual(self.app.sections, [(1.0, 2.0)])


class OpenFileTest(FileTest):
    """From the editor."""

    def rename(self, name):
        self.press("F2")
        entry = self.app.rename_entry
        self.assertIsNotNone(entry)
        entry.delete(0, "end")
        entry.insert(0, name)
        self.press("Return", entry)
        self.assertIsNone(self.app.rename_entry)

    def test_rename_keeps_the_work(self):
        self.open("a 1.mp4")
        markers.add(self.app.video_path, 1.5, "here")
        self.keep_section()
        self.app.start_text.set("0:00.500")
        self.app._seek(2.0)
        self.rename("new name")
        self.until(lambda: self.open_name == "new name.mp4", "renamed")
        self.assertIn("new name.mp4", self.names())
        self.assertNotIn("a 1.mp4", self.names())
        self.assertEqual(self.app.sections, [(1.0, 2.0)])
        self.assertEqual(self.app.start_text.get(), "0:00.500")
        self.assertAlmostEqual(self.app.position.get(), 2.0, places=2)
        self.assertEqual(markers.get(self.app.video_path), [(1.5, "here")])
        self.assertEqual(self.app.view, "editor")
        self.assertEqual(self.status, "Renamed to new name.mp4")

    def test_rename_refused(self):
        self.open("a 1.mp4")
        self.rename("what?")
        self.says("showerror", "can't contain")
        self.rename("a 2")
        self.says("showerror", "already exists")
        self.rename("a 1")  # no change
        self.press("F2")
        self.press("Escape", self.app.rename_entry)
        self.assertEqual(self.files(), sorted(FILES))
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_rename_failing_opens_it_again(self):
        self.open("a 1.mp4")
        with mock.patch.object(files, "rename_all", side_effect=OSError("in use")):
            self.rename("new name")
            self.until(lambda: self.asked, "gave up")
        self.says("showerror", "in use")
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_delete_opens_the_next(self):
        self.open("a 2.mp4")
        self.press("Delete")
        self.until(lambda: self.open_name == "a 10.mp4", "opened the next")
        self.says("askyesno", "a 2.mp4")
        self.assertNotIn("a 2.mp4", self.names())
        self.assertIn("Deleted a 2.mp4", self.status)

    def test_delete_the_last_opens_the_one_before(self):
        self.open("b 2.jpg")
        self.press("Delete")
        self.until(lambda: self.open_name == "b 1.png", "opened the one before")

    def test_delete_the_only_file(self):
        for name in FILES[1:]:
            os.remove(self.path(name))
        self.app.files_changed()
        self.open("a 1.mp4")
        self.press("Delete")
        self.until(lambda: "Deleted" in self.status, "deleted")
        self.assertIsNone(self.app.video_path)
        self.assertEqual(self.files(), [])

    def test_delete_asks_about_sections_and_no_keeps_it(self):
        self.open("a 1.mp4")
        self.keep_section()
        self.answers["askyesno"] = False
        self.press("Delete")
        self.says("askyesno", "1 section(s)")
        self.pump(0.2)
        self.assertEqual(self.files(), sorted(FILES))
        self.assertEqual(self.open_name, "a 1.mp4")
        self.assertEqual(len(self.app.sections), 1)

    def test_delete_waits_for_the_file(self):
        self.open("a 1.mp4")
        real, tries = files.send_to_trash, []

        def busy_at_first(path, **options):
            tries.append(path)
            if len(tries) < 3:
                raise PermissionError("in use")
            real(path, **options)

        with mock.patch.object(files, "send_to_trash", busy_at_first):
            self.press("Delete")
            self.until(lambda: self.open_name == "a 2.mp4", "opened the next")
        self.assertEqual(len(tries), 3)
        self.assertNotIn("a 1.mp4", self.names())

    def test_sort_key_moves_it_and_opens_the_next(self):
        self.open("a 1.mp4")
        seen.mark(self.path("a 1.mp4"), seen.SEEN)
        self.press("1")
        self.until(lambda: self.names(os.listdir(self.sorted)) == ["a 1.mp4"], "moved")
        self.until(lambda: "Ctrl+Z" in self.status, "said so")
        self.assertEqual(self.open_name, "a 2.mp4")
        self.assertTrue(seen.is_seen(os.path.join(self.sorted, "a 1.mp4"), look_further=False))
        self.press("Control-z")
        self.until(lambda: self.open_name == "a 1.mp4", "put back and opened")
        self.assertEqual(os.listdir(self.sorted), [])
        self.assertEqual(self.files(), sorted(FILES))
        self.assertIn("Put a 1.mp4 back", self.status)
        self.press("Control-z")  # nothing more to undo
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_sort_quickly(self):
        self.open("a 1.mp4")
        for name in FILES[1:4]:
            self.press("1")
            self.assertEqual(self.open_name, name)  # without waiting for the move
        self.until(lambda: len(os.listdir(self.sorted)) == 3, "moved")
        self.assertEqual(self.names(os.listdir(self.sorted)), sorted(FILES[:3]))

    def test_sort_a_name_thats_taken(self):
        with open(os.path.join(self.sorted, "a 1.mp4"), "w") as f:
            f.write("another")
        self.open("a 1.mp4")
        self.press("1")
        self.until(lambda: len(os.listdir(self.sorted)) == 2, "moved")
        self.assertEqual(self.names(os.listdir(self.sorted)), ["a 1 (2).mp4", "a 1.mp4"])

    def test_sort_refused(self):
        self.open("a 1.mp4")
        self.app.busy = True
        self.press("1")
        self.assertIn("Wait for the save", self.status)
        self.app.busy = False
        os.rmdir(self.sorted)
        self.press("1")
        self.assertIn("isn't there any more", self.status)
        self.app._sort_keys_changed({"1": self.folder})
        self.press("1")
        self.assertIn("already in", self.status)
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_sort_asks_about_sections(self):
        self.open("a 1.mp4")
        self.keep_section()
        self.answers["askyesno"] = False
        self.press("1")
        self.says("askyesno", "section(s)")
        self.assertEqual(self.open_name, "a 1.mp4")
        self.answers["askyesno"] = True
        self.press("1")
        self.says("askyesno", "section(s)")  # just once: not again on opening the next
        self.until(lambda: os.listdir(self.sorted), "moved")

    def test_sort_failing_stays_put(self):
        for name in FILES[1:]:
            os.remove(self.path(name))
        self.app.files_changed()
        self.open("a 1.mp4")
        with mock.patch.object(files, "move_file", side_effect=OSError("disk full")):
            self.press("1")
            self.until(lambda: self.asked, "failed")
        self.says("showerror", "disk full")
        self.until(lambda: self.open_name == "a 1.mp4", "opened again")
        self.assertIsNone(self.app.last_sort)

    def test_sort_from_the_grid_player_too(self):
        self.open("a 1.mp4")
        self.app.open_grid()
        self.until(lambda: len(self.app.grid_window.tiles) == 1, "added to the grid")
        self.press("1")
        self.until(lambda: os.listdir(self.sorted), "moved")
        self.assertEqual(self.app.grid_window.tiles, [])

    def test_delete_from_the_grid_player_too(self):
        self.open("a 1.mp4")
        self.app.open_grid()
        self.until(lambda: len(self.app.grid_window.tiles) == 1, "added to the grid")
        self.press("Delete")
        self.until(lambda: self.open_name == "a 2.mp4", "opened the next")
        self.assertEqual(self.app.grid_window.tiles, [])

    def test_undo_when_its_gone(self):
        self.open("a 1.mp4")
        self.press("1")
        self.until(lambda: self.app.last_sort, "moved")
        os.remove(os.path.join(self.sorted, "a 1.mp4"))
        self.press("Control-z")
        self.assertIn("isn't", self.status)
        self.assertEqual(self.open_name, "a 2.mp4")

    def test_show_in_folder(self):
        with mock.patch.object(files, "reveal") as reveal:
            self.app.reveal_current()
            self.assertIn("Open a video", self.status)
            self.open("a 1.mp4")
            self.press("Control-e")
            reveal.assert_called_once_with([self.path("a 1.mp4")])

    def test_deleted_outside(self):
        self.open("a 1.mp4")
        os.remove(self.path("a 2.mp4"))
        self.press("Right")
        self.until(lambda: self.open_name == "a 10.mp4", "skipped it")


class LibraryFilesTest(FileTest):
    """From the library, one file or several."""

    def choose(self, *names):
        self.click(names[0])
        for name in names[1:]:
            self.click(name, CTRL)
        self.assertEqual(self.names(self.library.selection()), sorted(names))

    def test_move_several_and_back(self):
        self.choose("a 1.mp4", "a 10.mp4", "b 1.png")
        self.press("s")
        self.press("1")
        self.until(lambda: len(self.library.paths) == 2, "moved")
        self.assertEqual(len(os.listdir(self.sorted)), 3)
        self.assertIn("Moved 3 files", self.status)
        self.assertTrue(seen.is_seen(os.path.join(self.sorted, "b 1.png"), look_further=False))
        self.press("Control-z")
        self.until(lambda: len(self.library.paths) == len(FILES), "put back")
        self.assertEqual(os.listdir(self.sorted), [])
        self.assertIn("Put 3 files back", self.status)
        self.assertTrue(seen.is_seen(self.path("b 1.png"), look_further=False))

    def test_delete_several(self):
        self.click("a 1.mp4")
        self.click("a 10.mp4", SHIFT)
        self.press("Delete")
        self.until(lambda: len(self.library.paths) == 2, "deleted")
        self.says("askyesno", "these 3 files")
        self.assertEqual(self.files(), ["b 1.png", "b 2.jpg"])
        self.assertIn("Deleted 3 files", self.status)

    def test_some_cant_be_deleted(self):
        real = files.send_to_trash

        def stuck(path, **options):
            if path.endswith("a 2.mp4"):
                raise PermissionError("in use")
            real(path, **options)

        self.choose("a 1.mp4", "a 2.mp4", "b 1.png")
        with mock.patch.object(files, "send_to_trash", stuck):
            self.press("Delete")
            self.until(lambda: len(self.asked) == 2, "gave up on one")
        self.says("showerror", "1 of 3 files weren't deleted")
        self.assertEqual(self.files(), ["a 10.mp4", "a 2.mp4", "b 2.jpg"])
        self.assertFalse(self.app.actions.working)

    def test_rename(self):
        self.choose("a 2.mp4")
        self.answers["askstring"] = "z"
        self.press("F2")
        self.until(lambda: self.library.selected == self.path("z.mp4"), "renamed and selected")

    def test_rename_the_open_file_stays_in_the_library(self):
        self.open("a 2.mp4")
        self.press("Escape")
        self.assertEqual(self.app.view, "library")
        self.answers["askstring"] = "z"
        self.press("F2")
        self.until(lambda: self.open_name == "z.mp4", "renamed")
        self.assertEqual(self.app.view, "library")

    def test_move_the_open_file(self):
        self.open("a 2.mp4")
        self.keep_section()
        self.press("Escape")
        self.press("1")
        self.until(lambda: os.listdir(self.sorted), "moved")
        self.says("askyesno", "section(s)")
        self.assertIsNone(self.app.video_path)

    def test_copy_and_move_to_a_folder(self):
        self.answers["askdirectory"] = self.sorted
        self.choose("a 1.mp4", "b 1.png")
        self.app.actions.move_or_copy(self.library.selection(), True)
        self.until(lambda: "Copied 2 files" in self.status, "copied")
        self.assertEqual(self.files(), sorted(FILES))
        self.app.actions.move_or_copy(self.library.selection(), False)
        self.until(lambda: "Moved 2 files" in self.status, "moved")
        self.assertEqual(len(os.listdir(self.sorted)), 4)  # beside the copies, as "(2)"
        self.assertEqual(len(self.library.paths), 3)

    def test_copy_paths(self):
        self.choose("a 1.mp4", "b 1.png")
        self.app.actions.copy_path(self.library.selection())
        self.assertEqual(self.root.clipboard_get().splitlines(),
                         [self.path("a 1.mp4"), self.path("b 1.png")])

    def test_undo_a_group_from_the_editor(self):
        self.choose("a 1.mp4", "a 2.mp4")
        self.press("1")
        self.until(lambda: len(self.library.paths) == 3, "moved")
        self.open("b 1.png")
        self.press("Control-z")
        self.until(lambda: "Put 2 files back" in self.status, "put back")
        self.assertEqual(self.files(), sorted(FILES))
        self.assertEqual(self.open_name, "b 1.png")


class SortKeyTest(unittest.TestCase):
    def test_order(self):
        keys = {"F4": "d", "b": "c", "2": "b", "1": "a"}
        self.assertEqual([k for k, _ in sort_keys.ordered(keys)], ["1", "2", "b", "F4"])
