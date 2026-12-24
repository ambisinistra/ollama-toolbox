import time

from PyQt6.QtCore import QEvent, QPoint, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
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

from .agentmemory import (
    fetch_compression_enabled,
    fetch_queue_stats,
    set_compression_enabled,
    summary_lines,
)
from .catalog import CATALOG
from .config import save_config
from .util import human_size, memory_summary


class PullWorker(QThread):
    progress = pyqtSignal(dict)
    # (ok, cancelled, error_message)
    done = pyqtSignal(bool, bool, str)

    def __init__(self, client, model):
        super().__init__()
        self.client = client
        self.model = model
        self._cancelled = False

    def cancel(self):
        """Requests stopping the download. Handled at the next stream event."""
        self._cancelled = True

    def run(self):
        try:
            completed = self.client.pull_model(
                self.model,
                on_progress=lambda evt: self.progress.emit(evt),
                should_cancel=lambda: self._cancelled,
            )
            self.done.emit(completed, not completed, "")
        except Exception as exc:  # noqa: BLE001 - reported to the user, not swallowed
            # If we already asked to cancel, a connection error is the expected
            # consequence of cutting the stream, not something worth reporting.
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


class AgentmemoryWorker(QThread):
    """Reads the compression queue and the LLM-compression flag off the UI thread.

    Emits (stats, compression_enabled, error). A queue failure reports error and
    drops the section to "unavailable"; the flag alone failing only leaves the
    compression toggle unknown, the queue is still shown.
    """

    done = pyqtSignal(object, object, str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def run(self):
        try:
            stats = fetch_queue_stats(self.cfg)
        except Exception as exc:  # noqa: BLE001 - shown as "unavailable" in the panel
            self.done.emit(None, None, str(exc))
            return
        try:
            enabled = fetch_compression_enabled(self.cfg)
        except Exception:  # noqa: BLE001 - toggle stays disabled, counts stay visible
            enabled = None
        self.done.emit(stats, enabled, "")


class CompressionToggleWorker(QThread):
    """Switches AGENTMEMORY_AUTO_COMPRESS off the UI thread."""

    done = pyqtSignal(bool, object, str)

    def __init__(self, cfg, enabled):
        super().__init__()
        self.cfg = cfg
        self.enabled = bool(enabled)

    def run(self):
        try:
            state = set_compression_enabled(self.cfg, self.enabled)
            self.done.emit(True, state, "")
        except Exception as exc:  # noqa: BLE001 - reported to the user
            self.done.emit(False, None, str(exc))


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
            use_btn = QPushButton("Use")
            use_btn.setFixedWidth(50)
            use_btn.setToolTip("Control this model with the tray icon")
            use_btn.clicked.connect(lambda: self.use_clicked.emit(self.name))
            layout.addWidget(use_btn)

        if is_loaded:
            stop_btn = QPushButton("Stop")
            stop_btn.setFixedWidth(62)
            stop_btn.setToolTip("Unload this model from memory")
            stop_btn.clicked.connect(lambda: self.stop_clicked.emit(self.name))
            layout.addWidget(stop_btn)

        del_btn = QPushButton("Delete")
        del_btn.setFixedWidth(62)
        del_btn.setToolTip("Delete this model from disk")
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

        dl_btn = QPushButton("Download")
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
        self._am_worker = None
        self._am_stats = None
        self._am_error = ""
        self._am_fetched_at = None
        self._am_compression = None
        self._am_toggle_worker = None
        self._am_toggle_busy = False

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
        settings_btn.setToolTip("Settings")
        settings_btn.setFlat(True)
        settings_btn.setStyleSheet("QPushButton { font-size: 14px; border: none; } QPushButton:hover { background: palette(midlight); border-radius: 4px; }")
        settings_btn.clicked.connect(self._open_settings)
        header.addWidget(settings_btn)
        root.addLayout(header)

        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("color: palette(mid);")
        self.status_lbl.setWordWrap(True)
        root.addWidget(self.status_lbl)

        self.toggle_btn = QPushButton("Turn on model")
        self.toggle_btn.clicked.connect(self._on_toggle)
        root.addWidget(self.toggle_btn)

        root.addWidget(self._separator("Installed models"))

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

        root.addWidget(self._separator("Download model"))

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
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setFixedWidth(76)
        self.cancel_btn.setToolTip("Stop the current download")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel_pull)
        progress_row.addWidget(self.cancel_btn)
        root.addLayout(progress_row)

        self.progress_lbl = QLabel("")
        self.progress_lbl.setStyleSheet("color: palette(mid);")
        self.progress_lbl.setVisible(False)
        root.addWidget(self.progress_lbl)

        self.agentmemory_header = self._separator("Agentmemory compression")
        # Hidden until there is something to put under it, so the panel never
        # shows a title with an empty body while the first read is in flight.
        self.agentmemory_header.setVisible(False)
        root.addWidget(self.agentmemory_header)

        self.agentmemory_lbl = QLabel("")
        self.agentmemory_lbl.setStyleSheet("color: palette(mid); font-size: 90%;")
        self.agentmemory_lbl.setWordWrap(True)
        self.agentmemory_lbl.setVisible(False)
        root.addWidget(self.agentmemory_lbl)

        self.agentmemory_toggle = QCheckBox("LLM compression")
        self.agentmemory_toggle.setToolTip(
            "AGENTMEMORY_AUTO_COMPRESS: uncheck to pause LLM compression of new observations. "
            "It takes effect immediately; session summaries, the graph and consolidation keep running."
        )
        self.agentmemory_toggle.setVisible(False)
        self.agentmemory_toggle.clicked.connect(self._on_compression_toggled)
        root.addWidget(self.agentmemory_toggle)

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        root.addLayout(footer)

        self.refresh_timer = QTimer()
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.setInterval(3000)

        # Its own, slower timer: the compression queue moves at the pace of the
        # local LLM, not at the pace of the model list, and asking agentmemory
        # every 3 seconds would be pure overhead.
        self.agentmemory_timer = QTimer()
        self.agentmemory_timer.timeout.connect(self.refresh_agentmemory)

    def _separator(self, text):
        lbl = QLabel(text)
        lbl.setStyleSheet("color: palette(mid); font-weight: 600; margin-top: 4px;")
        return lbl

    # -- visibility --------------------------------------------------------

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_timer.start()
        self._configure_agentmemory_timer()
        self.refresh_agentmemory()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.refresh_timer.stop()
        self.agentmemory_timer.stop()

    def _configure_agentmemory_timer(self):
        cfg = self.tray.cfg
        try:
            seconds = int(cfg.get("agentmemory_refresh_seconds", 15))
        except (TypeError, ValueError):
            seconds = 15
        self.agentmemory_timer.setInterval(max(2, seconds) * 1000)
        self.agentmemory_timer.start()

    def event(self, e):
        if e.type() == QEvent.Type.WindowDeactivate and not self._modal_open:
            self.close()
        return super().event(e)

    def _modal(self, fn, *args, **kwargs):
        """Runs a static QMessageBox.* without WindowDeactivate closing the panel abruptly."""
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

    # -- data ----------------------------------------------------------------

    def refresh(self):
        from .app import STATE_LOADING, STATE_UNLOADING, STATE_LOADED, STATUS_LABELS

        cfg = self.tray.cfg
        state = self.tray.state

        self.status_lbl.setText(f"{cfg['model']} · {STATUS_LABELS[state]}")

        busy = state in (STATE_LOADING, STATE_UNLOADING)
        self.toggle_btn.setEnabled(not busy)
        if state == STATE_LOADING:
            self.toggle_btn.setText("Turning on...")
        elif state == STATE_UNLOADING:
            self.toggle_btn.setText("Turning off...")
        elif state == STATE_LOADED:
            self.toggle_btn.setText("Turn off model")
        else:
            self.toggle_btn.setText("Turn on model")

        # A single pass through the API per refresh: previously each _rebuild_*
        # asked for /api/tags on its own, duplicating the work every 3 seconds.
        installed = self.tray.client.installed_models_detailed()
        running = self.tray.client.running_models()

        self._update_memory_label(running)
        self._rebuild_model_list(installed, running)
        self._rebuild_catalog(installed)

    # -- agentmemory queue ---------------------------------------------------

    def refresh_agentmemory(self, force=False):
        """Kicks off a background read of the compression queue.

        Never blocks: the panel is repainted from the last result while the new
        one is in flight, and a failure leaves only this section degraded.
        """
        cfg = self.tray.cfg
        if not cfg.get("agentmemory_enabled", True):
            self._am_stats = None
            self._am_error = ""
            self._am_compression = None
            self.agentmemory_lbl.setVisible(False)
            self.agentmemory_toggle.setVisible(False)
            self.agentmemory_header.setVisible(False)
            return
        self.agentmemory_header.setVisible(True)

        if self._am_worker is not None and self._am_worker.isRunning():
            return  # a previous read is still going; do not pile up requests

        if not force and self._is_cached():
            self._render_agentmemory()
            return

        worker = AgentmemoryWorker(dict(cfg))
        worker.done.connect(self._on_agentmemory_done)
        self._am_worker = worker
        worker.start()
        self._bg_workers.append(worker)
        self._bg_workers = [w for w in self._bg_workers if w.isRunning()]

        if self._am_stats is None and not self._am_error:
            self.agentmemory_lbl.setText("Checking the agentmemory queue...")
            self.agentmemory_lbl.setVisible(True)

    def _is_cached(self):
        if self._am_fetched_at is None:
            return False
        try:
            ttl = float(self.tray.cfg.get("agentmemory_refresh_seconds", 15))
        except (TypeError, ValueError):
            ttl = 15.0
        return (time.monotonic() - self._am_fetched_at) < max(2.0, ttl)

    def _on_agentmemory_done(self, stats, compression_enabled, error):
        self._am_worker = None
        self._am_fetched_at = time.monotonic()
        if stats is None:
            self._am_stats = None
            self._am_error = self._one_line(error) or "agentmemory did not respond"
            self._am_compression = None
        else:
            self._am_stats = stats
            self._am_error = ""
            if not self._am_toggle_busy:
                self._am_compression = (
                    compression_enabled if isinstance(compression_enabled, bool) else None
                )
        self._render_agentmemory()

    @staticmethod
    def _one_line(text, limit=140):
        """Collapses a failure into a single readable line for the panel."""
        flat = " ".join(str(text or "").split())
        return flat[:limit] + "..." if len(flat) > limit else flat

    def _render_agentmemory(self):
        if self._am_error:
            self.agentmemory_lbl.setText("Agentmemory unavailable\n" + self._am_error)
            self.agentmemory_lbl.setStyleSheet(
                "color: palette(mid); font-size: 90%; background: rgba(224,160,48,0.12); border-radius: 4px; padding: 3px 5px;"
            )
            self.agentmemory_lbl.setVisible(True)
            self.agentmemory_toggle.setVisible(False)
            return
        stats = self._am_stats
        if stats is None:
            self.agentmemory_lbl.setVisible(False)
            self.agentmemory_header.setVisible(False)
            self.agentmemory_toggle.setVisible(False)
            return

        self.agentmemory_lbl.setText("\n".join(summary_lines(stats)))
        # Same palette as the model dots: amber waiting, red failed, green quiet.
        if stats.failed:
            color = "#e05050"
        elif stats.pending:
            color = "#e0a030"
        else:
            color = "#3fb950"
        self.agentmemory_lbl.setStyleSheet(f"color: {color}; font-size: 90%;")
        self.agentmemory_lbl.setVisible(True)
        self._render_compression_toggle()

    def _render_compression_toggle(self):
        known = isinstance(self._am_compression, bool)
        self.agentmemory_toggle.setVisible(known)
        if not known:
            return
        if not self._am_toggle_busy:
            self.agentmemory_toggle.setChecked(self._am_compression)
        self.agentmemory_toggle.setEnabled(not self._am_toggle_busy)

    def _on_compression_toggled(self, checked):
        if self._am_compression is None or self._am_toggle_busy:
            # Stale or doubled click: put the box back to the state we know.
            if isinstance(self._am_compression, bool) and not self._am_toggle_busy:
                self.agentmemory_toggle.setChecked(self._am_compression)
            return
        self._am_toggle_busy = True
        self._render_compression_toggle()

        worker = CompressionToggleWorker(dict(self.tray.cfg), bool(checked))
        worker.done.connect(self._on_compression_toggle_done)
        self._am_toggle_worker = worker
        worker.start()
        self._bg_workers.append(worker)
        self._bg_workers = [w for w in self._bg_workers if w.isRunning()]

    def _on_compression_toggle_done(self, ok, enabled, error):
        self._am_toggle_worker = None
        self._am_toggle_busy = False
        if ok:
            self._am_compression = enabled if isinstance(enabled, bool) else None
        else:
            message = self._one_line(error) or "agentmemory did not confirm the change"
            self.tray.notify_error(f"Could not switch LLM compression: {message}")
        self._render_agentmemory()
        if ok:
            # Pausing wakes up or freezes the queue immediately: drop the cache.
            self.refresh_agentmemory(force=True)

    def _update_memory_label(self, running):
        total, vram, count = memory_summary(running)
        if not count:
            self.memory_lbl.setVisible(False)
            return
        model_word = "model" if count == 1 else "models"
        text = f"{count} {model_word} in memory · {human_size(total)}"
        if vram:
            text += f" ({human_size(vram)} on GPU)"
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
            empty = QLabel("No models installed yet.")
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
            done_lbl = QLabel("You already have the whole suggested catalog installed.")
            done_lbl.setStyleSheet("color: palette(mid);")
            self.catalog_layout.addWidget(done_lbl)
            return

        for tag, hint in pending:
            row = CatalogRow(tag, hint, busy)
            row.download_clicked.connect(self._start_pull)
            self.catalog_layout.addWidget(row)

    # -- actions -------------------------------------------------------------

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
            "Delete model",
            f"Delete '{name}' from disk? This action cannot be undone.",
        )
        if resp != QMessageBox.StandardButton.Yes:
            return
        self._run_bg(lambda: self.tray.client.delete_model(name), on_done=self.refresh)

    def _start_pull(self, tag):
        if self.pull_worker is not None:
            self._modal(QMessageBox.information, "Ollama Toolbox", "A download is already in progress.")
            return
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self.progress_lbl.setVisible(True)
        self.progress_lbl.setText(f"Starting download of {tag}...")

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
        self.progress_lbl.setText("Cancelling download...")

    def _on_pull_progress(self, evt):
        status = evt.get("status", "")
        total = evt.get("total", 0)
        completed = evt.get("completed", 0)
        if total:
            # The bar is measured in percentage, not bytes: QProgressBar uses
            # 32-bit integers and the size of any model over ~2.1 GB overflows
            # the range, which left the bar jumping or stuck.
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(completed / total * 100))
            self.progress_lbl.setText(
                f"{status} · {human_size(completed)} of {human_size(total)}"
            )
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_lbl.setText(status)

    def _on_pull_done(self, tag, ok, cancelled, err):
        # `done` is emitted from inside run(), so the QThread hasn't fully
        # finished yet. It is moved into the discarded list instead of dropping
        # the last reference here: PyQt6 does not tolerate a live QThread being
        # garbage-collected.
        if self.pull_worker is not None:
            self._bg_workers.append(self.pull_worker)
            self._bg_workers = [w for w in self._bg_workers if w.isRunning()]
        self.pull_worker = None
        self.progress_bar.setVisible(False)
        self.cancel_btn.setVisible(False)
        self.progress_lbl.setVisible(False)
        # Always notify via system notification and not via dialog: a download
        # can finish with the panel closed, and an orphaned modal in the middle
        # of the screen is worse than a notification that fades on its own.
        if ok:
            self.tray.showMessage("Ollama Toolbox", f"'{tag}' downloaded successfully.")
        elif cancelled:
            self.tray.showMessage("Ollama Toolbox", f"Download of '{tag}' cancelled.")
        else:
            self.tray.notify_error(f"Could not download '{tag}':\n{err}")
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
            # The URL, the token or the interval may have just changed: the
            # cached view is stale, drop it and read again right away.
            self._am_stats = None
            self._am_error = ""
            self._am_fetched_at = None
            self._am_compression = None
            self.refresh()
            self._configure_agentmemory_timer()
            self.refresh_agentmemory(force=True)
