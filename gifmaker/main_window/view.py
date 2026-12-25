"""The video area: its size, and zooming and moving the picture in it."""

import tkinter as tk

from .. import ffmpeg_tools as ff

PREVIEW_W, PREVIEW_H = 720, 405  # starting size of the video area
VIEW_RESIZE_MS = 150  # re-render at the new size once resizing pauses this long
MAX_ZOOM = 16  # times bigger than fitting the view
ZOOM_STEP = 1.25  # per notch of the mouse wheel
ZOOM_SETTLE_MS = 90  # re-render the zoomed picture once the wheel or drag pauses this long


def _ratio(scale):
    """Small whole numbers (zoom, subsample) whose ratio is closest to scale."""
    best = None
    for sub in range(1, 7):
        zoom = max(1, round(scale * sub))
        error = abs(zoom / sub - scale) / scale
        if best is None or error < best[0] - 1e-9:
            best = (error, zoom, sub)
    return best[1], best[2]


class ViewMixin:
    def _init_view(self):
        self.view_w, self.view_h = PREVIEW_W, PREVIEW_H  # size of the video area
        self.resize_job = None
        self.zoom = None  # (x, y, magnification): see _region()
        self.zoom_job = None
        self.pan = None

    def _on_view_resize(self, event):
        """The video area changed size: centre the picture now, re-render it shortly."""
        if (event.width, event.height) == (self.view_w, self.view_h):
            return
        self.view_w, self.view_h = event.width, event.height
        self.caption_shown = None  # placed for the new size
        self._show_caption(self.position.get())
        self.canvas.coords(self.canvas_img, event.width // 2, event.height // 2)
        self.canvas.coords(self.canvas_text, event.width // 2, event.height // 2)
        if self.resize_job:
            self.root.after_cancel(self.resize_job)
        self.resize_job = self.root.after(VIEW_RESIZE_MS, self._view_resized)

    def _view_resized(self):
        self.resize_job = None
        if not self.video_path:
            return
        if self.playing:  # carry on playing at the new size
            self._restart_playback()
        else:
            self.shown_t = None
            self._settle()

    def _frame_size(self):
        """Size to decode frames at: as big as fits in the video area (the zoomed-in
        part, when zoomed)."""
        if not self.zoom:
            return ff.fit_size(*self._shown_size(), self.view_w, self.view_h, upscale=True)
        return self._region()[1]

    # ---------------------------------------------------------------- zoom
    # The zoom is (x, y, magnification): the top-left of the part shown, in the
    # picture's own pixels, and how much bigger than "fit to the view" it is. Once
    # zoomed in, the part shown has the view's shape, so it fills the whole area.
    # Each wheel step or drag first crops and enlarges the picture already on screen
    # (instant, if a bit soft), then ffmpeg renders the part sharply once it settles.
    def _region(self, zoom="current"):
        """((x, y, w, h) of the picture shown, in its pixels, (width, height) on screen)."""
        zoom = self.zoom if zoom == "current" else zoom
        shown_w, shown_h = self._shown_size()
        src_w, src_h = max(2, shown_w or 2), max(2, shown_h or 2)
        fit = min(self.view_w / src_w, self.view_h / src_h)
        scale = fit * (zoom[2] if zoom else 1.0)
        w, h = min(src_w, self.view_w / scale), min(src_h, self.view_h / scale)
        x = min(max(0.0, zoom[0] if zoom else 0.0), src_w - w)
        y = min(max(0.0, zoom[1] if zoom else 0.0), src_h - h)
        size = (max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2))
        return (x, y, w, h), size

    def _zoom_vf(self):
        """The crop filter for the zoomed-in part (empty when not zoomed)."""
        if not self.zoom:
            return ""
        x, y, w, h = self._region()[0]
        return f"crop={max(2, round(w))}:{max(2, round(h))}:{round(x)}:{round(y)}"

    def _wheel_zoom(self, event):
        """Zoom in or out around the mouse pointer (it stays on the same spot)."""
        if not self.video_path or self.crop_box:
            return
        zoom_in = getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0
        mag = self.zoom[2] if self.zoom else 1.0
        new = min(MAX_ZOOM, mag * ZOOM_STEP if zoom_in else mag / ZOOM_STEP)
        if new <= 1.001:
            self.reset_zoom()
            return
        # The picture pixel under the pointer now...
        (x, y, w, h), (ow, oh) = self._region()
        scale = ow / w
        px = x + min(max(0.0, event.x - (self.view_w - ow) / 2), ow) / scale
        py = y + min(max(0.0, event.y - (self.view_h - oh) / 2), oh) / scale
        # ...stays under it at the new size.
        (_, _, w2, h2), (ow2, oh2) = self._region((0, 0, new))
        scale2 = ow2 / w2
        zoom = (px - (event.x - (self.view_w - ow2) / 2) / scale2,
                py - (event.y - (self.view_h - oh2) / 2) / scale2, new)
        (x2, y2, _, _), _ = self._region(zoom)
        self.zoom = (x2, y2, new)
        self._zoom_changed()

    def reset_zoom(self):
        if self.zoom:
            self.zoom = None
            self._zoom_changed()

    def _pan_start(self, event):
        if self.crop_box:
            self.crop_box.press(event)
            return
        self.pan = (event.x, event.y, self.zoom) if self.zoom else None

    def _pan_end(self, event):
        self.pan = None
        if self.crop_box:
            self.crop_box.release(event)

    def _canvas_hover(self, event):
        if self.crop_box:
            cursor = self.crop_box.cursor(event)
            if cursor is not None:
                self.canvas.config(cursor=cursor)

    def _pan(self, event):
        """Drag the zoomed-in picture around."""
        if self.crop_box:
            self.crop_box.motion(event)
            return
        if not self.pan or not self.zoom:
            return
        x0, y0, (zx, zy, mag) = self.pan
        (_, _, w, _), (ow, _) = self._region()
        scale = ow / w
        (x, y, _, _), _ = self._region((zx - (event.x - x0) / scale, zy - (event.y - y0) / scale, mag))
        self.zoom = (x, y, mag)
        self._zoom_changed()

    def _zoom_changed(self):
        z = self.zoom
        self.canvas.itemconfig(self.zoom_text, text=(
            f"{z[2]:.1f}\u00D7   scroll to zoom \u00B7 drag to move \u00B7 middle-click to reset"
            if z else ""))
        self.canvas.config(cursor="fleur" if z else "")
        if not self.playing and self.raw_image is not None:  # the instant version
            shown = self._fitted(self.raw_image, self.raw_region)
            if shown is not None:
                self._display(shown, self.shown_t, keep_raw=True)
        if self.zoom_job:
            self.root.after_cancel(self.zoom_job)
        self.zoom_job = self.root.after(ZOOM_SETTLE_MS, self._apply_zoom)

    def _apply_zoom(self):
        """The zoom has settled: render it sharply."""
        self.zoom_job = None
        if not self.video_path:
            return
        if self.playing:
            self._restart_playback()
        else:
            t = self.shown_t if self.shown_t is not None else self.position.get()
            self._request_frame(t, exact=True)

    def _fitted(self, image, region):
        """image (showing region of the picture) cropped and scaled to show the zoom's
        region, quickly (Tk picks pixels). None if it can't be done from this image."""
        target, (ow, oh) = self._region()
        if region is None:
            return None
        if all(abs(a - b) < 0.5 for a, b in zip(region, target)) and \
                (image.width(), image.height()) == (ow, oh):
            return image
        sx, sy, sw, sh = region
        tx, ty, tw, th = target
        kx, ky = image.width() / sw, image.height() / sh  # image pixels per picture pixel
        x1, y1 = max(0, int((tx - sx) * kx)), max(0, int((ty - sy) * ky))
        x2 = min(image.width(), int(round((tx + tw - sx) * kx)))
        y2 = min(image.height(), int(round((ty + th - sy) * ky)))
        if x2 - x1 < 2 or y2 - y1 < 2:
            return None
        zoom, sub = _ratio(ow / (tw * kx))
        out = tk.PhotoImage(master=self.root)
        try:
            self.root.tk.call(out, "copy", image, "-from", x1, y1, x2, y2,
                              "-zoom", zoom, zoom, "-subsample", sub, sub)
        except tk.TclError:
            return None
        return out
