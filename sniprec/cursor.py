"""Where the mouse pointer goes and when its buttons are pressed during a recording (for auto zoom).

A thread reads the pointer position (GetCursorPos) and the left, right and middle buttons
(GetAsyncKeyState) 125 times a second and keeps a sample only when something changed. Times are
wall-clock microseconds (winapi.wall_us), the clock the recorder stamps video frames with, so
timeline() can place every sample on the saved video. The keyboard is never read.

Presses on SnipRec's own windows (the recording bar's pause, stop and discard buttons) are marked,
and so are their releases, so they never cause a zoom (the bar is in a full-screen recording's area,
though never in its video).
"""
from __future__ import annotations

import os
import threading
import time
from array import array

from . import winapi

BUTTONS = ((1, 0x01), (2, 0x02), (3, 0x04))  # (number, virtual key): left, right, middle
INTERVAL = 0.008  # seconds between samples


class CursorTracker(threading.Thread):
    def __init__(self, interval: float = INTERVAL):
        super().__init__(daemon=True, name="cursor")
        self.interval = interval
        self.move_t, self.move_x, self.move_y = array("q"), array("i"), array("i")  # wall µs, screen px
        self.clicks: list[tuple] = []  # (wall µs, button, down, x, y, on_own_window)
        self._running = True
        self._pid = os.getpid()

    def stop(self):
        self._running = False
        if self.is_alive() and threading.current_thread() is not self:
            self.join(1.0)

    def run(self):
        last = None
        held = {b: False for b, _ in BUTTONS}
        own = {b: False for b, _ in BUTTONS}  # was the button's last press on a SnipRec window?
        while self._running:
            now = winapi.wall_us()
            try:
                x, y = winapi.cursor_pos()
            except OSError:  # no desktop (locked screen, secure desktop): keep the last position
                time.sleep(self.interval)
                continue
            if (x, y) != last:
                last = (x, y)
                self.move_t.append(now)
                self.move_x.append(x)
                self.move_y.append(y)
            for b, vk in BUTTONS:
                down = winapi.key_down(vk)
                if down != held[b]:
                    held[b] = down
                    if down:
                        hwnd = winapi.top_window_at(x, y)
                        own[b] = bool(hwnd) and winapi.window_pid(hwnd) == self._pid
                    self.clicks.append((now, b, down, x, y, own[b]))  # a release goes with its press
            time.sleep(self.interval)

    def timeline(self, spans: list[tuple[int, float]], rect: tuple) -> dict:
        """The samples placed on the saved video.

        spans: (go_us, seconds) of every kept piece, in order: the video is these pieces back to back.
        rect: the recorded area (x, y, w, h) in screen pixels. Positions become fractions of it (0-1;
        below 0 or above 1 when the pointer was outside it). A button held across a pause is released
        where the piece ends and pressed again where the next one starts.
        """
        rx, ry, rw, rh = rect
        mt, mx, my = self.move_t, self.move_x, self.move_y
        clicks = sorted((c for c in self.clicks if not c[5]), key=lambda c: c[0])
        moves: list[list] = []
        events: list[list] = []

        def pos(i):
            return round((mx[i] - rx) / rw, 5), round((my[i] - ry) / rh, 5)

        offset = 0.0
        mi = ci = 0
        held: dict[int, tuple] = {}  # button -> (x, y) of its press
        for go_us, secs in spans:
            end_us = go_us + round(secs * 1e6)
            while mi < len(mt) and mt[mi] < go_us:  # pointer at the start of the piece: the last move before it
                mi += 1
            if mi > 0:
                moves.append([round(offset, 4), *pos(mi - 1)])
            while ci < len(clicks) and clicks[ci][0] < go_us:  # buttons pressed while paused or before the start
                _, b, down, x, y, _ = clicks[ci]
                if down:
                    held[b] = (x, y)
                else:
                    held.pop(b, None)
                ci += 1
            for b, (x, y) in sorted(held.items()):
                events.append([round(offset, 4), b, 1, round((x - rx) / rw, 5), round((y - ry) / rh, 5)])
            while mi < len(mt) and mt[mi] < end_us:
                moves.append([round(offset + (mt[mi] - go_us) / 1e6, 4), *pos(mi)])
                mi += 1
            while ci < len(clicks) and clicks[ci][0] < end_us:
                t_us, b, down, x, y, _ = clicks[ci]
                if down:
                    held[b] = (x, y)
                else:
                    held.pop(b, None)
                events.append([round(offset + (t_us - go_us) / 1e6, 4), b, 1 if down else 0,
                               round((x - rx) / rw, 5), round((y - ry) / rh, 5)])
                ci += 1
            offset += secs
            for b, (x, y) in sorted(held.items()):  # still held when the piece ends
                events.append([round(offset, 4), b, 0, round((x - rx) / rw, 5), round((y - ry) / rh, 5)])
        return {"version": 1, "duration": round(offset, 4), "rect": list(rect), "moves": moves, "clicks": events}
