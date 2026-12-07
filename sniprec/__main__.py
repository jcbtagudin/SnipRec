"""Command line. With no arguments SnipRec.exe (or `python -m sniprec`) opens the app.

Scripts and AI agents such as Claude use sniprec-cli.exe (or `python -m sniprec <command>`):

    targets                       the displays and windows that can be recorded
    preview [target]              a PNG of exactly what would be recorded, with a pixel grid
    start [target] [options]      start recording in the background; returns once it is live
    pause | resume | status | discard
    stop [--tighten]              save it; --tighten also saves a copy without the still moments
    tighten FILE                  that copy, for any recording
    autozoom FILE                 a copy that zooms in where you clicked (recordings made with --auto-zoom)
    info                          FFmpeg, encoders, displays, audio devices
    record [target] --seconds N   record for a fixed time and wait for it

A target is --window TEXT, --hwnd N, --monitor N or --rect X,Y,W,H (default: the main display),
optionally narrowed with --crop X,Y,W,H (from the target's top-left corner) and --aspect 9:16.
Every command except info and record prints one JSON object.
"""
import argparse
import json
import os
import sys
import time


def _parser():
    from . import agent
    ap = argparse.ArgumentParser(prog="sniprec-cli", description=__doc__.split("\n\n")[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 2)[2])
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    sub.add_parser("targets", help="the displays and windows that can be recorded (JSON)")

    p = sub.add_parser("preview", help="a PNG of exactly what would be recorded, with a pixel grid")
    agent.add_target_args(p)
    p.add_argument("--out", help="PNG file to write (default: a new file in %%TEMP%%)")
    p.add_argument("--max-size", type=int, default=1600, help="longest side of the image (default 1600)")
    p.add_argument("--no-grid", action="store_true", help="no grid and labels")

    s = sub.add_parser("start", help="start recording in the background; returns once it is live")
    agent.add_target_args(s)
    agent.add_video_args(s)
    agent.add_zoom_args(s)
    g = s.add_argument_group("file and safety")
    g.add_argument("--name", help='file name without .mp4 (default: "Claude Recording <date> <time>")')
    g.add_argument("--out-dir", help="folder for the video (default: SnipRec's folder, Videos\\SnipRec)")
    g.add_argument("--max-seconds", type=float, default=600,
                   help="save and stop by itself after this much recording (default 600)")
    g.add_argument("--no-frame", action="store_true", help="don't show the frame around the area")

    sub.add_parser("pause", help="pause (returns once paused)")
    sub.add_parser("resume", help="resume (returns once recording again)")
    sub.add_parser("status", help="what the background recorder is doing; the last result when idle")
    sub.add_parser("discard", help="stop and throw the recording away")
    st = sub.add_parser("stop", help="stop and save (returns the file)")
    st.add_argument("--tighten", action="store_true", help="also save a copy without the still moments")
    agent.add_tighten_args(st)

    t = sub.add_parser("tighten", help="save a copy of a recording without its still moments")
    t.add_argument("file")
    t.add_argument("--out", help='output file (default: "<name> (tight).mp4" next to it)')
    agent.add_tighten_args(t)

    z = sub.add_parser("autozoom", help="save a copy that zooms in where you clicked and follows the pointer")
    z.add_argument("file")
    z.add_argument("--out", help='output file (default: "<name> (auto zoom).mp4" next to it)')
    agent.add_zoom_args(z, flag=False)

    sub.add_parser("info", help="FFmpeg, encoders, displays and audio devices")

    r = sub.add_parser("record", help="record for a fixed time and wait for it")
    agent.add_target_args(r)
    agent.add_video_args(r)
    agent.add_zoom_args(r)
    r.add_argument("--seconds", type=float, default=5)
    r.add_argument("--pause", type=float, nargs=2, metavar=("AT", "FOR"), help="pause at AT s for FOR s")
    r.add_argument("--audio-offset-ms", type=int, default=None)
    r.add_argument("--out-dir", default=None)
    r.add_argument("--name", default="")
    return ap


def main():
    from . import winapi
    winapi.enable_dpi_awareness()
    args = sys.argv[1:]
    if not args and "cli" not in os.path.basename(sys.argv[0]).lower():
        from .ui import run_app
        return run_app()
    if args and args[0] == "_agent":  # the background recorder started by `start`
        from . import agent
        return agent.daemon_main(args[1:])
    if sys.stdout is not None:
        try:
            sys.stdout.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass

    ap = _parser()
    if not args:
        ap.print_help()
        return 0
    a = ap.parse_args(args)
    from . import agent
    if a.cmd == "targets":
        return agent.cmd_targets()
    if a.cmd == "preview":
        return agent.cmd_preview(a)
    if a.cmd == "start":
        return agent.cmd_start(a)
    if a.cmd in ("pause", "resume", "discard"):
        return agent.cmd_simple(a.cmd, {"pause": 30, "resume": 60, "discard": 90}[a.cmd])
    if a.cmd == "status":
        return agent.cmd_status()
    if a.cmd == "stop":
        return agent.cmd_stop(a)
    if a.cmd == "tighten":
        if not os.path.isfile(a.file):
            return agent.emit({"ok": False, "error": f"No such file: {a.file}"})
        return agent.emit(agent.run_tighten(os.path.abspath(a.file), a))
    if a.cmd == "autozoom":
        if not os.path.isfile(a.file):
            return agent.emit({"ok": False, "error": f"No such file: {a.file}"})
        from . import settings
        amount, follow = agent.zoom_options(a, settings.load())
        return agent.emit(agent.run_autozoom(os.path.abspath(a.file), None, amount, follow, a.out))
    if a.cmd == "info":
        return _info()
    return _record(a)


def _info():
    from . import engine, settings, wasapi, winapi
    st = settings.load()
    ffmpeg, ffprobe = engine.find_ffmpeg(st.get("ffmpeg_path") or None)
    print("ffmpeg :", ffmpeg)
    print("ffprobe:", ffprobe)
    print("encoders:", engine.probe_encoders(ffmpeg) if ffmpeg else "-")
    for m in winapi.enum_monitors():
        print(" ", m.label(), f"at ({m.left},{m.top}) dpi={m.dpi} hmonitor={m.handle}")
    print("speakers:", [n for _, n in wasapi.list_devices(wasapi.E_RENDER)])
    print("mics    :", [n for _, n in wasapi.list_devices(wasapi.E_CAPTURE)])
    print("folder :", st["folder"])
    return 0


def _record(args):
    from . import agent, engine, settings, winapi
    cfg_store = settings.load()
    ffmpeg, ffprobe = engine.find_ffmpeg(cfg_store.get("ffmpeg_path") or None)
    if not ffmpeg:
        print("No FFmpeg with the gfxcapture filter (FFmpeg 8 or newer) was found.", file=sys.stderr)
        return 2
    try:
        tgt = agent.resolve_target(args)
    except agent.TargetError as e:
        print(e, file=sys.stderr)
        return 2
    rect, mon = tgt.rect, tgt.mon
    encoder = args.encoder or engine.encoders_for(ffmpeg, cfg_store)[0]
    size, note = engine.fit_size(rect[2], rect[3], args.fps, args.size,
                                 float(cfg_store.get("max_pixel_rate_mpx") or engine.MAX_PIXEL_RATE_MPX))
    if note:
        print("note:", note)
    cfg = engine.RecordingConfig(
        monitor=mon, rect=rect, fps=args.fps, size=size, quality=args.quality, encoder=encoder,
        cursor=not args.no_cursor, system_audio=args.system, mic=args.mic,
        mic_device=cfg_store.get("mic_device") or None,
        out_dir=args.out_dir or cfg_store["folder"], name=args.name,
        separate_tracks=args.separate_tracks or bool(cfg_store.get("separate_tracks")),
        audio_offset_ms=cfg_store.get("audio_offset_ms", 0) if args.audio_offset_ms is None else args.audio_offset_ms,
        track_cursor=args.auto_zoom)
    print(f"recording {rect} on {mon.label()} at {args.fps} fps with {encoder} ...", flush=True)
    winapi.high_res_timer(True)
    r = engine.Recorder(cfg, ffmpeg, ffprobe)

    def until_live() -> bool:
        """Wait for frames, then for the end of the warm-up (the start of the kept recording)."""
        while True:
            ev = r.events.get(timeout=30)
            if ev[0] == "live":
                wait = (ev[1] - winapi.wall_us()) / 1e6
                if wait > 0:
                    time.sleep(wait)
                return True
            if ev[0] == "warning":
                print("warning:", ev[1])
            if ev[0] in ("error", "crashed"):
                print("error:", ev[1], file=sys.stderr)
                return False

    r.start()
    if not until_live():
        return 1
    if args.pause:
        time.sleep(args.pause[0])
        r.pause()
        time.sleep(args.pause[1])
        r.resume()
        if not until_live():
            return 1
        time.sleep(max(0.0, args.seconds - args.pause[0]))
    else:
        time.sleep(args.seconds)
    r.stop()
    while True:
        ev = r.events.get(timeout=120)
        if ev[0] == "saved":
            print(json.dumps(ev[1], indent=2))
            if args.auto_zoom:
                amount, follow = agent.zoom_options(args, cfg_store)
                print(f"auto zoom ({amount:g}x{', follows the pointer' if follow else ''}) ...", flush=True)
                print(json.dumps(agent.run_autozoom(ev[1]["path"], ev[1].get("cursor_file"), amount, follow), indent=2))
            return 0
        if ev[0] in ("error", "crashed"):
            print("error:", ev[1], file=sys.stderr)
            if ev[0] == "error":
                return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
