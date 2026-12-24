import json
import os
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ollama-toolbox"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULTS = {
    # Model this icon turns on/off. Change it from the "Change model..." menu.
    "model": "qwen3.5:4b",
    "host": "http://127.0.0.1:11434",
    # "user"   -> systemctl --user start/stop <service_name>
    # "system" -> pkexec systemctl start/stop <service_name> (prompts for password graphically)
    # "none"   -> don't manage the server, only load/unload the model via the API
    "service_scope": "system",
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
    # --- Agentmemory compression queue shown in the panel -----------------
    # The panel reports how many observations are waiting to be compressed,
    # how many failed and how many completed since Ollama started.
    "agentmemory_enabled": True,
    "agentmemory_url": "http://127.0.0.1:3111",
    # Read at every refresh; the file holds only the bearer token, which is
    # never stored in the config nor shown anywhere.
    "agentmemory_secret_file": "",
    "agentmemory_timeout_seconds": 2,
    # The queue moves slower than the model list, so it is polled on its own,
    # gentler timer instead of every poll_interval_seconds.
    "agentmemory_refresh_seconds": 15,
    "agentmemory_page_size": 200,
    "agentmemory_max_observations": 5000,
}


def load_config():
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE) as f:
                cfg.update(json.load(f))
        except (json.JSONDecodeError, OSError):
            pass
    else:
        # First run: materialise the defaults so the file can be edited.
        try:
            save_config(cfg)
        except OSError:
            pass
    return cfg


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
