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
    "countdown": True,
    "hotkey": "ctrl+alt+r",
    "folder": "",
    "encoder": "auto",
    "copy_after": False,
    "separate_tracks": False,
    "audio_offset_ms": 0,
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
    try:
        with open(path(), encoding="utf-8") as f:
            data.update(json.load(f))
    except (OSError, ValueError):
        pass
    if not data.get("folder"):
        data["folder"] = os.path.join(winapi.videos_folder(), "SnipRec")
    return data


def save(data: dict):
    tmp = path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path())
