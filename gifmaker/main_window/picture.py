"""Turning and cropping a picture, and saving that over its file."""

import os
import sys
import threading
from tkinter import messagebox

from .. import ffmpeg_tools as ff
from .. import files
from .. import picture_edit as pe
from .. import raw_photos
from .. import ui_thread
from .saving import NO_TRANSFORM


class PictureMixin:
    def _init_picture(self):
        self.pic_edit = dict(pe.NO_EDIT)  # rotate / flip / crop shown, not yet saved
        self.crop_box = None  # a picture_edit.CropBox while cropping

    def _shown_size(self):
        """Pixel size of the picture as shown: after the turn and crop not yet saved."""
        if self.is_image and pe.is_edited(self.pic_edit):
            return pe.edited_size(self.video_width, self.video_height, self.pic_edit,
                                  crop=not self.crop_box)
        return self.video_width, self.video_height

    def _edit_vf(self):
        if not self.is_image or not pe.is_edited(self.pic_edit):
            return ""
        edit = self.pic_edit
        return ff.transform_filters(edit["rotate"], edit["flip"],
                                    None if self.crop_box else edit["crop"])

    def _picture_box(self):
        """(x, y, w, h) of the picture on the canvas (when not zoomed)."""
        fw, fh = self._frame_size()
        return (self.view_w - fw) / 2, (self.view_h - fh) / 2, fw, fh

    def _picture_edit_changed(self):
        """Show the picture with the edit (re-rendered, at the new shape)."""
        self.zoom = None
        self.raw_image = None  # the old shape can't be reused for the instant version
        self._zoom_changed()
        self._update_picture_bar()

    def _update_picture_bar(self):
        edited = self.is_image and pe.is_edited(self.pic_edit)
        raw = bool(self.video_path) and raw_photos.is_raw(self.video_path)
        self.apply_btn.state(["!disabled"] if edited and not raw and not self.busy
                             and not self.crop_box else ["disabled"])
        if self.crop_box:
            text = "Drag a box on the picture; drag its corners to resize it, or inside it " \
                   "to move it."
        elif edited:
            text = pe.describe(self.video_width, self.video_height, self.pic_edit) + \
                ("  (preview only: RAW photos can be saved as a copy)" if raw
                 else "  \u2013 not saved yet")
        else:
            text = ""
        self.pic_label.config(text=text[:1].upper() + text[1:])

    def rotate_picture(self, degrees):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.pic_edit = pe.rotated(self.pic_edit, degrees)
        self._picture_edit_changed()

    def flip_picture(self):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.pic_edit = pe.flipped(self.pic_edit)
        self._picture_edit_changed()

    def reset_picture_edits(self):
        if self.crop_box:
            self.cancel_crop()
        if pe.is_edited(self.pic_edit):
            self.pic_edit = dict(pe.NO_EDIT)
            self._picture_edit_changed()

    def start_crop(self):
        if not self.is_image or self.crop_box or self.busy:
            return
        self.stop_slideshow()
        size = pe.edited_size(self.video_width, self.video_height, self.pic_edit, crop=False)
        self.crop_box = pe.CropBox(self.canvas, self.pic_edit["crop"], size, self.canvas_img)
        self.crop_box.set_aspect(self.crop_aspect.get())
        self.pic_tools.pack_forget()
        self.crop_tools.pack(side="left", before=self.pic_label)
        self.canvas.config(cursor="crosshair")
        self._picture_edit_changed()  # shows the whole picture, with the box over it

    def _end_crop(self):
        box, self.crop_box = self.crop_box, None
        if box:
            box.clear()
        self.crop_tools.pack_forget()
        self.pic_tools.pack(side="left", before=self.pic_label)
        self.canvas.config(cursor="")
        return box

    def finish_crop(self):
        box = self._end_crop()
        if not box:
            return
        crop = tuple(box.crop)
        if all(abs(a - b) < 1e-4 for a, b in zip(crop, pe.FULL)):
            crop = pe.FULL
        self.pic_edit = dict(self.pic_edit, crop=crop)
        self._picture_edit_changed()

    def cancel_crop(self):
        if self._end_crop():
            self._picture_edit_changed()

    def apply_picture_edits(self, confirm=True, then=None):
        """Save the turn / crop over the picture's file."""
        if self.crop_box:
            self.finish_crop()
        if not self.is_image or not pe.is_edited(self.pic_edit) or self.busy:
            return
        self._replace_picture(dict(self.pic_edit), confirm=confirm, then=then)

    def _leave_picture(self, path):
        """About to show another file: offer to save the turn / crop first.
        Returns False to stay on this picture."""
        if self.crop_box:
            self._end_crop()
        if not (self.is_image and pe.is_edited(self.pic_edit) and self.video_path
                and path != self.video_path and os.path.exists(self.video_path)
                and not raw_photos.is_raw(self.video_path)):
            return True
        answer = messagebox.askyesnocancel(
            "Save your changes?",
            f"Save the turned / cropped picture over "
            f"\u201c{os.path.basename(self.video_path)}\u201d before moving on?")
        if answer is None:
            return False
        if answer:
            self.stop_slideshow()
            self.apply_picture_edits(confirm=False, then=lambda: self.open_video(path))
            return False
        self.pic_edit = dict(pe.NO_EDIT)
        return True

    # ------------------------------------------------ saving over the file
    def _replace_picture(self, transform, confirm=True, then=None):
        """Save the rotated / cropped picture over the original (which is recycled).
        then() runs once it's saved (instead of showing the new version)."""
        path = self.video_path
        name = os.path.basename(path)
        if raw_photos.is_raw(path):
            messagebox.showinfo("Replace original", f"\u201c{name}\u201d is a camera RAW "
                                "photo, which GifMaker can't write. Use Save copy instead.")
            return
        where = ("The original goes to the Recycle Bin, so you can get it back."
                 if sys.platform == "win32" else "The original is replaced for good.")
        if confirm and not messagebox.askyesno(
                "Replace original", f"Save the edited picture over \u201c{name}\u201d?\n\n{where}"):
            return
        folder = os.path.dirname(os.path.abspath(path))
        stem, ext = os.path.splitext(name)
        temp = os.path.join(folder, f"{stem}.gifmaker-edit{ext}")
        vf = ff.transform_filters(**transform)
        self.status.set(f"Saving {name}...")

        def work():
            err = ff.save_frame(self.ffmpeg, path, 0, temp, vf)
            ui_thread.call(lambda: self._picture_saved(err, path, temp, then))

        threading.Thread(target=work, daemon=True).start()

    def _picture_saved(self, err, path, temp, then=None):
        if err or not os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass
            self.status.set("Couldn't save the picture.")
            messagebox.showerror("Replace original", (err or "Nothing was written.")[-1500:])
            return
        self._swap_when_free(path, temp, tries=15, then=then)

    def _swap_when_free(self, path, temp, tries, then=None):
        # The original may still be open for a moment (a thumbnail being made, say),
        # and Windows won't recycle an open file, so retry for a couple of seconds.
        try:
            if os.path.exists(path):
                files.send_to_trash(path)
            os.replace(temp, path)
        except OSError as e:
            if tries > 0:
                self.root.after(150, lambda: self._swap_when_free(path, temp, tries - 1, then))
                return
            kept = f"\n\nThe edited picture is saved as {os.path.basename(temp)}." \
                if os.path.exists(temp) else ""
            messagebox.showerror("Replace original",
                                 f"Couldn't replace {os.path.basename(path)}: {e}{kept}")
            self.status.set("The picture wasn't replaced.")
            return
        self.transform = dict(NO_TRANSFORM)
        if self.video_path == path:
            self.pic_edit = dict(pe.NO_EDIT)  # it's in the file now
            if then is None:
                self.open_video(path)  # show the new version
        if self.files_shown:
            self.browser.refresh(path)
        if then is not None:
            then()
        recycled = " (the original is in the Recycle Bin)" if sys.platform == "win32" else ""
        self.status.set(f"Replaced {os.path.basename(path)}{recycled}.")
