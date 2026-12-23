# Contributing to Ollama Toolbox

Thanks for your interest. This project is intentionally small: a system tray
app with no dependencies beyond PyQt6 and the standard library. The best
contribution is one that keeps it that way.

Issues and PRs are welcome.

## Before writing code

- For a **bug**, open an issue using the matching template. Include your desktop
  environment (KDE, GNOME, XFCE...), display server (Wayland/X11) and Ollama
  version — most issues in this project are desktop-specific.
- For a **new feature**, open an issue first and let's discuss it. That avoids
  writing something that doesn't fit afterwards.
- For something from the [Roadmap](README.md#roadmap) list, comment on an issue
  that you're taking it so we don't duplicate effort.

A PR with a single box ticked from that list is already welcome. No need to
solve everything at once.

## Development environment

No `pip install` or venv needed: the package runs straight from the repo.

```bash
git clone https://github.com/tamecsoftware/ollama-toolbox.git
cd ollama-toolbox
PYTHONPATH=. python3 -m ollama_toolbox
```

You need PyQt6 available on the system (`python3-pyqt6` on Debian/Ubuntu, or
`pip install PyQt6`) and [Ollama](https://ollama.com/download) on `PATH`.

To run the tests:

```bash
python3 -m pytest
```

The tests need neither PyQt6 nor a running Ollama server: they cover the network
layer and the helpers, with HTTP mocked.

## Style

- Python 3.9+ — don't use syntax that breaks on 3.9 (no `match`, no `X | Y` in
  runtime annotations).
- Follow the existing code style: comments and UI text in English, identifier
  names in English, lines of ~100 characters.
- No new runtime dependencies. If you believe one is really needed, justify it
  in the issue before the PR.
- Network logic lives in `ollama_api.py` and **does not import PyQt6**. Keep that
  separation: it keeps the testable part testable.

## Layout

```
ollama_toolbox/
├── app.py              # tray icon, menu, state, polling
├── panel.py            # control panel (left click)
├── ollama_api.py       # Ollama API HTTP client + systemd control
├── settings_dialog.py  # settings dialog (⚙)
├── catalog.py          # curated model list for quick pulls
├── config.py           # loads/saves ~/.config/ollama-toolbox/config.json
├── util.py             # helpers (size formatting)
└── icons/              # SVGs for the 4 icon states
```

## Pull requests

1. Branch off `main`.
2. One PR per topic. Three small PRs are easier to review than one big one.
3. If you change UI behavior, say which desktop you tested it on — no CI can
   verify that for us.
4. If you touch `ollama_api.py` or `util.py`, add or update a test.
5. Make sure `python3 -m pytest` passes before opening the PR.

## Testing on other desktops

This is especially valuable and requires no coding. The project was developed on
KDE Plasma (Wayland). If you run it on GNOME, XFCE, Cinnamon or anything else,
open an issue saying whether the icon shows up, whether the panel positions
correctly and whether notifications work — even if everything runs perfectly.

## License

By contributing you agree that your contribution is published under the
project's [MIT license](LICENSE).
