# Ollama Toolbox

A system tray icon that turns [Ollama](https://ollama.com) models on and off with
one click — just like the wifi or mute buttons. It includes a toolbox-style panel
for switching models, pulling new ones and deleting the ones you no longer use,
without touching a terminal.

[![tests](https://github.com/tamecsoftware/ollama-toolbox/actions/workflows/tests.yml/badge.svg)](https://github.com/tamecsoftware/ollama-toolbox/actions/workflows/tests.yml)
![status](https://img.shields.io/badge/status-working-brightgreen)
![license](https://img.shields.io/badge/license-MIT-blue)

## Why?

Running a large language model locally is convenient, but keeping it loaded in
RAM/VRAM all the time wastes resources, and turning it on or switching models by
hand means opening a terminal every time. Ollama Toolbox puts those controls
where you already look for system controls: in the tray, next to the clock.

- **Left click** on the icon: opens the control panel.
- **Double click**: instantly toggles the active model on/off, without opening
  the panel.
- **Right click**: menu with detailed status, Ollama server control and access to
  a terminal chat.
- The icon changes color with the state: grey (off), blue (server running, model
  unloaded), amber (loading/unloading) and green (model ready in memory).

## The panel

Left-clicking opens a floating, always-on-top panel with:

- **Status and power button** — descriptive text ("turning on: loading into
  memory...", "on: ready in memory", etc.) and a large button to toggle.
- **Installed models** — a list with on-disk size, a colored dot showing whether
  that particular model is loaded in memory (green = GPU, amber = CPU), a **Use**
  button to pick which one the icon controls, **Stop** to unload it from memory
  without touching the others, and **Delete** to remove it from disk. Above the
  list you can see how much memory **all** loaded models take together, and how
  much of that sits in GPU.
- **Download model** — a curated catalog of popular models (so you don't have to
  get the name exactly right), each with its own **Download** button and a real
  progress bar while it downloads, plus a **Cancel** button to stop it midway.
  When a download finishes you get a system notification, even if you closed the
  panel.
- **Agentmemory compression** — if [agentmemory](https://github.com/agentmemory)
  runs on this machine, the panel shows the state of its observation-compression
  queue: **In queue** (pending, with how many are being compressed right now),
  **Failed** (broken down by reason — timeout, parse_failed, compression_failed)
  and **Completed**. The window is the current working session: everything since
  the Ollama service started (or since the machine booted if that cannot be
  read), so the numbers describe the run you are in rather than the whole
  history. The counts come from agentmemory's REST API over the local loopback;
  the bearer token is read from `~/.agentmemory/secret` at call time, is never
  written to the config and never appears on screen. When the server is
  unreachable the section says "Agentmemory unavailable" and the rest of the
  panel keeps working. A **LLM compression** checkbox (also in the tray menu)
  shows and switches `AGENTMEMORY_AUTO_COMPRESS` through agentmemory's REST
  API: unchecking pauses LLM compression of new observations right away — no
  restart of agentmemory is needed — while session summaries, the graph and
  consolidation keep running, and checking it again wakes the queue back up.
  The choice persists across agentmemory restarts. The toggle is hidden when
  agentmemory is unreachable and disabled while its state is unknown.
- **⚙ (top right)** — settings: API host, how the service is managed, terminal
  command, refresh interval, and the agentmemory section (on/off, its API address
  and how often it is polled).

## Icon states

| Off | Server running | Loading | Ready |
|---|---|---|---|
| ![off](ollama_toolbox/icons/ollama-toolbox-off.svg) | ![idle](ollama_toolbox/icons/ollama-toolbox-idle.svg) | ![loading](ollama_toolbox/icons/ollama-toolbox-loading.svg) | ![on](ollama_toolbox/icons/ollama-toolbox-on.svg) |

## Requirements

- Linux with a desktop environment that supports `StatusNotifierItem` (KDE Plasma,
  GNOME with the AppIndicator extension, XFCE, Cinnamon, etc.)
- [Ollama](https://ollama.com/download) installed and available on your `PATH`.
- Python 3.9+ and PyQt6 (`python3-pyqt6` via your distro's package manager, or
  `pip install PyQt6`).

## Installation

```bash
git clone https://github.com/tamecsoftware/ollama-toolbox.git
cd ollama-toolbox
./install.sh
```

The installer:

1. Checks for / installs PyQt6.
2. Creates a launcher at `~/.local/bin/ollama-toolbox` (it runs the package
   straight from this folder — no `pip install` needed, so `git pull` is enough
   to update).
3. Registers an application entry (`~/.local/share/applications`) and, if you
   confirm, autostart on login.

To try it without installing anything:

```bash
PYTHONPATH=. python3 -m ollama_toolbox
```

## Configuration

Stored at `~/.config/ollama-toolbox/config.json` (created automatically with
defaults the first time you run the app; also editable from the panel's ⚙ button,
or by choosing "Use" on a model in the list):

```json
{
  "model": "qwen3.5:4b",
  "host": "http://127.0.0.1:11434",
  "service_scope": "system",
  "service_name": "ollama.service",
  "poll_interval_seconds": 4,
  "terminal_command": "konsole -e",
  "keep_alive_seconds": -1,
  "agentmemory_enabled": true,
  "agentmemory_url": "http://127.0.0.1:3111",
  "agentmemory_secret_file": "",
  "agentmemory_refresh_seconds": 15,
  "agentmemory_timeout_seconds": 2
}
```

- `service_scope`: how the `ollama serve` process is managed.
  - `"user"` — `systemctl --user start/stop <service_name>` (keep this value only
    if you set yours up as a user service with `systemctl --user`).
  - `"system"` — uses `pkexec systemctl start/stop <service_name>` (prompts for
    your password graphically) for a system service. This is the default, since
    Ollama's official Linux installer creates a **system** service.
  - `"none"` — the app never touches the server, it only loads/unloads the model
    through the API (useful if you already run it some other way, e.g. `ollama
    serve` by hand).
- `terminal_command`: terminal emulator used for "open chat in terminal". Change
  it to `"gnome-terminal --"`, `"xterm -e"`, etc. to match your environment.
- `keep_alive_seconds`: how long Ollama keeps the model in memory after loading
  it. `-1` (the default) keeps it loaded until you turn it off by hand; a positive
  value unloads it automatically after that many idle seconds — handy for models
  you rarely use and don't want sitting in VRAM indefinitely.
- `agentmemory_enabled`: shows or hides the compression-queue section. With it
  off the app never contacts the agentmemory port.
- `agentmemory_url`: where to ask. It defaults to agentmemory's own local REST
  port and is only ever contacted over loopback.
- `agentmemory_secret_file`: path to the file holding the bearer token; empty
  means `~/.agentmemory/secret`. Set it when agentmemory runs as another user,
  so the tray process (running as you) can read the token.
- `agentmemory_refresh_seconds` / `agentmemory_timeout_seconds`: how often the
  queue is re-read while the panel is open, and how long a single read may take
  before the section gives up and reports itself unavailable.
- There is deliberately **no** setting for the API token itself: only its path is
  stored, and the token is read from that file on each refresh, so it never
  lands in `config.json`, in a screenshot or in the panel's text. An older
  `config.json` without any of these keys keeps working — missing keys fall back
  to the defaults above.

## How it works

- **Turn on**: starts the Ollama service if needed, then calls
  `POST /api/generate` with an empty prompt and your configured `keep_alive`, to
  preload the model into memory without generating any actual text.
- **Turn off**: runs `ollama stop <model>` to unload it from RAM/VRAM without
  killing the server (so the next start is instant if the server is still alive).
- **Pull**: `POST /api/pull` streaming, parsing each NDJSON event to update the
  progress bar in real time. Cancelling stops reading the stream between events,
  so it reacts as soon as the next one arrives (Ollama emits several per second
  while downloading).
- **Delete**: `DELETE /api/delete`.
- Status refreshes every `poll_interval_seconds` seconds via `GET /api/ps` and
  `GET /api/tags`.
- **Agentmemory queue**: `systemctl show -p ActiveEnterTimestamp <service>` gives
  the cutoff (falling back to `/proc/stat`'s `btime` boot time, then to counting
  everything), then `GET /agentmemory/sessions` is walked and each session's
  `GET /agentmemory/observations` is followed through every `nextCursor` page, so
  the counts are complete rather than just the first page. Everything still
  `pending` is counted whatever its age — a job queued before the cutoff is still
  blocking — while `failed` and `complete` are filtered by their attempt/compression
  time. `GET /agentmemory/compression` adds the "N running" figure, since it is the
  only endpoint exposing `inFlight`. The read runs on its own slower timer and in a
  worker thread, so a slow or dead agentmemory never freezes the panel.
- **Agentmemory compression toggle**: the current state is read from
  `GET /agentmemory/config/flags` (the `AGENTMEMORY_AUTO_COMPRESS` entry) and
  switched with `POST /agentmemory/compression/enabled` carrying
  `{"enabled": true|false}`. Both go over the same loopback REST API with the
  same bearer token, and the request runs in a worker thread with the toggle
  locked until it answers. Disabling takes effect immediately without
  restarting agentmemory: new observations use synthetic compression and the
  `pending`/`failed` retries stop, while session summaries, the graph and
  consolidation continue as before. Enabling resumes the queue.

All the network logic lives in
[`ollama_toolbox/ollama_api.py`](ollama_toolbox/ollama_api.py) and
[`ollama_toolbox/agentmemory.py`](ollama_toolbox/agentmemory.py) and has no
dependencies beyond the standard library — only the interface uses PyQt6.

## Project layout

```
ollama_toolbox/
├── app.py              # tray icon, menu, state, polling
├── panel.py            # control panel (left click)
├── ollama_api.py       # Ollama API HTTP client + systemd control
├── agentmemory.py      # agentmemory REST client + compression-queue counting
├── settings_dialog.py  # settings dialog (⚙)
├── catalog.py          # curated model list for quick pulls
├── config.py           # loads/saves ~/.config/ollama-toolbox/config.json
├── util.py             # helpers (size formatting, memory summary)
└── icons/              # SVGs for the 4 icon states
```

## Tests

```bash
python3 -m pytest
```

The suite covers the HTTP client, config handling and helpers, with HTTP mocked:
it needs neither PyQt6 nor a running Ollama server. CI runs it on Python 3.9
through 3.13 and deliberately **without** PyQt6 installed, to verify that
`ollama_api.py` stays independent of the interface.

The panel's new queue section is covered too, but those tests skip unless PyQt6
is present. To run them locally:

```bash
python3 -m pip install PyQt6
QT_QPA_PLATFORM=offscreen python3 -m pytest
```

The rest of the UI is not covered — there's no reasonable way to test a tray icon
in CI. That's where we depend on you reporting what you see on your desktop.

## Uninstall

```bash
./uninstall.sh
```

## Roadmap

Ideas for anyone who wants to contribute:

- [ ] **Search the full Ollama library**, not just the curated catalog in
  [`catalog.py`](ollama_toolbox/catalog.py) (would need scraping or caching
  `ollama.com/library`, since there's no public search API).
- [ ] **Remember the "active model" per project/directory**, so you can have
  different defaults depending on what you're working on.
- [ ] **Per-model `keep_alive`.** It's currently a single global value (see
  `keep_alive_seconds`); you can't yet give each model its own timeout.
- [ ] **Distributable packages**: `.deb`, AppImage, Flatpak. Today the only
  install path is `git clone` + `install.sh`.
- [ ] **Test and document on GNOME/XFCE/Cinnamon.** Developed and tested on KDE
  Plasma (Wayland); `StatusNotifierItem` is a standard protocol but every
  environment has its quirks (GNOME, for instance, needs the AppIndicator
  extension). You can report it with the compatibility issue template, even if
  everything works for you.
- [x] **English interface** — the app UI, code comments and docs are now in
  English. Full i18n (runtime language switching) is still open.

Ticked one box? A PR with a single item done is welcome — no need to solve
everything at once.

## Contributing

Pull requests welcome, both for the list above and for anything else. The project
is intentionally small and free of heavy dependencies — let's keep it that way.
See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT — see [LICENSE](LICENSE).
