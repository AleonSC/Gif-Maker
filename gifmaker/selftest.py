"""`GifMaker.exe --selftest REPORT` checks the packaged app can load everything it needs.

Used by the build to catch missing DLLs or data files in the .exe. Writes one line
per check to REPORT (a windowed .exe has no console) and exits non-zero on failure.
"""

import os
import subprocess
import sys
import tempfile
import traceback


def run(report_path):
    results = []

    def check(name, fn):
        try:
            results.append(f"ok   {name}: {fn()}")
        except Exception:
            results.append(f"FAIL {name}: {traceback.format_exc(limit=2).strip()}")

    from . import ffmpeg_tools as ff

    exe = None

    def ffmpeg():
        nonlocal exe
        exe = ff.find_ffmpeg()
        return exe

    src = None

    def source():
        nonlocal src
        src = os.path.join(tempfile.mkdtemp(), "in.mp4")
        subprocess.run([exe, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=320x180:rate=30", "-f", "lavfi", "-i", "sine",
                        "-t", "2", "-pix_fmt", "yuv420p", src],
                       check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return ff.probe(exe, src)

    def gif():
        dst = os.path.join(os.path.dirname(src), "out.gif")
        vf = ff.transform_filters(90, True, (0.1, 0.1, 0.5, 0.5))
        err = ff.run_with_progress(ff.build_animation_command(exe, src, dst, 0.5, 1.5, 10, 0,
                                                              pre_vf=vf), 1.0)
        assert err is None, err
        return f"{os.path.getsize(dst)} bytes"

    def animations():
        made = []
        for fmt, (ext, _) in ff.ANIMATION_FORMATS.items():
            if fmt not in ff.available_formats(exe):
                raise AssertionError(f"this ffmpeg can't write {fmt}")
            dst = os.path.join(os.path.dirname(src), "boomerang" + ext)
            err = ff.run_with_progress(ff.build_animation_command(
                exe, src, dst, 0.5, 1.0, 10, 160, fmt=fmt, direction="Boomerang"), 1.0)
            assert err is None, f"{fmt}: {err}"
            made.append(f"{fmt} {os.path.getsize(dst)} bytes")
        return ", ".join(made)

    def burnt_captions():
        # Captions are drawn with ffmpeg's ass filter (libass) and a font from Windows.
        from . import captions

        draw = captions.write_burn_files([(0.1, 1.5, "Caption test")], [(0.0, 2.0)],
                                         (320, 180))
        dst = os.path.join(os.path.dirname(src), "captions.mp4")
        err = ff.run_with_progress(ff.build_clip_command(exe, src, dst, [(0.0, 2.0)], True,
                                                         captions=draw), 2.0)
        assert err is None, err
        segs = captions.parse_srt(captions.to_srt([(0.5, 1.25, "a, b")]))
        assert segs == [(0.5, 1.25, "a, b")], segs
        return f"{os.path.getsize(dst)} bytes"

    def gpu_fallback():
        # The graphics card encoders are in this ffmpeg; a save that can't use one (here:
        # pretending there is one) must still come out, made on the CPU.
        enc = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True,
                             text=True, errors="replace").stdout
        assert "h264_nvenc" in enc, "no h264_nvenc in this ffmpeg"
        works = ff.nvenc_works(exe)
        saved = ff._nvenc
        ff._nvenc = True
        try:
            dst = os.path.join(os.path.dirname(src), "gpu.mp4")
            cmd = ff.build_clip_command(exe, src, dst, [(0.0, 1.0)], True)
            assert "h264_nvenc" in cmd
            err = ff.run_with_progress(cmd, 1.0)
            assert err is None, err
        finally:
            ff._nvenc = saved
        return f"NVENC here: {works}; {os.path.getsize(dst)} bytes"

    def stream_file():
        # .ts files (common for downloaded streams) crashed some older ffmpeg builds.
        ts = os.path.join(os.path.dirname(src), "stream.ts")
        subprocess.run([exe, "-y", "-loglevel", "error", "-i", src, "-c:v", "libx264",
                        "-c:a", "aac", "-f", "mpegts", ts],
                       check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        info = ff.probe(exe, ts)  # as the app does: this switches on pre-roll for .ts
        dst = os.path.join(os.path.dirname(src), "from_ts.mp4")
        err = ff.run_with_progress(ff.build_clip_command(exe, ts, dst, [(0.2, 1.2)], True), 1.0)
        assert err is None, err
        out = ff.probe(exe, dst)
        assert out.has_audio and abs(out.duration - 1.0) < 0.1, out
        assert ff.grab_frame(exe, ts, 1.0, 160, 90), "no frame from the .ts"
        return f"{info} -> cut {out.duration:.2f} s"

    def fingerprints():
        from . import similarity as sim
        sig = sim.fingerprint(exe, src)
        assert sig and len(sig["frames"]) == 3, sig
        smaller = os.path.join(os.path.dirname(src), "smaller copy.mp4")
        subprocess.run([exe, "-y", "-loglevel", "error", "-i", src, "-vf", "scale=160:90",
                        "-crf", "30", smaller], check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        assert sim.look_alike(sig, sim.fingerprint(exe, smaller)), "copy not recognised"
        return f"3 frames, colour {sim.swatch_rgb(sig)}; a resized copy is recognised"

    def renaming():
        from . import files
        folder = tempfile.mkdtemp()
        for name, text in (("1.mp4", "one"), ("2.mp4", "two"), ("Clip.MP4", "clip"),
                           ("hidden.mp4", "hidden")):
            with open(os.path.join(folder, name), "w") as f:
                f.write(text)
        if sys.platform == "win32":  # mark one file hidden: it must be left alone
            import ctypes
            ctypes.windll.kernel32.SetFileAttributesW(os.path.join(folder, "hidden.mp4"), 2)
        names = files.list_files(folder, {".mp4"})
        assert "hidden.mp4" not in names or sys.platform != "win32", names
        names = [n for n in names if n != "hidden.mp4"]
        # swap 1 and 2, and change only the case of Clip.MP4
        plan = [("1.mp4", "2.mp4"), ("2.mp4", "1.mp4"), ("Clip.MP4", "clip.mp4")]
        files.rename_all(folder, plan)
        read = lambda n: open(os.path.join(folder, n)).read()
        assert (read("1.mp4"), read("2.mp4")) == ("two", "one")
        assert "clip.mp4" in os.listdir(folder), os.listdir(folder)
        files.rename_all(folder, [(new, old) for old, new in plan])
        assert sorted(os.listdir(folder)) == sorted(["1.mp4", "2.mp4", "Clip.MP4", "hidden.mp4"])
        return f"listed {names}; swap, case change and undo all fine"

    def recycle_bin():
        from . import files
        path = os.path.join(tempfile.mkdtemp(), "delete me.txt")
        with open(path, "w") as f:
            f.write("GifMaker self-test")
        files.send_to_trash(path)
        assert not os.path.exists(path)
        return files.where_it_goes()

    def video():
        dst = os.path.join(os.path.dirname(src), "clip.mp4")
        err = ff.run_with_progress(ff.build_clip_command(exe, src, dst, [(0.2, 0.7), (1.0, 1.5)], True,
                                                      ff.transform_filters(90)), 1.0)
        assert err is None, err
        info = ff.probe(exe, dst)
        assert info.has_audio and abs(info.duration - 1.0) < 0.1, info
        return f"{os.path.getsize(dst)} bytes, {info}"

    def sound():
        import sounddevice
        return f"PortAudio {sounddevice.get_portaudio_version()[1]}"

    def drag_and_drop():
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
        try:
            return "tkdnd " + root.tk.call("package", "require", "tkdnd")
        finally:
            root.destroy()

    def dark_mode():
        import tkinter as tk
        from tkinter import ttk
        from . import theme
        root = tk.Tk()
        try:
            theme.apply(root, True)
            dark = ttk.Style(root).theme_use()
            for name in ("TButton", "Toolbutton", "TCheckbutton", "TMenubutton"):
                # near-white text must not end up on clam's near-white hover colour
                hover = ttk.Style(root).lookup(name, "background", ["active"])
                assert max(root.winfo_rgb(hover)) < 0x8000, f"{name} hover is {hover}"
            theme.apply(root, False)
            return (f"dark uses {dark}, light uses {ttk.Style(root).theme_use()}; "
                    f"Windows prefers dark: {theme.system_prefers_dark()}")
        finally:
            root.destroy()

    def accent_button():
        # The main button is in the accent colour on the screen itself, in both schemes
        # (the native Windows theme ignores the colours of its own buttons).
        import tkinter as tk
        from tkinter import ttk
        from . import theme
        from .screen_recorder import grab_screen_ppm
        seen = []
        for dark in (True, False):
            root = tk.Tk()
            try:
                theme.apply(root, dark)
                button = ttk.Button(root, text="Make GIF...", style="Accent.TButton")
                button.pack(padx=40, pady=40)
                root.geometry("+60+60")
                root.attributes("-topmost", True)
                root.after(700, root.quit)
                root.mainloop()
                area = (button.winfo_rootx() + 4, button.winfo_rooty() + 4, 2, 2)
                ppm = grab_screen_ppm(ff.find_ffmpeg(), area)
                assert ppm, "couldn't look at the screen"
                want = [c >> 8 for c in root.winfo_rgb(theme.colors["select"])]
                got = list(ppm[-3:])
                assert max(abs(a - b) for a, b in zip(want, got)) < 24, (dark, want, got)
                seen.append(f"{'dark' if dark else 'light'} #{bytes(got).hex()}")
            finally:
                root.destroy()
        return ", ".join(seen)

    def hover_hints():
        # A long hint by the bottom right corner wraps, and stays on the screen.
        import tkinter as tk
        from .tooltip import hint_window
        root = tk.Tk()
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            tip = hint_window(root, "A long hint about something. " * 15,
                              (sw - 30, sh - 30, 20, 20))
            root.update()
            x, y, w, h = tip.winfo_rootx(), tip.winfo_rooty(), tip.winfo_width(), tip.winfo_height()
            assert x >= 0 and y >= 0 and x + w <= sw and y + h <= sh, (x, y, w, h, sw, sh)
            return f"{w}x{h} at {x},{y} of {sw}x{sh}"
        finally:
            root.destroy()

    def window_places():
        # A window opens where it was, unless that's off the screens now.
        import tkinter as tk
        from . import theme, windows
        root = tk.Tk()
        try:
            screen = windows.screen_at(root, 200, 200)
            assert screen and screen[2] >= 640 and screen[3] >= 480, screen
            assert windows.screen_at(root, -30000, 200) is None
            saved = theme.load_setting(windows.SETTING, {})
            got = []
            for place in ([500, 400, 60, 70, False], [500, 400, -30000, 70, False]):
                theme.save_setting(windows.SETTING, {"selftest": place})
                window = tk.Toplevel(root)
                window.geometry("300x200")
                windows.remember(window, "selftest")
                root.after(600, root.quit)
                root.mainloop()
                got.append((window.winfo_width(), window.winfo_height(), window.winfo_x()))
                window.destroy()
            if sys.platform == "win32":  # maximized: so again, and back to its size after
                theme.save_setting(windows.SETTING, {"selftest": [500, 400, 60, 70, True]})
                window = tk.Toplevel(root)
                windows.remember(window, "selftest")
                root.after(600, root.quit)
                root.mainloop()
                assert window.state() == "zoomed", window.state()
                window.state("normal")
                root.after(600, root.quit)
                root.mainloop()
                now = theme.load_setting(windows.SETTING, {})["selftest"]
                assert now == [500, 400, 60, 70, False], now
                window.destroy()
            theme.save_setting(windows.SETTING, saved)
            assert got[0][:2] == (500, 400) and got[0][2] >= 60, got
            assert got[1][:2] == (500, 400) and got[1][2] > -1000, got
            return f"screen {screen}, windows {got}"
        finally:
            root.destroy()

    def library():
        # The whole app: several files selected, moved to a subfolder together and put back.
        import tkinter as tk
        from tkinter import messagebox
        from . import seen, theme
        from .app import GifMakerApp
        folder = os.path.realpath(tempfile.mkdtemp())
        sub = os.path.join(folder, "Sorted")
        os.mkdir(sub)
        names = [f"picture {n}.png" for n in (1, 2, 3, 10)]
        for n, name in enumerate(names):
            subprocess.run([exe, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            f"testsrc2=size=64x{48 + 2 * n}", "-frames:v", "1",
                            os.path.join(folder, name)], check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        before = theme.load_setting("library_folder", ""), theme.load_setting("recent_folders", [])
        root = tk.Tk()
        errors = []
        root.report_callback_exception = lambda *e: errors.append("".join(
            traceback.format_exception(*e)[-3:]))
        say, messagebox.showerror = messagebox.showerror, lambda *a, **k: errors.append(str(a))
        try:
            theme.apply(root, True)
            app = GifMakerApp(root, exe)

            def until(done, what):
                for _ in range(100):
                    root.after(100, root.quit)
                    root.mainloop()
                    if done():
                        return
                raise AssertionError(f"never {what}: {app.status.get()} {errors}")

            app.show_library(folder)
            lib, grid = app.library, app.library.browser
            until(lambda: len(lib.paths) == 4, "listed")
            assert [os.path.basename(p) for p in lib.paths] == names, lib.paths
            assert lib.folder_row.folders == [sub], lib.folder_row.folders
            grid._pick(lib.paths[0])
            grid._pick(lib.paths[2], 0x1)  # Shift: up to there
            grid._pick(lib.paths[1], 0x4)  # Ctrl: but not that one
            chosen = lib.selection()
            assert [os.path.basename(p) for p in chosen] == [names[0], names[2]], chosen
            app.actions.mark(chosen, seen.SEEN)
            app.actions.move_to(chosen, sub)
            until(lambda: len(lib.paths) == 2, "moved")
            assert sorted(os.listdir(sub)) == [names[0], names[2]], os.listdir(sub)
            assert seen.is_seen(os.path.join(sub, names[0]))
            app.actions.undo_move()
            until(lambda: len(lib.paths) == 4 and not os.listdir(sub), "put back")
            assert [seen.is_seen(p) for p in lib.paths] == [True, False, True, False]
            app.open_shortcuts()
            until(lambda: app.shortcuts_window.winfo_ismapped(), "listed the shortcuts")
            assert not errors, errors
            return "selected, moved and put back 2 of 4"
        finally:
            messagebox.showerror = say
            app.close()
            theme.save_setting("library_folder", before[0])
            theme.save_setting("recent_folders", before[1])

    def link_download():
        # yt-dlp fetched as on first use, then a download from a local web link,
        # joined with the bundled ffmpeg (real sites can't be relied on in a build).
        import functools
        import http.server
        import shutil
        import threading
        import urllib.parse
        from . import downloader

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle(self):
                try:
                    super().handle()
                except ConnectionError:
                    pass

            def do_GET(self):
                # like video hosts that only serve visitors coming from their site
                if "/locked/" in self.path and "page2" not in (self.headers.get("Referer") or ""):
                    self.send_error(403)
                    return
                super().do_GET()

        cmd = downloader.find_ytdlp() or downloader.fetch_ytdlp()
        version = subprocess.run(cmd + ["--version"], capture_output=True, text=True,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(Quiet, directory=os.path.dirname(src)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            folder = os.path.join(os.path.dirname(src), "downloads")
            os.makedirs(folder)
            # a title Windows' code page can't show (it used to lose the saved file)
            name = "Caf\u00e9 \U0001F600 \u0141\u00f3d\u017a \u65e5\u672c.mp4"
            shutil.copyfile(src, os.path.join(os.path.dirname(src), name))
            url = f"http://127.0.0.1:{server.server_port}/{urllib.parse.quote(name)}"
            path = downloader.run(downloader.build_command(cmd, url, folder, "720p", exe))
            assert os.path.dirname(path) == folder and "\U0001F600" in path, path
            # a page with the main video and a shorter preview: listed, and only the
            # one picked comes down
            preview = os.path.join(os.path.dirname(src), "preview.mp4")
            subprocess.run([exe, "-y", "-loglevel", "error", "-i", src, "-t", "0.5", preview],
                           check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            with open(os.path.join(os.path.dirname(src), "page.html"), "w") as f:
                f.write('<html><title>Page</title><video src="preview.mp4"></video>'
                        '<video src="in.mp4"></video></html>')
            page = f"http://127.0.0.1:{server.server_port}/page.html"
            _title, videos = downloader.list_videos(cmd, page, exe)
            assert [round(v[2] or 0) for v in videos] == [0, 2], videos
            folder2 = os.path.join(os.path.dirname(src), "picked")
            picked = downloader.run(downloader.build_command(cmd, page, folder2, "720p", exe,
                                                            item=2))
            assert os.listdir(folder2) == [os.path.basename(picked)], os.listdir(folder2)
            assert round(ff.probe(exe, picked).duration) == 2, picked

            # a page whose main video is a stream that its server only gives to visitors
            # from the page (which yt-dlp leaves out of its list): found in the page
            locked = os.path.join(os.path.dirname(src), "locked", "Main Video", "hls")
            os.makedirs(locked)
            subprocess.run([exe, "-y", "-loglevel", "error", "-i", src, "-c:v", "libx264",
                            "-c:a", "aac", "-f", "hls", "-hls_playlist_type", "vod",
                            "-master_pl_name", "master.m3u8", os.path.join(locked, "v.m3u8")],
                           check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            base = f"http://127.0.0.1:{server.server_port}"
            with open(os.path.join(os.path.dirname(src), "page2.html"), "w") as f:
                f.write(f'<html><title>Page Two</title><video src="preview.mp4"></video>'
                        f'<video><source src="{base}/locked/Main%20Video/hls/master.m3u8" '
                        f'type="application/x-mpegURL"></video></html>')
            title, videos = downloader.list_videos(cmd, base + "/page2.html", exe)
            streams = [v for v in videos if isinstance(v[0], str)]
            assert len(streams) == 1 and round(streams[0][2] or 0) == 2 and \
                streams[0][1] == "Main Video (stream)", videos
            folder3 = os.path.join(os.path.dirname(src), "stream")
            got = downloader.run(downloader.build_command(cmd, base + "/page2.html", folder3,
                                                         "720p", exe, item=streams[0][0],
                                                         title=title))
            assert os.path.basename(got) == "Page Two.mp4", got
            assert round(ff.probe(exe, got).duration) == 2, got
        finally:
            server.shutdown()
        return (f"yt-dlp {version.stdout.strip()}, downloaded {os.path.getsize(path)} bytes; "
                f"pages with several videos listed and the main one picked, including a "
                f"stream only served to the page")

    def pictures():
        made = []
        for ext in (".jpg", ".png", ".bmp", ".webp", ".tiff"):
            path = os.path.join(os.path.dirname(src), "picture" + ext)
            subprocess.run([exe, "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=300x200", "-frames:v", "1", path], check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            info = ff.probe(exe, path)
            assert ff.is_image(path) and (info.width, info.height) == (300, 200), (ext, info)
            assert ff.grab_frame(exe, path, 0, 150, 100), ext
            made.append(ext)
        # a camera RAW photo (laid out like a CR2) holding a JPEG flagged to be turned
        # 90 degrees: it opens upright, 200 x 300
        import struct
        with open(os.path.join(os.path.dirname(src), "picture.jpg"), "rb") as f:
            jpeg = f.read()
        ifd = struct.pack("<H", 4) + b"".join(
            struct.pack("<HHI", tag, kind, 1) + value for tag, kind, value in (
                (0x0103, 3, struct.pack("<HH", 6, 0)),
                (0x0111, 4, struct.pack("<I", 16 + 2 + 4 * 12 + 4)),
                (0x0112, 3, struct.pack("<HH", 6, 0)),
                (0x0117, 4, struct.pack("<I", len(jpeg))))) + struct.pack("<I", 0)
        raw = os.path.join(os.path.dirname(src), "picture.cr2")
        with open(raw, "wb") as f:
            f.write(b"II*\0" + struct.pack("<I", 16) + b"CR\x02\0\0\0\0\0" + ifd + jpeg)
        info = ff.probe(exe, raw)
        assert ff.is_image(raw) and (info.width, info.height) == (200, 300), ("cr2", info)
        assert ff.grab_frame(exe, raw, 0, 100, 150), "cr2"
        made.append(".cr2")
        return "opened " + " ".join(made)

    def screen_recording():
        # a second of the top-left of the screen, as the Record screen button does
        # (with the computer's sound if there's anything to record it from)
        import queue
        import time
        import tkinter as tk
        from . import screen_recorder as rec
        from . import ui_thread

        why_not = rec.sound_available()
        if sys.platform == "win32":
            import pyaudiowpatch  # noqa: F401  (must be in the build either way)
        out = os.path.join(tempfile.mkdtemp(), "Recording.mp4")
        done = []
        r = rec.Recording(exe, (0, 0, 320, 240), 30, True, why_not is None, out,
                          lambda path, error: done.append((path, error)))
        r.start()
        time.sleep(1.5)
        r.stop()
        deadline = time.time() + 30
        while not done and time.time() < deadline:
            try:
                ui_thread._calls.get(timeout=0.5)()
            except queue.Empty:
                pass
            except tk.TclError:  # left over from a window that has closed (as in ui_thread)
                pass
        assert done, "never finished"
        path, error = done[0]
        assert path and not error, error
        info = ff.probe(exe, path)
        assert (info.width, info.height) == (320, 240) and 0.8 < info.duration < 3, info
        sound = "with sound" if info.has_audio else f"no sound ({why_not or r.sound_error})"
        return f"{info.duration:.1f} s at {info.width}x{info.height}, {sound}"

    check("ffmpeg", ffmpeg)
    check("source video", source)
    check("gif", gif)
    check("graphics card fallback", gpu_fallback)
    check("animations", animations)
    check("video clip", video)
    check("pictures", pictures)
    check("stream (.ts) file", stream_file)
    check("burnt-in captions", burnt_captions)
    check("picture fingerprints", fingerprints)
    check("renaming", renaming)
    check("delete to the Recycle Bin", recycle_bin)
    check("sound", sound)
    check("drag and drop", drag_and_drop)
    check("dark mode", dark_mode)
    check("accent button", accent_button)
    check("hover hints", hover_hints)
    check("window places", window_places)
    check("library", library)
    check("download from a link", link_download)
    check("screen recording", screen_recording)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(results) + "\n")
    return 0 if all(r.startswith("ok") for r in results) else 1


if __name__ == "__main__":
    sys.exit(run(sys.argv[1]))
