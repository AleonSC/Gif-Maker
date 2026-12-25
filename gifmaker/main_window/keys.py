"""The keyboard shortcuts. shortcuts.py has the list of them that's shown to the user."""

import tkinter as tk
from tkinter import ttk

# Most shortcuts are ignored while one of these has focus.
NO_SHORTCUT_WIDGETS = (ttk.Entry, tk.Entry, ttk.Combobox, ttk.Spinbox, ttk.Button, ttk.Checkbutton)
# The arrow keys go between files unless a box is being typed in (a focused button is fine).
TYPING_WIDGETS = (ttk.Entry, tk.Entry, ttk.Combobox, ttk.Spinbox)
SHIFT = 0x1  # Tk's event.state bit for the Shift key


class KeysMixin:
    def _bind_keys(self):
        self._bind_editor("<space>", lambda e: self._key_set(e, self.toggle_play))
        # A clicked button keeps the focus, and Space would press it again: in the
        # editor's own window Space plays or pauses instead.
        for cls in ("TButton", "TCheckbutton", "TRadiobutton"):
            self.root.bind_class(cls, "<space>", self._space_on_button)
        self._bind_editor("<Left>", lambda e: self._key_file(e, -1))
        self._bind_editor("<Right>", lambda e: self._key_file(e, 1))
        self._bind_editor("<Shift-Left>", lambda e: self._key_step(e, "-f"))
        self._bind_editor("<Shift-Right>", lambda e: self._key_step(e, "+f"))
        self._bind_editor("<bracketleft>", lambda e: self._key_set(e, self.set_start))
        self._bind_editor("<bracketright>", lambda e: self._key_set(e, self.set_end))
        self._bind_editor("<Home>", lambda e: self._key_set(e, self.goto_start))
        self._bind_editor("<End>", lambda e: self._key_set(e, self.goto_end))
        # (With Caps Lock on, a plain M arrives as "M": only Shift opens the list.)
        self._bind_editor("<m>", lambda e: self._key_marker(e, self.add_marker))
        self._bind_editor("<M>", lambda e: self._key_marker(
            e, self.show_markers if e.state & SHIFT else self.add_marker))
        self._bind_editor("<Prior>", lambda e: self._key_set(e, lambda: self.open_neighbour(-1)))
        self._bind_editor("<Next>", lambda e: self._key_set(e, lambda: self.open_neighbour(1)))
        self._bind_editor("<Delete>", lambda e: self._key_set(e, self.delete_file))
        self.root.bind("<Control-o>", lambda e: self.open_video())
        self.root.bind("<Control-l>", lambda e: self.open_link())
        self.root.bind("<Control-v>", self._paste_link)
        self._bind_editor("<F2>", lambda e: self.start_rename())
        self._bind_editor("<F11>", self.toggle_fullscreen)
        self._bind_editor("<F3>", lambda e: self.toggle_files())
        self.root.bind("<question>", lambda e: None if isinstance(e.widget, TYPING_WIDGETS)
                       else self.open_shortcuts())
        self.root.bind("<Escape>", self._escape)
        self._bind_editor("<F5>", lambda e: self.toggle_slideshow())
        self._bind_editor("<Key>", self._key_sort)  # the sort keys (more specific keys win)
        self._bind_editor("<Control-z>", lambda e: self._key_set(e, self.undo_sort))
        self._bind_editor("<Control-e>", lambda e: self.reveal_current())
        self._bind_editor("<Control-r>", lambda e: self._key_set(e, lambda: self.rotate_picture(90)))
        self._bind_editor("<Control-R>", lambda e: self._key_set(e, lambda: self.rotate_picture(-90)))
        self._bind_editor("<Control-s>", lambda e: self._key_set(e, self.apply_picture_edits))
        self._bind_editor("<Return>", lambda e: self._key_set(e, self.finish_crop)
                       if self.crop_box else None)

    def _bind_editor(self, sequence, fn):
        """A key for the editor only: in the library it does nothing here (the library
        handles its own keys)."""
        self.root.bind(sequence, lambda e: fn(e) if self.view == "editor" else None)

    def _space_on_button(self, event):
        if self.view == "editor" and event.widget.winfo_toplevel() is self.root:
            self.toggle_play()
        else:
            event.widget.tk.call("ttk::button::activate", event.widget)  # Tk's usual press
        return "break"

    def _key_step(self, event, delta):
        if not isinstance(event.widget, NO_SHORTCUT_WIDGETS):
            self.step(delta)

    def _key_file(self, event, step):
        if not isinstance(event.widget, TYPING_WIDGETS):
            self.open_neighbour(step)
            return "break"

    def _key_set(self, event, fn):
        if not isinstance(event.widget, NO_SHORTCUT_WIDGETS):
            fn()

    def _escape(self, _event=None):
        if self.view != "editor":
            return
        if self.crop_box:
            self.cancel_crop()
            return
        if not self.slideshow and not self.fullscreen and \
                not isinstance(_event and _event.widget, TYPING_WIDGETS):
            self.show_library()  # nothing else to step out of: back to the library
            return
        if self.slideshow:
            self.stop_slideshow()
        if self.fullscreen:
            self.toggle_fullscreen()
