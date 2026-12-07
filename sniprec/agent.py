"""Background recording for scripts and AI agents such as Claude: start a recording, do things, stop.

    sniprec-cli targets                          displays and windows that can be recorded
    sniprec-cli preview --window "Chrome"        PNG of exactly what would be recorded, with a pixel grid
    sniprec-cli start --window "Chrome" --front --name "Signup demo"
    sniprec-cli pause | resume | status | discard
    sniprec-cli stop --tighten                   save; --tighten also saves a copy without the still moments
    sniprec-cli start --auto-zoom ...            stop then also saves a copy that zooms in where you click

`start` launches a small background recorder process and returns once the recording is live (the
warm-up is over). That process has no window: only a thin frame around the recorded area (red while
recording, amber otherwise), hidden from capture so it is never in the video or in screenshots. The
other commands reach it over a named pipe. It also stops by itself after --max-seconds, so a
forgotten recording can't run forever. Every command prints one JSON object.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass

from . import engine, settings, winapi

MUTEX = "Local\\SnipRec.Agent.v1"  # held by the background recorder while it runs
REC_RGB, WAIT_RGB = 0xEF4444, 0xF5A524
PAUSE_LIMIT_S = 600  # a recording left paused this long is saved and ended
START_TIMEOUT_S = 45


# ------------------------------------------------------------------ small helpers
def agent_dir() -> str:
    d = os.path.join(engine.log_dir(), "agent")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path() -> str:
    return os.path.join(agent_dir(), "agent.json")


def _last_path() -> str:
    return os.path.join(agent_dir(), "last.json")


def _write_json(path: str, data: dict):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    for _ in range(40):  # a reader may have the file open for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.025)
    os.replace(tmp, path)


def _read_json(path: str) -> dict | None:
    for _ in range(8):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (PermissionError, ValueError):  # being replaced right now
            time.sleep(0.025)
    return None


def _remove(path: str):
    try:
        os.remove(path)
    except OSError:
        pass


def emit(obj: dict, code: int | None = None) -> int:
    """Print one JSON object (ASCII only, so every console and pipe shows it unharmed), with lists
    of numbers such as rectangles kept on one line."""
    text = json.dumps(obj, indent=2, ensure_ascii=True)
    text = re.sub(r"\[[\s\d.,\-]*\]", lambda m: "[" + ", ".join(
        v.strip() for v in m.group(0)[1:-1].split(",") if v.strip()) + "]", text)
    print(text, flush=True)
    return (0 if obj.get("ok", True) else 1) if code is None else code


def _plain(text: str | None) -> str | None:
    return text.replace("×", "x") if text else text


# ------------------------------------------------------------------ choosing what to record
class TargetError(Exception):
    pass


@dataclass
class Target:
    kind: str           # "window" | "display" | "area"
    rect: tuple         # what is recorded: x, y, w, h in physical screen pixels
    mon: winapi.Monitor
    origin: tuple       # top-left of the window/display/area before --crop (the 0,0 of --crop)
    label: str
    hwnd: int = 0
    program: str = ""
    front: bool | None = None  # brought to the front? (None: not asked)

    def describe(self) -> dict:
        d = {"kind": self.kind, "name": self.label, "rect": list(self.rect), "display": self.mon.index + 1}
        if self.hwnd:
            d.update(hwnd=self.hwnd, program=self.program)
        if self.rect[:2] != self.origin:
            d["crop_origin"] = list(self.origin)
        return d


def add_target_args(p):
    g = p.add_argument_group("what to record (default: the main display)")
    g.add_argument("--window", metavar="TEXT",
                   help="the window whose title contains TEXT (or whose program is TEXT, e.g. chrome); topmost first")
    g.add_argument("--hwnd", type=int, metavar="N", help="the window with this handle (see `targets`)")
    g.add_argument("--monitor", type=int, metavar="N", help="a whole display: 1 = main (see `targets`)")
    g.add_argument("--rect", metavar="X,Y,W,H", help="a screen area, in physical screen pixels")
    g.add_argument("--crop", metavar="X,Y,W,H",
                   help="only this part of the window/display/area, from its top-left corner (pixels)")
    g.add_argument("--aspect", metavar="W:H", help="the largest centered area with this shape, e.g. 9:16")
    g.add_argument("--front", action="store_true",
                   help="bring the window to the front first (restores it if minimized)")


def _box(text: str, flag: str) -> tuple:
    try:
        vals = [int(round(float(v))) for v in text.replace(" ", "").split(",")]
    except ValueError:
        vals = []
    if len(vals) != 4 or vals[2] <= 0 or vals[3] <= 0:
        raise TargetError(f"{flag} takes X,Y,W,H in pixels, for example {flag} 0,0,1280,720")
    return tuple(vals)


def _aspect(text: str) -> float:
    try:
        for sep in (":", "x", "/"):
            if sep in text:
                a, b = (float(v) for v in text.split(sep))
                return a / b
        return float(text)
    except (ValueError, ZeroDivisionError):
        raise TargetError("--aspect takes a shape like 9:16, 16:9, 1:1 or 4:5") from None


def find_window(text: str, wins: list) -> winapi.WinInfo | None:
    """Exact title, else title containing the text, else program name ("chrome" -> chrome.exe)."""
    t = text.strip().lower()
    if not t:
        return None
    for match in (lambda w: w.title.lower() == t, lambda w: t in w.title.lower()):
        hit = next((w for w in wins if match(w)), None)
        if hit:
            return hit
    exe = t if t.endswith(".exe") else t + ".exe"
    return next((w for w in wins if winapi.process_name(winapi.window_pid(w.hwnd)).lower() == exe), None)


def resolve_target(args, mons: list | None = None) -> Target:
    mons = mons or winapi.enum_monitors()
    hwnd, program, front = 0, "", None
    if getattr(args, "hwnd", None) or getattr(args, "window", None):
        if args.hwnd:
            hwnd = int(args.hwnd)
            if not winapi.is_window(hwnd):
                raise TargetError(f"There is no window with handle {hwnd}. Run `targets` for the current list.")
        else:
            wins = sorted(winapi.list_windows(include_minimized=True), key=lambda w: w.minimized)
            w = find_window(args.window, wins)
            if not w:
                raise TargetError(f'No open window matches "{args.window}". Run `targets` to see the open windows.')
            hwnd = w.hwnd
        program = winapi.process_name(winapi.window_pid(hwnd))
        if getattr(args, "front", False):
            was_min = winapi.is_minimized(hwnd)
            front = winapi.bring_to_front(hwnd)
            time.sleep(0.6 if was_min else 0.25)  # let it restore and repaint
        if winapi.is_minimized(hwnd):
            raise TargetError("That window is minimized. Add --front to restore it first.")
        base = winapi.window_rect(hwnd)
        if not base:
            raise TargetError("Couldn't read where that window is.")
        kind, label = "window", winapi.window_title(hwnd) or program or f"window {hwnd}"
    elif getattr(args, "rect", None):
        base = _box(args.rect, "--rect")
        kind, label = "area", "screen area"
    else:
        n = args.monitor or 1
        if not 1 <= n <= len(mons):
            raise TargetError(f"There is no display {n}; this PC has {len(mons)} (1 = main). See `targets`.")
        m = mons[n - 1]
        base, kind, label = m.rect, "display", _plain(m.label())
    x, y, w, h = base
    if getattr(args, "crop", None):
        cx, cy, cw, ch = _box(args.crop, "--crop")
        x0, y0 = max(x, x + cx), max(y, y + cy)
        x1, y1 = min(x + w, x + cx + cw), min(y + h, y + cy + ch)
        if x1 - x0 < 16 or y1 - y0 < 16:
            raise TargetError(f"--crop {args.crop} is outside the {kind}, which is {w}x{h} pixels.")
        x, y, w, h = x0, y0, x1 - x0, y1 - y0
    if getattr(args, "aspect", None):
        ar = _aspect(args.aspect)
        if w / h > ar:
            nw = max(16, round(h * ar))
            x, w = x + (w - nw) // 2, nw
        else:
            nh = max(16, round(w / ar))
            y, h = y + (h - nh) // 2, nh
    mon = winapi.monitor_at(mons, x + w // 2, y + h // 2)
    rect = engine.clamp_region((x, y, w, h), mon)
    return Target(kind, rect, mon, (base[0], base[1]), label, hwnd, program, front)


def add_video_args(p, fps_default: int = 60):
    g = p.add_argument_group("video and sound")
    g.add_argument("--fps", type=int, default=fps_default, help=f"frames per second (default {fps_default})")
    g.add_argument("--size", default="Native", choices=["Native", "1440p", "1080p", "720p"],
                   help="scale down to at most this size (default: pixel for pixel)")
    g.add_argument("--quality", default="High", choices=["High", "Balanced", "Small"])
    g.add_argument("--encoder", default=None, help="h264_nvenc, h264_amf, h264_qsv or libx264 (default: best)")
    g.add_argument("--system", action="store_true", help="record system audio")
    g.add_argument("--mic", action="store_true", help="record the microphone chosen in SnipRec's settings")
    g.add_argument("--separate-tracks", action="store_true",
                   help="with --system and --mic: also keep each as its own audio track")
    g.add_argument("--no-cursor", action="store_true", help="hide the mouse pointer")


def add_zoom_args(p, flag: bool = True):
    g = p.add_argument_group("auto zoom")
    if flag:
        g.add_argument("--auto-zoom", action="store_true",
                       help="also save a copy that zooms in where you click and follows the pointer")
    g.add_argument("--zoom", type=float, default=None, metavar="X",
                   help="how far that copy zooms in, 1.25 to 4 (default: SnipRec's setting, 2)")
    g.add_argument("--no-follow", action="store_true", help="hold still while zoomed in instead of following the pointer")


def zoom_options(args, st: dict) -> tuple[float, bool]:
    amount = args.zoom if getattr(args, "zoom", None) else float(st.get("zoom_amount") or 2.0)
    follow = not getattr(args, "no_follow", False) and bool(st.get("zoom_follow", True))
    return min(4.0, max(1.25, amount)), follow


def run_autozoom(path: str, cursor_file: str | None, amount: float, follow: bool, out: str | None = None) -> dict:
    """Save the auto zoom copy of a recording (needs the pointer data saved with it)."""
    from . import autozoom
    st = settings.load()
    ffmpeg, ffprobe = engine.find_ffmpeg(st.get("ffmpeg_path") or None)
    if not ffmpeg:
        return {"ok": False, "error": "FFmpeg was not found."}
    cursor_file = cursor_file or autozoom.cursor_file_for(path)
    if not cursor_file:
        return {"ok": False, "error": "No pointer data for this recording: auto zoom needs a recording made "
                                      "with --auto-zoom (or with Auto zoom on in the app)."}
    try:
        return autozoom.render(path, cursor_file, ffmpeg, ffprobe, amount=amount, follow=follow,
                               quality=st.get("quality") or "High", out=out, store=st)
    except Exception as e:
        engine.log("auto zoom failed:\n" + traceback.format_exc())
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ the background recorder
class _Recorder:
    """Runs in the background process: one recording, controlled over a named pipe."""

    def __init__(self, spec: dict):
        self.spec = spec
        self.run_id = spec["run_id"]
        self.key = os.urandom(24)
        self.pipe = rf"\\.\pipe\sniprec-agent-{os.getpid()}-{self.run_id}"
        self.cv = threading.Condition()
        self.state = "starting"  # starting -> recording <-> paused (resuming) -> saving -> done
        self.final: dict | None = None
        self.warnings: list = list(spec.get("warnings") or [])
        self.auto_stop: str | None = None
        self.paused_since: float | None = None
        self.handlers = 0
        self.rec: engine.Recorder | None = None
        self.frame: winapi.RecordingFrame | None = None
        self.out_dir = spec.get("out_dir") or ""
        self.max_seconds = float(spec.get("max_seconds") or 600)
        self.covered: list = []  # [from_s, to_s, by]: another program's window was over the recorded window
        self.cover_open: tuple | None = None

    # -------------------------------------------------- state
    def info(self) -> dict:
        s = self.spec
        audio = [n for n, on in (("system", s.get("system_audio")), ("mic", s.get("mic"))) if on]
        d = {"ok": True, "state": self.state, "recorded_seconds": round(self.rec.elapsed(), 2) if self.rec else 0.0,
             "target": s.get("target"), "fps": s["fps"], "size": s["size"], "audio": audio,
             "folder": self.out_dir, "name": s.get("name") or None, "max_seconds": self.max_seconds,
             "pid": os.getpid(), "run_id": self.run_id}
        if s.get("auto_zoom"):
            d["auto_zoom"] = {"zoom": s.get("zoom"), "follow": s.get("follow")}
        if s.get("note"):
            d["note"] = s["note"]
        covered = self._covered_list()
        if covered:
            d["covered"] = covered
        if self.warnings:
            d["warnings"] = list(self.warnings)
        return d

    def _covered_list(self, end: float | None = None) -> list:
        with self.cv:
            out = [{"from_s": a, "to_s": b, "by": by} for a, b, by in self.covered]
            if self.cover_open:
                out.append({"from_s": self.cover_open[0], "to_s": end, "by": self.cover_open[1]})
        return out

    def publish(self):
        d = self.info()
        d.update(pipe=self.pipe, key=self.key.hex(), updated=time.time())
        _write_json(_state_path(), d)

    def _set(self, state: str, color: int | None = None):
        with self.cv:
            self.state = state
            if state == "paused":
                self.paused_since = time.time()
            elif state == "recording":
                self.paused_since = None
        if color is not None and self.frame:
            self.frame.set_color(color)
        self.publish()  # before waking anyone: a client that hears "done" must not find "saving" on disk
        with self.cv:
            self.cv.notify_all()

    def _wait(self, states: set, timeout: float) -> str:
        end = time.time() + timeout
        with self.cv:
            while self.state not in states and time.time() < end:
                self.cv.wait(min(0.5, max(0.01, end - time.time())))
            return self.state

    # -------------------------------------------------- main
    def run(self) -> int:
        s = self.spec
        try:
            st = settings.load()
            self.out_dir = self.out_dir or st["folder"]
            ffmpeg, ffprobe = engine.find_ffmpeg(st.get("ffmpeg_path") or None)
            if not ffmpeg:
                raise RuntimeError("No FFmpeg with the gfxcapture filter (FFmpeg 8 or newer) was found. "
                                   "Install it with: winget install Gyan.FFmpeg")
            mons = winapi.enum_monitors()
            rect = tuple(int(v) for v in s["rect"])
            mon = winapi.monitor_at(mons, rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
            encoder = s.get("encoder") or engine.encoders_for(ffmpeg, st)[0]
            cfg = engine.RecordingConfig(
                monitor=mon, rect=rect, fps=int(s["fps"]), size=s["size"], quality=s["quality"], encoder=encoder,
                cursor=bool(s["cursor"]), system_audio=bool(s["system_audio"]), mic=bool(s["mic"]),
                mic_device=st.get("mic_device") or None, out_dir=self.out_dir,
                separate_tracks=bool(s.get("separate_tracks")),
                audio_offset_ms=int(st.get("audio_offset_ms", 0) or 0),
                name=s.get("name") or "", name_prefix="Claude Recording",
                track_cursor=bool(s.get("auto_zoom")))
            from multiprocessing.connection import Listener
            self.listener = Listener(self.pipe, family="AF_PIPE", authkey=self.key)
        except Exception as e:
            return self._fail(str(e))
        threading.Thread(target=self._serve, daemon=True, name="agent-pipe").start()
        if s.get("frame", True):
            self.frame = winapi.RecordingFrame(rect, mon, WAIT_RGB)
            self.frame.start()
            self.frame.ready.wait(2)
        winapi.high_res_timer(True)
        self.rec = engine.Recorder(cfg, ffmpeg, ffprobe)
        self.publish()
        threading.Thread(target=self._pump, daemon=True, name="agent-events").start()
        threading.Thread(target=self._watchdog, daemon=True, name="agent-watchdog").start()
        hwnd = (s.get("target") or {}).get("hwnd")
        if hwnd:
            threading.Thread(target=self._coverage, args=(int(hwnd),), daemon=True, name="agent-coverage").start()
        engine.log(f"agent {self.run_id}: {s.get('target')} at {cfg.fps} fps, {cfg.size}, {encoder}")
        self.rec.start()
        self._wait({"done"}, float("inf"))
        self._finish()
        return 0 if self.final.get("ok") else 1

    def _fail(self, msg: str) -> int:
        engine.log(f"agent {self.run_id}: {msg}")
        self.final = {"ok": False, "error": msg}
        self.state = "done"
        self._finish()
        return 1

    def _finish(self):
        if self.frame:
            self.frame.stop()
        res = dict(self.final or {"ok": False, "error": "unknown"})
        res["run_id"] = self.run_id
        res["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _write_json(_last_path(), res)
        cur = _read_json(_state_path())
        if cur and cur.get("run_id") == self.run_id:
            _remove(_state_path())
        deadline = time.time() + 5  # let clients still connected get their answer
        with self.cv:
            while self.handlers and time.time() < deadline:
                self.cv.wait(0.1)
        winapi.high_res_timer(False)
        engine.log(f"agent {self.run_id}: finished {res}")

    # -------------------------------------------------- recorder events
    def _pump(self):
        while True:
            ev = self.rec.events.get()
            kind = ev[0]
            if kind == "live":
                wait = (ev[1] - winapi.wall_us()) / 1e6  # the kept recording starts after the warm-up
                if wait > 0:
                    time.sleep(wait)
                self._set("recording", REC_RGB)
            elif kind == "paused":
                self._set("paused", WAIT_RGB)
            elif kind == "saving":
                self._set("saving", WAIT_RGB)
            elif kind == "warning":
                self.warnings.append(ev[1])
            elif kind == "crashed":
                self.warnings.append("The capture stopped unexpectedly; what was recorded until then is saved.")
                engine.log(f"agent {self.run_id}: capture crashed:\n{ev[1]}")
                self.rec.stop()
            elif kind in ("saved", "discarded", "error"):
                if kind == "saved":
                    res = {"ok": True, **ev[1]}
                    if self.spec.get("auto_zoom"):
                        res["auto_zoom"] = {"zoom": self.spec.get("zoom"), "follow": self.spec.get("follow")}
                    if self.spec.get("note"):
                        res["note"] = self.spec["note"]
                    covered = self._covered_list(end=round(float(ev[1].get("duration") or 0), 1))
                    if covered:
                        res["covered"] = covered
                        for c in covered:
                            self.warnings.append(
                                f"From {c['from_s']:g} s to {c['to_s']:g} s of the video another window "
                                f"({c['by']}) was over the recorded window, so the video shows that window there.")
                elif kind == "discarded":
                    res = {"ok": True, "discarded": True}
                else:
                    res = {"ok": False, "error": ev[1]}
                if self.auto_stop:
                    res["auto_stopped"] = self.auto_stop
                if self.warnings:
                    res["warnings"] = list(self.warnings)
                self.final = res
                self._set("done")
                return

    def _coverage(self, hwnd: int):
        """Notice when another program's window covers the recorded window (or it gets minimized):
        an area recording shows whatever is in front. Menus, tooltips and dialogs of the recorded
        program itself are part of the demo and don't count."""
        pid = winapi.window_pid(hwnd)
        x, y, w, h = (int(v) for v in self.spec["rect"])
        pts = [(x + w * i // 8, y + h * j // 8) for i in (1, 3, 5, 7) for j in (1, 3, 5, 7)]
        me = os.getpid()
        while True:
            time.sleep(0.2)
            with self.cv:
                st = self.state
            if st == "done":
                return
            hits: dict = {}
            if st == "recording":
                for px, py in pts:
                    top = winapi.top_window_at(px, py)
                    if top and winapi.window_pid(top) not in (pid, me) and \
                            winapi.window_class(top) not in ("tooltips_class32", "#32768"):
                        hits[top] = hits.get(top, 0) + 1
            t = round(self.rec.elapsed(), 1)
            if sum(hits.values()) >= len(pts) // 4:  # a quarter of the area or more
                if not self.cover_open:
                    top = max(hits, key=hits.get)
                    by = winapi.window_title(top) or winapi.process_name(winapi.window_pid(top)) or "another window"
                    with self.cv:
                        self.cover_open = (t, by)
            elif self.cover_open:
                with self.cv:
                    since, by = self.cover_open
                    if t - since >= 0.4:
                        self.covered.append([since, t, by])
                    self.cover_open = None

    def _watchdog(self):
        while True:
            time.sleep(0.25)
            with self.cv:
                st, since = self.state, self.paused_since
            if st == "done":
                return
            if st == "recording" and self.rec.elapsed() >= self.max_seconds:
                self.auto_stop = f"reached the {self.max_seconds:g} s limit (--max-seconds)"
            elif st == "paused" and since and time.time() - since >= PAUSE_LIMIT_S:
                self.auto_stop = f"was paused for {PAUSE_LIMIT_S // 60} minutes"
            else:
                continue
            engine.log(f"agent {self.run_id}: stopping by itself: {self.auto_stop}")
            self.rec.stop()
            return

    # -------------------------------------------------- commands over the pipe
    def _serve(self):
        while True:
            try:
                conn = self.listener.accept()
            except Exception:
                if self.state == "done":
                    return
                time.sleep(0.1)
                continue
            with self.cv:
                self.handlers += 1
            threading.Thread(target=self._handle, args=(conn,), daemon=True, name="agent-client").start()

    def _handle(self, conn):
        try:
            req = json.loads(conn.recv_bytes(65536).decode("utf-8"))
            cmd = req.get("cmd")
            fn = {"status": self.info, "pause": self._pause, "resume": self._resume,
                  "stop": self._stop, "discard": self._discard}.get(cmd)
            res = fn() if fn else {"ok": False, "error": f"unknown command {cmd!r}"}
            conn.send_bytes(json.dumps(res).encode("utf-8"))
        except Exception as e:
            engine.log(f"agent {self.run_id}: pipe client: {e!r}")
        finally:
            try:
                conn.close()
            except OSError:
                pass
            with self.cv:
                self.handlers -= 1
                self.cv.notify_all()

    def _result_or_info(self) -> dict:
        return self.final if self.state == "done" and self.final else self.info()

    def _pause(self) -> dict:
        st = self.state
        if st == "paused":
            return self.info()
        if st != "recording":
            return {"ok": False, "state": st, "error": f"Can't pause while {st}."}
        self.rec.pause()
        self._wait({"paused", "done"}, 30)
        return self._result_or_info()

    def _resume(self) -> dict:
        st = self.state
        if st == "recording":
            return self.info()
        if st != "paused":
            return {"ok": False, "state": st, "error": f"Can't resume while {st}."}
        self._set("resuming")
        self.rec.resume()
        self._wait({"recording", "done"}, 40)  # returns once the warm-up is over: act right away
        return self._result_or_info()

    def _stop(self) -> dict:
        if self.state in ("starting", "resuming"):  # nothing kept yet: let the warm-up finish first
            self._wait({"recording", "done"}, 40)
        if self.state not in ("saving", "done"):
            self.rec.stop()
        self._wait({"done"}, 1800)
        return self.final or {"ok": False, "state": self.state, "error": "Still saving. Run `status` in a moment."}

    def _discard(self) -> dict:
        if self.state not in ("saving", "done"):
            self.rec.discard()
        self._wait({"done"}, 60)
        return self.final or {"ok": False, "state": self.state, "error": "Still busy. Run `status` in a moment."}


def daemon_main(argv: list) -> int:
    """Entry point of the background process: `sniprec _agent --spec FILE` (started by `start`)."""
    spec_path = argv[argv.index("--spec") + 1] if "--spec" in argv else ""
    try:
        with open(spec_path, encoding="utf-8") as f:
            spec = json.load(f)
    except (OSError, ValueError) as e:
        engine.log(f"agent: unreadable spec {spec_path!r}: {e!r}")
        return 2
    finally:
        _remove(spec_path)
    code = 1
    try:
        if not winapi.take_mutex(MUTEX):
            _write_json(_last_path(), {"ok": False, "run_id": spec.get("run_id"),
                                       "error": "Another recording is already running. Stop or discard it first."})
        else:
            code = _Recorder(spec).run()
    except Exception:
        engine.log("agent crashed:\n" + traceback.format_exc())
        _write_json(_last_path(), {"ok": False, "run_id": spec.get("run_id"),
                                   "error": "The background recorder crashed. Details are in "
                                            + os.path.join(engine.log_dir(), "sniprec.log")})
        cur = _read_json(_state_path())
        if cur and cur.get("run_id") == spec.get("run_id"):
            _remove(_state_path())
    finally:
        os._exit(code)  # don't wait for helper threads
    return code


# ------------------------------------------------------------------ client side (the CLI commands)
def _call(req: dict, timeout: float) -> dict | None:
    """Send one command to the background recorder. None when no recording is running."""
    info = _read_json(_state_path())
    if not info or not winapi.mutex_exists(MUTEX):
        return None
    from multiprocessing.connection import Client
    try:
        conn = Client(info["pipe"], family="AF_PIPE", authkey=bytes.fromhex(info["key"]))
    except FileNotFoundError:
        return None  # finished a moment ago
    except Exception as e:
        return {"ok": False, "error": f"Couldn't reach the background recorder: {e!r}"}
    try:
        conn.send_bytes(json.dumps(req).encode("utf-8"))
        if not conn.poll(timeout):
            return {"ok": False, "error": f"No answer from the background recorder within {timeout:g} s. "
                                          "Run `status` to check on it."}
        return json.loads(conn.recv_bytes().decode("utf-8"))
    except (EOFError, OSError) as e:
        return {"ok": False, "error": f"The background recorder hung up: {e!r}"}
    finally:
        conn.close()


def _busy() -> bool:
    """Is a recording running? Waits a few seconds for one that is just finishing."""
    end = time.time() + 6
    while time.time() < end:
        if not winapi.mutex_exists(MUTEX):
            if os.path.exists(_state_path()):
                _remove(_state_path())  # left behind by a recorder that was killed
            return False
        info = _read_json(_state_path())
        if info and info.get("state") in ("starting", "recording", "paused", "resuming"):
            return True
        time.sleep(0.1)
    return True


def _spawn(spec_path: str) -> subprocess.Popen:
    """Start the background recorder as a detached process that outlives this command."""
    if getattr(sys, "frozen", False):
        here = os.path.dirname(sys.executable)
        gui = os.path.join(here, "SnipRec.exe")  # the windowed exe: no console at all
        cmd = [gui if os.path.isfile(gui) else sys.executable, "_agent", "--spec", spec_path]
        cwd, env = here, None
    else:
        py = sys.executable
        pyw = os.path.join(os.path.dirname(py), "pythonw.exe")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cmd = [pyw if os.path.isfile(pyw) else py, "-m", "sniprec", "_agent", "--spec", spec_path]
        env = dict(os.environ)
        env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        cwd = root
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    for extra in (0x01000000, 0):  # CREATE_BREAKAWAY_FROM_JOB, if the job allows it
        try:
            return subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags | extra)
        except OSError:
            if not extra:
                raise
    raise OSError("unreachable")


def cmd_start(args) -> int:
    if _busy():
        return emit({"ok": False, "error": "A recording is already running. "
                                           "Run `status` to see it, then `stop` or `discard` it."})
    try:
        tgt = resolve_target(args)
    except TargetError as e:
        return emit({"ok": False, "error": str(e)}, 2)
    st = settings.load()
    w, h = tgt.rect[2], tgt.rect[3]
    size, note = engine.fit_size(w, h, args.fps, args.size,
                                 float(st.get("max_pixel_rate_mpx") or engine.MAX_PIXEL_RATE_MPX))
    warnings = []
    if args.fps > tgt.mon.hz:
        warnings.append(f"Display {tgt.mon.index + 1} refreshes at {tgt.mon.hz} Hz, so the video can't have "
                        f"more than {tgt.mon.hz} different frames per second.")
    if tgt.front is False:
        warnings.append("Windows didn't let SnipRec bring the window to the front; check that nothing covers it.")
    run_id = uuid.uuid4().hex[:10]
    spec = {"run_id": run_id, "rect": list(tgt.rect), "target": tgt.describe(), "fps": args.fps, "size": size,
            "quality": args.quality, "encoder": args.encoder, "cursor": not args.no_cursor,
            "system_audio": args.system, "mic": args.mic, "separate_tracks": args.separate_tracks,
            "name": engine.safe_filename(args.name or ""), "out_dir": os.path.abspath(args.out_dir) if args.out_dir else "",
            "max_seconds": args.max_seconds, "frame": not args.no_frame, "note": _plain(note), "warnings": warnings}
    if args.auto_zoom:
        spec["auto_zoom"] = True
        spec["zoom"], spec["follow"] = zoom_options(args, st)
    spec_path = os.path.join(agent_dir(), f"spec-{run_id}.json")
    _write_json(spec_path, spec)
    try:
        proc = _spawn(spec_path)
    except OSError as e:
        _remove(spec_path)
        return emit({"ok": False, "error": f"Couldn't start the background recorder: {e}"})
    end = time.time() + START_TIMEOUT_S
    while time.time() < end:
        info = _read_json(_state_path())
        if info and info.get("run_id") == run_id and info.get("state") == "recording":
            for k in ("pipe", "key", "updated"):
                info.pop(k, None)
            if tgt.front is not None:
                info["front"] = tgt.front
            return emit(info)
        last = _read_json(_last_path())
        if last and last.get("run_id") == run_id:
            return emit(last)
        if proc.poll() is not None:
            time.sleep(0.3)
            last = _read_json(_last_path())
            if last and last.get("run_id") == run_id:
                return emit(last)
            return emit({"ok": False, "error": f"The background recorder quit (exit code {proc.returncode}). "
                                               f"Details: {os.path.join(engine.log_dir(), 'sniprec.log')}"})
        time.sleep(0.1)
    _call({"cmd": "discard"}, 30)
    return emit({"ok": False, "error": f"The recording didn't start within {START_TIMEOUT_S} s and was discarded."})


def cmd_simple(cmd: str, timeout: float) -> int:
    res = _call({"cmd": cmd}, timeout)
    if res is None:
        return emit({"ok": False, "state": "idle", "error": "No recording is running."})
    return emit(res)


def cmd_status() -> int:
    res = _call({"cmd": "status"}, 10)
    if res is None:
        if os.path.exists(_state_path()) and not winapi.mutex_exists(MUTEX):
            _remove(_state_path())
        return emit({"ok": True, "state": "idle", "last": _read_json(_last_path())})
    return emit(res)


def cmd_stop(args) -> int:
    res = _call({"cmd": "stop"}, 1800)
    if res is None:
        last = _read_json(_last_path())
        if not last:
            return emit({"ok": False, "state": "idle", "error": "No recording is running."})
        res = dict(last)
        res["already_stopped"] = True  # e.g. it stopped by itself at --max-seconds
    if res.get("ok") and res.get("path") and args.tighten:
        res["tight"] = run_tighten(res["path"], args)
    az = res.get("auto_zoom")
    if res.get("ok") and res.get("path") and isinstance(az, dict) and "zoomed" not in res:
        res["zoomed"] = run_autozoom(res["path"], res.get("cursor_file"), az.get("zoom") or 2.0, az.get("follow", True))
        for _ in range(30):  # remember it, so another `stop` reports this copy instead of making one more
            last = _read_json(_last_path())
            if last and last.get("path") == res["path"]:
                last["zoomed"] = res["zoomed"]
                _write_json(_last_path(), last)
                break
            time.sleep(0.1)
    return emit(res)


def run_tighten(path: str, args) -> dict:
    from . import tighten
    st = settings.load()
    ffmpeg, ffprobe = engine.find_ffmpeg(st.get("ffmpeg_path") or None)
    if not ffmpeg:
        return {"ok": False, "error": "FFmpeg was not found."}
    try:
        return tighten.tighten(path, ffmpeg, ffprobe, hold=args.hold, lead=args.lead, tail=args.tail,
                               out=getattr(args, "out", None), store=st)
    except Exception as e:
        engine.log("tighten failed:\n" + traceback.format_exc())
        return {"ok": False, "error": str(e)}


def add_tighten_args(p):
    g = p.add_argument_group("tighten (cut still moments)")
    g.add_argument("--hold", type=float, default=0.8, help="seconds kept after each change (default 0.8)")
    g.add_argument("--lead", type=float, default=0.3, help="seconds kept before each change (default 0.3)")
    g.add_argument("--tail", type=float, default=1.5, help="seconds kept after the last change (default 1.5)")


# ------------------------------------------------------------------ targets and preview
def cmd_targets() -> int:
    mons = winapi.enum_monitors()
    fg = winapi.foreground_window()
    wins = []
    for w in winapi.list_windows():
        if not w.title:
            continue
        m = winapi.monitor_at(mons, (w.left + w.right) // 2, (w.top + w.bottom) // 2)
        wins.append({"hwnd": w.hwnd, "title": w.title, "program": winapi.process_name(winapi.window_pid(w.hwnd)),
                     "rect": [w.left, w.top, w.right - w.left, w.bottom - w.top], "display": m.index + 1,
                     "focused": w.hwnd == fg})
    return emit({
        "ok": True,
        "displays": [{"display": m.index + 1, "rect": list(m.rect), "hz": m.hz, "scale": round(m.dpi / 96, 2),
                      "main": m.primary} for m in mons],
        "windows": wins,
        "units": "physical screen pixels; windows are listed front to back",
    })


def _nice_step(span: int) -> int:
    for step in (10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000):
        if step >= span / 9:
            return step
    return 5000


def _font(size: int):
    from PIL import ImageFont
    for name in ("segoeuib.ttf", "segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_grid(img, tgt: Target, scale: float):
    """Lines every `step` px with labels in target pixels (the numbers --crop takes)."""
    from PIL import Image, ImageDraw
    x, y, w, h = tgt.rect
    rx, ry = x - tgt.origin[0], y - tgt.origin[1]  # the area's offset inside its window/display
    step = _nice_step(max(w, h))
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    font = _font(13)
    line = (0, 200, 255, 150)

    def label(px, py, text):
        l, t, r, b = d.textbbox((px, py), text, font=font)
        dx = min(0, img.width - 4 - r)   # keep labels at the right and bottom edges inside the image
        dy = min(0, img.height - 3 - b)
        if dx:
            dx -= 6  # ... and on the left of their line
        d.rectangle((l + dx - 3, t + dy - 2, r + dx + 3, b + dy + 2), fill=(0, 0, 0, 190))
        d.text((px + dx, py + dy), text, font=font, fill=(255, 255, 255, 255))

    for v in range(-(-rx // step) * step, rx + w + 1, step):
        p = round((v - rx) * scale)
        d.line([(p, 0), (p, img.height)], fill=line, width=1)
    for v in range(-(-ry // step) * step, ry + h + 1, step):
        p = round((v - ry) * scale)
        d.line([(0, p), (img.width, p)], fill=line, width=1)
    for v in range(-(-rx // step) * step, rx + w + 1, step):
        label(round((v - rx) * scale) + 3, 3, str(v))
    for v in range(-(-ry // step) * step, ry + h + 1, step):
        if v != ry or rx % step:  # don't print over the top-left x label
            label(3, round((v - ry) * scale) + 3, str(v))
    img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"))


def cmd_preview(args) -> int:
    try:
        tgt = resolve_target(args)
    except TargetError as e:
        return emit({"ok": False, "error": str(e)}, 2)
    import tempfile
    import mss
    from PIL import Image
    x, y, w, h = tgt.rect
    with mss.mss() as sct:
        shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    scale = min(1.0, args.max_size / max(w, h))
    if scale < 1:
        img = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
    if not args.no_grid:
        _draw_grid(img, tgt, scale)
    path = os.path.abspath(args.out) if args.out else \
        os.path.join(tempfile.gettempdir(), time.strftime("sniprec-preview-%Y%m%d-%H%M%S.png"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)
    res = {"ok": True, "image": path, "target": tgt.describe(), "image_scale": round(scale, 4)}
    if not args.no_grid:
        res["grid"] = (f"labels are pixels from the {tgt.kind}'s top-left corner: the numbers --crop takes")
    if tgt.front is not None:
        res["front"] = tgt.front
    return emit(res)
