#!/usr/bin/env bash
set -euo pipefail

rm -f "$HOME/.local/bin/ollama-toolbox"
rm -f "$HOME/.local/share/applications/ollama-toolbox.desktop"
rm -f "$HOME/.config/autostart/ollama-toolbox.desktop"
rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/ollama-toolbox.svg"

echo "Ollama Toolbox uninstalled."
echo "Config in ~/.config/ollama-toolbox was kept (delete it by hand if you no longer want it)."
