"""Cut the still moments out of a screen recording ("tighten"). The original file is kept.

When an AI agent records itself, most of the video is waiting: between actions it reads the screen
and thinks while nothing moves. tighten() finds the moments where the picture changes and keeps
those, plus a short hold after each change (so the result can be seen) and a short lead-in before
the next one. Everything else is cut.

Detection compares small greyscale copies of the frames, 30 per second. A frame only counts as a
change if it clearly differs from each of the last few pictures seen, so a blinking text caret or
a hover effect that flips back and forth doesn't keep a pause alive.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading

from PIL import Image, ImageChops

from . import engine

RATE = 30.0         # analysed frames per second
BOX = 480           # analysed frames fit in BOX x BOX pixels
THRESHOLD = 12      # something moved: a pixel changed more than this many grey levels (codec noise ~1-3)
MIN_PIXELS = 2      # ... in at least this many pixels
NEW_THRESHOLD = 32  # it is a new picture only if it differs this much (grey levels) ...
NEW_PIXELS = 8      # ... in this many pixels from each recently seen picture. A blinking caret is
                    # 2-4 such pixels after the encoder smooths it over a frame or two; a typed letter is 10+.
HISTORY = 6         # recently seen pictures remembered (caret blink, hover flip-flop)


def _changed_pixels(a: Image.Image, b: Image.Image, threshold: int = THRESHOLD) -> int:
    return sum(ImageChops.difference(a, b).histogram()[threshold + 1:])


def find_changes(path: str, ffmpeg: str, width: int, height: int) -> tuple[list[float], float]:
    """Times (s) where the picture shows something new, and the analysed length."""
    s = min(1.0, BOX / max(width, height))
    aw, ah = max(2, int(width * s) // 2 * 2), max(2, int(height * s) // 2 * 2)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-hwaccel", "auto", "-i", path, "-map", "0:v:0",
           "-vf", f"fps={RATE:g},scale={aw}:{ah}:flags=area,format=gray", "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=engine.CREATE_NO_WINDOW)
    err: list[bytes] = []
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()
    n = aw * ah
    recent: list[Image.Image] = []
    changes: list[float] = []
    k = 0
    while True:
        buf = p.stdout.read(n)
        if len(buf) < n:
            break
        img = Image.frombytes("L", (aw, ah), buf)
        if not recent:
            recent.append(img)
        elif _changed_pixels(img, recent[-1]) >= MIN_PIXELS:
            # compared with the older pictures only, so a slow fade still counts (it drifts away from them)
            if all(_changed_pixels(img, r, NEW_THRESHOLD) >= NEW_PIXELS for r in recent[:-1]):
                changes.append(k / RATE)
            recent.append(img)
            del recent[:-HISTORY]
        k += 1
    p.stdout.close()
    p.wait()
    if k == 0:
        raise RuntimeError("Couldn't read the video: " + b"".join(err).decode("utf-8", "replace")[-400:])
    return changes, k / RATE


def plan(changes: list[float], duration: float, fps: float, hold: float, lead: float,
         head: float = 0.5, tail: float = 1.5, min_cut: float = 0.4) -> list[tuple[float, float]]:
    """Spans to keep: the start, every change with its lead-in and hold, and a tail after the last one.
    Gaps shorter than min_cut stay; span edges sit on the frame grid."""
    spans = [(0.0, head)]
    spans += [(t - lead, t + hold) for t in changes]
    if changes:
        spans.append((changes[-1], changes[-1] + tail))
    merged: list[list[float]] = []
    for a, b in sorted((max(0.0, a), min(duration, b)) for a, b in spans):
        if b <= a:
            continue
        if merged and a - merged[-1][1] < min_cut:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out = []
    for a, b in merged:
        a, b = round(a * fps) / fps, round(b * fps) / fps
        if b > a:
            out.append((a, b))
    return out


def _frame_rate(v: dict) -> tuple[float, str]:
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = (v.get(key) or "").partition("/")
        try:
            f = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        if f > 0:
            return f, v[key]
    return 60.0, "60"


def _unique(path: str) -> str:
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{stem} ({n}){ext}"
        n += 1
    return path


def tighten(path: str, ffmpeg: str, ffprobe: str, *, hold: float = 0.8, lead: float = 0.3, tail: float = 1.5,
            out: str | None = None, encoder: str | None = None, store: dict | None = None) -> dict:
    """Write "<name> (tight).mp4" next to `path` without the still moments. Returns a summary dict."""
    meta = engine.ffprobe_json(ffprobe, path)
    streams = meta.get("streams", [])
    v = next((st for st in streams if st.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(f"No video in {path}")
    fps, rate = _frame_rate(v)
    duration = float(meta.get("format", {}).get("duration", 0) or 0)
    audio = [st for st in streams if st.get("codec_type") == "audio"]

    changes, analysed = find_changes(path, ffmpeg, int(v["width"]), int(v["height"]))
    duration = duration or analysed
    keep = plan(changes, duration, fps, hold, lead, tail=tail) or [(0.0, min(duration, 2.0))]
    gaps = [(a, b) for (_, a), (b, _) in zip([(0.0, 0.0)] + keep, keep + [(duration, duration)]) if b - a > 0.5 / fps]
    result = {"ok": True, "source": path, "source_duration": round(duration, 3), "changes_found": len(changes)}
    if not gaps:
        result.update(path=path, duration=round(duration, 3), cuts=0, note="Nothing to cut: the picture kept changing.")
        return result

    out = os.path.abspath(out) if out else _unique(os.path.splitext(path)[0] + " (tight).mp4")
    parts, pads = [], []
    for i, (a, b) in enumerate(keep):
        parts.append(f"[0:v:0]trim=start={a:.6f}:end={b:.6f},setpts=PTS-STARTPTS[v{i}]")
        pads.append(f"[v{i}]")
        for j in range(len(audio)):
            fade = 0.008 if b - a > 0.05 else 0.0  # tiny fades: no clicks at the cuts
            chain = f"[0:a:{j}]atrim=start={a:.6f}:end={b:.6f},asetpts=PTS-STARTPTS"
            if fade:
                chain += f",afade=t=in:d={fade},afade=t=out:st={b - a - fade:.6f}:d={fade}"
            parts.append(chain + f"[a{i}_{j}]")
            pads.append(f"[a{i}_{j}]")
    outs = "[v]" + "".join(f"[a{j}]" for j in range(len(audio)))
    graph = ";\n".join(parts) + f";\n{''.join(pads)}concat=n={len(keep)}:v=1:a={len(audio)}{outs}"

    enc = encoder or engine.encoders_for(ffmpeg, store)[0]
    gop_fps = max(1, round(fps))
    fd, graph_file = tempfile.mkstemp(prefix="sniprec-tighten-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(graph)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-hwaccel", "auto", "-i", path,
           "-/filter_complex", graph_file, "-map", "[v]"]
    for j, st in enumerate(audio):
        title = (st.get("tags") or {}).get("title") or (st.get("tags") or {}).get("handler_name") or ""
        cmd += ["-map", f"[a{j}]", f"-disposition:a:{j}", "default" if j == 0 else "0"]
        if title:
            cmd += [f"-metadata:s:a:{j}", f"title={title}", f"-metadata:s:a:{j}", f"handler_name={title}"]
    cmd += [*engine.encoder_args(enc, "High", gop_fps, 0), *engine.COLOR_TAGS, "-fps_mode", "cfr", "-r", rate]
    if audio:
        cmd += ["-c:a", "aac", "-b:a", "192k"]
    cmd += ["-movflags", "+faststart", "-metadata", "comment=Recorded with SnipRec (tightened)", out]
    engine.log("tighten: " + subprocess.list2cmdline(cmd))
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=engine.CREATE_NO_WINDOW)
    finally:
        try:
            os.remove(graph_file)
        except OSError:
            pass
    if r.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("Re-encoding failed: " + r.stderr[-600:])
    new = engine.ffprobe_json(ffprobe, out)
    new_dur = float(new.get("format", {}).get("duration", 0) or 0)
    result.update(path=out, duration=round(new_dur, 3), cuts=len(gaps),
                  removed_seconds=round(duration - new_dur, 2),
                  kept=[[round(a, 2), round(b, 2)] for a, b in keep])
    if audio:
        result["warning"] = "Cuts follow the picture only: sound during still moments was cut too."
    return result
