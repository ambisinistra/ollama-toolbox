import json
import os
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ollama-toolbox"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULTS = {
    # Modelo que este icono enciende/apaga. Cámbialo desde el menú "Cambiar modelo...".
    "model": "qwen2.5-coder:7b",
    "host": "http://127.0.0.1:11434",
    # "user"   -> systemctl --user start/stop <service_name>
    # "system" -> pkexec systemctl start/stop <service_name> (pide contraseña gráfica)
    # "none"   -> no gestionar el servidor, solo cargar/descargar el modelo vía la API
    "service_scope": "user",
    "service_name": "ollama.service",
    "poll_interval_seconds": 4,
    "terminal_command": "konsole -e",
    # Cuánto tiempo (en segundos) Ollama mantiene el modelo en memoria después de
    # cargarlo. -1 = para siempre, hasta que lo apagues a mano (el comportamiento
    # histórico). Un valor positivo lo descarga solo tras ese tiempo de inactividad,
    # útil para modelos que usás poco y no querés que ocupen VRAM indefinidamente.
    "keep_alive_seconds": -1,
    # Si "encender"/"apagar" no terminan en este tiempo (hilo colgado, conexión que
    # nunca cerró, el servicio de Ollama se reinició a mitad de la petición, etc.),
    # se fuerza una verificación real del estado en vez de quedar congelado para siempre.
    "busy_timeout_seconds": 120,
}


def load_config():
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE) as f:
                cfg.update(json.load(f))
        except (json.JSONDecodeError, OSError):
            pass
    return cfg


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
