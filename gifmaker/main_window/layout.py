"""How the editor is laid out: its rows and what's in them, the sections / markers /
captions tabs, and what's hidden in fullscreen or for a picture."""

import sys
import tkinter as tk
from tkinter import font, ttk

from .. import picture_edit as pe
from .. import raw_photos
from .. import sort_keys
from .. import theme
from .. import toolbar
from .. import windows
from ..file_browser import FileBrowser
from ..frame_picker import FramePicker
from ..library import LibraryView
from ..timeline import Timeline
from ..tooltip import Tooltip
from .playback import LOUDEST, MAX_BOOST, PLAY_SPEEDS
from .view import PREVIEW_H, PREVIEW_W

START_VIEW_H = 480  # as tall as the video area starts out, if the screen has room
MIN_VIEW_H = 180  # the window can be shrunk until the video area is this tall
EDIT_TABS = ("Sections", "Markers", "Captions")
DOT = "  \u00B7  "  # between a file's details


class LayoutMixin:
    def _styles(self):
        """Fonts for this window's own styles (redone when the theme changes)."""
        style = ttk.Style(self.root)
        base = font.nametofont("TkDefaultFont")
        nav = base.copy()
        nav.configure(size=20, weight="bold")
        bold = base.copy()
        bold.configure(weight="bold")
        title = base.copy()
        title.configure(weight="bold", size=base.cget("size") + 2)
        small = base.copy()
        small.configure(size=max(7, base.cget("size") - 1), weight="bold")
        self._fonts = (nav, bold, title, small)  # Tk forgets fonts Python stops referring to
        style.configure("Nav.TButton", font=nav, padding=(2, 0))
        style.configure("Head.TLabel", font=bold)
        style.configure("Title.TLabel", font=title)
        # Small capitals over a group of controls, like the library's sidebar headings.
        style.configure("Section.TLabel", font=small, foreground=theme.colors["muted"])

    def _build_ui(self):
        self._styles()
        theme.on_change(self._styles)
        main = self.main = ttk.Frame(self.root)
        main.pack(fill="both", expand=True)
        # (Tab goes through the rows in the order they're made in.)
        top = self._build_header(main)
        top_line = ttk.Separator(main, orient="horizontal")
        self._build_view(main)
        self._build_timeline(main)
        self._build_play_bar(main)
        self._build_edit_rows(main)
        self._build_picture_bar(main)
        statusbar = self._build_status_bar(main)
        status_line = ttk.Separator(main, orient="horizontal")

        # The video is packed last so that it's what shrinks when the window does.
        top.pack(side="top", fill="x")
        top_line.pack(side="top", fill="x")
        statusbar.pack(side="bottom", fill="x")
        status_line.pack(side="bottom", fill="x", pady=(10, 0))
        self.edit_frame.pack(side="bottom", fill="x", padx=12, pady=(10, 0))
        self.pic_bar.pack(side="bottom", fill="x", padx=12, pady=(10, 0))
        self.play_bar.pack(side="bottom", fill="x", padx=12, pady=(4, 0))
        self.scrub_bar.pack(side="bottom", fill="x", padx=12)
        self.split.pack(side="top", fill="both", expand=True, padx=12, pady=(10, 6))
        # Hidden in fullscreen, which keeps just the video, timeline and play bar.
        self._windowed_only = [top, top_line, self.edit_frame, self.pic_bar,
                               status_line, statusbar]
        self._rows = [(w, w.pack_info()) for w in main.pack_slaves()]
        self._repack()  # no file yet: hide the picture tools

        self._bind_keys()
        # The library: the home screen, shown instead of all the above.
        self.library = LibraryView(self.root, self)
        self._update_nav()
        self.root.update_idletasks()
        tab = theme.load_setting("edit_tab", EDIT_TABS[0])
        self._show_tab(tab if tab in EDIT_TABS else EDIT_TABS[0])
        self._set_starting_size()

    def _set_starting_size(self):
        # Let the window be shrunk until the video is small, but no narrower than
        # the play bar (and keep its size from now on, whatever the labels say).
        self.root.update_idletasks()
        others = self.main.winfo_reqheight() - PREVIEW_H  # everything but the video
        self.root.minsize(self.play_bar.winfo_reqwidth() + 24, others + MIN_VIEW_H)
        height = min(others + START_VIEW_H, self.root.winfo_screenheight() - 100)
        self.root.geometry(f"{self.root.winfo_reqwidth()}x{max(height, others + MIN_VIEW_H)}")
        windows.remember(self.root, "main")

    # ------------------------------------------------------------ the rows
    def _build_header(self, main):
        """Like the library's header: back to it, the file's name and details, then the
        file's actions, the views and Settings on the right."""
        top = ttk.Frame(main, padding=(12, 8))
        back = ttk.Button(top, text="‹ Library", command=self.show_library)
        back.pack(side="left")
        Tooltip(back, "Back to the folder's files, with the tools  (Esc)")
        keys = ttk.Button(top, text="?", width=3, command=self.open_shortcuts)
        keys.pack(side="right", padx=(4, 0))
        Tooltip(keys, "Keyboard shortcuts  (?)")
        settings = ttk.Button(top, text="Settings", command=self.open_settings)
        settings.pack(side="right")
        Tooltip(settings, lambda: "Dark mode, autoplay, slideshow, sort keys, recording, "
                                  "downloads and updates\n\nSort keys:\n"
                                  + sort_keys.summary(self.sort_keys))
        ttk.Separator(top, orient="vertical").pack(side="right", fill="y", padx=10, pady=3)
        self.slide_btn = ttk.Menubutton(top, text="Slideshow", menu=self._slideshow_menu(top))
        tools = ttk.Menubutton(top, text="Tools", width=6)
        tools.config(menu=self._tools_menu(tools))
        tools.pack(side="right", padx=(4, 0))
        Tooltip(tools, "Download link, Record screen, Grid player, Timeline edit and Rename files")
        self.slide_btn.pack(side="right")
        Tooltip(self.slide_btn, "Go through the folder's files by themselves  (F5 to start "
                                "or stop, Esc to stop)")
        self.files_btn = ttk.Button(top, text="Files", width=7, command=self.toggle_files)
        self.files_btn.pack(side="right", padx=(0, 4))
        Tooltip(self.files_btn, "Show the videos in this folder as thumbnails beside the "
                                "player  (F3)")
        ttk.Separator(top, orient="vertical").pack(side="right", fill="y", padx=10, pady=3)
        more = ttk.Menubutton(top, text="More", width=6)
        more.config(menu=self._file_menu(more))
        more.pack(side="right", padx=(4, 0))
        Tooltip(more, "Rename or delete the file, or copy its path")
        for text, command, tip in reversed((
                ("Open...", self.open_video, "Open a video  (Ctrl+O, or drag one onto the window)"),
                ("Show in folder", self.reveal_current,
                 "Open its folder in Explorer with it selected  (Ctrl+E)"))):
            button = ttk.Button(top, text=text, command=command)
            button.pack(side="right", padx=(4, 0))
            Tooltip(button, tip)
        # The name, bold like the library's title, and its details muted beside it.
        # width=1 on the details: a long name leaves them less room, not a wider window.
        self.file_label = ttk.Label(top, text="No file open", style="Muted.TLabel")
        self.file_label.pack(side="left", padx=(16, 0))
        Tooltip(self.file_label, lambda: f"{self.video_path}\nDouble-click to rename it"
                if self.video_path else "No file open")
        self.file_label.bind("<Double-Button-1>", lambda e: self.start_rename())
        self.file_info = ttk.Label(top, style="Muted.TLabel", width=1)
        self.file_info.pack(side="left", fill="x", expand=True, padx=(16, 12))
        self.file_info.bind("<Configure>", lambda e: self._fit_details())
        self.file_details = []  # the length, size...: as many as fit are shown
        Tooltip(self.file_info, lambda: DOT.join(self.file_details) or "No file open")
        return top

    def _build_view(self, main):
        """The video, with back/next buttons for the other videos in its folder, and (when
        shown) the folder's files beside it, with a draggable divider between them."""
        self.split = ttk.PanedWindow(main, orient="horizontal")
        view = ttk.Frame(self.split)
        self.split.add(view, weight=1)
        self.browser = FileBrowser(self.split, self.ffmpeg, self._browser_open,
                                   lambda: self.toggle_files(False), self._quick_look)
        self.back_btn = ttk.Button(view, text="‹", width=2, style="Nav.TButton",
                                   command=lambda: self.open_neighbour(-1))
        self.back_btn.pack(side="left", fill="y", padx=(0, 4))
        Tooltip(self.back_btn, lambda: self._neighbour_tip(-1))
        self.next_btn = ttk.Button(view, text="›", width=2, style="Nav.TButton",
                                   command=lambda: self.open_neighbour(1))
        self.next_btn.pack(side="right", fill="y", padx=(4, 0))
        Tooltip(self.next_btn, lambda: self._neighbour_tip(1))
        self.canvas = tk.Canvas(view, width=PREVIEW_W, height=PREVIEW_H,
                                bg="#111", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Double-Button-1>", self.toggle_fullscreen)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.canvas.bind(seq, self._wheel_zoom)
        self.canvas.bind("<ButtonPress-1>", self._pan_start)
        self.canvas.bind("<B1-Motion>", self._pan)
        self.canvas.bind("<ButtonRelease-1>", self._pan_end)
        self.canvas.bind("<Motion>", self._canvas_hover)
        self.canvas.bind("<Button-2>", lambda e: self.reset_zoom())
        self.canvas.bind("<Configure>", self._on_view_resize)
        self.canvas_text = self.canvas.create_text(
            PREVIEW_W // 2, PREVIEW_H // 2, fill="#888",
            text="Open a video, or drag and drop one here.")
        self.canvas_img = self.canvas.create_image(PREVIEW_W // 2, PREVIEW_H // 2)
        self.zoom_text = self.canvas.create_text(10, 8, anchor="nw", fill="#dddddd", text="")
        # The caption: white words over black copies of them, so it reads on anything.
        self.caption_items = [self.canvas.create_text(0, 0, anchor="s", justify="center",
                                                      fill="black", text="")
                              for _ in range(8)]
        self.caption_items.append(self.canvas.create_text(0, 0, anchor="s", justify="center",
                                                          fill="white", text=""))

    def _build_timeline(self, main):
        """The timeline across the full width, with the time and fullscreen on the right."""
        scrub = self.scrub_bar = ttk.Frame(main)
        self.timeline = Timeline(scrub, on_seek=self._on_drag, on_seek_end=self._seek_end,
                                 on_marker=self._on_marker, on_section=self._select_section,
                                 on_flag=self._goto_flag,
                                 on_hover=lambda t, x: self.frame_picker.hover(t, x))
        self.timeline.pack(side="left", fill="x", expand=True)
        # Resting the mouse on the timeline slides up the frames around that point.
        self.frame_picker = FramePicker(main, self, self.timeline)
        self.position.trace_add("write", lambda *_: self.timeline.set_position(self.position.get()))
        self.position.trace_add("write", lambda *_: self._show_caption(self.position.get()))
        self.pos_label = ttk.Label(scrub, width=19, anchor="e")
        self.pos_label.pack(side="left", padx=(6, 0), anchor="n", pady=(4, 0))
        fs = ttk.Button(scrub, text="⛶", width=3, command=self.toggle_fullscreen)
        fs.pack(side="left", padx=(6, 0), anchor="n")
        Tooltip(fs, "Fullscreen  (F11 or double-click the video; Esc to leave)")
        self._show_time(0)

    def _build_play_bar(self, main):
        """The play bar, in headed groups like the other tool windows' toolbars: playing,
        stepping, marking and sound on the left, saving on the right."""
        bar = self.play_bar = ttk.Frame(main)
        g = toolbar.group(bar, "PLAYBACK")
        self.play_btn = toolbar.add(g, ttk.Button(g, text="▶ Play", width=9,
                                                  command=self.toggle_play))
        Tooltip(self.play_btn, "Play or pause  (Space)")
        self.clip_btn = toolbar.add(g, ttk.Button(g, text="↻ Play clip", width=11,
                                                  command=self.toggle_play_clip))
        Tooltip(self.clip_btn, "Play just the clip, over and over")
        speed = toolbar.add(g, ttk.Combobox(g, textvariable=self.play_speed, width=5,
                                            state="readonly",
                                            values=[f"{v:g}×" for v in PLAY_SPEEDS]), gap=6)
        speed.bind("<<ComboboxSelected>>", lambda e: self._restart_playback())
        Tooltip(speed, "Playback speed (sound keeps its pitch)")
        loop = toolbar.add(g, ttk.Checkbutton(g, text="Loop", variable=self.loop_video), gap=8)
        Tooltip(loop, "Play starts the video again from the beginning when it reaches the end")
        g = toolbar.group(bar, "STEP")
        for label, delta, tip in (("-1s", -1, "Back 1 second"),
                                  ("-1f", "-f", "Back 1 frame  (Shift+\u2190)"),
                                  ("+1f", "+f", "Forward 1 frame  (Shift+\u2192)"),
                                  ("+1s", 1, "Forward 1 second")):
            button = toolbar.add(g, ttk.Button(g, text=label, width=3,
                                               command=lambda d=delta: self.step(d)), gap=1)
            Tooltip(button, tip)
        # While watching: clip start, clip end, and keep as a section.
        g = toolbar.group(bar, "SET CLIP")
        for text, command, tip in (
                ("[", self.set_start, "Start the clip here  ( [ key )"),
                ("]", self.set_end, "End the clip here  ( ] key )")):
            button = toolbar.add(g, ttk.Button(g, text=text, width=2, command=command), gap=1)
            Tooltip(button, tip)
        self.section_btn = toolbar.add(g, ttk.Button(g, text="+ Section", width=9,
                                                     command=self._section_button))
        Tooltip(self.section_btn, "Keep the clip as a section of the video you save "
                                  "(or finish changing the section you're editing)")
        g = toolbar.group(bar, "SOUND")
        self.sound_check = toolbar.add(g, ttk.Checkbutton(g, text="On", variable=self.sound,
                                                          command=self._sound_toggled))
        Tooltip(self.sound_check, "Play the sound")
        vol = toolbar.add(g, ttk.Scale(g, from_=0, to=LOUDEST, variable=self.loudness, length=105,
                                       command=lambda v: self._volume_changed()), gap=6)
        Tooltip(vol, f"Volume. Past 100% it makes quiet videos louder, up to {MAX_BOOST}% "
                     "(loud parts may distort).")
        self.volume_label = toolbar.add(g, ttk.Label(g, text="100%", width=5))
        g = toolbar.group(bar, "SAVE", side="right")
        g.master.pack_configure(padx=(14, 0))  # clear of the sound in a narrow window
        self.snap_btn = toolbar.add(g, ttk.Button(g, text="Snapshot...", width=11,
                                                  command=self.save_snapshot))
        Tooltip(self.snap_btn, "Save the frame you're looking at as a picture")
        self.video_btn = toolbar.add(g, ttk.Button(g, text="Save video...",
                                                   command=self.save_clip_video))
        Tooltip(self.video_btn, "Save the sections (or just the clip) as a new video")
        self.make_btn = toolbar.add(g, ttk.Button(g, text="Make GIF...", style="Accent.TButton",
                                                  command=self.make_gif))
        self.make_btn.pack_configure(fill="y")  # as tall as the others, which the theme draws
        Tooltip(self.make_btn, "Make a GIF, WebP or animated PNG of the clip (or of each "
                               "section), with a live preview of the options")
        for box in bar.winfo_children():  # group headings like the library's sidebar
            if isinstance(box, ttk.Frame):
                box.winfo_children()[0].config(style="Section.TLabel")

    def _build_edit_rows(self, main):
        """The clip; and under it the sections, markers and captions, which share a row: tabs
        with how many there are, and the chosen one's controls beside them (each tab's tools
        show once there's something to use them on)."""
        edit = self.edit_frame = ttk.Frame(main)
        clip = ttk.Frame(edit)
        clip.pack(fill="x", pady=3)
        ttk.Label(clip, text="CLIP", style="Section.TLabel").pack(side="left", padx=(0, 12))
        tabs = self.tab_row = ttk.Frame(edit)
        tabs.pack(fill="x", pady=3)
        tabs.columnconfigure(len(EDIT_TABS), weight=1)
        self.edit_tab = tk.StringVar()
        self.tab_buttons, self.tab_controls = {}, {}
        for i, name in enumerate(EDIT_TABS):
            button = ttk.Radiobutton(tabs, text=name, value=name, variable=self.edit_tab,
                                     style="Toolbutton", width=13,
                                     command=lambda n=name: self._show_tab(n, remember=True))
            button.grid(row=0, column=i, padx=(0, 2))
            self.tab_buttons[name] = button
            self.tab_controls[name] = ttk.Frame(tabs)
        self._build_clip_row(clip)
        self._build_sections_tab(self.tab_controls["Sections"])
        self._build_markers_tab(self.tab_controls["Markers"])
        self._build_captions_tab(self.tab_controls["Captions"])

    def _build_clip_row(self, clip):
        for text, var, tip, go, key in (
                ("Start", self.start_text, "green handle; or press [ at the playhead",
                 self.goto_start, "Home"),
                ("End", self.end_text, "red handle; or press ] at the playhead",
                 self.goto_end, "End")):
            ttk.Label(clip, text=text).pack(side="left", padx=(0, 4))
            entry = ttk.Entry(clip, textvariable=var, width=10)
            entry.pack(side="left", padx=(0, 2))
            entry.bind("<Return>", lambda e, v=var: self.goto(v))
            Tooltip(entry, f"Seconds or m:ss.sss (Enter jumps there). Or drag the {tip}.")
            button = ttk.Button(clip, text="Go", width=4, command=go)
            button.pack(side="left", padx=(0, 12))
            Tooltip(button, f"Move the playhead to the clip's {text.lower()}  ({key})")
        self.length_label = ttk.Label(clip)
        self.length_label.pack(side="left")
        for var in (self.start_text, self.end_text):
            var.trace_add("write", lambda *_: self._range_changed())

    def _build_sections_tab(self, sec):
        self.section_tools = ttk.Frame(sec)
        self.remove_section_btn = ttk.Button(self.section_tools, text="Remove",
                                             command=self.remove_section, state="disabled")
        self.remove_section_btn.pack(side="left")
        Tooltip(self.remove_section_btn, "Remove the section you're editing")
        self.clear_sections_btn = ttk.Button(self.section_tools, text="Clear all...",
                                             command=self.ask_clear_sections)
        self.clear_sections_btn.pack(side="left", padx=(4, 0))
        self.section_label = ttk.Label(sec, style="Muted.TLabel", width=1)
        self.section_label.pack(side="left", fill="x", expand=True)

    def _build_markers_tab(self, marks):
        button = ttk.Button(marks, text="+ Marker", command=self.add_marker)
        button.pack(side="left", padx=(0, 10))
        Tooltip(button, "Put a marker with a note at the playhead  (M). It's kept with the "
                        "video, so it's there whenever you open it again.")
        self.marker_tools = ttk.Frame(marks)
        button = ttk.Button(self.marker_tools, text="List...", command=self.show_markers)
        button.pack(side="left")
        Tooltip(button, "All this video's markers: click one to jump to it, or change or "
                        "delete it  (Shift+M)")
        self.markers_label = ttk.Label(marks, style="Muted.TLabel", width=1)
        self.markers_label.pack(side="left", fill="x", expand=True)

    def _build_captions_tab(self, caps):
        self.caption_btn = ttk.Button(caps, text="Make captions", width=16,
                                      command=self.caption_button)
        self.caption_btn.pack(side="left", padx=(0, 10))
        Tooltip(self.caption_btn, lambda: self._caption_tip())
        tools = self.caption_tools = ttk.Frame(caps)
        b = ttk.Button(tools, text="List...", command=self.show_captions_list)
        b.pack(side="left")
        Tooltip(b, "All the captions: search them, click one to jump to it, fix their words")
        b = ttk.Button(tools, text="Export .srt...", command=self.export_srt)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "Save the captions as a subtitle file (.srt) that other players can show")
        b = ttk.Checkbutton(tools, text="Show", variable=self.show_captions,
                            command=lambda: self._show_caption(self.position.get()))
        b.pack(side="left", padx=(10, 0))
        Tooltip(b, "Show the captions over the video as it plays")
        b = ttk.Checkbutton(tools, text="Burn into saves", variable=self.burn_captions)
        b.pack(side="left", padx=(4, 0))
        Tooltip(b, "Draw the captions into the picture of the GIFs and videos you save "
                   "(Make GIF, Save video, and Timeline edit)")
        self.captions_label = ttk.Label(caps, style="Muted.TLabel", width=1)
        self.captions_label.pack(side="left", fill="x", expand=True)

    def _build_picture_bar(self, main):
        """Turning, cropping and saving a picture, shown in place of the play bar and clip."""
        pic = self.pic_bar = ttk.Frame(main)
        ttk.Label(pic, text="PICTURE", style="Section.TLabel", width=10).pack(
            side="left", padx=(0, 12))
        self.pic_tools = ttk.Frame(pic)
        self.pic_tools.pack(side="left")
        for text, command, tip in (
                ("⟲ Left", lambda: self.rotate_picture(-90),
                 "Turn it a quarter to the left  (Ctrl+Shift+R)"),
                ("⟳ Right", lambda: self.rotate_picture(90),
                 "Turn it a quarter to the right  (Ctrl+R)"),
                ("Flip", self.flip_picture, "Mirror it left to right"),
                ("Crop", self.start_crop, "Drag a box on the picture to keep just that part"),
                ("Reset", self.reset_picture_edits, "Undo the turning and cropping")):
            button = ttk.Button(pic, text=text, command=command)
            button.pack(in_=self.pic_tools, side="left", padx=(0, 4))
            Tooltip(button, tip)
        self.crop_tools = ttk.Frame(pic)  # shown instead while cropping
        ttk.Label(self.crop_tools, text="Shape").pack(side="left", padx=(0, 4))
        self.crop_aspect = tk.StringVar(value="Free")
        aspect = ttk.Combobox(self.crop_tools, textvariable=self.crop_aspect, state="readonly",
                              values=list(pe.ASPECTS), width=9)
        aspect.pack(side="left", padx=(0, 8))
        aspect.bind("<<ComboboxSelected>>",
                    lambda e: self.crop_box and self.crop_box.set_aspect(self.crop_aspect.get()))
        done = ttk.Button(self.crop_tools, text="✓ Done", command=self.finish_crop)
        done.pack(side="left", padx=(0, 4))
        Tooltip(done, "Keep this crop  (Enter)")
        ttk.Button(self.crop_tools, text="Cancel", command=self.cancel_crop).pack(side="left")
        self.apply_btn = ttk.Button(pic, text="Apply to file", command=self.apply_picture_edits)
        self.apply_btn.pack(side="right")
        Tooltip(self.apply_btn, lambda: (
            "Camera RAW photos can't be changed; use Save copy instead"
            if self.video_path and raw_photos.is_raw(self.video_path) else
            "Save the turned / cropped picture over the file  (Ctrl+S). "
            + ("The original goes to the Recycle Bin." if sys.platform == "win32"
               else "The original is replaced.")))
        self.copy_btn = ttk.Button(pic, text="Save copy...", command=self.save_snapshot)
        self.copy_btn.pack(side="right", padx=(0, 4))
        Tooltip(self.copy_btn, "Rotate, flip or crop the picture and save a copy")
        self.pic_label = ttk.Label(pic, style="Muted.TLabel", width=1)
        self.pic_label.pack(side="left", fill="x", expand=True, padx=(10, 10))

    def _build_status_bar(self, main):
        """The status line; the progress bar and Cancel only show while saving."""
        statusbar = ttk.Frame(main, padding=(12, 4))
        self.cancel_btn = ttk.Button(statusbar, text="Cancel", command=self.cancel)
        self.progress = ttk.Progressbar(statusbar, maximum=1.0, length=160,
                                        variable=self.save_progress)
        self.update_btn = ttk.Button(statusbar, command=self.install_update)
        self.status_label = ttk.Label(statusbar, textvariable=self.status, style="Muted.TLabel",
                                      width=1)
        self.status_label.pack(side="left", fill="x", expand=True)
        return statusbar

    # ---------------------------------------------------- tabs and details
    def _fit_details(self):
        """Show as many of the open file's details as there's room for."""
        measure = font.nametofont("TkDefaultFont").measure
        shown = list(self.file_details)
        while shown and measure(DOT.join(shown)) > self.file_info.winfo_width() - 2:
            shown.pop()
        self.file_info.config(text=DOT.join(shown))

    def _show_tab(self, name, remember=False):
        """Show the sections', markers' or captions' controls (remember: next time too)."""
        self.edit_tab.set(name)
        for other, controls in self.tab_controls.items():
            if other != name:
                controls.grid_forget()
        self.tab_controls[name].grid(row=0, column=len(EDIT_TABS), sticky="ew", padx=(12, 0))
        # As tall as a button, also when the tab has none: the video keeps its size.
        self.tab_row.rowconfigure(0, minsize=self.caption_btn.winfo_reqheight())
        if remember:
            theme.save_setting("edit_tab", name)

    def _count_tab(self, name, count):
        self.tab_buttons[name].config(text=f"{name} {count}" if count else name)

    @staticmethod
    def _show_tools(tools, label, show):
        """Show (or hide) a tab's tools, before its label."""
        if show:
            tools.pack(side="left", padx=(0, 10), before=label)
        else:
            tools.pack_forget()

    # -------------------------------------------------------- what's shown
    def _apply_media_mode(self):
        """Show the video controls for a video, and step them aside for a picture."""
        shown = self.scrub_bar.winfo_manager() == "pack"
        if shown == self.is_image:
            self._repack()
        if not self.is_image:
            self.sound_check.state(["!disabled"] if self.has_audio or not self.video_path
                                   else ["disabled"])
        self._update_picture_bar()

    def _repack(self):
        """Pack the window's rows in their order, leaving out the ones that don't
        apply now (fullscreen keeps only the video's; a picture has no timeline)."""
        for widget, _ in self._rows:
            widget.pack_forget()
        for widget, packing in self._rows:
            if self.fullscreen and widget in self._windowed_only:
                continue
            if self.is_image and widget in (self.scrub_bar, self.play_bar, self.edit_frame):
                continue
            if not self.is_image and widget is self.pic_bar:
                continue
            widget.pack(packing)

    def toggle_fullscreen(self, _event=None):
        """Just the video, timeline and play bar, filling the screen (and back)."""
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self._files_before_fullscreen = self.files_shown
            self.toggle_files(False)
            for widget in self._windowed_only:
                widget.pack_forget()
            self.root.attributes("-fullscreen", True)
        else:
            self.root.attributes("-fullscreen", False)
            self._repack()
            if getattr(self, "_files_before_fullscreen", False):
                self.root.after(50, lambda: self.toggle_files(True))
