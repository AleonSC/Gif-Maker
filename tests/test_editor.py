"""The editor: playing, the clip and sections, the tabs, zoom, pictures, slideshow and keys."""

import os
from unittest import mock

from gifmaker import captions, markers, settings_window, theme
from gifmaker import picture_edit as pe

from .ui import FFMPEG, FILES, SECONDS, AppTest


class VideoTest(AppTest):
    def setUp(self):
        super().setUp()
        self.open("a 1.mp4")

    def set_clip(self, start, end):
        self.app.start_text.set(start)
        self.app.end_text.set(end)

    def test_opened(self):
        self.assertEqual(self.app.view, "editor")
        self.assertAlmostEqual(self.app.duration, SECONDS, delta=0.1)
        self.assertEqual((self.app.video_width, self.app.video_height), (320, 180))
        self.assertTrue(self.app.has_audio)
        self.assertEqual(self.app.file_label.cget("text"), "a 1.mp4")
        self.assertTrue(self.app.play_bar.winfo_ismapped())
        self.assertFalse(self.app.pic_bar.winfo_ismapped())
        self.open("a 10.mp4")
        self.assertFalse(self.app.has_audio)

    def test_play_and_pause(self):
        self.press("space")
        self.until(lambda: self.app.playing and self.app.position.get() > 0.2, "played")
        self.assertIn("Pause", self.app.play_btn.cget("text"))
        self.press("space")
        self.assertFalse(self.app.playing)
        self.assertIn("Play", self.app.play_btn.cget("text"))

    def test_plays_the_clip_round_and_round(self):
        self.set_clip("0:01.000", "0:01.400")
        self.app.clip_btn.invoke()
        real, starts = self.app._start_playback, []
        with mock.patch.object(self.app, "_start_playback",
                               lambda *a, **k: (starts.append(a), real(*a, **k))):
            self.until(lambda: len(starts) >= 2, "went round")
        self.assertEqual(starts[0][:2], (1.0, 1.4))
        self.app.clip_btn.invoke()
        self.assertFalse(self.app.playing)

    def test_loop_the_whole_video(self):
        self.app.loop_video.set(True)
        self.addCleanup(self.app.loop_video.set, False)
        self.app._seek(SECONDS - 0.4)
        self.app.toggle_play()
        self.until(lambda: self.app.playing and 0.05 < self.app.position.get() < 2, "went round")

    def test_steps(self):
        self.app._seek(1.0)
        for key, where in (("Shift-Right", 1.04), ("Shift-Left", 1.0)):
            self.press(key)
            self.assertAlmostEqual(self.app.position.get(), where, places=3)
        self.app.step(1)
        self.assertAlmostEqual(self.app.position.get(), 2.0, places=3)
        self.app.step(100)
        self.assertLessEqual(self.app.position.get(), self.app.duration)

    def test_set_the_clip(self):
        self.app._seek(1.0)
        self.press("bracketleft")
        self.app._seek(3.0)
        self.press("bracketright")
        self.assertEqual(self.app._range(), (1.0, 3.0))
        self.assertIn("2.00 s", self.app.length_label.cget("text"))
        self.app._seek(3.5)
        self.press("bracketleft")  # past the end: that moves out of the way
        self.assertEqual(self.app._range()[0], 3.5)
        self.assertAlmostEqual(self.app._range()[1], self.app.duration, places=2)
        self.app.goto_start()
        self.assertEqual(self.app.position.get(), 3.5)
        self.app._seek(0.5)
        self.press("bracketright")
        self.assertEqual(self.app._range(), (0.0, 0.5))

    def test_clip_that_makes_no_sense(self):
        self.set_clip("soon", "0:02.000")
        self.assertIsNone(self.app._valid_range())
        self.says("showerror", "must be times")
        self.set_clip("0:03.000", "0:02.000")
        self.assertIsNone(self.app._valid_range())
        self.says("showerror", "after Start")

    def test_drag_the_clip_on_the_timeline(self):
        self.set_clip("0:01.000", "0:02.000")
        self.app._on_marker("start", 3.0, False)  # can't pass the end
        self.assertAlmostEqual(self.app._range()[0], 1.96, places=2)
        self.app._on_marker("end", 3.0, True)
        self.assertEqual(self.app._range()[1], 3.0)
        self.assertEqual(self.app.position.get(), 3.0)

    def test_sections(self):
        for start, end in (("0:00.500", "0:01.000"), ("0:02.000", "0:03.000")):
            self.set_clip(start, end)
            self.app.section_btn.invoke()
        self.assertEqual(self.app.sections, [(0.5, 1.0), (2.0, 3.0)])
        self.assertEqual(self.app.tab_buttons["Sections"].cget("text"), "Sections 2")
        self.assertIn("1.50 s in all", self.app.section_label.cget("text"))
        self.app._select_section(0)
        self.assertEqual(self.app.start_text.get(), "0:00.500")
        self.set_clip("0:00.250", "0:01.000")  # moves the section
        self.assertEqual(self.app.sections[0], (0.25, 1.0))
        self.app.section_btn.invoke()  # "Done"
        self.assertIsNone(self.app.section_sel)
        self.app._select_section(1)
        self.app.remove_section_btn.invoke()
        self.assertEqual(self.app.sections, [(0.25, 1.0)])
        self.answers["askyesno"] = False
        self.app.clear_sections_btn.invoke()
        self.assertEqual(len(self.app.sections), 1)
        self.answers["askyesno"] = True
        self.app.clear_sections_btn.invoke()
        self.assertEqual(self.app.sections, [])

    def test_sections_are_asked_about(self):
        self.app.section_btn.invoke()
        self.answers["askyesno"] = False
        self.press("Right")
        self.says("askyesno", "section")
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_markers(self):
        self.answers["askstring"] = "look"
        self.app._seek(1.5)
        self.press("m")
        self.assertEqual(markers.get(self.app.video_path), [(1.5, "look")])
        self.assertEqual(self.app.edit_tab.get(), "Markers")
        self.assertEqual(self.app.tab_buttons["Markers"].cget("text"), "Markers 1")
        self.app._seek(0)
        self.app._goto_flag(0)
        self.assertEqual(self.app.position.get(), 1.5)
        self.app.show_markers()
        self.root.update()
        self.assertEqual(self.app.markers_window.marks, [(1.5, "look")])
        self.app.markers_window.destroy()
        self.assertIsNone(self.app.markers_window)

    def test_captions(self):
        captions.put(self.app.video_path, [(0.0, 1.0, "First"), (2.0, 3.0, "Second")], "en", "small")
        self.app._captions_changed()
        self.assertEqual(self.app.tab_buttons["Captions"].cget("text"), "Captions 2")

        def drawn():
            return self.app.canvas.itemcget(self.app.caption_items[-1], "text")

        self.app._seek(2.5)
        self.assertEqual(drawn(), "Second")
        self.app._seek(1.5)
        self.assertEqual(drawn(), "")
        self.answers["asksaveasfilename"] = self.path("words.srt")
        self.app.export_srt()
        with open(self.path("words.srt"), encoding="utf-8") as f:
            self.assertIn("00:00:02,000 --> 00:00:03,000\nSecond", f.read())
        self.app.show_captions_list()
        self.root.update()
        self.app.captions_window.destroy()
        self.assertIsNone(self.app.captions_window)

    def test_tabs(self):
        for name in ("Markers", "Captions", "Sections"):
            self.app.tab_buttons[name].invoke()
            self.root.update()
            shown = [n for n, f in self.app.tab_controls.items() if f.winfo_ismapped()]
            self.assertEqual(shown, [name])
            self.assertEqual(theme.load_setting("edit_tab", ""), name)

    def test_zoom(self):
        canvas = self.app.canvas
        at = {"x": canvas.winfo_width() // 2, "y": canvas.winfo_height() // 2}
        for _ in range(3):
            self.app._wheel_zoom(mock.Mock(num=4, delta=120, **at))
        self.assertGreater(self.app.zoom[2], 1.5)
        (x, y, w, h), _size = self.app._region()
        self.assertAlmostEqual(x + w / 2, 160, delta=3)  # still around the middle
        self.assertAlmostEqual(y + h / 2, 90, delta=3)
        self.pump(0.4)
        for _ in range(3):
            self.app._wheel_zoom(mock.Mock(num=5, delta=-120, **at))
        self.assertIsNone(self.app.zoom)

    def test_volume_and_speed(self):
        self.addCleanup(lambda: (self.app.loudness.set(100), self.app._volume_changed()))
        for level, gain in ((0, (0, 1)), (50, (0.5, 1)), (100, (1, 1)), (150, (1, 4))):
            self.app.loudness.set(level)
            self.app._volume_changed()
            volume, boost = self.app.gain_settings()
            self.assertAlmostEqual(volume, gain[0], places=2)
            self.assertAlmostEqual(boost, gain[1], places=2)
        self.app.play_speed.set("2×")
        self.addCleanup(self.app.play_speed.set, "1×")
        self.assertEqual(self.app._play_speed(), 2)

    def test_fullscreen(self):
        self.press("F11")
        self.pump(0.3)
        self.assertTrue(self.app.fullscreen)
        self.assertFalse(self.app.edit_frame.winfo_ismapped())
        self.press("Escape")
        self.pump(0.3)
        self.assertFalse(self.app.fullscreen)
        self.assertTrue(self.app.edit_frame.winfo_ismapped())
        self.assertEqual(self.app.view, "editor")

    def test_back_to_the_library_and_in_again(self):
        self.app._seek(2.0)
        self.set_clip("0:01.000", "0:02.000")
        self.press("Escape")
        self.assertEqual(self.app.view, "library")
        self.assertEqual(self.library.selected, self.path("a 1.mp4"))
        self.library.open_in_editor(self.library.selected)
        self.assertEqual(self.app.view, "editor")
        self.assertEqual(self.app.position.get(), 2.0)
        self.assertEqual(self.app._range(), (1.0, 2.0))

    def test_neighbours(self):
        for name in FILES[1:]:
            self.press("Right")
            self.assertEqual(self.open_name, name)
        self.press("Right")
        self.assertEqual(self.open_name, FILES[-1])
        self.press("Left")
        self.assertEqual(self.open_name, FILES[-2])

    def test_files_panel(self):
        self.app.toggle_files()
        self.root.update()
        self.assertTrue(self.app.files_shown)
        self.assertEqual([os.path.basename(p) for p in self.app.browser.paths], list(FILES))
        self.app.toggle_files()
        self.assertFalse(self.app.files_shown)

    def test_slideshow(self):
        self.app.slide_seconds.set(1)
        self.app.slide_videos.set(False)
        self.press("F5")
        self.assertTrue(self.app.slideshow)
        self.until(lambda: self.open_name == "a 2.mp4", "went on by itself")
        self.press("F5")
        self.assertFalse(self.app.slideshow)

    def test_slideshow_waits_for_the_video(self):
        self.app.slide_seconds.set(1)
        self.app.slide_videos.set(True)
        self.app.toggle_slideshow()
        self.until(lambda: self.app.playing, "played it")
        self.pump(1.2)
        self.assertEqual(self.open_name, "a 1.mp4")
        self.until(lambda: self.open_name == "a 2.mp4", "went on at the end")
        self.app.stop_slideshow()

    def test_dark_and_light(self):
        for dark in (False, True):
            theme.apply(self.root, dark)
            self.root.update()
            self.assertEqual(str(self.app.timeline.cget("bg")), theme.colors["bg"])

    def test_a_file_that_isnt_a_video(self):
        with open(self.path("broken.mp4"), "w") as f:
            f.write("not a video")
        self.app.open_video(self.path("broken.mp4"))
        self.assertEqual(len(self.asked), 1)
        self.asked.clear()
        self.assertEqual(self.open_name, "a 1.mp4")

    def test_closing_a_file(self):
        self.app.clear_video()
        self.assertIsNone(self.app.video_path)
        self.press("space")
        self.press("bracketleft")
        self.press("Delete")
        self.assertFalse(self.app.playing)
        self.assertEqual(self.asked, [])


class PictureTest(AppTest):
    def setUp(self):
        super().setUp()
        self.open("b 1.png")

    def test_opened(self):
        self.assertTrue(self.app.is_image)
        self.assertTrue(self.app.pic_bar.winfo_ismapped())
        self.assertFalse(self.app.play_bar.winfo_ismapped())
        self.press("space")
        self.press("m")
        self.assertFalse(self.app.playing)

    def test_turn_and_save_over(self):
        self.app.rotate_picture(90)
        self.app.flip_picture()
        self.assertEqual(self.app._shown_size(), (120, 200))
        self.assertIn("not saved yet", self.app.pic_label.cget("text"))
        self.app.apply_btn.invoke()
        self.until(lambda: "Replaced" in self.status, "saved")
        self.says("askyesno", "b 1.png")
        info = self.probe(self.path("b 1.png"))
        self.assertEqual((info.width, info.height), (120, 200))
        self.assertFalse(pe.is_edited(self.app.pic_edit))
        self.assertEqual((self.app.video_width, self.app.video_height), (120, 200))

    def test_crop(self):
        self.app.start_crop()
        self.assertIsNotNone(self.app.crop_box)
        self.app.crop_box.crop = [0.0, 0.0, 0.5, 1.0]
        self.press("Return")
        self.assertIsNone(self.app.crop_box)
        self.assertEqual(self.app._shown_size(), (100, 120))
        self.app.start_crop()
        self.press("Escape")
        self.assertIsNone(self.app.crop_box)
        self.assertEqual(self.app.view, "editor")
        self.app.reset_picture_edits()
        self.assertEqual(self.app._shown_size(), (200, 120))

    def test_leaving_an_edited_picture(self):
        self.app.rotate_picture(90)
        self.answers["askyesnocancel"] = None
        self.press("Right")
        self.assertEqual(self.open_name, "b 1.png")
        self.answers["askyesnocancel"] = True
        self.press("Right")
        self.until(lambda: self.open_name == "b 2.jpg", "saved it and went on")
        self.assertEqual(self.probe(self.path("b 1.png")).width, 120)
        self.app.rotate_picture(90)
        self.answers["askyesnocancel"] = False
        self.press("Left")
        self.assertEqual(self.open_name, "b 1.png")
        self.assertEqual(self.probe(self.path("b 2.jpg")).width, 240)


class ToolTest(AppTest):
    def test_every_tool_opens(self):
        self.open("a 1.mp4")
        for text, command, _tip in self.app.tools():
            with self.subTest(text):
                before = self.windows()
                command()
                self.until(lambda: len(self.windows()) > len(before), "opened")
                new = [w for w in self.windows() if w not in before]
                for window in new:
                    getattr(window, "close", window.destroy)()

    def test_settings_and_shortcuts(self):
        for page in settings_window.PAGES:
            self.app.open_settings(page)
            self.root.update()
            self.assertTrue(self.app.settings_window.winfo_viewable())
        self.app.open_sort_keys()  # a page of the same window
        self.app.open_shortcuts()
        self.root.update()
        self.assertEqual(len(self.windows()), 2)

    def test_ffmpeg_is_there(self):
        self.assertTrue(os.path.exists(FFMPEG))


class LightEditorTest(VideoTest):
    dark = False
