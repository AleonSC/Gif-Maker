"""Playing the video or the clip, its speed and volume, and stepping through it."""

import tkinter as tk

from .. import ffmpeg_tools as ff
from ..export_dialog import ExportDialog
from ..player import Player

MAX_PLAYBACK_FPS = 30
PLAY_SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0)
MAX_BOOST = 400  # percent
LOUDEST = 150  # the volume slider's end: up to 100 is the volume, and past it the boost


class PlaybackMixin:
    def _init_playback(self):
        self.player = Player(self.root, self.ffmpeg, self._on_play_frame, self._on_play_end)
        self.play_clip = False  # looping the start..end range rather than playing on
        self.play_image = None
        self.play_shown = None
        self.play_region = None
        self.loop_video = self._setting_var("loop_video", False)
        self.play_speed = tk.StringVar(value="1\u00D7")
        self.sound = tk.BooleanVar(value=True)
        self.loudness = tk.DoubleVar(value=100)  # 0..LOUDEST; not saved, so it never starts loud

    @property
    def playing(self):
        return self.player.playing

    def toggle_play(self):
        if self.is_image:
            return
        if self.playing and not self.play_clip:
            self.stop_playback()
            return
        if not self.video_path:
            return
        start = self.position.get()
        if start >= self.duration - 0.05:
            start = 0.0
        self._start_playback(start, None, clip=False)

    def toggle_play_clip(self):
        if self.is_image:
            return
        if self.playing and self.play_clip:
            self.stop_playback()
            return
        if not self.video_path:
            return
        rng = self._valid_range()
        if rng:
            self._start_playback(*rng, clip=True)

    def _start_playback(self, start, end, clip):
        self.peek_t = None
        self.play_clip = clip
        size = self._frame_size()
        fps = min(self.video_fps, MAX_PLAYBACK_FPS)
        self.player.muted = not self.sound.get()
        self.player.volume, self.player.boost = self.gain_settings()
        self.play_region = self._region()[0]
        self.player.start(self.video_path, start, size, fps, end=end, pre_vf=self._zoom_vf(),
                          speed=self._play_speed(), sound=self.has_audio)
        if self.has_audio and self.player.no_sound_device:
            self.status.set("No sound device found, so playing without sound.")
        if self.play_image is None:
            self.play_image = tk.PhotoImage()
        self.canvas.itemconfig(self.canvas_img, image=self.play_image)
        self.canvas.itemconfig(self.canvas_text, text="")
        if clip:
            self.play_btn.config(text="\u25B6 Play")
            self.clip_btn.config(text="\u25A0 Stop clip")
        else:
            self.play_btn.config(text="\u275A\u275A Pause")
            self.clip_btn.config(text="\u21BB Play clip")

    def stop_playback(self):
        if self.playing:
            self.player.stop()
            self._playback_stopped()

    def _playback_stopped(self):
        self.play_btn.config(text="\u25B6 Play")
        self.clip_btn.config(text="\u21BB Play clip")
        self.shown_t = None  # the preview is showing a playback frame

    def _on_play_frame(self, t, data):
        try:
            self.play_image.configure(data=data, format="ppm")
        except tk.TclError:
            pass
        else:
            # Zoomed since this stream started: show it zoomed until the sharp one comes.
            shown = self.play_image
            if self.play_region != self._region()[0]:
                shown = self._fitted(self.play_image, self.play_region) or self.play_image
            self.play_shown = shown
            self.canvas.itemconfig(self.canvas_img, image=shown)
        self.position.set(min(t, self.duration))
        self._show_time(t)

    def _on_play_end(self):
        self._playback_stopped()
        if self.slideshow and self.slide_videos.get() and not self.play_clip:
            self._slide_next()  # this video has played: on to the next file
        elif self.play_clip:
            self.toggle_play_clip()  # go round the loop again
        elif self.loop_video.get() and self.video_path:
            self._start_playback(0.0, None, clip=False)  # the whole video, from the top
        else:
            self._settle()

    def _restart_playback(self):
        """Pick up a new size or speed while playing, carrying on from the same place."""
        if self.playing:
            pos, end, clip = self.position.get(), self.player.end, self.play_clip
            self.player.stop()
            self._start_playback(pos, end, clip)

    # ----------------------------------------------------- sound and speed
    def _sound_toggled(self):
        self.player.muted = not self.sound.get()

    def gain_settings(self):
        """(volume 0..1, boost 1..4) for every player in the app."""
        level = self.loudness.get()
        past = max(0.0, level - 100) / (LOUDEST - 100)
        return min(level, 100) / 100, 1 + past * (MAX_BOOST / 100 - 1)

    def _volume_changed(self):
        """Apply the volume slider straight away to everything playing."""
        if 96 <= self.loudness.get() <= 104:  # it catches at 100%, where the boost starts
            self.loudness.set(100)
        volume, boost = self.gain_settings()
        self.volume_label.config(text=f"{(boost if boost > 1 else volume) * 100:.0f}%")
        players = [self.player]
        if self.grid_window is not None:
            players += [tile.player for tile in self.grid_window.tiles]
        if self.sequence_window is not None:
            players.append(self.sequence_window.player)
        players += [w.player for w in self.root.winfo_children() if isinstance(w, ExportDialog)]
        for player in players:
            player.volume, player.boost = volume, boost

    def _play_speed(self):
        try:
            return float(self.play_speed.get().rstrip("\u00D7"))
        except ValueError:
            return 1.0

    # ------------------------------------------------------------ stepping
    def step(self, delta):
        if self.is_image:
            return
        if not self.video_path:
            return
        if delta == "-f":
            delta = -1.0 / self.video_fps
        elif delta == "+f":
            delta = 1.0 / self.video_fps
        self._seek(self.position.get() + delta, keep_playing=True)

    def goto(self, var):
        try:
            t = ff.parse_time(var.get())
        except ValueError:
            return
        self._seek(t)
