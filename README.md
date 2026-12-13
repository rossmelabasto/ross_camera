# ross_camera

Cámara propia para rOS. Se abre rápido, se ve como un espejo y no estorba.

- Modo ventana (solo la imagen) y modo completo (con barra lateral); `Tab` cambia entre ellos.
  Abre en el último modo usado, o en el que fijes en ajustes.
- Espejo en la vista previa (`M`), voltear (`V`), girar (`R`). Lo guardado sale sin espejo por defecto.
- Foto con temporizador (`T`), video con micrófono, resolución completa del sensor, ajustes en vivo.
- Cámara virtual para Meet, Zoom y OBS.

Diseño y decisiones: [docs/DISENO.md](docs/DISENO.md).

## Instalar (desarrollo)

```bash
sudo pacman -S python-gobject gtk4 libadwaita gst-plugins-good gst-plugins-bad \
               gst-plugin-gtk4 gst-plugin-pipewire v4l-utils ffmpeg
ln -s "$PWD/bin/ross-camera" ~/.local/bin/ross-camera
ross-camera
```

## Cámara virtual (una vez)

```bash
echo v4l2loopback | sudo tee /etc/modules-load.d/v4l2loopback.conf
echo 'options v4l2loopback devices=1 video_nr=10 card_label=ross_camera exclusive_caps=1' \
  | sudo tee /etc/modprobe.d/v4l2loopback.conf
sudo modprobe v4l2loopback devices=1 video_nr=10 card_label=ross_camera exclusive_caps=1
```

## Línea de comandos

```
ross-camera                 abre (o trae al frente la ventana abierta)
ross-camera foto            toma una foto (--timer 3|5|10, --cerrar)
ross-camera video           empieza o para la grabación
ross-camera espejo          activa o desactiva el espejo
```

Licencia MIT.
