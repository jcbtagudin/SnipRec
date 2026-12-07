---
name: sniprec
description: Record the screen to an MP4 (60-144 fps, ready for Premiere Pro, CapCut, TikTok) with the user's SnipRec recorder, including recording Claude's own actions as they happen. Use whenever the user asks Claude to record, screen-record, capture or film something on this PC (a window, an app such as Premiere Pro or Chrome, part of the screen, a whole display), for example "record yourself doing X", "record this part for my video", "start recording", "stop the recording", asks to cut the idle or waiting parts out of such a recording, or wants a copy that zooms in where the clicks are (auto zoom).
---

# Record the screen with SnipRec

SnipRec is installed for this Windows user. Its command line drives a background recorder:
`start` returns once the recording is live, Claude then does the work with its usual tools
(computer use, browser tools, MCP tools that change an app on screen), and `stop` saves the video.
Every command prints one JSON object; exit code 0 means `"ok": true`.

- Bash: `SR="$LOCALAPPDATA/Programs/SnipRec/sniprec-cli.exe"` then `"$SR" status`
- PowerShell: `& "$env:LOCALAPPDATA\Programs\SnipRec\sniprec-cli.exe" status`

If the file is missing, tell the user SnipRec isn't installed (its project has `python build_exe.py --install`).

## The workflow

1. **Pick the target.** Work out what the video should show; ask only if it's unclear.
   `targets` lists the displays and the open windows (front to back) with their handles.
   - a window: `--window "title text"` (or a program name such as `chrome`), or `--hwnd N` from `targets`
   - a whole display: `--monitor N` (1 = main)
   - part of it: add `--crop X,Y,W,H` (pixels from the window's or display's top-left corner)
   - a TikTok/Reels/Shorts shape: add `--aspect 9:16` (largest centered 9:16 area), usually with `--size 1080p`
2. **Preview it.** `preview <target> --front --out "<scratchpad>/preview.png"`, then Read the PNG.
   It shows exactly what will be recorded, with a grid whose labels are the numbers `--crop` takes.
   Check that the right thing is visible and nothing covers it; adjust the crop and preview again.
   Skip only when recording a whole display.
3. **Start.** `start <target> --front --name "What it shows"`
   - Returns in about 2 s, once recording is live. Begin acting right away.
   - Defaults: 60 fps, full size, mouse pointer shown, **no sound**. Add `--system` (computer sound)
     and/or `--mic` only when the user wants sound. `--fps 30|120|144` when asked.
   - It stops and saves by itself after `--max-seconds` (default 600). Raise it when the user will
     do the demo themselves and tell you when to stop.
   - The file is saved in SnipRec's folder (Videos\SnipRec unless changed in the app), named
     `--name` or "Claude Recording <date> <time>". `--out-dir` puts it elsewhere.
   - `--auto-zoom` when the user wants a zoomed-in version (tutorials, small UI details): `stop` then
     also saves `<name> (auto zoom).mp4`, which zooms in on each click and follows the pointer while
     zoomed in. `--zoom X` sets how far, 1.25 to 4 (default: the app's setting, 2); `--no-follow`
     holds the view still on the click. The full take is saved as always.
4. **Do the work.**
   - Only the recorded area ends up in the video. Keep the action inside it and don't move or resize
     the recorded window; the area is fixed when recording starts.
   - The time you spend thinking between actions is recorded too. Don't rush and don't pause for it:
     `stop --tighten` cuts the still moments afterwards.
   - Use `pause` / `resume` only to leave something out on purpose (private data, setup steps).
     `resume` returns once recording again (about 1 s, 2 s for 4K).
   - computer use moves the real mouse pointer, so the video shows the pointer moving and clicking.
     Browser-extension and MCP actions change the screen without moving the pointer.
   - With `--auto-zoom`, only real mouse clicks inside the area make the copy zoom in, so drive the
     steps you want zoomed with computer use, and avoid stray clicks. Clicks in the last second
     don't count.
   - Anything that covers the area is recorded, including the Claude app. If another program covers
     a recorded window, the result lists those moments in `"covered"`.
   - A thin red frame (amber while paused) marks the area for the user. It never appears in the
     video or in screenshots, so don't look for it.
5. **Stop.** `stop --tighten`
   - Saving takes a second or two. Tighten re-encodes, about as long as the recording or less on
     long or 4K takes: give the shell call a long timeout (Bash `timeout: 600000`).
   - The JSON has `path` (the full take) and `tight.path` (still moments cut out), with durations.
   - The full take is never changed. `tighten FILE` makes a tight copy of any recording later, with
     `--hold` (seconds kept after each change, default 0.8), `--lead` (0.3) and `--tail` (1.5).
   - With `--auto-zoom`, `zoomed.path` is the zoomed copy (made from the full take), or
     `zoomed.note` says why there is none (no clicks). It takes up to as long as the recording for
     4K, much less for smaller sizes. `autozoom FILE [--zoom X] [--no-follow]` makes another copy
     later, of a recording made with `--auto-zoom`.
6. **Report.** Give the user every file path and length. Pass on any `note` (for example the size
   was lowered to stay smooth), `warnings` or `covered` entries in plain words.

**Always end what you start.** Every `start` needs a `stop` or `discard`, also when a step fails
halfway: `discard` throws the take away, `stop` keeps what was recorded. When unsure, run `status`.
Only one recording runs at a time; a second `start` is refused until the first one ends.
`status` with no recording running shows the last result, including one that stopped by itself.

## Coordinates

All numbers are physical screen pixels. computer-use screenshots can be scaled, so never pass their
coordinates to `--rect` or `--crop`. Read the numbers off a `preview` grid instead, or take window
positions from `targets`. `targets` also gives each display's position and scale (1.5 = 150 %).

## Examples

```bash
SR="$LOCALAPPDATA/Programs/SnipRec/sniprec-cli.exe"
"$SR" targets
"$SR" preview --window "Premiere Pro" --front --out "$SCRATCH/pr.png"
"$SR" start --window "Premiere Pro" --front --crop 0,40,2560,1400 --name "PrimCut demo"
# ... do the steps ...
"$SR" stop --tighten
```

- Vertical clip of a browser tab: `start --window chrome --front --aspect 9:16 --size 1080p --name "Signup flow"`
- A tutorial that zooms in on each click: `start --window chrome --front --auto-zoom --name "Settings tour"`,
  click through with computer use, then `stop`
- The whole second display at 120 fps with sound: `start --monitor 2 --fps 120 --system --name "Gameplay"`
- The user does the demo, you start and stop: `start --window "Premiere Pro" --front --max-seconds 3600`,
  then `stop` (without `--tighten` unless asked) when the user says so.

## When something goes wrong

- `"A recording is already running"`: `status`, then `stop` or `discard` it (ask the user if it isn't yours).
- `"No open window matches"`: run `targets` and use the exact title or `--hwnd`.
- `"That window is minimized"`: add `--front`.
- No FFmpeg: SnipRec needs FFmpeg 8 or newer (`winget install Gyan.FFmpeg`); ask the user before installing.
- Details of every recording are in `%LOCALAPPDATA%\SnipRec\sniprec.log`.
