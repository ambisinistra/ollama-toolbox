# Ollama Toolbox

*[Read in English](README.en.md)*

Icono de bandeja del sistema para encender y apagar modelos de [Ollama](https://ollama.com)
con un clic — igual que el botón de wifi o el de silenciar el audio. Incluye un panel tipo
"toolbox" para cambiar de modelo, descargar nuevos y borrar los que ya no usás, sin tocar
una terminal.

[![tests](https://github.com/tamecsoftware/ollama-toolbox/actions/workflows/tests.yml/badge.svg)](https://github.com/tamecsoftware/ollama-toolbox/actions/workflows/tests.yml)
![estado](https://img.shields.io/badge/estado-funcional-brightgreen)
![licencia](https://img.shields.io/badge/licencia-MIT-blue)

## ¿Por qué?

Correr un modelo grande de lenguaje localmente es cómodo, pero mantenerlo cargado en
memoria/VRAM todo el tiempo desperdicia recursos, y encenderlo o cambiarlo a mano requiere
abrir una terminal cada vez. Ollama Toolbox pone esos controles donde ya buscás los controles
rápidos del sistema: en la bandeja, al lado del reloj.

- **Clic izquierdo** en el icono: abre el panel de control.
- **Doble clic**: enciende/apaga el modelo activo al instante, sin abrir el panel.
- **Clic derecho**: menú con estado detallado, control del servidor de Ollama y
  acceso a un chat en terminal.
- El icono cambia de color según el estado: gris (apagado), azul (servidor activo,
  modelo descargado), ámbar (cargando/descargando) y verde (modelo listo en memoria).

## El panel

Al hacer clic izquierdo se abre un panel flotante, siempre al frente, con:

- **Estado y botón de encendido** — texto descriptivo ("Encendiendo: cargando en
  memoria...", "Encendido: listo en memoria", etc.) y un botón grande para alternar.
- **Modelos instalados** — lista con tamaño en disco, un punto de color que indica si
  ese modelo puntual está cargado en memoria (verde = GPU, ámbar = CPU), botón **Usar**
  para elegir cuál controla el icono, **Detener** para descargarlo de memoria sin
  tocar los demás, y **Eliminar** para borrarlo del disco. Arriba de la lista se ve
  cuánta memoria ocupan **todos** los modelos cargados juntos, y cuánto de eso está
  en GPU.
- **Descargar modelo** — catálogo curado de modelos populares (para evitar errores de
  tipeo en el nombre), cada uno con su botón **Descargar** y una barra de progreso real
  mientras baja, con botón **Cancelar** para cortarla a mitad de camino. Cuando la
  descarga termina te avisa por notificación del sistema, aunque hayas cerrado el panel.
- **⚙ (arriba a la derecha)** — configuración: host de la API, cómo se gestiona el
  servicio, comando de terminal, intervalo de refresco.

## Capturas de estado del icono

| Apagado | Servidor activo | Cargando | Listo |
|---|---|---|---|
| ![off](ollama_toolbox/icons/ollama-toolbox-off.svg) | ![idle](ollama_toolbox/icons/ollama-toolbox-idle.svg) | ![loading](ollama_toolbox/icons/ollama-toolbox-loading.svg) | ![on](ollama_toolbox/icons/ollama-toolbox-on.svg) |

## Requisitos

- Linux con un entorno de escritorio que soporte `StatusNotifierItem` (KDE Plasma,
  GNOME con la extensión AppIndicator, XFCE, Cinnamon, etc.)
- [Ollama](https://ollama.com/download) instalado y accesible en el `PATH`.
- Python 3.9+ y PyQt6 (`python3-pyqt6` vía el gestor de paquetes de tu distro, o `pip install PyQt6`).

## Instalación

```bash
git clone https://github.com/tamecsoftware/ollama-toolbox.git
cd ollama-toolbox
./install.sh
```

El instalador:

1. Verifica/instala PyQt6.
2. Crea un lanzador en `~/.local/bin/ollama-toolbox` (corre el paquete directamente
   desde esta carpeta — no hace falta `pip install`, así que actualizar con
   `git pull` alcanza para tener la última versión).
3. Registra una entrada de aplicación (`~/.local/share/applications`) y,
   si lo confirmás, autoarranque en el login.

Para probarlo sin instalar nada:

```bash
PYTHONPATH=. python3 -m ollama_toolbox
```

## Configuración

Se guarda en `~/.config/ollama-toolbox/config.json` (se crea automáticamente con
valores por defecto la primera vez que corrés la app; también se edita desde el
botón ⚙ del panel, o eligiendo "Usar" en un modelo de la lista):

```json
{
  "model": "qwen2.5-coder:7b",
  "host": "http://127.0.0.1:11434",
  "service_scope": "user",
  "service_name": "ollama.service",
  "poll_interval_seconds": 4,
  "terminal_command": "konsole -e",
  "keep_alive_seconds": -1
}
```

- `service_scope`: cómo se gestiona el proceso `ollama serve`.
  - `"user"` — `systemctl --user start/stop <service_name>` (el instalador oficial
    de Ollama en Linux crea un servicio de **sistema**, no de usuario; si configuraste
    el tuyo como servicio de usuario con `systemctl --user`, dejá este valor).
  - `"system"` — usa `pkexec systemctl start/stop <service_name>` (pide contraseña
    gráfica) para un servicio de sistema.
  - `"none"` — la app no toca el servidor, solo carga/descarga el modelo por la API
    (útil si ya lo tenés corriendo de otra forma, p. ej. `ollama serve` a mano).
- `terminal_command`: emulador de terminal para "Abrir chat en terminal". Cambialo
  a `"gnome-terminal --"`, `"xterm -e"`, etc. según tu entorno.
- `keep_alive_seconds`: cuánto mantiene Ollama el modelo en memoria después de
  encenderlo. `-1` (por defecto) lo deja cargado hasta que lo apagues a mano; un
  valor positivo lo descarga solo tras esos segundos sin uso, útil para modelos que
  usás poco y no querés que ocupen VRAM indefinidamente.

## Cómo funciona

- **Encender**: si hace falta, arranca el servicio de Ollama y hace una llamada a
  `POST /api/generate` con un prompt vacío y el `keep_alive` que tengas configurado,
  para precargar el modelo en memoria sin generar texto real.
- **Apagar**: corre `ollama stop <modelo>` para descargarlo de memoria/VRAM sin
  matar el servidor (así el próximo encendido es instantáneo si el servidor
  sigue vivo).
- **Descargar**: `POST /api/pull` en streaming, parseando cada evento NDJSON para
  actualizar la barra de progreso en tiempo real. Cancelar corta la lectura del
  stream entre eventos, así que responde apenas llega el siguiente (Ollama emite
  varios por segundo mientras baja).
- **Eliminar**: `DELETE /api/delete`.
- El estado se refresca cada `poll_interval_seconds` segundos consultando
  `GET /api/ps` y `GET /api/tags`.

Toda la lógica de red vive en [`ollama_toolbox/ollama_api.py`](ollama_toolbox/ollama_api.py)
y no tiene dependencias fuera de la librería estándar — solo la interfaz usa PyQt6.

## Estructura del proyecto

```
ollama_toolbox/
├── app.py              # icono de bandeja, menú, estado, polling
├── panel.py            # panel de control (clic izquierdo)
├── ollama_api.py       # cliente HTTP de la API de Ollama + control de systemd
├── settings_dialog.py  # diálogo de configuración (⚙)
├── catalog.py          # lista curada de modelos para descarga rápida
├── config.py           # carga/guarda ~/.config/ollama-toolbox/config.json
├── util.py             # helpers (formato de tamaños, resumen de memoria)
└── icons/              # SVG de los 4 estados del icono
```

## Tests

```bash
python3 -m pytest
```

La suite cubre el cliente HTTP, la configuración y los helpers, con el HTTP
mockeado: no necesita PyQt6 ni un servidor de Ollama corriendo. El CI la corre en
Python 3.9 a 3.13 y **sin** PyQt6 instalado a propósito, para verificar que
`ollama_api.py` sigue sin depender de la interfaz.

La UI no está cubierta: no hay forma razonable de testear un icono de bandeja en
CI. Ahí dependemos de que reportes lo que ves en tu escritorio.

## Desinstalar

```bash
./uninstall.sh
```

## Próximos pasos

Ideas para quien quiera contribuir:

- [ ] **Buscar en la librería completa de Ollama**, no solo el catálogo curado de
  8 modelos en [`catalog.py`](ollama_toolbox/catalog.py) (requeriría scrapear o cachear
  `ollama.com/library`, ya que no hay una API pública de búsqueda).
- [ ] **Recordar el "modelo activo" por proyecto/directorio**, para poder tener
  distintos modelos por defecto según en qué estés trabajando.
- [ ] **`keep_alive` por modelo.** Hoy el valor es global (ver `keep_alive_seconds`);
  falta poder darle un tiempo distinto a cada modelo desde el panel.
- [ ] **Paquetes distribuibles**: `.deb`, AppImage, Flatpak. Hoy solo se instala
  por `git clone` + `install.sh`.
- [ ] **Probar y documentar en GNOME/XFCE/Cinnamon.** Se desarrolló y probó en KDE
  Plasma (Wayland); el protocolo `StatusNotifierItem` es estándar pero cada entorno
  tiene matices (por ejemplo, GNOME necesita la extensión AppIndicator). Podés
  reportarlo con la plantilla de issue de compatibilidad, aunque todo te funcione.
- [ ] **Traducción de la interfaz al inglés** (y sistema de i18n en general — hoy
  todos los textos de la app están hardcodeados en español).

¿Le sumaste algo de esta lista? Un PR con una sola casilla tachada ya es bienvenido —
no hace falta resolver todo de una vez.

## Contribuir

Pull requests bienvenidos, tanto para la lista de arriba como para cualquier otra
mejora. El proyecto es intencionalmente pequeño y sin dependencias pesadas —
mantengámoslo así. Los detalles están en [CONTRIBUTING.md](CONTRIBUTING.md).

## Licencia

MIT — ver [LICENSE](LICENSE).
