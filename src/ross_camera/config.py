"""Persistent settings, stored as a flat TOML file in ~/.config/ross-camera/config.toml.

We read it with the standard-library ``tomllib`` (Python 3.11+). There is no TOML *writer*
in the standard library, and the file is flat (only strings, ints and booleans), so a
tiny hand-written serializer is enough and avoids a dependency.
"""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ross-camera"
CONFIG_FILE = CONFIG_DIR / "config.toml"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "ross-camera"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "ross-camera"


@dataclass
class Config:
    # --- window / modes -------------------------------------------------------------
    start_mode: str = "last"      # "last" (remember) | "window" | "full"
    last_mode: str = "window"     # the mode used the last time ("window" | "full")
    action: str = "photo"         # "photo" | "video": what the shutter does
    timer: int = 0                # seconds before the shot: 0, 3, 5 or 10

    # --- image ----------------------------------------------------------------------
    mirror: bool = True           # mirror the preview (like a real mirror)
    vflip: bool = False           # flip upside down
    rotation: int = 0             # 0, 90, 180, 270 (clockwise)
    save_mirrored: bool = False   # False: files are saved un-mirrored (how others see you)

    # --- camera ---------------------------------------------------------------------
    device: str = "/dev/video0"
    width: int = 1280
    height: int = 720
    fps: int = 30
    keep_fps: bool = True         # stop the camera from dropping to ~10 fps in dim light

    # --- output ---------------------------------------------------------------------
    record_audio: bool = True
    virtual_cam: bool = False
    virtual_device: str = "/dev/video10"
    photos_dir: str = "~/Pictures/Camera"
    videos_dir: str = "~/Videos/Camera"

    @property
    def photos_path(self) -> Path:
        return Path(self.photos_dir).expanduser()

    @property
    def videos_path(self) -> Path:
        return Path(self.videos_dir).expanduser()

    # ------------------------------------------------------------------------------
    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        try:
            data = tomllib.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return cfg
        for f in fields(cls):
            if f.name in data and isinstance(data[f.name], type(getattr(cfg, f.name))):
                setattr(cfg, f.name, data[f.name])
        return cfg

    def save(self) -> None:
        lines = ["# ross_camera: se reescribe solo desde la app"]
        for f in fields(self):
            v = getattr(self, f.name)
            if isinstance(v, bool):
                lines.append(f"{f.name} = {'true' if v else 'false'}")
            elif isinstance(v, int):
                lines.append(f"{f.name} = {v}")
            else:
                lines.append(f"{f.name} = {json.dumps(str(v), ensure_ascii=False)}")
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
