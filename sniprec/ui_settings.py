"""SnipRec's Settings page: one scrolling page of Windows 11 style cards. Changes apply at once."""
from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from tkinter import filedialog

from PIL import ImageTk

from . import APP_NAME, HOMEPAGE, __version__, wasapi, winapi
from . import uikit as kit
from .uikit import G, T, px

ENCODER_NAMES = {"auto": "Automatic", "h264_nvenc": "NVIDIA (NVENC)", "h264_amf": "AMD (AMF)",
                 "h264_qsv": "Intel (Quick Sync)", "libx264": "Processor (x264)"}
QUALITY_OPTS = [("High", "High"), ("Balanced", "Balanced"), ("Small", "Small")]
SIZE_OPTS = [("Native", "Native"), ("1440p", "1440p"), ("1080p", "1080p"), ("720p", "720p")]
THEME_OPTS = [("system", "System"), ("light", "Light"), ("dark", "Dark")]
ZOOM_OPTS = [(1.5, "1.5×"), (2.0, "2×"), (2.5, "2.5×"), (3.0, "3×")]


def short_path(path: str) -> str:
    """The path with your user folder shown as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.lower().startswith(home.lower() + os.sep) else path


# ------------------------------------------------------------------ building blocks
class Card(tk.Frame):
    """A rounded card like the rows of Windows 11 Settings. Put widgets in `.inner`."""

    def __init__(self, master, padx=16, pady=12):
        super().__init__(master, bg=T["bg"])
        self.fill = T["card"]
        self.c = tk.Canvas(self, bg=T["bg"], highlightthickness=0, bd=0)
        self.c.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=self.fill)
        self.inner.pack(fill="both", expand=True, padx=px(padx), pady=px(pady))
        self._job = None
        self.bind("<Configure>", self._schedule)

    def _schedule(self, _e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(10, self._draw)

    def _draw(self):
        self._job = None
        w, h = self.winfo_width(), self.winfo_height()
        self.c.delete("all")
        if w > 2 and h > 2:
            self.c.create_image(0, 0, image=kit.shape(w, h, px(7), fill=self.fill, stroke=T["stroke"]), anchor="nw")


class Row(Card):
    """Icon, title and description on the left; controls go in `.right`."""

    def __init__(self, master, icon, title, desc=""):
        super().__init__(master, padx=16, pady=11)
        f, bg = self.inner, self.fill
        tk.Frame(f, bg=bg, width=0, height=px(44)).pack(side="left")  # keeps every row the same height
        tk.Label(f, text=icon, font=kit.F.icon_l, fg=T["text"], bg=bg).pack(side="left", padx=(px(2), px(16)))
        self.right = tk.Frame(f, bg=bg)
        self.right.pack(side="right", padx=(px(12), 0))
        texts = tk.Frame(f, bg=bg)
        texts.pack(side="left", fill="x", expand=True)
        tk.Label(texts, text=title, font=kit.F.body, fg=T["text"], bg=bg, anchor="w", justify="left").pack(fill="x")
        self.desc = tk.Label(texts, text=desc, font=kit.F.caption, fg=T["sub"], bg=bg, anchor="w", justify="left")
        if desc:
            self.desc.pack(fill="x")
        self.base_desc = desc
        self._job = None
        texts.bind("<Configure>", lambda e: self.desc.configure(wraplength=max(px(120), e.width - px(4))))

    def set_desc(self, text, color=None, revert_after=None):
        self.desc.configure(text=text, fg=color or T["sub"])
        if text and not self.desc.winfo_ismapped():
            self.desc.pack(fill="x")
        if self._job:
            self.after_cancel(self._job)
            self._job = None
        if revert_after:
            self._job = self.after(int(revert_after * 1000), lambda: self.set_desc(self.base_desc))


def dropdown(parent, options, value, command, min_width=150):
    """A button showing the current choice; click it for a menu of `options` [(value, label)]."""
    state = {"value": value}

    def label_of(v):
        return next((lbl for val, lbl in options() if val == v), str(v))

    btn = kit.Button(parent, text=label_of(value), kind="standard", chevron=True, height=32, pad=12)

    def choose(v):
        state["value"] = v
        btn.restyle(text=label_of(v))
        command(v)

    def open_menu():
        items = []
        for val, lbl in options():
            if val is None:
                items.append(dict(label=lbl, enabled=False))
            else:
                items.append(dict(label=lbl, checked=val == state["value"], command=lambda v=val: choose(v)))
        width = max(min_width, int(btn.winfo_width() / kit.S))
        kit.PopupMenu(btn, items, min_width=width)

    btn.command = open_menu
    return btn


class Stepper(tk.Frame):
    """[-] value [+] for small numbers (the audio delay)."""

    def __init__(self, master, value, lo, hi, step, fmt, command):
        bg = master.cget("bg")
        super().__init__(master, bg=bg)
        self.value, self.lo, self.hi, self.step, self.fmt, self.command = value, lo, hi, step, fmt, command
        kit.Button(self, icon=G["minus"], kind="standard", height=32, width=32, icon_font=kit.F.icon_s,
                   command=lambda: self._add(-1), tip=f"{-step} ms").pack(side="left")
        self.lbl = tk.Label(self, text="", font=kit.F.body, fg=T["text"], bg=bg, width=8, cursor="hand2")
        self.lbl.pack(side="left")
        kit.Tooltip(self.lbl, "Click to reset")
        self.lbl.bind("<ButtonRelease-1>", lambda e: self._set(0))
        kit.Button(self, icon=G["add"], kind="standard", height=32, width=32, icon_font=kit.F.icon_s,
                   command=lambda: self._add(1), tip=f"+{step} ms").pack(side="left")
        self._show()

    def _show(self):
        self.lbl.configure(text=self.fmt(self.value))

    def _add(self, d):
        self._set(self.value + d * self.step)

    def _set(self, v):
        v = max(self.lo, min(self.hi, v))
        if v != self.value:
            self.value = v
            self._show()
            self.command(v)


class ShortcutField(tk.Canvas):
    """The start/stop shortcut as keys. Click it, then press the new keys (Esc cancels)."""

    def __init__(self, master, app, on_result, on_capture=None):
        super().__init__(master, height=px(34), bg=master.cget("bg"), highlightthickness=0, bd=0, cursor="hand2",
                         takefocus=1)
        self.app, self.on_result, self.on_capture = app, on_result, on_capture
        self.capturing, self.hover, self.held = False, False, []
        self.tip = kit.Tooltip(self, "Click, then press the keys you want")
        self.bind("<Enter>", lambda e: self._hov(True))
        self.bind("<Leave>", lambda e: self._hov(False))
        self.bind("<ButtonRelease-1>", lambda e: self.start())
        self.bind("<KeyPress>", self._key)
        self.bind("<KeyRelease>", self._key_up)
        self.bind("<FocusOut>", lambda e: self.cancel())
        self.draw()

    def _hov(self, v):
        self.hover = v
        self.draw()

    def start(self):
        if self.capturing:
            return
        self.capturing, self.held = True, []
        self.app.suspend_hotkey()  # otherwise pressing the current shortcut would start a recording
        self.focus_set()
        self.tip.set("")
        self.draw()
        if self.on_capture:
            self.on_capture(True)

    def cancel(self):
        if not self.capturing:
            return
        self.capturing = False
        self.app.register_hotkey()
        self.tip.set("Click, then press the keys you want")
        self.draw()
        if self.on_capture:
            self.on_capture(False)

    def _key(self, e):
        if not self.capturing:
            if e.keysym in ("space", "Return"):
                self.start()
                return "break"
            return None
        mods = winapi.modifiers_down()
        if e.keycode == 0x1B and not mods:  # Esc
            self.cancel()
            return "break"
        name = winapi.vk_name(e.keycode)
        if name is None:  # a modifier (or a key a shortcut can't use): show what is held so far
            self.held = mods
            self.draw()
            return "break"
        text = "+".join(mods + [name])
        self.capturing = False
        self.tip.set("Click, then press the keys you want")
        err = self.app.set_hotkey(text)  # registers it, or keeps the old one
        self.draw()
        self.on_result(text, err)
        return "break"

    def _key_up(self, _e):
        if self.capturing:
            self.held = winapi.modifiers_down()
            self.draw()
        return "break" if self.capturing else None

    def draw(self):
        self.delete("all")
        F, h = kit.F, px(34)
        kh, gap = px(24), px(5)
        if self.capturing:
            keys = [k.capitalize() for k in self.held]
            prompt = "Press keys…" if not keys else ""
        else:
            keys = winapi.pretty_hotkey(self.app.cfg["hotkey"]).split("+")
            prompt = ""
        kw = [max(kh, F.caption_strong.measure(k) + px(16)) for k in keys]
        content = sum(kw) + gap * max(0, len(keys) - 1)
        if prompt:
            content += F.body.measure(prompt) + (px(8) if keys else 0)
        edit_w = 0 if self.capturing else F.icon_s.measure(G["edit"]) + px(10)
        w = max(px(120), px(10) + content + edit_w + px(10))
        self.configure(width=w)
        if self.capturing:
            bg = kit.shape(w, h, px(6), fill=T["field"], stroke=T["accent"], sw=max(1.0, 1.5 * kit.S))
        else:
            bg = kit.shape(w, h, px(6), fill=T["ctl_hi"] if self.hover else T["ctl"], stroke=T["stroke"])
        self.create_image(0, 0, image=bg, anchor="nw")
        x = px(10)
        if keys:
            x = kit.keycaps(self, x, (h - kh) / 2, keys, h=kh) + px(8)
        if prompt:
            self.create_text(x, h / 2, text=prompt, font=F.body, fill=T["sub"], anchor="w")
        if not self.capturing:
            self.create_text(w - px(10), h / 2, text=G["edit"], font=F.icon_s, fill=T["sub"], anchor="e")
        try:
            focused = self.focus_get() is self
        except (KeyError, tk.TclError):
            focused = False
        if focused and kit.KEYBOARD_NAV and not self.capturing:
            self.create_image(0, 0, image=kit.shape(w, h, px(6), stroke=T["text"], sw=max(1.0, 1.5 * kit.S)),
                              anchor="nw")


class ShortcutList(Card):
    """Label on the left, keys on the right, one line each."""
    LINE = 38

    def __init__(self, master, rows):
        super().__init__(master, padx=16, pady=4)
        self.rows = rows
        self.cv = tk.Canvas(self.inner, bg=self.fill, highlightthickness=0, bd=0, height=len(rows) * px(self.LINE))
        self.cv.pack(fill="x")
        self.cv.bind("<Configure>", lambda e: self.redraw())

    def set_rows(self, rows):
        self.rows = rows
        self.redraw()

    def redraw(self):
        c, F = self.cv, kit.F
        c.delete("all")
        W, lh, kh, gap = c.winfo_width(), px(self.LINE), px(24), px(5)
        for i, (label, keys) in enumerate(self.rows):
            y = i * lh
            if i:
                c.create_line(0, y, W, y, fill=T["stroke"])
            total = sum(max(kh, F.caption_strong.measure(k) + px(16)) for k in keys) + gap * (len(keys) - 1)
            c.create_text(0, y + lh / 2, text=kit.fit_text(label, F.body, W - total - px(24)), font=F.body,
                          fill=T["text"], anchor="w")
            kit.keycaps(c, W - total, y + (lh - kh) / 2, keys, h=kh)


# ------------------------------------------------------------------ the page
class SettingsPage(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=T["bg"])
        self.app = app
        F, cfg = kit.F, app.cfg
        head = tk.Frame(self, bg=T["bg"])
        head.pack(fill="x", padx=px(12), pady=px(10))
        kit.Button(head, icon=G["back"], kind="subtle", height=36, width=40, command=app.show_home,
                   tip="Back (Esc)").pack(side="left")
        tk.Label(head, text="Settings", font=F.heading, fg=T["text"], bg=T["bg"]).pack(side="left", padx=(px(8), 0))
        kit.Divider(self, vertical=False).pack(fill="x")
        self.scroll = kit.ScrollFrame(self)
        self.scroll.pack(fill="both", expand=True)
        self.body = body = tk.Frame(self.scroll.inner, bg=T["bg"])
        body.pack(fill="x", padx=px(24), pady=(px(6), px(28)))
        self.sections: dict = {}

        # -- recording
        self.section("recording", "Recording")
        r = self.folder_row = self.row(G["folder"], "Save recordings to", self._folder_text())
        kit.Button(r.right, text="Change…", kind="standard", height=32, command=self._change_folder).pack(side="right")
        kit.Button(r.right, icon=G["folder_open"], kind="subtle", height=32, width=36, icon_font=F.icon_s,
                   command=app.open_folder, tip="Open the folder").pack(side="right", padx=(0, px(6)))
        r = self.hotkey_row = self.row(G["keyboard"], "Start / stop shortcut",
                                       "Starts a recording, or stops the one running, from any app.")
        self.sections["shortcut"] = r
        self.hotkey_field = ShortcutField(r.right, app, self._hotkey_result, self._hotkey_capture)
        self.hotkey_field.pack(side="right")
        if not app.hotkey_ok():
            r.set_desc(f"{app.hotkey_text()} is used by another app. Click the keys to choose another.", T["warn"])
        r = self.row(G["copy"], "Copy recordings to the clipboard",
                     "After saving, so you can paste them straight into Premiere, a folder or a chat.")
        kit.Switch(r.right, cfg.get("copy_after"), lambda v: app.set_option("copy_after", v),
                   state_text=True).pack(side="right")

        # -- video
        self.section("video", "Video")
        fps_opts = app.fps_options()
        r = self.row(G["gauge"], "Frame rate", f"Higher is smoother, up to your display's refresh rate "
                     f"({max(fps_opts)} Hz).")
        kit.Segmented(r.right, [(v, str(v)) for v in fps_opts], cfg["fps"],
                      lambda v: app.set_option("fps", v)).pack(side="right")
        r = self.row(G["video"], "Quality", "High keeps small text sharp. Small makes files that are easier to share.")
        kit.Segmented(r.right, QUALITY_OPTS, cfg["quality"], lambda v: app.set_option("quality", v)).pack(side="right")
        r = self.row(G["screen"], "Resolution", "Native keeps every pixel. A smaller size is scaled down to fit.")
        kit.Segmented(r.right, SIZE_OPTS, cfg["size"], lambda v: app.set_option("size", v)).pack(side="right")
        r = self.row(G["film"], "Video encoder", "Automatic uses your graphics card when it can, and the processor "
                     "otherwise.")
        dropdown(r.right, self._encoder_options, cfg.get("encoder", "auto"),
                 lambda v: app.set_option("encoder", v)).pack(side="right")

        # -- auto zoom
        self.section("zoom", "Auto zoom")
        r = self.row(G["zoom"], "Auto zoom copy", "Also saves a copy that zooms in where you click and follows "
                     "your pointer. The original recording is kept as it is.")
        kit.Switch(r.right, cfg.get("auto_zoom"), lambda v: app.set_option("auto_zoom", v),
                   state_text=True).pack(side="right")
        r = self.row(G["area"], "Zoom level", "How far the copy zooms in. 2× suits most screens.")
        amount = min(ZOOM_OPTS, key=lambda o: abs(o[0] - float(cfg.get("zoom_amount") or 2.0)))[0]
        kit.Segmented(r.right, ZOOM_OPTS, amount, lambda v: app.set_option("zoom_amount", v)).pack(side="right")
        r = self.row(G["pointer"], "Follow the pointer", "While zoomed in, the view glides along when your pointer "
                     "moves away. Off: it stays where you clicked.")
        kit.Switch(r.right, cfg.get("zoom_follow", True), lambda v: app.set_option("zoom_follow", v),
                   state_text=True).pack(side="right")

        # -- audio
        self.section("audio", "Audio")
        r = self.row(G["mic"], "Microphone", "Used when the microphone button is on.")
        self._mics = None
        dropdown(r.right, self._mic_options, cfg.get("mic_device") or "", lambda v: app.set_option("mic_device", v),
                 min_width=220).pack(side="right")
        r = self.row(G["speaker"], "Separate audio tracks",
                     "Adds system audio and the microphone as tracks of their own, next to the mix, for editing.")
        kit.Switch(r.right, cfg.get("separate_tracks"), lambda v: app.set_option("separate_tracks", v),
                   state_text=True).pack(side="right")
        r = self.row(G["history"], "Audio delay", "Only if voice and picture drift apart. A positive value plays the "
                     "audio later.")
        Stepper(r.right, int(cfg.get("audio_offset_ms", 0)), -500, 500, 10,
                lambda v: "0 ms" if v == 0 else f"{v:+d} ms".replace("-", "−"),
                lambda v: app.set_option("audio_offset_ms", v)).pack(side="right")

        # -- appearance
        self.section("appearance", "Appearance")
        r = self.row(G["theme"], "App theme", "System follows Windows. The recording bar and area picker stay dark.")
        kit.Segmented(r.right, THEME_OPTS, cfg.get("theme", "system"), app.set_theme).pack(side="right")

        # -- keyboard shortcuts
        self.section("shortcuts", "Keyboard shortcuts")
        self.keys_card = ShortcutList(body, self._shortcut_rows())
        self.keys_card.pack(fill="x", pady=(0, px(4)))

        # -- about
        self.section("about", "About")
        card = Card(body, padx=16, pady=14)
        card.pack(fill="x", pady=(0, px(4)))
        f = card.inner
        self._icon = ImageTk.PhotoImage(kit.icon_image(px(44)), master=self)
        tk.Label(f, image=self._icon, bg=card.fill).pack(side="left", padx=(0, px(14)))
        right = tk.Frame(f, bg=card.fill)
        right.pack(side="right")
        kit.Button(right, text="GitHub", icon=G["link"], kind="standard", height=32, icon_font=F.icon_s,
                   command=lambda: webbrowser.open(HOMEPAGE), tip="Source code, issues and help").pack(side="right")
        kit.Button(right, text="Get updates", icon=G["download"], kind="standard", height=32, icon_font=F.icon_s,
                   command=lambda: webbrowser.open(HOMEPAGE + "/releases/latest"),
                   tip="Download the newest version").pack(side="right", padx=(0, px(8)))
        texts = tk.Frame(f, bg=card.fill)
        texts.pack(side="left", fill="x", expand=True)
        tk.Label(texts, text=APP_NAME, font=F.section, fg=T["text"], bg=card.fill, anchor="w").pack(fill="x")
        tk.Label(texts, text=f"Version {__version__}  ·  Free and open source (MIT License)", font=F.caption,
                 fg=T["sub"], bg=card.fill, anchor="w").pack(fill="x")
        self.ffmpeg_row = self.row(G["film"], "FFmpeg", "")
        self._ffmpeg_buttons()
        r = self.row(G["log"], "Log file", "What SnipRec did, step by step. Useful when something goes wrong.")
        kit.Button(r.right, text="Open", kind="standard", height=32, command=app.open_log).pack(side="right")

    # -- helpers
    def section(self, key, title):
        lbl = tk.Label(self.body, text=title, font=kit.F.strong, fg=T["text"], bg=T["bg"], anchor="w")
        lbl.pack(fill="x", pady=(px(22) if self.sections else px(14), px(8)))
        self.sections[key] = lbl

    def row(self, icon, title, desc):
        r = Row(self.body, icon, title, desc)
        r.pack(fill="x", pady=(0, px(4)))
        return r

    def open(self, section):
        w = self.sections.get(section)
        if w is not None:
            self.after(30, lambda: self.scroll.scroll_to(w))

    def scroll_pos(self) -> float:
        return self.scroll.canvas.yview()[0]

    def set_scroll_pos(self, frac):
        self.after(30, lambda: self.scroll.canvas.yview_moveto(frac))

    def close(self):
        self.hotkey_field.cancel()

    def _folder_text(self):
        return short_path(self.app.cfg["folder"])

    def _change_folder(self):
        cur = self.app.cfg["folder"]
        d = filedialog.askdirectory(parent=self.winfo_toplevel(), title="Save recordings to",
                                    initialdir=cur if os.path.isdir(cur) else os.path.expanduser("~"))
        if d:
            self.app.set_folder(os.path.normpath(d))
            self.folder_row.base_desc = self._folder_text()
            self.folder_row.set_desc(self.folder_row.base_desc)

    def _hotkey_capture(self, on):
        if on:
            self.hotkey_row.set_desc("Press the new shortcut, for example Ctrl+Shift+R. Esc cancels.", T["accent"])
        else:
            self.hotkey_row.set_desc(self.hotkey_row.base_desc)

    def _hotkey_result(self, text, err):
        r = self.hotkey_row
        if err:
            r.set_desc(err, T["warn"], revert_after=6)
        else:
            r.set_desc(f"Saved: {winapi.pretty_hotkey(text)} now starts and stops recording.", T["good"],
                       revert_after=4)
        self.keys_card.set_rows(self._shortcut_rows())

    def _shortcut_rows(self):
        hk = winapi.pretty_hotkey(self.app.cfg["hotkey"]).split("+")
        return [("Start or stop a recording, from any app", hk),
                ("New recording", ["Ctrl", "N"]),
                ("Settings", ["Ctrl", ","]),
                ("Open the recordings folder", ["Ctrl", "O"]),
                ("While choosing: record the whole screen", ["Enter"]),
                ("While choosing: Area, Window or Full screen", ["1", "2", "3"]),
                ("While choosing: cancel", ["Esc"])]

    def _encoder_options(self):
        encs = self.app.encoders
        opts = [("auto", ENCODER_NAMES["auto"])]
        if encs is None:
            return opts + [(None, "Checking your graphics card…")]
        return opts + [(e, ENCODER_NAMES.get(e, e)) for e in encs]

    def _mic_options(self):
        if self._mics is None:
            try:
                self._mics = wasapi.list_devices(wasapi.E_CAPTURE)
            except Exception:
                self._mics = []
        return [("", "Windows default")] + list(self._mics)

    def _ffmpeg_buttons(self):
        r, app = self.ffmpeg_row, self.app
        for w in r.right.winfo_children():
            w.destroy()
        if app.ffmpeg:
            v = app.ffmpeg_version
            r.base_desc = (f"Version {v}  ·  " if v else "") + short_path(app.ffmpeg)
            kit.Button(r.right, text="Change…", kind="standard", height=32, command=app.choose_ffmpeg).pack(side="right")
        else:
            r.base_desc = "Not found. SnipRec records with FFmpeg 8 or newer."
            kit.Button(r.right, text="Choose…", kind="standard", height=32, command=app.choose_ffmpeg).pack(side="right")
            kit.Button(r.right, text="Install", kind="primary", height=32, command=app.install_ffmpeg).pack(
                side="right", padx=(0, px(6)))
        r.set_desc(r.base_desc)

    def refresh_ffmpeg(self):
        self._ffmpeg_buttons()
