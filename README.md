# ross_camera

**ES** · [EN](#english)

Cámara propia para rOS (y cualquier Linux con GTK4). Se abre rápido, se ve como un espejo y no estorba.

![Modo ventana](docs/ventana.png)

- **Modo ventana** (solo la imagen, flotante) y **modo completo** (con barra lateral); `Tab` cambia entre ellos.
  Abre en el último modo usado, o en el que fijes en ajustes.
- **Espejo** en la vista previa (`M`) y **giro** de 90° (`R`; con él también quedas cabeza abajo).
  Lo guardado sale sin espejo por defecto: así te ven los demás.
- **Foto con temporizador** (`T`), **video con micrófono** (`A`), resolución completa del sensor.
- **Ajustes en vivo** (brillo, contraste, saturación, exposición…): mueve el slider o escribe el valor;
  cada campo respeta el rango que reporta la cámara.
- **Cámara virtual** para Meet, Zoom y OBS (v4l2loopback).
- Galería solo con lo que capturó la app. Colores de la marca rOS.

![Modo completo](docs/completo.png)

## Instalar

En rOS / Arch con el repo `[ross]`:

```bash
sudo pacman -S ros-camera
```

A mano (desarrollo):

```bash
sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad \
               gst-plugin-gtk4 gst-plugin-pipewire v4l-utils
git clone https://github.com/rossmelabasto/ross_camera && cd ross_camera
ln -s "$PWD/bin/ross-camera" ~/.local/bin/ross-camera
ross-camera
```

### Cámara virtual (una vez)

```bash
sudo pacman -S v4l2loopback-dkms
sudo cp data/v4l2loopback.conf /etc/modprobe.d/ross-camera.conf   # el paquete ros-camera ya lo instala
echo v4l2loopback | sudo tee /etc/modules-load.d/v4l2loopback.conf
sudo modprobe v4l2loopback devices=1 video_nr=10 card_label=ross_camera exclusive_caps=1
```

## Línea de comandos

Una sola instancia: los comandos se reenvían a la ventana abierta.

```
ross-camera                 abre (o trae al frente la ventana abierta)
ross-camera foto            toma una foto (--timer 3|5|10, --cerrar)
ross-camera video           empieza o para la grabación
ross-camera espejo          activa o desactiva el espejo
```

Diseño y decisiones: [docs/DISENO.md](docs/DISENO.md). Licencia MIT.

Las capturas usan una foto de dominio público (CC0), "Mountain lake", de Wikimedia Commons, alimentada como cámara de prueba con `ROSS_CAMERA_DEVICE`.

---

## English

A minimal camera app for Linux (GTK4 + libadwaita + GStreamer), built for rOS.

- Two modes: a floating, image-only **window mode** and a **full mode** with a sidebar (`Tab` toggles; it remembers the last one).
- **Mirror** in the preview (`M`) and 90° **rotation** (`R`); saved files are *not* mirrored by default, so they match what others see.
- **Photo with timer**, **video with microphone** (H.264 + AAC in MP4), full sensor resolution.
- **Live image controls**: drag the slider or type a value; each field is clamped to the range the camera reports.
- **Virtual camera** (v4l2loopback) for Meet, Zoom and OBS.
- Gallery shows only what the app captured. rOS brand colors.

Install: `sudo pacman -S ros-camera` from the `[ross]` repo, or run from a clone (see the Spanish section for dependencies). MIT licensed.
