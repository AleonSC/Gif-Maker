"""The Markers tab: moments of the video marked with a note."""

from .. import ffmpeg_tools as ff
from .. import markers
from .. import sort_keys
from ..markers_window import MarkersWindow, ask_and_add
from .keys import TYPING_WIDGETS


class MarkerTabMixin:
    markers_window = None  # the list, while it's open

    def _key_marker(self, event, fn):
        if isinstance(event.widget, TYPING_WIDGETS):
            return None
        if sort_keys.key_name(event) in self.sort_keys:  # a sort key wins
            return self._key_sort(event)
        fn()
        return "break"

    def add_marker(self):
        if not self.video_path or self.is_image:
            return
        t = self.position.get()
        if ask_and_add(self.root, self.video_path, t, self._markers_changed):
            self._show_tab("Markers")
            self.status.set(f"Marker added at {ff.format_time(t)}")
            if self.markers_window is not None:
                self.markers_window.reload(t)

    def show_markers(self):
        if self.markers_window is not None and self.markers_window.winfo_exists():
            self.markers_window.reload()
            self.markers_window.deiconify()
            self.markers_window.lift()
            return
        self.markers_window = MarkersWindow(
            self.root, path=lambda: None if self.is_image else self.video_path,
            position=self.position.get, seek=self._goto_time, changed=self._markers_changed)
        self.markers_window.bind("<Destroy>", lambda e: e.widget is self.markers_window and
                                 setattr(self, "markers_window", None), add="+")

    def _goto_time(self, t):
        if self.video_path and not self.is_image:
            self._seek(t)

    def _goto_flag(self, i):
        flags = self.timeline.flags
        if i < len(flags):
            self._goto_time(flags[i][0])

    def _markers_changed(self):
        """The open video's markers changed (or another video opened): redraw them."""
        self.frame_picker.hide()  # (its frames may be another video's)
        path = self.video_path if self.video_path and not self.is_image else None
        self._captions_changed()
        flags = markers.get(path)
        self.timeline.set_flags(flags)
        n = len(flags)
        self._count_tab("Markers", n)
        self._show_tools(self.marker_tools, self.markers_label, n)
        self.markers_label.config(text=(
            f"{n} marker{'s' * (n != 1)}. Click a blue flag under the timeline to jump to it, "
            "or hover over it to read its note." if n else
            "None. Mark moments with a note (M); they're kept with the video."))
        window = self.markers_window
        if window is not None and window.winfo_exists() and window.shown_path != path:
            window.reload()
