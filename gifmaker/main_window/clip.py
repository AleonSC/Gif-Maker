"""The clip (from its start to its end) and the sections kept for a video."""

import tkinter as tk
from tkinter import messagebox

from .. import ffmpeg_tools as ff
from .saving import MAX_GIF_SECONDS


class ClipMixin:
    def _init_clip(self):
        self.start_text = tk.StringVar(value="0:00.000")
        self.end_text = tk.StringVar(value="0:00.000")
        self.sections = []  # (start, end) parts to keep when saving a video
        self.section_sel = None  # index of the section the clip's start and end are editing
        self._loading_section = False

    def set_start(self):
        if self.is_image:
            return
        t = self.position.get()
        try:
            _, end = self._range()
        except ValueError:
            end = self.duration
        if end <= t:  # past the clip's end: move that out of the way
            self.end_text.set(ff.format_time(self.duration))
        self.start_text.set(ff.format_time(t))

    def set_end(self):
        if self.is_image:
            return
        t = self.position.get()
        try:
            start, _ = self._range()
        except ValueError:
            start = 0.0
        if start >= t:  # before the clip's start: move that out of the way
            self.start_text.set(ff.format_time(0))
        self.end_text.set(ff.format_time(t))

    def goto_start(self):
        """Move the playhead to the clip's start."""
        try:
            self._goto_time(max(0.0, self._range()[0]))
        except ValueError:
            pass

    def goto_end(self):
        """Move the playhead to the clip's end."""
        try:
            self._goto_time(min(self._range()[1], self.duration))
        except ValueError:
            pass

    def _range(self):
        start = ff.parse_time(self.start_text.get())
        end = ff.parse_time(self.end_text.get())
        return start, end

    def _valid_range(self):
        """Return (start, end), or show what's wrong and return None."""
        try:
            start, end = self._range()
        except ValueError:
            messagebox.showerror("GifMaker", "Start and End must be times like 12.5 or 1:02.25")
            return None
        end = min(end, self.duration)
        if end <= start:
            messagebox.showerror("GifMaker", "End must be after Start.")
            return None
        return start, end

    def _loop_range_quiet(self):
        """The clip's range if it's usable, else None (without complaining)."""
        try:
            start, end = self._range()
        except ValueError:
            return None
        end = min(end, self.duration)
        return (start, end) if end > start else None

    def _range_changed(self):
        try:
            start, end = self._range()
        except ValueError:
            pass
        else:
            self.timeline.set_range(start, min(end, self.duration))
            if self.playing and self.play_clip and end > start:
                self.player.end = end  # the loop picks up a new end straight away
            if self.section_sel is not None and not self._loading_section and end > start:
                self.sections[self.section_sel] = (start, min(end, self.duration))
                self._sections_changed()
        self._update_length()

    def _update_length(self):
        try:
            start, end = self._range()
        except ValueError:
            self.length_label.config(text="Length: ?", style="TLabel")
            return
        length = max(0.0, min(end, self.duration or end) - start)
        text = f"Length {length:.2f} s"
        over = length > MAX_GIF_SECONDS
        if over:
            text += f"  \u2013 over {MAX_GIF_SECONDS} s, so a GIF of it needs a higher speed"
        self.length_label.config(text=text, style="Error.TLabel" if over else "TLabel")

    def _on_marker(self, which, t, final):
        """The clip's start or end was dragged to t on the timeline."""
        if not self.video_path:
            return
        try:
            start, end = self._range()
        except ValueError:
            start, end = 0.0, self.duration
        gap = 1.0 / self.video_fps  # keep the loop at least one frame long
        if which == "start":
            t = max(0.0, min(t, end - gap))
            self.start_text.set(ff.format_time(t))
        else:
            t = min(self.duration, max(t, start + gap))
            self.end_text.set(ff.format_time(t))
        if self.playing and self.play_clip:
            return  # adjusting a playing loop: keep playing
        if final:
            self._seek(t)
        else:
            self._on_drag(t)  # show the frame under the marker

    # ------------------------------------------------------------ sections
    def _section_button(self):
        if self.is_image:
            return
        if self.section_sel is not None:  # "Done editing"
            self._select_section(None)
            return
        rng = self._valid_range()
        if rng:
            self.sections.append(rng)
            self._show_tab("Sections")
            self._sections_changed()

    def remove_section(self):
        if self.section_sel is not None:
            del self.sections[self.section_sel]
            self.section_sel = None
            self._sections_changed()

    def ask_clear_sections(self):
        """The Clear all button."""
        n = len(self.sections)
        if n and messagebox.askyesno(
                "Clear sections", f"Clear your {n} section{'s' if n > 1 else ''}? "
                "This can't be undone.", icon="warning"):
            self.clear_sections()

    def clear_sections(self):
        self.sections, self.section_sel = [], None
        self._sections_changed()

    def _select_section(self, index):
        """Edit a section with the clip's start and end (index None: stop editing)."""
        self.section_sel = index
        if index is not None:
            self._show_tab("Sections")
            start, end = self.sections[index]
            self._loading_section = True
            self.start_text.set(ff.format_time(start))
            self.end_text.set(ff.format_time(end))
            self._loading_section = False
            if not (self.playing and self.play_clip):
                self._seek(start)
        self._sections_changed()

    def _sections_changed(self):
        self.timeline.set_sections(self.sections, self.section_sel)
        n = len(self.sections)
        editing = self.section_sel is not None
        self.section_btn.config(text="\u2713 Done" if editing else "+ Section")
        self.remove_section_btn.config(state="normal" if editing else "disabled")
        self._count_tab("Sections", n)
        self._show_tools(self.section_tools, self.section_label, n)
        if not n:
            text = ("None. To keep several parts in one video, set the clip and click + Section; "
                    "Save video cuts out the rest.")
        elif editing:
            text = (f"Editing {self.section_sel + 1} of {n}: the clip's start and end move it. "
                    "Click \u2713 Done when it's right.")
        else:
            total = sum(e - s for s, e in ff.merge_sections(self.sections))
            text = (f"{n} section{'s' if n > 1 else ''}, {total:.2f} s in all. "
                    "Click one under the timeline to change it.")
        self.section_label.config(text=text)
