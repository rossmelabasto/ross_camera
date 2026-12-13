"""Main window: the picture, a floating control bar, and an optional sidebar.

Two modes share ONE window and ONE running pipeline:
  - "window": only the picture; controls fade in when the mouse moves.
  - "full":   same picture + a sidebar (settings, image adjustments, gallery).
Tab switches between them. The mode you used last is remembered (or a fixed default).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import store, v4l
from .config import CACHE_DIR, Config
from .picture import MirrorPicture
from .pipeline import Camera, Transform

log = logging.getLogger("ross_camera")
HIDE_AFTER_MS = 2000
TIMERS = [0, 3, 5, 10]
ROTATIONS = [0, 90, 180, 270]
LOOPBACK_HELP = ("Falta la cámara virtual. Carga el módulo con: "
                 "sudo modprobe v4l2loopback devices=1 video_nr=10 card_label=ross_camera exclusive_caps=1")


def _icon_button(icon: str, tooltip: str, css: str | None = None) -> Gtk.Button:
    b = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
    b.set_focusable(False)          # keep the keyboard for the shortcuts, not for button focus
    if css:
        b.add_css_class(css)
    return b


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, cfg: Config):
        super().__init__(application=app, title="ross_camera")
        self.add_css_class("rosscam")
        self.cfg = cfg
        self.camera = Camera()
        self.cameras: list[v4l.Camera] = []
        self.resolutions: list[v4l.Resolution] = []
        self._populating = False
        self._hide_id = 0
        self._countdown_id = 0
        self._rec_started = 0.0
        self._rec_tick_id = 0
        self._controls_widgets: dict[str, Gtk.Widget] = {}

        mode_full = (cfg.last_mode if cfg.start_mode == "last" else cfg.start_mode) == "full"
        self.set_default_size(1180 if mode_full else 820, 560 if mode_full else 480)

        self._build_ui()
        self._build_shortcuts()
        self.set_sidebar(mode_full, remember=False)

        self.camera.connect("paintable", self._on_paintable)
        self.camera.connect("error", self._on_error)
        self.camera.connect("recorded", self._on_recorded)
        self.camera.connect("recording-changed", self._on_recording_changed)
        self.connect("close-request", self._on_close)
        GLib.idle_add(self._start_camera)

    # ================================================================== UI construction
    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.set_content(root)

        # hexpand=False on purpose: a hidden Revealer inherits "expand" from the preferences page
        # inside it, and GTK then gives it half of the free width even when it is collapsed.
        self.sidebar_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT, transition_duration=180,
            hexpand=False)
        self.sidebar_revealer.set_child(self._build_sidebar())
        root.append(self.sidebar_revealer)

        # The picture area. WindowHandle lets you drag the window by grabbing the image,
        # because in "window" mode there is no title bar to grab.
        handle = Gtk.WindowHandle(hexpand=True, vexpand=True)
        root.append(handle)
        self.overlay = Gtk.Overlay()
        self.overlay.add_css_class("stage")
        handle.set_child(self.overlay)

        self.picture = MirrorPicture()
        self.overlay.set_child(self.picture)

        self.flash = Gtk.Box(can_target=False)
        self.flash.add_css_class("flash")
        self.overlay.add_overlay(self.flash)

        self.countdown = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                                   can_target=False, visible=False)
        self.countdown.add_css_class("countdown")
        self.overlay.add_overlay(self.countdown)

        self.message = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, wrap=True,
                                 max_width_chars=48, justify=Gtk.Justification.CENTER, visible=False)
        self.message.add_css_class("message")
        self.overlay.add_overlay(self.message)

        # top: info (left), REC (center), close (right). Shown with the controls.
        self.top = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.CROSSFADE,
                                valign=Gtk.Align.START, can_target=False)
        top_box = Gtk.CenterBox(margin_top=12, margin_start=14, margin_end=14)
        self.info = Gtk.Label(label="", halign=Gtk.Align.START)
        self.info.add_css_class("pill")
        top_box.set_start_widget(self.info)
        close_btn = _icon_button("window-close-symbolic", "Cerrar (Esc)", "topbtn")
        close_btn.connect("clicked", lambda *_: self.close())
        top_box.set_end_widget(close_btn)
        self.top.set_child(top_box)
        self.overlay.add_overlay(self.top)

        # Notices (replace Adw toasts, which can only sit at the bottom and cover the buttons).
        self.toast_rev = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                      halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                                      margin_top=60, can_target=False)
        self.toast_label = Gtk.Label(wrap=True, max_width_chars=56, justify=Gtk.Justification.CENTER)
        self.toast_label.add_css_class("toast")
        self.toast_rev.set_child(self.toast_label)
        self._toast_id = 0
        self.overlay.add_overlay(self.toast_rev)

        # REC pill: always visible while recording.
        self.rec_pill = Gtk.Label(label="● REC 00:00", halign=Gtk.Align.CENTER, valign=Gtk.Align.START,
                                  margin_top=14, can_target=False, visible=False)
        self.rec_pill.add_css_class("pill")
        self.rec_pill.add_css_class("rec")
        self.overlay.add_overlay(self.rec_pill)

        # bottom: the control bar.
        self.bar_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.CROSSFADE,
                                         transition_duration=160, halign=Gtk.Align.CENTER,
                                         valign=Gtk.Align.END, margin_bottom=18)
        self.bar_revealer.set_child(self._build_bar())
        self.overlay.add_overlay(self.bar_revealer)
        self._show_controls()

        self._size_class = ""
        self.overlay.add_tick_callback(self._on_tick)

        # Everything exists now: fill the widgets from the saved config.
        self._sync_rows()
        self._fill_gallery()

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda *_: self._show_controls())
        motion.connect("enter", lambda *_: self._show_controls())
        self.overlay.add_controller(motion)

    def _build_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        bar.add_css_class("bar")

        self.btn_mirror = _icon_button("object-flip-horizontal-symbolic", "Espejo (M)")
        self.btn_mirror.connect("clicked", lambda *_: self.toggle_mirror())
        self.btn_vflip = _icon_button("object-flip-vertical-symbolic", "Voltear vertical (V)")
        self.btn_vflip.connect("clicked", lambda *_: self.toggle_vflip())
        self.btn_rotate = _icon_button("view-refresh-symbolic", "Girar 90° (R)")
        self.btn_rotate.connect("clicked", lambda *_: self.rotate())
        for b in (self.btn_mirror, self.btn_vflip, self.btn_rotate):
            bar.append(b)

        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=10, margin_bottom=10))

        self.btn_timer = Gtk.Button(tooltip_text="Temporizador (T)")
        self.btn_timer.set_focusable(False)
        timer_box = Gtk.Box(spacing=4)
        timer_box.append(Gtk.Image(icon_name="ross-timer-symbolic"))
        self.timer_label = Gtk.Label(label="")
        self.timer_label.add_css_class("timer-label")
        timer_box.append(self.timer_label)
        self.btn_timer.set_child(timer_box)
        self.btn_timer.connect("clicked", lambda *_: self.cycle_timer())
        bar.append(self.btn_timer)

        self.shutter = Gtk.Button(tooltip_text="Disparar (Espacio)")
        self.shutter.set_focusable(False)
        self.shutter.add_css_class("shutter")
        self.shutter.connect("clicked", lambda *_: self.shoot())
        bar.append(self.shutter)

        seg = Gtk.Box(valign=Gtk.Align.CENTER)
        seg.add_css_class("seg")
        self.tg_photo = Gtk.ToggleButton(icon_name="camera-photo-symbolic", tooltip_text="Foto")
        self.tg_video = Gtk.ToggleButton(icon_name="camera-video-symbolic", tooltip_text="Video",
                                         group=self.tg_photo)
        for t in (self.tg_photo, self.tg_video):
            t.set_focusable(False)
            seg.append(t)
        self.tg_photo.connect("toggled", lambda b: b.get_active() and self.set_action("photo"))
        self.tg_video.connect("toggled", lambda b: b.get_active() and self.set_action("video"))
        bar.append(seg)

        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_top=10, margin_bottom=10))

        self.btn_float = _icon_button("view-restore-symbolic", "Flotante / en mosaico (W)")
        self.btn_float.connect("clicked", lambda *_: self.toggle_floating())
        self.btn_float.set_visible(bool(os.environ.get("NIRI_SOCKET")))   # only meaningful under niri
        bar.append(self.btn_float)

        self.btn_mic = _icon_button("ross-mic-symbolic", "Micrófono al grabar (A)")
        self.btn_mic.connect("clicked", lambda *_: self.toggle_mic())
        bar.append(self.btn_mic)

        self.btn_side = _icon_button("sidebar-show-symbolic", "Mostrar u ocultar el panel (Tab)")
        self.btn_side.connect("clicked", lambda *_: self.set_sidebar(not self.sidebar_revealer.get_reveal_child()))
        bar.append(self.btn_side)
        self.bar = bar
        # Without this every button stretches to the height of the tall shutter and the
        # "on" highlight turns into a vertical capsule instead of a circle.
        child = bar.get_first_child()
        while child is not None:
            if isinstance(child, (Gtk.Button, Gtk.Box)):
                child.set_valign(Gtk.Align.CENTER)
                child.set_halign(Gtk.Align.CENTER)
            child = child.get_next_sibling()
        # Buttons hidden when the window is very small (see _on_tick).
        self._optional = [self.btn_vflip, self.btn_rotate, self.btn_timer, self.btn_float]
        return bar

    def _build_sidebar(self) -> Gtk.Widget:
        page = Adw.PreferencesPage(hexpand=False)
        page.set_size_request(340, -1)
        page.add_css_class("sidebar")

        # --- image --------------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Imagen")
        self.row_mirror = Adw.SwitchRow(title="Espejo", subtitle="Como un espejo de verdad (tecla M)")
        self.row_mirror.connect("notify::active", self._on_row_mirror)
        self.row_vflip = Adw.SwitchRow(title="Voltear vertical", subtitle="Tecla V")
        self.row_vflip.connect("notify::active", self._on_row_vflip)
        self.row_rot = Adw.ComboRow(title="Giro", model=Gtk.StringList.new(["0°", "90°", "180°", "270°"]))
        self.row_rot.connect("notify::selected", self._on_row_rot)
        self.row_savemirror = Adw.SwitchRow(title="Guardar con espejo",
                                            subtitle="Apagado: fotos y videos salen como te ven los demás")
        self.row_savemirror.connect("notify::active", self._on_row_savemirror)
        for r in (self.row_mirror, self.row_vflip, self.row_rot, self.row_savemirror):
            g.add(r)
        page.add(g)

        # --- camera quality -------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Cámara y calidad")
        self.row_cam = Adw.ComboRow(title="Cámara")
        self.row_cam.connect("notify::selected", self._on_row_cam)
        self.row_res = Adw.ComboRow(title="Resolución")
        self.row_res.connect("notify::selected", self._on_row_res)
        self.row_fps = Adw.ComboRow(title="Fotogramas por segundo")
        self.row_fps.connect("notify::selected", self._on_row_fps)
        for r in (self.row_cam, self.row_res, self.row_fps):
            g.add(r)
        page.add(g)

        # --- live adjustments (filled when the camera is known) --------------------------
        self.adjust_group = Adw.PreferencesGroup(title="Ajustes en vivo")
        page.add(self.adjust_group)

        # --- output -----------------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Salida")
        self.row_audio = Adw.SwitchRow(title="Grabar micrófono")
        self.row_audio.connect("notify::active", self._on_row_audio)
        self.row_virtual = Adw.SwitchRow(title="Cámara virtual",
                                         subtitle="Para Meet, Zoom y OBS (dispositivo ross_camera)")
        self.row_virtual.connect("notify::active", self._on_row_virtual)
        self.row_start = Adw.ComboRow(title="Abrir en",
                                      model=Gtk.StringList.new(["Último modo usado", "Siempre ventana", "Siempre completo"]))
        self.row_start.connect("notify::selected", self._on_row_start)
        for r in (self.row_audio, self.row_virtual, self.row_start):
            g.add(r)
        page.add(g)

        # --- gallery ----------------------------------------------------------------------
        g = Adw.PreferencesGroup(title="Galería", description="Lo que has capturado con esta app")
        self.gallery = Gtk.FlowBox(max_children_per_line=3, min_children_per_line=3,
                                   selection_mode=Gtk.SelectionMode.NONE, row_spacing=6, column_spacing=6)
        self.gallery.add_css_class("gallery")
        g.add(self.gallery)
        page.add(g)

        return page

    # ====================================================================== shortcuts
    def _build_shortcuts(self) -> None:
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def _on_key(self, _ctl, keyval, _code, state) -> bool:
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        name = Gdk.keyval_name(keyval) or ""
        if isinstance(self.get_focus(), Gtk.Editable):     # typing a value: shortcuts must not fire
            if name == "Escape":
                self.set_focus(None)
                return True
            return False
        actions = {
            "space": self.shoot, "m": self.toggle_mirror, "v": self.toggle_vflip, "r": self.rotate,
            "t": self.cycle_timer, "f": self.toggle_fullscreen, "w": self.toggle_floating, "a": self.toggle_mic,
            "Tab": lambda: self.set_sidebar(not self.sidebar_revealer.get_reveal_child()),
            "Escape": self._escape,
        }
        fn = actions.get(name.lower() if len(name) == 1 else name)
        if fn is None:
            return False
        fn()
        return True

    def _escape(self) -> None:
        if self._countdown_id:
            self._cancel_countdown()
        elif self.is_fullscreen():
            self.unfullscreen()
        else:
            self.close()

    # ======================================================================= state sync
    def _sync_rows(self) -> None:
        """Push the config values into the widgets without triggering their handlers."""
        self._populating = True
        c = self.cfg
        self.row_mirror.set_active(c.mirror)
        self.row_vflip.set_active(c.vflip)
        self.row_rot.set_selected(ROTATIONS.index(c.rotation) if c.rotation in ROTATIONS else 0)
        self.row_savemirror.set_active(c.save_mirrored)
        self.row_audio.set_active(c.record_audio)
        self.row_virtual.set_active(False)     # the virtual camera always starts off
        self.row_start.set_selected({"last": 0, "window": 1, "full": 2}.get(c.start_mode, 0))
        self._populating = False
        self._refresh_bar()

    def _refresh_bar(self) -> None:
        c = self.cfg
        for btn, on in ((self.btn_mirror, c.mirror), (self.btn_vflip, c.vflip), (self.btn_rotate, c.rotation != 0)):
            btn.add_css_class("on") if on else btn.remove_css_class("on")
        self.btn_mic.set_icon_name("ross-mic-symbolic" if c.record_audio else "ross-mic-off-symbolic")
        self.btn_mic.add_css_class("on") if c.record_audio else self.btn_mic.remove_css_class("on")
        self.timer_label.set_label(f"{c.timer}s" if c.timer else "")
        self.timer_label.set_visible(bool(c.timer))    # an empty label would push the icon off-center
        self.btn_timer.add_css_class("on") if c.timer else self.btn_timer.remove_css_class("on")
        video = c.action == "video"
        (self.tg_video if video else self.tg_photo).set_active(True)
        self.shutter.add_css_class("video") if video else self.shutter.remove_css_class("video")
        self.shutter.set_tooltip_text("Grabar / parar (Espacio)" if video else "Foto (Espacio)")

    def _apply_transforms(self) -> None:
        c = self.cfg
        self.picture.set_transform(Transform(c.mirror, c.vflip, c.rotation))   # instant, GPU
        self.camera.set_transforms(
            Transform(c.mirror, c.vflip, c.rotation),
            Transform(c.mirror and c.save_mirrored, c.vflip, c.rotation))
        self._refresh_bar()
        c.save()

    # ----- actions used by buttons, keys and the command line --------------------------
    def toggle_mirror(self) -> None:
        self.cfg.mirror = not self.cfg.mirror
        self._sync_rows()
        self._apply_transforms()
        self.notify_text("Espejo " + ("activado" if self.cfg.mirror else "desactivado"))

    def toggle_vflip(self) -> None:
        self.cfg.vflip = not self.cfg.vflip
        self._sync_rows()
        self._apply_transforms()

    def rotate(self) -> None:
        self.cfg.rotation = (self.cfg.rotation + 90) % 360
        self._sync_rows()
        self._apply_transforms()

    def cycle_timer(self) -> None:
        i = TIMERS.index(self.cfg.timer) if self.cfg.timer in TIMERS else 0
        self.cfg.timer = TIMERS[(i + 1) % len(TIMERS)]
        self.cfg.save()
        self._refresh_bar()
        self.notify_text(f"Temporizador {self.cfg.timer} s" if self.cfg.timer else "Sin temporizador")

    def toggle_mic(self) -> None:
        self.cfg.record_audio = not self.cfg.record_audio
        self.cfg.save()
        self._sync_rows()
        self.notify_text("Micrófono " + ("activado" if self.cfg.record_audio else "silenciado") + " al grabar")

    def set_action(self, action: str) -> None:
        if self.camera.recording:
            self._refresh_bar()
            return
        self.cfg.action = action
        self.cfg.save()
        self._refresh_bar()

    def toggle_fullscreen(self) -> None:
        self.unfullscreen() if self.is_fullscreen() else self.fullscreen()

    def set_sidebar(self, show: bool, remember: bool = True) -> None:
        self.sidebar_revealer.set_reveal_child(show)
        self.btn_side.add_css_class("on") if show else self.btn_side.remove_css_class("on")
        if remember:
            self.cfg.last_mode = "full" if show else "window"
            self.cfg.save()

    def toggle_floating(self) -> None:
        """Ask niri to float/tile THIS window. (A Wayland app cannot do it by itself.)"""
        try:
            wins = json.loads(subprocess.run(["niri", "msg", "--json", "windows"], capture_output=True,
                                             text=True, timeout=3).stdout)
            me = next(w for w in wins if w["pid"] == os.getpid() or w["app_id"] == "com.rossmel.camera")
            subprocess.run(["niri", "msg", "action", "toggle-window-floating", "--id", str(me["id"])],
                           capture_output=True, timeout=3)
            self.notify_text("En mosaico" if me["is_floating"] else "Flotante")
        except (OSError, subprocess.SubprocessError, StopIteration, ValueError, KeyError):
            self.notify_text("No pude cambiar a flotante (¿no estás en niri?)")

    # ===================================================================== camera start
    def _start_camera(self) -> bool:
        c = self.cfg
        self.cameras = v4l.list_cameras()
        if not any(cam.device == c.device for cam in self.cameras) and self.cameras:
            c.device = self.cameras[0].device
        self._populating = True
        self.row_cam.set_model(Gtk.StringList.new([cam.name for cam in self.cameras] or ["(ninguna)"]))
        self.row_cam.set_selected(next((i for i, cam in enumerate(self.cameras) if cam.device == c.device), 0))
        self._populating = False
        self._load_modes()
        self._apply_transforms()
        self._build_adjustments()
        self._open_camera()
        return False

    def _load_modes(self) -> None:
        c = self.cfg
        modes = v4l.list_modes(c.device)
        self.resolutions = v4l.resolutions(modes)
        if not self.resolutions:
            return
        if not any(r.width == c.width and r.height == c.height for r in self.resolutions):
            pick = next((r for r in self.resolutions if r.width <= 1280), self.resolutions[-1])
            c.width, c.height = pick.width, pick.height
        res = self._current_res()
        if c.fps not in res.fps:
            c.fps = res.fps[0] if 30 not in res.fps else 30
        self._populating = True
        self.row_res.set_model(Gtk.StringList.new([f"{r.label}  {r.fmt}" for r in self.resolutions]))
        self.row_res.set_selected(self.resolutions.index(res))
        self._fill_fps(res)
        self._populating = False

    def _current_res(self) -> v4l.Resolution:
        c = self.cfg
        return next((r for r in self.resolutions if r.width == c.width and r.height == c.height),
                    self.resolutions[0])

    def _fill_fps(self, res: v4l.Resolution) -> None:
        self.row_fps.set_model(Gtk.StringList.new([f"{f} fps" for f in res.fps]))
        self.row_fps.set_selected(res.fps.index(self.cfg.fps) if self.cfg.fps in res.fps else 0)

    def _open_camera(self) -> None:
        if not self.resolutions:
            self._show_message("No encuentro ninguna cámara.\nConecta una o revisa que /dev/video0 exista.")
            return
        c, res = self.cfg, self._current_res()
        self.message.set_visible(False)
        if c.keep_fps:
            # Many webcams lengthen the exposure in dim light and silently fall to ~10 fps
            # ("exposure_dynamic_framerate"). Measured here: 10 fps on, 27.7 fps off.
            v4l.set_control(c.device, "exposure_dynamic_framerate", 0)
        self.camera.start(c.device, res.width, res.height, c.fps, res.fmt)
        self.info.set_label(f"{res.width}×{res.height} · {c.fps} fps")
        c.save()

    def _build_adjustments(self) -> None:
        """One slider/switch per control that THIS camera supports."""
        for w in self._controls_widgets.values():
            self.adjust_group.remove(w)
        self._controls_widgets.clear()
        for ctl in v4l.list_controls(self.cfg.device):
            if ctl.kind in ("bool", "autoexp"):
                row = Adw.SwitchRow(title=ctl.label)
                row.set_active(ctl.value == v4l.AUTO_EXPOSURE_ON if ctl.kind == "autoexp" else bool(ctl.value))
                row.connect("notify::active", self._on_ctl_bool, ctl.name)
            else:
                row = Adw.ActionRow(title=ctl.label)
                scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, ctl.minimum, ctl.maximum, ctl.step)
                scale.set_value(ctl.value)
                scale.set_size_request(104, -1)      # same width for all sliders so they line up
                scale.set_hexpand(False)
                scale.set_valign(Gtk.Align.CENTER)
                scale.set_draw_value(False)
                scale.set_sensitive(not ctl.inactive)
                # Editable value: type a number, press Enter (or click away). It is clamped to the
                # control's own range and snapped to its step, so no out-of-range value gets through.
                entry = Gtk.Entry(width_chars=4, max_width_chars=4, xalign=1.0, valign=Gtk.Align.CENTER,
                                  input_purpose=Gtk.InputPurpose.NUMBER, sensitive=not ctl.inactive)
                entry.add_css_class("value-entry")
                entry.set_text(str(ctl.value))
                editing = {"on": False}
                scale.connect("value-changed", lambda sc, e=entry, ed=editing:
                              e.set_text(str(int(sc.get_value()))) if not ed["on"] else None)
                scale.connect("value-changed", self._on_ctl_scale, ctl.name)
                self._protect_from_scroll(scale)

                def commit(*_a, e=entry, sc=scale, c=ctl):
                    try:
                        v = int(e.get_text().strip())
                    except ValueError:
                        e.set_text(str(int(sc.get_value())))      # not a number: put the old one back
                        return
                    v = max(c.minimum, min(c.maximum, v))
                    v = min(c.maximum, c.minimum + round((v - c.minimum) / c.step) * c.step)
                    sc.set_value(v)
                    e.set_text(str(int(sc.get_value())))

                def on_activate(*_a):
                    commit()
                    self.set_focus(None)

                entry.connect("activate", on_activate)
                focus = Gtk.EventControllerFocus()
                focus.connect("enter", lambda *_a, ed=editing: ed.update(on=True))
                focus.connect("leave", lambda *_a, ed=editing: (ed.update(on=False), commit())[1])
                entry.add_controller(focus)
                reset = Gtk.Button(icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER,
                                   tooltip_text="Valor por defecto")
                reset.add_css_class("flat")
                reset.connect("clicked", lambda _b, s=scale, d=ctl.default: s.set_value(d))
                row.add_suffix(scale)
                row.add_suffix(entry)
                row._entry = entry
                row.add_suffix(reset)
                row._scale = scale          # keep a handle to refresh sensitivity later
            self.adjust_group.add(row)
            self._controls_widgets[ctl.name] = row

    def _protect_from_scroll(self, scale: Gtk.Scale) -> None:
        """A slider must only move when you click and drag it, never from mouse-wheel scrolling.

        By default GTK lets a Scale eat the wheel, so scrolling the sidebar changes whatever
        slider happens to be under the pointer. We catch the wheel first (CAPTURE phase),
        scroll the sidebar ourselves, and stop the event so the slider never sees it.
        """
        ctl = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        ctl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        def on_scroll(_c, _dx, dy):
            sw = scale.get_ancestor(Gtk.ScrolledWindow)
            if sw is not None:
                adj = sw.get_vadjustment()
                adj.set_value(adj.get_value() + dy * 48)
            return True

        ctl.connect("scroll", on_scroll)
        scale.add_controller(ctl)

    def _on_ctl_scale(self, scale: Gtk.Scale, name: str) -> None:
        v4l.set_control(self.cfg.device, name, int(scale.get_value()))

    def _on_ctl_bool(self, row: Adw.SwitchRow, _p, name: str) -> None:
        if self._populating:
            return
        if name == "auto_exposure":
            v4l.set_control(self.cfg.device, name,
                            v4l.AUTO_EXPOSURE_ON if row.get_active() else v4l.AUTO_EXPOSURE_OFF)
        else:
            v4l.set_control(self.cfg.device, name, int(row.get_active()))
        if name == "exposure_dynamic_framerate":
            self.cfg.keep_fps = not row.get_active()      # remember the choice
            self.cfg.save()
        # Switching "automatic" on/off enables or disables its manual slider.
        GLib.timeout_add(150, self._refresh_adjustments)

    def _refresh_adjustments(self) -> bool:
        for ctl in v4l.list_controls(self.cfg.device):
            row = self._controls_widgets.get(ctl.name)
            if row is not None and hasattr(row, "_scale"):
                row._scale.set_sensitive(not ctl.inactive)
                row._entry.set_sensitive(not ctl.inactive)
        return False

    # ===================================================================== row handlers
    def _on_row_mirror(self, row, _p):
        if not self._populating:
            self.cfg.mirror = row.get_active()
            self._apply_transforms()

    def _on_row_vflip(self, row, _p):
        if not self._populating:
            self.cfg.vflip = row.get_active()
            self._apply_transforms()

    def _on_row_rot(self, row, _p):
        if not self._populating:
            self.cfg.rotation = ROTATIONS[row.get_selected()]
            self._apply_transforms()

    def _on_row_savemirror(self, row, _p):
        if not self._populating:
            self.cfg.save_mirrored = row.get_active()
            self._apply_transforms()

    def _on_row_audio(self, row, _p):
        if not self._populating:
            self.cfg.record_audio = row.get_active()
            self.cfg.save()

    def _on_row_start(self, row, _p):
        if not self._populating:
            self.cfg.start_mode = ["last", "window", "full"][row.get_selected()]
            self.cfg.save()

    def _on_row_cam(self, row, _p):
        if self._populating or not self.cameras:
            return
        self.cfg.device = self.cameras[row.get_selected()].device
        self._load_modes()
        self._build_adjustments()
        self._open_camera()

    def _on_row_res(self, row, _p):
        if self._populating or not self.resolutions:
            return
        res = self.resolutions[row.get_selected()]
        self.cfg.width, self.cfg.height = res.width, res.height
        if self.cfg.fps not in res.fps:
            self.cfg.fps = 30 if 30 in res.fps else res.fps[0]
        self._populating = True
        self._fill_fps(res)
        self._populating = False
        self._restart_camera()

    def _on_row_fps(self, row, _p):
        if self._populating or not self.resolutions:
            return
        self.cfg.fps = self._current_res().fps[row.get_selected()]
        self._restart_camera()

    def _on_row_virtual(self, row, _p):
        if self._populating:
            return
        want = row.get_active()
        if not self.camera.set_virtual(want, self.cfg.virtual_device) and want:
            self._populating = True
            row.set_active(False)
            self._populating = False
            self.notify_text(LOOPBACK_HELP, timeout=10)
        self.cfg.virtual_cam = row.get_active()

    def _restart_camera(self) -> None:
        if self.camera.recording:
            self.notify_text("Para la grabación antes de cambiar la calidad")
            return
        self._open_camera()

    # ====================================================================== shooting
    def shoot(self) -> None:
        if self._countdown_id:
            self._cancel_countdown()
            return
        if self.cfg.action == "video" and self.camera.recording:
            self.camera.stop_recording()
            return
        action = self._do_photo if self.cfg.action == "photo" else self._do_record
        if self.cfg.timer > 0:
            self._start_countdown(self.cfg.timer, action)
        else:
            action()

    def _start_countdown(self, seconds: int, then) -> None:
        self._left = seconds
        self.countdown.set_label(str(seconds))
        self.countdown.set_visible(True)

        def tick():
            self._left -= 1
            if self._left <= 0:
                self._cancel_countdown()
                then()
                return False
            self.countdown.set_label(str(self._left))
            return True

        self._countdown_id = GLib.timeout_add_seconds(1, tick)

    def _cancel_countdown(self) -> None:
        if self._countdown_id:
            GLib.source_remove(self._countdown_id)
        self._countdown_id = 0
        self.countdown.set_visible(False)

    def _stamp(self, ext: str) -> str:
        return datetime.now().strftime("ross_%Y%m%d_%H%M%S") + "." + ext

    def _do_photo(self) -> None:
        path = self.cfg.photos_path / self._stamp("jpg")
        log.info("foto -> %s (camara activa: %s)", path, self.camera.running)
        self._flash()
        if self.camera.take_photo(path):
            self._added(store.add(path, "photo"))
            self.notify_text(f"Foto guardada en {path.parent}")
        else:
            self.notify_text("No se pudo tomar la foto")

    def _do_record(self) -> None:
        path = self.cfg.videos_path / self._stamp("mp4")
        if not self.camera.start_recording(path, self.cfg.record_audio):
            self.notify_text("No se pudo empezar a grabar")

    def _flash(self) -> None:
        self.flash.add_css_class("on")
        GLib.timeout_add(70, lambda: (self.flash.remove_css_class("on"), False)[1])

    # =============================================================== camera callbacks
    def _on_paintable(self, _cam, paintable) -> None:
        self.picture.set_paintable(paintable)

    def _on_error(self, _cam, text: str) -> None:
        busy = "busy" in text.lower()
        self._show_message("La cámara está ocupada por otro programa.\nCiérralo y vuelve a abrir esta ventana."
                           if busy else f"Error de cámara:\n{text}")

    def _show_message(self, text: str) -> None:
        self.message.set_label(text)
        self.message.set_visible(True)

    def _on_recording_changed(self, _cam, rec: bool) -> None:
        if rec:
            self.shutter.add_css_class("rec")
            self._rec_started = time.monotonic()
            self.rec_pill.set_visible(True)
            self._rec_tick()
            self._rec_tick_id = GLib.timeout_add_seconds(1, self._rec_tick)
        else:
            self.shutter.remove_css_class("rec")
            self.rec_pill.set_visible(False)
            if self._rec_tick_id:
                GLib.source_remove(self._rec_tick_id)
            self._rec_tick_id = 0

    def _rec_tick(self) -> bool:
        s = int(time.monotonic() - self._rec_started)
        self.rec_pill.set_label(f"● REC {s // 60:02d}:{s % 60:02d}")
        return True

    def _on_recorded(self, _cam, path: str) -> None:
        cap = store.add(Path(path), "video")
        self._make_video_thumb(cap)
        self.notify_text(f"Video guardado en {Path(path).parent}")

    # ========================================================================= gallery
    def _make_video_thumb(self, cap: store.Capture) -> None:
        cap.thumb_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = Gio.Subprocess.new(
                ["ffmpeg", "-y", "-loglevel", "error", "-ss", "0.5", "-i", cap.path, "-frames:v", "1",
                 "-vf", "scale=240:-1", str(cap.thumb_path)], Gio.SubprocessFlags.NONE)
        except GLib.Error:
            self._added(cap)
            return
        proc.wait_async(None, lambda *_: self._added(cap))

    def _added(self, cap: store.Capture) -> None:
        self.gallery.prepend(self._thumb_widget(cap))

    def _fill_gallery(self) -> None:
        for cap in store.load()[:48]:
            self.gallery.append(self._thumb_widget(cap))

    def _thumb_widget(self, cap: store.Capture) -> Gtk.Widget:
        btn = Gtk.Button(tooltip_text=Path(cap.path).name)
        btn.add_css_class("flat")
        src = Path(cap.path) if cap.kind == "photo" else cap.thumb_path
        pic = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER)
        pic.set_size_request(96, 72)
        try:
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(src), 192, 144, True)
            pic.set_paintable(Gdk.Texture.new_for_pixbuf(pix))
        except GLib.Error:
            pic.set_paintable(None)
        btn.set_child(pic)
        btn.connect("clicked", lambda *_: Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(cap.path).get_uri(), None))
        return btn

    def _on_tick(self, widget, _clock) -> bool:
        """Pick a size step from the width of the picture area (responsive controls)."""
        w = widget.get_width()
        step = "tiny" if w < 430 else "compact" if w < 720 else ""
        if step != self._size_class:
            for name in ("compact", "tiny"):
                self.remove_css_class(name)
            if step:
                self.add_css_class(step)
            self._size_class = step
            for b in self._optional:
                if b is not self.btn_float or os.environ.get("NIRI_SOCKET"):
                    b.set_visible(step != "tiny")
        return True      # keep the callback alive

    # ============================================================== overlay visibility
    def _show_controls(self) -> None:
        self.bar_revealer.set_reveal_child(True)
        self.top.set_reveal_child(True)
        self.set_cursor(None)
        if self._hide_id:
            GLib.source_remove(self._hide_id)
        if not os.environ.get("ROSS_CAMERA_KEEP_CONTROLS"):    # the variable is for screenshots/tests
            self._hide_id = GLib.timeout_add(HIDE_AFTER_MS, self._hide_controls)

    def _hide_controls(self) -> bool:
        self._hide_id = 0
        self.bar_revealer.set_reveal_child(False)
        self.top.set_reveal_child(False)
        return False

    def notify_text(self, text: str, timeout: int = 2) -> None:
        self.toast_label.set_label(text)
        self.toast_rev.set_reveal_child(True)
        if self._toast_id:
            GLib.source_remove(self._toast_id)
        self._toast_id = GLib.timeout_add_seconds(max(1, timeout), self._hide_toast)

    def _hide_toast(self) -> bool:
        self._toast_id = 0
        self.toast_rev.set_reveal_child(False)
        return False

    def _on_close(self, *_) -> bool:
        self._cancel_countdown()
        self.cfg.save()
        if self.camera.recording:
            # An MP4 is only valid once the muxer has written its index (needs an EOS).
            # So we finish the recording first and close the window right after.
            self.notify_text("Terminando la grabación…")
            self.camera.connect("recorded", lambda *_: self.close())
            self.camera.stop_recording()
            return True
        self.camera.stop()
        return False
