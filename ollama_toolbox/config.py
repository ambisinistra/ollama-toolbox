import json
import os
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ollama-toolbox"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULTS = {
    # Model this icon turns on/off. Change it from the "Change model..." menu.
    "model": "qwen2.5-coder:7b",
    "host": "http://127.0.0.1:11434",
    # "user"   -> systemctl --user start/stop <service_name>
    # "system" -> pkexec systemctl start/stop <service_name> (prompts for password graphically)
    # "none"   -> don't manage the server, only load/unload the model via the API
    "service_scope": "user",
    "service_name": "ollama.service",
    "poll_interval_seconds": 4,
    "terminal_command": "konsole -e",
    # How long (in seconds) Ollama keeps the model in memory after loading it.
    # -1 = forever, until you turn it off by hand (the historical behavior).
    # A positive value unloads it automatically after that much idle time,
    # handy for models you rarely use and don't want sitting in VRAM indefinitely.
    "keep_alive_seconds": -1,
    # If "turn on"/"turn off" does not finish within this time (stuck thread,
    # connection that never closed, Ollama service restarted mid-request, etc.),
    # a real state check is forced instead of staying frozen forever.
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
