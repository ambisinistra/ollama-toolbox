import shlex
import subprocess
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QPoint, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCursor, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QInputDialog,
    QMenu,
    QMessageBox,
    QSystemTrayIcon,
)

from .config import CONFIG_FILE, load_config, save_config
from .ollama_api import OllamaClient, ServiceManager
from .panel import TrayPanel

ICON_DIR = Path(__file__).resolve().parent / "icons"

STATE_STOPPED = "stopped"
STATE_IDLE = "idle"
STATE_LOADING = "loading"
STATE_UNLOADING = "unloading"
STATE_LOADED = "loaded"

STATUS_LABELS = {
    STATE_STOPPED: "Apagado: servidor de Ollama detenido",
    STATE_IDLE: "Apagado: modelo descargado (servidor activo)",
    STATE_LOADING: "Encendiendo: cargando en memoria...",
    STATE_UNLOADING: "Apagando: descargando de memoria...",
    STATE_LOADED: "Encendido: listo en memoria",
}


class Worker(QThread):
    """Ejecuta una llamada de red/subproceso fuera del hilo de la UI para no congelar el menú."""

    done = pyqtSignal(bool, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.fn()
            self.done.emit(True, "")
        except Exception as exc:  # noqa: BLE001 - queremos reportar cualquier fallo al usuario
            self.done.emit(False, str(exc))


class OllamaToolbox(QSystemTrayIcon):
    def __init__(self, app: QApplication):
        super().__init__()
        self.app = app
        self.cfg = load_config()
        self.client = OllamaClient(self.cfg["host"])
        self.service = ServiceManager(self.cfg["service_name"], self.cfg["service_scope"])
        self.state = STATE_STOPPED
        self._workers = []
        self._pending_since = None

        self.icons = {
            STATE_STOPPED: QIcon(str(ICON_DIR / "ollama-toolbox-off.svg")),
            STATE_IDLE: QIcon(str(ICON_DIR / "ollama-toolbox-idle.svg")),
            STATE_LOADING: QIcon(str(ICON_DIR / "ollama-toolbox-loading.svg")),
            STATE_UNLOADING: QIcon(str(ICON_DIR / "ollama-toolbox-loading.svg")),
            STATE_LOADED: QIcon(str(ICON_DIR / "ollama-toolbox-on.svg")),
        }

        self.setIcon(self.icons[STATE_STOPPED])
        self.activated.connect(self._on_activated)

        self.panel = TrayPanel(self)

        self._build_menu()
        self.setContextMenu(self.menu)

        self.timer = QTimer()
        self.timer.timeout.connect(self.poll)
        self.timer.start(int(self.cfg["poll_interval_seconds"]) * 1000)

        self.setVisible(True)
        self.poll()

    # -- UI ---------------------------------------------------------------

    def _build_menu(self):
        self.menu = QMenu()

        self.status_action = QAction("Comprobando estado...")
        self.status_action.setEnabled(False)
        self.menu.addAction(self.status_action)
        self.menu.addSeparator()

        open_panel_action = QAction("Abrir panel de modelos")
        open_panel_action.triggered.connect(self.show_panel)
        self.menu.addAction(open_panel_action)
        self.menu.addSeparator()

        self.toggle_action = QAction("Encender modelo")
        self.toggle_action.triggered.connect(self.toggle_model)
        self.menu.addAction(self.toggle_action)

        self.start_server_action = QAction("Iniciar servidor Ollama")
        self.start_server_action.triggered.connect(self.start_server)
        self.menu.addAction(self.start_server_action)

        self.stop_server_action = QAction("Apagar servidor Ollama")
        self.stop_server_action.triggered.connect(self.stop_server)
        self.menu.addAction(self.stop_server_action)

        self.menu.addSeparator()

        chat_action = QAction("Abrir chat en terminal")
        chat_action.triggered.connect(self.open_chat)
        self.menu.addAction(chat_action)

        change_model_action = QAction("Cambiar modelo...")
        change_model_action.triggered.connect(self.change_model)
        self.menu.addAction(change_model_action)

        self.menu.addSeparator()

        about_action = QAction("Acerca de")
        about_action.triggered.connect(self.show_about)
        self.menu.addAction(about_action)

        quit_action = QAction("Salir")
        quit_action.triggered.connect(self.app.quit)
        self.menu.addAction(quit_action)

    def _on_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.show_panel()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_model()

    def show_panel(self):
        if self.panel.isVisible():
            self.panel.close()
            return
        geo = self.geometry()
        if geo.isValid() and geo.width() > 0:
            pos = QPoint(geo.center().x(), geo.top())
        else:
            pos = QCursor.pos()
        self.panel.popup_near(pos)

    def reload_config(self):
        self.client = OllamaClient(self.cfg["host"])
        self.service = ServiceManager(self.cfg["service_name"], self.cfg["service_scope"])
        self.timer.setInterval(int(self.cfg["poll_interval_seconds"]) * 1000)
        self.poll()

    def set_state(self, state, extra=""):
        self.state = state
        if state in (STATE_LOADING, STATE_UNLOADING):
            self._pending_since = time.monotonic()
        else:
            self._pending_since = None
        self.setIcon(self.icons[state])

        label = f"{self.cfg['model']} · {STATUS_LABELS[state]}" if state != STATE_STOPPED else STATUS_LABELS[state]
        if extra:
            label += f" ({extra})"
        self.setToolTip(label)
        self.status_action.setText(label)

        busy = state in (STATE_LOADING, STATE_UNLOADING)
        self.toggle_action.setEnabled(not busy and state != STATE_STOPPED)
        self.toggle_action.setText("Apagar modelo" if state == STATE_LOADED else "Encender modelo")

        self.start_server_action.setEnabled(state == STATE_STOPPED and self.cfg["service_scope"] != "none")
        self.stop_server_action.setEnabled(state != STATE_STOPPED and not busy)

    # -- Estado -------------------------------------------------------------

    def poll(self):
        if self.state in (STATE_LOADING, STATE_UNLOADING):
            timeout = float(self.cfg.get("busy_timeout_seconds", 120))
            elapsed = time.monotonic() - self._pending_since if self._pending_since else 0
            if elapsed < timeout:
                return  # dejar que la acción en curso termine sola
            # watchdog: la acción de fondo nunca avisó que terminó (hilo colgado,
            # conexión que no cortó, etc.) — en vez de confiar en ella para siempre,
            # forzamos una verificación real del estado en el servidor.
            self._pending_since = None
            self.showMessage(
                "Ollama Toolbox",
                "La operación anterior tardó demasiado y quedó sin respuesta; verificando el estado real...",
                QSystemTrayIcon.MessageIcon.Warning,
            )
        if not self.client.is_reachable():
            self.set_state(STATE_STOPPED)
            return
        running = self.client.running_models()
        match = next((m for m in running if m.get("name") == self.cfg["model"]), None)
        if match:
            extra = "GPU" if match.get("size_vram", 0) > 0 else "CPU"
            self.set_state(STATE_LOADED, extra)
        else:
            self.set_state(STATE_IDLE)

    # -- Acciones -------------------------------------------------------------

    def toggle_model(self):
        if self.state == STATE_LOADED:
            self._run_async(STATE_UNLOADING, self._do_unload)
        elif self.state in (STATE_IDLE, STATE_STOPPED):
            self._run_async(STATE_LOADING, self._do_load)

    def notify_error(self, message):
        """Avisa de un fallo por notificación del sistema, sin diálogo modal."""
        self.showMessage("Ollama Toolbox", message, QSystemTrayIcon.MessageIcon.Warning)

    def _do_load(self):
        if self.service.scope != "none" and self.service.is_active() is False:
            self.service.start()
        self.client.load_model(self.cfg["model"], keep_alive=int(self.cfg.get("keep_alive_seconds", -1)))

    def _do_unload(self):
        self.client.unload_model(self.cfg["model"])

    def start_server(self):
        ok, err = self.service.start()
        if not ok:
            self.showMessage("Ollama Toolbox", f"No se pudo iniciar el servicio: {err}", QSystemTrayIcon.MessageIcon.Warning)
        self.poll()

    def stop_server(self):
        self.client.unload_model(self.cfg["model"])
        ok, err = self.service.stop()
        if not ok:
            self.showMessage("Ollama Toolbox", f"No se pudo detener el servicio: {err}", QSystemTrayIcon.MessageIcon.Warning)
        self.poll()

    def _run_async(self, transient_state, fn):
        self.set_state(transient_state)
        # Se guarda la referencia aunque el watchdog de poll() ya haya decidido
        # seguir adelante: si el hilo estaba realmente colgado (p. ej. por un
        # reinicio del servicio de Ollama a mitad de la petición), puede terminar
        # mucho después. Sin esta lista, Python podría recolectar el QThread
        # mientras sigue corriendo, lo cual PyQt6 no tolera bien.
        self._workers = [w for w in self._workers if w.isRunning()]
        worker = Worker(fn)
        worker.done.connect(self._on_worker_done)
        self._workers.append(worker)
        worker.start()

    def _on_worker_done(self, ok, err):
        if not ok:
            self.showMessage("Ollama Toolbox", f"Error: {err}", QSystemTrayIcon.MessageIcon.Critical)
        self.poll()

    def open_chat(self):
        try:
            term = shlex.split(self.cfg["terminal_command"])
            subprocess.Popen(term + ["ollama", "run", self.cfg["model"]])
        except (OSError, ValueError) as exc:
            self.showMessage("Ollama Toolbox", f"No se pudo abrir la terminal: {exc}", QSystemTrayIcon.MessageIcon.Warning)

    def change_model(self):
        models = self.client.installed_models()
        if not models:
            QMessageBox.warning(
                None,
                "Ollama Toolbox",
                "No se pudo obtener la lista de modelos instalados (¿el servidor está encendido?).",
            )
            return
        current = self.cfg["model"]
        idx = models.index(current) if current in models else 0
        model, ok = QInputDialog.getItem(None, "Cambiar modelo", "Modelo a controlar:", models, idx, False)
        if ok and model:
            self.cfg["model"] = model
            save_config(self.cfg)
            self.poll()

    def show_about(self):
        QMessageBox.information(
            None,
            "Ollama Toolbox",
            "Ollama Toolbox\n\n"
            "Enciende y apaga modelos de Ollama desde la bandeja del sistema, "
            "con un clic, igual que el wifi o el volumen.\n\n"
            f"Modelo actual: {self.cfg['model']}\n"
            f"Configuración: {CONFIG_FILE}",
        )


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "Ollama Toolbox", "El sistema no tiene una bandeja del sistema disponible.")
        sys.exit(1)

    tray = OllamaToolbox(app)  # noqa: F841 - debe mantenerse viva mientras corre la app
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
