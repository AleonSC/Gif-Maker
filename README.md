# GifMaker

A small Windows desktop app for turning a section of a video into a GIF.

**The library** is the home screen: the videos and pictures in a folder as a grid. Filter
them by **Unseen / Seen** and **Videos / Pictures**, search by name, and sort by
name, date or size. Click a file to see it (videos play silently) with its actions beside
it; double-click or Enter opens it in the editor, and **‹ Library** (or Esc) comes back.
The open file stays as you left it (clip, sections and all): open it again to carry on.
Arrow keys move through the files, **S** / **U** mark them seen or unseen (in the Unseen
list, marking one moves on to the next), a sort key moves the file to its folder (Ctrl+Z
puts it back), F2 renames and Del deletes. **Select several files** with Ctrl+click,
Shift+click or Ctrl+A, and marking, moving, copying and deleting work on all of them at once.
The folder's **subfolders** are above the files: click one to go in, and Backspace (or the
path at the top) to come back out. On the left: **Recent folders** (or drag a folder
onto the window), **Sort into** (your sort-key folders) and **Tools**: Slideshow, Download
link, Record screen, Grid player, Timeline edit and Rename files. The editor has them too, in
its **Tools** menu (Slideshow has its own beside it).

**?** (top right, or the `?` key) lists every keyboard shortcut. GifMaker's windows open where
you left them, and as big as they were.

**Graphics card:** with an NVIDIA card, saved videos (Save video, Timeline edit) and screen
recordings are encoded on it (NVENC): much quicker, and lighter on the CPU. Heavy videos (4K,
HEVC, AV1, VP9) are decoded on the graphics card (any make) for smoother playback and
scrubbing. Either falls back to the CPU by itself; both can be turned off in Settings ›
General.

**Settings** (top right in the library and the editor) holds every preference, in pages:
General (dark mode, one window, autoplay, loop, show in folder after saving, graphics
card), Slideshow,
Sort keys, Recording (frame rate, sound, mouse, folder, screenshot key), Downloads
(quality, folder), Captions and Updates. The Record screen and Download link windows
just ask what to record or download, with a line saying their settings and a
**Settings...** button to change them; Record screen can also **Take screenshot**. The
Make GIF / Save video / Snapshot window shows the preview on the left and its options in
sections on the right (what to save, the animation, crop & turn), with the size, Preview
result and Save below them.

1. **Open...** (Ctrl+O; mp4, mkv, mov, avi, webm, ...), drag a video from Explorer into the
   window, or drop one onto `GifMaker.exe`.
2. Press **Play** (or the spacebar) to watch it with sound (untick **On** under Sound to mute; tick
   **Loop** to have it start over at the end), or
   click and drag on the timeline / use the step buttons / Shift+←→ to find the part
   you want. While you drag, the preview shows quick keyframe thumbnails; the exact frame
   appears as soon as you stop. Rest the mouse on the timeline and a strip of frames
   slides up showing the frames around that point. Rest on a frame to see it in the
   preview (without moving there); click it to jump exactly there. Scroll over the strip
   to load more frames on either side (up to 100 more in all), and Ctrl+scroll to space
   them 1 frame, 5 frames, 1 second or 5 seconds apart.
3. Set the clip by dragging the green (start) and red (end) handles on the timeline, with
   the **[** and **]** buttons on the play bar (or the `[` and `]` keys), which also work
   while the video plays, or by typing times like `12.5` or `1:02.25` into **Start** and
   **End** (Enter jumps there). The **Go** buttons beside them (or `Home` and `End`) move
   the playhead to the clip's start or end. **+ Section** on the play bar keeps the clip as a video
   section (see below).
4. Click **Play clip** to loop just that part. You can drag its start and end while it loops
   to fine-tune it.
5. Click **Make GIF...** (right end of the play bar). Animations can be up to 30 seconds
   long (after the speed change; a boomerang counts twice).
6. The Make GIF window plays a live preview on a loop. Set the **Format** (GIF, WebP or
   animated PNG: the last two keep full colour and are often smaller), **Direction**
   (forward, reverse, or boomerang: forward then back, which loops smoothly), **Speed**,
   **FPS**, **Width**, **Colours** and looping there: the preview follows each change, so
   you see the boomerang, the frame rate, the pixel size and the colours straight away.
   They're remembered for next time. You can also rotate, flip or crop it (drag on
   the picture; pick a crop shape like 1:1 or 16:9 to lock it). While you drag, a magnifier
   beside the pointer shows exactly where it is, and the box snaps to the picture's edges when
   it's near them (keep dragging to pull it away). **Preview result** makes the
   real file and plays it, with its true colours and file size; saving then just keeps it.
   If you've made sections, you can save each one as its own file instead.

**Download link** (in the library's Tools, or Ctrl+L) downloads a video from YouTube or most other video sites and
opens it, ready to clip: paste the page's link, pick the quality and the folder, and click
**Download and open**. You can also copy a link and press Ctrl+V in the window, or drag a
link from the browser onto it. It uses [yt-dlp](https://github.com/yt-dlp/yt-dlp), which
GifMaker fetches the first time (about 18 MB) and keeps up to date by itself, since sites
change often. RedGifs works with any of its links, including the file links
(media.redgifs.com/Name.mp4) its download button gives. When a page has several videos (the main one and
previews of others), GifMaker lists them with their lengths and downloads the one you pick. Copy-protected videos (DRM) and ones that need you to sign in can't be
downloaded.

**Snapshot...** saves the frame you're looking at as a full-resolution PNG or JPEG,
with the same preview window for rotating and cropping first.

**Save video...** saves the clip as a new MP4 (with its sound),
cut exactly at its start and end, after the same rotate/crop preview. To keep several parts of
a video, set the clip and click **+ Section** for each part: the sections appear in
the orange strip under the timeline (click one to change its start and end, then
**✓ Done**; the **Sections** tab at the bottom removes one, or all of them), and **Save video...** joins them in time order and cuts out the rest, or
saves each section as its own numbered video.

**Markers** note moments in a video: press **M** (or **+ Marker** in the **Markers** tab) to put a
marker with a note at the playhead. Markers show as blue flags under the timeline (hover
to read the note, click to jump there), and **List...** (Shift+M) shows them all: click one
to jump to it, edit its note, move it to the playhead or delete it. They're kept with the
video file (in %APPDATA%\GifMaker\markers.json, like seen marks), so they're back whenever
you open it, and they follow the file when GifMaker renames or moves it (or when it's moved
in Explorer). Timeline edit shows and adds markers on the chosen clip's video the same way.

**Captions** turn a video's speech into text, on your computer (nothing is uploaded): click
**Make captions** in the **Captions** tab. It uses [Whisper](https://github.com/ggml-org/whisper.cpp),
which GifMaker fetches the first time with its speech model (Small, 466 MB, or Base, 142 MB
and about twice as fast; with a graphics card, Medium, Large v3 Turbo or Large v3 are more
accurate: Settings › Captions, where you can also set the language or let it detect it). To be quick it skips the parts with no speech, uses all the CPU's cores (at low
priority) and, by default, Fast decoding (2-3 times quicker, a few more mistakes; turn it
off in Settings › Captions). With an NVIDIA graphics card it fetches the graphics card
version the first time (640 MB) and is many times faster; if that doesn't work on the
computer, the CPU is used instead. Long videos are fine: the sound is split at pauses into pieces of a few
minutes, done one after another with the progress shown, and each finished piece is kept,
so **■ Stop** (or closing GifMaker) loses nothing: **Continue** carries on from there. You
can keep using GifMaker, and open other videos, while it works. The captions show over the
video as it plays (untick **Show** to hide them); **List...** shows them all, with a search
box: click one to jump there, fix its words or delete it. They're kept with the video like
markers, and **Export .srt...** saves a subtitle file other players can use. Tick **Burn into
saves** to draw them into the picture of the GIFs and videos you save (Make GIF, Save video,
and Timeline edit, where it's **Captions** on the Save bar); otherwise a saved video keeps
the captions of its parts as captions you can show or hide.

The speed box, sound switch and volume slider on the play bar set the playback speed (the sound keeps its
pitch) and volume; past 100% the slider makes quiet videos up to 4x louder (very loud parts may distort).
The **More** menu at the top renames the open file, copies its path, or deletes it (**Delete...**, or
the Delete key): after asking, to the Recycle Bin, and the next one in the folder opens.

**Files** (top right, or F3) shows the videos in the current folder as thumbnails in a
panel beside the player; click one to open it. The slider at the top of the panel (or
Ctrl + mouse wheel over it) makes the thumbnails bigger or smaller, and the rows refit to
however many fit across; drag the divider between the video and the panel to make it wider
or narrower. Only the thumbnails in view are drawn and made, so folders of thousands of files open
at once and don't keep the computer busy; thumbnails are remembered, so they show at
once next time. Rest the mouse on a video's or GIF's thumbnail (here or in the library)
and it cycles through frames from across the whole video, with a bar showing where each
is from.

**Right-click** a thumbnail for a pop-up menu, like Explorer's, with a big preview of the
file beside it (videos play silently): Open, Rename (F2), Move or Copy to a folder (or
straight to one of your sort-key folders), Show in folder, Copy path, and Delete (Del).
Clicking anywhere else or Esc closes it.

**Seen / unseen:** every file starts unseen; the same menu marks it **seen** (S), shown as a
green frame and name, or unseen again (U). With **Mark seen on click** ticked, the library marks
each file you click on (but not the ones you marked unseen yourself). Marks are kept
between sessions (in %APPDATA%\GifMaker\seen.json), follow files GifMaker renames or
moves, and still find files moved or renamed in Explorer (by their size and date).

Pictures open too (JPG, PNG, BMP, WebP, TIFF, and camera RAW photos: CR2, NEF, ARW, DNG,
RAF, ORF, RW2, PEF and others, shown from the full-size JPEG the camera keeps inside; a RAW
photo can't be replaced, only saved as a copy): the timeline and play bar step aside,
the picture fills the window, and a **Picture** row underneath turns it (**⟲ Left** /
**⟳ Right**, or Ctrl+Shift+R / Ctrl+R), mirrors it (**Flip**) or crops it (**Crop**: drag a box
on the picture, drag its corners or move it, pick a shape like 1:1 or 16:9, then **✓ Done** or
Enter). You see the result straight away; **Apply to file** (Ctrl+S) saves it over the picture
(the original goes to the Recycle Bin), and moving to another file first asks whether to save
it. **Reset** undoes it. **Save copy...** rotates, flips or crops it and saves a
copy, or **Replace original** saves the edit over the file itself (the original goes to the
Recycle Bin, so you can get it back). **‹ ›**, the Files panel, Delete and renaming work with pictures and videos alike.

**Slideshow** (top right, or F5) goes through the folder's files by itself: pick how long
each picture shows (2 seconds to a minute), whether videos play to the end, shuffle, and
whether it starts over at the end. The arrows still work while it runs; F5 or Esc stops it.
Pair it with fullscreen (F11).

**Record screen** records the whole screen (the one GifMaker is on) or an area you drag
out (a magnifier shows exactly where the pointer is, and the corners snap to the edges of
your screens), with the sound the computer plays, at 15 to 60 frames a second. GifMaker steps out of
the way while recording, and a small bar shows the time with **Stop and open** and
**Discard**; the bar isn't in the video. The recording is saved as an MP4 (in
Videos\GifMaker recordings unless you pick another folder) and opens straight away, ready
to clip into GIFs. Hiding the bar from the video needs Windows 10 (version 2004) or later.

**Screenshot key** (Settings › Recording): click it, then press a key combination
(e.g. Ctrl+Shift+S, F9 or Print Screen). From then on that key saves a PNG of the screen the
mouse is on, in the same folder as recordings, from anywhere, even with GifMaker minimized
(GifMaker must still be running). Clear removes it. Windows only.

**Show in folder** (Ctrl+E) opens the folder of the file you're viewing in Explorer, with
the file selected.

**Sort keys** give folders a key each: open Settings › Sort keys, add a folder and press a
letter, a number or a spare F key for it. Then, while viewing a file, pressing that key moves
it into that folder and opens the next one (the Files panel updates too). A file with the
same name already there is kept, and the moved one gets " (2)" added. Ctrl+Z puts the last
sorted file back.

Scroll the mouse wheel over the video (or GIF, or picture) to zoom in around the pointer;
drag to move around while zoomed, and middle-click (or zoom back out) to reset. Once
zoomed in, the picture fills the whole video area whatever its shape. Each step shows at
once and sharpens a moment later. It works while playing and in fullscreen.

The **‹** and **›** buttons beside the video (or the ← → arrow keys, or Page Up / Page
Down) open the previous or
next video in the same folder; tick autoplay (Settings › General) to have each one start playing
as soon as it opens. With **One window** ticked (Settings › General) (the default), videos you open from
Explorer load into the GifMaker that's already open instead of starting another. Resize the window to make the video bigger or smaller; the picture
scales to fit. **⛶** next to the time (or F11, or double-clicking the video) shows the video
fullscreen with the timeline and play bar underneath; Esc goes back.

**Grid player** (in Tools) opens a window for playing several videos (and showing pictures) at once. Add them
with **Add...** or by dragging them in from Explorer; drag a video to move it, drag
its corner to resize it (the picture re-sharpens to the new size), click it to play or
pause, and use its green and red handles to loop part of it. **Save layout...** remembers where the panels are and how big (not what's in them,
and as a share of the window, so it fits any window size); pick it from **Layout** to put
the panels back in those spots, and videos you add after that fill its empty spots.
**Snap to other panels** makes edges snap together (side by side, or lined up) when you drag
or resize a panel close to another one or to the window's edge. Pictures can go on the grid too (they get just a title bar, and re-sharpen when resized). **Arrange** tiles them neatly,
and each one has its own sound switch (off to begin with).

**● Record** on the grid player's toolbar records the panels area (not the toolbar) to an
MP4, with the sound the panels play; click it again (it shows the time) to stop. It uses
the frame rate, mouse and folder from Settings › Recording. Keep the window where it is and
uncovered while recording; afterwards GifMaker offers to open the video.

**Timeline edit** (in Tools) joins parts of several videos and pictures into one video.
Add them with **Add...**, by dragging them in, or with **Add open video** (the video in the
main window, trimmed to its clip, or one clip per section). The clips sit on a track at
the bottom and play left to right: drag one to move it (or use **◀ ▶**), click one to trim it
with the green and red handles (or **[** and **]**), and pick how long each picture shows.
**Duplicate** lets you use another part of the same video, **Sound** keeps or mutes a clip's
sound, and **Play all** previews the whole thing. Drag along the strip at the top of the
track to skim through the whole edit; let go and it plays on from there, clip after clip.
**Crop...** crops the saved video: drag a box on a frame of it (pick a shape like 1:1 or
9:16 to lock it). The saved video keeps the markers of the parts it's made of. **Save video...** makes one MP4 at the size
and frame rate you pick (clips of another shape get black bars, not stretched) and can open
it in GifMaker straight away, ready to make GIFs from.

**Rename files** (in Tools) renames everything in a folder with a numbered pattern,
like `1, 2, 3` or `videogames-1, videogames-2` (with optional zero-padding), in name, date,
size or **colour** order. Colour order first splits the pictures and videos into colour and black-and-white: it
judges only the lit subject (dark backgrounds don't count), so a coloured figure on a black
background is in colour, while a black-and-white picture with a tiny coloured detail (a
cigarette's glow, say) stays with the black-and-whites. Colour ones are sorted by the hue of
their coloured parts (reds, oranges, yellows, greens, blues, purples), the black-and-white
ones dark to light after them; each colour group runs dark-to-light then light-to-dark so
neighbours blend. It reads three frames of each video, with black bars ignored. Look-alikes (the same video re-encoded, resized, trimmed
slightly or renamed) are kept next to each other and marked A, B, C... so duplicates are
easy to spot. What it reads is saved, so sorting the same folder again is instant. Camera RAW photos are renamed too; one named like a
JPG (IMG_0042.CR2 beside IMG_0042.JPG) gets the same new number as it, so the pair stays
matched (untick *RAW photos share their JPG's number* to number them separately). It shows
the old and new names before changing anything, and **Undo last rename** puts them back.

**Dark mode** (Settings › General) switches the whole app to dark colours, title bars included. It's
remembered, and the first time it follows your Windows setting.

Double-click the video's name at the top (or press F2) to rename its file; Enter
saves, Esc cancels, and your clip and sections stay put. **Show in folder after
saving** opens Explorer on each file you save. Hover over any control for a hint.

GIFs are made with ffmpeg's two-pass palette method, which gives much better colors than a
plain conversion. ffmpeg is bundled with the app, so there is nothing else to install.

## Installing and updating

Download **GifMaker-Setup.exe** from the latest release
(https://github.com/AleonSC/Gif-Maker/releases/latest) and run it. It installs for your
user only (no admin password), adds GifMaker to the Start menu, and registers it with
Windows as a video player. Windows only asks whether you trust it this once.

**Making it the default:** tick *Make GifMaker the default for videos* on the installer's
last page (or open *Settings → Apps → Default apps → GifMaker*) and pick the file types you
want, e.g. `.mp4` and `.mkv`. You can also right-click any video, choose *Open with →
Choose another app*, pick GifMaker and tick *Always*. Windows doesn't let apps make
themselves the default, so this one step is yours.

**Updates:** when a newer version is out, an **Update to 1.0.x** button appears at the bottom
right. Click it and GifMaker downloads the new installer, updates itself and reopens, with
your settings kept. Updates it downloads itself don't trigger the "do you trust this" warning.

Every push to the default branch builds a numbered release on GitHub Actions (see
`.github/workflows/build-windows.yml`); other branches' builds are on the **Actions** tab
as artifacts. **GifMaker-portable.zip** runs without installing (unzip it and run
`GifMaker.exe`), but it can't update itself: its update button opens the download page.

### Building it yourself

On Windows with Python 3.10+ installed, run `build.bat`. The app ends up in
`dist\GifMaker\`, and if Inno Setup 6 is installed, the installer at `dist\GifMaker-Setup.exe`.

### Running from source

```
pip install -r requirements.txt
python run_gifmaker.py
```

The tests open the real window and use it (the Windows build runs them too):

```
python -m unittest discover -t . -s tests
```
