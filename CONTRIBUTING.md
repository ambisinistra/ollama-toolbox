# Contribuir a Ollama Toolbox

Gracias por el interés. Este proyecto es intencionalmente pequeño: una app de
bandeja del sistema, sin dependencias fuera de PyQt6 y la librería estándar.
La mejor contribución es la que mantiene esa propiedad.

Se aceptan issues y PRs en español o en inglés.

## Antes de escribir código

- Para un **bug**, abrí un issue con la plantilla correspondiente. Incluí tu
  entorno de escritorio (KDE, GNOME, XFCE...), servidor gráfico (Wayland/X11)
  y versión de Ollama — la mayoría de los problemas de este proyecto son
  específicos del escritorio.
- Para una **feature nueva**, abrí un issue primero y charlémoslo. Evita que
  escribas algo que después no encaje.
- Para algo de la lista de [Próximos pasos](README.md#próximos-pasos-pendientes-de-implementar),
  comentá en un issue que lo estás tomando así no duplicamos esfuerzo.

Un PR con una sola casilla tachada de esa lista ya es bienvenido. No hace falta
resolver todo de una vez.

## Entorno de desarrollo

No hace falta `pip install` ni venv: el paquete corre directamente desde el repo.

```bash
git clone https://github.com/tamecsoftware/ollama-toolbox.git
cd ollama-toolbox
PYTHONPATH=. python3 -m ollama_toolbox
```

Necesitás PyQt6 disponible en el sistema (`python3-pyqt6` en Debian/Ubuntu, o
`pip install PyQt6`) y [Ollama](https://ollama.com/download) en el `PATH`.

Para correr los tests:

```bash
python3 -m pytest
```

Los tests no requieren PyQt6 ni un servidor de Ollama corriendo: cubren la capa
de red y los helpers, con el HTTP mockeado.

## Estilo

- Python 3.9+ — no uses sintaxis que rompa en 3.9 (nada de `match`, ni `X | Y`
  en anotaciones en runtime).
- Seguí el estilo del código que ya está: comentarios y textos de UI en español,
  nombres de identificadores en inglés, líneas de ~100 caracteres.
- Sin dependencias nuevas en tiempo de ejecución. Si creés que una hace falta de
  verdad, justificala en el issue antes del PR.
- La lógica de red vive en `ollama_api.py` y **no importa PyQt6**. Mantené esa
  separación: hace que la parte testeable siga siendo testeable.

## Estructura

```
ollama_toolbox/
├── app.py              # icono de bandeja, menú, estado, polling
├── panel.py            # panel de control (clic izquierdo)
├── ollama_api.py       # cliente HTTP de la API de Ollama + control de systemd
├── settings_dialog.py  # diálogo de configuración (⚙)
├── catalog.py          # lista curada de modelos para descarga rápida
├── config.py           # carga/guarda ~/.config/ollama-toolbox/config.json
├── util.py             # helpers (formato de tamaños)
└── icons/              # SVG de los 4 estados del icono
```

## Pull requests

1. Hacé branch desde `main`.
2. Un PR por tema. Es más fácil revisar tres PRs chicos que uno grande.
3. Si tocás comportamiento de la UI, contá en qué escritorio lo probaste — no
   hay CI que pueda verificar eso por nosotros.
4. Si tocás `ollama_api.py` o `util.py`, sumá o actualizá un test.
5. Que `python3 -m pytest` pase antes de abrir el PR.

## Probar en otros escritorios

Esto es especialmente valioso y no requiere escribir código. El proyecto se
desarrolló en KDE Plasma (Wayland). Si lo corrés en GNOME, XFCE, Cinnamon o
cualquier otro, abrí un issue contando si el icono aparece, si el panel se
posiciona bien y si las notificaciones funcionan — aunque todo ande perfecto.

## Licencia

Al contribuir aceptás que tu aporte se publique bajo la [licencia MIT](LICENSE)
del proyecto.
