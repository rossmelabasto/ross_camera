"""Talk to the camera driver through ``v4l2-ctl`` (package v4l-utils).

GStreamer's ``v4l2src`` can set controls too, but only at start-up. ``v4l2-ctl`` lets us
move the sliders while the preview is running, and also *list* what the camera supports,
so the sidebar only shows controls that really exist on this particular camera.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field

# Friendly Spanish names for the V4L2 controls we expose.
LABELS = {
    "brightness": "Brillo",
    "contrast": "Contraste",
    "saturation": "Saturación",
    "hue": "Tono",
    "gamma": "Gamma",
    "sharpness": "Nitidez",
    "white_balance_automatic": "Balance de blancos automático",
    "white_balance_temperature": "Temperatura de color",
    "backlight_compensation": "Compensación de contraluz",
    "gain": "Ganancia",
    "zoom_absolute": "Zoom",
    "focus_absolute": "Enfoque",
    "focus_automatic_continuous": "Enfoque automático",
    "auto_exposure": "Exposición automática",
    "exposure_time_absolute": "Exposición",
    "exposure_dynamic_framerate": "Bajar FPS con poca luz",
}
# Order in which they appear in the sidebar (unknown ones are skipped on purpose).
ORDER = list(LABELS)


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


@dataclass
class Control:
    name: str
    kind: str            # "int" | "bool" | "autoexp" (the auto_exposure menu, shown as a switch)
    minimum: int = 0
    maximum: int = 1
    step: int = 1
    default: int = 0
    value: int = 0
    inactive: bool = False

    @property
    def label(self) -> str:
        return LABELS.get(self.name, self.name)


def list_controls(device: str) -> list[Control]:
    found: dict[str, Control] = {}
    pattern = re.compile(r"^\s*(\w+)\s+0x[0-9a-f]+\s+\((int|bool|menu)\)\s*:\s*(.*)$")
    for line in _run(["v4l2-ctl", "-d", device, "-l"]).splitlines():
        m = pattern.match(line)
        if not m or m.group(1) not in LABELS:
            continue
        name, kind, rest = m.groups()
        kv = dict(re.findall(r"(\w+)=(-?\d+)", rest))
        flags = rest.split("flags=")[-1] if "flags=" in rest else ""
        if "read-only" in flags:
            continue
        if kind == "menu":
            # V4L2 "auto_exposure" is a menu: 1 = manual, 3 = aperture priority (automatic).
            # We show it as a plain on/off switch; other menus are not exposed.
            if name != "auto_exposure":
                continue
            found[name] = Control(name=name, kind="autoexp", value=int(kv.get("value", 3)))
            continue
        found[name] = Control(
            name=name, kind=kind,
            minimum=int(kv.get("min", 0)), maximum=int(kv.get("max", 1)),
            step=max(1, int(kv.get("step", 1))), default=int(kv.get("default", 0)),
            value=int(kv.get("value", kv.get("default", 0))),
            inactive="inactive" in flags,
        )
    return [found[n] for n in ORDER if n in found]


AUTO_EXPOSURE_ON, AUTO_EXPOSURE_OFF = 3, 1


def set_control(device: str, name: str, value: int) -> None:
    _run(["v4l2-ctl", "-d", device, "-c", f"{name}={int(value)}"])


@dataclass
class Camera:
    name: str
    device: str


def list_cameras() -> list[Camera]:
    """First /dev/video node of every real camera (skips v4l2loopback virtual ones)."""
    cams: list[Camera] = []
    block_name, nodes = None, []

    def flush():
        if block_name and nodes and "ross_camera" not in block_name and "Dummy" not in block_name:
            cams.append(Camera(re.sub(r"\s*\(.*\)\s*:?$", "", block_name).strip(" :"), nodes[0]))

    for line in _run(["v4l2-ctl", "--list-devices"]).splitlines():
        if not line.strip():
            continue
        if not line.startswith(("\t", " ")):
            flush()
            block_name, nodes = line.strip(), []
        elif line.strip().startswith("/dev/video"):
            nodes.append(line.strip())
    flush()
    # Demos and tests: ROSS_CAMERA_DEVICE=/dev/videoN adds a source (e.g. a loopback fed by ffmpeg).
    extra = os.environ.get("ROSS_CAMERA_DEVICE")
    if extra:
        cams.insert(0, Camera("Cámara de prueba", extra))
    return cams


def list_modes(device: str) -> dict[tuple[str, int, int], list[int]]:
    """{(format, width, height): [fps, ...]} for MJPG and YUYV, the two we can decode."""
    out = _run(["v4l2-ctl", "-d", device, "--list-formats-ext"])
    modes: dict[tuple[str, int, int], set[int]] = {}
    fmt, size = None, None
    for line in out.splitlines():
        if m := re.search(r"\[\d+\]: '(\w+)'", line):
            fmt = m.group(1)
        elif m := re.search(r"Size: Discrete (\d+)x(\d+)", line):
            size = (int(m.group(1)), int(m.group(2)))
        elif m := re.search(r"\(([\d.]+) fps\)", line):
            if fmt in ("MJPG", "YUYV") and size:
                modes.setdefault((fmt, *size), set()).add(round(float(m.group(1))))
    return {k: sorted(v, reverse=True) for k, v in modes.items()}


def best_format(modes: dict[tuple[str, int, int], list[int]], w: int, h: int) -> str | None:
    """MJPG is lighter on USB than YUYV, so prefer it when both exist for a size."""
    for fmt in ("MJPG", "YUYV"):
        if (fmt, w, h) in modes:
            return fmt
    return None


@dataclass
class Resolution:
    width: int
    height: int
    fmt: str
    fps: list[int] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.width}×{self.height}"


def resolutions(modes: dict[tuple[str, int, int], list[int]]) -> list[Resolution]:
    sizes = sorted({(w, h) for (_fmt, w, h) in modes}, reverse=True)
    out = []
    for w, h in sizes:
        fmt = best_format(modes, w, h)
        if fmt is not None:
            out.append(Resolution(w, h, fmt, modes[(fmt, w, h)]))
    return out
