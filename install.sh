#!/usr/bin/env bash
# Instala Ollama Toolbox sin necesidad de pip/venv: usa PyQt6 del sistema
# y crea un lanzador en ~/.local/bin que corre el paquete directamente.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="$HOME/.local/share/applications"
AUTOSTART_DIR="$HOME/.config/autostart"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

echo "== Ollama Toolbox - instalación =="

if ! command -v ollama >/dev/null 2>&1; then
    echo "Aviso: no se encontró el comando 'ollama' en el PATH. Instala Ollama primero:"
    echo "  https://ollama.com/download"
fi

if python3 -c "import PyQt6" >/dev/null 2>&1; then
    echo "PyQt6 ya está disponible."
elif command -v apt >/dev/null 2>&1; then
    echo "Instalando python3-pyqt6 vía apt (puede pedir tu contraseña)..."
    sudo apt install -y python3-pyqt6
else
    echo "No se encontró PyQt6 y este sistema no usa apt."
    echo "Instálalo manualmente, por ejemplo: pip install --user PyQt6"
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
Comment=Enciende y apaga modelos de Ollama desde la bandeja del sistema
Exec=$BIN_DIR/ollama-toolbox
Icon=ollama-toolbox
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
EOF

echo
read -r -p "¿Iniciar Ollama Toolbox automáticamente al iniciar sesión? [S/n] " resp
resp=${resp:-S}
if [[ "$resp" =~ ^[Ss]$ ]]; then
    cp "$APPS_DIR/ollama-toolbox.desktop" "$AUTOSTART_DIR/ollama-toolbox.desktop"
    echo "Autoarranque activado (~/.config/autostart/ollama-toolbox.desktop)."
fi

echo
echo "Instalación completa."
echo "  Ejecutar ahora:   ollama-toolbox &"
echo "  Configuración:    ~/.config/ollama-toolbox/config.json"
echo "  Modelo por defecto: qwen2.5-coder:7b (cámbialo desde el menú del icono)"
