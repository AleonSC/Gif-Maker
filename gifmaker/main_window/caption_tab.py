"""The Captions tab: making the video's captions, showing them over it and exporting them."""

import os
import tkinter as tk
from tkinter import filedialog, messagebox

from .. import captions
from .. import files
from .. import theme
from .. import ui_thread
from ..captions_window import CaptionsWindow


class CaptionTabMixin:
    def _init_captions(self):
        self.captions = []  # the open video's: [(start, end, text)]
        self.caption_shown = None
        self.caption_job = None  # captions.Job making captions in the background
        self.captions_window = None
        self.show_captions = self._setting_var("captions_show", True)
        self.burn_captions = self._setting_var("captions_burn", False)

    def _caption_path(self):
        return self.video_path if self.video_path and not self.is_image else None

    def _caption_model(self):
        return theme.load_setting("captions_model", captions.DEFAULT_MODEL)

    def _caption_language(self):
        return captions.LANGUAGES.get(theme.load_setting("captions_language", "Detect it"),
                                      "auto")

    def _caption_options(self):
        return {"fast": bool(theme.load_setting("captions_fast", True)),
                "gpu": bool(theme.load_setting("captions_gpu", True))}

    def _caption_tip(self):
        job = self.caption_job
        if job and job.path == self._caption_path():
            return "Stop making captions. What's done is kept: Make captions carries on " \
                   "from there."
        label = self._caption_model()
        tip = ("Turn the speech into captions, on this computer (nothing is uploaded). "
               "Long videos are done a few minutes at a time, so you can stop and carry on "
               "later.")
        if not captions.ready(label):
            mb = captions.model_choice(label)[1]
            tip += f"\n\nThe first time, it downloads the speech model ({mb} MB)."
        if self._caption_options()["gpu"] and captions.has_nvidia() and \
                not captions.find_whisper(gpu=True):
            tip += (f"\n\nThe first time, it downloads the graphics card version "
                    f"({captions.WHISPER_GPU_MB} MB), which is much faster.")
        tip += "\n\nModel and language: Settings › Captions"
        return tip

    def caption_button(self):
        path = self._caption_path()
        if not path:
            return
        job = self.caption_job
        if job and job.path == path:
            job.cancel()
            self.captions_label.config(text="Stopping...")
            return
        if job:
            messagebox.showinfo("Captions", "Captions are being made for "
                                f"{os.path.basename(job.path)}. Wait for it, or open it "
                                "and stop it.")
            return
        if self.has_audio is False:
            self.captions_label.config(text="This video has no sound to make captions from.")
            return
        if self.captions and not messagebox.askyesno(
                "Make captions again", "Make this video's captions again? The ones it has "
                "(with any changes you made) are replaced."):
            return
        try:
            st = os.stat(path)
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        self.caption_job = captions.Job(
            self.ffmpeg, path, self._caption_model(), self._caption_language(),
            lambda text, f: ui_thread.call(lambda: self._caption_progress(path)),
            lambda segs, lang, err: ui_thread.call(
                lambda: self._captions_made(path, segs, lang, err, stamp)),
            **self._caption_options())
        self._captions_changed()

    def _caption_progress(self, path):
        job = self.caption_job
        if job and path == self._caption_path() and not job.cancel_requested:
            self.captions_label.config(text=job.status)
            self._count_tab("Captions", f"{(job.fraction or 0) * 100:.0f}%")

    def _captions_made(self, path, segments, lang, err, stamp=None):
        self.caption_job = None
        if not os.path.exists(path) and stamp:  # renamed or moved outside GifMaker meanwhile
            path = files.find_by_stamp(os.path.dirname(path), stamp) or path
        name = os.path.basename(path)
        if err == "cancelled":
            msg = f"Stopped making captions for {name}. Make captions carries on from there."
        elif err:
            msg = f"Couldn't make captions for {name}."
            messagebox.showerror("Captions", f"{msg}\n\n{err[-1500:]}")
        else:
            captions.put(path, segments, lang, captions.model_choice(self._caption_model())[0])
            msg = (f"Made {len(segments)} captions for {name}." if segments else
                   f"No speech was found in {name}.")
        self.status.set(msg)
        self._captions_changed()
        if err == "cancelled" and path == self._caption_path():
            self.captions_label.config(text=msg)

    def _captions_changed(self):
        """The open video's captions changed (or another video opened)."""
        path = self._caption_path()
        self.captions = captions.get(path)
        self.caption_shown = None
        self._show_caption(self.position.get())
        job = self.caption_job
        self._count_tab("Captions", len(self.captions))
        self._show_tools(self.caption_tools, self.captions_label, self.captions)
        if job and job.path == path:
            self._caption_progress(path)
            self.caption_btn.config(text="■ Stop")
            self.captions_label.config(text=job.status)
        else:
            left = captions.unfinished(path, self._caption_model(),
                                       self._caption_language()) if path else None
            if left is not None and not self.captions:
                self.caption_btn.config(text=f"Continue ({left * 100:.0f}%)")
            else:
                self.caption_btn.config(text="Make again" if self.captions else "Make captions")
            if self.captions:
                n, lang = len(self.captions), (captions.info(path) or {}).get("lang")
                self.captions_label.config(text=f"{n} caption{'s' * (n != 1)}"
                                                + (f" ({lang})" if lang else "")
                                                + ". Kept with the video.")
            elif job:
                self.captions_label.config(text=f"Making captions for "
                                                f"{os.path.basename(job.path)}...")
            else:
                self.captions_label.config(text="None. Make captions turns the speech into "
                                                "text, on this computer.")
        window = self.captions_window
        if window is not None and window.winfo_exists() and window.shown_path != path:
            window.reload()

    def _show_caption(self, t):
        seg = captions.at(self.captions, t) if self.show_captions.get() and \
            self.captions and not self.is_image else None
        window = self.captions_window
        if window is not None and seg is not None:
            try:
                window.show_time(t)
            except tk.TclError:
                pass
        if seg is self.caption_shown:
            return
        self.caption_shown = seg
        text = seg[2] if seg else ""
        w, h = max(100, self.canvas.winfo_width()), max(60, self.canvas.winfo_height())
        size = max(11, min(30, round(h * 0.045)))
        font = ("Segoe UI", size, "bold")
        x, y = w // 2, h - max(8, round(h * 0.05))
        d = max(1, size // 10)
        offsets = [(-d, -d), (0, -d), (d, -d), (-d, 0), (d, 0), (-d, d), (0, d), (d, d), (0, 0)]
        for item, (dx, dy) in zip(self.caption_items, offsets):
            self.canvas.coords(item, x + dx, y + dy)
            self.canvas.itemconfigure(item, text=text, font=font, width=int(w * 0.86))
            self.canvas.tag_raise(item)

    def show_captions_list(self):
        if self.captions_window is not None and self.captions_window.winfo_exists():
            self.captions_window.reload()
            self.captions_window.deiconify()
            self.captions_window.lift()
            return
        self.captions_window = CaptionsWindow(self.root, path=self._caption_path,
                                              seek=self._goto_time,
                                              changed=self._captions_changed)
        self.captions_window.bind("<Destroy>", lambda e: e.widget is self.captions_window and
                                  setattr(self, "captions_window", None), add="+")

    def export_srt(self):
        path = self._caption_path()
        if not path or not self.captions:
            self.status.set("This video has no captions yet: Make captions first.")
            return
        dst = filedialog.asksaveasfilename(
            title="Save captions as", defaultextension=".srt",
            initialfile=os.path.splitext(os.path.basename(path))[0] + ".srt",
            initialdir=os.path.dirname(path), filetypes=[("Subtitles", "*.srt")])
        if not dst:
            return
        try:
            with open(dst, "w", encoding="utf-8") as f:
                f.write(captions.to_srt(self.captions))
        except OSError as e:
            messagebox.showerror("Couldn't save", str(e))
            return
        self.status.set(f"Saved {dst}")
