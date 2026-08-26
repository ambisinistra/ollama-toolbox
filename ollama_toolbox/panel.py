from PyQt6.QtCore import QEvent, QPoint, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .catalog import CATALOG
from .config import save_config
from .util import human_size, memory_summary


class PullWorker(QThread):
    progress = pyqtSignal(dict)
    # (ok, cancelada, mensaje_de_error)
    done = pyqtSignal(bool, bool, str)

    def __init__(self, client, model):
        super().__init__()
        self.client = client
        self.model = model
        self._cancelled = False

    def cancel(self):
        """Pide cortar la descarga. Se atiende en el próximo evento del stream."""
        self._cancelled = True

    def run(self):
        try:
            completed = self.client.pull_model(
                self.model,
                on_progress=lambda evt: self.progress.emit(evt),
                should_cancel=lambda: self._cancelled,
            )
            self.done.emit(completed, not completed, "")
        except Exception as exc:  # noqa: BLE001 - se reporta al usuario, no se traga
            # Si ya habíamos pedido cancelar, un error de conexión es la consecuencia
            # esperada de cortar el stream, no algo que valga la pena reportar.
            if self._cancelled:
                self.done.emit(False, True, "")
            else:
                self.done.emit(False, False, str(exc))


class SimpleWorker(QThread):
    done = pyqtSignal(bool, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.fn()
            self.done.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.done.emit(False, str(exc))


class ModelRow(QWidget):
    use_clicked = pyqtSignal(str)
    stop_clicked = pyqtSignal(str)
    delete_clicked = pyqtSignal(str)

    def __init__(self, name, size_bytes, is_active, is_loaded, gpu):
        super().__init__()
        self.name = name

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(6)

        dot = QLabel("●")
        dot.setFixedWidth(12)
        color = "#3fb950" if (is_loaded and gpu) else "#e0a030" if is_loaded else "transparent"
        dot.setStyleSheet(f"color: {color};")
        layout.addWidget(dot)

        label = QLabel(name)
        label.setToolTip(name)
        if is_active:
            f = QFont()
            f.setBold(True)
            label.setFont(f)
        layout.addWidget(label, 1)

        size_lbl = QLabel(human_size(size_bytes))
        size_lbl.setStyleSheet("color: palette(mid);")
        layout.addWidget(size_lbl)

        if not is_active:
            use_btn = QPushButton("Usar")
            use_btn.setFixedWidth(50)
            use_btn.setToolTip("Controlar este modelo con el icono de la bandeja")
            use_btn.clicked.connect(lambda: self.use_clicked.emit(self.name))
            layout.addWidget(use_btn)

        if is_loaded:
            stop_btn = QPushButton("Detener")
            stop_btn.setFixedWidth(62)
            stop_btn.setToolTip("Descargar este modelo de memoria")
            stop_btn.clicked.connect(lambda: self.stop_clicked.emit(self.name))
            layout.addWidget(stop_btn)

        del_btn = QPushButton("Eliminar")
        del_btn.setFixedWidth(62)
        del_btn.setToolTip("Borrar este modelo del disco")
        del_btn.clicked.connect(lambda: self.delete_clicked.emit(self.name))
        layout.addWidget(del_btn)


class CatalogRow(QWidget):
    download_clicked = pyqtSignal(str)

    def __init__(self, tag, hint, busy):
        super().__init__()
        self.tag = tag

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(6)

        text_box = QVBoxLayout()
        text_box.setSpacing(0)
        name_lbl = QLabel(tag)
        text_box.addWidget(name_lbl)
        hint_lbl = QLabel(hint)
        hint_lbl.setStyleSheet("color: palette(mid); font-size: 90%;")
        text_box.addWidget(hint_lbl)
        layout.addLayout(text_box, 1)

        dl_btn = QPushButton("Descargar")
        dl_btn.setFixedWidth(76)
        dl_btn.setEnabled(not busy)
        dl_btn.clicked.connect(lambda: self.download_clicked.emit(self.tag))
        layout.addWidget(dl_btn)


class TrayPanel(QWidget):
    WIDTH = 360

    def __init__(self, tray):
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.tray = tray
        self.pull_worker = None
        self._bg_workers = []
        self._modal_open = False

        self.setFixedWidth(self.WIDTH)
        self.setObjectName("TrayPanel")
        self.setStyleSheet(
            "#TrayPanel { background: palette(window); border: 1px solid palette(mid); border-radius: 8px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(4)
        title = QLabel("Ollama Toolbox")
        tf = QFont()
        tf.setBold(True)
        tf.setPointSize(tf.pointSize() + 1)
        title.setFont(tf)
        header.addWidget(title)
        header.addStretch(1)
        settings_btn = QPushButton("⚙")
        settings_btn.setFixedSize(24, 24)
        settings_btn.setToolTip("Configuración")
        settings_btn.setFlat(True)
        settings_btn.setStyleSheet("QPushButton { font-size: 14px; border: none; } QPushButton:hover { background: palette(midlight); border-radius: 4px; }")
        settings_btn.clicked.connect(self._open_settings)
        header.addWidget(settings_btn)
        root.addLayout(header)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: palette(mid);")
        self.status_lbl.setWordWrap(True)
        root.addWidget(self.status_lbl)

        self.toggle_btn = QPushButton("Encender modelo")
        self.toggle_btn.clicked.connect(self._on_toggle)
        root.addWidget(self.toggle_btn)

        root.addWidget(self._separator("Modelos instalados"))

        self.memory_lbl = QLabel("")
        self.memory_lbl.setStyleSheet("color: palette(mid); font-size: 90%;")
        self.memory_lbl.setVisible(False)
        root.addWidget(self.memory_lbl)

        self.models_container = QWidget()
        self.models_layout = QVBoxLayout(self.models_container)
        self.models_layout.setContentsMargins(0, 0, 0, 0)
        self.models_layout.setSpacing(2)

        scroll = QScrollArea()
        scroll.setWidget(self.models_container)
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(200)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(scroll)

        root.addWidget(self._separator("Descargar modelo"))

        self.catalog_container = QWidget()
        self.catalog_layout = QVBoxLayout(self.catalog_container)
        self.catalog_layout.setContentsMargins(0, 0, 0, 0)
        self.catalog_layout.setSpacing(2)

        catalog_scroll = QScrollArea()
        catalog_scroll.setWidget(self.catalog_container)
        catalog_scroll.setWidgetResizable(True)
        catalog_scroll.setMaximumHeight(180)
        catalog_scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(catalog_scroll)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(6)
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setTextVisible(True)
        progress_row.addWidget(self.progress_bar, 1)
        self.cancel_btn = QPushButton("Cancelar")
        self.cancel_btn.setFixedWidth(76)
        self.cancel_btn.setToolTip("Cortar la descarga en curso")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_pull)
        progress_row.addWidget(self.cancel_btn)
        root.addLayout(progress_row)

        self.progress_lbl = QLabel("")
        self.progress_lbl.setStyleSheet("color: palette(mid);")
        self.progress_lbl.setVisible(False)
        root.addWidget(self.progress_lbl)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Cerrar")
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.refresh_timer = QTimer()
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.setInterval(3000)

    def _separator(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet("color: palette(mid); font-weight: 600; margin-top: 4px;")
        return lbl

    # -- visibilidad -------------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.refresh_timer.stop()

    def event(self, e):
        if e.type() == QEvent.Type.WindowDeactivate and not self._modal_open:
            self.close()
        return super().event(e)

    def _modal(self, fn, *args, **kwargs):
        """Ejecuta un QMessageBox.* estático sin que WindowDeactivate cierre el panel de golpe."""
        self._modal_open = True
        try:
            return fn(self, *args, **kwargs)
        finally:
            self._modal_open = False

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def popup_near(self, pos: QPoint):
        self.refresh()
        self.adjustSize()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        avail = screen.availableGeometry()
        x = min(max(pos.x() - self.width() // 2, avail.left() + 4), avail.right() - self.width() - 4)
        y = pos.y() - self.height() - 8
        if y < avail.top():
            y = min(pos.y() + 8, avail.bottom() - self.height() - 4)
        self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()

    # -- datos ---------------------------------------------------------------

    def refresh(self):
        from .app import STATE_LOADING, STATE_UNLOADING, STATE_LOADED, STATUS_LABELS

        cfg = self.tray.cfg
        state = self.tray.state

        self.status_lbl.setText(f"{cfg['model']} · {STATUS_LABELS[state]}")

        busy = state in (STATE_LOADING, STATE_UNLOADING)
        self.toggle_btn.setEnabled(not busy)
        if state == STATE_LOADING:
            self.toggle_btn.setText("Encendiendo...")
        elif state == STATE_UNLOADING:
            self.toggle_btn.setText("Apagando...")
        elif state == STATE_LOADED:
            self.toggle_btn.setText("Apagar modelo")
        else:
            self.toggle_btn.setText("Encender modelo")

        # Una sola pasada por la API por refresco: antes cada _rebuild_* pedía
        # /api/tags por su cuenta, duplicando el trabajo cada 3 segundos.
        installed = self.tray.client.installed_models_detailed()
        running = self.tray.client.running_models()

        self._update_memory_label(running)
        self._rebuild_model_list(installed, running)
        self._rebuild_catalog(installed)

    def _update_memory_label(self, running):
        total, vram, count = memory_summary(running)
        if not count:
            self.memory_lbl.setVisible(False)
            return
        plural = "s" if count > 1 else ""
        text = f"{count} modelo{plural} en memoria · {human_size(total)}"
        if vram:
            text += f" ({human_size(vram)} en GPU)"
        self.memory_lbl.setText(text)
        self.memory_lbl.setVisible(True)

    def _rebuild_model_list(self, installed, running):
        while self.models_layout.count():
            item = self.models_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        running = {m.get("name"): m for m in running}
        active_model = self.tray.cfg["model"]

        if not installed:
            empty = QLabel("No hay modelos instalados todavía.")
            empty.setStyleSheet("color: palette(mid);")
            self.models_layout.addWidget(empty)
            return

        for m in sorted(installed, key=lambda x: x.get("name", "")):
            name = m.get("name", "")
            run_info = running.get(name)
            row = ModelRow(
                name,
                m.get("size", 0),
                is_active=(name == active_model),
                is_loaded=run_info is not None,
                gpu=bool(run_info and run_info.get("size_vram", 0) > 0),
            )
            row.use_clicked.connect(self._on_use_model)
            row.stop_clicked.connect(self._on_stop_model)
            row.delete_clicked.connect(self._on_delete_model)
            self.models_layout.addWidget(row)

    def _rebuild_catalog(self, installed):
        while self.catalog_layout.count():
            item = self.catalog_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        installed_names = {m.get("name") for m in installed}
        busy = self.pull_worker is not None

        pending = [(tag, hint) for tag, hint in CATALOG if tag not in installed_names]
        if not pending:
            done_lbl = QLabel("Ya tenés todo el catálogo sugerido instalado.")
            done_lbl.setStyleSheet("color: palette(mid);")
            self.catalog_layout.addWidget(done_lbl)
            return

        for tag, hint in pending:
            row = CatalogRow(tag, hint, busy)
            row.download_clicked.connect(self._start_pull)
            self.catalog_layout.addWidget(row)

    # -- acciones -------------------------------------------------------------

    def _on_toggle(self):
        self.tray.toggle_model()
        self.refresh()

    def _on_use_model(self, name):
        self.tray.cfg["model"] = name
        save_config(self.tray.cfg)
        self.tray.poll()
        self.refresh()

    def _on_stop_model(self, name):
        self._run_bg(lambda: self.tray.client.unload_model(name), on_done=self.refresh)

    def _on_delete_model(self, name):
        resp = self._modal(
            QMessageBox.question,
            "Eliminar modelo",
            f"¿Eliminar '{name}' del disco? Esta acción no se puede deshacer.",
        )
        if resp != QMessageBox.StandardButton.Yes:
            return
        self._run_bg(lambda: self.tray.client.delete_model(name), on_done=self.refresh)

    def _start_pull(self, tag):
        if self.pull_worker is not None:
            self._modal(QMessageBox.information, "Ollama Toolbox", "Ya hay una descarga en curso.")
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self.progress_lbl.setVisible(True)
        self.progress_lbl.setText(f"Iniciando descarga de {tag}...")

        self.pull_worker = PullWorker(self.tray.client, tag)
        self.pull_worker.progress.connect(self._on_pull_progress)
        self.pull_worker.done.connect(
            lambda ok, cancelled, err: self._on_pull_done(tag, ok, cancelled, err)
        )
        self.pull_worker.start()
        self.refresh()

    def _cancel_pull(self):
        if self.pull_worker is None:
            return
        self.pull_worker.cancel()
        self.cancel_btn.setEnabled(False)
        self.progress_lbl.setText("Cancelando descarga...")

    def _on_pull_progress(self, evt):
        status = evt.get("status", "")
        total = evt.get("total", 0)
        completed = evt.get("completed", 0)
        if total:
            # La barra se mide en porcentaje, no en bytes: QProgressBar usa enteros
            # de 32 bits y el tamaño de cualquier modelo de más de ~2.1 GB desborda
            # el rango, lo que dejaba la barra saltando o clavada.
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(completed / total * 100))
            self.progress_lbl.setText(
                f"{status} · {human_size(completed)} de {human_size(total)}"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_lbl.setText(status)

    def _on_pull_done(self, tag, ok, cancelled, err):
        # `done` se emite desde dentro de run(), así que el QThread todavía no
        # terminó del todo. Se mueve a la lista de descartados en vez de soltar la
        # última referencia acá: PyQt6 no tolera que se recolecte un QThread vivo.
        if self.pull_worker is not None:
            self._bg_workers.append(self.pull_worker)
            self._bg_workers = [w for w in self._bg_workers if w.isRunning()]
        self.pull_worker = None
        self.progress_bar.setVisible(False)
        self.cancel_btn.setVisible(False)
        self.progress_lbl.setVisible(False)
        # Siempre se avisa por notificación del sistema y no por diálogo: una descarga
        # puede terminar con el panel cerrado, y un modal huérfano en medio de la
        # pantalla es peor que una notificación que se va sola.
        if ok:
            self.tray.showMessage("Ollama Toolbox", f"'{tag}' descargado correctamente.")
        elif cancelled:
            self.tray.showMessage("Ollama Toolbox", f"Descarga de '{tag}' cancelada.")
        else:
            self.tray.notify_error(f"No se pudo descargar '{tag}':\n{err}")
        self.refresh()

    def _run_bg(self, fn, on_done=None):
        worker = SimpleWorker(fn)

        def _finish(ok, err):
            if not ok:
                self._modal(QMessageBox.warning, "Ollama Toolbox", f"Error: {err}")
            if on_done:
                on_done()

        worker.done.connect(_finish)
        worker.start()
        self._bg_workers.append(worker)
        self._bg_workers = [w for w in self._bg_workers if w.isRunning()]

    def _open_settings(self):
        from .settings_dialog import open_settings_dialog

        self._modal_open = True
        try:
            changed = open_settings_dialog(self, self.tray.cfg)
        finally:
            self._modal_open = False

        if changed:
            save_config(self.tray.cfg)
            self.tray.reload_config()
            self.refresh()
