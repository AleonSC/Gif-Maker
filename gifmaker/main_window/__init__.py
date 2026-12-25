"""GifMaker's main window, in pieces: a module for each thing it does.

Each has a class with the methods (and in _init_..., the state) for its subject, and
app.py's GifMakerApp is made of them all: they share one self, which is the "app" other
windows are given.

    layout       the rows of the editor, the tabs and what's hidden when
    keys         keyboard shortcuts
    opening      opening and closing files, drag and drop, links
    folder       next / previous file, pictures loaded ahead, the Files panel
    filing       renaming, deleting and sorting the open file
    slideshow    going through the files by themselves
    view         the video area's size, zoom and pan
    preview      the still frame at the playhead
    playback     playing, sound, speed and stepping
    picture      turning and cropping pictures
    clip         the clip's start and end, and the sections
    marker_tab   the Markers tab
    caption_tab  the Captions tab
    saving       snapshots, animations and videos
    tools        the other windows and the menus
    updates      newer releases
"""
