"""Automatic captions: speech to text with Whisper (whisper.cpp), all on this computer.

whisper.cpp isn't bundled (it would double the app's size): whisper-cli.exe and the
speech model are fetched into %LOCALAPPDATA%\\GifMaker the first time captions are
made, like yt-dlp. Running from source elsewhere can point GIFMAKER_WHISPER at a
whisper-cli built from source.

Long videos: the sound is read out once (16 kHz mono WAV), split into pieces of about
five minutes at pauses in the speech (ffmpeg's silencedetect), and the pieces are
transcribed one after another. Each finished piece is saved straight away, so
stopping (or a crash) loses at most the piece being worked on, and Make captions
carries on from there next time. The language found in the first piece is used for
the rest, and each piece is given the end of the text before it, so the wording
carries on across the joins.

Speed: parts with no speech are skipped (Silero VAD, built into whisper.cpp), every CPU
core is used (at low priority), Fast makes one guess at a time instead of weighing five,
and with an NVIDIA card the CUDA build is fetched and used (the CPU one if it fails).

Captions are kept by filestore (by the video's path, size and modified time, so they
follow it when it's renamed or moved), with the text itself in a file of its own in
%APPDATA%\\GifMaker\\captions. Export .srt writes a standard subtitle file.
"""

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zipfile

from . import ffmpeg_tools as ff
from .filestore import PathStore, app_data_dir

# The newest whisper.cpp release that ships the Windows build (later ones don't, yet),
# checked against its SHA-256 so a broken or tampered download is never run.
WHISPER_VERSION = "v1.9.2"
WHISPER_ZIP = (f"https://github.com/ggml-org/whisper.cpp/releases/download/"
               f"{WHISPER_VERSION}/whisper-bin-x64.zip")
WHISPER_SHA256 = "49dcc16de826f20bd53d44f947a1ae49dfa81f86cad67a64d80820cb192d674a"
# The same release built for NVIDIA graphics cards (CUDA 12.4; it brings the CUDA
# libraries with it, hence the size). Only fetched when there's an NVIDIA card.
WHISPER_GPU_ZIP = (f"https://github.com/ggml-org/whisper.cpp/releases/download/"
                   f"{WHISPER_VERSION}/whisper-cublas-12.4.0-bin-x64.zip")
WHISPER_GPU_SHA256 = "443110ddaad70d4290ab2e77179e31cf712035bbc4fad56bb4519a90c917b39c"
WHISPER_GPU_MB = 640
# Silero VAD, as whisper.cpp ships it, to find the speech so the rest is skipped.
VAD_URL = (f"https://raw.githubusercontent.com/ggml-org/whisper.cpp/{WHISPER_VERSION}/"
           "models/for-tests-silero-v6.2.0-ggml.bin")
VAD_SHA256 = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"
MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{}.bin"
# label -> (model name, download size in MB, SHA-1 as whisper.cpp's models/README.md gives it)
MODELS = {
    "Small (more accurate)": ("small", 466, "55356645c2b361a969dfd0ef2c5a50d530afd8d5"),
    "Base (about twice as fast)": ("base", 142, "465707469ff3a37a2b9b8d8f89f2f99de7299dac"),
    "Medium (better; best with a graphics card)": (
        "medium", 1533, "fd9727b6e1217c2f614f9b698455c4ffd82463b4"),
    "Large v3 Turbo (very good; needs a graphics card)": (
        "large-v3-turbo", 1624, "4af2b29d7ec73d781377bfd1758ca957a807e941"),
    "Large v3 (the most accurate, slowest)": (
        "large-v3", 3095, "ad82bf6a9043ceed055076d0fd39f5f186ff8062"),
}
DEFAULT_MODEL = "Small (more accurate)"
LANGUAGES = {"Detect it": "auto", "English": "en", "Spanish": "es", "French": "fr",
             "German": "de", "Italian": "it", "Portuguese": "pt", "Dutch": "nl",
             "Russian": "ru", "Polish": "pl", "Turkish": "tr", "Arabic": "ar",
             "Hindi": "hi", "Japanese": "ja", "Korean": "ko", "Chinese": "zh"}
PIECE_SECONDS = 300.0  # how much is transcribed at a time
PIECE_SLACK = (60.0, 30.0)  # how far before / after that a pause may move the cut
MIN_LAST_PIECE = 60.0  # a shorter end is joined to the piece before
MAX_LINE = 60  # characters per caption (whisper splits longer ones at words)
TIMEOUT = 30
WORK_KEEP_DAYS = 14  # unfinished work for other videos is cleared after this
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class CaptionError(Exception):
    pass


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ storage
def _captions_dir():
    return os.path.join(app_data_dir(), "captions")


def _drop(record):
    try:
        os.remove(os.path.join(_captions_dir(), record.get("file", "")))
    except OSError:
        pass


_store = PathStore("captions.json", on_drop=_drop)
_cache = {}  # data file name -> segments, so playback doesn't re-read the file


def get(path):
    """[(start, end, text)] of path's captions in time order ([] if it has none)."""
    rec = _store.get(path) if path else None
    if not rec or not rec.get("file"):
        return []
    name = rec["file"]
    if name not in _cache:
        try:
            with open(os.path.join(_captions_dir(), name), encoding="utf-8") as f:
                data = json.load(f)
            _cache[name] = [(float(s), float(e), str(t)) for s, e, t in data["segments"]]
        except (OSError, ValueError, KeyError, TypeError):
            return []
    return list(_cache[name])


def info(path):
    """{"lang", "model"} about path's captions, or None."""
    rec = _store.get(path) if path else None
    return {k: rec.get(k) for k in ("lang", "model")} if rec and rec.get("file") else None


def put(path, segments, lang=None, model=None):
    """Keep segments ([(start, end, text)]) as path's captions (empty: remove them)."""
    old = _store.get(path)
    segments = sorted(((round(s, 3), round(e, 3), t.strip()) for s, e, t in segments
                       if t.strip() and e > s), key=lambda seg: seg[0])
    if not segments:
        _store.put(path, None)
        return
    os.makedirs(_captions_dir(), exist_ok=True)
    name = (old or {}).get("file") or f"{uuid.uuid4().hex}.json"
    temp = os.path.join(_captions_dir(), name + ".tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump({"segments": segments}, f, ensure_ascii=False)
    os.replace(temp, os.path.join(_captions_dir(), name))
    _cache[name] = segments
    lang = lang if lang is not None else (old or {}).get("lang")
    model = model if model is not None else (old or {}).get("model")
    _store.put(path, {"file": name, "lang": lang, "model": model})


def index_at(segments, t):
    """The index of the caption showing at time t, or None. segments is in time order."""
    lo, hi = 0, len(segments)
    while lo < hi:  # the last caption starting at or before t
        mid = (lo + hi) // 2
        if segments[mid][0] <= t:
            lo = mid + 1
        else:
            hi = mid
    i = lo - 1
    return i if i >= 0 and t < segments[i][1] else None


def at(segments, t):
    """The caption showing at time t, or None. segments is in time order."""
    i = index_at(segments, t)
    return None if i is None else segments[i]


# ---------------------------------------------------------------- SRT / ASS
def _srt_time(t):
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(segments):
    return "".join(f"{i}\n{_srt_time(s)} --> {_srt_time(e)}\n{t}\n\n"
                   for i, (s, e, t) in enumerate(segments, 1))


_SRT_TIME = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def parse_srt(text):
    """[(start, end, text)] from SRT text."""
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = block.strip().split("\n")
        for k, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if m:
                g = [int(x) for x in m.groups()]
                start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 10 ** len(m.group(4))
                end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 10 ** len(m.group(8))
                words = " ".join(x.strip() for x in lines[k + 1:] if x.strip())
                if words and end > start:
                    out.append((start, end, words))
                break
    return out


def _font():
    """(folder, font file, family) for burnt-in captions, or None to let ffmpeg choose."""
    if sys.platform == "win32":
        fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        for name, family in (("arialbd.ttf", "Arial"), ("arial.ttf", "Arial"),
                             ("segoeuib.ttf", "Segoe UI"), ("segoeui.ttf", "Segoe UI")):
            if os.path.exists(os.path.join(fonts, name)):
                return fonts, name, family
        return None
    for pattern, family in (("/usr/share/fonts/**/DejaVuSans-Bold.ttf", "DejaVu Sans"),
                            ("/usr/share/fonts/**/DejaVuSans.ttf", "DejaVu Sans"),
                            ("/usr/share/fonts/**/LiberationSans-Bold.ttf", "Liberation Sans"),
                            ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "Arial")):
        found = glob.glob(pattern, recursive=True)
        if found:
            return os.path.dirname(found[0]), os.path.basename(found[0]), family
    return None


def _ass_text(text):
    # Braces start style codes and a backslash starts a line break in ASS.
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def write_burn_files(segments, pieces, size, speed=1.0):
    """Make the files for burning captions into a saved video or animation.

    pieces: [(start, end)] of the source video, in the order they're joined in the
    output (the output's time 0 is the first piece's start). size is the picture's
    (width, height) where the captions are drawn. Returns the ffmpeg filter that
    draws them, or "" if none fall in the pieces. The files go in a temporary
    folder that's cleared next time GifMaker makes some.
    """
    events, offset = [], 0.0
    for start, end in pieces:
        for s, e, text in segments:
            if e > start and s < end:
                a, b = offset + max(s, start) - start, offset + min(e, end) - start
                if b - a > 0.05:
                    events.append((a / speed, b / speed, text))
        offset += end - start
    if not events:
        return ""
    w, h = max(2, int(size[0])), max(2, int(size[1]))
    font = _font()
    folder = _burn_folder()
    family = "Arial"
    if font:
        try:
            shutil.copyfile(os.path.join(font[0], font[1]), os.path.join(folder, font[1]))
            family = font[2]
        except OSError:
            pass
    fs = max(12, round(min(h, w * 1.2) * 0.055))
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{family},{fs},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,"
        f"100,100,0,0,1,{max(1, round(fs * 0.09))},{max(0, round(fs * 0.04))},2,"
        f"{round(w * 0.05)},{round(w * 0.05)},{round(h * 0.05)},1", "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    def ass_time(t):
        cs = int(round(max(0.0, t) * 100))
        hh, cs = divmod(cs, 360000)
        mm, cs = divmod(cs, 6000)
        ss, cs = divmod(cs, 100)
        return f"{hh}:{mm:02d}:{ss:02d}.{cs:02d}"

    for a, b, text in events:
        lines.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{_ass_text(text)}")
    path = os.path.join(folder, f"captions-{uuid.uuid4().hex[:8]}.ass")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return f"ass={filter_path(path)}:fontsdir={filter_path(folder)}"


def filter_path(path):
    """path written for an ffmpeg filter option (C:\\x -> 'C\\:/x', quoted)."""
    p = path.replace("\\", "/").replace(":", "\\:")
    return "'" + p.replace("'", "'\\\\\\''") + "'"


_burn_dir = None


def _burn_folder():
    global _burn_dir
    if _burn_dir is None or not os.path.isdir(_burn_dir):
        root = os.path.join(tempfile.gettempdir(), "GifMaker-captions")
        os.makedirs(root, exist_ok=True)
        # Earlier runs' folders, once they're a day old: newer ones may belong to another
        # GifMaker that's saving right now.
        for name in os.listdir(root):
            folder = os.path.join(root, name)
            try:
                if time.time() - os.path.getmtime(folder) > 86400:
                    shutil.rmtree(folder, ignore_errors=True)
            except OSError:
                pass
        _burn_dir = tempfile.mkdtemp(dir=root)
    return _burn_dir


# ------------------------------------------------------------ whisper.cpp
def _tools_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "GifMaker")


def model_choice(label):
    return MODELS.get(label) or MODELS[DEFAULT_MODEL]


def model_path(label):
    return os.path.join(_tools_dir(), "models", f"ggml-{model_choice(label)[0]}.bin")


_gpu_failed = False


def has_nvidia():
    """True if this computer has an NVIDIA graphics card (its driver is installed)."""
    if sys.platform != "win32":
        return False
    system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    return os.path.exists(os.path.join(system, "nvcuda.dll"))


def _whisper_folder(gpu):
    return os.path.join(_tools_dir(), f"whisper-{'cuda-' if gpu else ''}{WHISPER_VERSION}")


def find_whisper(gpu=False):
    """whisper-cli's path, or None if it isn't here yet (see _fetch_whisper)."""
    env = os.environ.get("GIFMAKER_WHISPER")
    if env and os.path.isfile(env):
        return env
    if sys.platform == "win32":
        folder = _whisper_folder(gpu)
        for found in glob.glob(os.path.join(folder, "**", "whisper-cli.exe"), recursive=True):
            return found
        return None
    return shutil.which("whisper-cli")


def ready(label):
    """True if making captions needs no downloads first."""
    return bool(find_whisper()) and os.path.exists(model_path(label))


def _digest(path, algorithm):
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _download(url, dst, what, on_status, cancelled, total_mb, check):
    """Download url to dst, reporting progress; a broken download resumes next time.
    check is (hash algorithm, hex digest) the file must have."""
    part = dst + ".part"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    have = os.path.getsize(part) if os.path.exists(part) else 0
    headers = {"User-Agent": "GifMaker"}
    if have:
        headers["Range"] = f"bytes={have}-"
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            if have and response.status != 206:  # the server started over
                have = 0
            length = response.headers.get("Content-Length")
            total = have + int(length) if length else total_mb * 1024 * 1024
            with open(part, "ab" if have else "wb") as f:
                done, last = have, 0.0
                while True:
                    if cancelled():
                        raise Cancelled()
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if time.monotonic() - last > 0.3:
                        last = time.monotonic()
                        on_status(f"Getting {what} the first time: {done / 1048576:.0f} of "
                                  f"{total / 1048576:.0f} MB...", None)
        if length and os.path.getsize(part) < total:
            raise CaptionError(f"The download of {what} was cut short. Try again.")
        on_status(f"Checking {what}...", None)
        if _digest(part, check[0]) != check[1]:
            os.remove(part)
            raise CaptionError(f"The download of {what} came out wrong (it isn't the "
                               "expected file). Try again.")
        os.replace(part, dst)
    except OSError as e:
        raise CaptionError(f"Couldn't download {what}: {e}") from e


def _fetch_whisper(on_status, cancelled, gpu=False):
    found = find_whisper(gpu)
    if found:
        return found
    if sys.platform != "win32":
        raise CaptionError("Install whisper.cpp's whisper-cli (or set GIFMAKER_WHISPER to it).")
    folder = _whisper_folder(gpu)
    zip_path = folder + ".zip"
    if gpu:
        _download(WHISPER_GPU_ZIP, zip_path, f"the graphics card speech recogniser "
                  f"({WHISPER_GPU_MB} MB)", on_status, cancelled, WHISPER_GPU_MB,
                  ("sha256", WHISPER_GPU_SHA256))
    else:
        _download(WHISPER_ZIP, zip_path, "the speech recogniser (about 8 MB)", on_status,
                  cancelled, 8, ("sha256", WHISPER_SHA256))
    try:
        on_status("Unpacking the speech recogniser...", None)
        with zipfile.ZipFile(zip_path) as z:
            # Only whisper-cli and the libraries it loads (not the other example tools).
            names = [n for n in z.namelist() if n.lower().endswith(("whisper-cli.exe", ".dll"))
                     and not n.lower().endswith("sdl2.dll")]
            z.extractall(folder + ".tmp", members=names)
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(folder + ".tmp", folder)
    except (OSError, zipfile.BadZipFile) as e:
        raise CaptionError(f"Couldn't unpack the speech recogniser: {e}") from e
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass
    found = find_whisper(gpu)
    if not found:
        raise CaptionError("The speech recogniser download didn't have whisper-cli.exe in it.")
    return found


def _vad_path():
    return os.path.join(_tools_dir(), "models", "silero-v6.2.0-ggml.bin")


def _fetch_vad(on_status, cancelled):
    """The speech finder's model (under 1 MB), or None if it can't be had (captions are
    still made then, only without skipping the parts with no speech)."""
    path = _vad_path()
    if not os.path.exists(path):
        try:
            _download(VAD_URL, path, "the speech finder (1 MB)", on_status, cancelled, 1,
                      ("sha256", VAD_SHA256))
        except CaptionError:
            return None
    return path


def _threads():
    """Every CPU core (whisper-cli runs at low priority, so the rest stays smooth).
    Physical cores where they can be counted: hyper-threads only slow whisper down."""
    logical = os.cpu_count() or 2
    if sys.platform == "win32":
        try:
            import ctypes
            n = ctypes.c_ulong(0)
            ctypes.windll.kernel32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(n))
            buf = ctypes.create_string_buffer(n.value)
            if ctypes.windll.kernel32.GetLogicalProcessorInformationEx(0, buf,
                                                                       ctypes.byref(n)):
                cores, offset = 0, 0
                while offset < n.value:  # (each record: Relationship, Size, ...)
                    size = int.from_bytes(buf.raw[offset + 4:offset + 8], "little")
                    if size <= 0:
                        break
                    cores += 1
                    offset += size
                if 0 < cores <= logical:
                    return cores
        except (OSError, AttributeError, ValueError):
            pass
    return logical


def _fetch_model(label, on_status, cancelled):
    path = model_path(label)
    if os.path.exists(path):
        return path
    name, mb, sha1 = model_choice(label)
    _download(MODEL_URL.format(name), path, f"the {name} speech model ({mb} MB)", on_status,
              cancelled, mb, ("sha1", sha1))
    return path


# ---------------------------------------------------------------- making
def _work_dir(path):
    """Where unfinished work on path is kept: by its size and modified time, not its
    name, so it's still found after the video is renamed or moved."""
    try:
        key = "{}-{}".format(*_stamp(path))
    except OSError:
        key = os.path.normcase(os.path.abspath(path))
    return os.path.join(_tools_dir(), "captions-work", hashlib.sha1(key.encode()).hexdigest()[:16])


def _clear_old_work(keep):
    root = os.path.join(_tools_dir(), "captions-work")
    try:
        names = os.listdir(root)
    except OSError:
        return
    for name in names:
        folder = os.path.join(root, name)
        try:
            old = time.time() - os.path.getmtime(folder) > WORK_KEEP_DAYS * 86400
        except OSError:
            continue
        if old and os.path.normcase(folder) != os.path.normcase(keep):
            shutil.rmtree(folder, ignore_errors=True)


def _stamp(path):
    st = os.stat(path)
    return [st.st_size, st.st_mtime_ns]


def unfinished(path, label, language):
    """How far an earlier, stopped run for path with this model and language got
    (0..1), or None (none, or it would start over)."""
    state = _read_state(_work_dir(path))
    try:
        if state and state["stamp"] == _stamp(path) and \
                state["model"] == model_choice(label)[0] and state.get("language") == language:
            done = sum(b - a for k, (a, b) in enumerate(state["pieces"])
                       if str(k) in state["done"])
            return done / max(0.001, state["pieces"][-1][1])
    except (OSError, KeyError, TypeError, IndexError):
        pass
    return None


def _read_state(folder):
    try:
        with open(os.path.join(folder, "state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_state(folder, state):
    temp = os.path.join(folder, "state.json.tmp")
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)
    os.replace(temp, os.path.join(folder, "state.json"))


def plan_pieces(duration, pauses, piece=PIECE_SECONDS, slack=PIECE_SLACK,
                min_last=MIN_LAST_PIECE):
    """[(start, end)] covering 0..duration, cut near every `piece` seconds, at the
    middle of a pause in the speech where there's one close enough."""
    cuts, at_ = [], 0.0
    while duration - at_ > piece + min_last:
        target = at_ + piece
        near = [p for p in pauses if target - slack[0] <= p <= target + slack[1]]
        cut = min(near, key=lambda p: abs(p - target)) if near else target
        cuts.append(cut)
        at_ = cut
    edges = [0.0, *cuts, duration]
    return [(edges[i], edges[i + 1]) for i in range(len(edges) - 1)]


def _pauses(ffmpeg, wav, cancelled):
    """Middles of the quiet stretches in wav, in seconds."""
    proc = subprocess.Popen([ffmpeg, "-hide_banner", "-nostats", "-i", wav, "-af",
                             "silencedetect=noise=-35dB:d=0.35", "-f", "null", "-"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                            errors="replace", creationflags=_NO_WINDOW)
    pauses, start = [], None
    for line in proc.stderr:
        if cancelled():
            proc.kill()
            proc.wait()
            raise Cancelled()
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = float(m.group(1))
        m = re.search(r"silence_end: (-?[\d.]+)", line)
        if m and start is not None:
            pauses.append((start + float(m.group(1))) / 2)
            start = None
    proc.wait()
    return pauses


_running = set()  # whisper-cli processes, to stop when GifMaker closes


def stop_all():
    for proc in list(_running):
        try:
            proc.kill()
        except OSError:
            pass


def _run_whisper(cmd, on_progress, cancelled):
    """Run whisper-cli; returns the language it found (or None). Raises on failure."""
    low = subprocess.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 0
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, errors="replace",
                            creationflags=_NO_WINDOW | low)
    _running.add(proc)
    lang, tail = None, []
    stop = threading.Event()

    def watch():  # stop it promptly even while it prints nothing
        while not stop.wait(0.2):
            if cancelled() and proc.poll() is None:
                proc.kill()
                return

    threading.Thread(target=watch, daemon=True).start()
    try:
        for line in proc.stderr:
            m = re.search(r"progress\s*=\s*(\d+)%", line)
            if m:
                on_progress(min(100, int(m.group(1))) / 100)
                continue
            m = re.search(r"auto-detected language:\s*(\w+)", line)
            if m:
                lang = m.group(1)
            tail = (tail + [line.rstrip()])[-15:]
        proc.wait()
    finally:
        stop.set()
        _running.discard(proc)
    if cancelled():
        raise Cancelled()
    if proc.returncode != 0:
        raise CaptionError("The speech recogniser stopped with an error:\n" + "\n".join(tail))
    return lang


def make(ffmpeg, path, label, language, on_status, cancelled, fast=True, gpu=False):
    """Transcribe path's speech. Returns [(start, end, text)] and the language.

    on_status(text, fraction or None) reports what's happening; cancelled() stops
    it (raising Cancelled; what's done is kept for next time). Raises CaptionError.
    fast: one guess at a time rather than weighing 5 (2-3 times quicker, a little less
    accurate). gpu: use the NVIDIA graphics card (falls back to the CPU if it can't).
    """
    global _gpu_failed
    exe = cpu_exe = None
    if gpu and has_nvidia() and not _gpu_failed:
        try:
            exe = _fetch_whisper(on_status, cancelled, gpu=True)
        except CaptionError:
            exe = None  # (the CPU one does instead)
    if exe is None:
        exe = cpu_exe = _fetch_whisper(on_status, cancelled)
    model = _fetch_model(label, on_status, cancelled)
    vad = _fetch_vad(on_status, cancelled)
    model_name = model_choice(label)[0]
    folder = _work_dir(path)
    os.makedirs(folder, exist_ok=True)
    _clear_old_work(folder)
    stamp = _stamp(path)
    state = _read_state(folder)
    if not state or state.get("stamp") != stamp or state.get("model") != model_name or \
            state.get("language") != language:
        state = {"stamp": stamp, "model": model_name, "language": language,
                 "pieces": None, "done": {}, "lang": None}
    wav = os.path.join(folder, "audio.wav")

    # 1. The sound, as whisper wants it (once).
    if not state["pieces"] or not os.path.exists(wav):
        try:
            info_ = ff.probe(ffmpeg, path)
        except Exception as e:  # noqa: BLE001 - ffmpeg's own message
            raise CaptionError(str(e)) from e
        if not info_.has_audio:
            raise CaptionError("This video has no sound to make captions from.")
        on_status("Reading the sound...", 0.0)
        cmd = [ffmpeg, "-hide_banner", "-y", "-nostats", "-loglevel", "error",
               "-progress", "pipe:1", "-i", path, "-vn", "-sn", "-dn", "-ac", "1",
               "-ar", "16000", "-c:a", "pcm_s16le", wav]
        err = ff.run_with_progress(cmd, info_.duration,
                                   lambda f: on_status("Reading the sound...", 0.04 * f),
                                   cancelled)
        if err == "cancelled":
            raise Cancelled()
        if err:
            raise CaptionError(f"Couldn't read the sound:\n{err[-800:]}")
        duration = os.path.getsize(wav) / 32000.0  # (16000 samples of 2 bytes a second)
        on_status("Finding the pauses in the speech...", 0.04)
        state["pieces"] = plan_pieces(duration, _pauses(ffmpeg, wav, cancelled))
        state["done"], state["lang"] = {}, None
        _write_state(folder, state)

    # 2. The pieces, one at a time, each kept as soon as it's done.
    pieces = state["pieces"]
    total = max(0.001, pieces[-1][1])
    lang = state["lang"] or (None if language == "auto" else language)
    threads = str(_threads())
    options = ["-t", threads] + (["-bs", "1", "-bo", "1"] if fast else []) + \
        (["--vad", "-vm", vad] if vad else [])
    for k, (a, b) in enumerate(pieces):
        if str(k) in state["done"]:
            continue
        before = sum(y - x for x, y in pieces[:k])

        def progress(f, k=k, a=a, b=b, before=before):
            whole = 0.05 + 0.95 * (before + f * (b - a)) / total
            on_status(f"Making captions: {whole * 100:.0f}%  (part {k + 1} of "
                      f"{len(pieces)})", whole)

        progress(0.0)
        piece_wav = os.path.join(folder, "piece.wav")
        out = os.path.join(folder, "piece")
        for leftover in (piece_wav, out + ".srt"):
            if os.path.exists(leftover):
                os.remove(leftover)
        cut = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                              "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", wav,
                              "-c:a", "pcm_s16le", piece_wav],
                             capture_output=True, text=True, errors="replace",
                             creationflags=_NO_WINDOW)
        if cut.returncode != 0:
            raise CaptionError(f"Couldn't cut the sound:\n{cut.stderr[-800:]}")
        prev = [t for d in state["done"].values() for _, _, t in d]
        args = ["-m", model, "-f", piece_wav, "-l", lang or "auto", *options,
                "-osrt", "-of", out, "-pp", "-ml", str(MAX_LINE), "-sow"]
        if prev:  # carry the wording on from the piece before
            args += ["--prompt", " ".join(prev[-3:])[-200:]]
        try:
            found = _run_whisper([exe] + args, progress, cancelled)
        except CaptionError:
            if cpu_exe is not None:
                raise
            # The graphics card build didn't work here (an old driver, say): the CPU then.
            _gpu_failed = True  # (until GifMaker is started again)
            on_status("The graphics card didn't work for this; using the CPU...", None)
            exe = cpu_exe = _fetch_whisper(on_status, cancelled)
            if os.path.exists(out + ".srt"):
                os.remove(out + ".srt")
            found = _run_whisper([exe] + args, progress, cancelled)
        if lang is None and found:
            lang = state["lang"] = found
        try:
            with open(out + ".srt", encoding="utf-8", errors="replace") as f:
                segs = parse_srt(f.read())
        except OSError:
            segs = []
        state["done"][str(k)] = [(a + s, min(b, a + e), t) for s, e, t in segs]
        _write_state(folder, state)

    segments = [seg for k in range(len(pieces)) for seg in state["done"].get(str(k), [])]
    shutil.rmtree(folder, ignore_errors=True)
    return segments, lang


class Job:
    """Making captions for one video in the background.

    on_status(text, fraction) and on_done(segments, lang, error) are called on the
    background thread (pass them through ui_thread). error is None, "cancelled" or
    a message.
    """

    def __init__(self, ffmpeg, path, label, language, on_status, on_done, fast=True,
                 gpu=False):
        self.path = path
        self.cancel_requested = False
        self.status, self.fraction = "Starting...", 0.0

        def status(text, fraction):
            self.status = text
            if fraction is not None:
                self.fraction = fraction
            on_status(text, fraction)

        def work():
            try:
                segments, lang = make(ffmpeg, path, label, language, status,
                                      lambda: self.cancel_requested, fast=fast, gpu=gpu)
            except Cancelled:
                on_done(None, None, "cancelled")
            except CaptionError as e:
                on_done(None, None, str(e))
            except Exception as e:  # noqa: BLE001 - shown to the user rather than lost
                on_done(None, None, f"{type(e).__name__}: {e}")
            else:
                on_done(segments, lang, None)

        threading.Thread(target=work, daemon=True).start()

    def cancel(self):
        self.cancel_requested = True
