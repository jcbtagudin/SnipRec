"""SnipRec window, region picker, countdown and recording toolbar (Tkinter, no other UI toolkit).

Flow: New recording -> the main window hides -> freeze-frame overlay on every display (drag an
area, click a window, Enter = whole display) -> 3-2-1 countdown -> recording toolbar with timer,
pause/resume, stop and discard. Everything SnipRec draws on screen while recording is hidden
from capture, so it never shows up in the video.
"""
from __future__ import annotations

import base64
import glob
import os
import queue
import subprocess
import threading
import time
import traceback
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME, __version__, engine, settings, wasapi, winapi

try:
    from PIL import Image, ImageDraw, ImageEnhance, ImageTk
except Exception:  # Pillow is optional: without it the picker dims the live screen instead of freezing it
    Image = None
try:
    import mss
except Exception:
    mss = None

# ------------------------------------------------------------------ look
BG = "#1c1c1c"
CARD = "#272727"
CARD_HI = "#333333"
CARD_LO = "#202020"
SEG_ON = "#454545"
BORDER = "#363636"
TEXT = "#f4f4f4"
SUB = "#a1a1a1"
DIM = "#6a6a6a"
REC = "#ef4444"
REC_HI = "#f26b6b"
REC_LO = "#d63a3a"
ACCENT = "#4f8cff"
AMBER = "#f5a524"
GOOD = "#3ecf6e"

IC = {"play": "", "pause": "", "stop": "", "delete": "", "folder": "",
      "settings": "", "copy": "", "close": "", "check": "", "video": ""}

S = 1.0  # UI scale (physical pixels per 96-dpi pixel), set when the window is created
F = None  # fonts


def px(v: float) -> int:
    return int(round(v * S))


class Fonts:
    def __init__(self, root):
        fams = set(tkfont.families(root))

        def pick(*names):
            return next((n for n in names if n in fams), "TkDefaultFont")

        ui = pick("Segoe UI Variable Text", "Segoe UI")
        disp = pick("Segoe UI Variable Display", "Segoe UI")
        icon = pick("Segoe Fluent Icons", "Segoe MDL2 Assets")
        self.has_icons = icon != "TkDefaultFont"
        self.body = tkfont.Font(root, family=ui, size=10)
        self.small = tkfont.Font(root, family=ui, size=9)
        self.bold = tkfont.Font(root, family=ui, size=10, weight="bold")
        self.title = tkfont.Font(root, family=disp, size=14, weight="bold")
        self.timer = tkfont.Font(root, family=disp, size=12, weight="bold")
        self.count = tkfont.Font(root, family=disp, size=60, weight="bold")
        self.icon = tkfont.Font(root, family=icon, size=11)
        self.icon_small = tkfont.Font(root, family=icon, size=10)


def rrect(c: tk.Canvas, x0, y0, x1, y1, r, **kw):
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
           x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return c.create_polygon(pts, smooth=True, splinesteps=16, **kw)


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def icon_image(size: int):
    """SnipRec's icon, a red record dot on a dark rounded square. Drawn 4x larger and scaled down so
    the small sizes stay smooth; also used by build_exe.py for the .exe icon."""
    big = size * 4
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, big - 1, big - 1), radius=max(8, big // 5), fill=(32, 32, 32, 255))
    m = big * 0.24
    d.ellipse((m, m, big - 1 - m, big - 1 - m), fill=(239, 68, 68, 255))
    return im.resize((size, size), Image.LANCZOS)


# ------------------------------------------------------------------ widgets
class Tooltip:
    def __init__(self, widget, text):
        self.w, self.text, self.tip, self.job = widget, text, None, None
        widget.bind("<Enter>", self._arm, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _arm(self, _e=None):
        self.job = self.w.after(500, self._show)

    def _show(self):
        if self.tip or not self.w.winfo_exists():
            return
        self.tip = tk.Toplevel(self.w)
        self.tip.title(f"{APP_NAME} tooltip")
        self.tip.overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=self.text, bg="#0f0f0f", fg=TEXT, font=F.small, padx=px(8), pady=px(4)).pack()
        x = self.w.winfo_rootx() + self.w.winfo_width() // 2
        y = self.w.winfo_rooty() + self.w.winfo_height() + px(6)
        self.tip.update_idletasks()
        self.tip.geometry(f"+{x - self.tip.winfo_reqwidth() // 2}+{y}")
        try:
            winapi.exclude_from_capture(winapi.tk_hwnd(self.tip))
        except Exception:
            pass

    def _hide(self, _e=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


class Button(tk.Canvas):
    """Rounded button. kind: primary | normal | ghost | danger."""
    STYLES = {
        "primary": (REC, REC_HI, REC_LO, "#ffffff"),
        "normal": (CARD_HI, "#3d3d3d", "#2d2d2d", TEXT),
        "ghost": (None, CARD_HI, "#2d2d2d", TEXT),
        "danger": (None, "#4a2323", "#3a1a1a", REC_HI),
    }

    def __init__(self, master, text="", icon=None, command=None, kind="normal", height=34, width=None,
                 radius=8, font=None, icon_font=None, tip=None, fg=None):
        bg = master.cget("bg")
        super().__init__(master, height=px(height), highlightthickness=0, bd=0, bg=bg, cursor="hand2", takefocus=0)
        self.text, self.icon, self.command, self.kind, self.fg = text, icon, command, kind, fg
        self.font, self.icon_font = font or F.body, icon_font or F.icon
        self.radius, self.fixed_w = px(radius), (px(width) if width else None)
        self.hover = self.pressed = False
        self.enabled = True
        self._resize()
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)
        self._size = None
        self.bind("<Configure>", self._on_configure)
        if tip:
            Tooltip(self, tip)

    def _on_configure(self, e):
        self._size = (e.width, e.height)
        self.draw()

    def _icon_w(self):
        if not self.icon:
            return 0
        return px(12) if self.icon == "recdot" else self.icon_font.measure(self.icon)

    def _resize(self):
        gap = px(8) if self.icon and self.text else 0
        w = self._icon_w() + gap + (self.font.measure(self.text) if self.text else 0)
        self.configure(width=self.fixed_w or (w + 2 * px(16 if self.text else 9)))

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.draw()

    def _release(self, e):
        fire = self.pressed and self.hover and self.enabled
        self._set(pressed=False)
        if fire and self.command:
            self.command()

    def restyle(self, text=None, icon=None, kind=None, fg=None, enabled=None):
        if text is not None:
            self.text = text
        if icon is not None:
            self.icon = icon
        if kind is not None:
            self.kind = kind
        if fg is not None:
            self.fg = fg
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        self._resize()
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self._size or (int(self["width"]), int(self["height"]))
        base, hov, prs, fg = self.STYLES[self.kind]
        fg = self.fg or fg
        fill = base
        if self.enabled and self.pressed and prs:
            fill = prs
        elif self.enabled and self.hover and hov:
            fill = hov
        if not self.enabled:
            fg = DIM
        if fill:
            rrect(self, 0, 0, w - 1, h - 1, self.radius, fill=fill, outline=fill)
        gap = px(8) if self.icon and self.text else 0
        iw = self._icon_w()
        tw = self.font.measure(self.text) if self.text else 0
        x = (w - (iw + gap + tw)) / 2
        cy = h / 2
        if self.icon == "recdot":
            r = px(6)
            dot = "#ffffff" if self.kind == "primary" else REC
            self.create_oval(x, cy - r, x + 2 * r, cy + r, fill=dot, outline=dot)
        elif self.icon:
            self.create_text(x + iw / 2, cy, text=self.icon, font=self.icon_font, fill=fg)
        if self.text:
            self.create_text(x + iw + gap, cy, text=self.text, font=self.font, fill=fg, anchor="w")


class Segmented(tk.Canvas):
    def __init__(self, master, options, value, command, height=30):
        bg = master.cget("bg")
        super().__init__(master, height=px(height), highlightthickness=0, bd=0, bg=bg, cursor="hand2")
        self.options, self.value, self.command, self.hover_i = options, value, command, -1
        self.seg_w = [max(px(48), F.body.measure(lbl) + px(22)) for _, lbl in options]
        self.configure(width=sum(self.seg_w) + px(6))
        self.bind("<Motion>", lambda e: self._hover(self._index_at(e.x)))
        self.bind("<Leave>", lambda e: self._hover(-1))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Configure>", lambda e: self.draw())

    def _index_at(self, x):
        cx = px(3)
        for i, w in enumerate(self.seg_w):
            if cx <= x < cx + w:
                return i
            cx += w
        return -1

    def _hover(self, i):
        if i != self.hover_i:
            self.hover_i = i
            self.draw()

    def _click(self, e):
        i = self._index_at(e.x)
        if i >= 0 and self.options[i][0] != self.value:
            self.value = self.options[i][0]
            self.draw()
            self.command(self.value)

    def set(self, value):
        self.value = value
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = int(self["width"]), int(self["height"])
        rrect(self, 0, 0, w - 1, h - 1, px(8), fill=CARD_LO, outline=BORDER)
        cx = px(3)
        for i, ((val, lbl), sw) in enumerate(zip(self.options, self.seg_w)):
            on = val == self.value
            if on:
                rrect(self, cx, px(3), cx + sw - 1, h - px(3) - 1, px(6), fill=SEG_ON, outline=SEG_ON)
            elif i == self.hover_i:
                rrect(self, cx, px(3), cx + sw - 1, h - px(3) - 1, px(6), fill=CARD_HI, outline=CARD_HI)
            self.create_text(cx + sw / 2, h / 2, text=lbl, font=F.body,
                             fill=TEXT if on or i == self.hover_i else SUB)
            cx += sw


class Toggle(tk.Frame):
    def __init__(self, master, text, value, command, tip=None):
        bg = master.cget("bg")
        super().__init__(master, bg=bg, cursor="hand2")
        self.value, self.command = bool(value), command
        self.c = tk.Canvas(self, width=px(38), height=px(20), bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.c.pack(side="left")
        self.l = tk.Label(self, text=text, bg=bg, fg=TEXT, font=F.body, cursor="hand2")
        self.l.pack(side="left", padx=(px(9), 0))
        for wdg in (self, self.c, self.l):
            wdg.bind("<ButtonRelease-1>", self._flip)
        if tip:
            Tooltip(self.l, tip)
        self.draw()

    def draw(self):
        c, w, h = self.c, px(38), px(20)
        c.delete("all")
        if self.value:
            rrect(c, 0, 0, w - 1, h - 1, h / 2, fill=ACCENT, outline=ACCENT)
            c.create_oval(w - h + px(4), px(4), w - px(4), h - px(4), fill="#ffffff", outline="#ffffff")
        else:
            rrect(c, 0, 0, w - 1, h - 1, h / 2, fill=self.cget("bg"), outline=SUB)
            c.create_oval(px(5), px(5), h - px(5), h - px(5), fill=SUB, outline=SUB)

    def _flip(self, _e=None):
        self.value = not self.value
        self.draw()
        self.command(self.value)


class Card(tk.Frame):
    """Rounded panel; put widgets in `.inner`."""

    def __init__(self, master, pad=14, radius=10):
        bg = master.cget("bg")
        super().__init__(master, bg=bg)
        self.radius = px(radius)
        self.bgc = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bgc.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner = tk.Frame(self, bg=CARD)
        self.inner.pack(fill="both", expand=True, padx=px(pad), pady=px(pad))
        self.bind("<Configure>", self._redraw)

    def _redraw(self, e):
        self.bgc.delete("all")
        rrect(self.bgc, 0, 0, e.width - 1, e.height - 1, self.radius, fill=CARD, outline=BORDER)


def dark_ttk(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=BG, foreground=TEXT, fieldbackground=CARD_LO, bordercolor=BORDER,
                 lightcolor=BORDER, darkcolor=BORDER, troughcolor=CARD_LO, arrowcolor=TEXT, font=F.body)
    st.configure("TCombobox", fieldbackground=CARD_LO, background=CARD_HI, foreground=TEXT, padding=px(4))
    st.map("TCombobox", fieldbackground=[("readonly", CARD_LO)], foreground=[("readonly", TEXT)],
           selectbackground=[("readonly", CARD_LO)], selectforeground=[("readonly", TEXT)])
    st.configure("TEntry", fieldbackground=CARD_LO, foreground=TEXT, insertcolor=TEXT, padding=px(4))
    st.configure("TSpinbox", fieldbackground=CARD_LO, foreground=TEXT, insertcolor=TEXT, arrowcolor=TEXT,
                 background=CARD_HI, padding=px(4))
    root.option_add("*TCombobox*Listbox.background", CARD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", SEG_ON)
    root.option_add("*TCombobox*Listbox.selectForeground", TEXT)
    root.option_add("*TCombobox*Listbox.font", F.body)


def overlay_window(root, color=CARD, alpha=None) -> tk.Toplevel:
    """Borderless always-on-top window; call show_overlay() once its contents and position are set."""
    top = tk.Toplevel(root)
    top.withdraw()
    top.title(f"{APP_NAME} overlay")  # not "SnipRec": that title marks the main window (single instance)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.configure(bg=color)
    if alpha is not None:
        top.attributes("-alpha", alpha)
    return top


def show_overlay(top: tk.Toplevel, click_through=False, rounded=False) -> int:
    """Map the window, then make it hidden from screen capture and non-activating.

    Tk only creates the real top-level (wrapper) HWND when a window is first mapped, so these
    Win32 tweaks must come after deiconify()."""
    top.deiconify()
    top.update_idletasks()
    hwnd = int(top.wm_frame(), 16)
    if not os.environ.get("SNIPREC_SHOW_OVERLAYS_IN_CAPTURE"):  # test hook: allows screenshots of the HUD
        winapi.exclude_from_capture(hwnd)
    winapi.make_tool_window(hwnd, no_activate=True)
    if rounded:
        winapi.style_window(hwnd, dark=True, corners=2)
        winapi.set_border_color(hwnd, 0x3A3A3A)
    if click_through:
        winapi.make_click_through(hwnd)
    return hwnd


# ------------------------------------------------------------------ region picker
class RegionPicker:
    """Freeze-frame overlay on every display: drag an area, click a window, Enter/F = whole display."""

    def __init__(self, app, on_done, on_cancel):
        self.app, self.on_done, self.on_cancel = app, on_done, on_cancel
        self.mons = winapi.enum_monitors()
        self.wins = [w for w in winapi.list_windows()]
        self.views, self.done = [], False
        self.press = None  # (monitor index, abs x, abs y)
        self.dragging = False
        self.cur = None  # current rect (abs) shown
        self._pending = None
        shots = self._grab()
        for i, m in enumerate(self.mons):
            self.views.append(self._make_view(i, m, shots[i] if shots else None))
        x, y = winapi.cursor_pos()
        self._focus_monitor_at(x, y)
        self._hover(x, y)

    # -- screenshots
    def _grab(self):
        if Image is None:
            return None
        imgs = []
        try:
            if mss is not None:
                with mss.mss() as sct:
                    for m in self.mons:
                        s = sct.grab({"left": m.left, "top": m.top, "width": m.width, "height": m.height})
                        imgs.append(Image.frombytes("RGB", s.size, s.bgra, "raw", "BGRX"))
            else:
                from PIL import ImageGrab
                for m in self.mons:
                    imgs.append(ImageGrab.grab(bbox=(m.left, m.top, m.right, m.bottom), all_screens=True))
            return imgs
        except Exception as e:
            engine.log(f"screenshot for picker failed: {e!r}")
            return None

    def _make_view(self, i, m, shot):
        top = tk.Toplevel(self.app.root)
        top.withdraw()
        top.title(f"{APP_NAME} area picker")
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.geometry(f"{m.width}x{m.height}+{m.left}+{m.top}")
        c = tk.Canvas(top, width=m.width, height=m.height, highlightthickness=0, bd=0, bg="#000000",
                      cursor="crosshair")
        c.pack()
        v = {"top": top, "c": c, "m": m, "bright": None, "dim": None, "sel": None}
        if shot is not None:
            v["dim"] = ImageTk.PhotoImage(ImageEnhance.Brightness(shot).enhance(0.45), master=top)
            v["bright"] = ImageTk.PhotoImage(shot, master=top)
            v["sel"] = tk.PhotoImage(master=top)
            c.create_image(0, 0, image=v["dim"], anchor="nw")
            c.create_image(0, 0, image=v["sel"], anchor="nw", tags="selimg", state="hidden")
        else:
            top.attributes("-alpha", 0.45)  # no Pillow: dim the live screen
        c.create_rectangle(0, 0, 0, 0, outline="#ffffff", width=max(1, px(1.5)), tags="selbox", state="hidden")
        c.create_rectangle(0, 0, 0, 0, fill="#0f0f0f", outline="#0f0f0f", tags=("label", "labelbg"), state="hidden")
        c.create_text(0, 0, text="", fill=TEXT, font=F.small, tags=("label", "labeltext"), state="hidden")
        hint = ("Drag to record an area   ·   Click a window   ·   Enter: whole screen   ·   Esc: cancel")
        tw = F.body.measure(hint) + px(36)
        hx0, hy0 = (m.width - tw) // 2, px(18)
        rrect(c, hx0, hy0, hx0 + tw, hy0 + px(40), px(10), fill="#111111", outline="#3a3a3a", tags="hint")
        c.create_text(m.width // 2, hy0 + px(20), text=hint, fill=TEXT, font=F.body, tags="hint")
        c.bind("<Motion>", lambda e, i=i: self._on_motion(i, e))
        c.bind("<ButtonPress-1>", lambda e, i=i: self._on_press(i, e))
        c.bind("<B1-Motion>", lambda e, i=i: self._on_drag(i, e))
        c.bind("<ButtonRelease-1>", lambda e, i=i: self._on_release(i, e))
        c.bind("<ButtonPress-3>", lambda e: self.cancel())
        for seq in ("<Escape>",):
            top.bind(seq, lambda e: self.cancel())
        for seq in ("<Return>", "<KP_Enter>", "<f>", "<F>"):
            top.bind(seq, lambda e: self._full_screen())
        top.deiconify()
        top.update_idletasks()
        return v

    def _focus_monitor_at(self, x, y):
        m = winapi.monitor_at(self.mons, x, y)
        v = self.views[self.mons.index(m)]
        try:
            winapi.force_foreground(winapi.tk_hwnd(v["top"]))
        except Exception:
            pass
        v["top"].focus_force()

    # -- geometry helpers
    def _abs(self, i, e):
        m = self.mons[i]
        return m.left + e.x, m.top + e.y

    def _window_at(self, x, y):
        return next((w for w in self.wins if w.contains(x, y)), None)

    def _window_rect_at(self, x, y):
        m = winapi.monitor_at(self.mons, x, y)
        w = self._window_at(x, y)
        if w:
            l, t = max(w.left, m.left), max(w.top, m.top)
            r, b = min(w.right, m.right), min(w.bottom, m.bottom)
            if r - l > 20 and b - t > 20:
                return (l, t, r - l, b - t), m
        return m.rect, m

    # -- events
    def _on_motion(self, i, e):
        if self.press is None:
            self._schedule(self._hover, *self._abs(i, e))

    def _hover(self, x, y):
        rect, m = self._window_rect_at(x, y)
        self._show(rect, m, hover=True)

    def _on_press(self, i, e):
        x, y = self._abs(i, e)
        self.press = (i, x, y)
        self.dragging = False

    def _on_drag(self, i, e):
        if self.press is None:
            return
        pi, x0, y0 = self.press
        x, y = self._abs(pi, e) if pi == i else self._abs(i, e)
        if not self.dragging and abs(x - x0) + abs(y - y0) < px(5):
            return
        self.dragging = True
        self._schedule(self._drag_to, x, y)

    def _drag_rect(self, x, y):
        pi, x0, y0 = self.press
        m = self.mons[pi]
        x = min(max(x, m.left), m.right)
        y = min(max(y, m.top), m.bottom)
        l, t, r, b = min(x0, x), min(y0, y), max(x0, x), max(y0, y)
        return (l, t, r - l, b - t), m

    def _drag_to(self, x, y):
        if self.press is not None:
            self._show(*self._drag_rect(x, y), hover=False)

    def _on_release(self, i, e):
        if self.press is None:
            return
        pi, x0, y0 = self.press
        if self.dragging:
            rect, m = self._drag_rect(*self._abs(i, e))
            self.press = None
            if rect[2] >= 8 and rect[3] >= 8:
                return self._finish(rect, m)
        self.press = None
        self._finish(*self._window_rect_at(x0, y0))

    def _full_screen(self):
        x, y = winapi.cursor_pos()
        m = winapi.monitor_at(self.mons, x, y)
        self._finish(m.rect, m)

    def _schedule(self, fn, *args):
        """Coalesce fast mouse moves into one redraw every ~8 ms."""
        first = self._pending is None
        self._pending = (fn, args)
        if first:
            self.app.root.after(8, self._flush)

    def _flush(self):
        if self._pending and not self.done:
            fn, args = self._pending
            self._pending = None
            fn(*args)
        else:
            self._pending = None

    # -- drawing
    def _show(self, rect, m, hover):
        self.cur = (rect, m)
        for v in self.views:
            c = v["c"]
            if v["m"] is not m:
                for tag in ("selimg", "selbox", "label"):
                    c.itemconfigure(tag, state="hidden")
                c.itemconfigure("hint", state="hidden")
                continue
            c.itemconfigure("hint", state="normal")
            x, y, w, h = rect
            lx, ly = x - m.left, y - m.top
            if v["sel"] is not None and w > 0 and h > 0:
                v["sel"].tk.call(str(v["sel"]), "copy", str(v["bright"]), "-from", lx, ly, lx + w, ly + h,
                                 "-to", 0, 0, "-shrink")
                c.coords("selimg", lx, ly)
                c.itemconfigure("selimg", state="normal")
            c.coords("selbox", lx, ly, lx + w, ly + h)
            c.itemconfigure("selbox", state="normal", outline=ACCENT if hover else "#ffffff")
            label = f"{w} × {h}" + ("   ·   click to record this" if hover else "")
            c.itemconfigure("labeltext", text=label)
            tw, th, gap = F.small.measure(label) + px(16), px(24), px(6)
            bx = min(max(lx, 0), m.width - tw)
            if ly - th - gap >= px(66):
                by = ly - th - gap  # above the area
            elif ly + h + gap + th <= m.height:
                by = ly + h + gap  # below it
            else:
                by = ly + h - th - gap  # inside, at the bottom
            c.coords("labelbg", bx, by, bx + tw, by + th)
            c.coords("labeltext", bx + tw / 2, by + th / 2)
            c.itemconfigure("label", state="normal")
            c.tag_raise("label")
            c.tag_raise("hint")

    def _finish(self, rect, m):
        if self.done:
            return
        self.done = True
        self._close()
        target = self._target_for(rect)  # the app being recorded gets keyboard focus back
        self.on_done(rect, m, target.hwnd if target else None)

    def _target_for(self, rect):
        """The window you were working in when it shows inside the area, else the one in its middle."""
        x, y, w, h = rect
        center = self._window_at(x + w // 2, y + h // 2)
        prev = self.app.prev_foreground
        if prev and (center is None or center.hwnd != prev):
            for fy in (0.25, 0.5, 0.75):
                for fx in (0.25, 0.5, 0.75):
                    win = self._window_at(x + int(w * fx), y + int(h * fy))
                    if win and win.hwnd == prev:
                        return win
        return center

    def cancel(self):
        if self.done:
            return
        self.done = True
        self._close()
        self.on_cancel()

    def _close(self):
        for v in self.views:
            try:
                v["top"].destroy()
            except tk.TclError:
                pass
        self.views = []


# ------------------------------------------------------------------ recording overlays
class Countdown:
    def __init__(self, root, rect, mon):
        size = px(150)
        self.top = overlay_window(root, color=CARD, alpha=0.96)
        x, y, w, h = rect
        cx = min(max(x + w // 2 - size // 2, mon.left), mon.right - size)
        cy = min(max(y + h // 2 - size // 2, mon.top), mon.bottom - size)
        self.top.geometry(f"{size}x{size}+{cx}+{cy}")
        self.c = tk.Canvas(self.top, width=size, height=size, bg=CARD, highlightthickness=0, bd=0)
        self.c.pack()
        self.txt = self.c.create_text(size / 2, size / 2 - px(6), text="", font=F.count, fill=TEXT)
        self.sub = self.c.create_text(size / 2, size - px(22), text="Stop to cancel", font=F.small, fill=SUB)
        show_overlay(self.top, click_through=True, rounded=True)

    def show(self, text):
        self.c.itemconfigure(self.txt, text=text)

    def close(self):
        try:
            self.top.destroy()
        except tk.TclError:
            pass


class RegionBorder:
    """Thin frame drawn just outside the recorded area (inside where the area touches the display edge)."""

    def __init__(self, root, rect, mon, color=REC):
        t = max(2, px(2))
        x, y, w, h = rect
        strips = []
        top_y = y - t if y - t >= mon.top else y
        bot_y = y + h if y + h + t <= mon.bottom else y + h - t
        left_x = x - t if x - t >= mon.left else x
        right_x = x + w if x + w + t <= mon.right else x + w - t
        strips.append((left_x, top_y, right_x + t - left_x, t))  # top
        strips.append((left_x, bot_y, right_x + t - left_x, t))  # bottom
        strips.append((left_x, top_y, t, bot_y + t - top_y))  # left
        strips.append((right_x, top_y, t, bot_y + t - top_y))  # right
        self.tops = []
        for sx, sy, sw, sh in strips:
            top = overlay_window(root, color=color, alpha=0.95)
            top.geometry(f"{max(1, sw)}x{max(1, sh)}+{sx}+{sy}")
            show_overlay(top, click_through=True)
            self.tops.append(top)

    def set_color(self, color):
        for t in self.tops:
            t.configure(bg=color)

    def close(self):
        for t in self.tops:
            try:
                t.destroy()
            except tk.TclError:
                pass
        self.tops = []


class Hud:
    """Recording toolbar: status dot, timer, pause/resume, stop, discard. Drag it by the timer."""

    def __init__(self, session, rect, mon):
        self.s = session
        root = session.app.root
        self.top = overlay_window(root, color=CARD)
        f = tk.Frame(self.top, bg=CARD, padx=px(8), pady=px(6))
        f.pack()
        self.dot = tk.Canvas(f, width=px(14), height=px(14), bg=CARD, highlightthickness=0, bd=0, cursor="fleur")
        self.dot.pack(side="left", padx=(px(4), px(6)))
        self.time = tk.Label(f, text="0:00", bg=CARD, fg=TEXT, font=F.timer, width=8, anchor="w", cursor="fleur")
        self.time.pack(side="left")
        self.pause = Button(f, icon=IC["pause"], kind="ghost", height=34, width=36, command=session.toggle_pause)
        self.pause.pack(side="left", padx=(px(4), 0))
        self.stop = Button(f, icon=IC["stop"], kind="ghost", height=34, width=36, command=session.stop,
                           fg=REC_HI)
        self.stop.pack(side="left", padx=(px(2), 0))
        self.trash = Button(f, icon=IC["delete"], kind="ghost", height=34, width=36, command=self._discard_click)
        self.trash.pack(side="left", padx=(px(2), 0))
        self._discard_armed = None
        for wdg in (self.dot, self.time, f):
            wdg.bind("<ButtonPress-1>", self._grab)
            wdg.bind("<B1-Motion>", self._move)
        self.top.update_idletasks()
        W, H = self.top.winfo_reqwidth(), self.top.winfo_reqheight()
        x, y, w, h = rect
        hx = min(max(x + w // 2 - W // 2, mon.left + px(8)), mon.right - W - px(8))
        gap = px(12)
        if y - H - gap >= mon.top + px(4):
            hy = y - H - gap
        elif y + h + gap + H <= mon.bottom - px(4):
            hy = y + h + gap
        else:
            hy = y + gap  # inside the area: it is hidden from capture anyway
        self.top.geometry(f"+{hx}+{hy}")
        self.hwnd = show_overlay(self.top, rounded=True)
        self.state = None
        self.blink = True
        self.set_state("countdown")
        self._tick_blink()

    def _grab(self, e):
        self._off = (e.x_root - self.top.winfo_x(), e.y_root - self.top.winfo_y())

    def _move(self, e):
        self.top.geometry(f"+{e.x_root - self._off[0]}+{e.y_root - self._off[1]}")

    def _discard_click(self):
        if self._discard_armed and time.time() - self._discard_armed < 3:
            self.s.discard()
            return
        self._discard_armed = time.time()
        self.trash.restyle(kind="danger")
        self.time.configure(text="Discard?", fg=REC_HI)
        self.top.after(3000, self._disarm)

    def _disarm(self):
        if self._discard_armed and time.time() - self._discard_armed >= 2.9:
            self._discard_armed = None
            try:
                self.trash.restyle(kind="ghost")
                self.time.configure(fg=TEXT)
            except tk.TclError:
                pass

    def set_state(self, state):
        self.state = state
        busy = state in ("saving", "discarding")
        self.pause.restyle(icon=IC["play"] if state == "paused" else IC["pause"],
                          enabled=state in ("recording", "paused"))
        self.stop.restyle(enabled=not busy)
        self.trash.restyle(enabled=not busy)
        self._draw_dot()

    def set_text(self, text):
        if not self._discard_armed:
            self.time.configure(text=text)

    def _draw_dot(self):
        c = self.dot
        c.delete("all")
        color = {"recording": REC, "paused": AMBER, "saving": ACCENT, "discarding": DIM}.get(self.state, SUB)
        if self.state == "recording" and not self.blink:
            color = "#7a2a2a"
        r = px(6)
        c.create_oval(px(7) - r, px(7) - r, px(7) + r, px(7) + r, fill=color, outline=color)

    def _tick_blink(self):
        if not self.top.winfo_exists():
            return
        self.blink = not self.blink
        self._draw_dot()
        self.top.after(600, self._tick_blink)

    def close(self):
        try:
            self.top.destroy()
        except tk.TclError:
            pass


class Session:
    """One recording: drives the Recorder and the on-screen overlays."""

    def __init__(self, app, cfg: engine.RecordingConfig, countdown: bool):
        self.app, self.cfg = app, cfg
        self.rec = engine.Recorder(cfg, app.ffmpeg, app.ffprobe)
        self.warnings: list[str] = []
        self.finished = False
        self.started = False
        root = app.root
        self.border = RegionBorder(root, cfg.rect, cfg.monitor, color=SUB)
        self.hud = Hud(self, cfg.rect, cfg.monitor)
        self.cd = None
        # FFmpeg needs ~0.5 s for its first frame plus the warm-up before the kept part starts: begin
        # that far ahead of the end of the countdown ("1" normally, "2" for heavy 4K / high-fps loads).
        head = engine.warmup_frames(cfg) / cfg.fps
        self.start_at = max(1, min(3, round(0.5 + head)))
        if countdown:
            self.state = "countdown"
            self.rec.arm_audio()  # audio devices open while the countdown runs
            self.cd = Countdown(root, cfg.rect, cfg.monitor)
            self._count(3)
        else:
            self.state = "starting"
            self.hud.set_state("starting")
            self.hud.set_text("Starting")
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
        if n == self.start_at:
            self._start_rec()  # FFmpeg warms up during the last numbers; recording starts as they end
        if n > 1:
            self.app.root.after(1000, self._count, n - 1)

    # -- toolbar actions
    def toggle_pause(self):
        if self.state == "recording":
            self.rec.pause()
            self.state = "paused"
            self.hud.set_state("paused")
            self.border.set_color(AMBER)
        elif self.state == "paused":
            self.rec.resume()
            self.state = "resuming"
            self.hud.set_state("resuming")
            self.hud.set_text("Resuming")
            self.border.set_color(SUB)

    def stop(self):
        if self.finished or self.state in ("saving", "discarding"):
            return
        if self.state == "countdown" or (self.state == "starting" and not self.rec.segments):
            return self.discard()
        self.rec.stop()
        self.state = "saving"
        self.hud.set_state("saving")
        self.hud.set_text("Saving")
        self.border.close()
        if self.cd:
            self.cd.close()
            self.cd = None

    def discard(self):
        if self.finished or self.state in ("saving", "discarding"):
            return
        self.state = "discarding"
        self.hud.set_state("discarding")
        self.hud.set_text("Discarding")
        self.border.close()
        if self.cd:
            self.cd.close()
            self.cd = None
        self.rec.discard()

    def hotkey(self):
        if self.state == "countdown":
            self.discard()
        else:
            self.stop()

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
        if self.state in ("recording", "paused", "resuming") and not self.hud._discard_armed:
            if self.state == "recording" or self.state == "paused":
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
            self.app.on_session_end("Recording discarded.")
        elif kind == "error":
            self._end()
            msg = ev[1]
            if msg.startswith("Nothing was recorded"):
                self.app.on_session_end("Nothing was recorded - it was stopped before it started.")
            else:
                self.app.on_error(msg)

    def _went_live(self):
        if self.finished:
            return
        if self.cd:
            self.cd.close()
            self.cd = None
        if self.state in ("countdown", "starting", "resuming"):
            self.state = "recording"
            self.hud.set_state("recording")
            self.border.set_color(REC)

    def _end(self):
        self.finished = True
        if self.cd:
            self.cd.close()
        self.border.close()
        self.hud.close()


# ------------------------------------------------------------------ settings dialog
ENCODER_NAMES = {"auto": "Automatic (best available)", "h264_nvenc": "NVIDIA (NVENC)", "h264_amf": "AMD (AMF)",
                 "h264_qsv": "Intel (Quick Sync)", "libx264": "CPU (x264, slower)"}


class SettingsDialog:
    def __init__(self, app):
        self.app = app
        cfg = app.cfg
        self.top = top = tk.Toplevel(app.root)
        top.withdraw()
        top.title("SnipRec settings")
        top.configure(bg=BG)
        top.resizable(False, False)
        top.transient(app.root)
        body = tk.Frame(top, bg=BG, padx=px(18), pady=px(16))
        body.pack(fill="both", expand=True)
        row = 0

        def label(text, sub=None):
            nonlocal row
            tk.Label(body, text=text, bg=BG, fg=TEXT, font=F.body).grid(row=row, column=0, sticky="w", pady=(px(8), 0))
            if sub:
                tk.Label(body, text=sub, bg=BG, fg=SUB, font=F.small).grid(row=row + 1, column=0, columnspan=2,
                                                                         sticky="w")

        # save folder
        label("Save recordings to")
        self.folder = tk.StringVar(value=cfg["folder"])
        fr = tk.Frame(body, bg=BG)
        fr.grid(row=row + 1, column=0, columnspan=2, sticky="we", pady=(px(4), 0))
        ttk.Entry(fr, textvariable=self.folder, width=46).pack(side="left", fill="x", expand=True)
        Button(fr, text="Browse", height=30, command=self._browse).pack(side="left", padx=(px(8), 0))
        row += 2
        # hotkey
        label("Start / stop shortcut")
        self.hotkey = tk.StringVar(value=winapi.pretty_hotkey(cfg["hotkey"]))
        ttk.Entry(body, textvariable=self.hotkey, width=20).grid(row=row, column=1, sticky="e", pady=(px(8), 0))
        row += 1
        # microphone
        label("Microphone")
        self.mics = [("", "Default microphone")]
        try:
            self.mics += wasapi.list_devices(wasapi.E_CAPTURE)
        except Exception:
            pass
        names = [n for _, n in self.mics]
        cur = next((n for i, n in self.mics if i == cfg.get("mic_device")), names[0])
        self.mic = tk.StringVar(value=cur)
        ttk.Combobox(body, textvariable=self.mic, values=names, state="readonly", width=34).grid(
            row=row, column=1, sticky="e", pady=(px(8), 0))
        row += 1
        # encoder
        label("Video encoder")
        encs = ["auto"] + list(app.encoders or [])
        self.enc_values = encs
        self.enc = tk.StringVar(value=ENCODER_NAMES.get(cfg.get("encoder", "auto"), ENCODER_NAMES["auto"]))
        ttk.Combobox(body, textvariable=self.enc, values=[ENCODER_NAMES.get(e, e) for e in encs],
                     state="readonly", width=34).grid(row=row, column=1, sticky="e", pady=(px(8), 0))
        row += 1
        # audio offset
        label("Audio delay (ms)", "Only if voice and picture drift apart; positive = audio later.")
        self.offset = tk.StringVar(value=str(cfg.get("audio_offset_ms", 0)))
        ttk.Spinbox(body, from_=-500, to=500, increment=5, textvariable=self.offset, width=8).grid(
            row=row, column=1, sticky="e", pady=(px(8), 0))
        row += 2
        # toggles
        self.sep = Toggle(body, "Separate mic and system audio tracks (for editing)", cfg.get("separate_tracks"),
                          lambda v: None, tip="Track 1 is the mix; tracks 2 and 3 are system audio and microphone")
        self.sep.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(14), 0))
        row += 1
        self.copy = Toggle(body, "Copy the video to the clipboard after saving", cfg.get("copy_after"),
                           lambda v: None)
        self.copy.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(10), 0))
        row += 1
        tk.Label(body, text=f"FFmpeg: {app.ffmpeg or 'not found'}", bg=BG, fg=DIM, font=F.small,
                 wraplength=px(430), justify="left").grid(row=row, column=0, columnspan=2, sticky="w",
                                                         pady=(px(16), 0))
        row += 1
        self.err = tk.Label(body, text="", bg=BG, fg=REC_HI, font=F.small)
        self.err.grid(row=row, column=0, columnspan=2, sticky="w", pady=(px(6), 0))
        row += 1
        btns = tk.Frame(body, bg=BG)
        btns.grid(row=row, column=0, columnspan=2, sticky="e", pady=(px(10), 0))
        Button(btns, text="Cancel", kind="normal", command=top.destroy).pack(side="right")
        Button(btns, text="Save", kind="primary", command=self._save).pack(side="right", padx=(0, px(8)))
        body.columnconfigure(0, weight=1)
        top.bind("<Escape>", lambda e: top.destroy())
        top.update_idletasks()
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        top.geometry(f"+{rx + px(20)}+{ry + px(40)}")
        top.deiconify()
        winapi.style_window(winapi.tk_hwnd(top))
        top.grab_set()
        top.focus_force()

    def _browse(self):
        d = filedialog.askdirectory(parent=self.top, initialdir=self.folder.get() or os.path.expanduser("~"))
        if d:
            self.folder.set(os.path.normpath(d))

    def _save(self):
        hk = self.hotkey.get().strip().lower().replace(" ", "")
        try:
            winapi.parse_hotkey(hk)
        except ValueError as e:
            self.err.configure(text=f"Shortcut: {e}")
            return
        try:
            offset = int(float(self.offset.get()))
        except ValueError:
            self.err.configure(text="Audio delay must be a number of milliseconds.")
            return
        cfg = self.app.cfg
        cfg["folder"] = self.folder.get().strip() or cfg["folder"]
        cfg["mic_device"] = next((i for i, n in self.mics if n == self.mic.get()), "")
        cfg["encoder"] = next((e for e in self.enc_values if ENCODER_NAMES.get(e, e) == self.enc.get()), "auto")
        cfg["audio_offset_ms"] = max(-2000, min(2000, offset))
        cfg["separate_tracks"] = self.sep.value
        cfg["copy_after"] = self.copy.value
        old_hk = cfg["hotkey"]
        cfg["hotkey"] = hk
        settings.save(cfg)
        if hk != old_hk:
            self.app.register_hotkey()
        self.app.refresh_labels()
        self.top.destroy()


# ------------------------------------------------------------------ main window
class App:
    def __init__(self):
        global S, F
        winapi.set_app_id("SnipRec.ScreenRecorder")
        self.root = root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = self._report_error  # pythonw has no console: log instead
        S = max(1.0, root.winfo_fpixels("1i") / 96.0)
        F = Fonts(root)
        dark_ttk(root)
        root.title(APP_NAME)
        root.configure(bg=BG)
        root.resizable(False, False)
        self._set_icon()
        self.cfg = settings.load()
        self.q: queue.Queue = queue.Queue()
        self.session: Session | None = None
        self.picker: RegionPicker | None = None
        self.prev_foreground = 0  # the app you were in when the picker opened (not SnipRec)
        self.hotkey: winapi.GlobalHotkey | None = None
        self.last: dict | None = None
        self.thumb_img = None
        self._enc_key = None
        self.monitors = winapi.enum_monitors()
        winapi.high_res_timer(True)

        self.ffmpeg, self.ffprobe = engine.find_ffmpeg(self.cfg.get("ffmpeg_path") or None)
        self.encoders = self._cached_encoders()
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.bind("<Control-n>", lambda e: self.new_recording())
        self._place_window()
        root.deiconify()
        winapi.style_window(winapi.tk_hwnd(root))
        self.register_hotkey()
        if not self.ffmpeg:
            root.after(200, self._ffmpeg_missing)
        elif self.encoders is None:
            threading.Thread(target=self._probe_encoders, daemon=True).start()
        threading.Thread(target=self._find_last_recording, daemon=True).start()
        root.after(100, self._poll)

    # -- setup helpers
    def _set_icon(self):
        if Image is None:
            return
        try:
            self._icons = [ImageTk.PhotoImage(icon_image(s), master=self.root) for s in (16, 24, 32, 48, 64, 256)]
            self.root.iconphoto(True, *self._icons)
        except Exception:
            pass

    def _place_window(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        pos = self.cfg.get("window_pos")
        mons = winapi.enum_monitors()
        if pos and any(m.contains(pos[0] + 40, pos[1] + 20) for m in mons):
            self.root.geometry(f"+{pos[0]}+{pos[1]}")
            return
        m = next((m for m in mons if m.primary), mons[0])
        self.root.geometry(f"+{m.left + (m.width - w) // 2}+{m.top + (m.height - h) // 3}")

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

    def _ffmpeg_missing(self):
        msg = ("SnipRec needs FFmpeg 8 or newer (it records with FFmpeg's Windows Graphics Capture filter).\n\n"
               "Install it from a terminal with:\n    winget install Gyan.FFmpeg\n\n"
               "then start SnipRec again. Or choose an ffmpeg.exe yourself now?")
        if messagebox.askyesno("FFmpeg not found", msg, parent=self.root):
            p = filedialog.askopenfilename(parent=self.root, title="Choose ffmpeg.exe",
                                           filetypes=[("ffmpeg.exe", "ffmpeg.exe"), ("Programs", "*.exe")])
            if p:
                ff, fp = engine.find_ffmpeg(p)
                if ff:
                    self.ffmpeg, self.ffprobe = ff, fp
                    self.cfg["ffmpeg_path"] = ff
                    settings.save(self.cfg)
                    self.encoders = self._cached_encoders()
                    if self.encoders is None:
                        threading.Thread(target=self._probe_encoders, daemon=True).start()
                    self.status("FFmpeg found.", GOOD)
                    return
                messagebox.showerror("FFmpeg", "That FFmpeg has no gfxcapture filter (it must be version 8 or newer).",
                                     parent=self.root)
        self.status("FFmpeg not found - install it with: winget install Gyan.FFmpeg", REC_HI)

    # -- layout
    def _build(self):
        root = self.root
        outer = tk.Frame(root, bg=BG, padx=px(16), pady=px(14))
        outer.pack(fill="both", expand=True)
        self.outer = outer

        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text=APP_NAME, bg=BG, fg=TEXT, font=F.title).pack(side="left")
        max_hz = max((m.hz for m in self.monitors), default=60)
        tk.Label(head, text=f"  up to {max_hz} fps", bg=BG, fg=SUB, font=F.small).pack(side="left", pady=(px(5), 0))
        Button(head, icon=IC["settings"], kind="ghost", height=32, width=34, command=self.open_settings,
               tip="Settings").pack(side="right")

        self.rec_btn = Button(outer, text="New recording", icon="recdot", kind="primary", height=46, radius=10,
                              font=F.bold, command=self.new_recording)
        self.rec_btn.pack(fill="x", pady=(px(12), px(4)))
        self.hint = tk.Label(outer, text="", bg=BG, fg=SUB, font=F.small)
        self.hint.pack()

        # video options
        card = Card(outer)
        card.pack(fill="x", pady=(px(12), 0))
        g = card.inner
        fps_opts = sorted({30, 60} | ({120} if max_hz >= 120 else set()) | {m.hz for m in self.monitors if m.hz > 60})
        if self.cfg["fps"] not in fps_opts:
            self.cfg["fps"] = min(fps_opts, key=lambda v: abs(v - self.cfg["fps"]))
        rows = [
            ("Frame rate", Segmented(g, [(v, str(v)) for v in fps_opts], self.cfg["fps"],
                                     lambda v: self._set("fps", v))),
            ("Quality", Segmented(g, [("High", "High"), ("Balanced", "Balanced"), ("Small", "Small file")],
                                  self.cfg["quality"], lambda v: self._set("quality", v))),
            ("Size", Segmented(g, [("Native", "Native"), ("1440p", "1440p"), ("1080p", "1080p"), ("720p", "720p")],
                               self.cfg["size"], lambda v: self._set("size", v))),
        ]
        for r, (name, wdg) in enumerate(rows):
            tk.Label(g, text=name, bg=CARD, fg=SUB, font=F.body).grid(row=r, column=0, sticky="w",
                                                                      pady=(0 if r == 0 else px(10), 0))
            wdg.grid(row=r, column=1, sticky="e", pady=(0 if r == 0 else px(10), 0))
        g.columnconfigure(0, weight=1)

        # capture options
        card2 = Card(outer)
        card2.pack(fill="x", pady=(px(10), 0))
        g2 = card2.inner
        toggles = [
            ("system_audio", "System audio", "Record what your PC plays"),
            ("mic", "Microphone", "Record your microphone (choose which one in Settings)"),
            ("cursor", "Mouse pointer", "Show the mouse pointer in the video"),
            ("countdown", "3-2-1 countdown", None),
        ]
        for i, (key, text, tip) in enumerate(toggles):
            t = Toggle(g2, text, self.cfg.get(key), lambda v, k=key: self._set(k, v), tip=tip)
            t.grid(row=i // 2, column=i % 2, sticky="w", pady=(0 if i < 2 else px(12), 0))
        g2.columnconfigure(0, weight=1)
        g2.columnconfigure(1, weight=1)

        # last recording
        self.last_card = Card(outer)
        g3 = self.last_card.inner
        self.thumb_blank = tk.PhotoImage(master=self.root, width=px(128), height=px(72))
        self.thumb = tk.Label(g3, image=self.thumb_blank, bg=CARD_LO, bd=0, cursor="hand2")
        self.thumb.grid(row=0, column=0, rowspan=3, sticky="nw", padx=(0, px(12)))
        self.thumb.bind("<ButtonRelease-1>", lambda e: self._open_last())
        self.last_name = tk.Label(g3, text="", bg=CARD, fg=TEXT, font=F.bold, anchor="w")
        self.last_name.grid(row=0, column=1, sticky="we")
        self.last_info = tk.Label(g3, text="", bg=CARD, fg=SUB, font=F.small, anchor="w")
        self.last_info.grid(row=1, column=1, sticky="we")
        bar = tk.Frame(g3, bg=CARD)
        bar.grid(row=2, column=1, sticky="w", pady=(px(6), 0))
        for icon, tip, fn in ((IC["play"], "Play", self._open_last), (IC["folder"], "Show in folder", self._reveal_last),
                              (IC["copy"], "Copy video (paste into Premiere, Explorer, chats)", self._copy_last),
                              (IC["delete"], "Move to Recycle Bin", self._delete_last)):
            Button(bar, icon=icon, kind="normal", height=30, width=36, command=fn, tip=tip,
                   icon_font=F.icon_small).pack(side="left", padx=(0, px(6)))
        g3.columnconfigure(1, weight=1)

        # footer
        self.footer = tk.Frame(outer, bg=BG)
        self.footer.pack(fill="x", pady=(px(12), 0))
        self.folder_lbl = tk.Label(self.footer, text="", bg=BG, fg=SUB, font=F.small, cursor="hand2")
        self.folder_lbl.pack(side="left")
        self.folder_lbl.bind("<ButtonRelease-1>", lambda e: self.open_folder())
        Tooltip(self.folder_lbl, "Open the recordings folder")
        tk.Label(self.footer, text=f"v{__version__}", bg=BG, fg=DIM, font=F.small).pack(side="right")
        self.status_lbl = tk.Label(outer, text="", bg=BG, fg=SUB, font=F.small, wraplength=px(420), justify="left")
        self.status_lbl.pack(fill="x", pady=(px(6), 0))

        outer.update_idletasks()
        root.minsize(px(450), 1)
        self.refresh_labels()

    def refresh_labels(self):
        hk = winapi.pretty_hotkey(self.cfg["hotkey"])
        ok = self.hotkey is None or self.hotkey.ok
        self.hint.configure(text=f"or press {hk} anywhere" if ok else f"{hk} is used by another app - change it in Settings",
                            fg=SUB if ok else AMBER)
        folder = self.cfg["folder"]
        short = folder.replace(os.path.expanduser("~"), "~")
        if len(short) > 46:
            short = "…" + short[-45:]
        self.folder_lbl.configure(text=f"Saving to {short}")

    def _set(self, key, value):
        self.cfg[key] = value
        settings.save(self.cfg)

    def status(self, text, color=SUB):
        self.status_lbl.configure(text=text, fg=color)

    def _report_error(self, exc, val, tb):
        engine.log("UI error:\n" + "".join(traceback.format_exception(exc, val, tb)).rstrip())
        try:
            self.status(f"Something went wrong: {val}", REC_HI)
        except Exception:
            pass

    # -- hotkey & polling
    def register_hotkey(self):
        if self.hotkey:
            self.hotkey.stop()
        try:
            self.hotkey = winapi.GlobalHotkey(self.cfg["hotkey"], lambda: self.q.put(("hotkey",)))
            self.hotkey.start()
            self.hotkey.ready.wait(2)
        except ValueError:
            self.hotkey = None
        if hasattr(self, "hint"):
            self.refresh_labels()

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "hotkey":
                    self._on_hotkey()
                elif msg[0] == "encoders":
                    self.encoders = msg[1]
                    if self._enc_key:
                        self.cfg["encoders_cache"] = {self._enc_key: msg[1]}
                        settings.save(self.cfg)
                elif msg[0] == "last":
                    self._show_last(msg[1])
                elif msg[0] == "thumb":
                    self._set_thumb(msg[1], msg[2])
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    def _on_hotkey(self):
        if self.session and not self.session.finished:
            self.session.hotkey()
        elif self.picker and not self.picker.done:
            self.picker.cancel()
        else:
            self.new_recording()

    # -- recording
    def new_recording(self):
        if (self.session and not self.session.finished) or (self.picker and not self.picker.done):
            return
        if not self.ffmpeg:
            return self._ffmpeg_missing()
        self.status("")
        fg = winapi.foreground_window()
        self.prev_foreground = fg if fg and winapi.window_pid(fg) != os.getpid() else 0
        self.cfg["window_pos"] = [self.root.winfo_x(), self.root.winfo_y()]
        settings.save(self.cfg)
        self.root.withdraw()
        self.root.after(200, self._open_picker)  # let the window vanish before the freeze-frame

    def _open_picker(self):
        try:
            self.picker = RegionPicker(self, self._picked, self._show_main)
        except Exception as e:
            engine.log(f"picker failed: {e!r}")
            self._show_main()
            self.status(f"Could not open the area picker: {e}", REC_HI)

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
            separate_tracks=bool(self.cfg.get("separate_tracks")))
        engine.log(f"new recording: rect={rect} monitor={mon.label()} fps={fps} size={cfg.size} "
                   f"quality={cfg.quality} encoder={encoder} system={cfg.system_audio} mic={cfg.mic}")
        try:
            self.session = Session(self, cfg, countdown=bool(self.cfg["countdown"]))
            if note:
                self.session.warnings.append(note)
            if target_hwnd:
                self.root.after(60, self._focus_recorded_app, target_hwnd, 0)
        except Exception as e:
            engine.log(f"session failed: {e!r}")
            self._show_main()
            self.status(f"Could not start recording: {e}", REC_HI)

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
        self._show_main()
        self._show_last(info)
        text = f"Saved  {os.path.basename(info['path'])}"
        if self.cfg.get("copy_after") and winapi.copy_files_to_clipboard([info["path"]]):
            text += "  ·  copied to clipboard"
        self.status(text + ("\n" + "\n".join(warnings) if warnings else ""), AMBER if warnings else GOOD)

    def on_session_end(self, text):
        self.session = None
        self._show_main()
        self.status(text, SUB)

    def on_error(self, msg):
        self.session = None
        self._show_main()
        self.status("Recording failed. Details are in the log.", REC_HI)
        messagebox.showerror("Recording failed", msg[:1500] + f"\n\nLog: {os.path.join(engine.log_dir(), 'sniprec.log')}",
                             parent=self.root)

    # -- last recording card
    def _find_last_recording(self):
        files = sorted(glob.glob(os.path.join(self.cfg["folder"], "Screen Recording *.mp4")), key=os.path.getmtime)
        if not files or not self.ffprobe:
            return
        p = files[-1]
        meta = engine.ffprobe_json(self.ffprobe, p)
        v = next((s for s in meta.get("streams", []) if s.get("codec_type") == "video"), {})
        try:
            num, den = (v.get("avg_frame_rate") or "0/1").split("/")
            fps = round(int(num) / max(1, int(den)))
        except ValueError:
            fps = 0
        info = {"path": p, "duration": float(meta.get("format", {}).get("duration", 0) or 0),
                "width": v.get("width"), "height": v.get("height"), "fps": fps, "size_bytes": os.path.getsize(p)}
        self.q.put(("last", info))

    def _show_last(self, info):
        if not info or not os.path.exists(info["path"]):
            self.last = None
            self.last_card.pack_forget()
            return
        self.last = info
        name = os.path.basename(info["path"])
        if len(name) > 40:
            name = name[:37] + "…"
        self.last_name.configure(text=name)
        bits = []
        if info.get("width"):
            bits.append(f"{info['width']}×{info['height']}")
        if info.get("fps"):
            bits.append(f"{info['fps']} fps")
        bits.append(fmt_time(round(info.get("duration", 0))))
        bits.append(fmt_size(info.get("size_bytes", 0)))
        self.last_info.configure(text="  ·  ".join(bits))
        self.thumb.configure(image=self.thumb_blank)
        self.last_card.pack(fill="x", pady=(px(10), 0), before=self.footer)
        threading.Thread(target=self._make_thumb, args=(info["path"], info.get("duration", 0)), daemon=True).start()

    def _make_thumb(self, path, duration):
        try:
            w, h = px(128), px(72)
            at = min(1.0, max(0.0, duration / 2))
            r = subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{at:.2f}", "-i", path, "-frames:v", "1",
                                "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                                       f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x202020",
                                "-f", "image2pipe", "-vcodec", "png", "-"],
                               capture_output=True, timeout=15, creationflags=engine.CREATE_NO_WINDOW)
            if r.returncode == 0 and r.stdout:
                self.q.put(("thumb", path, r.stdout))
        except Exception:
            pass

    def _set_thumb(self, path, png):
        if not self.last or self.last["path"] != path:
            return
        try:
            self.thumb_img = tk.PhotoImage(master=self.root, data=base64.b64encode(png).decode("ascii"))
            self.thumb.configure(image=self.thumb_img)
        except tk.TclError:
            pass

    def _open_last(self):
        if self.last and os.path.exists(self.last["path"]):
            os.startfile(self.last["path"])

    def _reveal_last(self):
        if self.last and os.path.exists(self.last["path"]):
            subprocess.Popen(f'explorer.exe /select,"{os.path.normpath(self.last["path"])}"')

    def _copy_last(self):
        if self.last and os.path.exists(self.last["path"]):
            ok = winapi.copy_files_to_clipboard([self.last["path"]])
            self.status("Copied - paste it into Premiere, a folder or a chat." if ok else "Could not copy.",
                        GOOD if ok else REC_HI)

    def _delete_last(self):
        if not self.last:
            return
        name = os.path.basename(self.last["path"])
        if not messagebox.askyesno("Delete recording", f"Move “{name}” to the Recycle Bin?", parent=self.root):
            return
        if winapi.recycle(self.last["path"]):
            self.status("Moved to the Recycle Bin.", SUB)
            self._show_last(None)
            threading.Thread(target=self._find_last_recording, daemon=True).start()
        else:
            self.status("Could not delete it (is it open in another app?).", REC_HI)

    # -- misc actions
    def open_folder(self):
        os.makedirs(self.cfg["folder"], exist_ok=True)
        os.startfile(self.cfg["folder"])

    def open_settings(self):
        SettingsDialog(self)

    def quit(self):
        try:
            self.cfg["window_pos"] = [self.root.winfo_x(), self.root.winfo_y()]
            settings.save(self.cfg)
        except Exception:
            pass
        if self.hotkey:
            self.hotkey.stop()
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
