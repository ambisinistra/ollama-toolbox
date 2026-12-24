"""Panel-side tests: they need PyQt6 and a display, so they run offscreen.

The GitHub "tests" job installs no bindings on purpose, which makes these skip
there; the desktop check (or a venv with PyQt6) is what executes them. Nothing
here touches the network: the worker class and the reader function are replaced.
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 is not installed")

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from ollama_toolbox import panel as panel_module  # noqa: E402
from ollama_toolbox.agentmemory import QueueStats, parse_timestamp  # noqa: E402
from ollama_toolbox.config import DEFAULTS  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeTray:
    """Just enough of OllamaToolbox for the panel to read."""

    def __init__(self, **over):
        self.cfg = dict(DEFAULTS, **over)
        self.state = "idle"
        self.messages = []

    def showMessage(self, *args, **kwargs):
        self.messages.append(args)

    def notify_error(self, message):
        self.messages.append((message,))

    def reload_config(self):
        pass


class SyncWorker(QObject):
    """Stands in for AgentmemoryWorker and answers before start() returns."""

    done = pyqtSignal(object, str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.started = 0

    def start(self):
        self.started += 1
        try:
            self.done.emit(panel_module.fetch_queue_stats(self.cfg), "")
        except Exception as exc:  # noqa: BLE001 - mirrors the real worker
            self.done.emit(None, str(exc))

    def isRunning(self):
        return False


@pytest.fixture
def workers(monkeypatch):
    """Routes every panel refresh through a recording, synchronous worker."""
    built = []

    def build(cfg):
        worker = SyncWorker(cfg)
        built.append(worker)
        return worker

    monkeypatch.setattr(panel_module, "AgentmemoryWorker", build)
    return built


class TestAgentmemorySection:
    def panel(self, qapp, **cfg):
        return panel_module.TrayPanel(FakeTray(**cfg))

    def test_the_section_exists_in_the_panel(self, qapp):
        tray_panel = self.panel(qapp)
        assert tray_panel.agentmemory_lbl is not None

    def test_disabled_setting_hides_it_without_asking_anything(self, qapp, workers, monkeypatch):
        tray_panel = self.panel(qapp, agentmemory_enabled=False)
        called = []
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: called.append(1))
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_lbl.isHidden()
        # The heading goes too: an empty "Agentmemory compression" title with
        # nothing under it reads like a broken section.
        assert tray_panel.agentmemory_header.isHidden()
        assert called == [] and workers == []

    def test_the_heading_shares_the_visibility_of_its_data(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=1))
        tray_panel = self.panel(qapp)
        assert tray_panel.agentmemory_header.isHidden()  # nothing read yet
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_header.isHidden() is False

    def test_an_empty_queue_stays_visible_as_zero(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats())
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_lbl.isHidden() is False
        assert "In queue 0 · Failed 0 · Completed 0" in tray_panel.agentmemory_lbl.text()

    def test_results_are_rendered_as_the_summary_lines(self, qapp, workers, monkeypatch):
        stats = QueueStats(
            pending=7,
            failed=3,
            completed=42,
            in_flight=2,
            in_flight_known=True,
            errors={"timeout": 2, "parse_failed": 1},
            cutoff=parse_timestamp("2026-12-24T02:12:24Z"),
            cutoff_source="service",
        )
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: stats)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()

        text = tray_panel.agentmemory_lbl.text()
        assert "In queue 7 (2 running) · Failed 3 · Completed 42" in text
        assert "Failed: timeout 2 · parse_failed 1" in text
        assert "Ollama service start" in text

    def test_an_unreachable_server_degrades_the_label_instead_of_raising(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ConnectionError("agentmemory is not reachable")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()

        assert tray_panel.agentmemory_lbl.text().startswith("Agentmemory unavailable")
        assert "not reachable" in tray_panel.agentmemory_lbl.text()
        # The rest of the panel keeps working: nothing else was touched.
        assert tray_panel.toggle_btn.isEnabled()

    def test_the_failure_text_is_flattened_to_one_line(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise RuntimeError("line one\n   line two\tand more")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert "\n" not in tray_panel.agentmemory_lbl.text().split("Agentmemory unavailable", 1)[1].strip()

    def test_a_pending_queue_tints_the_label_and_failures_tint_it_red(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=2))
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert "#e0a030" in tray_panel.agentmemory_lbl.styleSheet()

        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(failed=1))
        tray_panel.refresh_agentmemory(force=True)
        assert "#e05050" in tray_panel.agentmemory_lbl.styleSheet()

        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats())
        tray_panel.refresh_agentmemory(force=True)
        assert "#3fb950" in tray_panel.agentmemory_lbl.styleSheet()

    def test_a_second_refresh_while_one_is_running_is_ignored(self, qapp, monkeypatch):
        tray_panel = self.panel(qapp)
        started = []

        class Busy(QObject):
            done = pyqtSignal(object, str)

            def __init__(self, cfg):
                super().__init__()
                started.append(self)

            def start(self):
                pass  # answers later, unlike SyncWorker

            def isRunning(self):
                return True

        monkeypatch.setattr(panel_module, "AgentmemoryWorker", Busy)
        tray_panel.refresh_agentmemory()
        tray_panel.refresh_agentmemory()
        assert len(started) == 1

    def test_a_fresh_result_is_served_from_cache_without_a_new_request(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=1))
        tray_panel = self.panel(qapp, agentmemory_refresh_seconds=600)
        tray_panel.refresh_agentmemory()
        assert len(workers) == 1
        tray_panel.refresh_agentmemory()
        assert len(workers) == 1  # cache still valid
        tray_panel.refresh_agentmemory(force=True)
        assert len(workers) == 2  # a real change overrides it

    def test_the_refresh_timer_follows_the_configured_interval(self, qapp):
        tray_panel = self.panel(qapp, agentmemory_refresh_seconds=45)
        tray_panel._configure_agentmemory_timer()
        assert tray_panel.agentmemory_timer.interval() == 45000

    def test_a_nonsense_interval_falls_back_instead_of_crashing(self, qapp):
        tray_panel = self.panel(qapp, agentmemory_refresh_seconds="soon")
        tray_panel._configure_agentmemory_timer()
        assert tray_panel.agentmemory_timer.interval() == 15000


class TestAgentmemoryWorker:
    def test_the_real_worker_reports_stats_on_success(self, qapp, monkeypatch):
        stats = QueueStats(pending=3)
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: stats)
        received = []
        worker = panel_module.AgentmemoryWorker(dict(DEFAULTS))
        worker.done.connect(lambda s, e: received.append((s, e)))
        worker.run()  # run() directly: no thread, so the result is immediate
        assert received == [(stats, "")]

    def test_the_real_worker_turns_any_failure_into_a_message(self, qapp, monkeypatch):
        def boom(cfg):
            raise ValueError("no token")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        received = []
        worker = panel_module.AgentmemoryWorker(dict(DEFAULTS))
        worker.done.connect(lambda s, e: received.append((s, e)))
        worker.run()
        assert received == [(None, "no token")]

    def test_it_is_handed_a_copy_of_the_configuration(self, qapp, monkeypatch):
        # The thread must not see (or cause) changes to the live config.
        seen = {}

        def capture(cfg):
            seen["cfg"] = cfg
            return QueueStats()

        def build(cfg):
            class Once(SyncWorker):
                def start(self):
                    capture(self.cfg)
                    self.done.emit(QueueStats(), "")

            return Once(cfg)

        monkeypatch.setattr(panel_module, "AgentmemoryWorker", build)
        tray_panel = panel_module.TrayPanel(FakeTray(model="original:7b"))
        tray_panel.refresh_agentmemory()

        assert seen["cfg"]["model"] == "original:7b"
        seen["cfg"]["model"] = "mutated-inside-thread"
        assert tray_panel.tray.cfg["model"] == "original:7b"
