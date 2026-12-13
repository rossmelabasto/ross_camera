"""Index of what *this app* captured (the gallery only lists these, not your whole folder).

Stored as JSON in ~/.local/share/ross-camera/captures.json, newest first. Photo thumbnails
are scaled on the fly; video thumbnails are one frame extracted with ffmpeg and cached.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import CACHE_DIR, DATA_DIR

INDEX = DATA_DIR / "captures.json"
MAX_ITEMS = 200


@dataclass
class Capture:
    path: str
    kind: str      # "photo" | "video"
    time: float

    @property
    def exists(self) -> bool:
        return Path(self.path).exists()

    @property
    def thumb_path(self) -> Path:
        key = hashlib.sha1(self.path.encode()).hexdigest()[:16]
        return CACHE_DIR / "thumbs" / f"{key}.jpg"


def load() -> list[Capture]:
    try:
        raw = json.loads(INDEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = [Capture(**r) for r in raw if isinstance(r, dict) and {"path", "kind", "time"} <= r.keys()]
    return [c for c in items if c.exists]


def add(path: Path, kind: str) -> Capture:
    items = load()
    cap = Capture(str(path), kind, time.time())
    items.insert(0, cap)
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps([asdict(c) for c in items[:MAX_ITEMS]], ensure_ascii=False, indent=1),
                     encoding="utf-8")
    return cap
