# ross_camera: diseño (borrador 2026-12-13)

Cámara propia para rOS. Se abre rápido, se ve como un espejo y no estorba.
Estado: solo diseño, sin código. Pendiente de que Rossmel lo confirme.

## Qué es
- Una app de cámara con dos modos que se cambian al vuelo:
  - Modo ventana: solo la imagen y un overlay mínimo que aparece al mover el mouse.
  - Modo completo: la misma imagen más una barra lateral con modos, ajustes y galería.
- Arranque: abre en modo ventana la primera vez. Después recuerda el último modo usado.
  También se puede fijar un modo por defecto en ajustes, que gana sobre "el último usado".
- Un CLI para atajos y scripts: `ross-camera` (abre), `ross-camera foto`, `ross-camera video`.

## Imagen (lo que más echaba de menos)
- Espejo activado por defecto en la vista previa. Tecla `M` lo cambia.
- Voltear vertical `V`, girar 90° `R`. Todo se recuerda entre sesiones.
- Lo que se guarda: opción "guardar como lo veo" o "guardar real" (sin espejo). Por defecto, real,
  porque así lo ve la gente en una foto o en una llamada.
- Ajustes en vivo con deslizadores (brillo, contraste, saturación, nitidez, balance de blancos,
  enfoque, zoom). Salen de los controles v4l2 de la cámara; solo se muestran los que ella soporta.

## Funciones de la primera versión
1. Foto, con temporizador de 3, 5 o 10 segundos y cuenta atrás grande.
2. Video con audio del micrófono (PipeWire), con tiempo en pantalla y pausa.
3. Resolución y FPS a elegir hasta el máximo del sensor (2592x1944), MJPEG o raw.
4. Cámara virtual por v4l2loopback, con espejo y ajustes ya aplicados, para Meet, Zoom y OBS.

Queda fuera de la v1: filtros y efectos, ráfaga, edición, detección de caras, subida a la nube.

## Estética: "casi invisible"
- La imagen ocupa todo. No hay barras fijas en modo ventana.
- Overlay translúcido (negro al 55 %, desenfoque suave) que aparece al mover el mouse y
  se esconde a los 2 s. Vive abajo, centrado, con esquinas `lg` (24 px).
- Colores de ross_brand (tema oscuro, no inventar otros): fondo `#0a0a0a`, paneles `bg-2 #171717`,
  línea `#2e2e2e`, texto `#ebebeb`, texto apagado `#929292`, acento lima `#afff00`.
  Grabando: rojo `danger #ff3658`. Hay que leerlos de `~/.local/share/ross/brand/dist/marca.json`.
- Tipografía: Chakra Petch para números grandes (cuenta atrás, tiempo), Inter para la interfaz.
- Iconos de trazo fino, sin texto salvo la cuenta atrás y el tiempo.
- Barra lateral (modo completo): 280 px, fondo `bg-2`, con las secciones Modo, Imagen, Calidad, Galería.
- Animaciones cortas (120 ms). El obturador hace un destello blanco breve en la imagen.

## Atajos
| Tecla | Acción |
|---|---|
| Espacio | Foto, o iniciar/parar video según el modo |
| M | Espejo |
| V | Voltear vertical |
| R | Girar 90° |
| T | Temporizador (off, 3, 5, 10) |
| Tab | Cambiar entre modo ventana y completo |
| F | Pantalla completa |
| Esc | Cerrar el overlay o la ventana |

## Tecnología propuesta
- Python con GTK4 y libadwaita (ya instalados), PyGObject.
- GStreamer: `pipewiresrc` o `v4l2src` → `videoflip` → `gtk4paintablesink`; para guardar,
  `jpegenc` y `x264enc`/`vp9enc` con `pipewiresrc` para el audio.
- Cámara virtual: segunda rama del pipeline hacia `v4l2sink` en un dispositivo v4l2loopback.
- Ajustes en `~/.config/ross-camera/config.toml`; capturas en `~/Pictures/Camera` y `~/Videos/Camera`.
- Paquete aparte para Arch (`PKGBUILD`), como las otras `ross_*`. Repo `ross_camera`, privado al principio.
- Alternativa descartada: PySide6/QtQuick. Se ve más libre, pero GTK4 integra mejor con tu escritorio
  y evita arrastrar otro toolkit.

## Dudas para cerrar antes de programar
1. Nombre del comando y de la app: `ross-camera` (propuesto) o algo más corto, como `cam`.
2. La cámara virtual: ¿que cargue v4l2loopback solo (necesita sudo una vez) o queda como paso manual?
3. Si la galería (modo completo) solo lista lo capturado por la app o toda la carpeta de fotos.
4. Si en el modo ventana el overlay muestra el botón de disparo o solo se dispara con teclado y clic.
