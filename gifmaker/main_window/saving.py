"""Saving snapshots, animations and videos. ExportDialog asks how; this asks where, and runs
the save in the background with its progress."""

import os
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from .. import captions
from .. import ffmpeg_tools as ff
from .. import files
from .. import markers
from .. import picture_edit as pe
from .. import theme
from .. import ui_thread
from ..export_dialog import ANIMATION_DEFAULTS, ExportDialog
from .playback import MAX_PLAYBACK_FPS

MAX_GIF_SECONDS = 30
NO_TRANSFORM = {"rotate": 0, "flip": False, "crop": (0.0, 0.0, 1.0, 1.0)}


class SavingMixin:
    def _init_saving(self):
        self.busy = False
        self.cancel_requested = False
        self.save_progress = tk.DoubleVar(value=0.0)  # how far the save under way is, 0..1
        self.after_save = {}  # saved path -> what to do once it's saved
        self.show_folder = self._setting_var("show_folder", False)
        self.transform = dict(NO_TRANSFORM)  # rotate/flip/crop last used for saving
        self.formats = ff.available_formats(self.ffmpeg)
        # Format, direction, fps, size... of animations: set in the Make GIF window.
        saved = theme.load_setting("animation", {})
        self.anim_options = dict(ANIMATION_DEFAULTS)
        if isinstance(saved, dict):
            self.anim_options.update((k, v) for k, v in saved.items() if k in ANIMATION_DEFAULTS)

    # ------------------------------------------------------------ snapshot
    def save_snapshot(self):
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        self.stop_playback()
        if self.fullscreen:  # so the preview window isn't hidden behind the video
            self.toggle_fullscreen()
        t = self.position.get()
        if self.crop_box:
            self.finish_crop()
        start = dict(self.pic_edit) if self.is_image and pe.is_edited(self.pic_edit) \
            else self.transform
        ExportDialog(self, "snapshot", start,
                     lambda transform, choice, rendered, options: self._save_snapshot(
                         t, transform, options.get("replace")),
                     time=t, replace=self.is_image)

    def _save_snapshot(self, t, transform, replace=False):
        self.transform = transform
        if replace:
            self._replace_picture(transform)
            return
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        dst = filedialog.asksaveasfilename(
            title="Save snapshot as", defaultextension=".png",
            initialfile=f"{base} copy.png" if self.is_image else f"{base}_{t:.2f}s.png",
            initialdir=theme.save_folder("snapshot", os.path.dirname(self.video_path)),
            filetypes=[("PNG image", "*.png"), ("JPEG image", "*.jpg *.jpeg")])
        if not dst:
            return
        theme.remember_save_folder("snapshot", dst)
        self.status.set(f"Saving snapshot at {ff.format_time(t)}...")
        path, vf = self.video_path, ff.transform_filters(**transform)

        def work():
            err = ff.save_frame(self.ffmpeg, path, t, dst, vf)
            ui_thread.call(lambda: self._snapshot_done(err, dst))

        threading.Thread(target=work, daemon=True).start()

    def _snapshot_done(self, err, dst):
        if err:
            self.status.set("Snapshot failed.")
            messagebox.showerror("Snapshot failed", err[-1500:])
        else:
            self.status.set(f"Saved snapshot {dst}")
            if self.show_folder.get():
                files.reveal([dst])

    # ----------------------------------------------------------- animation
    def make_gif(self):
        """Make an animation (GIF, WebP or PNG) of the clip or of each section."""
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if self.busy or self.is_image:
            return
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        choices = []
        rng = self._loop_range_quiet()
        if rng:
            choices.append(("The clip", [rng], False))
        if self.sections:
            sections = sorted(self.sections)
            choices.append((f"Each section as its own file ({len(sections)})", sections, True))
        if not choices:
            self._valid_range()  # explains what's wrong with the clip
            return
        self.stop_playback()
        if self.fullscreen:  # so the window isn't hidden behind the video
            self.toggle_fullscreen()
        path = self.video_path

        def render(transform, start, end, dst, o):
            return ff.build_animation_command(
                self.ffmpeg, path, dst, start, end, o["fps"], o["width"], o["speed"], o["fmt"],
                o["direction"], o["colors"], o["loop"], pre_vf=ff.transform_filters(**transform),
                captions=self._burn([(start, end)], transform))

        # The options start as they were last time; the length limit is checked there.
        ExportDialog(self, "gif", self.transform,
                     lambda transform, choice, rendered, options: self._save_animation(
                         render, choices[choice], transform, rendered, options),
                     choices=choices, options=self.anim_options, render=render,
                     formats=self.formats, max_seconds=MAX_GIF_SECONDS)

    def _save_animation(self, render, choice, transform, rendered, options):
        self.transform = transform
        _, sections, separate = choice
        fmt, direction = options["fmt"], options["direction"]
        self.anim_options = options  # remembered for next time
        theme.save_setting("animation", options)
        ext, kind = ff.ANIMATION_FORMATS[fmt]
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        if separate:
            default = f"{base}_section{ext}"
        else:
            default = f"{base}_{sections[0][0]:.1f}-{sections[0][1]:.1f}{ext}"
        dst = filedialog.asksaveasfilename(
            title=f"Save {kind} as" if not separate else f"Save {kind}s as (numbered)",
            defaultextension=ext, initialfile=default,
            initialdir=theme.save_folder("animation", os.path.dirname(self.video_path)),
            filetypes=[(kind, "*" + ext)])
        if not dst or self._is_source(dst):
            return
        theme.remember_save_folder("animation", dst)
        what = "GIF" if fmt == "GIF" else fmt
        if rendered:  # the preview already made exactly this: just copy it
            shutil.copyfile(rendered, dst)
            self._done(None, [dst], what)
            return
        targets = self._numbered(dst, len(sections)) if separate else [dst]
        if targets is None:
            return
        jobs = [(render(transform, s, e, path, options),
                 ff.animation_seconds(s, e, options["speed"], direction), path)
                for (s, e), path in zip(sections, targets)]
        self._run(jobs, what)

    def _numbered(self, dst, count):
        """'clip.gif' -> ['clip 1.gif', 'clip 2.gif', ...], asking before overwriting."""
        stem, ext = os.path.splitext(dst)
        paths = [f"{stem} {i}{ext}" for i in range(1, count + 1)]
        existing = [p for p in paths if os.path.exists(p)]
        if existing and not messagebox.askyesno(
                "Replace files?",
                f"{len(existing)} of these files already exist, e.g. "
                f"{os.path.basename(existing[0])}. Replace them?"):
            return None
        if any(self._is_source(p) for p in paths):
            return None
        return paths

    # --------------------------------------------------------------- video
    def save_clip_video(self):
        """Save the sections (or the clip if there are none) as a new video."""
        self.stop_slideshow()  # the file mustn't change under the window that opens
        if self.busy or self.is_image:
            return
        if not self.video_path:
            messagebox.showinfo("GifMaker", "Open a video first.")
            return
        if self.sections:
            n = len(self.sections)
            choices = [("Joined into one video", ff.merge_sections(self.sections), False),
                       (f"Each section as its own video ({n})", sorted(self.sections), True)]
        else:
            rng = self._valid_range()
            if not rng:
                return
            choices = [("The clip", [rng], False)]
        self.stop_playback()
        if self.fullscreen:
            self.toggle_fullscreen()
        ExportDialog(self, "video", self.transform,
                     lambda transform, choice, *_: self._save_video(choices[choice], transform),
                     choices=choices, fps=min(self.video_fps, MAX_PLAYBACK_FPS),
                     sound=self.has_audio)

    def _save_video(self, choice, transform):
        self.transform = transform
        _, sections, separate = choice
        base = os.path.splitext(os.path.basename(self.video_path))[0]
        if separate:
            name = f"{base}_section.mp4"
        elif len(sections) == 1:
            name = f"{base}_{sections[0][0]:.1f}-{sections[0][1]:.1f}.mp4"
        else:
            name = f"{base}_edit.mp4"
        dst = filedialog.asksaveasfilename(
            title="Save videos as (numbered)" if separate else "Save video as",
            defaultextension=".mp4", initialfile=name,
            initialdir=theme.save_folder("video", os.path.dirname(self.video_path)),
            filetypes=[("MP4 video", "*.mp4")])
        if not dst or self._is_source(dst):
            return
        theme.remember_save_folder("video", dst)
        vf = ff.transform_filters(**transform)
        if separate:
            targets = self._numbered(dst, len(sections))
            if targets is None:
                return
            jobs = [(ff.build_clip_command(self.ffmpeg, self.video_path, path, [sec],
                                           self.has_audio, pre_vf=vf,
                                           captions=self._burn([sec], transform)),
                     sec[1] - sec[0], path)
                    for sec, path in zip(sections, targets)]
            for sec, path in zip(sections, targets):
                self._keep_with_save(path, [sec])
        else:
            jobs = [(ff.build_clip_command(self.ffmpeg, self.video_path, dst, sections,
                                           self.has_audio, pre_vf=vf,
                                           captions=self._burn(sections, transform)),
                     sum(e - s for s, e in sections), dst)]
            self._keep_with_save(dst, sections)
        self._run(jobs, "Video")

    # ------------------------------------------------ captions and markers
    def _burn(self, pieces, transform, speed=1.0):
        """The filter that draws the captions over pieces, or "" (not wanted / none)."""
        if not self.burn_captions.get() or not self.captions:
            return ""
        size = pe.edited_size(self.video_width, self.video_height, transform)
        return captions.write_burn_files(self.captions, pieces, size, speed)

    def _keep_with_save(self, dst, pieces):
        """Once dst (made of pieces of the open video, joined) is saved, give it the
        markers and captions of those pieces."""
        marks = markers.get(self.video_path)
        # (Captions drawn into the picture aren't kept as well: they'd show twice.)
        caps = [] if self.burn_captions.get() else list(self.captions)

        def carry():
            offset, out_marks, out_caps = 0.0, [], []
            for start, end in pieces:
                out_marks += [(offset + t - start, text) for t, text in marks
                              if start <= t < end]
                out_caps += [(offset + max(s, start) - start, offset + min(e, end) - start, x)
                             for s, e, x in caps if e > start and s < end]
                offset += end - start
            markers.put(dst, out_marks)
            captions.put(dst, out_caps)

        self.after_save[os.path.normcase(os.path.abspath(dst))] = carry

    # -------------------------------------------------------------- saving
    def _is_source(self, dst):
        """Refuse to write over the video being read (ffmpeg would destroy it)."""
        same = os.path.normcase(os.path.abspath(dst)) == os.path.normcase(
            os.path.abspath(self.video_path))
        if same:
            messagebox.showerror("GifMaker", "Choose a different file name: that's the video "
                                             "you're making it from.")
        return same

    def _run(self, jobs, what):
        """Run ffmpeg saves one after another in the background, with progress and Cancel.

        jobs is a list of (command, output seconds, output path).
        """
        self._set_busy(True)
        n = len(jobs)
        self.status.set(f"Saving {what if what != 'Video' else 'video'}...")

        def work():
            done = []
            err = None
            for k, (cmd, seconds, dst) in enumerate(jobs):
                if n > 1:
                    ui_thread.call(lambda k=k: self.status.set(f"Saving {k + 1} of {n}..."))

                def progress(frac, k=k):
                    ui_thread.call(lambda: self.save_progress.set((k + frac) / n))

                err = ff.run_with_progress(cmd, seconds, progress, lambda: self.cancel_requested)
                if err:
                    break
                done.append(dst)
            ui_thread.call(lambda: self._done(err, done, what))

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self.cancel_requested = True
        self.status.set("Cancelling...")

    def _set_busy(self, busy):
        self.busy = busy
        self.cancel_requested = False
        for button in (self.make_btn, self.video_btn, self.snap_btn, self.copy_btn):
            button.config(state="disabled" if busy else "normal")
        self.save_progress.set(0.0)
        self.library.show_busy(busy)
        if busy:
            self.cancel_btn.pack(side="right")
            self.progress.pack(side="right", padx=6)
        else:
            self.cancel_btn.pack_forget()
            self.progress.pack_forget()

    def _done(self, err, saved, what):
        """Report how a save went; `saved` lists the files that were finished."""
        self._set_busy(False)
        carry, self.after_save = self.after_save, {}
        for path in saved:
            fn = carry.get(os.path.normcase(os.path.abspath(path)))
            if fn:
                fn()
        if err == "cancelled":
            self.status.set("Cancelled." + (f" {len(saved)} file(s) were saved first." if saved else ""))
            return
        if err:
            self.status.set("Failed.")
            messagebox.showerror(f"{what} failed", err[-1500:])
            return
        size_mb = sum(os.path.getsize(p) for p in saved) / (1024 * 1024)
        if len(saved) == 1:
            self.status.set(f"Saved {saved[0]}  ({size_mb:.2f} MB)")
        else:
            self.status.set(f"Saved {len(saved)} files in {os.path.dirname(saved[0])}  "
                            f"({size_mb:.2f} MB in all)")
        if self.show_folder.get():
            files.reveal(saved)
