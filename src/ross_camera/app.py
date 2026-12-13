"""Application object and command line.

``Gio.Application`` with HANDLES_COMMAND_LINE gives us a *single instance* for free: if the
app is already open, ``ross-camera foto`` is forwarded to the running window (over D-Bus)
instead of starting a second one that would fight for the camera.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Gdk  # noqa: E402

from . import __version__
from .brand import build_css
from .config import Config
from .window import MainWindow

APP_ID = "com.rossmel.camera"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ross-camera", description="Cámara propia para rOS")
    p.add_argument("command", nargs="?", choices=["abrir", "foto", "video", "espejo"], default="abrir",
                   help="abrir (por defecto), foto, video (empieza/para) o espejo (activa/desactiva)")
    p.add_argument("--ventana", action="store_true", help="abrir en modo ventana")
    p.add_argument("--completo", action="store_true", help="abrir en modo completo")
    p.add_argument("--timer", type=int, choices=[0, 3, 5, 10], help="temporizador en segundos (foto/video)")
    p.add_argument("--cerrar", action="store_true", help="cerrar al terminar la foto")
    p.add_argument("--version", action="version", version=f"ross-camera {__version__}")
    return p


class CameraApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.cfg = Config.load()
        self.window: MainWindow | None = None
        GLib.set_application_name("ross_camera")

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        # Our own symbolic icons (mic, timer): drawn centered, unlike the ones in the system theme.
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(
            str(Path(__file__).parent / "icons"))
        css = Gtk.CssProvider()
        css.load_from_string(build_css())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER)

    def do_command_line(self, cmdline: Gio.ApplicationCommandLine) -> int:
        try:
            args = _parser().parse_args(cmdline.get_arguments()[1:])
        except SystemExit as e:           # --help / bad arguments: do not kill the running app
            return int(e.code or 0)
        first = self.window is None
        if first:
            self._pick_start_mode(args)
            self.window = MainWindow(self, self.cfg)
        win = self.window
        if not first:
            if args.completo:
                win.set_sidebar(True)
            elif args.ventana:
                win.set_sidebar(False)
        win.present()

        if args.timer is not None:
            win.cfg.timer = args.timer
        if args.command == "espejo":
            win.toggle_mirror()
        elif args.command in ("foto", "video"):
            win.set_action("photo" if args.command == "foto" else "video")
            # Give a freshly started window a moment to get its first frame.
            GLib.timeout_add(1200 if first else 0, self._shoot_later, args.cerrar and args.command == "foto")
        return 0

    def _pick_start_mode(self, args) -> None:
        if args.completo:
            self.cfg.start_mode = "full"
        elif args.ventana:
            self.cfg.start_mode = "window"

    def _shoot_later(self, close_after: bool) -> bool:
        if self.window is None:
            return False
        self.window.shoot()
        if close_after:
            GLib.timeout_add(1500 + self.window.cfg.timer * 1000, self.window.close)
        return False


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    return CameraApp().run(sys.argv)
