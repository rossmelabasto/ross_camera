"""GStreamer pipeline: one camera, several consumers.

                         ┌─ queue ─ gtk4paintablesink   (what you see; mirrored by GTK, see picture.py)
  v4l2src ─ decode ─ tee ┼─ queue ─ videoflip(save) ─ appsink                (photo: last frame)
                         ├─ queue ─ videoflip(save) ─ v4l2sink               (virtual camera, optional)
                         └─ queue ─ videoflip(save) ─ x264 ─ mp4mux ─ file   (recording, optional)

The camera can only be opened once, so everything hangs off a ``tee``. The last two
branches are *dynamic*: they are added to / removed from the running pipeline when you
press record or switch the virtual camera on, without interrupting the preview.

The preview is NOT flipped here: picture.py mirrors it on the GPU, because changing videoflip
while playing makes the preview glitch. Only the "save" orientation (by default NOT mirrored,
which is how other people see you in a photo or a video call) lives in the pipeline.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GLib, GObject, Gst, GdkPixbuf  # noqa: E402

Gst.init(None)

# --- orientation maths ----------------------------------------------------------------
# The 8 possible orientations of an image form the "dihedral group" D4. Each one is a 2x2
# integer matrix (image coordinates, y pointing down). GStreamer's videoflip names them with
# the nicks below. Composing "rotate, then vertical flip, then mirror" is a matrix product,
# and the result is looked up in this table. That avoids a pile of special cases.
_METHODS = {
    ((1, 0), (0, 1)): "identity",
    ((0, -1), (1, 0)): "90r",      # rotate 90° clockwise
    ((-1, 0), (0, -1)): "180",
    ((0, 1), (-1, 0)): "90l",      # rotate 90° counter-clockwise
    ((-1, 0), (0, 1)): "horiz",    # horizontal flip = mirror
    ((1, 0), (0, -1)): "vert",     # vertical flip
    ((0, 1), (1, 0)): "ul-lr",     # transpose
    ((0, -1), (-1, 0)): "ur-ll",   # anti-transpose
}
_ROT = {0: ((1, 0), (0, 1)), 90: ((0, -1), (1, 0)), 180: ((-1, 0), (0, -1)), 270: ((0, 1), (-1, 0))}
_H = ((-1, 0), (0, 1))
_V = ((1, 0), (0, -1))


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(2)) for j in range(2)) for i in range(2))


@dataclass(frozen=True)
class Transform:
    mirror: bool = False
    vflip: bool = False
    rotation: int = 0

    @property
    def method(self) -> str:
        m = _ROT[self.rotation % 360]
        if self.vflip:
            m = _mul(_V, m)
        if self.mirror:
            m = _mul(_H, m)
        return _METHODS[m]


def _set_direction(element: Gst.Element | None, transform: Transform) -> None:
    if element is not None:
        # util_set_object_arg accepts the enum "nick" string; plain set_property would
        # need the exact Python enum class.
        Gst.util_set_object_arg(element, "video-direction", transform.method)


class Camera(GObject.Object):
    __gsignals__ = {
        "paintable": (GObject.SignalFlags.RUN_FIRST, None, (object,)),   # new video paintable
        "error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "recorded": (GObject.SignalFlags.RUN_FIRST, None, (str,)),       # file finished
        "recording-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    def __init__(self):
        super().__init__()
        self.pipeline: Gst.Pipeline | None = None
        self.tee: Gst.Element | None = None
        self.preview_t = Transform()
        self.save_t = Transform()
        self._rec = None          # (bin, tee_pad, path)
        self._virt = None         # (bin, tee_pad)
        self.recording = False
        self._fake = bool(os.environ.get("ROSS_CAMERA_FAKESINK"))   # for tests without a window

    # ---- life cycle ---------------------------------------------------------------
    def start(self, device: str, width: int, height: int, fps: int, fmt: str) -> None:
        self.stop()
        if fmt == "MJPG":
            caps = f"image/jpeg,width={width},height={height},framerate={fps}/1 ! jpegdec"
        else:
            caps = f"video/x-raw,width={width},height={height},framerate={fps}/1"
        sink = ("fakesink name=psink sync=false" if self._fake
                else "gtk4paintablesink name=psink")
        desc = (
            f"v4l2src device={device} ! {caps} ! videoconvert ! tee name=t "
            f"t. ! queue max-size-buffers=3 leaky=downstream ! videoconvert ! {sink} "
            "t. ! queue max-size-buffers=1 leaky=downstream ! videoflip name=sflip ! videoconvert ! "
            "video/x-raw,format=RGB ! appsink name=photo max-buffers=1 drop=true sync=false"
        )
        try:
            self.pipeline = Gst.parse_launch(desc)
        except GLib.Error as e:
            self.pipeline = None
            self.emit("error", f"No se pudo crear el pipeline: {e.message}")
            return
        self.tee = self.pipeline.get_by_name("t")
        _set_direction(self.pipeline.get_by_name("sflip"), self.save_t)
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._on_message)
        if not self._fake:
            self.emit("paintable", self.pipeline.get_by_name("psink").get_property("paintable"))
        self.pipeline.set_state(Gst.State.PLAYING)

    def stop(self) -> None:
        if self._rec:
            self.stop_recording()
        if self.pipeline is not None:
            bus = self.pipeline.get_bus()
            bus.remove_signal_watch()
            self.pipeline.set_state(Gst.State.NULL)
        self.pipeline = self.tee = None
        self._rec = self._virt = None
        self.recording = False

    @property
    def running(self) -> bool:
        return self.pipeline is not None

    def _on_message(self, _bus, msg: Gst.Message) -> None:
        if msg.type == Gst.MessageType.ERROR:
            err, dbg = msg.parse_error()
            src = msg.src.get_name() if msg.src else "?"
            self.emit("error", f"{err.message} ({src})")
            if self._rec:
                self.stop_recording()

    # ---- orientation ----------------------------------------------------------------
    def set_transforms(self, preview: Transform, save: Transform) -> None:
        changed = save != self.save_t
        self.preview_t, self.save_t = preview, save
        if self.pipeline is None or not changed:
            return      # the preview is drawn by picture.py; nothing to do in the pipeline
        _set_direction(self.pipeline.get_by_name("sflip"), save)
        if self._virt:
            _set_direction(self._virt[0].get_by_name("vflip"), save)
        if self._rec:
            _set_direction(self._rec[0].get_by_name("rflip"), save)

    # ---- photo ----------------------------------------------------------------------
    def take_photo(self, path: Path) -> bool:
        """Save the most recent frame as JPEG. Returns True on success."""
        if self.pipeline is None:
            return False
        sink = self.pipeline.get_by_name("photo")
        sample = sink.emit("try-pull-sample", Gst.SECOND)
        if sample is None:
            return False
        # Width and height come from the caps. (GstVideo.VideoInfo from PyGObject corrupts
        # memory when built empty, so we avoid it and derive the row stride from the size.)
        st = sample.get_caps().get_structure(0)
        width, height = st.get_value("width"), st.get_value("height")
        buf = sample.get_buffer()
        ok, mapinfo = buf.map(Gst.MapFlags.READ)
        if not ok:
            return False
        try:
            data = GLib.Bytes.new(bytes(mapinfo.data))
        finally:
            buf.unmap(mapinfo)
        stride = data.get_size() // height      # RGB rows are padded to a multiple of 4 bytes
        pix = GdkPixbuf.Pixbuf.new_from_bytes(
            data, GdkPixbuf.Colorspace.RGB, False, 8, width, height, stride
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        pix.savev(str(path), "jpeg", ["quality"], ["95"])
        return True

    # ---- dynamic branches -----------------------------------------------------------
    def _attach(self, branch: Gst.Bin) -> Gst.Pad:
        self.pipeline.add(branch)
        pad = self.tee.request_pad_simple("src_%u")
        branch.sync_state_with_parent()
        pad.link(branch.get_static_pad("sink"))
        return pad

    def _detach(self, branch: Gst.Bin, pad: Gst.Pad, finish_with_eos: bool, done=None) -> None:
        """Remove a branch without stopping the rest.

        We first *block* the tee pad (so no buffer is half way through), unlink it, and then
        either throw the branch away or, for files, push an EOS through it so the muxer can
        write the final index (the "moov" atom of an MP4). Without EOS the file is unreadable.
        """
        def dispose():
            branch.set_state(Gst.State.NULL)
            if self.pipeline is not None:
                self.pipeline.remove(branch)
            if done:
                done()
            return False

        def on_blocked(blocked_pad, _info):
            blocked_pad.unlink(branch.get_static_pad("sink"))
            self.tee.release_request_pad(blocked_pad)
            if finish_with_eos:
                def on_eos(_p, info):
                    ev = info.get_event()
                    if ev is not None and ev.type == Gst.EventType.EOS:
                        GLib.idle_add(dispose)
                    return Gst.PadProbeReturn.OK
                branch.get_by_name("fsink").get_static_pad("sink").add_probe(
                    Gst.PadProbeType.EVENT_DOWNSTREAM, on_eos)
                branch.get_static_pad("sink").send_event(Gst.Event.new_eos())
                asrc = branch.get_by_name("asrc")
                if asrc is not None:
                    asrc.send_event(Gst.Event.new_eos())
            else:
                GLib.idle_add(dispose)
            return Gst.PadProbeReturn.REMOVE

        pad.add_probe(Gst.PadProbeType.BLOCK_DOWNSTREAM, on_blocked)

    # ---- virtual camera -------------------------------------------------------------
    def set_virtual(self, enabled: bool, device: str) -> bool:
        if self.pipeline is None:
            return False
        if enabled and self._virt is None:
            if not Path(device).exists():
                return False
            b = Gst.parse_bin_from_description(
                "queue max-size-buffers=3 leaky=downstream ! videoflip name=vflip ! videoconvert ! "
                f"video/x-raw,format=YUY2 ! v4l2sink device={device} sync=false", True)
            _set_direction(b.get_by_name("vflip"), self.save_t)
            self._virt = (b, self._attach(b))
        elif not enabled and self._virt is not None:
            b, pad = self._virt
            self._virt = None
            self._detach(b, pad, finish_with_eos=False)
        return True

    # ---- recording ------------------------------------------------------------------
    def start_recording(self, path: Path, audio: bool) -> bool:
        if self.pipeline is None or self._rec:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        video = ("queue max-size-buffers=0 max-size-time=0 name=vin ! videoflip name=rflip ! "
                 "videoconvert ! x264enc tune=zerolatency speed-preset=veryfast bitrate=6000 "
                 "key-int-max=60 ! h264parse ! mux. ")
        sound = ("pipewiresrc name=asrc ! audioconvert ! audioresample ! queue ! "
                 "avenc_aac bitrate=160000 ! aacparse ! mux. ") if audio else ""
        desc = f"{video}{sound}mp4mux name=mux ! filesink name=fsink location={_quote(path)}"
        try:
            b = Gst.parse_bin_from_description(desc, True)
        except GLib.Error as e:
            self.emit("error", f"No se pudo preparar la grabación: {e.message}")
            return False
        _set_direction(b.get_by_name("rflip"), self.save_t)
        self._rec = (b, self._attach(b), path)
        self.recording = True
        self.emit("recording-changed", True)
        return True

    def stop_recording(self) -> None:
        if not self._rec:
            return
        b, pad, path = self._rec
        self._rec = None

        def finished():
            self.recording = False
            self.emit("recording-changed", False)
            self.emit("recorded", str(path))

        self._detach(b, pad, finish_with_eos=True, done=finished)


def _quote(path: Path) -> str:
    """Quote a path for a gst-launch style description."""
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'
