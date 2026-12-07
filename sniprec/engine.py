"""Recording engine: FFmpeg (Windows Graphics Capture -> BT.709 -> GPU encoder) + WASAPI audio.

Pipeline per segment (one FFmpeg process, three worker threads inside FFmpeg):

    gfxcapture (WGC, GPU crop/scale, paced by the compositor)
      ├─ first frame -> wall-clock anchor (printed by showinfo) for A/V alignment
      └─ fps=N (pick the frame nearest each output tick) -> hwdownload --loopback--> swscale BT.709 -> NVENC

Pause/resume = one fragmented-MP4 segment per run. Audio records continuously on its own QPC
timeline and is sliced to the exact wall-clock span of each video segment when saving.

Every segment starts with a short warm-up (WARMUP_S; longer for heavy high-fps loads): while the
encoder opens and the GPU clocks up, a few frames stall.
The encoder is told to put an IDR keyframe exactly where the warm-up ends, and saving cuts the
warm-up off there, so the kept part starts smooth. The UI's countdown hides the warm-up.
"""
from __future__ import annotations

import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

from . import winapi
from .cursor import CursorTracker
from .wasapi import AudioCapture

CREATE_NO_WINDOW = 0x08000000
ABOVE_NORMAL = 0x00008000

QUALITY = {  # name -> (nvenc cq, amf/qsv qp, x264 crf)
    "High": (19, 20, 18),
    "Balanced": (23, 24, 22),
    "Small": (28, 29, 27),
}
SIZE_LIMITS = {"Native": None, "1440p": 1440, "1080p": 1080, "720p": 720}
ENCODER_ORDER = ["h264_nvenc", "h264_amf", "h264_qsv", "libx264"]
WARMUP_S = 0.5        # cut from the start of every segment (encoder start-up stall)
WARMUP_HEAVY_S = 1.5  # loads near the real-time limit settle slower (GPU clocks ramping up): after a
                      # 0.5 s warm-up, 4K60 and 4K display -> 1440p @ 120 still repeated frames for ~0.6 s


def warmup_frames(cfg: "RecordingConfig") -> int:
    w, h = output_size(cfg.rect[2], cfg.rect[3], cfg.size) or cfg.rect[2:]
    heavy = w * h * cfg.fps > 350e6
    return max(1, round((WARMUP_HEAVY_S if heavy else WARMUP_S) * cfg.fps))


def log_dir() -> str:
    d = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SnipRec")
    os.makedirs(d, exist_ok=True)
    return d


def cursor_dir() -> str:
    """Pointer data of recent recordings made with auto zoom (only the newest are kept)."""
    d = os.path.join(log_dir(), "cursor")
    os.makedirs(d, exist_ok=True)
    return d


def log(msg: str):
    try:
        with open(os.path.join(log_dir(), "sniprec.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ FFmpeg discovery
def _run(cmd, timeout=20):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
                          encoding="utf-8", errors="replace")


def has_filter(ffmpeg: str, name: str) -> bool:
    try:
        r = _run([ffmpeg, "-hide_banner", "-h", f"filter={name}"])
        return r.returncode == 0 and f"Filter {name}" in r.stdout
    except Exception:
        return False


def find_ffmpeg(preferred: str | None = None) -> tuple[str | None, str | None]:
    """Return (ffmpeg, ffprobe) for a build that has the gfxcapture filter (FFmpeg 8+)."""
    cands = []
    if preferred:
        cands.append(preferred)
    # next to the app: the project folder, or the folder of SnipRec.exe when built with PyInstaller
    here = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else         os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cands += [os.path.join(here, "ffmpeg", "bin", "ffmpeg.exe"), os.path.join(here, "ffmpeg.exe")]
    if shutil.which("ffmpeg"):
        cands.append(shutil.which("ffmpeg"))
    local = os.environ.get("LOCALAPPDATA", "")
    cands += sorted(glob.glob(os.path.join(local, r"Microsoft\WinGet\Packages\*FFmpeg*\**\bin\ffmpeg.exe"),
                              recursive=True), reverse=True)
    cands += [r"C:\ffmpeg\bin\ffmpeg.exe", r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
              os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"chocolatey\bin\ffmpeg.exe")]
    seen = set()
    for c in cands:
        if not c or not os.path.isfile(c):
            continue
        key = os.path.normcase(os.path.realpath(c))
        if key in seen:
            continue
        seen.add(key)
        if has_filter(c, "gfxcapture"):
            probe = os.path.join(os.path.dirname(c), "ffprobe.exe")
            if not os.path.isfile(probe):
                probe = shutil.which("ffprobe") or probe
            return c, probe
    return None, None


def probe_encoders(ffmpeg: str) -> list[str]:
    ok = []
    for enc in ENCODER_ORDER:
        try:
            r = _run([ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x240:r=30",
                      "-frames:v", "3", "-pix_fmt", "nv12", "-c:v", enc, "-f", "null", "-"], timeout=30)
            if r.returncode == 0:
                ok.append(enc)
        except Exception:
            pass
    return ok


def encoders_for(ffmpeg: str, store: dict | None = None) -> list[str]:
    """Usable H.264 encoders, best first. Cached in the settings (keyed by the FFmpeg build) because
    probing test-encodes with each one and takes a second or two."""
    try:
        st = os.stat(ffmpeg)
        key = f"{os.path.realpath(ffmpeg)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        key = None
    cache = (store or {}).get("encoders_cache") or {}
    if key and cache.get(key):
        return cache[key]
    encs = probe_encoders(ffmpeg) or ["libx264"]
    if key and store is not None:
        store["encoders_cache"] = {key: encs}
        try:
            from . import settings
            settings.save(store)
        except OSError:
            pass
    return encs


def safe_filename(text: str, limit: int = 120) -> str:
    """Text usable as a Windows file name: no \\ / : * ? " < > | or control characters."""
    bad = set('\\/:*?"<>|')
    out = "".join(" " if c in bad or ord(c) < 32 else c for c in (text or ""))
    return " ".join(out.split())[:limit].rstrip(" .")


def ffprobe_json(ffprobe: str, path: str) -> dict:
    try:
        r = _run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path])
        return json.loads(r.stdout or "{}")
    except Exception:
        return {}


# ------------------------------------------------------------------ geometry helpers
def even(v: int) -> int:
    return max(2, int(v) // 2 * 2)


def output_size(w: int, h: int, limit_name: str) -> tuple[int, int] | None:
    """Fit inside 16:9-ish box for the limit (e.g. 1080p -> 1920x1080 or 1080x1920). None = native."""
    limit = SIZE_LIMITS.get(limit_name)
    if not limit:
        return None
    long_max, short_max = limit * 16 // 9, limit
    lw, sh = (w, h) if w >= h else (h, w)
    s = min(1.0, long_max / lw, short_max / sh)
    if s >= 0.999:
        return None
    return even(round(w * s)), even(round(h * s))


SIZE_ORDER = ["Native", "1440p", "1080p", "720p"]
# Output pixels per second the capture -> encode chain sustains in real time. Measured on an RTX 3090,
# whole 4K display: 4K60 (498 M/s) is smooth, 1440p120 (442 M) nearly so, but 1440p144 (531 M) collapses
# to ~40 distinct frames/s and 4K120 to ~26. Past the limit the video stutters instead of degrading gently.
MAX_PIXEL_RATE_MPX = 500
KEEP_CURSOR_FILES = 50


def fit_size(w: int, h: int, fps: int, size: str, max_mpx: float = MAX_PIXEL_RATE_MPX) -> tuple[str, str | None]:
    """The size to record at: `size`, or the next smaller preset when `size` at `fps` is more than
    real-time capture and encoding keep up with. Keeps the frame rate. Returns (size, note or None)."""
    start = SIZE_ORDER.index(size) if size in SIZE_ORDER else 0
    name = SIZE_ORDER[start]
    for name in SIZE_ORDER[start:]:
        ow, oh = output_size(w, h, name) or (w, h)
        if ow * oh * fps <= max_mpx * 1e6:
            break
    if name == size:
        return size, None
    sw, sh = output_size(w, h, size) or (w, h)
    ow, oh = output_size(w, h, name) or (w, h)
    return name, (f"{sw}×{sh} at {fps} fps is more than this PC can encode live, "
                  f"so the video was saved at {ow}×{oh} to stay smooth at {fps} fps.")


def clamp_region(rect, mon: winapi.Monitor, min_w=160, min_h=120):
    """Clamp an absolute rect to one monitor, enforce encoder minimums, make dimensions even."""
    x, y, w, h = rect
    x0, y0 = max(x, mon.left), max(y, mon.top)
    x1, y1 = min(x + w, mon.right), min(y + h, mon.bottom)
    w, h = max(0, x1 - x0), max(0, y1 - y0)
    if w < min_w:
        cx = x0 + w // 2
        w = min(min_w, mon.width)
        x0 = min(max(mon.left, cx - w // 2), mon.right - w)
    if h < min_h:
        cy = y0 + h // 2
        h = min(min_h, mon.height)
        y0 = min(max(mon.top, cy - h // 2), mon.bottom - h)
    return x0, y0, even(w), even(h)


# ------------------------------------------------------------------ config & result
@dataclass
class RecordingConfig:
    monitor: winapi.Monitor
    rect: tuple  # absolute physical pixels (x, y, w, h)
    fps: int = 60
    size: str = "Native"
    quality: str = "High"
    encoder: str = "h264_nvenc"
    cursor: bool = True
    system_audio: bool = True
    mic: bool = False
    mic_device: str | None = None
    out_dir: str = ""
    audio_offset_ms: int = 0  # + delays audio relative to video
    separate_tracks: bool = False  # with mic + system: also keep each as its own track (for editing)
    name: str = ""  # file name without .mp4; default: "<name_prefix> <date> <time>"
    name_prefix: str = "Screen Recording"
    track_cursor: bool = False  # note where the pointer goes and clicks (auto zoom works from that)


@dataclass
class Segment:
    path: str
    anchor_us: int | None = None
    duration: float = 0.0
    proc: subprocess.Popen | None = None
    stderr_tail: list = field(default_factory=list)
    ending: bool = False
    mark_us: int | None = None  # wall clock of the pause/stop click: the segment is trimmed here
    start_time: float = 0.0     # first timestamp in the file
    head_s: float = WARMUP_S    # warm-up cut from the start (a whole number of frames)

    @property
    def go_us(self) -> int | None:
        """Wall clock of the first kept frame."""
        return None if self.anchor_us is None else self.anchor_us + round(self.head_s * 1e6)


def drain_seconds(cfg: "RecordingConfig") -> float:
    """How long to keep FFmpeg running after a stop click so frames still in flight reach the file."""
    _, _, w, h = cfg.rect
    ow, oh = output_size(w, h, cfg.size) or (w, h)
    return 0.6 + 0.8 * min(1.5, (ow * oh) / (3840 * 2160))


def encoder_args(enc: str, quality: str, fps: int, warmup: int) -> list[str]:
    """No B-frames: display order == decode order, so pause/resume pieces join and trim exactly
    and editors scrub smoothly. 1 s GOP for snappy seeking, plus one forced IDR where the warm-up ends.

    NVENC p4: at 4K60 without B-frames p5 falls to ~30-44 fps on an RTX 3090, p4 holds 60."""
    cq, qp, crf = QUALITY.get(quality, QUALITY["High"])
    gop = str(max(1, int(fps)))
    key = ["-force_key_frames", f"expr:eq(n,{warmup})"]
    if enc.endswith("_nvenc"):
        return ["-c:v", enc, "-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0",
                "-profile:v", "high" if enc.startswith("h264") else "main", "-g", gop, "-bf", "0",
                *key, "-forced-idr", "1"]
    if enc.endswith("_amf"):
        return ["-c:v", enc, "-quality", "balanced", "-rc", "cqp", "-qp_i", str(qp), "-qp_p", str(qp + 1),
                "-g", gop, "-bf", "0", *key, "-forced_idr", "1"]
    if enc.endswith("_qsv"):
        return ["-c:v", enc, "-preset", "faster", "-global_quality", str(qp), "-g", gop, "-bf", "0",
                *key, "-forced_idr", "1"]
    return ["-c:v", "libx264", "-preset", "superfast", "-crf", str(crf), "-g", gop, "-bf", "0",
            *key, "-forced-idr", "1"]


COLOR_TAGS = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]


def build_capture_cmd(ffmpeg: str, cfg: RecordingConfig, out_path: str) -> list[str]:
    mon = cfg.monitor
    x, y, w, h = cfg.rect
    ox, oy = x - mon.left, y - mon.top
    fps = int(cfg.fps)
    src = (f"gfxcapture=hmonitor={mon.handle}:max_framerate={max(fps, mon.hz)}"
           f":capture_cursor={1 if cfg.cursor else 0}"
           f":crop_left={ox}:crop_top={oy}:crop_right={mon.width - ox - w}:crop_bottom={mon.height - oy - h}")
    osz = output_size(w, h, cfg.size)
    if osz:
        src += f":width={osz[0]}:height={osz[1]}:resize_mode=scale:scale_mode=bicubic"
    threads = max(2, min(8, (os.cpu_count() or 4) // 2))
    g1 = (f"{src},split=2[c][a];"
          f"[a]trim=end_frame=1,settb=1/1000000,setpts=time(0)/TB,showinfo,nullsink;"
          f"[c]fps={fps},hwdownload,format=bgra[raw]")
    g2 = (f"[dec:0]scale=out_color_matrix=bt709:out_range=tv:threads={threads},format=nv12,"
          f"setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[v]")
    return [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "info", "-y",
            "-filter_complex", g1, "-map", "[raw]", "-c:v", "wrapped_avframe", "-fps_mode", "passthrough",
            "-f", "null", "-",
            "-dec", "0:0",
            "-filter_complex", g2, "-map", "[v]", "-fps_mode", "cfr", "-r", str(fps),
            *encoder_args(cfg.encoder, cfg.quality, fps, warmup_frames(cfg)), *COLOR_TAGS,
            "-video_track_timescale", str(fps * 1000),
            "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", out_path]


# ------------------------------------------------------------------ recorder
class Recorder:
    """Drive one recording session. Thread-safe command methods; results arrive on `events`.

    Events (tuples): ("live", go_us) as soon as frames flow - go_us is the wall clock (µs) where the
    kept recording starts, usually ~0.5 s ahead; ("paused",), ("saving",), ("saved", info_dict),
    ("discarded",), ("error", message), ("warning", message), ("crashed", stderr_tail).
    """

    def __init__(self, cfg: RecordingConfig, ffmpeg: str, ffprobe: str):
        self.cfg = cfg
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.tmp = os.path.join(log_dir(), "tmp", f"{stamp}-{os.getpid()}")  # app + Claude's recorder can overlap
        os.makedirs(self.tmp, exist_ok=True)
        self.events: queue.Queue = queue.Queue()
        self.segments: list[Segment] = []
        self.audio: list[AudioCapture] = []
        self.state = "idle"  # idle -> arming -> live <-> paused -> saving -> done
        self._cmds: queue.Queue = queue.Queue()
        self._heartbeat: winapi.CaptureHeartbeat | None = None
        self.cursor: CursorTracker | None = None
        self._worker = threading.Thread(target=self._work, daemon=True, name="recorder")
        self._worker.start()
        self.started_wall = time.time()

    # -------------------------------------------------- public (any thread)
    def arm_audio(self):
        self._cmds.put(("arm_audio", None))

    def start(self):
        self._cmds.put(("start", None))

    def pause(self):
        self._mark(winapi.wall_us())
        self._cmds.put(("pause", None))

    def resume(self):
        self._cmds.put(("start", None))

    def stop(self):
        self._mark(winapi.wall_us())
        self._cmds.put(("stop", None))

    def discard(self):
        self._cmds.put(("discard", None))

    def _mark(self, now_us: int):
        cur = self.segments[-1] if self.segments else None
        if cur is not None and cur.proc is not None and cur.mark_us is None:
            cur.mark_us = now_us

    def elapsed(self) -> float:
        total = 0.0
        for s in self.segments:
            if s.proc is None:
                total += s.duration
            elif s.anchor_us:
                end = s.mark_us or winapi.wall_us()
                total += max(0.0, (end - s.go_us) / 1e6)
        return total

    # -------------------------------------------------- worker
    def _work(self):
        while True:
            cmd, _ = self._cmds.get()
            try:
                if cmd == "arm_audio":
                    self._arm_audio()
                elif cmd == "start" and self.state in ("idle", "arming", "paused"):
                    self._arm_audio()
                    if self.cfg.track_cursor and self.cursor is None:
                        self.cursor = CursorTracker()
                        self.cursor.start()
                    self._start_segment()
                elif cmd == "pause" and self.state == "live":
                    self._end_segment()
                    self.state = "paused"
                    self.events.put(("paused",))
                elif cmd == "stop" and self.state in ("live", "paused", "arming", "idle"):
                    self.state = "saving"
                    self.events.put(("saving",))
                    self._end_segment()
                    self._stop_audio()
                    self._stop_cursor()
                    info = self._finalize()
                    self.state = "done"
                    self.events.put(("saved", info))
                    return
                elif cmd == "discard":
                    self.state = "done"
                    self._end_segment(force=True)
                    self._stop_audio()
                    self._stop_cursor()
                    shutil.rmtree(self.tmp, ignore_errors=True)
                    self.events.put(("discarded",))
                    return
            except Exception as e:
                log(f"recorder error: {e!r}")
                self.state = "done"
                self._kill_all()
                self._stop_audio()
                self._stop_cursor()
                # Keep the pieces if any hold video (the only copy if saving failed); else tidy up.
                if not any(os.path.exists(s.path) and os.path.getsize(s.path) > 0 for s in self.segments):
                    shutil.rmtree(self.tmp, ignore_errors=True)
                else:
                    log(f"recorded pieces kept in {self.tmp}")
                self.events.put(("error", str(e)))
                return

    def _arm_audio(self):
        if self.audio or self.state not in ("idle",):
            return
        self.state = "arming"
        wanted = []
        if self.cfg.system_audio:
            wanted.append(("system", True, None))
        if self.cfg.mic:
            wanted.append(("mic", False, self.cfg.mic_device))
        for label, loop, dev in wanted:
            a = AudioCapture(os.path.join(self.tmp, f"{label}.raw"), loop, dev, label)
            a.start()
            self.audio.append(a)
        for a in list(self.audio):
            a.ready.wait(4)
            if a.error or not a.is_alive():
                self.audio.remove(a)
                msg = f"{a.label} audio unavailable ({a.error or 'no response'}) - recording without it"
                log(msg)
                self.events.put(("warning", msg))
            else:
                log(f"audio {a.label}: {a.device_name} {a.rate} Hz x{a.channels} {a.sample_fmt}")

    def _start_segment(self):
        seg = Segment(os.path.join(self.tmp, f"seg{len(self.segments):03d}.mp4"),
                      head_s=warmup_frames(self.cfg) / self.cfg.fps)
        cmd = build_capture_cmd(self.ffmpeg, self.cfg, seg.path)
        log("ffmpeg: " + subprocess.list2cmdline(cmd))
        self._start_heartbeat()
        seg.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    creationflags=CREATE_NO_WINDOW | ABOVE_NORMAL)
        self.segments.append(seg)
        got_anchor = threading.Event()

        def reader():
            pat = re.compile(rb"Parsed_showinfo.*?\bn:\s*0\s+pts:\s*(\d+)")
            for raw in iter(seg.proc.stderr.readline, b""):
                if seg.anchor_us is None:
                    m = pat.search(raw)
                    if m:
                        seg.anchor_us = int(m.group(1))
                        got_anchor.set()
                        continue
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    seg.stderr_tail.append(line)
                    del seg.stderr_tail[:-40]
            got_anchor.set()
            if seg.anchor_us is not None and not seg.ending:  # FFmpeg died mid-recording
                log("ffmpeg exited unexpectedly:\n" + "\n".join(seg.stderr_tail[-20:]))
                self.events.put(("crashed", "\n".join(seg.stderr_tail[-8:])))

        threading.Thread(target=reader, daemon=True, name="ffmpeg-stderr").start()
        got_anchor.wait(15)
        if seg.anchor_us is None:
            self._end_segment(force=True)
            tail = "\n".join(seg.stderr_tail[-12:])
            log("ffmpeg failed to start:\n" + tail)
            raise RuntimeError("Capture failed to start.\n\n" + (tail or "FFmpeg produced no output."))
        self.state = "live"
        self.events.put(("live", seg.go_us))

    def _end_segment(self, force: bool = False):
        if not self.segments:
            return
        seg = self.segments[-1]
        p = seg.proc
        if p is None:
            return
        if seg.mark_us is None:
            seg.mark_us = winapi.wall_us()
        if not force and p.poll() is None:
            # let frames still queued inside FFmpeg reach the file; the extra tail is trimmed when saving
            wait = (seg.mark_us - winapi.wall_us()) / 1e6 + drain_seconds(self.cfg)
            if wait > 0:
                time.sleep(wait)
        seg.ending = True
        if not force and p.poll() is None:
            try:
                p.stdin.write(b"q")
                p.stdin.flush()
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                log("ffmpeg did not stop in time; killing")
        if p.poll() is None:
            p.kill()
            p.wait(5)
        self._stop_heartbeat()
        info = ffprobe_json(self.ffprobe, seg.path) if os.path.exists(seg.path) else {}
        fmt = info.get("format", {})
        try:
            file_dur = float(fmt.get("duration", 0.0))
            seg.start_time = float(fmt.get("start_time", 0.0))
        except (TypeError, ValueError):
            file_dur = 0.0
        wanted = (seg.mark_us - seg.go_us) / 1e6 if seg.anchor_us else 0.0
        usable = file_dur - seg.start_time - seg.head_s
        fps = self.cfg.fps
        seg.duration = max(0, int(min(usable, wanted) * fps + 1e-6)) / fps  # whole frames keep the joins CFR
        seg.proc = None
        log(f"segment {os.path.basename(seg.path)}: anchor={seg.anchor_us} file={file_dur:.3f}s head={seg.head_s:.3f}s "
            f"until-click={wanted:.3f}s used={seg.duration:.3f}s start={seg.start_time:.3f} exit={p.returncode}")
        if p.returncode not in (0, None) and seg.duration <= 0:
            log("ffmpeg stderr:\n" + "\n".join(seg.stderr_tail[-20:]))

    def _kill_all(self):
        for s in self.segments:
            if s.proc is not None and s.proc.poll() is None:
                s.proc.kill()
            s.proc = None
        self._stop_heartbeat()

    def _start_heartbeat(self):
        """Keep frames coming while the recorded area is still (see winapi.CaptureHeartbeat)."""
        self._stop_heartbeat()
        mon = self.cfg.monitor
        hb = winapi.CaptureHeartbeat(mon.right - 1, mon.bottom - 1)
        hb.start()
        hb.ready.wait(2)
        if not hb.hwnd:
            log("capture heartbeat window could not be created; still screens may record short")
        self._heartbeat = hb

    def _stop_heartbeat(self):
        hb, self._heartbeat = self._heartbeat, None
        if hb is not None:
            hb.stop()

    def _stop_audio(self):
        for a in self.audio:
            a.stop()

    def _stop_cursor(self):
        if self.cursor is not None:
            self.cursor.stop()

    def _save_cursor(self, out: str, segs: list[Segment]) -> str | None:
        """Write where the pointer went and clicked, on the video's own timeline (see cursor.py)."""
        try:
            data = self.cursor.timeline([(s.go_us, s.duration) for s in segs], self.cfg.rect)
            d = cursor_dir()
            path = os.path.join(d, os.path.splitext(os.path.basename(out))[0] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))
            for old in sorted(glob.glob(os.path.join(d, "*.json")), key=os.path.getmtime)[:-KEEP_CURSOR_FILES]:
                os.remove(old)
            log(f"cursor: {len(data['moves'])} moves, {sum(1 for c in data['clicks'] if c[2])} presses -> {path}")
            return path
        except Exception as e:  # the video itself is fine without it
            log(f"cursor data not saved: {e!r}")
            return None

    # -------------------------------------------------- saving
    def _assemble_audio(self, a: AudioCapture, segs: list[Segment]) -> str | None:
        """Cut this track to the exact wall-clock span of every video segment and join the pieces."""
        if not os.path.exists(a.path):
            return None
        out = a.path[:-4] + ".cut.raw"
        ba, rate = a.block_align, a.rate
        size = os.path.getsize(a.path)
        total_frames = size // ba
        offset_us = self.cfg.audio_offset_ms * 1000
        with open(a.path, "rb") as src, open(out, "wb") as dst:
            for s in segs:
                start = round((s.go_us - offset_us - a.wall0_us) * rate / 1e6)
                count = round(s.duration * rate)
                pos = start
                end = start + count
                if pos < 0:  # audio began after the video: lead with silence
                    pad = min(-pos, count)
                    dst.write(bytes(pad * ba))
                    pos += pad
                while pos < end:
                    if pos >= total_frames:
                        dst.write(bytes((end - pos) * ba))
                        break
                    n = min(end - pos, total_frames - pos, 1 << 16)
                    src.seek(pos * ba)
                    dst.write(src.read(n * ba))
                    pos += n
        return out

    def _finalize(self) -> dict:
        segs = [s for s in self.segments if s.anchor_us and s.duration > 0 and os.path.exists(s.path)]
        if not segs:
            raise RuntimeError("Nothing was recorded.")
        os.makedirs(self.cfg.out_dir, exist_ok=True)
        name = safe_filename(self.cfg.name) or time.strftime(f"{safe_filename(self.cfg.name_prefix)} %Y-%m-%d %H%M%S")
        out = os.path.join(self.cfg.out_dir, name + ".mp4")
        n = 2
        while os.path.exists(out):
            out = os.path.join(self.cfg.out_dir, f"{name} ({n}).mp4")
            n += 1

        # concat list (also for one segment) trims each piece: `inpoint` on the forced IDR where the
        # warm-up ends, `outpoint` half a frame before the first frame after the click, `duration` a
        # whole number of frames so the next piece stays on the frame grid
        lst = os.path.join(self.tmp, "segments.txt")
        half = 0.5 / self.cfg.fps
        with open(lst, "w", encoding="utf-8") as f:
            for s in segs:
                head = s.start_time + s.head_s
                f.write("file '" + s.path.replace("\\", "/").replace("'", "'\\''") + "'\n")
                f.write(f"inpoint {head:.9f}\n")
                f.write(f"outpoint {head + s.duration - half:.9f}\n")
                f.write(f"duration {s.duration:.9f}\n")
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst]

        tracks = []
        for a in self.audio:
            if a.rate and a.wall0_us:
                cut = self._assemble_audio(a, segs)
                if cut:
                    cmd += ["-f", a.sample_fmt, "-ar", str(a.rate), "-ac", str(a.channels), "-i", cut]
                    tracks.append(a)
        if tracks:
            chains = [f"[{i + 1}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]"
                      for i in range(len(tracks))]
            names = {"system": "System audio", "mic": "Microphone"}
            maps, titles = ["[aout]"], ["Mix" if len(tracks) > 1 else names.get(tracks[0].label, "Audio")]
            if len(tracks) == 1:
                graph = chains[0].replace("[a0]", "[aout]")
            elif self.cfg.separate_tracks:  # track 1 = mix (what players play), then one per source
                splits = [f"[a{i}]asplit=2[m{i}][s{i}]" for i in range(len(tracks))]
                graph = ";".join(chains + splits) + ";" + "".join(f"[m{i}]" for i in range(len(tracks))) + \
                    f"amix=inputs={len(tracks)}:duration=longest:normalize=0[aout]"
                maps += [f"[s{i}]" for i in range(len(tracks))]
                titles += [names.get(a.label, a.label) for a in tracks]
            else:
                graph = ";".join(chains) + ";" + "".join(f"[a{i}]" for i in range(len(tracks))) + \
                        f"amix=inputs={len(tracks)}:duration=longest:normalize=0[aout]"
            cmd += ["-filter_complex", graph, "-map", "0:v"]
            for i, (m, t) in enumerate(zip(maps, titles)):
                cmd += ["-map", m, f"-metadata:s:a:{i}", f"title={t}", f"-metadata:s:a:{i}", f"handler_name={t}",
                        f"-disposition:a:{i}", "default" if i == 0 else "0"]
            cmd += ["-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-map", "0:v"]
        cmd += ["-c:v", "copy", "-movflags", "+faststart", "-metadata", "comment=Recorded with SnipRec", out]
        log("mux: " + subprocess.list2cmdline(cmd))
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0 or not os.path.exists(out):
            log("mux failed: " + r.stderr[-2000:])
            raise RuntimeError(f"Saving failed (temp files kept in {self.tmp}).\n\n{r.stderr[-600:]}")

        meta = ffprobe_json(self.ffprobe, out)
        v = next((st for st in meta.get("streams", []) if st.get("codec_type") == "video"), {})
        info = {
            "path": out,
            "duration": float(meta.get("format", {}).get("duration", 0) or 0),
            "width": v.get("width"), "height": v.get("height"),
            "fps": self.cfg.fps, "size_bytes": os.path.getsize(out),
            "segments": len(segs), "audio": [a.label for a in tracks],
            "audio_streams": sum(1 for st in meta.get("streams", []) if st.get("codec_type") == "audio"),
        }
        if self.cursor is not None:
            info["cursor_file"] = self._save_cursor(out, segs)
        log(f"saved {out} {info}")
        if not os.environ.get("SNIPREC_KEEP_TMP"):
            shutil.rmtree(self.tmp, ignore_errors=True)
        return info
