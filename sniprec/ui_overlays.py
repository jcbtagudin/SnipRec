"""What SnipRec draws on screen around a recording: the area picker with its capture bar, the
countdown, the frame around the recorded area and the recording bar.

All of it uses the dark HUD palette and is hidden from screen capture, so none of it ends up in the
video (set SNIPREC_SHOW_OVERLAYS_IN_CAPTURE=1 to screenshot it)."""
from __future__ import annotations

import os
import time
import tkinter as tk

from . import APP_NAME, engine, winapi
from . import uikit as kit
from .uikit import G, px

try:
    from PIL import Image, ImageEnhance, ImageTk
except Exception:  # Pillow is optional here: without it the picker dims the live screen instead
    Image = None
try:
    import mss
except Exception:
    mss = None

H = kit.HUD


def overlay_window(root, color=None, alpha=None) -> tk.Toplevel:
    """Borderless always-on-top window; call show_overlay() once its contents and position are set."""
    top = tk.Toplevel(root)
    top.withdraw()
    top.title(f"{APP_NAME} overlay")  # not "SnipRec": that title marks the main window (single instance)
    top.overrideredirect(True)
    top.attributes("-topmost", True)
    top.configure(bg=color or H["bg"])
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
    if not os.environ.get("SNIPREC_SHOW_OVERLAYS_IN_CAPTURE"):
        winapi.exclude_from_capture(hwnd)
    winapi.make_tool_window(hwnd, no_activate=True)
    if rounded:
        winapi.style_window(hwnd, dark=True, corners=2)
        winapi.set_border_color(hwnd, kit.hexint(H["stroke"]))
    if click_through:
        winapi.make_click_through(hwnd)
    return hwnd


# ------------------------------------------------------------------ area picker
class RegionPicker:
    """Freeze-frame overlay on every display with a capture bar like Snipping Tool's.

    Area: drag a rectangle, or click a window. Window: click a window. Full screen: click a display.
    Enter (or F) takes the whole display under the pointer, 1/2/3 switch modes, Esc cancels."""
    MODES = (("area", "Area", "area"), ("window", "Window", "window"), ("screen", "Full screen", "screen"))
    HINTS = {"area": "Drag to select an area, or click a window",
             "window": "Click the window to record",
             "screen": "Click the screen to record"}

    def __init__(self, app, on_done, on_cancel):
        self.app, self.on_done, self.on_cancel = app, on_done, on_cancel
        self.mode = app.cfg.get("mode") if app.cfg.get("mode") in ("area", "window", "screen") else "area"
        self.mons = winapi.enum_monitors()
        self.wins = list(winapi.list_windows())
        self.views, self.done = [], False
        self.press = None  # (monitor index, abs x, abs y)
        self.dragging = False
        self.cur = None
        self._pending = None
        self.tb_view = None  # the view that shows the capture bar
        self.tb_btns = []  # (key, kind, x0, y0, x1, y1) in that view's canvas
        self.tb_rect = (0, 0, 0, 0)
        self.tb_hover = None
        self.tb_press = None
        shots = self._grab()
        for i, m in enumerate(self.mons):
            self.views.append(self._make_view(i, m, shots[i] if shots else None))
        x, y = winapi.cursor_pos()
        self._focus_monitor_at(x, y)
        self._toolbar_to(winapi.monitor_at(self.mons, x, y))
        self._hover(x, y)

    # -- screenshots
    def _grab(self):
        if Image is None:
            return None
        imgs = []
        try:
            if mss is not None:
                with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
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
        v = {"top": top, "c": c, "m": m, "bright": None, "dim": None, "sel": None, "i": i}
        if shot is not None:
            v["dim"] = ImageTk.PhotoImage(ImageEnhance.Brightness(shot).enhance(0.42), master=top)
            v["bright"] = ImageTk.PhotoImage(shot, master=top)
            v["sel"] = tk.PhotoImage(master=top)
            c.create_image(0, 0, image=v["dim"], anchor="nw")
            c.create_image(0, 0, image=v["sel"], anchor="nw", tags="selimg", state="hidden")
        else:
            top.attributes("-alpha", 0.45)
        c.create_rectangle(0, 0, 0, 0, outline="#ffffff", width=max(1, px(1)), tags="selbox", state="hidden")
        for k in range(4):
            c.create_line(0, 0, 0, 0, fill=H["accent"], width=px(3), capstyle="round", joinstyle="round",
                          tags=("corner", f"corner{k}"), state="hidden")
        c.create_image(0, 0, anchor="nw", tags=("label", "labelbg"), state="hidden")
        c.create_text(0, 0, text="", fill="#ffffff", font=kit.F.caption_strong, tags=("label", "labeltext"),
                      state="hidden")
        c.bind("<Motion>", lambda e, i=i: self._on_motion(i, e))
        c.bind("<ButtonPress-1>", lambda e, i=i: self._on_press(i, e))
        c.bind("<B1-Motion>", lambda e, i=i: self._on_drag(i, e))
        c.bind("<ButtonRelease-1>", lambda e, i=i: self._on_release(i, e))
        c.bind("<ButtonPress-3>", lambda e: self.cancel())
        top.bind("<Escape>", lambda e: self.cancel())
        for seq in ("<Return>", "<KP_Enter>", "<f>", "<F>"):
            top.bind(seq, lambda e: self._full_screen())
        for n, (mode, _l, _i) in enumerate(self.MODES):
            top.bind(f"<Key-{n + 1}>", lambda e, mode=mode: self.set_mode(mode))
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

    # -- the capture bar
    def _toolbar_to(self, m):
        v = self.views[self.mons.index(m)]
        if self.tb_view is not None and self.tb_view is not v:
            self.tb_view["c"].delete("tb")
        self.tb_view = v
        self._draw_toolbar()

    def _draw_toolbar(self):
        v = self.tb_view
        if v is None:
            return
        c, m, F = v["c"], v["m"], kit.F
        c.delete("tb")
        cfg = self.app.cfg
        sys_on, mic_on = bool(cfg.get("system_audio")), bool(cfg.get("mic"))
        bh, h, padx = px(36), px(48), px(6)
        btns = []
        for key, label, icon in self.MODES:
            btns.append((key, "mode", px(14) + F.icon.measure(G[icon]) + px(8) + F.body.measure(label) + px(14),
                         G[icon], label))
        btns.append(("sep1", "sep", px(13), None, None))
        btns.append(("system_audio", "toggle", bh + px(4), G["volume"] if sys_on else G["mute"], None))
        btns.append(("mic", "toggle", bh + px(4), G["mic"] if mic_on else G["mic_off"], None))
        btns.append(("sep2", "sep", px(13), None, None))
        btns.append(("close", "close", bh, G["close"], None))
        gap = px(2)
        W = 2 * padx + sum(b[2] for b in btns) + gap * (len(btns) - 1)
        x0, y0 = (m.width - W) // 2, px(18)
        self.tb_rect = (x0, y0, x0 + W, y0 + h)
        blur = px(16)
        c.create_image(x0 - blur, y0 - blur, image=kit.shadow(W, h, px(10), blur=blur, alpha=0.6), anchor="nw", tags="tb")
        c.create_image(x0, y0, image=kit.shape(W, h, px(10), fill=H["bg"], stroke=H["stroke"]), anchor="nw", tags="tb")
        x, by = x0 + padx, y0 + (h - bh) // 2
        self.tb_btns = []
        for key, kind, w, icon, label in btns:
            if kind == "sep":
                c.create_line(x + w // 2, y0 + px(13), x + w // 2, y0 + h - px(13), fill=H["stroke"], tags="tb")
                x += w + gap
                continue
            sel = kind == "mode" and key == self.mode
            on = kind == "toggle" and (sys_on if key == "system_audio" else mic_on)
            hov = key == self.tb_hover
            fill = None
            if sel:
                fill = "#3b3b3b"
            elif on:
                fill = H["tint_hi"] if hov else H["tint"]
            elif hov:
                fill = "#4a2a2e" if kind == "close" else H["subtle_hi"]
            if fill:
                c.create_image(x, by, image=kit.shape(w, bh, px(6), fill=fill), anchor="nw", tags="tb")
            if sel:
                pw = px(16)
                c.create_image(x + (w - pw) / 2, by + bh - px(4), image=kit.shape(pw, px(3), px(1.5), grad=kit.BRAND),
                               anchor="nw", tags="tb")
            if on:
                fg = H["accent"]
            elif kind == "close":
                fg = "#ff9b9b" if hov else H["text"]
            else:
                fg = H["text"] if sel or hov else H["sub"]
            if kind == "mode":
                c.create_text(x + px(14), by + bh / 2, text=icon, font=F.icon, fill=fg, anchor="w", tags="tb")
                c.create_text(x + px(14) + F.icon.measure(icon) + px(8), by + bh / 2, text=label, font=F.body,
                              fill=fg, anchor="w", tags="tb")
            else:
                c.create_text(x + w / 2, by + bh / 2, text=icon, font=F.icon, fill=fg, tags="tb")
            self.tb_btns.append((key, kind, x, by, x + w, by + bh))
            x += w + gap
        hint = self._hint_text()
        keys = "Enter: full screen   ·   Esc: cancel"
        tw = F.body.measure(hint) + F.caption.measure(keys) + px(64)
        tw = (tw // px(8) + 1) * px(8)
        hh, hy = px(32), y0 + h + px(10)
        hx = (m.width - tw) // 2
        c.create_image(hx, hy, image=kit.shape(tw, hh, hh / 2, fill="#000000", alpha=0.74), anchor="nw", tags="tb")
        c.create_text(hx + px(16), hy + hh / 2, text=hint, font=F.body, fill="#ffffff", anchor="w", tags="tb")
        c.create_text(hx + tw - px(16), hy + hh / 2, text=keys, font=F.caption, fill="#b8b8b8", anchor="e", tags="tb")
        c.tag_raise("tb")

    def _hint_text(self):
        cfg = self.app.cfg
        if self.tb_hover == "system_audio":
            return f"System audio is {'on' if cfg.get('system_audio') else 'off'}: click to turn it " \
                   f"{'off' if cfg.get('system_audio') else 'on'}"
        if self.tb_hover == "mic":
            return f"Microphone is {'on' if cfg.get('mic') else 'off'}: click to turn it {'off' if cfg.get('mic') else 'on'}"
        if self.tb_hover == "close":
            return "Cancel (Esc)"
        return self.HINTS[self.mode]

    def _tb_hit(self, i, e):
        """The capture-bar button under the pointer: key, '' for the bar itself, or None."""
        v = self.views[i]
        if v is not self.tb_view:
            return None
        x0, y0, x1, y1 = self.tb_rect
        if not (x0 <= e.x < x1 and y0 <= e.y < y1):
            return None
        for key, _kind, bx0, by0, bx1, by1 in self.tb_btns:
            if bx0 <= e.x < bx1 and by0 <= e.y < by1:
                return key
        return ""

    def _tb_set_hover(self, key):
        if key != self.tb_hover:
            self.tb_hover = key
            self._draw_toolbar()

    def _tb_activate(self, key):
        if key == "close":
            return self.cancel()
        if key in ("system_audio", "mic"):
            self.app.set_option(key, not self.app.cfg.get(key))
            return self._draw_toolbar()
        if key in ("area", "window", "screen"):
            self.set_mode(key)

    def set_mode(self, mode):
        if self.done or mode == self.mode:
            return
        self.mode = mode
        self.app.set_mode(mode)
        self._draw_toolbar()
        if self.press is None:
            self._hover(*winapi.cursor_pos())

    # -- geometry helpers
    def _abs(self, i, e):
        m = self.mons[i]
        return m.left + e.x, m.top + e.y

    def _window_at(self, x, y):
        return next((w for w in self.wins if w.contains(x, y)), None)

    def _target_at(self, x, y):
        """(rect, monitor, what) for a click at x, y in the current mode."""
        m = winapi.monitor_at(self.mons, x, y)
        if self.mode != "screen":
            w = self._window_at(x, y)
            if w:
                l, t = max(w.left, m.left), max(w.top, m.top)
                r, b = min(w.right, m.right), min(w.bottom, m.bottom)
                if r - l > 20 and b - t > 20 and (r - l, b - t) != (m.width, m.height):
                    return (l, t, r - l, b - t), m, "Window"
        return m.rect, m, "Screen"

    # -- events
    def _on_motion(self, i, e):
        key = self._tb_hit(i, e)
        if key is not None:
            self.views[i]["c"].configure(cursor="hand2" if key else "arrow")
            self._tb_set_hover(key or None)
            return
        self.views[i]["c"].configure(cursor="crosshair")
        self._tb_set_hover(None)
        if self.press is None:
            self._schedule(self._hover, *self._abs(i, e))

    def _hover(self, x, y):
        rect, m, what = self._target_at(x, y)
        if self.tb_view is None or self.tb_view["m"] is not m:
            self._toolbar_to(m)
        self._show(rect, m, hover=what)

    def _on_press(self, i, e):
        key = self._tb_hit(i, e)
        if key is not None:
            self.tb_press = key
            return
        x, y = self._abs(i, e)
        self.press = (i, x, y)
        self.dragging = False

    def _on_drag(self, i, e):
        if self.press is None or self.mode != "area":
            return
        pi, x0, y0 = self.press
        x, y = self._abs(i, e)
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
            self._show(*self._drag_rect(x, y), hover=None)

    def _on_release(self, i, e):
        if self.tb_press is not None:
            key, self.tb_press = self.tb_press, None
            if key and self._tb_hit(i, e) == key:
                self._tb_activate(key)
            return
        if self.press is None:
            return
        pi, x0, y0 = self.press
        if self.dragging:
            rect, m = self._drag_rect(*self._abs(i, e))
            self.press = None
            if rect[2] >= 8 and rect[3] >= 8:
                return self._finish(rect, m)
        self.press = None
        rect, m, _what = self._target_at(x0, y0)
        self._finish(rect, m)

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
        """hover: None while dragging, else 'Window' or 'Screen' (what a click would record)."""
        self.cur = (rect, m)
        F = kit.F
        for v in self.views:
            c = v["c"]
            if v["m"] is not m:
                for tag in ("selimg", "selbox", "label", "corner"):
                    c.itemconfigure(tag, state="hidden")
                continue
            x, y, w, h = rect
            lx, ly = x - m.left, y - m.top
            if v["sel"] is not None and w > 0 and h > 0:
                v["sel"].tk.call(str(v["sel"]), "copy", str(v["bright"]), "-from", lx, ly, lx + w, ly + h,
                                 "-to", 0, 0, "-shrink")
                c.coords("selimg", lx, ly)
                c.itemconfigure("selimg", state="normal")
            full = (w, h) == (m.width, m.height)
            c.coords("selbox", lx, ly, lx + w - 1, ly + h - 1)
            c.itemconfigure("selbox", state="hidden" if full and hover else "normal",
                            outline=H["accent"] if hover else "#ffffff", width=px(2) if hover else max(1, px(1)))
            arm = int(min(px(22), w / 3, h / 3))
            ins = px(2) if full else 0
            pts = ((lx + ins, ly + ins, 1, 1), (lx + w - 1 - ins, ly + ins, -1, 1),
                   (lx + ins, ly + h - 1 - ins, 1, -1), (lx + w - 1 - ins, ly + h - 1 - ins, -1, -1))
            for k, (cx, cy, dx, dy) in enumerate(pts):
                c.coords(f"corner{k}", cx, cy + dy * arm, cx, cy, cx + dx * arm, cy)
            c.itemconfigure("corner", state="normal" if arm >= px(6) else "hidden")
            label = f"{w} × {h}" if hover is None else f"{hover}   {w} × {h}"
            tw = (F.caption_strong.measure(label) + px(20)) // px(4) * px(4) + px(4)
            th, gap = px(24), px(8)
            c.itemconfigure("labeltext", text=label)
            c.itemconfigure("labelbg", image=kit.shape(tw, th, th / 2, fill="#000000", alpha=0.78))
            bx = min(max(lx, px(4)), m.width - tw - px(4))
            if ly - th - gap >= px(4) and not (full and hover):
                by = ly - th - gap
            elif ly + h + gap + th <= m.height:
                by = ly + h + gap
            else:
                by = ly + h - th - gap - (px(110) if full else 0)
                bx = (m.width - tw) // 2 if full else bx
            c.coords("labelbg", bx, by)
            c.coords("labeltext", bx + tw / 2, by + th / 2)
            c.itemconfigure("label", state="normal")
            c.tag_raise("corner")
            c.tag_raise("label")
            c.tag_raise("tb")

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


# ------------------------------------------------------------------ countdown
class Countdown:
    """The seconds before recording starts: a big number in a ring that drains each second.
    Clicks pass through it, so you can keep working underneath."""

    def __init__(self, root, rect, mon, hint=""):
        size = px(184)
        self.top = overlay_window(root, alpha=0.97)
        x, y, w, h = rect
        cx = min(max(x + w // 2 - size // 2, mon.left), mon.right - size)
        cy = min(max(y + h // 2 - size // 2, mon.top), mon.bottom - size)
        self.top.geometry(f"{size}x{size}+{cx}+{cy}")
        self.c = c = tk.Canvas(self.top, width=size, height=size, bg=H["bg"], highlightthickness=0, bd=0)
        c.pack()
        self.d, self.lw = px(124), px(5)
        self.cy = px(18) + self.d / 2
        self.ring = c.create_image(size / 2, self.cy, image=kit.ring(self.d, self.lw, 1.0, H["accent"], H["stroke"]))
        self.txt = c.create_text(size / 2, self.cy, text="", font=kit.F.count, fill=H["text"])
        c.create_text(size / 2, size - px(21), text=hint, font=kit.F.caption, fill=H["sub"])
        self.t0 = None
        show_overlay(self.top, click_through=True, rounded=True)
        self._tick()

    def show(self, text):
        self.c.itemconfigure(self.txt, text=text)
        self.t0 = time.monotonic()

    def _tick(self):
        try:
            if not self.top.winfo_exists():
                return
            if self.t0 is not None:
                frac = 1.0 - min(1.0, time.monotonic() - self.t0)
                self.c.itemconfigure(self.ring, image=kit.ring(self.d, self.lw, frac, H["accent"], H["stroke"]))
            self.top.after(30, self._tick)
        except tk.TclError:
            pass

    def close(self):
        try:
            self.top.destroy()
        except tk.TclError:
            pass


# ------------------------------------------------------------------ frame around the area
class RegionBorder:
    """Thin frame drawn just outside the recorded area (inside where the area touches the display edge)."""

    def __init__(self, root, rect, mon, color):
        t = max(2, px(2))
        x, y, w, h = rect
        top_y = y - t if y - t >= mon.top else y
        bot_y = y + h if y + h + t <= mon.bottom else y + h - t
        left_x = x - t if x - t >= mon.left else x
        right_x = x + w if x + w + t <= mon.right else x + w - t
        strips = [(left_x, top_y, right_x + t - left_x, t), (left_x, bot_y, right_x + t - left_x, t),
                  (left_x, top_y, t, bot_y + t - top_y), (right_x, top_y, t, bot_y + t - top_y)]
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


# ------------------------------------------------------------------ recording bar
class Hud:
    """The recording bar: grip, status dot, timer and state, pause/resume, stop and discard.
    Drag it by the grip or the timer."""
    STATES = {"countdown": ("Get ready", "sub"), "starting": ("Starting…", "sub"), "recording": ("REC", "accent"),
              "paused": ("Paused", "warn"), "resuming": ("Resuming…", "sub"), "saving": ("Saving…", "info"),
              "discarding": ("Discarding…", "sub")}

    def __init__(self, session, rect, mon):
        self.s = session
        root = session.app.root
        self.top = overlay_window(root)
        f = tk.Frame(self.top, bg=H["bg"], padx=px(6), pady=px(6))
        f.pack()
        self.grip = tk.Label(f, text=G["grip"], font=kit.F.icon_s, fg=H["dim"], bg=H["bg"], cursor="fleur")
        self.grip.pack(side="left", padx=(px(4), px(8)))
        self.dot = tk.Canvas(f, width=px(12), height=px(12), bg=H["bg"], highlightthickness=0, bd=0, cursor="fleur")
        self.dot.pack(side="left", padx=(0, px(8)))
        self.time = tk.Label(f, text="0:00", bg=H["bg"], fg=H["text"], font=kit.F.timer, width=6, anchor="w",
                             cursor="fleur")
        self.time.pack(side="left")
        texts = [t for t, _ in self.STATES.values()] + ["Discard?"]
        box = tk.Frame(f, bg=H["bg"], height=px(20), width=max(kit.F.caption_strong.measure(t) for t in texts) + px(4))
        box.pack_propagate(False)
        box.pack(side="left", padx=(px(4), px(8)))
        self.state_lbl = tk.Label(box, text="", bg=H["bg"], fg=H["sub"], font=kit.F.caption_strong, anchor="w",
                                  cursor="fleur")
        self.state_lbl.pack(fill="both", expand=True)
        kit.Divider(f, length=24, pal=H).pack(side="left", padx=(0, px(6)))
        hk = session.app.hotkey_text()
        self.pause = kit.Button(f, icon=G["pause"], kind="subtle", height=36, width=36, pal=H,
                                command=session.toggle_pause, tip="Pause", takefocus=False)
        self.pause.pack(side="left")
        self.stop = kit.Button(f, icon="stopsq", kind="primary", height=36, width=36, radius=18, pal=H,
                               command=session.stop, tip=f"Stop and save ({hk})", takefocus=False)
        self.stop.pack(side="left", padx=px(4))
        self.trash = kit.Button(f, icon=G["delete"], kind="subtle", height=36, width=36, pal=H,
                                command=self._discard_click, tip="Discard (click twice)", takefocus=False)
        self.trash.pack(side="left")
        self._discard_armed = None
        for wdg in (self.grip, self.dot, self.time, self.state_lbl, box, f):
            wdg.bind("<ButtonPress-1>", self._grab)
            wdg.bind("<B1-Motion>", self._move)
        self.top.update_idletasks()
        W, Ht = self.top.winfo_reqwidth(), self.top.winfo_reqheight()
        x, y, w, h = rect
        hx = min(max(x + w // 2 - W // 2, mon.left + px(8)), mon.right - W - px(8))
        gap = px(12)
        if y - Ht - gap >= mon.top + px(4):
            hy = y - Ht - gap
        elif y + h + gap + Ht <= mon.bottom - px(4):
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
        self.state_lbl.configure(text="Discard?", fg=H["bad"])
        self.top.after(3000, self._disarm)

    def _disarm(self):
        if self._discard_armed and time.time() - self._discard_armed >= 2.9:
            self._discard_armed = None
            try:
                self.trash.restyle(kind="subtle")
                self.set_state(self.state)
            except tk.TclError:
                pass

    def set_state(self, state):
        self.state = state
        busy = state in ("saving", "discarding")
        self.pause.restyle(icon=G["play"] if state == "paused" else G["pause"],
                           enabled=state in ("recording", "paused"), tip="Resume" if state == "paused" else "Pause")
        self.stop.restyle(enabled=not busy)
        self.trash.restyle(enabled=not busy)
        if not self._discard_armed:
            text, col = self.STATES.get(state, ("", "sub"))
            self.state_lbl.configure(text=text, fg=H[col])
        self._draw_dot()

    def set_text(self, text):
        self.time.configure(text=text)

    def _draw_dot(self):
        c = self.dot
        c.delete("all")
        color = {"recording": H["accent"], "paused": H["warn"], "saving": H["info"]}.get(self.state, H["dim"])
        if self.state == "recording" and not self.blink:
            color = kit.mix(H["accent"], H["bg"], 0.65)
        c.create_image(0, 0, image=kit.circle(px(12), fill=color), anchor="nw")

    def _tick_blink(self):
        try:
            if not self.top.winfo_exists():
                return
        except tk.TclError:
            return
        self.blink = not self.blink
        self._draw_dot()
        self.top.after(600, self._tick_blink)

    def close(self):
        try:
            self.top.destroy()
        except tk.TclError:
            pass
