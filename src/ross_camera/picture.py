"""A picture widget that mirrors / flips / rotates on the GPU.

Why not do it in the GStreamer pipeline (``videoflip``)? Changing ``video-direction`` while
the video is running makes the element renegotiate its format with the elements after it,
and the preview shows a glitch for a few frames. Here the same frames are simply *drawn*
differently: the transformation is applied by GTK's renderer when it paints the paintable,
so toggling mirror/flip/rotate is instant and never touches the video stream.

The pipeline still applies the orientation to what is SAVED (photo, video, virtual camera),
because those need real pixels, not a drawing trick.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GObject, Graphene, Gtk  # noqa: E402

from .pipeline import Transform


class MirrorPicture(Gtk.Widget):
    __gtype_name__ = "RossMirrorPicture"

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True)
        self._paintable: Gdk.Paintable | None = None
        self._ids: list[int] = []
        self._t = Transform()

    # --- public API -------------------------------------------------------------------
    def set_paintable(self, paintable: Gdk.Paintable | None) -> None:
        if self._paintable is not None:
            for i in self._ids:
                GObject.signal_handler_disconnect(self._paintable, i)
        self._paintable, self._ids = paintable, []
        if paintable is not None:
            self._ids = [
                paintable.connect("invalidate-contents", lambda *_: self.queue_draw()),
                paintable.connect("invalidate-size", lambda *_: self.queue_draw()),
            ]
        self.queue_draw()

    def set_transform(self, t: Transform) -> None:
        self._t = t
        self.queue_draw()

    # --- Gtk.Widget vtable ------------------------------------------------------------
    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1       # may shrink to nothing; the window decides the size

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        p = self._paintable
        if p is None:
            return
        iw, ih = p.get_intrinsic_width(), p.get_intrinsic_height()
        if iw <= 0 or ih <= 0:
            return
        W, H = self.get_width(), self.get_height()
        quarter = self._t.rotation % 180 == 90         # 90° and 270° swap width and height
        bw, bh = (ih, iw) if quarter else (iw, ih)      # bounding box after rotating
        s = min(W / bw, H / bh)                         # "contain": fit without cropping
        dw, dh = iw * s, ih * s                         # size the picture is drawn at

        # Transformations apply to the content in REVERSE order of these calls: the last one
        # called is the first to hit the picture. We want: rotate, then vertical flip, then
        # mirror, which is the same order the pipeline uses for the saved files.
        snapshot.translate(Graphene.Point().init(W / 2, H / 2))
        if self._t.mirror:
            snapshot.scale(-1.0, 1.0)
        if self._t.vflip:
            snapshot.scale(1.0, -1.0)
        if self._t.rotation:
            snapshot.rotate(float(self._t.rotation))     # GTK rotates clockwise, in degrees
        snapshot.translate(Graphene.Point().init(-dw / 2, -dh / 2))
        p.snapshot(snapshot, dw, dh)
