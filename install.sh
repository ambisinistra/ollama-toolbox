#!/usr/bin/env bash
# Installs Ollama Toolbox without needing pip/venv: uses the system PyQt6
# and creates a launcher in ~/.local/bin that runs the package directly.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
AUTOSTART_DIR="$HOME/.config/autostart"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

echo "== Ollama Toolbox - installation =="

if ! command -v ollama >/dev/null 2>&1; then
    echo "Warning: 'ollama' command not found in PATH. Install Ollama first:"
    echo "  https://ollama.com/download"
fi

if python3 -c "import PyQt6" >/dev/null 2>&1; then
    echo "PyQt6 is already available."
elif command -v apt >/dev/null 2>&1; then
    echo "Installing python3-pyqt6 via apt (it may ask for your password)..."
    sudo apt install -y python3-pyqt6
else
    echo "PyQt6 was not found and this system does not use apt."
    echo "Install it manually, for example: pip install --user PyQt6"
    exit 1
fi

mkdir -p "$BIN_DIR" "$APPS_DIR" "$AUTOSTART_DIR" "$ICON_DIR"

cat > "$BIN_DIR/ollama-toolbox" <<EOF
#!/bin/bash
exec env PYTHONPATH="$PROJECT_DIR:\${PYTHONPATH:-}" python3 -m ollama_toolbox "\$@"
EOF
chmod +x "$BIN_DIR/ollama-toolbox"

cp "$PROJECT_DIR/ollama_toolbox/icons/ollama-toolbox-on.svg" "$ICON_DIR/ollama-toolbox.svg"

cat > "$APPS_DIR/ollama-toolbox.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Ollama Toolbox
Comment=Turns Ollama models on and off from the system tray
Exec=$BIN_DIR/ollama-toolbox
Icon=ollama-toolbox
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
EOF

echo
read -r -p "Start Ollama Toolbox automatically on login? [Y/n] " resp
resp=${resp:-Y}
if [[ "$resp" =~ ^[Yy]$ ]]; then
    cp "$APPS_DIR/ollama-toolbox.desktop" "$AUTOSTART_DIR/ollama-toolbox.desktop"
    echo "Autostart enabled (~/.config/autostart/ollama-toolbox.desktop)."
fi

echo
echo "Installation complete."
echo "  Run now:          ollama-toolbox &"
echo "  Config:           ~/.config/ollama-toolbox/config.json"
echo "  Default model:    qwen2.5-coder:7b (change it from the icon menu)"
