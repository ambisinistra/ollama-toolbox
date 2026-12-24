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

from .agentmemory import summary_lines
from .config import CONFIG_FILE, load_config, save_config
from .ollama_api import OllamaClient, ServiceManager
from .panel import AgentmemoryWorker, CompressionToggleWorker, TrayPanel

ICON_DIR = Path(__file__).resolve().parent / "icons"

STATE_STOPPED = "stopped"
STATE_IDLE = "idle"
STATE_LOADING = "loading"
STATE_UNLOADING = "unloading"
STATE_LOADED = "loaded"

STATUS_LABELS = {
    STATE_STOPPED: "Off: Ollama server stopped",
    STATE_IDLE: "Off: model unloaded (server running)",
    STATE_LOADING: "Turning on: loading into memory...",
    STATE_UNLOADING: "Turning off: unloading from memory...",
    STATE_LOADED: "On: ready in memory",
}


class Worker(QThread):
    """Runs a network/subprocess call off the UI thread so the menu doesn't freeze."""

    done = pyqtSignal(bool, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.fn()
            self.done.emit(True, "")
        except Exception as exc:  # noqa: BLE001 - we want to report any failure to the user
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
        self._am_stats = None
        self._am_error = ""
        self._am_fetched_at = None
        self._am_worker = None
        self._am_workers = []
        self._am_compression = None
        self._am_toggle_busy = False
        self._am_toggle_worker = None
        self._am_toggle_workers = []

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
        self.menu.aboutToShow.connect(self._on_menu_show)

        self.status_action = QAction("Checking status...")
        self.status_action.setEnabled(False)
        self.menu.addAction(self.status_action)
        self.menu.addSeparator()

        open_panel_action = QAction("Open models panel", self.menu)
        open_panel_action.triggered.connect(self.show_panel)
        self.menu.addAction(open_panel_action)
        self.menu.addSeparator()

        self.agentmemory_header_action = QAction("Agentmemory compression", self.menu)
        self.agentmemory_header_action.setEnabled(False)
        self.agentmemory_header_action.setVisible(False)
        self.menu.addAction(self.agentmemory_header_action)
        self.agentmemory_actions = []
        for _ in range(4):
            action = QAction("", self.menu)
            action.setEnabled(False)
            action.setVisible(False)
            self.menu.addAction(action)
            self.agentmemory_actions.append(action)
        self.agentmemory_compression_action = QAction("LLM compression", self.menu)
        self.agentmemory_compression_action.setCheckable(True)
        self.agentmemory_compression_action.setToolTip(
            "AGENTMEMORY_AUTO_COMPRESS: uncheck to pause LLM compression of new observations"
        )
        self.agentmemory_compression_action.setVisible(False)
        self.agentmemory_compression_action.setEnabled(False)
        self.agentmemory_compression_action.triggered.connect(self._on_compression_action)
        self.menu.addAction(self.agentmemory_compression_action)
        self.agentmemory_separator = self.menu.addSeparator()
        self.agentmemory_separator.setVisible(False)

        self.toggle_action = QAction("Turn on model")
        self.toggle_action.triggered.connect(self.toggle_model)
        self.menu.addAction(self.toggle_action)

        self.start_server_action = QAction("Start Ollama server")
        self.start_server_action.triggered.connect(self.start_server)
        self.menu.addAction(self.start_server_action)

        self.stop_server_action = QAction("Stop Ollama server")
        self.stop_server_action.triggered.connect(self.stop_server)
        self.menu.addAction(self.stop_server_action)

        self.menu.addSeparator()

        chat_action = QAction("Open chat in terminal", self.menu)
        chat_action.triggered.connect(self.open_chat)
        self.menu.addAction(chat_action)

        change_model_action = QAction("Change model...", self.menu)
        change_model_action.triggered.connect(self.change_model)
        self.menu.addAction(change_model_action)

        self.menu.addSeparator()

        about_action = QAction("About", self.menu)
        about_action.triggered.connect(self.show_about)
        self.menu.addAction(about_action)

        quit_action = QAction("Quit", self.menu)
        quit_action.triggered.connect(self.app.quit)
        self.menu.addAction(quit_action)
        self.quit_action = quit_action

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

    # -- Agentmemory queue in the main menu ----------------------------------

    def _on_menu_show(self):
        self._render_agentmemory_menu()
        if not self.cfg.get("agentmemory_enabled", True):
            return
        if self._am_worker is not None and self._am_worker.isRunning():
            return
        if self._am_cache_fresh():
            return
        self._refresh_agentmemory()

    def _am_cache_fresh(self):
        if self._am_fetched_at is None:
            return False
        try:
            ttl = float(self.cfg.get("agentmemory_refresh_seconds", 15))
        except (TypeError, ValueError):
            ttl = 15.0
        return (time.monotonic() - self._am_fetched_at) < max(2.0, ttl)

    def _refresh_agentmemory(self):
        worker = AgentmemoryWorker(dict(self.cfg))
        worker.done.connect(self._on_agentmemory_done)
        self._am_worker = worker
        worker.start()
        self._am_workers.append(worker)
        self._am_workers = [w for w in self._am_workers if w.isRunning()]

    def _on_agentmemory_done(self, stats, compression_enabled, error):
        self._am_worker = None
        self._am_fetched_at = time.monotonic()
        if stats is None:
            self._am_stats = None
            flat = " ".join(str(error or "").split())
            self._am_error = (flat[:140] + "...") if len(flat) > 140 else flat
            self._am_error = self._am_error or "agentmemory did not respond"
            self._am_compression = None
        else:
            self._am_stats = stats
            self._am_error = ""
            if not self._am_toggle_busy:
                self._am_compression = (
                    compression_enabled if isinstance(compression_enabled, bool) else None
                )
        self._render_agentmemory_menu()

    def _render_agentmemory_menu(self):
        enabled = bool(self.cfg.get("agentmemory_enabled", True))
        if not enabled:
            lines = []
        elif self._am_error:
            lines = ["Agentmemory unavailable", self._am_error]
        elif self._am_stats is not None:
            lines = summary_lines(self._am_stats)
        else:
            lines = ["Checking the agentmemory queue..."]

        self.agentmemory_header_action.setVisible(bool(lines))
        self.agentmemory_separator.setVisible(bool(lines))
        for i, action in enumerate(self.agentmemory_actions):
            if i < len(lines):
                action.setText(lines[i])
                action.setVisible(True)
            else:
                action.setVisible(False)

        known = bool(lines) and isinstance(self._am_compression, bool)
        toggle = self.agentmemory_compression_action
        toggle.setVisible(bool(lines))
        toggle.setEnabled(known and not self._am_toggle_busy)
        if not known:
            toggle.setChecked(False)
        elif not self._am_toggle_busy:
            toggle.setChecked(self._am_compression)

    def _on_compression_action(self, checked):
        if self._am_compression is None or self._am_toggle_busy:
            self._render_agentmemory_menu()
            return
        self._am_toggle_busy = True
        self._render_agentmemory_menu()

        worker = CompressionToggleWorker(dict(self.cfg), bool(checked))
        worker.done.connect(self._on_compression_toggle_done)
        self._am_toggle_worker = worker
        worker.start()
        self._am_toggle_workers.append(worker)
        self._am_toggle_workers = [w for w in self._am_toggle_workers if w.isRunning()]

    def _on_compression_toggle_done(self, ok, enabled, error):
        self._am_toggle_worker = None
        self._am_toggle_busy = False
        if ok:
            self._am_compression = enabled if isinstance(enabled, bool) else None
            self._am_fetched_at = None
        else:
            flat = " ".join(str(error or "").split())
            flat = (flat[:140] + "...") if len(flat) > 140 else flat
            message = flat or "agentmemory did not confirm the change"
            self.notify_error(f"Could not switch LLM compression: {message}")
        self._render_agentmemory_menu()
        if ok and bool(self.cfg.get("agentmemory_enabled", True)):
            self._refresh_agentmemory()

    def reload_config(self):
        self.client = OllamaClient(self.cfg["host"])
        self.service = ServiceManager(self.cfg["service_name"], self.cfg["service_scope"])
        self.timer.setInterval(int(self.cfg["poll_interval_seconds"]) * 1000)
        # The URL, token or interval may have changed: drop the cached queue view.
        self._am_stats = None
        self._am_error = ""
        self._am_fetched_at = None
        self._am_compression = None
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
        self.toggle_action.setText("Turn off model" if state == STATE_LOADED else "Turn on model")

        self.start_server_action.setEnabled(state == STATE_STOPPED and self.cfg["service_scope"] != "none")
        self.stop_server_action.setEnabled(state != STATE_STOPPED and not busy)

    # -- State --------------------------------------------------------------

    def poll(self):
        if self.state in (STATE_LOADING, STATE_UNLOADING):
            timeout = float(self.cfg.get("busy_timeout_seconds", 120))
            elapsed = time.monotonic() - self._pending_since if self._pending_since else 0
            if elapsed < timeout:
                return  # let the ongoing action finish by itself
            # watchdog: the background action never reported it finished (stuck
            # thread, connection that didn't close, etc.) — instead of trusting it
            # forever, force a real check of the server state.
            self._pending_since = None
            self.showMessage(
                "Ollama Toolbox",
                "The previous operation took too long and never responded; checking the real state...",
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

    # -- Actions --------------------------------------------------------------

    def toggle_model(self):
        if self.state == STATE_LOADED:
            self._run_async(STATE_UNLOADING, self._do_unload)
        elif self.state in (STATE_IDLE, STATE_STOPPED):
            self._run_async(STATE_LOADING, self._do_load)

    def notify_error(self, message):
        """Reports a failure via system notification, without a modal dialog."""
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
            self.showMessage("Ollama Toolbox", f"Could not start the service: {err}", QSystemTrayIcon.MessageIcon.Warning)
        self.poll()

    def stop_server(self):
        self.client.unload_model(self.cfg["model"])
        ok, err = self.service.stop()
        if not ok:
            self.showMessage("Ollama Toolbox", f"Could not stop the service: {err}", QSystemTrayIcon.MessageIcon.Warning)
        self.poll()

    def _run_async(self, transient_state, fn):
        self.set_state(transient_state)
        # The reference is kept even if poll()'s watchdog already decided to move
        # on: if the thread was truly stuck (e.g. due to an Ollama service restart
        # mid-request), it may finish much later. Without this list, Python could
        # collect the QThread while it is still running, which PyQt6 does not
        # tolerate well.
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
            self.showMessage("Ollama Toolbox", f"Could not open the terminal: {exc}", QSystemTrayIcon.MessageIcon.Warning)

    def change_model(self):
        models = self.client.installed_models()
        if not models:
            QMessageBox.warning(
                None,
                "Ollama Toolbox",
                "Could not get the list of installed models (is the server running?).",
            )
            return
        current = self.cfg["model"]
        idx = models.index(current) if current in models else 0
        model, ok = QInputDialog.getItem(None, "Change model", "Model to control:", models, idx, False)
        if ok and model:
            self.cfg["model"] = model
            save_config(self.cfg)
            self.poll()

    def show_about(self):
        QMessageBox.information(
            None,
            "Ollama Toolbox",
            "Ollama Toolbox\n\n"
            "Turns Ollama models on and off from the system tray, "
            "with one click, just like wifi or volume.\n\n"
            f"Current model: {self.cfg['model']}\n"
            f"Config: {CONFIG_FILE}",
        )


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "Ollama Toolbox", "The system has no system tray available.")
        sys.exit(1)

    tray = OllamaToolbox(app)  # noqa: F841 - must be kept alive while the app runs
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
