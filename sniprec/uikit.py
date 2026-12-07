"""SnipRec's look and the widgets its windows are built from (Tkinter + Pillow only).

Light and dark palettes that follow Windows, Segoe UI Variable and Segoe Fluent Icons like the
Windows 11 apps, smooth (anti-aliased) rounded shapes drawn with Pillow, and custom buttons,
switches, segmented controls, menus, info bars and tooltips. The recording bar, the countdown and
the area picker always use the dark HUD palette, like a camera's viewfinder.
"""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageTk

from . import APP_NAME, winapi

# ------------------------------------------------------------------ palettes
DARK = dict(
    name="dark", bg="#202020", card="#2b2b2b", card_hi="#313131", field="#1c1c1c", stroke="#383838",
    stroke_hi="#4a4a4a", ctl="#2d2d2d", ctl_hi="#363636", ctl_lo="#282828", subtle_hi="#2f2f2f",
    subtle_lo="#292929", text="#f2f2f2", sub="#a6a6a6", dim="#6c6c6c", on_accent="#ffffff",
    menu="#2c2c2c", menu_hi="#3a3a3a", sep="#3d3d3d", tint="#3d2427", tint_hi="#4a2a2e",
    accent="#ff6b5c", good="#5fd39a", warn="#f3b63f", bad="#ff7a7a", info="#7ab3ff",
    grad=("#ff6a3d", "#e8265e"),
    bar_info="#22303f", bar_good="#1f3227", bar_warn="#3b3119", bar_bad="#3e2124",
)
LIGHT = dict(
    name="light", bg="#f3f3f3", card="#fbfbfb", card_hi="#f6f6f6", field="#e8e8e8", stroke="#e0e0e0",
    stroke_hi="#cbcbcb", ctl="#fdfdfd", ctl_hi="#f5f5f5", ctl_lo="#eeeeee", subtle_hi="#e7e7e7",
    subtle_lo="#dfdfdf", text="#1a1a1a", sub="#5e5e5e", dim="#a4a4a4", on_accent="#ffffff",
    menu="#fafafa", menu_hi="#ebebeb", sep="#e2e2e2", tint="#fde5e1", tint_hi="#fbd6d0",
    accent="#d8392d", good="#0e7a43", warn="#9c5d00", bad="#c42b1c", info="#0f62c4",
    grad=("#ff6a3d", "#e8265e"),
    bar_info="#e6f0fb", bar_good="#dff4e3", bar_warn="#fff4d1", bar_bad="#fde7e9",
)
HUD = dict(DARK, bg="#1f1f1f", card="#262626", stroke="#3c3c3c", subtle_hi="#343434", subtle_lo="#2b2b2b",
           menu="#262626", menu_hi="#363636")
BRAND = ("#ff6a3d", "#e8265e")  # coral to raspberry: the New button, switches, the icon

T = dict(DARK)  # the palette in use; set_theme() swaps its contents
S = 1.0  # UI scale: physical pixels per 96-dpi pixel
F = None  # Fonts, set by init()
KEYBOARD_NAV = False  # focus rings only show after Tab is used, like Windows

# Segoe Fluent Icons (Windows 11) / Segoe MDL2 Assets (Windows 10)
G = dict(add="", more="", settings="", video="", mic="", mic_off="",
         volume="", mute="", pointer="", timer="", folder="",
         folder_open="", play="", play_solid="", pause="", stop="",
         delete="", copy="", close="", check="", chevron="", chevron_r="",
         info="", warn="", error="", done="", keyboard="", link="",
         download="", refresh="", help="", area="", window="", screen="",
         theme="", gauge="", grip="", log="", history="", speaker="",
         film="", back="", edit="", minus="", zoom="")


def windows_theme() -> str:
    """'light' or 'dark', as set in Windows (Settings > Personalization > Colors > app mode)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return "light" if winreg.QueryValueEx(k, "AppsUseLightTheme")[0] else "dark"
    except OSError:
        return "dark"


def set_theme(choice: str) -> str:
    """choice: system | light | dark. Returns the palette now in use ('light' or 'dark')."""
    name = choice if choice in ("light", "dark") else windows_theme()
    T.clear()
    T.update(LIGHT if name == "light" else DARK)
    return name


def px(v: float) -> int:
    return int(round(v * S))


def init(root: tk.Tk):
    global S, F
    S = max(1.0, root.winfo_fpixels("1i") / 96.0)
    F = Fonts(root)

    def kb(_e):
        global KEYBOARD_NAV
        KEYBOARD_NAV = True

    def mouse(_e):
        global KEYBOARD_NAV
        KEYBOARD_NAV = False
    root.bind_all("<Tab>", kb, add="+")
    root.bind_all("<ButtonPress>", mouse, add="+")
    root.bind_all("<MouseWheel>", _on_wheel, add="+")


class Fonts:
    def __init__(self, root):
        fams = set(tkfont.families(root))

        def pick(*names):
            return next((n for n in names if n in fams), "Segoe UI")

        text = pick("Segoe UI Variable Text", "Segoe UI")
        semi = pick("Segoe UI Variable Text Semibold", "Segoe UI Semibold")
        small = pick("Segoe UI Variable Small", text)
        display = pick("Segoe UI Variable Display Semib", "Segoe UI Variable Display Semibold", "Segoe UI Semibold")
        icon = pick("Segoe Fluent Icons", "Segoe MDL2 Assets")
        self.has_icons = icon in fams
        bold = "normal" if "Semi" in semi else "bold"

        def f(family, size, weight="normal"):
            return tkfont.Font(root, family=family, size=size, weight=weight)

        self.body = f(text, 10)
        self.strong = f(semi, 10, bold)
        self.caption = f(small, 9)
        self.caption_strong = f(semi, 9, bold)
        self.section = f(semi, 11, bold)
        self.title = f(display, 19, "normal" if "Semi" in display else "bold")
        self.heading = f(display, 13, "normal" if "Semi" in display else "bold")
        self.timer = f(display, 13, "normal" if "Semi" in display else "bold")
        self.count = f(display, 46, "normal" if "Semi" in display else "bold")
        self.icon = f(icon, 12)
        self.icon_s = f(icon, 10)
        self.icon_xs = f(icon, 8)
        self.icon_l = f(icon, 16)
        self.icon_xl = f(icon, 28)


# ------------------------------------------------------------------ colours and shapes
def rgb(c: str) -> tuple:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def hexc(t) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in t)


def mix(a: str, b: str, t: float) -> str:
    return hexc(tuple(x + (y - x) * t for x, y in zip(rgb(a), rgb(b))))


def hexint(c: str) -> int:
    return int(c.lstrip("#"), 16)


_cache: dict = {}


def _keep(key, im: Image.Image):
    ph = ImageTk.PhotoImage(im, master=tk._default_root)
    if len(_cache) > 1500:  # drawn sizes vary (window resizes): don't grow forever
        _cache.clear()
    _cache[key] = ph
    return ph


def _gradient(w: int, h: int, colors, diagonal=False) -> Image.Image:
    """colors[0] at the left (top-left when diagonal) to colors[1] at the right (bottom-right)."""
    c0, c1 = rgb(colors[0]), rgb(colors[1])
    t = Image.linear_gradient("L").transpose(Image.ROTATE_90)  # 0 at the left, 255 at the right
    if diagonal:
        t = ImageChops.add(t, Image.linear_gradient("L"), scale=2.0)
    t = t.resize((max(1, w), max(1, h)), Image.BILINEAR)
    return Image.merge("RGB", [t.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255)) for a, b in zip(c0, c1)])


def shape(w, h, r, fill=None, stroke=None, sw=1.0, grad=None, alpha=1.0):
    """A smooth rounded rectangle (w x h physical pixels) as a cached PhotoImage with soft edges."""
    w, h = max(1, int(w)), max(1, int(h))
    key = ("shape", w, h, round(r, 1), fill, stroke, sw, grad, alpha)
    ph = _cache.get(key)
    if ph is not None:
        return ph
    ss = 4 if max(w, h) <= 300 else 2
    W, H, R = w * ss, h * ss, max(0.0, r) * ss
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    outer = Image.new("L", (W, H), 0)
    ImageDraw.Draw(outer).rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=int(255 * alpha))
    if grad:
        im.paste(_gradient(W, H, grad), (0, 0), outer)
    elif fill:
        im.paste(Image.new("RGB", (W, H), rgb(fill)), (0, 0), outer)
    if stroke:
        t = max(1, int(round(sw * ss)))
        inner = Image.new("L", (W, H), 0)
        ImageDraw.Draw(inner).rounded_rectangle((t, t, W - 1 - t, H - 1 - t), radius=max(0.0, R - t), fill=255)
        im.paste(Image.new("RGB", (W, H), rgb(stroke)), (0, 0), ImageChops.subtract(outer, inner))
    return _keep(key, im.resize((w, h), Image.LANCZOS))


def circle(d, fill=None, stroke=None, sw=1.0, grad=None, alpha=1.0):
    return shape(d, d, d / 2, fill=fill, stroke=stroke, sw=sw, grad=grad, alpha=alpha)


def shadow(w, h, r, blur=None, alpha=0.5):
    """A soft drop shadow for a w x h rounded rectangle; the image is `blur` larger on each side."""
    blur = blur if blur is not None else px(10)
    key = ("shadow", w, h, r, blur, alpha)
    ph = _cache.get(key)
    if ph is not None:
        return ph
    W, H = w + 2 * blur, h + 2 * blur
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle((blur, blur + blur // 3, blur + w, blur + h + blur // 3), radius=r,
                                        fill=int(255 * alpha))
    m = m.filter(ImageFilter.GaussianBlur(blur / 2))
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    im.putalpha(m)
    return _keep(key, im)


def ring(d, width, frac, color, track):
    """A progress ring (d x d): `track` all round, `color` for the first `frac` (clockwise from the top)."""
    frac = round(max(0.0, min(1.0, frac)) * 180) / 180
    key = ("ring", d, width, frac, color, track)
    ph = _cache.get(key)
    if ph is not None:
        return ph
    ss = 3
    D, lw = d * ss, max(1, int(width * ss))
    im = Image.new("RGBA", (D, D), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    box = (lw / 2, lw / 2, D - 1 - lw / 2, D - 1 - lw / 2)
    dr.ellipse(box, outline=rgb(track) + (255,), width=lw)
    if frac > 0:
        dr.arc(box, start=-90, end=-90 + 360 * frac, fill=rgb(color) + (255,), width=lw)
    return _keep(key, im.resize((d, d), Image.LANCZOS))


def rounded_photo(img: Image.Image, w: int, h: int, r: float) -> ImageTk.PhotoImage:
    """`img` cropped to fill w x h, with smooth rounded corners (not cached: the caller keeps it)."""
    im = ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS)
    ss = 3
    m = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius=r * ss, fill=255)
    im.putalpha(m.resize((w, h), Image.LANCZOS))
    return ImageTk.PhotoImage(im, master=tk._default_root)


def icon_image(size: int) -> Image.Image:
    """SnipRec's icon: a coral-to-raspberry rounded square with white viewfinder corners and a record
    dot (just the dot below 32 px). Drawn large and scaled down so every size stays smooth; also used
    by build_exe.py for the .exe icon."""
    big = max(256, size * 4)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=int(big * 0.24), fill=255)
    im.paste(_gradient(big, big, BRAND, diagonal=True), (0, 0), mask)
    d = ImageDraw.Draw(im)
    white = (255, 255, 255, 255)
    if size >= 32:
        lw, inset, arm = big * 0.075, big * 0.225, big * 0.16
        for cx, cy, dx, dy in ((inset, inset, 1, 1), (big - inset, inset, -1, 1),
                               (inset, big - inset, 1, -1), (big - inset, big - inset, -1, -1)):
            pts = [(cx, cy + dy * arm), (cx, cy), (cx + dx * arm, cy)]
            d.line(pts, fill=white, width=int(lw), joint="curve")
            for ex, ey in (pts[0], pts[2], pts[1]):
                d.ellipse((ex - lw / 2, ey - lw / 2, ex + lw / 2, ey + lw / 2), fill=white)
        rd = big * 0.135
    else:
        rd = big * 0.21
    c = big / 2
    d.ellipse((c - rd, c - rd, c + rd, c + rd), fill=white)
    return im.resize((size, size), Image.LANCZOS)


# ------------------------------------------------------------------ windows
def style_window(top, pal=None, border=False):
    """Title bar in the palette's colours (Windows 11), dark title bar in dark mode, rounded corners."""
    pal = pal or T
    try:
        hwnd = winapi.tk_hwnd(top)
        winapi.style_window(hwnd, dark=pal["name"] == "dark", corners=2)
        winapi.set_caption_colors(hwnd, hexint(pal["bg"]), hexint(pal["text"]))
        if border:
            winapi.set_border_color(hwnd, hexint(pal["stroke"]))
    except Exception:
        pass


def ttk_theme(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    st.layout("Thin.Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {
        "sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
    st.configure("Thin.Vertical.TScrollbar", troughcolor=T["bg"], background=T["stroke_hi"], bordercolor=T["bg"],
                 lightcolor=T["stroke_hi"], darkcolor=T["stroke_hi"], gripcount=0, arrowsize=px(6), width=px(6))
    st.map("Thin.Vertical.TScrollbar", background=[("active", T["sub"]), ("pressed", T["sub"])],
           lightcolor=[("active", T["sub"])], darkcolor=[("active", T["sub"])])


_wheel_targets: dict = {}


def on_wheel(widget, callback):
    """Scroll `widget` with the mouse wheel while the pointer is anywhere over it (or its children)."""
    _wheel_targets[str(widget)] = callback
    widget.bind("<Destroy>", lambda e: _wheel_targets.pop(str(widget), None) if e.widget is widget else None,
                add="+")


def _on_wheel(e):
    try:
        w = e.widget.winfo_containing(e.x_root, e.y_root)
    except (AttributeError, KeyError, tk.TclError):
        return
    while w is not None:
        cb = _wheel_targets.get(str(w))
        if cb:
            cb(e)
            return
        w = w.master


def fit_text(text: str, font, width: int) -> str:
    if font.measure(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


# ------------------------------------------------------------------ tooltip
class Tooltip:
    def __init__(self, widget, text, pal=None):
        self.w, self.text, self.pal, self.tip, self.job = widget, text, pal, None, None
        widget.bind("<Enter>", self._arm, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def set(self, text):
        self.text = text

    def _arm(self, _e=None):
        self._hide()
        self.job = self.w.after(450, self._show)

    def _show(self):
        self.job = None
        if not self.text or self.tip or not self.w.winfo_exists():
            return
        P = self.pal or T
        tip = self.tip = tk.Toplevel(self.w)
        tip.withdraw()
        tip.title(f"{APP_NAME} tooltip")
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=self.text, bg=P["menu"], fg=P["text"], font=F.caption, padx=px(9), pady=px(5),
                 justify="left", wraplength=px(320)).pack()
        tip.update_idletasks()
        tw, th = tip.winfo_reqwidth(), tip.winfo_reqheight()
        x = self.w.winfo_rootx() + self.w.winfo_width() // 2 - tw // 2
        y = self.w.winfo_rooty() + self.w.winfo_height() + px(6)
        m = winapi.monitor_at(winapi.enum_monitors(), x + tw // 2, y)
        if y + th > m.bottom - px(4):
            y = self.w.winfo_rooty() - th - px(6)
        x = min(max(x, m.left + px(4)), m.right - tw - px(4))
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()
        tip.update_idletasks()  # Tk creates the real window when it is first mapped
        try:
            hwnd = int(tip.wm_frame(), 16)
            winapi.exclude_from_capture(hwnd)  # never in a recording
            winapi.make_tool_window(hwnd, no_activate=True)
            winapi.style_window(hwnd, dark=P["name"] == "dark", corners=3)
            winapi.set_border_color(hwnd, hexint(P["stroke"]))
        except Exception:
            pass

    def _hide(self, _e=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.tip:
            try:
                self.tip.destroy()
            except tk.TclError:
                pass
            self.tip = None


# ------------------------------------------------------------------ button
class Button(tk.Canvas):
    """Rounded button. kind: primary (brand gradient) | standard | subtle | on (a toggle that is on) |
    danger. icon: a glyph from G, or 'recdot' / 'stopsq' (drawn shapes). chevron: dropdown arrow."""

    def __init__(self, master, text="", icon=None, command=None, kind="standard", height=32, width=None,
                 radius=6, font=None, icon_font=None, tip=None, chevron=False, pad=None, pal=None, fg=None,
                 takefocus=True):
        super().__init__(master, height=px(height), highlightthickness=0, bd=0, bg=master.cget("bg"),
                         cursor="hand2", takefocus=1 if takefocus else 0)
        self.text, self.icon, self.command, self.kind, self.chevron = text, icon, command, kind, chevron
        self.font, self.icon_font, self.pal, self.fg = font or F.body, icon_font or F.icon, pal, fg
        self.radius = px(radius)
        self.fixed_w = px(width) if width else None
        self.pad = px(pad) if pad is not None else (px(12) if text else 0)
        self.hover = self.pressed = self.focused = False
        self.enabled = True
        self._size = None
        self._resize()
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda e: self._set(pressed=True))
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", self._on_configure)
        self.bind("<FocusIn>", lambda e: self._set(focused=True))
        self.bind("<FocusOut>", lambda e: self._set(focused=False))
        self.bind("<Key-space>", self._key)
        self.bind("<Return>", self._key)
        self.tooltip = Tooltip(self, tip, pal) if tip else None

    @property
    def P(self):
        return self.pal or T

    def _on_configure(self, e):
        self._size = (e.width, e.height)
        self.draw()

    def _icon_w(self):
        if not self.icon:
            return 0
        if self.icon in ("recdot", "stopsq"):
            return px(12)
        return self.icon_font.measure(self.icon)

    def _content_w(self):
        gap = px(8) if self.icon and self.text else 0
        w = self._icon_w() + gap + (self.font.measure(self.text) if self.text else 0)
        if self.chevron:
            w += px(8) + F.icon_xs.measure(G["chevron"])
        return w

    def _resize(self):
        h = int(self["height"])
        if self.fixed_w:
            w = self.fixed_w
        elif self.text or self.chevron:
            w = self._content_w() + 2 * self.pad
        else:
            w = h
        self.configure(width=w)

    def _set(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        self.draw()

    def _release(self, _e):
        fire = self.pressed and self.hover and self.enabled
        self._set(pressed=False)
        if fire and self.command:
            self.command()

    def _key(self, _e):
        if self.enabled and self.command:
            self.command()
        return "break"

    def invoke(self):
        if self.enabled and self.command:
            self.command()

    def restyle(self, text=None, icon=None, kind=None, enabled=None, tip=None, fg=None):
        if text is not None:
            self.text = text
        if icon is not None:
            self.icon = icon
        if kind is not None:
            self.kind = kind
        if fg is not None:
            self.fg = fg or None
        if enabled is not None:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
        if tip is not None and self.tooltip:
            self.tooltip.set(tip)
        self._resize()
        self.draw()

    def _look(self):
        """(background image or None, foreground colour)"""
        P, k = self.P, self.kind
        w, h = self._size or (int(self["width"]), int(self["height"]))
        state = "base"
        if self.enabled and self.hover:
            state = "lo" if self.pressed else "hi"
        r = self.radius
        if k == "primary":
            g = P["grad"]
            if state == "hi":
                g = (mix(g[0], "#ffffff", 0.12), mix(g[1], "#ffffff", 0.12))
            elif state == "lo":
                g = (mix(g[0], "#000000", 0.12), mix(g[1], "#000000", 0.12))
            if not self.enabled:
                g = (mix(g[0], P["bg"], 0.5), mix(g[1], P["bg"], 0.5))
            return shape(w, h, r, grad=g), P["on_accent"]
        if k == "standard":
            fill = {"base": P["ctl"], "hi": P["ctl_hi"], "lo": P["ctl_lo"]}[state]
            return shape(w, h, r, fill=fill, stroke=P["stroke"]), P["text"]
        if k == "on":
            fill = {"base": P["tint"], "hi": P["tint_hi"], "lo": P["tint"]}[state]
            return shape(w, h, r, fill=fill), P["accent"]
        if k == "danger":
            fill = {"base": None, "hi": P["tint"], "lo": P["tint_hi"]}[state]
            return (shape(w, h, r, fill=fill) if fill else None), P["bad"]
        fill = {"base": None, "hi": P["subtle_hi"], "lo": P["subtle_lo"]}[state]
        return (shape(w, h, r, fill=fill) if fill else None), P["text"]

    def draw(self):
        self.delete("all")
        w, h = self._size or (int(self["width"]), int(self["height"]))
        img, fg = self._look()
        if self.fg:
            fg = self.fg
        if not self.enabled:
            fg = self.P["dim"] if self.kind != "primary" else mix(self.P["on_accent"], self.P["bg"], 0.4)
        if img is not None:
            self.create_image(0, 0, image=img, anchor="nw")
        if self.focused and KEYBOARD_NAV:
            self.create_image(0, 0, image=shape(w, h, self.radius, stroke=self.P["text"], sw=max(1.0, S * 1.5)),
                              anchor="nw")
        gap = px(8) if self.icon and self.text else 0
        cw = self._content_w()
        x = (w - cw) / 2 if (self.fixed_w or not (self.text or self.chevron)) else self.pad
        cy = h / 2
        iw = self._icon_w()
        if self.icon == "recdot":
            d = px(12)
            dot = "#ffffff" if self.kind == "primary" else self.P["accent"]
            self.create_image(x, cy, image=circle(d, fill=dot), anchor="w")
        elif self.icon == "stopsq":
            d = px(11)
            self.create_image(x + iw / 2, cy, image=shape(d, d, px(2.5), fill=fg))
        elif self.icon:
            self.create_text(x + iw / 2, cy, text=self.icon, font=self.icon_font, fill=fg)
        tx = x + iw + gap
        if self.text:
            self.create_text(tx, cy, text=self.text, font=self.font, fill=fg, anchor="w")
            tx += self.font.measure(self.text)
        if self.chevron:
            self.create_text(tx + px(8), cy + px(1), text=G["chevron"], font=F.icon_xs, fill=self.P["sub"]
                             if self.enabled else fg, anchor="w")


class Divider(tk.Frame):
    def __init__(self, master, vertical=True, length=20, pal=None):
        P = pal or T
        if vertical:
            super().__init__(master, bg=P["stroke"], width=max(1, px(1)), height=px(length))
        else:
            super().__init__(master, bg=P["stroke"], height=max(1, px(1)))


# ------------------------------------------------------------------ switch
class Switch(tk.Frame):
    """Windows 11 toggle switch. state_text: show On/Off to its left (settings rows); label: text to its
    right."""

    def __init__(self, master, value, command, label=None, state_text=False, pal=None, tip=None):
        bg = master.cget("bg")
        super().__init__(master, bg=bg, cursor="hand2", takefocus=1)
        self.value, self.command, self.pal, self.hover = bool(value), command, pal, False
        self.focused = False
        P = pal or T
        self.state_lbl = None
        if state_text:
            self.state_lbl = tk.Label(self, text="", bg=bg, fg=P["text"], font=F.body, cursor="hand2", width=3,
                                      anchor="e")
            self.state_lbl.pack(side="left", padx=(0, px(10)))
        self.c = tk.Canvas(self, width=px(40), height=px(20), bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.c.pack(side="left")
        self.lbl = None
        if label:
            self.lbl = tk.Label(self, text=label, bg=bg, fg=P["text"], font=F.body, cursor="hand2")
            self.lbl.pack(side="left", padx=(px(10), 0))
        for wdg in (self, self.c, self.lbl, self.state_lbl):
            if wdg is not None:
                wdg.bind("<ButtonRelease-1>", self._flip)
                wdg.bind("<Enter>", lambda e: self._hov(True))
                wdg.bind("<Leave>", lambda e: self._hov(False))
        self.bind("<Key-space>", self._flip)
        self.bind("<FocusIn>", lambda e: self._foc(True))
        self.bind("<FocusOut>", lambda e: self._foc(False))
        if tip:
            Tooltip(self.c, tip, pal)
        self.draw()

    def _hov(self, v):
        self.hover = v
        self.draw()

    def _foc(self, v):
        self.focused = v
        self.draw()

    def set(self, value):
        self.value = bool(value)
        self.draw()

    def draw(self):
        P = self.pal or T
        c, w, h = self.c, px(40), px(20)
        c.delete("all")
        if self.value:
            g = P["grad"] if not self.hover else (mix(P["grad"][0], "#ffffff", 0.12), mix(P["grad"][1], "#ffffff", 0.12))
            c.create_image(0, 0, image=shape(w, h, h / 2, grad=g), anchor="nw")
            k = px(12)
            c.create_image(w - px(4) - k, (h - k) / 2, image=circle(k, fill="#ffffff"), anchor="nw")
        else:
            fill = P["subtle_hi"] if self.hover else None
            c.create_image(0, 0, image=shape(w, h, h / 2, fill=fill, stroke=P["sub"], sw=max(1.0, S)), anchor="nw")
            k = px(10)
            c.create_image(px(5), (h - k) / 2, image=circle(k, fill=P["sub"]), anchor="nw")
        if self.focused and KEYBOARD_NAV:
            c.create_image(0, 0, image=shape(w, h, h / 2, stroke=P["text"], sw=max(1.0, S * 1.5)), anchor="nw")
        if self.state_lbl is not None:
            self.state_lbl.configure(text="On" if self.value else "Off")

    def _flip(self, _e=None):
        self.value = not self.value
        self.draw()
        self.command(self.value)
        return "break"


# ------------------------------------------------------------------ segmented control
class Segmented(tk.Canvas):
    def __init__(self, master, options, value, command, height=32, pal=None, min_seg=48):
        super().__init__(master, height=px(height), highlightthickness=0, bd=0, bg=master.cget("bg"),
                         cursor="hand2", takefocus=1)
        self.options, self.value, self.command, self.pal, self.hover_i = options, value, command, pal, -1
        self.seg_w = [max(px(min_seg), F.strong.measure(lbl) + px(26)) for _, lbl in options]
        self.inset = px(3)
        self.configure(width=sum(self.seg_w) + 2 * self.inset)
        self.bind("<Motion>", lambda e: self._hover(self._index_at(e.x)))
        self.bind("<Leave>", lambda e: self._hover(-1))
        self.bind("<ButtonRelease-1>", self._click)
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Left>", lambda e: self._step(-1))
        self.bind("<Right>", lambda e: self._step(1))
        self.bind("<FocusIn>", lambda e: self.draw())
        self.bind("<FocusOut>", lambda e: self.draw())

    def _index_at(self, x):
        cx = self.inset
        for i, w in enumerate(self.seg_w):
            if cx <= x < cx + w:
                return i
            cx += w
        return -1

    def _hover(self, i):
        if i != self.hover_i:
            self.hover_i = i
            self.draw()

    def _choose(self, i):
        if 0 <= i < len(self.options) and self.options[i][0] != self.value:
            self.value = self.options[i][0]
            self.draw()
            self.command(self.value)

    def _click(self, e):
        self._choose(self._index_at(e.x))

    def _step(self, d):
        i = next((k for k, (v, _) in enumerate(self.options) if v == self.value), 0)
        self._choose(min(max(i + d, 0), len(self.options) - 1))

    def set(self, value):
        self.value = value
        self.draw()

    def draw(self):
        P = self.pal or T
        self.delete("all")
        w, h = int(self["width"]), int(self["height"])
        self.create_image(0, 0, image=shape(w, h, px(7), fill=P["field"], stroke=P["stroke"]), anchor="nw")
        cx, ins = self.inset, self.inset
        for i, ((val, lbl), sw) in enumerate(zip(self.options, self.seg_w)):
            on = val == self.value
            if on:
                self.create_image(cx, ins, image=shape(sw, h - 2 * ins, px(5), fill=P["ctl"], stroke=P["stroke_hi"]),
                                  anchor="nw")
                bw = px(14)
                self.create_image(cx + (sw - bw) / 2, h - ins - px(4), image=shape(bw, px(3), px(1.5), grad=P["grad"]),
                                  anchor="nw")
            elif i == self.hover_i:
                self.create_image(cx, ins, image=shape(sw, h - 2 * ins, px(5), fill=P["subtle_hi"]), anchor="nw")
            self.create_text(cx + sw / 2, h / 2 - (px(1) if on else 0), text=lbl, font=F.strong if on else F.body,
                             fill=P["text"] if on or i == self.hover_i else P["sub"])
            cx += sw
        if self.focus_get() is self and KEYBOARD_NAV:
            self.create_image(0, 0, image=shape(w, h, px(7), stroke=P["text"], sw=max(1.0, S * 1.5)), anchor="nw")


# ------------------------------------------------------------------ menus
class PopupMenu:
    """Windows 11 style menu below (or above) a widget, or at a point.

    items: dicts with label and command, and optionally icon (glyph), desc (a second line), checked,
    enabled and right (text on the right, such as a shortcut); or {"header": text}; or {"sep": True}."""
    current = None

    def __init__(self, anchor, items, pal=None, min_width=210, at=None, on_close=None, align="left"):
        if PopupMenu.current is not None:
            PopupMenu.current.close()
        PopupMenu.current = self
        self.anchor, self.on_close, self.align = anchor, on_close, align
        P = self.P = pal or T
        self.top = top = tk.Toplevel(anchor.winfo_toplevel())
        top.withdraw()
        top.overrideredirect(True)
        top.attributes("-topmost", True)
        top.title(f"{APP_NAME} menu")
        top.configure(bg=P["menu"])
        has_check = any("checked" in it for it in items)
        has_icon = any(it.get("icon") for it in items)
        self.x_check = px(8)
        self.x_icon = self.x_check + (px(24) if has_check else px(4))
        self.x_text = self.x_icon + (px(30) if has_icon else 0)
        width, y, rows = px(min_width), px(4), []
        for it in items:
            if it.get("sep"):
                h = px(9)
            elif "header" in it:
                h = px(30) if rows else px(26)
                width = max(width, self.x_check + px(6) + F.caption_strong.measure(it["header"]) + px(16))
            else:
                h = px(50) if it.get("desc") else px(34)
                tw = max(F.body.measure(it["label"]), F.caption.measure(it.get("desc", "")))
                if it.get("right"):
                    tw += F.caption.measure(it["right"]) + px(28)
                width = max(width, self.x_text + tw + px(22))
            rows.append((y, h, it))
            y += h
        self.rows, self.W, self.H = rows, width, y + px(4)
        self.c = c = tk.Canvas(top, width=self.W, height=self.H, bg=P["menu"], highlightthickness=0, bd=0)
        c.pack()
        self.hl = c.create_image(0, 0, anchor="nw", state="hidden")
        self.hover = -1
        self._draw()
        c.bind("<Motion>", lambda e: self._set_hover(self._row_at(e.y)))
        c.bind("<Leave>", lambda e: self._set_hover(-1))
        c.bind("<ButtonRelease-1>", lambda e: self._activate(self._row_at(e.y)))
        top.bind("<ButtonPress>", self._press, add="+")
        top.bind("<Escape>", lambda e: self.close())
        top.bind("<Up>", lambda e: self._move(-1))
        top.bind("<Down>", lambda e: self._move(1))
        top.bind("<Return>", lambda e: self._activate(self.hover))
        top.bind("<space>", lambda e: self._activate(self.hover))
        top.bind("<FocusOut>", lambda e: top.after(30, self._check_focus))
        self._place(at)
        top.deiconify()
        top.update_idletasks()  # Tk creates the real window when it is first mapped
        try:
            hwnd = int(top.wm_frame(), 16)
            winapi.make_tool_window(hwnd, no_activate=False)  # first: its frame change resets the corners
            winapi.style_window(hwnd, dark=P["name"] == "dark", corners=2)
            winapi.set_border_color(hwnd, hexint(P["stroke"]))
        except Exception:
            pass
        try:
            top.grab_set()
        except tk.TclError:
            pass
        top.focus_force()

    def _place(self, at):
        if at:
            x, y = at
            above_y = y - self.H
        else:
            ax, ay = self.anchor.winfo_rootx(), self.anchor.winfo_rooty()
            x = ax if self.align == "left" else ax + self.anchor.winfo_width() - self.W
            y = ay + self.anchor.winfo_height() + px(4)
            above_y = ay - self.H - px(4)
        m = winapi.monitor_at(winapi.enum_monitors(), x, y)
        if y + self.H > m.bottom - px(8) and above_y >= m.top:
            y = above_y
        x = min(max(x, m.left + px(4)), m.right - self.W - px(4))
        self.top.geometry(f"{self.W}x{self.H}+{x}+{max(y, m.top + px(4))}")

    def _row_at(self, y):
        for i, (ry, h, it) in enumerate(self.rows):
            if ry <= y < ry + h:
                return i
        return -1

    def _selectable(self, i):
        if not 0 <= i < len(self.rows):
            return False
        it = self.rows[i][2]
        return "label" in it and it.get("enabled", True)

    def _set_hover(self, i):
        if not self._selectable(i):
            i = -1
        self.hover = i
        if i < 0:
            self.c.itemconfigure(self.hl, state="hidden")
            return
        y, h, _ = self.rows[i]
        img = shape(self.W - px(8), h - px(2), px(4), fill=self.P["menu_hi"])
        self.c.itemconfigure(self.hl, image=img, state="normal")
        self.c.coords(self.hl, px(4), y + px(1))
        self.c._hl_img = img

    def _move(self, d):
        n = len(self.rows)
        i = self.hover
        for _ in range(n):
            i = (i + d) % n if i >= 0 else (0 if d > 0 else n - 1)
            if self._selectable(i):
                self._set_hover(i)
                return

    def _draw(self):
        c, P = self.c, self.P
        for y, h, it in self.rows:
            if it.get("sep"):
                c.create_line(px(4), y + h // 2, self.W - px(4), y + h // 2, fill=P["sep"])
                continue
            if "header" in it:
                c.create_text(self.x_check + px(6), y + h - px(9), text=it["header"], font=F.caption_strong,
                              fill=P["sub"], anchor="sw")
                continue
            en = it.get("enabled", True)
            fg = P["text"] if en else P["dim"]
            cy = y + (px(16) if it.get("desc") else h // 2)
            if it.get("checked"):
                c.create_text(self.x_check + px(9), cy, text=G["check"], font=F.icon_s, fill=P["accent"])
            if it.get("icon"):
                c.create_text(self.x_icon + px(11), cy, text=it["icon"], font=F.icon,
                              fill=(P["accent"] if it.get("checked") else fg) if en else P["dim"])
            c.create_text(self.x_text, cy, text=it["label"], font=F.body, fill=fg, anchor="w")
            if it.get("desc"):
                c.create_text(self.x_text, cy + px(18), text=it["desc"], font=F.caption, fill=P["sub"], anchor="w")
            if it.get("right"):
                c.create_text(self.W - px(14), cy, text=it["right"], font=F.caption, fill=P["sub"], anchor="e")
        c.tag_lower(self.hl)

    def _activate(self, i):
        if not self._selectable(i):
            return
        cmd = self.rows[i][2].get("command")
        self.close()
        if cmd:
            cmd()

    def _press(self, e):
        x, y = e.x_root - self.top.winfo_rootx(), e.y_root - self.top.winfo_rooty()
        if not (0 <= x < self.W and 0 <= y < self.H):
            self.close()

    def _check_focus(self):
        try:
            if self.top.winfo_exists() and self.top.focus_get() is None:
                self.close()
        except (tk.TclError, KeyError):
            self.close()

    def close(self):
        if PopupMenu.current is self:
            PopupMenu.current = None
        try:
            self.top.grab_release()
            self.top.destroy()
        except tk.TclError:
            pass
        if self.on_close:
            cb, self.on_close = self.on_close, None
            cb()


# ------------------------------------------------------------------ info bar
class Banner(tk.Frame):
    """Windows 11 style info bar: icon, title, message, action buttons and a close button."""
    KIND = {"info": ("info", "bar_info", "info"), "success": ("done", "bar_good", "good"),
            "warning": ("warn", "bar_warn", "warn"), "error": ("error", "bar_bad", "bad")}

    def __init__(self, master, on_hide=None):
        super().__init__(master, bg=T["bg"])
        self.bgc = tk.Canvas(self, bg=T["bg"], highlightthickness=0, bd=0)
        self.bgc.place(x=0, y=0, relwidth=1, relheight=1)
        self.inner, self.msg, self.job, self.kind, self.on_hide = None, None, None, "info", on_hide
        self.bind("<Configure>", self._redraw)

    def show(self, kind, title, text="", actions=(), timeout=None):
        icon, bar, col = self.KIND[kind]
        self.kind = kind
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.inner is not None:
            self.inner.destroy()
        bg = T[bar]
        f = self.inner = tk.Frame(self, bg=bg)
        f.pack(fill="x", padx=px(12), pady=px(9))
        tk.Label(f, text=G[icon], font=F.icon, fg=T[col], bg=bg).pack(side="left", anchor="n", padx=(0, px(10)),
                                                                     pady=(px(3), 0))
        right = tk.Frame(f, bg=bg)
        right.pack(side="right", anchor="n")
        Button(right, icon=G["close"], kind="subtle", height=28, width=28, icon_font=F.icon_xs,
               command=self.hide, tip="Close").pack(side="right")
        for action in reversed(list(actions)):  # (label, command) or (label, command, kind)
            label, fn = action[0], action[1]
            Button(right, text=label, kind=action[2] if len(action) > 2 else "standard", height=28, pad=10,
                   font=F.body, command=fn).pack(side="right", padx=(0, px(6)))
        texts = tk.Frame(f, bg=bg)
        texts.pack(side="left", fill="x", expand=True)
        tk.Label(texts, text=title, font=F.strong, fg=T["text"], bg=bg, anchor="w", justify="left").pack(fill="x")
        self.msg = None
        if text:
            self.msg = tk.Label(texts, text=text, font=F.body, fg=T["text"], bg=bg, anchor="w", justify="left")
            self.msg.pack(fill="x")
            texts.bind("<Configure>", lambda e: self.msg.configure(wraplength=max(px(120), e.width)))
        if timeout:
            self.job = self.after(int(timeout * 1000), self.hide)
        self._redraw()

    def set_text(self, text):
        """Change the message without rebuilding the bar (progress updates)."""
        if self.msg is not None:
            try:
                self.msg.configure(text=text)
            except tk.TclError:
                pass

    def hide(self):
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        if self.on_hide:
            self.on_hide()

    def _redraw(self, _e=None):
        self.bgc.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w > 2 and h > 2:
            bar = self.KIND[self.kind][1]
            self.bgc.create_image(0, 0, image=shape(w, h, px(8), fill=T[bar], stroke=T["stroke"]), anchor="nw")


# ------------------------------------------------------------------ scrolling
class ScrollFrame(tk.Frame):
    """A vertically scrolling frame: put widgets in `.inner`. The thin scroll bar shows only when needed."""

    def __init__(self, master, bg=None):
        bg = bg or T["bg"]
        super().__init__(master, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", style="Thin.Vertical.TScrollbar", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self.win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self._sb_set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=(0, 0, e.width, e.height)))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self._sb_shown = False
        on_wheel(self, lambda e: self.canvas.yview_scroll(int(-e.delta / 40), "units"))

    def _sb_set(self, lo, hi):
        need = float(lo) > 0.0 or float(hi) < 1.0
        if need and not self._sb_shown:
            self.sb.pack(side="right", fill="y", padx=(0, px(3)), pady=px(4))
            self._sb_shown = True
        elif not need and self._sb_shown:
            self.sb.pack_forget()
            self._sb_shown = False
        self.sb.set(lo, hi)

    def scroll_to(self, widget):
        self.update_idletasks()
        y = widget.winfo_rooty() - self.inner.winfo_rooty()
        total = max(1, self.inner.winfo_height())
        self.canvas.yview_moveto(max(0.0, (y - px(12)) / total))


def keycaps(canvas, x, y, keys, pal=None, h=None) -> int:
    """Draw keyboard keys ('Ctrl', 'Alt', 'R') like Windows does; returns the x after the last one."""
    P = pal or T
    h = h or px(26)
    for k in keys:
        w = max(h, F.caption_strong.measure(k) + px(16))
        canvas.create_image(x, y, image=shape(w, h, px(5), fill=P["ctl"], stroke=P["stroke_hi"]), anchor="nw")
        canvas.create_text(x + w / 2, y + h / 2, text=k, font=F.caption_strong, fill=P["text"])
        x += w + px(5)
    return x - px(5)
