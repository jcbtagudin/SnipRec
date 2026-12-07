# SnipRec

A Snipping-Tool-style screen recorder for Windows 10/11 that records at **30, 60, 120 or 144 fps**
(Snipping Tool stops at 30). Pick an area, a window or a whole display, and get an MP4 that drops
straight into Premiere Pro, CapCut or TikTok.

## Start it

However you start it, SnipRec needs **FFmpeg 8 or newer** (see below).

**Option A: download the app (no Python needed)**

Download `SnipRec-1.0.0-windows-x64.zip` from the
[latest release](https://github.com/jcbtagudin/SnipRec/releases/latest) and unzip it into
`%LOCALAPPDATA%\Programs`, so the app ends up in `%LOCALAPPDATA%\Programs\SnipRec` (where Claude
looks for it). To update, close SnipRec and run the same command with the new zip:

```powershell
Expand-Archive "$HOME\Downloads\SnipRec-1.0.0-windows-x64.zip" "$env:LOCALAPPDATA\Programs" -Force
```

Then run `SnipRec.exe` in that folder. The app isn't code-signed, so Windows may say "Windows
protected your PC": click **More info**, then **Run anyway**. Keep the folder together:
`SnipRec.exe` (the app) and `sniprec-cli.exe` (the command line Claude uses) both need the
`_internal` folder beside them.

**Option B: build it from source (Python 3.10+)**

```powershell
git clone https://github.com/jcbtagudin/SnipRec.git
cd SnipRec
python -m pip install pyinstaller -r requirements.txt
python build_exe.py --install
```

This installs SnipRec in `%LOCALAPPDATA%\Programs\SnipRec`, adds it to the Start menu and installs
the Claude skill (no admin rights needed). After that it runs without Python. To install again
after changing the code, close SnipRec first. `python build_exe.py` without `--install` only
builds, into `dist\SnipRec`.

**Option C: run the source with Python 3.10+**

```powershell
python -m pip install -r requirements.txt
```

Then double-click `SnipRec.pyw`, or run `python -m sniprec`.

**FFmpeg 8 or newer** must be installed. SnipRec uses its Windows Graphics Capture filter:

```powershell
winget install Gyan.FFmpeg
```

SnipRec finds FFmpeg automatically: in winget's folders, on PATH, or as `ffmpeg.exe` next to
SnipRec. If yours is elsewhere, put its full path in `"ffmpeg_path"` in
`%APPDATA%\SnipRec\settings.json`.

## Record

1. Click **New**, or press **Ctrl+Alt+R** anywhere. The shortcut works while SnipRec is open,
   also minimized.
2. The screen freezes, like Snipping Tool. The bar at the top switches between **Area**,
   **Window** and **Full screen** (or press **1**, **2**, **3**) and turns system audio, the
   microphone and the mouse pointer on or off:
   - **drag** to record an area, or **click** a window to record it
   - **Enter** records the whole display
   - **Esc** or right-click cancels
3. A countdown runs (3 seconds, or the delay you picked, or none). The app you're recording gets
   keyboard focus back, so you can start typing or clicking right away.
4. The recording bar above the area has **pause/resume**, **stop** and **discard** (click
   discard twice). **Ctrl+Alt+R** stops and saves. During the countdown it cancels.
   The bar, the frame around the area and the countdown never show up in the video.
5. The video is saved as `Videos\SnipRec\Screen Recording <date> <time>.mp4`. It shows up first
   under **Recent recordings**, marked **New**, with **Play**, **Show in folder** and **Copy**
   (then paste the file into a folder, Discord, Slack…). Click any recording to play it.
   Right-click it, or use its **⋯** button, to show it in its folder, copy it or move it to the
   Recycle Bin.

## Options

The toolbar holds what you change most:

| Button | Choices |
|---|---|
| Mode | Area · Window · Full screen |
| Delay | No countdown · 3 · 5 · 10 seconds |
| Video | frame rate 30 · 60 · 120 · 144 fps; quality High · Balanced · Small file; resolution Native (pixel for pixel) · 1440p · 1080p · 720p (only scales *down*; portrait areas keep portrait) |
| The four icons on the right | system audio (what you hear: YouTube, app sounds, calls), microphone, mouse pointer, [auto zoom](#auto-zoom): click to turn each on or off |

**⋯ → Settings** (or **Ctrl+,**) has the rest:
- save folder, start/stop shortcut (click it and press the new keys), copy the video to the
  clipboard after saving
- video encoder
- auto zoom: on or off, zoom level, follow the pointer
- which microphone, **separate audio tracks**, audio delay
- light, dark or system theme
- all keyboard shortcuts, and which FFmpeg SnipRec uses

On the main window, **Ctrl+N** starts a new recording and **Ctrl+O** opens the recordings folder.

## Auto zoom

Turn on **auto zoom** (the magnifier in the toolbar, or **⋯ → Settings → Auto zoom**) and every
recording is saved twice:

- `<name>.mp4`: the recording as it is
- `<name> (auto zoom).mp4`: the same recording, zooming in where you click and following your
  pointer while zoomed in

How the zoomed copy moves:

- It starts zooming in 0.3 s before each click and stays in until 2.5 s after it. A drag stays
  zoomed in until you let go. Clicks less than 2.5 s apart share one zoom: the view glides from one
  spot to the next instead of zooming out and in again.
- Small pointer movements don't move the view. When the pointer heads out of the middle of the
  view, the view glides after it. With **Follow the pointer** off, the view stays on the click.
- Every move eases in and out on a spring, without bouncing. The view stops at the edges of the
  video, and what you click always stays in the picture.
- Only clicks inside the recorded area count. Clicks on SnipRec's recording bar don't, and neither
  do clicks in the last second (usually the one that stops the recording).
- **Zoom level** in settings: 1.5×, 2× (the default), 2.5× or 3×.

The copy is made right after the recording is saved, in the background, and the message shows how
far along it is. On an RTX 3090 a 1080p 60 fps recording takes about a quarter of its length, and
4K 60 fps about three quarters. Without a graphics card that can do it, it runs on the CPU, more
slowly. If you start another recording meanwhile, the copy pauses until that recording is saved, so
the new one stays smooth. A recording without clicks gets no copy.

Copies are marked **Auto zoom** under **Recent recordings**. A recording made with auto zoom on has
**Make an auto zoom copy** in its menu: change the zoom level in settings, then make another copy.

While recording with auto zoom on, SnipRec reads the pointer position and the mouse buttons, never
the keyboard. It keeps that data for the last 50 recordings in `%LOCALAPPDATA%\SnipRec\cursor`.

The timing and the feel follow [Cap](https://github.com/CapSoftware/Cap)'s auto zoom. SnipRec's
version is its own code, rendered with FFmpeg.

## The file

- **H.264 MP4 with a constant frame rate**: every second has exactly 60 (or 120, 144…) frames, so
  Premiere doesn't need to conform it.
- **BT.709 colors** (standard HD/web), tagged in the file so Premiere and TikTok show the right colors.
- **Audio:** AAC, 48 kHz stereo, 192 kbps. System audio and mic are mixed into one track.
  - With *separate audio tracks* on, the file has three: track 1 is the mix, track 2 is system
    audio, track 3 is the mic. Players use track 1.
  - In Premiere, adjust the mic and system audio on their own with tracks 2 and 3, and mute
    track 1 there so you don't hear everything twice.
- **Video encoding** runs on the graphics card: NVIDIA (NVENC), AMD (AMF) or Intel (Quick Sync).
  Without one, it uses x264 on the CPU.
- **Pause/resume** creates one continuous file, with audio and picture in sync.

## Good to know

- **The frame rate can't be higher than the display's refresh rate.** On a 60 Hz screen, 120 fps
  gives 60, and SnipRec tells you so.
- **Big and fast at once is capped automatically.** Live capture and encoding top out around
  500 million pixels per second (measured on an RTX 3090). 4K at 60 fps is right at that line.
  Past it the video would stutter, so SnipRec keeps your frame rate and saves one size step
  smaller, and tells you after saving:
  - a whole 4K display at 120 fps → 1440p
  - at 144 fps → 1080p

  A smaller area keeps full resolution. If your PC is faster or slower, the limit is
  `"max_pixel_rate_mpx"` in `%APPDATA%\SnipRec\settings.json`.
- **Start-up takes a moment.** The first 0.5 s after FFmpeg starts are cut so the video starts
  smooth, and 1.5 s for 4K or other heavy recordings while the GPU clocks up. The countdown
  hides this. Resuming after a pause takes about 1 s, or 2 s for heavy recordings.
- **Still screens are kept.** Windows only delivers frames when something on screen changes. So
  while recording, SnipRec repaints one invisible pixel in the corner of that display. That pixel
  is excluded from capture, so it never appears in your video.
- **Pause and stop are frame-accurate.** The video ends at the moment you click, and no
  frames before the click are lost.
- **Audio delay** in settings is only for when voice and picture drift apart on your setup. It is
  usually 0; positive values make the audio later.
- **Black video:** DRM-protected video (Netflix and similar) records as black. That's a Windows
  rule.
- **Files:**
  - settings: `%APPDATA%\SnipRec\settings.json`
  - log, for troubleshooting: `%LOCALAPPDATA%\SnipRec\sniprec.log`
  - temporary pieces, removed after saving: `%LOCALAPPDATA%\SnipRec\tmp`
  - the running background recording and the last result: `%LOCALAPPDATA%\SnipRec\agent`
  - pointer data for auto zoom, last 50 recordings: `%LOCALAPPDATA%\SnipRec\cursor`

## Let Claude record

Claude Code can record the screen while it works, for example *"record yourself applying auto
zoom with PrimCut"* or *"record the signup flow in Chrome as a 9:16 clip"*. `python build_exe.py
--install` also puts a Claude skill in `%USERPROFILE%\.claude\skills\sniprec`, so new Claude Code
sessions know how. With the download, copy the skill there yourself:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills\sniprec" | Out-Null
Copy-Item "$env:LOCALAPPDATA\Programs\SnipRec\claude-skill\sniprec\SKILL.md" "$HOME\.claude\skills\sniprec\"
```

What happens:

1. Claude finds the window or display and checks a preview image of exactly what will be recorded.
2. Claude starts a background recording. A thin red frame shows you the area (amber while paused).
   It never appears in the video or in Claude's screenshots.
3. Claude does the steps. The mouse pointer is recorded when Claude moves the real mouse.
4. Claude stops the recording and gives you two files in `Videos\SnipRec`:
   - `<name>.mp4`: the full take
   - `<name> (tight).mp4`: the same take with the still moments cut out (the waiting while Claude
     thinks), keeping a short moment before and after each change on screen
   - `<name> (auto zoom).mp4`, when you ask for auto zoom: the full take, zooming in on Claude's
     clicks
5. If another window covered the recorded window, Claude tells you when, so you can redo that part.

While Claude records, don't put other windows (also the Claude app) over the recorded area:
an area recording shows whatever is in front. Claude's recordings have no sound unless you ask, run
at 60 fps unless you ask for another rate, and stop by themselves after 10 minutes unless Claude
sets a longer limit (for example when you do the demo and tell Claude when to stop).

You can drive the same commands yourself:

```powershell
$sr = "$env:LOCALAPPDATA\Programs\SnipRec\sniprec-cli.exe"
& $sr targets                                    # displays and windows (JSON)
& $sr preview --window "Premiere Pro" --front    # PNG of what would be recorded, with a pixel grid
& $sr start --window "Premiere Pro" --front --name "Premiere demo" --auto-zoom
& $sr pause
& $sr resume
& $sr stop --tighten
& $sr tighten "C:\Users\me\Videos\SnipRec\Premiere demo.mp4"
& $sr autozoom "C:\Users\me\Videos\SnipRec\Premiere demo.mp4" --zoom 2.5
```

Each one prints JSON and returns when it's done. `start` returns once the recording is live,
`stop` once the file is saved. Run `sniprec-cli <command> --help` for every option.

- **What to record:**
  - `--window TEXT`: a window whose title contains TEXT, or a program name such as `chrome`
  - `--hwnd N`, `--monitor N` or `--rect X,Y,W,H`
  - `--crop X,Y,W,H`: narrow it down to a part (pixels from the target's top-left corner)
  - `--aspect 9:16`: the largest centered area with that shape
- **Video:** `--fps`, `--size`, `--quality`, `--system`, `--mic` and `--no-cursor`, the same choices as in the app.
- **Auto zoom:**
  - `--auto-zoom`: `stop` also saves the zoomed copy (the JSON's `zoomed`)
  - `--zoom X`: how far, 1.25 to 4 (default: the app's setting)
  - `--no-follow`: hold the view still on the click
  - `autozoom FILE` makes another copy later, of a recording made with `--auto-zoom`
- **Tighten:**
  - `--hold`: seconds kept after each change (default 0.8)
  - `--lead`: seconds kept before each change (default 0.3)
  - `--tail`: seconds kept after the last change (default 1.5)

  Cuts follow the picture, so with sound on, sound during still moments is cut too.

## Command line (more)

```powershell
python -m sniprec info
python -m sniprec record --monitor 1 --fps 60 --seconds 10 --system --mic
python -m sniprec record --window "Premiere" --fps 120 --size 1080p --seconds 5
python -m sniprec record --monitor 1 --seconds 20 --auto-zoom --zoom 2.5
```

`record` records for a fixed time and waits. From the installed app, use `sniprec-cli.exe` in
place of `python -m sniprec`.

## How it works

| File | What it does |
|---|---|
| `sniprec/engine.py` | runs FFmpeg's `gfxcapture` (Windows Graphics Capture, GPU crop/scale) → BT.709 → hardware H.264; segments per pause; final mux with audio |
| `sniprec/wasapi.py` | system audio (loopback) and mic capture through Windows' WASAPI, time-stamped against the video clock |
| `sniprec/winapi.py` | displays, windows, hotkey, capture-excluded overlays, focus, clipboard, Recycle Bin |
| `sniprec/ui.py` | the app window (toolbar, recent recordings, messages) and each recording from start to save |
| `sniprec/ui_overlays.py` | the area picker, countdown, recording bar and the frame around the area |
| `sniprec/ui_gallery.py` | recent recordings: thumbnails, details and actions |
| `sniprec/ui_settings.py` | the settings page |
| `sniprec/uikit.py` | the look: light and dark colors, fonts, icons, buttons, menus, switches |
| `sniprec/agent.py` | background recordings for Claude and scripts: targets, preview, start/pause/resume/stop over a named pipe, the frame around the area, covered-window check |
| `sniprec/tighten.py` | finds where the picture changes and re-encodes a copy without the still moments |
| `sniprec/cursor.py` | with auto zoom on: the pointer position and mouse buttons, 125 times a second, on the video's clock |
| `sniprec/autozoom.py` | plans the zooms from the clicks, moves a spring-damped camera along them, and renders the zoomed copy with FFmpeg (libplacebo on the GPU, or the perspective filter on the CPU) |
| `sniprec/settings.py` | settings file |
| `claude-skill/sniprec/SKILL.md` | the Claude skill that `build_exe.py --install` installs |

## License

MIT. See [LICENSE](LICENSE).
