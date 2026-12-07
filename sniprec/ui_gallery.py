"""The recordings gallery on SnipRec's main window.

Library finds the recordings in the save folder (newest first) and caches their length, frame rate,
size and a thumbnail in %LOCALAPPDATA%\\SnipRec\\thumbs, working in the background. Gallery shows them
as cards: click to play, right-click (or the ... button) for Show in folder, Copy and Delete.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageOps

from . import autozoom, engine
from . import uikit as kit
from .uikit import G, T, px

MAX_ITEMS = 60
THUMB_W = 480


def fmt_time(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def probe(ffprobe: str, path: str) -> dict | None:
    meta = engine.ffprobe_json(ffprobe, path)
    v = next((s for s in meta.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        return None
    try:
        num, den = (v.get("avg_frame_rate") or "0/1").split("/")
        fps = round(int(num) / max(1, int(den)))
    except (ValueError, ZeroDivisionError):
        fps = 0
    try:
        dur = float(meta.get("format", {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return dict(duration=dur, fps=fps, width=v.get("width"), height=v.get("height"))


def make_thumb(ffmpeg: str, path: str, duration: float, out: str) -> bool:
    at = min(1.0, max(0.0, (duration or 0) / 2))
    try:
        r = subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", path, "-frames:v", "1",
                            "-vf", f"scale={THUMB_W}:-2", "-q:v", "4", out],
                           capture_output=True, timeout=20, creationflags=engine.CREATE_NO_WINDOW)
        return r.returncode == 0 and os.path.isfile(out)
    except (OSError, subprocess.SubprocessError):
        return False


class Library:
    """Recordings in a folder with their details and thumbnails; results arrive through `post`."""

    def __init__(self, post):
        self.post = post
        self.dir = os.path.join(engine.log_dir(), "thumbs")
        os.makedirs(self.dir, exist_ok=True)
        self.index_path = os.path.join(self.dir, "index.json")
        try:
            with open(self.index_path, encoding="utf-8") as f:
                self.index = json.load(f)
        except (OSError, ValueError):
            self.index = {}
        self.lock = threading.Lock()
        self.gen = 0
        self.ffmpeg = self.ffprobe = None

    @staticmethod
    def key(path, st) -> str:
        return f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{int(st.st_mtime)}"

    def refresh(self, folder: str):
        self.gen += 1
        threading.Thread(target=self._scan, args=(self.gen, folder), daemon=True, name="library").start()

    def _scan(self, gen, folder):
        entries = []
        for p in glob.glob(os.path.join(glob.escape(folder), "*.mp4")):
            try:
                st = os.stat(p)
            except OSError:
                continue
            entries.append((st.st_mtime, p, st))
        entries.sort(key=lambda e: e[0], reverse=True)
        items = []
        for mtime, p, st in entries[:MAX_ITEMS]:
            k = self.key(p, st)
            with self.lock:
                meta = dict(self.index.get(k, {}))
            thumb = meta.get("thumb")
            thumb = os.path.join(self.dir, thumb) if thumb and os.path.isfile(os.path.join(self.dir, thumb)) else None
            items.append(dict(path=p, key=k, name=os.path.splitext(os.path.basename(p))[0], mtime=mtime,
                              size=st.st_size, duration=meta.get("duration"), fps=meta.get("fps"),
                              width=meta.get("width"), height=meta.get("height"), thumb=thumb))
        self.post(("lib_items", gen, folder, items, len(entries)))
        changed = False
        for it in items:
            if gen != self.gen:
                break
            if it["duration"] is None and self.ffprobe:
                meta = probe(self.ffprobe, it["path"])
                if meta:
                    changed = True
                    it.update(meta)
                    with self.lock:
                        self.index.setdefault(it["key"], {}).update(meta)
                    self.post(("lib_item", gen, it["path"], meta))
            if it["thumb"] is None and self.ffmpeg:
                name = hashlib.sha1(it["key"].encode("utf-8")).hexdigest()[:16] + ".jpg"
                out = os.path.join(self.dir, name)
                if make_thumb(self.ffmpeg, it["path"], it.get("duration") or 0, out):
                    changed = True
                    with self.lock:
                        self.index.setdefault(it["key"], {})["thumb"] = name
                    self.post(("lib_item", gen, it["path"], {"thumb": out}))
        if changed:
            self._save()

    def _save(self):
        with self.lock:
            data = dict(self.index)
        if len(data) > 400:  # forget recordings that are gone, and their thumbnails
            for k in [k for k in data if not os.path.exists(k.split("|", 1)[0])]:
                t = data.pop(k).get("thumb")
                if t:
                    try:
                        os.remove(os.path.join(self.dir, t))
                    except OSError:
                        pass
            with self.lock:
                self.index = dict(data)
        tmp = self.index_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.index_path)
        except OSError:
            pass


class Gallery(tk.Frame):
    """Recording cards in a grid that reflows with the window width and scrolls."""

    def __init__(self, master, app):
        super().__init__(master, bg=T["bg"])
        self.app = app
        self.items: list[dict] = []
        self.total = 0
        self.loaded = False
        self.photos: dict = {}
        self.pil: dict = {}
        self.cards: list = []  # (x0, y0, x1, y1, item, thumb_h, tag)
        self.hover = None
        self.hover_menu = False
        self.geom = None
        self._job = None
        self.canvas = c = tk.Canvas(self, bg=T["bg"], highlightthickness=0, bd=0, yscrollincrement=px(24))
        self.sb = ttk.Scrollbar(self, orient="vertical", style="Thin.Vertical.TScrollbar", command=c.yview)
        c.configure(yscrollcommand=self._sb_set)
        c.pack(side="left", fill="both", expand=True)
        self._sb_shown = False
        c.bind("<Configure>", lambda e: self._schedule())
        c.bind("<Motion>", self._motion)
        c.bind("<Leave>", lambda e: self._set_hover(None, False))
        c.bind("<ButtonRelease-1>", self._click)
        c.bind("<ButtonRelease-3>", self._context)
        kit.on_wheel(self, lambda e: c.yview_scroll(int(-e.delta / 60) or (-1 if e.delta > 0 else 1), "units"))

    # -- data
    def set_items(self, items, total):
        self.items, self.total, self.loaded = items, total, True
        keep = {it.get("thumb") for it in items}
        self.pil = {k: v for k, v in self.pil.items() if k in keep}
        self._schedule()

    def update_item(self, path, fields):
        for it in self.items:
            if it["path"] == path:
                it.update(fields)
                self._redraw(path)
                return

    # -- layout
    def _schedule(self):
        if self._job is None:
            self._job = self.after(30, self._layout)

    def _sb_set(self, lo, hi):
        need = float(lo) > 0.0 or float(hi) < 1.0
        if need != self._sb_shown:
            if need:
                self.sb.pack(side="right", fill="y", padx=(px(4), 0))
            else:
                self.sb.pack_forget()
            self._sb_shown = need
        self.sb.set(lo, hi)

    def _layout(self):
        self._job = None
        c = self.canvas
        W, H = c.winfo_width(), c.winfo_height()
        if W < 20:
            return
        c.delete("all")
        self.cards = []
        if not self.items:
            self._empty(W, H)
            c.configure(scrollregion=(0, 0, W, H))
            return
        gap, pad = px(14), px(2)
        cols = max(1, (W - 2 * pad + gap) // (px(196) + gap))
        cw = (W - 2 * pad - (cols - 1) * gap) // cols
        th = int(cw * 9 / 16)
        ch = th + px(52)
        self.geom = (cw, th)
        self.photos = {k: v for k, v in self.photos.items() if k[1:3] == (cw, th)}
        for i, it in enumerate(self.items):
            r, col = divmod(i, cols)
            x, y = pad + col * (cw + gap), pad + r * (ch + gap)
            tag = f"card{i}"
            self.cards.append((x, y, x + cw, y + ch, it, th, tag))
            self._draw_card(it, x, y, cw, th, tag)
        rows = (len(self.items) + cols - 1) // cols
        c.configure(scrollregion=(0, 0, W, max(H, pad + rows * (ch + gap))))

    def _photo(self, it, w, h):
        t = it.get("thumb")
        if not t:
            return None
        key = (it["path"], w, h, t)
        ph = self.photos.get(key)
        if ph is not None:
            return ph
        img = self.pil.get(t)
        if img is None:
            try:
                with Image.open(t) as f:
                    img = f.convert("RGB")
            except OSError:
                return None
            self.pil[t] = img
        if img.width / max(1, img.height) < 1.25:  # portrait or square: show all of it on a dark backdrop
            back = Image.new("RGB", (w, h), (17, 17, 17))
            fitted = ImageOps.contain(img, (w, h), Image.LANCZOS)
            back.paste(fitted, ((w - fitted.width) // 2, (h - fitted.height) // 2))
            img = back
        ph = self.photos[key] = kit.rounded_photo(img, w, h, px(8))
        return ph

    def _meta(self, it):
        bits = []
        if it.get("fps"):
            bits.append(f"{it['fps']} fps")
        if it.get("width") and it.get("height"):
            bits.append(f"{it['width']}×{it['height']}")
        bits.append(fmt_size(it.get("size") or 0))
        return "  ·  ".join(bits)

    def _draw_card(self, it, x, y, w, th, tag):
        c, P, F = self.canvas, T, kit.F
        hov = it["path"] == self.hover
        r = px(8)
        ph = self._photo(it, w, th)
        if ph is not None:
            c.create_image(x, y, image=ph, anchor="nw", tags=tag)
        else:
            c.create_image(x, y, image=kit.shape(w, th, r, fill=P["field"], stroke=P["stroke"]), anchor="nw", tags=tag)
            c.create_text(x + w / 2, y + th / 2, text=G["video"], font=F.icon_xl, fill=P["dim"], tags=tag)
        if it.get("duration"):
            txt = fmt_time(it["duration"])
            bw, bh = F.caption_strong.measure(txt) + px(12), px(20)
            bx, by = x + w - px(7) - bw, y + th - px(7) - bh
            c.create_image(bx, by, image=kit.shape(bw, bh, px(5), fill="#000000", alpha=0.62), anchor="nw", tags=tag)
            c.create_text(bx + bw / 2, by + bh / 2, text=txt, font=F.caption_strong, fill="#ffffff", tags=tag)
        if autozoom.is_copy(it["path"]):
            label = "Auto zoom"
            iw = F.icon_xs.measure(G["zoom"])
            bw, bh = iw + px(5) + F.caption_strong.measure(label) + px(14), px(20)
            bx, by = x + px(7), y + th - px(7) - bh
            c.create_image(bx, by, image=kit.shape(bw, bh, px(5), fill="#000000", alpha=0.62), anchor="nw", tags=tag)
            c.create_text(bx + px(7), by + bh / 2, text=G["zoom"], font=F.icon_xs, fill="#ffffff", anchor="w", tags=tag)
            c.create_text(bx + px(7) + iw + px(5), by + bh / 2, text=label, font=F.caption_strong, fill="#ffffff",
                          anchor="w", tags=tag)
        if self.app.is_new(it["path"]):
            c.create_image(x, y, image=kit.shape(w, th, r, stroke=P["accent"], sw=2 * kit.S), anchor="nw", tags=tag)
            bw, bh = F.caption_strong.measure("New") + px(14), px(20)
            c.create_image(x + px(7), y + px(7), image=kit.shape(bw, bh, bh / 2, grad=P["grad"]), anchor="nw", tags=tag)
            c.create_text(x + px(7) + bw / 2, y + px(7) + bh / 2, text="New", font=F.caption_strong, fill="#ffffff",
                          tags=tag)
        if hov:
            c.create_image(x, y, image=kit.shape(w, th, r, fill="#000000", alpha=0.30), anchor="nw", tags=tag)
            d = px(46)
            c.create_image(x + w / 2, y + th / 2, image=kit.circle(d, fill="#ffffff", alpha=0.94), tags=tag)
            c.create_text(x + w / 2 + px(2), y + th / 2, text=G["play_solid"], font=F.icon_l, fill="#1a1a1a", tags=tag)
            md = px(30)
            mx, my = x + w - px(7) - md, y + px(7)
            c.create_image(mx, my, image=kit.circle(md, fill="#000000", alpha=0.78 if self.hover_menu else 0.55),
                           anchor="nw", tags=tag)
            c.create_text(mx + md / 2, my + md / 2, text=G["more"], font=F.icon_s, fill="#ffffff", tags=tag)
        c.create_text(x + px(2), y + th + px(9), text=kit.fit_text(it["name"], F.body, w - px(4)), font=F.body,
                      fill=P["text"], anchor="nw", tags=tag)
        c.create_text(x + px(2), y + th + px(30), text=kit.fit_text(self._meta(it), F.caption, w - px(4)),
                      font=F.caption, fill=P["sub"], anchor="nw", tags=tag)

    def _redraw(self, path):
        for x0, y0, x1, y1, it, th, tag in self.cards:
            if it["path"] == path:
                self.canvas.delete(tag)
                self._draw_card(it, x0, y0, x1 - x0, th, tag)
                return

    def _empty(self, W, H):
        c, P, F = self.canvas, T, kit.F
        cy = max(px(150), H // 2)
        if not hasattr(self, "_brand"):
            self._brand = {}
        d = px(64)
        if d not in self._brand:
            from PIL import ImageTk
            self._brand[d] = ImageTk.PhotoImage(kit.icon_image(d), master=self)
        c.create_image(W / 2, cy - px(62), image=self._brand[d])
        if not self.loaded:
            c.create_text(W / 2, cy, text="Looking for recordings…", font=F.body, fill=P["sub"])
            return
        c.create_text(W / 2, cy + px(2), text="No recordings yet", font=F.heading, fill=P["text"])
        hk = self.app.hotkey_text()
        c.create_text(W / 2, cy + px(38), text=f"Select New or press {hk} to record your screen.\n"
                      "Your recordings will show up here.", font=F.body, fill=P["sub"], justify="center")

    # -- interaction
    def _hit(self, e):
        x, y = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        for x0, y0, x1, y1, it, th, tag in self.cards:
            if x0 <= x < x1 and y0 <= y < y1:
                md = px(30)
                on_menu = x1 - px(7) - md <= x < x1 - px(7) and y0 + px(7) <= y < y0 + px(7) + md
                return it, on_menu
        return None, False

    def _motion(self, e):
        it, on_menu = self._hit(e)
        self._set_hover(it["path"] if it else None, on_menu)

    def _set_hover(self, path, on_menu):
        if path == self.hover and on_menu == self.hover_menu:
            return
        old, self.hover, self.hover_menu = self.hover, path, on_menu
        self.canvas.configure(cursor="hand2" if path else "")
        for p in {old, path} - {None}:
            self._redraw(p)

    def _click(self, e):
        it, on_menu = self._hit(e)
        if it is None:
            return
        if on_menu:
            self.menu(it["path"], (e.x_root, e.y_root))
        else:
            self.app.play(it["path"])

    def _context(self, e):
        it, _ = self._hit(e)
        if it is not None:
            self.menu(it["path"], (e.x_root, e.y_root))

    def menu(self, path, at):
        app = self.app
        items = [
            dict(label="Play", icon=G["play"], command=lambda: app.play(path)),
            dict(label="Show in folder", icon=G["folder_open"], command=lambda: app.reveal(path)),
            dict(label="Copy", icon=G["copy"], desc="Paste it into Premiere, a folder or a chat",
                 command=lambda: app.copy(path)),
        ]
        if app.can_zoom(path):  # recorded with Auto zoom on: another copy, e.g. after changing the zoom level
            items.append(dict(label="Make an auto zoom copy", icon=G["zoom"], desc="With the zoom settings you have now",
                              command=lambda: app.make_zoom_copy(path)))
        items += [{"sep": True}, dict(label="Move to Recycle Bin", icon=G["delete"], command=lambda: app.delete(path))]
        kit.PopupMenu(self.canvas, items, at=at, min_width=230)


def relative_day(ts: float) -> str:
    d = time.localtime(ts)
    today = time.localtime()
    if d[:3] == today[:3]:
        return "Today"
    if time.localtime(time.time() - 86400)[:3] == d[:3]:
        return "Yesterday"
    return time.strftime("%b %d", d).replace(" 0", " ")
