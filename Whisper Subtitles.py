#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Whisper Subtitles - Whisper-powered subtitles inside DaVinci Resolve.

Workspace > Scripts > Whisper Subtitles

How it works:
  1. reads the clips on the chosen audio track (the voice-over one) and rebuilds
     them with ffmpeg into a WAV aligned to the timeline, so Whisper hears only
     the voice, without music, and the timings map 1:1 onto the timeline
  2. runs whisper_srt.py, which breaks the lines respecting the character limit
     and the grammar
  3. imports the SRT and drops it on the Subtitle 1 track

The SRT is only a transport format: it is written to a temporary folder, imported,
then deleted along with the media pool clip. The text stays in the timeline
(verified). If you need a file, export it from Resolve.

Everything is logged to ~/whisper_subtitles.log.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

# --------------------------------------------------------------------------------------
# Where whisper_srt.py is installed
# --------------------------------------------------------------------------------------

HOME = os.path.expanduser("~")
MARKER = os.path.join(HOME, ".whisper-subtitles-resolve")   # written by install.sh


def install_home():
    """Where the repo lives: whisper_srt.py plus its virtualenv.

    Resolve does not reliably define __file__ for scripts launched from its menu,
    so the marker file written by install.sh is the primary source of truth.
    """
    env = os.environ.get("WHISPER_SUBTITLES_HOME")
    if env and os.path.isdir(env):
        return env
    try:
        with open(MARKER, encoding="utf-8") as fh:
            path = fh.read().strip()
        if path and os.path.isdir(path):
            return path
    except OSError:
        pass
    try:
        # installed as a symlink: follow it back to the repo
        here = os.path.dirname(os.path.realpath(__file__))
        if os.path.exists(os.path.join(here, "whisper_srt.py")):
            return here
    except NameError:
        pass
    return ""   # nothing found: run_whisper raises with the install instructions


def venv_python(base):
    """The interpreter of the virtualenv built by the installer.

    Windows puts it in .venv\\Scripts\\python.exe, everywhere else in .venv/bin/python.
    Falls back to whatever python is on PATH, for people who installed the
    dependencies globally instead of running the installer.
    """
    for candidate in (os.path.join(base, ".venv", "Scripts", "python.exe"),
                      os.path.join(base, ".venv", "bin", "python")):
        if os.path.exists(candidate):
            return candidate
    from shutil import which
    return which("python3") or which("python") or ""


BASE = install_home()
SCRIPT = os.path.join(BASE, "whisper_srt.py")
PYTHON = venv_python(BASE)

WINDOW_ID = "WhisperSubtitles"
LOGFILE = os.path.join(HOME, "whisper_subtitles.log")

LANGUAGES = [("自動偵測", "auto"), ("繁體中文", "zh-TW"), ("義大利文", "it"),
             ("英文", "en"), ("西班牙文", "es"), ("法文", "fr"), ("德文", "de"),
             ("葡萄牙文", "pt")]
MODELS = [("large-v3（最佳）", "large-v3"), ("turbo（快速）", "turbo"),
          ("medium", "medium"), ("small", "small"), ("base", "base"), ("tiny", "tiny")]

# Whisper only knows "zh", and without a hint it often answers in Simplified. A prompt
# written in Traditional Chinese steers it to Traditional characters.
TRADITIONAL_PROMPT = "以下是繁體中文的字幕，使用臺灣常用的標點符號與用字。"
LANGUAGE_ALIASES = {"zh-TW": ("zh", TRADITIONAL_PROMPT)}


def log_file(msg):
    """File and console only.

    The raw output of whisper_srt.py lands here. Guarded against Resolve's ASCII
    locale, where printing an accented character raises.
    """
    text = str(msg)
    try:
        with open(LOGFILE, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except Exception:
        pass
    for candidate in (text, text.encode("ascii", "replace").decode("ascii")):
        try:
            print("[whisper-sub]", candidate)
            return
        except Exception:
            continue


def utf8_env():
    """Resolve launches scripts with an ASCII locale: without forcing UTF-8, reading
    a child process's output blows up on the first accented character."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("LC_ALL", "en_US.UTF-8")
    env.setdefault("LANG", "en_US.UTF-8")
    return env


def find_ffmpeg():
    from shutil import which
    found = which("ffmpeg")          # normal case: it is on PATH
    if found:
        return found
    for p in ("/usr/local/bin/ffmpeg", "/opt/homebrew/bin/ffmpeg", "/usr/bin/ffmpeg",
              r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
              r"C:\ffmpeg\bin\ffmpeg.exe"):
        if os.path.exists(p):
            return p
    return None


# --------------------------------------------------------------------------------------
# Hooking into Resolve (works from the Scripts menu and from a terminal)
# --------------------------------------------------------------------------------------

def resolve_api_paths():
    """Where Resolve keeps its scripting API, per platform.

    Only needed when the script is run from a terminal: launched from Resolve's
    own Scripts menu, Resolve injects the API and this is never used.
    """
    if sys.platform.startswith("win"):
        program_data = os.environ.get("PROGRAMDATA", "C:\\ProgramData")
        return (os.path.join(program_data, "Blackmagic Design", "DaVinci Resolve",
                             "Support", "Developer", "Scripting"),
                "C:\\Program Files\\Blackmagic Design\\DaVinci Resolve\\fusionscript.dll")
    if sys.platform.startswith("linux"):
        return ("/opt/resolve/Developer/Scripting",
                "/opt/resolve/libs/Fusion/fusionscript.so")
    return ("/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting",
            "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/"
            "Fusion/fusionscript.so")


def get_resolve():
    try:
        return resolve  # injected by Resolve when launched from the menu
    except NameError:
        pass
    api, lib = resolve_api_paths()
    os.environ.setdefault("RESOLVE_SCRIPT_API", api)
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib)
    sys.path.append(os.path.join(api, "Modules"))
    import DaVinciResolveScript as dvr
    return dvr.scriptapp("Resolve")


def get_ui():
    """UIManager and dispatcher, from the Scripts menu or from a terminal."""
    try:
        fu = fusion       # global injected by Resolve
    except NameError:
        fu = None
    try:
        disp_mod = bmd    # same
    except NameError:
        disp_mod = None
    if fu is None or disp_mod is None:
        # DaVinciResolveScript replaces itself with the fusionscript module, which
        # exposes both scriptapp() and UIDispatcher.
        import DaVinciResolveScript as fusionscript
        if fu is None:
            fu = fusionscript.scriptapp("Fusion")
        if disp_mod is None:
            disp_mod = fusionscript
    if fu is None:
        raise RuntimeError("Could not reach Fusion to build the interface.")
    return fu.UIManager, disp_mod.UIDispatcher(fu.UIManager)


# --------------------------------------------------------------------------------------
# Rebuilding the audio of one track
# --------------------------------------------------------------------------------------

def span_label(timeline, project, span):
    """The marked range as mm:ss - mm:ss, for the status line."""
    fps = float(project.GetSetting("timelineFrameRate"))
    origin = timeline.GetStartFrame()

    def mmss(frame):
        total = (frame - origin) / fps
        return "{:d}:{:04.1f}".format(int(total // 60), total % 60)

    return "{} 至 {}（{:.1f} 秒）".format(mmss(span[0]), mmss(span[1]),
                                        (span[1] - span[0]) / fps)


def marked_span(timeline):
    """The in/out range set on the timeline, as absolute frames, or None.

    Careful: GetMarkInOut returns frames counted from the start of the timeline,
    while clips report absolute frames. They have to be put on the same footing.
    """
    try:
        marks = timeline.GetMarkInOut() or {}
    except Exception:
        return None
    mark = marks.get("audio") or marks.get("video") or {}
    if "in" not in mark or "out" not in mark:
        return None
    origin = timeline.GetStartFrame()
    return origin + int(mark["in"]), origin + int(mark["out"]) + 1   # out is inclusive


def restore_marks(timeline, marks):
    """Put the in/out range back: AppendToTimeline wipes it.

    SetMarkInOut takes the same timeline-relative frames GetMarkInOut hands out,
    so this is symmetric. Video and audio are restored separately in case they
    were not the same range.
    """
    if not marks:
        return
    video = marks.get("video") or {}
    audio = marks.get("audio") or {}
    try:
        if video and video == audio:
            timeline.SetMarkInOut(video["in"], video["out"], "all")
            return
        for kind, mark in (("video", video), ("audio", audio)):
            if "in" in mark and "out" in mark:
                timeline.SetMarkInOut(mark["in"], mark["out"], kind)
    except Exception:
        pass


def read_track(timeline, project, track_index, span=None):
    """Clips on the track: source, in-point, duration, position.

    With a span (absolute frames) only the part inside it is kept, and positions
    are measured from the start of the span rather than the start of the timeline.
    """
    fps = float(project.GetSetting("timelineFrameRate"))
    lo, hi = span if span else (timeline.GetStartFrame(), timeline.GetEndFrame())
    segs, sources, skipped = [], [], 0
    for item in (timeline.GetItemListInTrack("audio", track_index) or []):
        mpi = item.GetMediaPoolItem()
        if not mpi:  # transitions and cross-fades carry no media
            continue
        path = mpi.GetClipProperty("File Path")
        if not path or not os.path.exists(path):
            skipped += 1
            continue
        start, end = item.GetStart(), item.GetEnd()
        cut_start, cut_end = max(start, lo), min(end, hi)
        if cut_end <= cut_start:      # entirely outside the marked range
            continue
        if path not in sources:
            sources.append(path)
        segs.append({"src": sources.index(path),
                     "in": (item.GetLeftOffset() + (cut_start - start)) / fps,
                     "dur": (cut_end - cut_start) / fps,
                     "at": (cut_start - lo) / fps})
    return segs, sources, skipped


def build_wav(segs, sources, out_path, log):
    """A 16 kHz mono WAV mirroring the timeline, so the timings map 1:1."""
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("找不到 ffmpeg。Windows 請執行：winget install Gyan.FFmpeg")
    cmd = [ff, "-y", "-loglevel", "error"]
    for p in sources:
        cmd += ["-i", p]
    filt, labels = [], []
    for k, s in enumerate(segs):
        filt.append("[{}:a]atrim=start={:.6f}:end={:.6f},asetpts=PTS-STARTPTS,"
                    "adelay={}:all=1[s{}]".format(s["src"], s["in"], s["in"] + s["dur"],
                                                  int(round(s["at"] * 1000)), k))
        labels.append("[s{}]".format(k))
    filt.append("".join(labels) +
                "amix=inputs={}:normalize=0:dropout_transition=0[out]".format(len(segs)))
    cmd += ["-filter_complex", ";".join(filt), "-map", "[out]", "-ac", "1", "-ar", "16000", out_path]
    log("正在從 {} 個 clip（{} 個來源檔）重建音訊...".format(len(segs), len(sources)))
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=utf8_env())
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed:\n" + r.stderr[-800:])
    return out_path


# --------------------------------------------------------------------------------------
# Whisper
# --------------------------------------------------------------------------------------

def run_whisper(wav, srt, opts, log):
    if not os.path.exists(PYTHON) or not os.path.exists(SCRIPT):
        raise RuntimeError(
            "找不到 whisper_srt.py 與其 virtualenv。\n"
            "請在專案資料夾執行 install.ps1，或設定 WHISPER_SUBTITLES_HOME。\n"
            "搜尋位置：{}".format(BASE or "（未知）"))
    language, prompt = LANGUAGE_ALIASES.get(opts["language"], (opts["language"], None))
    cmd = [PYTHON, SCRIPT, wav, "-o", srt,
           "-m", opts["model"], "-l", language,
           "-c", str(opts["chars"]), "--max-lines", str(opts["lines"]),
           "--min-gap", "{:.4f}".format(opts["gap_sec"]),
           "--offset", "{:.4f}".format(opts.get("offset_sec", 0.0)),
           "--max-time", "{:.4f}".format(opts.get("max_time_sec", 0.0))]
    if prompt:
        cmd += ["--initial-prompt", prompt]
    if opts["fill_gaps"]:
        cmd.append("--fill-gaps")
    if opts["stretch"]:
        cmd.append("--stretch-short")
    if opts["upper"]:
        cmd.append("--uppercase")
    if opts["nopunct"]:
        cmd.append("--no-punct")
    log("使用 {} 轉錄中，可能需要幾分鐘...".format(opts["model"]))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace",
                            env=utf8_env())
    previous = ""
    for line in proc.stdout:
        line = line.strip()
        if not line or line == previous:
            continue
        previous = line
        progress = re.search(r"transcribing\D*(\d+(?:[.,]\d+)?)\s*%", line)
        if progress:
            # on screen only: dozens of lines, they would flood the log
            log("使用 {} 轉錄中... {:.0f}%".format(
                opts["model"], float(progress.group(1).replace(",", "."))), False)
        else:
            log_file(line)
    proc.wait()
    if proc.returncode != 0 or not os.path.exists(srt):
        raise RuntimeError("whisper_srt.py 執行失敗，請查看 " + LOGFILE)
    return srt


# --------------------------------------------------------------------------------------
# Dropping the subtitles into the timeline
# --------------------------------------------------------------------------------------

def srt_time(seconds):
    ms = max(0, int(round(seconds * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    sec, ms = divmod(ms, 1000)
    return "{:02d}:{:02d}:{:02d},{:03d}".format(h, m, sec, ms)


def parse_srt(path):
    """Minimal SRT reader: index, timing line, then the text until a blank line."""
    cues = []
    with open(path, encoding="utf-8") as fh:
        for block in fh.read().replace("\r\n", "\n").strip().split("\n\n"):
            lines = block.split("\n")
            if len(lines) < 3 or "-->" not in lines[1]:
                continue
            a, _, b = lines[1].partition("-->")

            def seconds(stamp):
                hh, mm, rest = stamp.strip().split(":")
                ss, _, milli = rest.replace(".", ",").partition(",")
                return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(milli or 0) / 1000.0

            cues.append({"start": seconds(a), "end": seconds(b),
                         "text": "\n".join(lines[2:])})
    return cues


def write_srt(path, cues):
    with open(path, "w", encoding="utf-8") as fh:
        for i, c in enumerate(sorted(cues, key=lambda x: x["start"]), 1):
            fh.write("{}\n{} --> {}\n{}\n\n".format(
                i, srt_time(c["start"]), srt_time(c["end"]), c["text"]))


def subtitles_in_way(timeline, span):
    """Existing subtitles on Subtitle 1 that the new ones would land on top of.

    With a marked range that is only the subtitles inside it: the rest of the track
    is work we have no business deleting.
    """
    existing = timeline.GetItemListInTrack("subtitle", 1) or []
    if not span:
        return existing
    lo, hi = span
    return [i for i in existing if i.GetStart() < hi and i.GetEnd() > lo]


def read_subtitle_track(timeline, fps, origin):
    """The subtitles already on Subtitle 1, as plain cues.

    Resolve returns a multi-line subtitle with U+2028 between the lines.
    """
    out = []
    for item in (timeline.GetItemListInTrack("subtitle", 1) or []):
        out.append({"start": (item.GetStart() - origin) / fps,
                    "end": (item.GetEnd() - origin) / fps,
                    "text": (item.GetName() or "").replace("\u2028", "\n")})
    return out


def insert_srt(project, timeline, srt, log, replace, span=None):
    """Insert the subtitles, then clean up after ourselves.

    AppendToTimeline always writes to Subtitle 1, and if that track is not empty it
    drops the whole file AFTER whatever is already there instead of aligning it. So
    a partial replacement cannot be done in place: when only a marked range is being
    redone, the subtitles outside it are read back, the track is emptied, and
    everything goes in as one file.
    """
    fps = float(project.GetSetting("timelineFrameRate"))
    origin = timeline.GetStartFrame()
    existing = timeline.GetItemListInTrack("subtitle", 1) or []
    clashing = subtitles_in_way(timeline, span)
    if clashing and not replace:
        raise RuntimeError(
            "Subtitle 1 軌{}已有 {} 句字幕。請勾選「取代現有字幕」，"
            "或先清空該軌。".format("的標記範圍內" if span else "", len(clashing)))

    cues = parse_srt(srt)
    if not cues:
        raise RuntimeError("產生的 SRT 是空的（沒有辨識到語音）。")

    if existing:
        keep = []
        if span:
            lo, hi = (span[0] - origin) / fps, (span[1] - origin) / fps
            keep = [c for c in read_subtitle_track(timeline, fps, origin)
                    if c["end"] <= lo or c["start"] >= hi]
            if keep:
                log("保留範圍外的 {} 句字幕，重做範圍內的 {} 句...".format(
                    len(keep), len(clashing)))
            elif clashing:
                log("取代現有的 {} 句字幕...".format(len(clashing)))
        else:
            log("取代現有的 {} 句字幕...".format(len(existing)))
        timeline.DeleteClips(existing)
        cues = keep + cues
        write_srt(srt, cues)

    mp = project.GetMediaPool()
    if timeline.GetTrackCount("subtitle") == 0:
        timeline.AddTrack("subtitle")
    items = mp.ImportMedia([srt])
    if not items:
        raise RuntimeError("Resolve 拒絕匯入 SRT。")
    # NOTE: passing trackIndex or recordFrame would append the subtitles at the very
    # end of the timeline. With mediaPoolItem alone, and an empty track, they line up -
    # but only relative to the PLAYHEAD: time 0 of the SRT lands wherever it sits. The
    # cue times are measured from the start of the timeline, so park the playhead
    # there for the insert, then put it back where the user left it.
    playhead = None
    try:
        playhead = timeline.GetCurrentTimecode()
        timeline.SetCurrentTimecode(timeline.GetStartTimecode())
    except Exception:
        log("警告：無法把播放頭移到 timeline 起點，字幕位置可能偏移。")
    try:
        ok = mp.AppendToTimeline([{"mediaPoolItem": items[0]}])
    finally:
        if playhead:
            try:
                timeline.SetCurrentTimecode(playhead)
            except Exception:
                pass
    placed = timeline.GetItemListInTrack("subtitle", 1) or []
    n = len(placed)
    try:
        mp.DeleteClips(items)   # the text lives in the timeline now, the clip is dead weight
    except Exception:
        pass
    if not ok or n == 0:
        raise RuntimeError("無法把字幕插入 timeline。")
    # Say so loudly if the first subtitle did not land where its timestamp says.
    expected = origin + int(round(min(c["start"] for c in cues) * fps))
    actual = min(i.GetStart() for i in placed)
    if abs(actual - expected) > 2:
        log("警告：字幕位置偏移 {} 格（第一句應在第 {} 格，實際在第 {} 格）。".format(
            actual - expected, expected, actual))
    else:
        log("完成：Subtitle 1 軌共 {} 句字幕。".format(n))


# --------------------------------------------------------------------------------------
# Interface
# --------------------------------------------------------------------------------------

def list_audio_tracks(timeline):
    """Labels for the audio track picker, plus how many clips each track holds."""
    tracks = []
    for i in range(1, timeline.GetTrackCount("audio") + 1):
        n = len([x for x in (timeline.GetItemListInTrack("audio", i) or [])
                 if x.GetMediaPoolItem()])
        # the clip count stays out of the label, but is kept: it preselects the
        # first track that actually has audio on it
        tracks.append(("A{}  {}".format(i, timeline.GetTrackName("audio", i)), i, n))
    return tracks


def first_track_with_clips(rows):
    for k, (_, _, n) in enumerate(rows):
        if n:
            return k
    return 0


def main():
    # Resolve starts scripts with an ASCII locale: without this, printing an accented
    # character or an em dash raises UnicodeEncodeError.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    resolve_app = get_resolve()
    if resolve_app is None:
        print("Could not connect to Resolve.")
        return
    project = resolve_app.GetProjectManager().GetCurrentProject()
    current = project.GetCurrentTimeline() if project else None
    if not current:
        print("No timeline open.")
        return

    ui, disp = get_ui()

    # One window at a time. FindWindow only reports windows whose script is still
    # running, so this never trips over a leftover from an instance already closed.
    already_open = ui.FindWindow(WINDOW_ID)
    if already_open:
        try:
            already_open.Show()
            already_open.Raise()
        except Exception:
            pass
        print("Whisper Subtitles is already open.")
        return

    fps = float(project.GetSetting("timelineFrameRate"))

    timelines = []
    for i in range(1, (project.GetTimelineCount() or 0) + 1):
        tl = project.GetTimelineByIndex(i)
        if tl:
            timelines.append((tl.GetName(), i))
    current_name = current.GetName()
    default_timeline = next((k for k, (name, _) in enumerate(timelines)
                             if name == current_name), 0)

    tracks = list_audio_tracks(current)

    # Fixed, consistent widths: Fusion widgets do not shrink below the width of their
    # own content, and the layout adds spacing of its own. Without the slack, the last
    # widget on each row spills past the window edge and gets clipped.
    WIN_W, WIN_H = 780, 660
    MARGIN = 24
    LBL = 170                                    # label column
    ROW = 26                                     # row height
    SLACK = 70
    FIELD = WIN_W - 2 * MARGIN - LBL - SLACK

    def row(text, control):
        return ui.HGroup({"Weight": 0}, [
            ui.Label({"Text": text, "Weight": 0, "MinimumSize": [LBL, ROW],
                      "Alignment": {"AlignRight": True, "AlignVCenter": True}}),
            control])

    def combo(wid):
        return ui.ComboBox({"ID": wid, "Weight": 0,
                            "MinimumSize": [FIELD, ROW], "MaximumSize": [FIELD, ROW]})

    def number(wid, value, lo, hi, suffix):
        return ui.HGroup({"Weight": 0}, [
            ui.SpinBox({"ID": wid, "Value": value, "Minimum": lo, "Maximum": hi,
                        "Weight": 0, "MinimumSize": [90, ROW], "MaximumSize": [90, ROW]}),
            ui.Label({"Text": "  " + suffix, "Weight": 0,
                      "MinimumSize": [FIELD - 90, ROW]})])

    def check(wid, text, checked=False):
        return ui.HGroup({"Weight": 0}, [
            ui.Label({"Text": "", "Weight": 0, "MinimumSize": [LBL, ROW]}),
            ui.CheckBox({"ID": wid, "Text": text, "Checked": checked, "Weight": 0,
                         "MinimumSize": [FIELD, ROW]})])

    win = disp.AddWindow({"ID": WINDOW_ID, "WindowTitle": "使用 Whisper 建立字幕",
                          "Geometry": [200, 100, WIN_W, WIN_H]}, [
        ui.VGroup({"Spacing": 6, "Margin": MARGIN}, [
            row("Timeline", combo("Timeline")),
            row("音軌", combo("Track")),
            row("語言", combo("Lang")),
            row("模型", combo("Model")),
            row("每行上限", number("Chars", 18, 4, 60, "個字元")),
            row("行數", combo("Lines")),
            row("字幕間隔", number("Gap", 0, 0, 25, "格")),

            ui.VGap(10),
            check("Fill", "字幕之間不留空隙", True),
            check("Stretch", "延長過短的字幕", True),
            check("Upper", "英文轉大寫"),
            check("NoPunct", "移除標點符號"),
            check("Replace", "取代現有字幕"),

            ui.VGap(10),
            ui.Label({"ID": "Status", "Text": "就緒。", "Weight": 0,
                      "MinimumSize": [LBL + FIELD, 44], "WordWrap": True,
                      "Alignment": {"AlignLeft": True, "AlignTop": True}}),

            ui.VGap(10),
            ui.HGroup({"Weight": 0, "Spacing": 10}, [
                ui.Label({"Text": "", "Weight": 0,
                          "MinimumSize": [LBL + FIELD - 260, 32]}),
                ui.Button({"ID": "Cancel", "Text": "取消", "Weight": 0,
                           "MinimumSize": [120, 30], "MaximumSize": [120, 30]}),
                ui.Button({"ID": "Create", "Text": "建立", "Default": True, "Weight": 0,
                           "MinimumSize": [120, 30], "MaximumSize": [120, 30]})]),
        ])])

    it = win.GetItems()
    for name, _ in timelines:
        it["Timeline"].AddItem(name)
    it["Timeline"].CurrentIndex = default_timeline
    for label, _, _ in tracks:
        it["Track"].AddItem(label)
    it["Track"].CurrentIndex = first_track_with_clips(tracks)
    for label, _ in LANGUAGES:
        it["Lang"].AddItem(label)
    it["Lang"].CurrentIndex = 0  # Auto detect: Whisper works out the language itself
    for label, _ in MODELS:
        it["Model"].AddItem(label)
    it["Lines"].AddItem("單行")
    it["Lines"].AddItem("雙行")

    state = {"tracks": tracks}

    def selected_timeline():
        return project.GetTimelineByIndex(timelines[it["Timeline"].CurrentIndex][1])

    def log(msg, to_file=True):
        """A message for the interface, and by default for the log as well.

        Guarded against Resolve's ASCII locale and against exceptions: Fusion
        swallows errors raised inside event handlers, so a failing log would make
        the message vanish without a trace.
        """
        text = str(msg)
        if to_file:
            log_file(text)
        for candidate in (text, text.encode("ascii", "replace").decode("ascii")):
            try:
                it["Status"].Text = candidate
                break
            except Exception:
                continue

    def ready_message(tl):
        """Says up front whether an in/out range is going to be used."""
        span = marked_span(tl)
        if not span:
            return "就緒。"
        return "就緒：只會處理標記範圍 " + span_label(tl, project, span)

    def on_timeline(ev):
        """Picking another timeline repopulates the audio tracks: they differ."""
        try:
            tl = selected_timeline()
            rows = list_audio_tracks(tl)
            state["tracks"] = rows
            it["Track"].Clear()
            for label, _, _ in rows:
                it["Track"].AddItem(label)
            it["Track"].CurrentIndex = first_track_with_clips(rows)
            log(ready_message(tl), False)   # UI only: on every change it would be log noise
        except Exception as e:
            log("ERROR: {}".format(e))

    def work(opts):
        timeline = selected_timeline()
        # Subtitles always land on the current timeline, so make the chosen one current.
        open_now = project.GetCurrentTimeline()
        if not open_now or timeline.GetName() != open_now.GetName():
            log("切換到 timeline「{}」...".format(timeline.GetName()))
            project.SetCurrentTimeline(timeline)
            timeline = project.GetCurrentTimeline()

        # An in/out range on the timeline means: only do that part. Keep the raw
        # marks too - inserting the subtitles clears them, and losing the range you
        # just set is infuriating.
        try:
            marks = timeline.GetMarkInOut()
        except Exception:
            marks = None
        span = marked_span(timeline)
        if span:
            log("使用標記範圍：{}".format(span_label(timeline, project, span)))
            opts = dict(opts,
                        offset_sec=(span[0] - timeline.GetStartFrame()) / fps,
                        max_time_sec=(span[1] - timeline.GetStartFrame()) / fps)

        # Check right away: no point making the user wait a minute of transcription
        # only to find out the track was occupied.
        clashing = subtitles_in_way(timeline, span)
        if clashing and not opts["replace"]:
            raise RuntimeError(
                "Subtitle 1 軌{}已有 {} 句字幕。請勾選「取代現有字幕」，"
                "或先清空該軌。".format("的標記範圍內" if span else "", len(clashing)))

        segs, sources, skipped = read_track(timeline, project, opts["track"], span)
        if not segs:
            raise RuntimeError("所選音軌上沒有帶媒體的音訊 clip" + (
                "（標記範圍內）。" if span else "。Multicam / 複合 clip 請先攤平。"))
        if skipped:
            log("警告：略過 {} 個 clip（找不到來源檔）".format(skipped))
        # A fresh folder each run: ImportMedia refuses a path it has already imported.
        tmp = tempfile.mkdtemp(prefix="whisper_sub_")
        try:
            wav = os.path.join(tmp, "audio.wav")
            srt = os.path.join(tmp, "subtitles.srt")
            build_wav(segs, sources, wav, log)
            run_whisper(wav, srt, opts, log)
            insert_srt(project, timeline, srt, log, opts["replace"], span)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            restore_marks(timeline, marks)

    def read_options():
        return {
            "track": state["tracks"][it["Track"].CurrentIndex][1],
            "language": LANGUAGES[it["Lang"].CurrentIndex][1],
            "model": MODELS[it["Model"].CurrentIndex][1],
            "chars": int(it["Chars"].Value),
            "lines": 1 if it["Lines"].CurrentIndex == 0 else 2,
            "gap_sec": int(it["Gap"].Value) / fps,
            "fill_gaps": it["Fill"].Checked,
            "stretch": it["Stretch"].Checked,
            "upper": it["Upper"].Checked,
            "nopunct": it["NoPunct"].Checked,
            "replace": it["Replace"].Checked,
        }

    def on_create(ev):
        import traceback
        log_file("--- Create pressed ---")
        try:
            opts = read_options()
            log_file("options: " + repr(opts))
        except Exception:
            log("讀取選項時發生錯誤，請查看 " + LOGFILE)
            try:
                with open(LOGFILE, "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc())
            except Exception:
                pass
            return
        try:
            it["Create"].Text = "處理中..."
        except Exception:
            pass
        try:
            work(opts)
        except Exception as e:
            log("錯誤：{}".format(e))
            try:
                with open(LOGFILE, "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc())
            except Exception:
                pass
        try:
            it["Create"].Text = "建立"
        except Exception:
            pass

    log(ready_message(current), False)

    win.On[WINDOW_ID].Close = lambda ev: disp.ExitLoop()
    win.On.Cancel.Clicked = lambda ev: disp.ExitLoop()
    win.On.Create.Clicked = on_create
    win.On.Timeline.CurrentIndexChanged = on_timeline

    win.Show()
    # Fixed-size window. Inside the AddWindow dict these two land on the content and
    # the frame stays draggable: they must be set as attributes, and only after Show().
    try:
        win.MinimumSize = [WIN_W, WIN_H]
        win.MaximumSize = [WIN_W, WIN_H]
    except Exception:
        pass
    disp.RunLoop()
    win.Hide()


main()
