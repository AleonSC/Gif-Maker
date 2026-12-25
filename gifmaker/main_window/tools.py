"""The other windows: the tools (grid player, timeline editor, recorder, renaming), Settings
and the keyboard shortcuts. And the menus they're opened from."""

import os
import tkinter as tk

from .. import hotkey
from .. import theme
from ..grid_player import GridPlayer
from ..rename_tool import RenameTool
from ..screen_recorder import RecorderWindow, cursor_monitor, default_folder, take_screenshot
from ..sequence_editor import SequenceEditor
from ..settings_window import SettingsWindow
from ..shortcuts import ShortcutsWindow
from .folder import VIDEO_EXTENSIONS
from .opening import OPEN_TYPES


class ToolsMixin:
    def _init_tools(self):
        self.grid_window = None
        self.rename_window = None
        self.recorder_window = None
        self.sequence_window = None
        self.settings_window = None
        self.shortcuts_window = None
        self.dark_mode = tk.BooleanVar(value=theme.dark)
        saved_key = theme.load_setting("screenshot_key", None)
        self.screenshot_key = saved_key if hotkey.valid(saved_key) else None
        self.screenshot_hotkey = hotkey.GlobalHotkey(self.take_screenshot)
        self.screenshot_hotkey.set(self.screenshot_key)

    # --------------------------------------------------------------- menus
    def _menu(self, parent, **options):
        """A drop-down menu in the theme's colours."""
        menu = tk.Menu(parent, tearoff=False, **options)

        def color():
            c = theme.colors
            menu.config(bg=c.get("field", "#ffffff"), fg=c["fg"], activebackground=c["select"],
                        activeforeground=c["select_fg"], selectcolor=c["fg"],
                        disabledforeground=c["muted"])

        theme.on_change(color)
        color()
        return menu

    def tools(self):
        """[(name, command, what it does)] of the tools, for the library and the editor."""
        return (
            ("Download link", self.open_link,
             "Download a video from YouTube or another site and open it  (Ctrl+L)"),
            ("Record screen", self.open_recorder,
             "Record the screen (or part of it), with the computer's sound"),
            ("Grid player", self.open_grid, "Play several videos at once"),
            ("Timeline edit", self.open_sequence,
             "Join parts of several videos and pictures into one video"),
            ("Rename files", lambda: self.open_rename_tool(
                self.library.folder if self.view == "library" else None),
             "Rename everything in this folder with a numbered pattern"))

    def _tools_menu(self, parent):
        menu = self._menu(parent)
        for name, command, _ in self.tools():
            menu.add_command(label=name, command=command,
                             accelerator="Ctrl+L" if name == "Download link" else "")
        return menu

    def _file_menu(self, parent):
        """The More menu: what else can be done with the open file."""
        def opening():
            for i in (0, 1, 3):
                menu.entryconfig(i, state="normal" if self.video_path else "disabled")

        menu = self._menu(parent, postcommand=opening)
        # (Renaming starts once the menu has gone, and given the focus back.)
        menu.add_command(label="Rename", accelerator="F2",
                         command=lambda: self.root.after(50, self.start_rename))
        menu.add_command(label="Copy path",
                         command=lambda: self.actions.copy_path(self.video_path))
        menu.add_separator()
        menu.add_command(label="Delete...", accelerator="Del", command=self.delete_file)
        return menu

    # --------------------------------------------------------------- tools
    def open_grid(self):
        """Open the grid player (starting with the current video), or bring it to the front."""
        if self.grid_window is not None:
            self.grid_window.lift()
            return
        self.stop_playback()
        self.grid_window = GridPlayer(self, OPEN_TYPES)
        if self.video_path:
            self.grid_window.after(100, lambda: self.grid_window and self.grid_window.add(self.video_path))

    def open_sequence(self):
        """Open the timeline editor (or bring it to the front)."""
        if self.sequence_window is not None:
            self.sequence_window.lift()
            return
        self.stop_playback()
        self.sequence_window = SequenceEditor(self, OPEN_TYPES)
        if self.video_path:
            self.sequence_window.after(100, lambda: self.sequence_window and
                                       self.sequence_window.add_current())

    def open_rename_tool(self, folder=None):
        """Open the folder renaming tool (on folder, else the current video's), or bring
        it forward."""
        if self.rename_window is not None:
            self.rename_window.lift()
            return
        if folder is None and self.video_path:
            folder = os.path.dirname(os.path.abspath(self.video_path))
        self.rename_window = RenameTool(self, VIDEO_EXTENSIONS, folder)

    def open_recorder(self):
        if self.recorder_window is not None and self.recorder_window.winfo_exists():
            self.recorder_window.deiconify()
            self.recorder_window.lift()
            return
        self.recorder_window = RecorderWindow(self, self._recorded)

    def open_saved(self, path):
        """Open a video another window made (a recording, a timeline edit) in this one."""
        self.root.deiconify()
        self.root.lift()
        self.open_video(path)

    def _recorded(self, path, note):
        self.open_saved(path)
        if not self.busy:  # (else it says to wait for the save)
            self.status.set(f"Recorded {os.path.basename(path)}{note}.")

    # ------------------------------------------------------ screenshot key
    def apply_screenshot_key(self, key):
        """Bind (or with None, remove) the screenshot hotkey; returns an error sentence or None."""
        error = self.screenshot_hotkey.set(key)
        if error:
            self.screenshot_hotkey.set(self.screenshot_key)  # keep the old one
            return error
        self.screenshot_key = key
        theme.save_setting("screenshot_key", key)
        return None

    def take_screenshot(self):
        """The screenshot hotkey was pressed: save the screen the mouse is on."""
        folder = theme.load_setting("record_folder", "") or default_folder()
        take_screenshot(self.ffmpeg, cursor_monitor(self.root), folder, self._screenshot_done)

    def _screenshot_done(self, path, error):
        if error:
            self.status.set(f"Screenshot failed: {error}")
        else:
            self.status.set(f"Saved screenshot {path}")

    # ---------------------------------------------- settings and shortcuts
    def open_settings(self, page=None):
        """Open the Settings window (on page, if given), or bring it forward."""
        window = self.settings_window
        if window is not None and window.winfo_exists():
            if page:
                window.show(page)
            window.lift()
            window.focus_force()
            return
        self.settings_window = SettingsWindow(self, page or "General")

    def open_sort_keys(self):
        self.open_settings("Sort keys")

    def open_shortcuts(self):
        if self.shortcuts_window is not None and self.shortcuts_window.winfo_exists():
            self.shortcuts_window.lift()
            self.shortcuts_window.focus_set()
        else:
            self.shortcuts_window = ShortcutsWindow(self)

    def _toggle_dark(self):
        theme.apply(self.root, self.dark_mode.get())
        theme.save_dark_setting(self.dark_mode.get())
