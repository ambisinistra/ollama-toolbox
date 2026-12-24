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
from ollama_toolbox.agentmemory import AgentmemoryError, QueueStats, parse_timestamp  # noqa: E402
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

    done = pyqtSignal(object, object, str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.started = 0

    def start(self):
        self.started += 1
        try:
            stats = panel_module.fetch_queue_stats(self.cfg)
        except Exception as exc:  # noqa: BLE001 - mirrors the real worker
            self.done.emit(None, None, str(exc))
            return
        try:
            enabled = panel_module.fetch_compression_enabled(self.cfg)
        except Exception:  # noqa: BLE001 - mirrors the real worker
            enabled = None
        self.done.emit(stats, enabled, "")

    def isRunning(self):
        return False


class SyncToggleWorker(QObject):
    """Stands in for CompressionToggleWorker and answers synchronously."""

    done = pyqtSignal(bool, object, str)

    def __init__(self, cfg, enabled):
        super().__init__()
        self.cfg = cfg
        self.enabled = enabled

    def start(self):
        try:
            state = panel_module.set_compression_enabled(self.cfg, self.enabled)
            self.done.emit(True, state, "")
        except Exception as exc:  # noqa: BLE001 - mirrors the real worker
            self.done.emit(False, None, str(exc))

    def isRunning(self):
        return False


@pytest.fixture(autouse=True)
def compression_flag(monkeypatch):
    """Every refresh sees compression as on unless a test says otherwise."""
    monkeypatch.setattr(panel_module, "fetch_compression_enabled", lambda cfg: True)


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
        worker.done.connect(lambda s, e, err: received.append((s, e, err)))
        worker.run()  # run() directly: no thread, so the result is immediate
        assert received == [(stats, True, "")]

    def test_a_flag_failure_leaves_the_counts_and_the_toggle_unknown(self, qapp, monkeypatch):
        stats = QueueStats(pending=3)

        def boom(cfg):
            raise ValueError("no flag")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: stats)
        monkeypatch.setattr(panel_module, "fetch_compression_enabled", boom)
        received = []
        worker = panel_module.AgentmemoryWorker(dict(DEFAULTS))
        worker.done.connect(lambda s, e, err: received.append((s, e, err)))
        worker.run()
        assert received == [(stats, None, "")]

    def test_the_real_worker_turns_any_failure_into_a_message(self, qapp, monkeypatch):
        def boom(cfg):
            raise ValueError("no token")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        received = []
        worker = panel_module.AgentmemoryWorker(dict(DEFAULTS))
        worker.done.connect(lambda s, e, err: received.append((s, e, err)))
        worker.run()
        assert received == [(None, None, "no token")]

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
                    self.done.emit(QueueStats(), True, "")

            return Once(cfg)

        monkeypatch.setattr(panel_module, "AgentmemoryWorker", build)
        tray_panel = panel_module.TrayPanel(FakeTray(model="original:7b"))
        tray_panel.refresh_agentmemory()

        assert seen["cfg"]["model"] == "original:7b"
        seen["cfg"]["model"] = "mutated-inside-thread"
        assert tray_panel.tray.cfg["model"] == "original:7b"


class TestCompressionToggleWorker:
    def test_it_reports_the_confirmed_state(self, qapp, monkeypatch):
        monkeypatch.setattr(panel_module, "set_compression_enabled", lambda cfg, enabled: False)
        received = []
        worker = panel_module.CompressionToggleWorker(dict(DEFAULTS), True)
        worker.done.connect(lambda ok, state, err: received.append((ok, state, err)))
        worker.run()
        assert received == [(True, False, "")]

    def test_it_reports_failures_as_messages(self, qapp, monkeypatch):
        def boom(cfg, enabled):
            raise ValueError("agentmemory replied HTTP 500")

        monkeypatch.setattr(panel_module, "set_compression_enabled", boom)
        received = []
        worker = panel_module.CompressionToggleWorker(dict(DEFAULTS), False)
        worker.done.connect(lambda ok, state, err: received.append((ok, state, err)))
        worker.run()
        assert received == [(False, None, "agentmemory replied HTTP 500")]


class TestCompressionToggleInPanel:
    def panel(self, qapp, **cfg):
        return panel_module.TrayPanel(FakeTray(**cfg))

    def fake_server(self, monkeypatch, enabled=True):
        state = {"enabled": enabled, "sets": []}
        monkeypatch.setattr(panel_module, "fetch_compression_enabled", lambda cfg: state["enabled"])
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats())

        def apply(cfg, wanted):
            state["sets"].append(wanted)
            state["enabled"] = wanted
            return wanted

        monkeypatch.setattr(panel_module, "set_compression_enabled", apply)
        monkeypatch.setattr(panel_module, "CompressionToggleWorker", SyncToggleWorker)
        return state

    def test_the_checkbox_reflects_the_flag_state(self, qapp, workers, monkeypatch):
        state = self.fake_server(monkeypatch, enabled=True)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_toggle.isHidden() is False
        assert tray_panel.agentmemory_toggle.isChecked() is True

        state["enabled"] = False
        tray_panel.refresh_agentmemory(force=True)
        assert tray_panel.agentmemory_toggle.isChecked() is False

    def test_the_checkbox_is_hidden_when_agentmemory_is_disabled(self, qapp, workers):
        tray_panel = self.panel(qapp, agentmemory_enabled=False)
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_toggle.isHidden()

    def test_the_checkbox_is_hidden_when_agentmemory_is_unavailable(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ConnectionError("agentmemory is not reachable")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_toggle.isHidden()

    def test_an_unknown_flag_hides_only_the_toggle(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ValueError("no flag")

        monkeypatch.setattr(panel_module, "fetch_compression_enabled", boom)
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=2))
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert tray_panel.agentmemory_toggle.isHidden()
        assert tray_panel.agentmemory_lbl.isHidden() is False

    def test_clicking_the_checkbox_switches_compression_and_refreshes_the_queue(
        self, qapp, workers, monkeypatch
    ):
        state = self.fake_server(monkeypatch, enabled=True)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        assert len(workers) == 1

        tray_panel.agentmemory_toggle.click()

        assert state["sets"] == [False]
        assert state["enabled"] is False
        assert tray_panel.agentmemory_toggle.isChecked() is False
        assert tray_panel.agentmemory_toggle.isEnabled() is True
        assert len(workers) == 2  # the queue was re-read right away
        assert tray_panel._am_compression is False

    def test_the_checkbox_is_blocked_while_the_request_is_in_flight(self, qapp, workers, monkeypatch):
        state = self.fake_server(monkeypatch, enabled=True)
        started = []

        class BusyToggle(QObject):
            done = pyqtSignal(bool, object, str)

            def __init__(self, cfg, enabled):
                super().__init__()
                self.cfg = cfg
                self.enabled = enabled
                started.append(self)

            def start(self):
                pass  # answers later

            def isRunning(self):
                return True

        monkeypatch.setattr(panel_module, "CompressionToggleWorker", BusyToggle)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        tray_panel.agentmemory_toggle.click()

        assert len(started) == 1
        assert tray_panel.agentmemory_toggle.isEnabled() is False
        tray_panel.agentmemory_toggle.click()  # disabled: must not start a second request
        assert len(started) == 1

        state["enabled"] = False
        started[0].done.emit(True, False, "")
        assert tray_panel.agentmemory_toggle.isEnabled() is True
        assert tray_panel.agentmemory_toggle.isChecked() is False

    def test_a_failure_restores_the_checkbox_and_warns_without_breaking_the_panel(
        self, qapp, workers, monkeypatch
    ):
        self.fake_server(monkeypatch, enabled=True)

        def boom(cfg, enabled):
            raise AgentmemoryError("agentmemory replied HTTP 500")

        monkeypatch.setattr(panel_module, "set_compression_enabled", boom)
        tray_panel = self.panel(qapp)
        tray_panel.refresh_agentmemory()
        tray_panel.agentmemory_toggle.click()

        assert tray_panel._am_compression is True
        assert tray_panel.agentmemory_toggle.isChecked() is True
        assert tray_panel.agentmemory_toggle.isEnabled() is True
        warnings = [m[0] for m in tray_panel.tray.messages]
        assert any("HTTP 500" in message for message in warnings)
        assert "Agentmemory unavailable" not in tray_panel.agentmemory_lbl.text()
        assert tray_panel.toggle_btn.isEnabled()
