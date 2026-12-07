"""Auto zoom: a second copy of a recording that zooms in where you click and follows the pointer.

The original recording is kept as it is. The rules follow Cap's auto zoom (cap.so); this is an
independent implementation of the same behaviour:

* When to zoom: every mouse press inside the recorded area asks for a zoom from LEAD seconds
  before it until HOLD seconds after its release, so a drag stays zoomed in from start to end.
  Requests less than MERGE_GAP apart join, so a burst of clicks stays zoomed in instead of pumping
  in and out. Presses in the last END_GUARD seconds are ignored, and every zoom is over
  END_MARGIN before the video ends.
* Where to look: while zoomed in, the camera re-aims only when the pointer leaves a box half as
  wide and 70% as tall as the view (a dead zone), so small movements never shake the picture. It
  aims at the middle of where the pointer has been busy, and never past the edges of the video.
* How it moves: the zoom level and the framing glide on a damped spring (no overshoot; about a
  third of a second to cover 90% of the way). Zooming in aims straight at the target, and zooming
  out never pans.

The camera path is worked out for every frame here. FFmpeg then crops and scales each frame
(libplacebo on the GPU via Vulkan, or the perspective filter on the CPU) and re-encodes the
picture; the sound is copied as it is.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time

from . import engine, winapi

LEAD = 0.3         # s: a zoom starts this long before the press
HOLD = 2.5         # s: ... and lasts this long after the release
MERGE_GAP = 2.5    # s: zooms closer than this become one
END_GUARD = 1.0    # s: presses this close to the end are ignored (usually the one that stops recording)
END_MARGIN = 0.8   # s: zooms are over this long before the end
MIN_ZOOM = 0.1     # s: shorter zooms are dropped
LOOK_AHEAD = 0.12  # s: the camera starts re-aiming this much before the pointer leaves its box
BOX_W, BOX_H = 0.5, 0.7  # dead zone: share of the view the pointer may roam before the camera re-aims
SPRING = (205.0, 33.3, 1.5)  # stiffness, damping, mass: damping ratio ~0.95
STEP = 0.008       # s: spring time step
TOLERANCE = 0.2    # source pixels: the FFmpeg expressions stay this close to the exact path
AMOUNTS = (1.5, 2.0, 2.5, 3.0)
SUFFIX = " (auto zoom)"


# ------------------------------------------------------------------ when to zoom
def plan_zooms(track: dict, duration: float | None = None) -> list[tuple[float, float]]:
    """(start, end) seconds of every zoom, from the presses and releases in a cursor track."""
    duration = float(track.get("duration") or 0) if duration is None else duration
    held: dict[int, float] = {}
    spans: list[tuple[float, float]] = []
    for t, button, down, x, y in sorted(track.get("clicks", []), key=lambda c: (c[0], -c[2])):
        if down:
            if _inside(x, y) and button not in held:
                held[button] = t
        elif button in held:
            spans.append((held.pop(button), t))
        elif _inside(x, y):  # released here after a press outside the area (a drag into it)
            spans.append((t, t))
    spans += [(t, duration) for t in held.values()]  # still held when the video ends

    zooms: list[list[float]] = []
    for press, release in sorted(spans):
        if press >= duration - END_GUARD:
            continue
        a = max(0.0, press - LEAD)
        b = min(release + HOLD, duration - END_MARGIN)
        if b - a < MIN_ZOOM:
            continue
        if zooms and a - zooms[-1][1] <= MERGE_GAP + 1e-6:
            zooms[-1][1] = max(zooms[-1][1], b)
        else:
            zooms.append([a, b])
    return [(a, b) for a, b in zooms]


def _inside(x: float, y: float, margin: float = 0.005) -> bool:
    return -margin <= x <= 1 + margin and -margin <= y <= 1 + margin


# ------------------------------------------------------------------ where to look
def focus_points(track: dict, zoom: tuple[float, float], amount: float, follow: bool = True) -> list[tuple]:
    """(from time, x, y) aim points during one zoom, as fractions of the frame.

    The pointer's samples are grouped in time order while they fit in the dead-zone box; each
    group's aim is the middle of the area it covers (it includes where the pointer goes next in
    that group, so the camera looks a little ahead)."""
    z0, z1 = zoom
    moves = [m for m in track.get("moves", []) if _inside(m[1], m[2])]
    times = [m[0] for m in moves]
    press = next((c for c in track.get("clicks", []) if c[2] and z0 <= c[0] <= z1 and _inside(c[3], c[4])), None)
    if press:  # zoom in straight at the press (not at wherever the pointer was on its way there)
        i0, i1 = bisect.bisect_right(times, press[0]), bisect.bisect_right(times, z1)
        pts = [(z0, press[3], press[4])] + [tuple(m[:3]) for m in moves[i0:i1]]
    else:
        i0, i1 = bisect.bisect_left(times, z0), bisect.bisect_right(times, z1)
        pts = [tuple(m[:3]) for m in moves[i0:i1]]
        if i0 > 0:
            pts.insert(0, (z0, moves[i0 - 1][1], moves[i0 - 1][2]))  # where it rested when the zoom began
    if not pts:
        near = moves[i1] if i1 < len(moves) else None
        return [(z0, near[1], near[2])] if near else [(z0, 0.5, 0.5)]
    if not follow:  # hold on the first press of this zoom (or where the pointer was)
        return [(z0, pts[0][1], pts[0][2])]

    bw, bh = BOX_W / amount, BOX_H / amount
    groups: list[list[float]] = []  # [start, x_min, x_max, y_min, y_max]
    for t, x, y in pts:
        g = groups[-1] if groups else None
        if g and max(g[2], x) - min(g[1], x) <= bw and max(g[4], y) - min(g[3], y) <= bh:
            g[1], g[2], g[3], g[4] = min(g[1], x), max(g[2], x), min(g[3], y), max(g[4], y)
        else:
            groups.append([t, x, x, y, y])
    return [(z0 if k == 0 else max(z0, g[0] - LOOK_AHEAD), (g[1] + g[2]) / 2, (g[3] + g[4]) / 2)
            for k, g in enumerate(groups)]


def _framing(f: float, amount: float) -> float:
    """Where the view sits (0 = against the left/top edge, 1 = against the right/bottom) to center f."""
    if amount <= 1.0:
        return 0.5
    return min(1.0, max(0.0, (2 * amount * f - 1) / (2 * (amount - 1))))


# ------------------------------------------------------------------ how it moves
def _spring_step(k: float, c: float, m: float, dt: float):
    """Exact update of a damped spring over dt: returns f(offset, velocity) -> (offset, velocity)."""
    w = math.sqrt(k / m)
    z = c / (2 * math.sqrt(k * m))
    if z < 1.0:
        wd = w * math.sqrt(1 - z * z)
        e, co, si = math.exp(-z * w * dt), math.cos(wd * dt), math.sin(wd * dt)
        a11, a12 = e * (co + z * w * si / wd), e * si / wd
        a21, a22 = -e * w * w * si / wd, e * (co - z * w * si / wd)
    elif z == 1.0:
        e = math.exp(-w * dt)
        a11, a12, a21, a22 = e * (1 + w * dt), e * dt, -e * w * w * dt, e * (1 - w * dt)
    else:
        r1, r2 = -w * (z - math.sqrt(z * z - 1)), -w * (z + math.sqrt(z * z - 1))
        e1, e2 = math.exp(r1 * dt), math.exp(r2 * dt)
        d = r1 - r2
        a11, a12 = (r1 * e2 - r2 * e1) / d, (e1 - e2) / d
        a21, a22 = r1 * r2 * (e2 - e1) / d, (r1 * e1 - r2 * e2) / d

    def step(x: float, v: float) -> tuple[float, float]:
        x, v = a11 * x + a12 * v, a21 * x + a22 * v
        if abs(x) < 1e-5 and abs(v) < 1e-4:  # at rest: exactly on target, so still stretches stay pixel-exact
            return 0.0, 0.0
        return x, v
    return step


def camera_path(track: dict, amount: float = 2.0, follow: bool = True, fps: float = 60.0,
                frames: int | None = None, zooms: list | None = None) -> list[tuple[float, float, float]]:
    """(zoom, x, y) for every frame: zoom >= 1, and x/y in 0-1 place the view (see _framing)."""
    duration = float(track.get("duration") or 0)
    frames = frames if frames is not None else max(1, round(duration * fps))
    zooms = plan_zooms(track, duration) if zooms is None else zooms
    aims = [focus_points(track, z, amount, follow) for z in zooms]
    aim_times = [[p[0] for p in pts] for pts in aims]
    step = _spring_step(*SPRING, STEP)
    a = va = 0.0  # zoom - 1
    sx = sy = 0.5
    vx = vy = 0.0
    tx = ty = 0.5
    end_t = frames / fps + STEP
    states = [(1.0, sx, sy)]
    zi = 0
    n = 0
    while n * STEP < end_t:
        n += 1
        t = n * STEP
        while zi < len(zooms) and zooms[zi][1] < t:
            zi += 1
        if zi < len(zooms) and zooms[zi][0] < t <= zooms[zi][1]:
            target = amount - 1.0
            k = bisect.bisect_right(aim_times[zi], t) - 1
            _, fx, fy = aims[zi][max(0, k)]
            tx, ty = _framing(fx, amount), _framing(fy, amount)
        else:
            target = 0.0  # zoom out; the framing stays put
        if a <= 0.0005:  # not zoomed in (yet): aim straight at the target, so zooming in doesn't pan
            sx, sy, vx, vy = tx, ty, 0.0, 0.0
        off, va = step(a - target, va)
        a = off + target
        if a < 0.0:
            a, va = 0.0, 0.0
        off, vx = step(sx - tx, vx)
        sx = off + tx
        off, vy = step(sy - ty, vy)
        sy = off + ty
        if not 0.0 <= sx <= 1.0:
            sx, vx = min(1.0, max(0.0, sx)), 0.0
        if not 0.0 <= sy <= 1.0:
            sy, vy = min(1.0, max(0.0, sy)), 0.0
        states.append((1.0 + a, sx, sy))
    out = []
    for i in range(frames):
        p = i / fps / STEP
        j = min(int(p), len(states) - 2)
        f = p - j
        (a0, x0, y0), (a1, x1, y1) = states[j], states[j + 1]
        out.append((a0 + (a1 - a0) * f, x0 + (x1 - x0) * f, y0 + (y1 - y0) * f))
    return out


# ------------------------------------------------------------------ FFmpeg expressions
def fit(values: list[float], tol: float) -> list[tuple[int, float]]:
    """Knots (frame, value) of a continuous piecewise-linear curve within tol of every value.

    Stretches where the value holds still get a knot at each end and stay exactly constant (an
    unzoomed or resting view must not drift by a fraction of a pixel, or every frame would be
    resampled). In between, each line runs from the last knot as far as some slope keeps every
    value within tol (the "cone" of feasible slopes) and lands exactly on the next still stretch."""
    n = len(values)
    marks = {0, n - 1}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[j + 1] == values[i]:
            j += 1
        if j > i:
            marks.update((i, j))
        i = j + 1
    marks = sorted(marks)
    knots = [(0, values[0])]
    for a, b in zip(marks, marks[1:]):
        knots += _cone(values, a, b, tol)
    return knots


def _cone(values: list[float], a: int, b: int, tol: float) -> list[tuple[int, float]]:
    """Knots after a up to b for values[a..b], exact at both ends."""
    out = []
    k, vk = a, values[a]
    lo, hi = -math.inf, math.inf
    j = a + 1
    while j <= b:
        d = j - k
        t = 0.0 if j == b else tol
        nlo, nhi = max(lo, (values[j] - t - vk) / d), min(hi, (values[j] + t - vk) / d)
        if nlo > nhi:  # the line can't reach j: end it at j - 1
            vk += (lo + hi) / 2 * (j - 1 - k)
            k = j - 1
            out.append((k, vk))
            lo, hi = -math.inf, math.inf
            continue
        lo, hi = nlo, nhi
        j += 1
    out.append((b, values[b]))
    return out


def _num(v: float, places: int = 4) -> str:
    s = f"{v:.{places}f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def expression(knots: list[tuple[int, float]], var: str = "n", base: int = 0) -> str:
    """FFmpeg expression of the curve through knots, as a function of the frame number `var`
    (which counts from `base`). A balanced tree of if()s, so evaluating it takes log(knots) steps."""
    if len(knots) == 1:
        return _num(knots[0][1])
    segs = []
    for (n0, v0), (n1, v1) in zip(knots, knots[1:]):
        s = (v1 - v0) / (n1 - n0)
        segs.append((n0 + base, _num(v0) if abs(s) < 1e-9 else f"{_num(v0)}+({var}-{n0 + base})*{_num(s, 9)}"))
    last = _num(knots[-1][1])

    def tree(lo: int, hi: int) -> str:  # segments lo..hi-1; after the last knot the value holds
        if hi - lo == 1:
            n_end = knots[lo + 1][0] + base
            return segs[lo][1] if lo < len(segs) - 1 else f"if(lt({var},{n_end}),{segs[lo][1]},{last})"
        mid = (lo + hi) // 2
        return f"if(lt({var},{segs[mid][0]}),{tree(lo, mid)},{tree(mid, hi)})"
    return tree(0, len(segs))


def crop_filter(path: list[tuple[float, float, float]], width: int, height: int, gpu: bool) -> str:
    """The filter that turns the camera path into pictures: libplacebo (gpu) or perspective."""
    cw = [width / a for a, _, _ in path]
    xs = [x * (width - w) for (_, x, _), w in zip(path, cw)]
    ys = [y * (height - w * height / width) for (_, _, y), w in zip(path, cw)]
    if gpu:
        ex, ey, ew = (expression(fit(v, TOLERANCE)) for v in (xs, ys, cw))
        return (f"libplacebo=w=iw:h=ih:crop_x='{ex}':crop_y='{ey}':crop_w='{ew}':crop_h='cw*ih/iw'"
                f":format=yuv420p:colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv:dithering=none")
    # perspective maps output pixel i to source x0 + i * (x1 - x0) / W; shift by half a pixel so
    # pixel centres line up the way a scaler's do. Its frame counter `in` starts at 1.
    left = [x + 0.5 * (w / width - 1) for x, w in zip(xs, cw)]
    top = [y + 0.5 * (w / width - 1) for y, w in zip(ys, cw)]
    right = [x + w for x, w in zip(left, cw)]
    bottom = [y + w * height / width for y, w in zip(top, cw)]
    el, et, er, eb = (expression(fit(v, TOLERANCE), "in", 1) for v in (left, top, right, bottom))
    return (f"perspective=eval=frame:interpolation=cubic:x0='{el}':y0='{et}':x1='{er}':y1='{et}'"
            f":x2='{el}':y2='{eb}':x3='{er}':y3='{eb}'")


# ------------------------------------------------------------------ rendering
_gpu_ok: dict[str, bool] = {}


# decode on the GPU as well, so 4K frames go to the CPU once instead of three times (~1.4x faster)
GPU_DECODE = ["-init_hw_device", "vulkan=vk", "-filter_hw_device", "vk", "-hwaccel", "vulkan",
              "-hwaccel_output_format", "vulkan"]
_gpu_decode_failed: set[str] = set()  # FFmpegs whose Vulkan decoding failed once: not tried again


def gpu_available(ffmpeg: str) -> bool:
    """Whether this FFmpeg can run libplacebo (needs a Vulkan driver). Checked once per FFmpeg."""
    if ffmpeg not in _gpu_ok:
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=c=black:s=64x64:r=30:d=0.1", "-vf",
                                "libplacebo=w=iw:h=ih:crop_w='iw/2':crop_h='cw*ih/iw':format=yuv420p", "-f", "null", "-"],
                               capture_output=True, text=True, timeout=30, creationflags=engine.CREATE_NO_WINDOW,
                               encoding="utf-8", errors="replace")
            _gpu_ok[ffmpeg] = r.returncode == 0
            if r.returncode:
                engine.log("auto zoom: libplacebo unavailable, using the CPU: " + r.stderr.strip()[-300:])
        except (OSError, subprocess.TimeoutExpired) as e:
            engine.log(f"auto zoom: libplacebo check failed: {e!r}")
            _gpu_ok[ffmpeg] = False
    return _gpu_ok[ffmpeg]


def cursor_file_for(video: str) -> str | None:
    """The pointer data saved with a recording made with auto zoom on, if it's still kept."""
    p = os.path.join(engine.cursor_dir(), os.path.splitext(os.path.basename(video))[0] + ".json")
    return p if os.path.isfile(p) else None


def is_copy(video: str) -> bool:
    """Whether a file is an auto zoom copy (by its name)."""
    stem = os.path.splitext(os.path.basename(video))[0]
    return bool(re.search(re.escape(SUFFIX) + r"( \(\d+\))?$", stem))


def zoomed_name(video: str) -> str:
    stem, ext = os.path.splitext(video)
    out = f"{stem}{SUFFIX}{ext or '.mp4'}"
    n = 2
    while os.path.exists(out):
        out = f"{stem}{SUFFIX} ({n}){ext or '.mp4'}"
        n += 1
    return out


class Cancelled(Exception):
    pass


def render(video: str, cursor_file: str, ffmpeg: str, ffprobe: str, *, amount: float = 2.0, follow: bool = True,
           encoder: str | None = None, quality: str = "High", out: str | None = None, store: dict | None = None,
           progress=None, cancel: threading.Event | None = None, hold=None) -> dict:
    """Save "<name> (auto zoom).mp4" next to `video`. Returns a summary dict (path is None when the
    recording has no clicks to zoom in on). progress(fraction) is called from this thread. While
    hold() is true (asked about 4 times a second), FFmpeg is paused, so a recording made meanwhile
    has the graphics card to itself."""
    with open(cursor_file, encoding="utf-8") as f:
        track = json.load(f)
    meta = engine.ffprobe_json(ffprobe, video)
    streams = meta.get("streams", [])
    v = next((st for st in streams if st.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(f"No video in {video}")
    width, height = int(v["width"]), int(v["height"])
    fps = _rate(v)
    duration = float(meta.get("format", {}).get("duration", 0) or 0) or float(track.get("duration") or 0)
    frames = int(v.get("nb_frames") or 0) or max(1, round(duration * fps))
    zooms = plan_zooms(track, min(duration, float(track.get("duration") or duration)))
    result = {"ok": True, "source": video, "zooms": [[round(a, 2), round(b, 2)] for a, b in zooms],
              "amount": amount, "follow": follow}
    if not zooms:
        result.update(path=None, note="No clicks to zoom in on, so no auto zoom copy was made.")
        return result

    path = camera_path(track, amount, follow, fps, frames, zooms)
    enc = encoder or engine.encoders_for(ffmpeg, store)[0]
    out = os.path.abspath(out) if out else zoomed_name(video)
    part = out + ".part"
    audio = [st for st in streams if st.get("codec_type") == "audio"]
    errors = []
    ways = [(False, False)]  # (crop on the GPU, decode on the GPU), best first
    if gpu_available(ffmpeg):
        ways[:0] = [(True, True), (True, False)] if ffmpeg not in _gpu_decode_failed else [(True, False)]
    for gpu, gpu_decode in ways:
        how = "gpu, gpu decode" if gpu_decode else "gpu" if gpu else "cpu"
        chain = crop_filter(path, width, height, gpu) + (",hwdownload,format=yuv420p" if gpu_decode else "")
        graph = f"[0:v]{chain}[v]"
        fd, graph_file = tempfile.mkstemp(prefix="sniprec-zoom-", suffix=".txt")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(graph)
        cmd = [ffmpeg, "-hide_banner", "-nostats", "-loglevel", "error", "-y", "-progress", "pipe:1",
               *(GPU_DECODE if gpu_decode else []), "-i", video, "-/filter_complex", graph_file,
               "-map", "[v]", "-map", "0:a?",
               *engine.encoder_args(enc, quality, max(1, round(fps)), 0), *engine.COLOR_TAGS,
               "-fps_mode", "passthrough", "-c:a", "copy"]
        for j, st in enumerate(audio):
            cmd += [f"-disposition:a:{j}", "default" if j == 0 else "0"]
            tags = st.get("tags") or {}
            title = tags.get("title") or tags.get("handler_name") or ""
            if title and title.lower() not in ("soundhandler", "sound handler"):
                cmd += [f"-metadata:s:a:{j}", f"title={title}", f"-metadata:s:a:{j}", f"handler_name={title}"]
        cmd += ["-movflags", "+faststart", "-metadata", "comment=Recorded with SnipRec (auto zoom)", "-f", "mp4", part]
        engine.log(f"auto zoom ({how}, {len(graph) // 1024} KB graph): "
                   + subprocess.list2cmdline(cmd))
        try:
            rc, err = _run(cmd, duration, progress, cancel, hold)
        finally:
            try:
                os.remove(graph_file)
            except OSError:
                pass
        if rc == 0 and os.path.exists(part):
            os.replace(part, out)
            break
        try:
            os.remove(part)
        except OSError:
            pass
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if gpu_decode:
            _gpu_decode_failed.add(ffmpeg)
        errors.append(err)
        engine.log(f"auto zoom render failed ({how}): {err[-1500:]}")
    else:
        raise RuntimeError("Making the auto zoom copy failed: " + (errors[-1][-500:] if errors else "unknown error"))

    new = engine.ffprobe_json(ffprobe, out)
    result.update(path=out, duration=round(float(new.get("format", {}).get("duration", 0) or 0), 3),
                  size_bytes=os.path.getsize(out), gpu=gpu)
    engine.log(f"auto zoom saved {out}: {len(zooms)} zooms ({how})")
    return result


def _rate(v: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = (v.get(key) or "").partition("/")
        try:
            f = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        if f > 0:
            return f
    return 60.0


def _run(cmd: list[str], duration: float, progress, cancel, hold=None) -> tuple[int, str]:
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         creationflags=engine.CREATE_NO_WINDOW | BELOW_NORMAL)
    err: list[bytes] = []
    threading.Thread(target=lambda: err.append(p.stderr.read()), daemon=True).start()
    if cancel is not None or hold is not None:
        threading.Thread(target=_watch, args=(p, cancel, hold), daemon=True, name="autozoom-watch").start()
    pat = re.compile(rb"out_time_us=(\d+)")
    for line in iter(p.stdout.readline, b""):
        m = pat.match(line)
        if m and progress and duration > 0:
            progress(min(1.0, int(m.group(1)) / 1e6 / duration))
    p.wait()
    return p.returncode, b"".join(err).decode("utf-8", "replace").strip()


def _watch(p: subprocess.Popen, cancel: threading.Event | None, hold):
    """Stop FFmpeg when cancel is set, and pause it while hold() is true. Ends with FFmpeg."""
    paused = False
    while p.poll() is None:
        if cancel is not None and cancel.is_set():
            p.kill()  # also works while it is paused
            return
        try:
            want = bool(hold and hold())
        except Exception:
            want = False
        if want != paused and winapi.suspend_process(p.pid, want):
            paused = want
        if cancel is not None:
            cancel.wait(0.25)
        else:
            time.sleep(0.25)


BELOW_NORMAL = 0x00004000  # a new recording keeps priority over a copy being made
