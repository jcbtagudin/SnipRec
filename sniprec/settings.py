"""Settings stored as JSON in %APPDATA%\\SnipRec\\settings.json."""
import json
import os

from . import winapi

DEFAULTS = {
    "fps": 60,
    "quality": "High",
    "size": "Native",
    "system_audio": True,
    "mic": False,
    "mic_device": "",
    "cursor": True,
    "countdown_s": 3,  # seconds before recording starts: 0, 3, 5 or 10
    "mode": "area",  # what the picker starts in: area, window or screen
    "theme": "system",  # system, light or dark
    "hotkey": "ctrl+alt+r",
    "folder": "",
    "encoder": "auto",
    "copy_after": False,
    "separate_tracks": False,
    "audio_offset_ms": 0,
    "auto_zoom": False,  # also save a copy that zooms in where you click (see autozoom.py)
    "zoom_amount": 2.0,
    "zoom_follow": True,  # while zoomed in, move with the pointer
    "max_pixel_rate_mpx": 500,  # above this (width x height x fps, in millions) the size steps down
    "ffmpeg_path": "",
    "encoders_cache": {},
}


def path() -> str:
    d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "SnipRec")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "settings.json")


def load() -> dict:
    data = dict(DEFAULTS)
    saved = {}
    try:
        with open(path(), encoding="utf-8") as f:
            saved = json.load(f)
        data.update(saved)
    except (OSError, ValueError):
        pass
    if "countdown_s" not in saved and "countdown" in saved:  # 1.0 had an on/off 3-2-1 countdown
        data["countdown_s"] = 3 if saved["countdown"] else 0
    data.pop("countdown", None)
    if not data.get("folder"):
        data["folder"] = os.path.join(winapi.videos_folder(), "SnipRec")
    return data


def save(data: dict):
    tmp = path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path())
