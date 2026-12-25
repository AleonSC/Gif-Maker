"""Saving: animations, videos and snapshots, through the windows a person would use."""

import os
import tkinter as tk
from unittest import mock

from gifmaker import captions, files, markers
from gifmaker.export_dialog import ExportDialog

from .ui import AppTest


class SaveTest(AppTest):
    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.folder, "Saved")
        os.mkdir(self.out)
        self.app.show_folder.set(False)
        self.app.transform = {"rotate": 0, "flip": False, "crop": (0.0, 0.0, 1.0, 1.0)}
        self.open("a 1.mp4")

    def clip(self, start, end, section=False):
        self.app.start_text.set(start)
        self.app.end_text.set(end)
        if section:
            self.app.section_btn.invoke()

    def save(self, button, name, choice=0, rotate=0, **options):
        """Press button, choose the options and Save in the window that opens, and wait."""
        self.answers["asksaveasfilename"] = os.path.join(self.out, name)
        button.invoke()
        self.root.update()
        dialog, = [w for w in self.windows(ExportDialog)]
        for option, value in options.items():
            var = getattr(dialog, option)
            self.assertIsInstance(var, tk.Variable)
            var.set(value)
        if choice:
            dialog.choice.set(choice)
            dialog._choice_changed()
        if rotate:
            dialog._rotate(rotate)
        self.app.status.set("")
        dialog._save()
        self.until(lambda: not self.app.busy and self.status.startswith(("Saved", "Failed")),
                   "saved", 60)

    def saved(self):
        return self.names(os.listdir(self.out))

    def test_gif(self):
        self.clip("0:01.000", "0:02.000")
        self.save(self.app.make_btn, "x.gif")
        info = self.probe(os.path.join(self.out, "x.gif"))
        self.assertAlmostEqual(info.duration, 1.0, delta=0.15)

    def test_gif_of_each_section(self):
        self.clip("0:00.500", "0:01.000", section=True)
        self.clip("0:02.000", "0:02.500", section=True)
        self.save(self.app.make_btn, "x.gif", choice=1)
        self.assertEqual(self.saved(), ["x 1.gif", "x 2.gif"])
        self.assertIn("Saved 2 files", self.status)

    def test_video_of_the_clip(self):
        self.clip("0:01.000", "0:03.000")
        self.save(self.app.video_btn, "x.mp4", rotate=90)
        info = self.probe(os.path.join(self.out, "x.mp4"))
        self.assertAlmostEqual(info.duration, 2.0, delta=0.15)
        self.assertEqual((info.width, info.height), (180, 320))
        self.assertTrue(info.has_audio)

    def test_video_of_the_sections_keeps_markers_and_captions(self):
        markers.add(self.app.video_path, 2.5, "here")
        captions.put(self.app.video_path, [(2.0, 3.0, "Hello")], "en", "small")
        self.app._markers_changed()
        self.clip("0:00.000", "0:01.000", section=True)
        self.clip("0:02.000", "0:03.000", section=True)
        self.save(self.app.video_btn, "x.mp4")
        path = os.path.join(self.out, "x.mp4")
        self.assertAlmostEqual(self.probe(path).duration, 2.0, delta=0.15)
        self.assertEqual(markers.get(path), [(1.5, "here")])
        self.assertEqual([tuple(c) for c in captions.get(path)], [(1.0, 2.0, "Hello")])

    def test_not_over_the_video_itself(self):
        self.app._save_video(("The clip", [(0.0, 1.0)], False), self.app.transform)
        self.assertEqual(self.asked[-1][0], "asksaveasfilename")
        self.answers["asksaveasfilename"] = self.path("a 1.mp4")
        self.app._save_video(("The clip", [(0.0, 1.0)], False), self.app.transform)
        self.says("showerror", "different file name")
        self.assertFalse(self.app.busy)

    def test_snapshot(self):
        self.app._seek(1.0)
        self.save(self.app.snap_btn, "x.png")
        info = self.probe(os.path.join(self.out, "x.png"))
        self.assertEqual((info.width, info.height), (320, 180))

    def test_shows_what_was_saved(self):
        self.app.show_folder.set(True)
        with mock.patch.object(files, "reveal") as reveal:
            self.save(self.app.snap_btn, "x.png")
            reveal.assert_called_once_with([os.path.join(self.out, "x.png")])
            self.clip("0:00.000", "0:00.500")
            self.save(self.app.video_btn, "x.mp4")
            reveal.assert_called_with([os.path.join(self.out, "x.mp4")])

    def test_copy_of_a_picture(self):
        self.open("b 1.png")
        self.app.rotate_picture(90)
        self.save(self.app.copy_btn, "x.png")
        self.assertEqual(self.probe(os.path.join(self.out, "x.png")).width, 120)
        self.assertEqual(self.probe(self.path("b 1.png")).width, 200)

    def test_cancel(self):
        from gifmaker import ffmpeg_tools as ff
        dst = os.path.join(self.out, "x.mp4")
        cmd = ff.build_clip_command(self.app.ffmpeg, self.app.video_path, dst, [(0.0, 4.0)], True,
                                    pre_vf="scale=3840:-2")
        self.app._run([(cmd, 4.0, dst)], "Video")
        self.assertTrue(self.app.busy)
        self.assertTrue(self.app.cancel_btn.winfo_manager())
        self.assertIn("disabled", self.app.make_btn.state())
        self.app.cancel()
        self.until(lambda: not self.app.busy, "stopped")
        self.assertIn("Cancelled", self.status)
        self.assertFalse(self.app.cancel_btn.winfo_manager())
