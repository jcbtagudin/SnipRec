"""SnipRec's main window, laid out like the Windows 11 Snipping Tool (Tkinter + Pillow, nothing else).

A toolbar (New, what to record, countdown, video options, audio and pointer toggles, more), your
recent recordings below it and the start/stop shortcut in the status bar. Flow: New -> the window
hides -> choose an area, a window or a screen -> countdown -> the recording bar (pause, stop,
discard) -> the saved video appears at the top of the gallery. Everything SnipRec draws on screen
while recording is hidden from capture, so it never shows up in the video. With Auto zoom on, a
second copy that zooms in where you clicked is made in the background after saving.
"""
from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import time
import traceback
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox

from PIL import ImageTk

from . import APP_NAME, HOMEPAGE, __version__, autozoom, engine, settings, winapi
from . import uikit as kit
from .agent import MUTEX as AGENT_MUTEX
from .uikit import G, T, icon_image, px  # icon_image: build_exe.py makes the .exe icon from it
from .ui_gallery import Gallery, Library, fmt_size, fmt_time
from .ui_overlays import Countdown, Hud, RegionBorder, RegionPicker
from .ui_settings import SettingsPage

__all__ = ["App", "run_app", "icon_image"]

MODES = {"area": ("Area", G["area"], "Drag to select, or click a window"),
         "window": ("Window", G["window"], "Click the window to record"),
         "screen": ("Full screen", G["screen"], "Record a whole display")}
DELAYS = [(0, "No countdown"), (3, "3 seconds"), (5, "5 seconds"), (10, "10 seconds")]
QUALITY = [("High", "High", "Sharpest"), ("Balanced", "Balanced", ""), ("Small", "Small file", "Easy to share")]
SIZES = [("Native", "Native"), ("1440p", "1440p"), ("1080p", "1080p"), ("720p", "720p")]
TOGGLES = (("system_audio", G["volume"], G["mute"], "system audio"),
           ("mic", G["mic"], G["mic_off"], "microphone"),
           ("cursor", G["pointer"], G["pointer"], "mouse pointer"),
           ("auto_zoom", G["zoom"], G["zoom"], "auto zoom"))


# ------------------------------------------------------------------ one recording
class Session:
    """One recording: drives the Recorder and the on-screen overlays."""

    def __init__(self, app, cfg: engine.RecordingConfig, countdown_s: int):
        self.app, self.cfg = app, cfg
        self.rec = engine.Recorder(cfg, app.ffmpeg, app.ffprobe)
        self.warnings: list[str] = []
        self.finished = self.started = self.armed = False
        root = app.root
        self.border = RegionBorder(root, cfg.rect, cfg.monitor, color=kit.HUD["sub"])
        self.hud = Hud(self, cfg.rect, cfg.monitor)
        self.cd = None
        # FFmpeg needs ~0.5 s for its first frame plus the warm-up before the kept part starts: begin
        # that far ahead of the end of the countdown ("1" normally, "2" for heavy 4K / high-fps loads).
        head = engine.warmup_frames(cfg) / cfg.fps
        self.start_at = max(1, min(3, round(0.5 + head)))
        if countdown_s > 0:
            self.state = "countdown"
            self.cd = Countdown(root, cfg.rect, cfg.monitor, hint=f"{app.hotkey_text()} to cancel")
            self._count(max(int(countdown_s), self.start_at))
        else:
            self.state = "starting"
            self.hud.set_state("starting")
            self._start_rec()
        self._poll()

    def _start_rec(self):
        if not self.started:
            self.started = True
            self.rec.start()

    def _count(self, n):
        if self.state != "countdown" or self.finished:
            return
        self.cd.show(str(n))
        if n <= 3 and not self.armed:
            self.armed = True
            self.rec.arm_audio()  # audio devices open during the last seconds
        if n == self.start_at:
            self._start_rec()  # FFmpeg warms up during the last numbers; recording starts as they end
        if n > 1:
            self.app.root.after(1000, self._count, n - 1)

    # -- recording bar actions
    def toggle_pause(self):
        if self.state == "recording":
            self.rec.pause()
            self.state = "paused"
            self.hud.set_state("paused")
            self.border.set_color(kit.HUD["warn"])
        elif self.state == "paused":
            self.rec.resume()
            self.state = "resuming"
            self.hud.set_state("resuming")
            self.border.set_color(kit.HUD["sub"])

    def stop(self):
        if self.finished or self.state in ("saving", "discarding"):
            return
        if self.state == "countdown" or (self.state == "starting" and not self.rec.segments):
            return self.discard()
        self.rec.stop()
        self.state = "saving"
        self.hud.set_state("saving")
        self.border.close()
        self._close_countdown()

    def discard(self):
        if self.finished or self.state in ("saving", "discarding"):
            return
        self.state = "discarding"
        self.hud.set_state("discarding")
        self.border.close()
        self._close_countdown()
        self.rec.discard()

    def hotkey(self):
        if self.state == "countdown":
            self.discard()
        else:
            self.stop()

    def _close_countdown(self):
        if self.cd:
            self.cd.close()
            self.cd = None

    # -- recorder events
    def _poll(self):
        if self.finished:
            return
        try:
            while True:
                self._event(self.rec.events.get_nowait())
                if self.finished:
                    return
        except queue.Empty:
            pass
        if self.state in ("recording", "paused"):
            self.hud.set_text(fmt_time(self.rec.elapsed()))
        self.app.root.after(50, self._poll)

    def _event(self, ev):
        kind = ev[0]
        if kind == "live":
            delay = max(0, int((ev[1] - winapi.wall_us()) / 1000))
            self.app.root.after(delay, self._went_live)
        elif kind == "warning":
            self.warnings.append(ev[1])
        elif kind == "crashed":
            self.warnings.append("The capture stopped unexpectedly; the part recorded so far was saved.")
            if self.state not in ("saving", "discarding"):
                self.stop()
        elif kind == "saved":
            self._end()
            self.app.on_saved(ev[1], self.warnings)
        elif kind == "discarded":
            self._end()
            self.app.on_session_end("Recording discarded")
        elif kind == "error":
            self._end()
            msg = ev[1]
            if msg.startswith("Nothing was recorded"):
                self.app.on_session_end("Nothing was recorded", "It was stopped before it started.")
            else:
                self.app.on_error(msg)

    def _went_live(self):
        if self.finished:
            return
        self._close_countdown()
        if self.state in ("countdown", "starting", "resuming"):
            self.state = "recording"
            self.hud.set_state("recording")
            self.border.set_color(kit.HUD["accent"])

    def _end(self):
        self.finished = True
        self._close_countdown()
        self.border.close()
        self.hud.close()


# ------------------------------------------------------------------ auto zoom copies
class ZoomJob(threading.Thread):
    """Makes one auto zoom copy in the background (one at a time) and reports on the app's queue."""
    lock = threading.Lock()

    def __init__(self, app, video: str, cursor_file: str):
        super().__init__(daemon=True, name="autozoom")
        cfg = app.cfg
        self.post, self.video, self.cursor_file = app.q.put, video, cursor_file
        self.recording_active = app.recording_active
        self.ffmpeg, self.ffprobe = app.ffmpeg, app.ffprobe
        self.amount = float(cfg.get("zoom_amount") or 2.0)
        self.follow = bool(cfg.get("zoom_follow", True))
        encs = app.encoders or ["libx264"]
        want = cfg.get("encoder", "auto")
        self.encoder = want if want in encs else encs[0]
        self.quality = cfg.get("quality", "High")
        self.cancel = threading.Event()
        self.frac: float | None = None
        self.held = False  # paused while a recording runs
        self.kind, self.title, self.text, self.actions = "info", "Auto zoom", os.path.basename(video), ()

    def status(self) -> str:
        pct = "" if self.frac is None else f" {int(self.frac * 100)}%"
        return f"Making the auto zoom copy…{pct}" + (" (paused while you record)" if self.held else "")

    def _hold(self) -> bool:
        """Asked by the render about 4 times a second: it pauses while a recording runs."""
        held = self.recording_active()
        if held != self.held:
            self.held = held
            self.post(("zoom", self, "progress", None))  # shows the new status
        return held

    def run(self):
        with ZoomJob.lock:
            if self.cancel.is_set():
                self.post(("zoom", self, "cancelled"))
                return
            try:
                res = autozoom.render(self.video, self.cursor_file, self.ffmpeg, self.ffprobe, amount=self.amount,
                                      follow=self.follow, encoder=self.encoder, quality=self.quality,
                                      progress=lambda f: self.post(("zoom", self, "progress", f)), cancel=self.cancel,
                                      hold=self._hold)
                self.post(("zoom", self, "done", res))
            except autozoom.Cancelled:
                self.post(("zoom", self, "cancelled"))
            except Exception as e:
                engine.log("auto zoom failed:\n" + traceback.format_exc())
                self.post(("zoom", self, "failed", str(e)))


# ------------------------------------------------------------------ main window
class App:
    def __init__(self):
        winapi.set_app_id("SnipRec.ScreenRecorder")
        self.root = root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = self._report_error  # pythonw has no console: log instead
        kit.init(root)
        self.cfg = cfg = settings.load()
        if cfg.get("mode") not in MODES:
            cfg["mode"] = "area"
        if cfg.get("countdown_s") not in (0, 3, 5, 10):
            cfg["countdown_s"] = 3
        self.theme_name = kit.set_theme(cfg.get("theme", "system"))
        kit.ttk_theme(root)
        root.title(APP_NAME)  # the title (and Tk's window class) is how a second start finds this window
        root.configure(bg=T["bg"])
        self._set_icon()
        self.q: queue.Queue = queue.Queue()
        self.session: Session | None = None
        self.picker: RegionPicker | None = None
        self.prev_foreground = 0  # the app you were in when the picker opened (not SnipRec)
        self.hotkey: winapi.GlobalHotkey | None = None
        self.hotkey_paused = False  # while a new shortcut is being typed in Settings
        self.new_paths: set = set()  # saved since SnipRec started: marked New in the gallery
        self.zoom_jobs: list[ZoomJob] = []
        self.banner_job: ZoomJob | None = None  # the auto zoom copy whose progress the banner shows
        self.lib_items, self.lib_total, self.lib_loaded, self._lib_sig = [], 0, False, None
        self._last_scan = 0.0
        self.page = "home"
        self.settings_page: SettingsPage | None = None
        self.banner_args = None
        self.ffmpeg_version = None
        self._ff_until, self._ff_checking = 0.0, False
        self._last_error = ""
        self._enc_key = None
        self.monitors = winapi.enum_monitors()
        opts = self.fps_options()
        if cfg["fps"] not in opts:
            cfg["fps"] = min(opts, key=lambda v: abs(v - cfg["fps"]))
        winapi.high_res_timer(True)

        self.ffmpeg, self.ffprobe = engine.find_ffmpeg(cfg.get("ffmpeg_path") or None)
        self.encoders = self._cached_encoders()
        self.library = Library(self.q.put)
        self.library.ffmpeg, self.library.ffprobe = self.ffmpeg, self.ffprobe
        self.ui = None
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self._bind_keys()
        self._place_window()
        root.deiconify()
        if cfg.get("window_zoomed"):
            root.state("zoomed")
        kit.style_window(root)
        try:
            winapi.block_alt_menu(root)  # a stray Alt tap or F10 would otherwise freeze the window
        except Exception:
            engine.log("block_alt_menu failed:\n" + traceback.format_exc())
        self.register_hotkey()
        if self.ffmpeg:
            self._ffmpeg_ready()
        else:
            root.after(300, self._ffmpeg_missing)
        self.scan()
        root.after(100, self._poll)
        root.after(3000, self._watch_theme)

    # -- setup
    def _set_icon(self):
        try:
            self._icons = [ImageTk.PhotoImage(icon_image(s), master=self.root) for s in (16, 24, 32, 48, 64, 256)]
            self.root.iconphoto(True, *self._icons)
        except Exception:
            pass

    def _place_window(self):
        root = self.root
        root.minsize(px(700), px(460))
        mons = self.monitors
        m = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", self.cfg.get("window_geom") or "")
        if m:
            w, h, x, y = map(int, m.groups())
            if any(mon.contains(x + px(60), y + px(20)) for mon in mons):
                root.geometry(f"{max(w, px(700))}x{max(h, px(460))}+{x}+{y}")
                return
        w, h = px(820), px(580)
        pos = self.cfg.get("window_pos")  # SnipRec 1.0 kept only the position
        if pos and any(mon.contains(pos[0] + px(60), pos[1] + px(20)) for mon in mons):
            root.geometry(f"{w}x{h}+{pos[0]}+{pos[1]}")
            return
        pm = next((mm for mm in mons if mm.primary), mons[0])
        w, h = min(w, pm.width - px(40)), min(h, pm.height - px(80))
        root.geometry(f"{w}x{h}+{pm.left + (pm.width - w) // 2}+{pm.top + (pm.height - h) // 3}")

    def _save_geometry(self):
        try:
            state = self.root.state()
            if state in ("normal", "zoomed"):
                self.cfg["window_zoomed"] = state == "zoomed"
                if state == "normal":
                    self.cfg["window_geom"] = self.root.geometry()
                self.save()
        except Exception:
            pass

    def _bind_keys(self):
        r = self.root
        for seq in ("<Control-n>", "<Control-N>"):
            r.bind(seq, lambda e: self.new_recording())
        for seq in ("<Control-o>", "<Control-O>"):
            r.bind(seq, lambda e: self.open_folder())
        r.bind("<Control-comma>", lambda e: self.show_settings())
        r.bind("<F1>", lambda e: self.show_settings("about"))
        r.bind("<Escape>", lambda e: self.show_home())
        r.bind("<FocusIn>", self._on_focus, add="+")

    def _cached_encoders(self):
        if not self.ffmpeg:
            return None
        try:
            st = os.stat(self.ffmpeg)
            key = f"{os.path.realpath(self.ffmpeg)}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            return None
        self._enc_key = key
        cache = self.cfg.get("encoders_cache") or {}
        return cache.get(key)

    def _probe_encoders(self):
        encs = engine.probe_encoders(self.ffmpeg) or ["libx264"]
        self.q.put(("encoders", encs))

    def save(self):
        try:
            settings.save(self.cfg)
        except OSError as e:
            engine.log(f"could not save settings: {e!r}")

    # -- layout
    def _build(self):
        """(Re)build the window's contents, e.g. after the theme changes."""
        if kit.PopupMenu.current is not None:
            kit.PopupMenu.current.close()
        keep = None
        if self.settings_page is not None:
            keep = self.settings_page.scroll_pos()
            self.settings_page.close()
        if self.ui is not None:
            self.ui.destroy()
        self.settings_page = None
        self.ui = tk.Frame(self.root, bg=T["bg"])
        self.ui.pack(fill="both", expand=True)
        self.home = self._build_home(self.ui)
        if self.page == "settings":
            self.page = "home"
            self.show_settings()
            if keep is not None:
                self.settings_page.set_scroll_pos(keep)
        else:
            self.home.pack(fill="both", expand=True)

    def _build_home(self, parent):
        F = kit.F
        home = tk.Frame(parent, bg=T["bg"])
        # toolbar
        tb = tk.Frame(home, bg=T["bg"])
        tb.pack(fill="x", padx=px(12), pady=px(10))
        self.new_btn = kit.Button(tb, text="New", icon="recdot", kind="primary", height=36, pad=16, font=F.strong,
                                  command=self.new_recording, tip="New recording (Ctrl+N)")
        self.new_btn.pack(side="left")
        kit.Divider(tb, length=24).pack(side="left", padx=px(10))
        self.mode_btn = kit.Button(tb, text=" ", icon=G["area"], kind="subtle", height=36, pad=10, chevron=True,
                                   command=self._mode_menu, tip="What to record")
        self.mode_btn.pack(side="left")
        self.delay_btn = kit.Button(tb, text=" ", icon=G["timer"], kind="subtle", height=36, pad=10, chevron=True,
                                    command=self._delay_menu, tip="Countdown before recording starts")
        self.delay_btn.pack(side="left", padx=(px(2), 0))
        self.video_btn = kit.Button(tb, text=" ", icon=G["video"], kind="subtle", height=36, pad=10, chevron=True,
                                    command=self._video_menu, tip="Frame rate, quality and resolution")
        self.video_btn.pack(side="left", padx=(px(2), 0))
        self.more_btn = kit.Button(tb, icon=G["more"], kind="subtle", height=36, width=40, command=self._more_menu,
                                   tip="More")
        self.more_btn.pack(side="right")
        kit.Divider(tb, length=24).pack(side="right", padx=px(8))
        self.toggle_btns = {}
        for key, on_icon, _off, _name in reversed(TOGGLES):
            b = kit.Button(tb, icon=on_icon, kind="subtle", height=36, width=40, tip=" ",
                           command=lambda k=key: self.set_option(k, not self.cfg.get(k)))
            b.pack(side="right", padx=(px(2), 0))
            self.toggle_btns[key] = b
        kit.Divider(home, vertical=False).pack(fill="x")

        # status bar
        sb = tk.Frame(home, bg=T["bg"])
        sb.pack(side="bottom", fill="x")
        kit.Divider(sb, vertical=False).pack(fill="x")
        row = tk.Frame(sb, bg=T["bg"])
        row.pack(fill="x", padx=px(14), pady=px(6))
        self.status_icon = tk.Label(row, text=G["keyboard"], font=F.icon_s, fg=T["sub"], bg=T["bg"])
        self.status_icon.pack(side="left", padx=(0, px(8)))
        self.status_lbl = tk.Label(row, text="", font=F.caption, fg=T["sub"], bg=T["bg"], anchor="w")
        self.status_lbl.pack(side="left")
        for w in (self.status_icon, self.status_lbl):
            w.bind("<ButtonRelease-1>", lambda e: None if self.hotkey_ok() else self.show_settings("shortcut"))
        tk.Label(row, text=f"{APP_NAME} {__version__}", font=F.caption, fg=T["dim"], bg=T["bg"]).pack(side="right")

        # recordings
        body = tk.Frame(home, bg=T["bg"])
        body.pack(fill="both", expand=True, padx=px(16), pady=(px(14), 0))
        self.banner = kit.Banner(body, on_hide=self.hide_banner)
        self.head = head = tk.Frame(body, bg=T["bg"])
        head.pack(fill="x", pady=(0, px(10)))
        tk.Label(head, text="Recent recordings", font=F.section, fg=T["text"], bg=T["bg"]).pack(side="left")
        self.count_lbl = tk.Label(head, text="", font=F.caption, fg=T["sub"], bg=T["bg"])
        self.count_lbl.pack(side="left", padx=(px(8), 0), pady=(px(3), 0))
        self.folder_btn = kit.Button(head, text="Open folder", icon=G["folder_open"], kind="subtle", height=30, pad=10,
                                     icon_font=F.icon_s, command=self.open_folder, tip=self.cfg["folder"])
        self.folder_btn.pack(side="right")
        self.gallery = Gallery(body, self)
        self.gallery.pack(fill="both", expand=True, pady=(0, px(6)))
        if self.lib_loaded:
            self.gallery.set_items(self.lib_items, self.lib_total)
        self.refresh_toolbar()
        self.refresh_status()
        self._refresh_count()
        if self.banner_args:
            self.show_banner(*self.banner_args, job=self.banner_job)
        return home

    def refresh_toolbar(self):
        cfg = self.cfg
        try:
            label, icon, _ = MODES[cfg["mode"]]
            self.mode_btn.restyle(text=label, icon=icon)
            d = int(cfg.get("countdown_s", 3))
            self.delay_btn.restyle(text=f"{d} s" if d else "No delay")
            self.video_btn.restyle(text=self._video_label())
            for key, on_icon, off_icon, name in TOGGLES:
                on = bool(cfg.get(key))
                if key == "cursor":
                    tip = "The mouse pointer is recorded" if on else "The mouse pointer is hidden in recordings"
                elif key == "auto_zoom":
                    tip = ("Auto zoom is on: you also get a copy that zooms in where you click" if on
                           else "Auto zoom is off")
                else:
                    tip = f"Recording {name}" if on else f"Not recording {name}"
                self.toggle_btns[key].restyle(icon=on_icon if on else off_icon, kind="on" if on else "subtle",
                                              fg="" if on else T["sub"], tip=f"{tip} (click to change)")
        except (tk.TclError, AttributeError):
            pass

    def _video_label(self):
        bits = [f"{self.cfg['fps']} fps"]
        if self.cfg.get("size", "Native") != "Native":
            bits.append(self.cfg["size"])
        return "  ·  ".join(bits)

    def refresh_status(self):
        lbl = getattr(self, "status_lbl", None)
        try:
            if lbl is None or not lbl.winfo_exists():
                return
            hk = self.hotkey_text()
            if self.hotkey_ok():
                lbl.configure(text=f"Press {hk} in any app to start or stop recording", fg=T["sub"], cursor="")
                self.status_icon.configure(text=G["keyboard"], fg=T["sub"], cursor="")
            else:
                why = "is used by another app" if self.hotkey is not None else "can't be used as a shortcut"
                lbl.configure(text=f"{hk} {why}. Click here to choose another.", fg=T["warn"], cursor="hand2")
                self.status_icon.configure(text=G["warn"], fg=T["warn"], cursor="hand2")
        except tk.TclError:
            pass

    def _refresh_count(self):
        n, total = len(self.lib_items), self.lib_total
        text = f"{n} of {total}" if total > n else (str(total) if total else "")
        try:
            self.count_lbl.configure(text=text)
        except (tk.TclError, AttributeError):
            pass

    # -- toolbar menus
    def _mode_menu(self):
        cur = self.cfg["mode"]
        kit.PopupMenu(self.mode_btn, [dict(label=label, icon=icon, desc=desc, checked=key == cur,
                                           command=lambda k=key: self.set_mode(k))
                                      for key, (label, icon, desc) in MODES.items()], min_width=260)

    def _delay_menu(self):
        cur = int(self.cfg.get("countdown_s", 3))
        kit.PopupMenu(self.delay_btn, [{"header": "Countdown before recording starts"}] + [
            dict(label=label, checked=v == cur, command=lambda v=v: self.set_option("countdown_s", v))
            for v, label in DELAYS], min_width=230)

    def _video_menu(self):
        cfg = self.cfg
        opts = self.fps_options()
        items = [{"header": "Frame rate"}]
        items += [dict(label=f"{v} fps", checked=v == cfg["fps"], right="Smoothest" if v == max(opts) and v > 60 else "",
                       command=lambda v=v: self.set_option("fps", v)) for v in opts]
        items += [{"sep": True}, {"header": "Quality"}]
        items += [dict(label=label, checked=v == cfg["quality"], right=hint, command=lambda v=v: self.set_option("quality", v))
                  for v, label, hint in QUALITY]
        items += [{"sep": True}, {"header": "Resolution"}]
        items += [dict(label=label, checked=v == cfg["size"], right="Every pixel" if v == "Native" else "",
                       command=lambda v=v: self.set_option("size", v)) for v, label in SIZES]
        items += [{"sep": True}, dict(label="More video settings…", command=lambda: self.show_settings("video"))]
        kit.PopupMenu(self.video_btn, items, min_width=230)

    def _more_menu(self):
        kit.PopupMenu(self.more_btn, [
            dict(label="Open recordings folder", icon=G["folder_open"], right="Ctrl+O", command=self.open_folder),
            dict(label="Settings", icon=G["settings"], right="Ctrl+,", command=self.show_settings),
            dict(label="Keyboard shortcuts", icon=G["keyboard"], command=lambda: self.show_settings("shortcuts")),
            {"sep": True},
            dict(label="Help and feedback", icon=G["help"], command=lambda: webbrowser.open(HOMEPAGE + "/issues")),
            dict(label=f"About {APP_NAME}", icon=G["info"], right="F1", command=lambda: self.show_settings("about")),
        ], min_width=250, align="right")

    # -- pages
    def show_settings(self, section=None):
        if kit.PopupMenu.current is not None:
            kit.PopupMenu.current.close()
        if self.page != "settings" or self.settings_page is None:
            self.page = "settings"
            self.home.pack_forget()
            self.settings_page = SettingsPage(self.ui, self)
            self.settings_page.pack(fill="both", expand=True)
        if section:
            self.settings_page.open(section)

    def show_home(self):
        if self.page == "home":
            return
        self.page = "home"
        if self.settings_page is not None:
            self.settings_page.close()
            self.settings_page.destroy()
            self.settings_page = None
        self.home.pack(fill="both", expand=True)
        self.refresh_toolbar()
        self.refresh_status()
        try:
            self.folder_btn.tooltip.set(self.cfg["folder"])
        except AttributeError:
            pass

    # -- banner
    def show_banner(self, kind, title, text="", actions=(), timeout=None, job=None):
        """job: the auto zoom copy whose progress this message goes on to show (None for any other)."""
        self.banner_args = (kind, title, text, tuple(actions), timeout)
        self.banner_job = job
        try:
            self.banner.show(kind, title, text, actions, timeout)
            self.banner.pack(fill="x", pady=(0, px(14)), before=self.head)
        except tk.TclError:
            pass

    def hide_banner(self):
        self.banner_args = None
        self.banner_job = None
        try:
            self.banner.pack_forget()
        except tk.TclError:
            pass

    # -- options (also used by the picker and the settings page)
    def set_option(self, key, value):
        self.cfg[key] = value
        self.save()
        self.refresh_toolbar()

    def set_mode(self, mode):
        if mode in MODES:
            self.set_option("mode", mode)

    def set_folder(self, folder):
        self.cfg["folder"] = folder
        self.save()
        self.scan()

    def set_theme(self, choice):
        self.cfg["theme"] = choice
        self.save()
        self.root.after(20, self.apply_theme)  # not inside the click that chose it: that widget is rebuilt

    def apply_theme(self):
        name = kit.set_theme(self.cfg.get("theme", "system"))
        if name == self.theme_name:
            return
        self.theme_name = name
        kit.ttk_theme(self.root)
        self.root.configure(bg=T["bg"])
        kit.style_window(self.root)
        self._build()

    def _watch_theme(self):
        try:
            if self.cfg.get("theme", "system") == "system" and kit.windows_theme() != self.theme_name:
                self.apply_theme()
        finally:
            self.root.after(3000, self._watch_theme)

    def fps_options(self):
        top = max((m.hz for m in self.monitors), default=60)
        return sorted({30, 60} | ({120} if top >= 120 else set()) | {m.hz for m in self.monitors if m.hz > 60})

    # -- shortcut
    def hotkey_text(self):
        return winapi.pretty_hotkey(self.cfg.get("hotkey") or "ctrl+alt+r")

    def hotkey_ok(self):
        return self.hotkey_paused or bool(self.hotkey and self.hotkey.ok)

    def _stop_hotkey(self):
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey.join(1.0)  # the next registration of the same keys fails until this one is gone
            self.hotkey = None

    def register_hotkey(self):
        self._stop_hotkey()
        self.hotkey_paused = False
        try:
            hk = winapi.GlobalHotkey(self.cfg["hotkey"], lambda: self.q.put(("hotkey",)))
            hk.start()
            hk.ready.wait(2)
            self.hotkey = hk
        except ValueError:
            self.hotkey = None
        self.refresh_status()
        return self.hotkey_ok()

    def suspend_hotkey(self):
        self._stop_hotkey()
        self.hotkey_paused = True

    def set_hotkey(self, text):
        """Use `text` ('ctrl+alt+r') as the start/stop shortcut. Returns None, or why it wasn't changed."""
        pretty = winapi.pretty_hotkey(text)
        try:
            winapi.parse_hotkey(text)
        except ValueError as e:
            self.register_hotkey()
            return f"Add Ctrl, Alt, Shift or Win to {pretty}." if "modifier" in str(e) else \
                f"{pretty} can't be used as a shortcut."
        old = self.cfg["hotkey"]
        self.cfg["hotkey"] = text
        if self.register_hotkey():
            self.save()
            return None
        self.cfg["hotkey"] = old
        self.register_hotkey()
        return f"{pretty} is used by another app, so the shortcut is still {self.hotkey_text()}."

    # -- queue from worker threads
    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                try:
                    self._handle(msg)
                except Exception:
                    engine.log("UI message failed:\n" + traceback.format_exc())
        except queue.Empty:
            pass
        finally:
            self.root.after(80, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "hotkey":
            self._on_hotkey()
        elif kind == "encoders":
            self.encoders = msg[1]
            if self._enc_key:
                self.cfg["encoders_cache"] = {self._enc_key: msg[1]}
                self.save()
        elif kind == "lib_items":
            _, gen, _folder, items, total = msg
            if gen == self.library.gen:
                self._set_library(items, total)
        elif kind == "lib_item":
            _, gen, path, fields = msg
            if gen == self.library.gen:
                self.gallery.update_item(path, fields)
        elif kind == "ffver":
            self.ffmpeg_version = msg[1]
            if self.settings_page is not None:
                self.settings_page.refresh_ffmpeg()
        elif kind == "zoom":
            self._zoom_event(*msg[1:])
        elif kind == "ffmpeg_check":
            self._ff_checking = False
            if msg[1] and not self.ffmpeg:
                self._use_ffmpeg(msg[1], msg[2], chosen=False)

    def _on_hotkey(self):
        if self.session and not self.session.finished:
            self.session.hotkey()
        elif self.picker and not self.picker.done:
            self.picker.cancel()
        else:
            self.new_recording()

    # -- recordings list
    def scan(self):
        self._last_scan = time.time()
        self.library.refresh(self.cfg["folder"])

    def _on_focus(self, _e):
        if self.page == "home" and time.time() - self._last_scan > 5 and not self.session:
            self.scan()  # pick up videos added or deleted in Explorer meanwhile

    def _set_library(self, items, total):
        self.lib_loaded = True
        sig = ([(it["path"], it["mtime"], it["size"]) for it in items], total)
        if sig == self._lib_sig and self.gallery.loaded:
            return
        self._lib_sig = sig
        self.lib_items, self.lib_total = items, total
        self.gallery.set_items(items, total)
        self._refresh_count()

    @staticmethod
    def _norm(path):
        return os.path.normcase(os.path.abspath(path))

    def is_new(self, path):
        return self._norm(path) in self.new_paths

    def play(self, path):
        if os.path.exists(path):
            os.startfile(path)
        else:
            self.show_banner("warning", "That recording is gone", "It was moved or deleted.", timeout=6)
            self.scan()

    def reveal(self, path):
        if os.path.exists(path):
            subprocess.Popen(f'explorer.exe /select,"{os.path.normpath(path)}"')
        else:
            self.open_folder()

    def copy(self, path):
        if os.path.exists(path) and winapi.copy_files_to_clipboard([path]):
            self.show_banner("success", "Copied", "Paste it into Premiere, a folder or a chat.", timeout=6)
        else:
            self.show_banner("error", "Couldn't copy the video", "", timeout=6)

    def delete(self, path):
        if winapi.recycle(path):
            self.new_paths.discard(self._norm(path))
            self.show_banner("info", "Moved to the Recycle Bin", os.path.basename(path), timeout=6)
            self.scan()
        else:
            self.show_banner("error", "Couldn't delete it", "It may be open in another app. Close it there and "
                             "try again.", timeout=8)

    def open_folder(self):
        try:
            os.makedirs(self.cfg["folder"], exist_ok=True)
            os.startfile(self.cfg["folder"])
        except OSError as e:
            self.show_banner("error", "Couldn't open the folder", str(e), timeout=8)

    def open_log(self):
        log = os.path.join(engine.log_dir(), "sniprec.log")
        os.startfile(log if os.path.exists(log) else engine.log_dir())

    # -- recording
    def new_recording(self):
        if (self.session and not self.session.finished) or (self.picker and not self.picker.done):
            return
        if not self.ffmpeg:
            self.show_home()
            self._show_main()
            self._ffmpeg_missing()
            return
        if kit.PopupMenu.current is not None:
            kit.PopupMenu.current.close()
        fg = winapi.foreground_window()
        self.prev_foreground = fg if fg and winapi.window_pid(fg) != os.getpid() else 0
        self._save_geometry()
        self.root.withdraw()
        self.root.after(200, self._open_picker)  # let the window vanish before the freeze-frame

    def _open_picker(self):
        try:
            self.picker = RegionPicker(self, self._picked, self._show_main)
        except Exception as e:
            engine.log("picker failed:\n" + traceback.format_exc())
            self.picker = None
            self._show_main()
            self.show_banner("error", "Couldn't open the area picker", str(e), [("Open log", self.open_log)])

    def _picked(self, rect, mon, target_hwnd=None):
        self.picker = None
        if self.encoders is None:
            self.encoders = engine.probe_encoders(self.ffmpeg) or ["libx264"]
            self.q.put(("encoders", self.encoders))
        want = self.cfg.get("encoder", "auto")
        encoder = want if want in self.encoders else self.encoders[0]
        rect = engine.clamp_region(rect, mon)
        fps = int(self.cfg["fps"])
        note = None
        if mon.hz >= 24 and fps > mon.hz + 1:
            note = f"Display {mon.index + 1} runs at {mon.hz} Hz, so this recording is {mon.hz} fps."
            fps = mon.hz
        size, size_note = engine.fit_size(rect[2], rect[3], fps, self.cfg["size"],
                                          float(self.cfg.get("max_pixel_rate_mpx") or engine.MAX_PIXEL_RATE_MPX))
        note = "\n".join(n for n in (note, size_note) if n) or None
        cfg = engine.RecordingConfig(
            monitor=mon, rect=rect, fps=fps, size=size, quality=self.cfg["quality"], encoder=encoder,
            cursor=bool(self.cfg["cursor"]), system_audio=bool(self.cfg["system_audio"]), mic=bool(self.cfg["mic"]),
            mic_device=self.cfg.get("mic_device") or None, out_dir=self.cfg["folder"],
            audio_offset_ms=int(self.cfg.get("audio_offset_ms", 0)),
            separate_tracks=bool(self.cfg.get("separate_tracks")), track_cursor=bool(self.cfg.get("auto_zoom")))
        engine.log(f"new recording: rect={rect} monitor={mon.label()} fps={fps} size={cfg.size} "
                   f"quality={cfg.quality} encoder={encoder} system={cfg.system_audio} mic={cfg.mic}")
        try:
            self.session = Session(self, cfg, countdown_s=int(self.cfg.get("countdown_s", 3)))
            if note:
                self.session.warnings.append(note)
            if target_hwnd:
                self.root.after(60, self._focus_recorded_app, target_hwnd, 0)
        except Exception as e:
            engine.log("session failed:\n" + traceback.format_exc())
            self.session = None
            self._show_main()
            self.show_banner("error", "Couldn't start recording", str(e), [("Open log", self.open_log)])

    def _focus_recorded_app(self, hwnd, attempt):
        """Hand keyboard focus to the app being recorded, so it reacts to the first keypress (the
        full-screen picker had it). Checked twice more shortly after, but then only taken back from
        SnipRec's own windows: if you click into another app yourself, that choice stands."""
        if not self.session or self.session.finished or not winapi.is_window(hwnd):
            return
        fg = winapi.foreground_window()
        if fg != hwnd and (attempt == 0 or not fg or winapi.window_pid(fg) == os.getpid()):
            ok = winapi.activate(hwnd)
            engine.log(f"focus to recorded app (try {attempt + 1}): {'ok' if ok else 'refused by Windows'}")
        if attempt < 2:
            self.root.after(300, self._focus_recorded_app, hwnd, attempt + 1)

    def _show_main(self):
        self.picker = None
        self.root.deiconify()
        self.root.lift()
        try:
            winapi.force_foreground(winapi.tk_hwnd(self.root))
        except Exception:
            pass

    def on_saved(self, info, warnings):
        self.session = None
        path = info["path"]
        self.new_paths.add(self._norm(path))
        copied = bool(self.cfg.get("copy_after")) and winapi.copy_files_to_clipboard([path])
        self.show_home()
        self._show_main()
        self.scan()
        bits = [os.path.basename(path), fmt_time(info.get("duration") or 0), fmt_size(info.get("size_bytes") or 0)]
        text = "  ·  ".join(bits)
        if copied:
            text += "\nCopied to the clipboard: paste it anywhere."
        if warnings:
            text += "\n" + "\n".join(warnings)
        actions = [("Play", lambda: self.play(path)), ("Show in folder", lambda: self.reveal(path))]
        if not copied:
            actions.append(("Copy", lambda: self.copy(path)))
        kind = "warning" if warnings else "success"
        if info.get("cursor_file"):
            job = self.start_zoom(path, info["cursor_file"])
            job.kind, job.title, job.text, job.actions = kind, "Recording saved", text, tuple(actions)
            self.show_banner(kind, "Recording saved", f"{text}\n{job.status()}", actions, job=job)
        else:
            self.show_banner(kind, "Recording saved", text, actions, timeout=None if warnings else 25)

    # -- auto zoom copies
    def start_zoom(self, video, cursor_file) -> ZoomJob:
        job = ZoomJob(self, video, cursor_file)
        self.zoom_jobs.append(job)
        job.start()
        return job

    def make_zoom_copy(self, path):
        """Gallery: (another) auto zoom copy of a recording made with Auto zoom on, with today's settings."""
        cursor_file = autozoom.cursor_file_for(path)
        if not cursor_file or not os.path.exists(path):
            self.show_banner("warning", "Can't make an auto zoom copy", "Its pointer data is gone.", timeout=8)
            return
        job = self.start_zoom(path, cursor_file)
        self.show_banner("info", job.title, f"{job.text}\n{job.status()}", job=job)

    def recording_active(self) -> bool:
        """Is a recording starting, running or saving, here or in the background (for Claude)?
        Auto zoom copies pause meanwhile. Called from their threads."""
        s = self.session
        return bool(s is not None and not s.finished) or winapi.mutex_exists(AGENT_MUTEX)

    def can_zoom(self, path) -> bool:
        return not autozoom.is_copy(path) and bool(autozoom.cursor_file_for(path))

    def _zoom_event(self, job, what, arg=None):
        mine = self.banner_job is job and self.banner_args is not None
        if what == "progress":
            if arg is not None:  # None: only paused or going on again
                job.frac = arg
            if mine:
                text = f"{job.text}\n{job.status()}"
                self.banner_args = (job.kind, job.title, text) + tuple(self.banner_args[3:])
                self.banner.set_text(text)
            return
        if job in self.zoom_jobs:
            self.zoom_jobs.remove(job)
        if self.banner_job is job:
            self.banner_job = None
        if what == "done" and arg.get("path"):
            out = arg["path"]
            self.new_paths.add(self._norm(out))
            self.scan()
            bits = [os.path.basename(out), fmt_time(arg.get("duration") or 0), fmt_size(arg.get("size_bytes") or 0)]
            self.show_banner("success", "Auto zoom copy saved", "  ·  ".join(bits),
                             [("Play", lambda: self.play(out)), ("Show in folder", lambda: self.reveal(out)),
                              ("Copy", lambda: self.copy(out))], timeout=25)
        elif what == "done":
            if mine:
                self.show_banner("info", job.title, f"{job.text}\nNo clicks to zoom in on, so there's no auto zoom copy.",
                                 job.actions, timeout=15)
        elif what == "failed":
            first = next((ln.strip() for ln in str(arg).splitlines() if ln.strip()), "Unknown error")
            self.show_banner("warning", job.title, f"{job.text}\nThe auto zoom copy couldn't be made: {first[:200]}",
                             tuple(job.actions) + (("Open log", self.open_log),))

    def on_session_end(self, title, text=""):
        self.session = None
        self._show_main()
        self.show_banner("info", title, text, timeout=8)

    def on_error(self, msg):
        self.session = None
        self.show_home()
        self._show_main()
        self._last_error = msg
        first = next((ln.strip() for ln in msg.splitlines() if ln.strip()), "Unknown error")
        self.show_banner("error", "Recording failed", first[:300],
                         [("Open log", self.open_log), ("Copy details", self._copy_error)])

    def _copy_error(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self._last_error)

    # -- FFmpeg
    def _ffmpeg_ready(self):
        if self.encoders is None:
            threading.Thread(target=self._probe_encoders, daemon=True).start()
        threading.Thread(target=self._read_ffmpeg_version, args=(self.ffmpeg,), daemon=True).start()

    def _read_ffmpeg_version(self, ff):
        v = None
        try:
            r = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=15, encoding="utf-8",
                               errors="replace", creationflags=engine.CREATE_NO_WINDOW)
            m = re.match(r"ffmpeg version (\S+)", r.stdout or "")
            if m:
                v = m.group(1)
                num = re.match(r"\d+(\.\d+)+", v)
                v = num.group(0) if num else re.sub(r"-(full|essentials)_build.*$", "", v)[:32]
        except Exception:
            pass
        self.q.put(("ffver", v))

    def _ffmpeg_missing(self):
        self.show_banner("warning", "SnipRec needs FFmpeg to record",
                         "FFmpeg is the free video tool SnipRec records with (version 8 or newer). Install it with "
                         "one click, or choose an ffmpeg.exe you already have.",
                         [("Install FFmpeg", self.install_ffmpeg, "primary"), ("Choose ffmpeg.exe", self.choose_ffmpeg)])

    def install_ffmpeg(self):
        winget = shutil.which("winget")
        started = False
        if winget:
            try:  # in a console window you can see, so you can follow (and answer) winget
                subprocess.Popen([winget, "install", "--id", "Gyan.FFmpeg", "-e"],
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
                started = True
            except OSError as e:
                engine.log(f"winget failed to start: {e!r}")
        self.show_home()
        if not started:
            webbrowser.open("https://www.gyan.dev/ffmpeg/builds/")
            self.show_banner("info", "Download FFmpeg",
                             "Get the “full” build from the page that opened, unzip it, then choose the ffmpeg.exe "
                             "in its bin folder.", [("Choose ffmpeg.exe", self.choose_ffmpeg)])
            return
        self.show_banner("info", "Installing FFmpeg…",
                         "Follow the window that opened. SnipRec notices by itself when FFmpeg is ready.",
                         [("Choose ffmpeg.exe", self.choose_ffmpeg)])
        self._ff_until = time.time() + 15 * 60
        self._watch_ffmpeg()

    def _watch_ffmpeg(self):
        if self.ffmpeg or time.time() > self._ff_until:
            return
        if not self._ff_checking:
            self._ff_checking = True
            threading.Thread(target=lambda: self.q.put(("ffmpeg_check",) + engine.find_ffmpeg()), daemon=True).start()
        self.root.after(4000, self._watch_ffmpeg)

    def choose_ffmpeg(self):
        p = filedialog.askopenfilename(parent=self.root, title="Choose ffmpeg.exe",
                                       filetypes=[("ffmpeg.exe", "ffmpeg.exe"), ("Programs", "*.exe")])
        if not p:
            return
        p = os.path.normpath(p)
        if not engine.has_filter(p, "gfxcapture"):
            messagebox.showerror(APP_NAME, "That FFmpeg can't record the screen the way SnipRec does: it needs "
                                 "FFmpeg 8 or newer (with the gfxcapture filter).", parent=self.root)
            return
        ff, fp = engine.find_ffmpeg(p)
        if ff:
            self._use_ffmpeg(ff, fp, chosen=True)

    def _use_ffmpeg(self, ff, fp, chosen):
        self.ffmpeg, self.ffprobe = ff, fp
        self.library.ffmpeg, self.library.ffprobe = ff, fp
        if chosen:
            self.cfg["ffmpeg_path"] = ff
            self.save()
        self.encoders = self._cached_encoders()
        self.ffmpeg_version = None
        self._ffmpeg_ready()
        self.scan()
        self.show_banner("success", "FFmpeg is ready", f"You can record now: select New or press {self.hotkey_text()}.",
                         timeout=10)
        if self.settings_page is not None:
            self.settings_page.refresh_ffmpeg()

    # -- errors and quitting
    def _report_error(self, exc, val, tb):
        engine.log("UI error:\n" + "".join(traceback.format_exception(exc, val, tb)).rstrip())
        try:
            self.show_banner("error", "Something went wrong", str(val)[:300], [("Open log", self.open_log)])
        except Exception:
            pass

    def quit(self):
        busy = [j for j in self.zoom_jobs if j.is_alive()]
        if busy:
            if not messagebox.askyesno(APP_NAME, "SnipRec is still making an auto zoom copy. Quit anyway?\n\n"
                                       "The original recording is saved; only the zoomed copy won't be finished.",
                                       icon="warning", parent=self.root):
                return
            for j in busy:
                j.cancel.set()
            for j in busy:
                j.join(5)  # FFmpeg is stopped and the unfinished file removed
        self._save_geometry()
        self._stop_hotkey()
        winapi.high_res_timer(False)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def run_app():
    if not winapi.single_instance():
        if not winapi.focus_window_by_title(APP_NAME, "TkTopLevel"):
            # The main window is hidden: a recording (or the area picker) is in progress.
            hk = winapi.pretty_hotkey(settings.load().get("hotkey") or "ctrl+alt+r")
            r = tk.Tk()
            r.withdraw()
            messagebox.showinfo(APP_NAME, "SnipRec is already running and is probably recording right now.\n\n"
                                f"Use the stop button on the recording bar, or press {hk}.", parent=r)
            r.destroy()
        return 0
    try:
        app = App()
    except Exception as e:
        engine.log("startup failed:\n" + traceback.format_exc())
        try:
            messagebox.showerror(APP_NAME, f"SnipRec could not start:\n{e}\n\n"
                                 f"Details: {os.path.join(engine.log_dir(), 'sniprec.log')}")
        except Exception:
            pass
        return 1
    app.run()
    return 0
