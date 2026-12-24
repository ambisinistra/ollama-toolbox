"""Main tray menu tests for the Agentmemory compression section.

Like the panel tests, these need PyQt6 and a display, so they run offscreen and
skip on hosts without PyQt6. The worker is replaced, nothing touches the network.
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets", reason="PyQt6 is not installed")

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtGui import QAction  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from ollama_toolbox import app as app_module  # noqa: E402
from ollama_toolbox import panel as panel_module  # noqa: E402
from ollama_toolbox.agentmemory import AgentmemoryError, QueueStats, parse_timestamp  # noqa: E402
from ollama_toolbox.config import DEFAULTS  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class SyncWorker(QObject):
    """Stands in for AgentmemoryWorker and answers before start() returns."""

    done = pyqtSignal(object, object, str)

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    def start(self):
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


class MenuHarness:
    """The menu-facing part of OllamaToolbox, without a tray/display server."""

    _on_menu_show = app_module.OllamaToolbox._on_menu_show
    _am_cache_fresh = app_module.OllamaToolbox._am_cache_fresh
    _refresh_agentmemory = app_module.OllamaToolbox._refresh_agentmemory
    _on_agentmemory_done = app_module.OllamaToolbox._on_agentmemory_done
    _render_agentmemory_menu = app_module.OllamaToolbox._render_agentmemory_menu
    _on_compression_action = app_module.OllamaToolbox._on_compression_action
    _on_compression_toggle_done = app_module.OllamaToolbox._on_compression_toggle_done

    def __init__(self, **cfg):
        self.cfg = dict(DEFAULTS, **cfg)
        self._am_stats = None
        self._am_error = ""
        self._am_fetched_at = None
        self._am_worker = None
        self._am_workers = []
        self._am_compression = None
        self._am_toggle_busy = False
        self._am_toggle_worker = None
        self._am_toggle_workers = []
        self.messages = []
        self.agentmemory_header_action = QAction("Agentmemory compression")
        self.agentmemory_separator = QAction()
        self.agentmemory_actions = [QAction("") for _ in range(4)]
        self.agentmemory_compression_action = QAction("LLM compression")
        self.agentmemory_compression_action.setCheckable(True)

    def visible_lines(self):
        return [a.text() for a in self.agentmemory_actions if not a.isHidden()]

    def notify_error(self, message):
        self.messages.append(message)


@pytest.fixture(autouse=True)
def compression_flag(monkeypatch):
    """Every refresh sees compression as on unless a test says otherwise."""
    monkeypatch.setattr(panel_module, "fetch_compression_enabled", lambda cfg: True)


@pytest.fixture
def workers(monkeypatch):
    built = []

    def build(cfg):
        worker = SyncWorker(cfg)
        built.append(worker)
        return worker

    monkeypatch.setattr(app_module, "AgentmemoryWorker", build)
    return built


class TestAgentmemoryInMainMenu:
    def test_the_section_is_filled_from_the_fetch(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(
            panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=12, failed=4, completed=11)
        )
        harness = MenuHarness()
        harness._on_menu_show()
        assert len(workers) == 1
        assert harness.visible_lines()[0] == "In queue 12 · Failed 4 · Completed 11"
        assert harness.agentmemory_header_action.isHidden() is False
        assert harness.agentmemory_separator.isHidden() is False

    def test_the_same_summary_lines_as_the_panel_are_rendered(self, qapp, workers, monkeypatch):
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
        harness = MenuHarness()
        harness._on_menu_show()
        lines = "\n".join(harness.visible_lines())
        assert "In queue 7 (2 running) · Failed 3 · Completed 42" in lines
        assert "Failed: timeout 2 · parse_failed 1" in lines
        assert "Ollama service start" in lines

    def test_disabled_setting_hides_the_section_and_never_asks(self, qapp, workers, monkeypatch):
        called = []
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: called.append(1))
        harness = MenuHarness(agentmemory_enabled=False)
        harness._on_menu_show()
        assert harness.visible_lines() == []
        assert harness.agentmemory_header_action.isHidden()
        assert harness.agentmemory_separator.isHidden()
        assert harness.agentmemory_compression_action.isHidden()
        assert called == [] and workers == []

    def test_an_unreachable_server_degrades_to_one_line(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ConnectionError("line one\n   line two")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        harness = MenuHarness()
        harness._on_menu_show()
        lines = harness.visible_lines()
        assert lines[0] == "Agentmemory unavailable"
        assert lines[1] == "line one line two"

    def test_a_fresh_result_is_served_from_cache_on_reopen(self, qapp, workers, monkeypatch):
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats(pending=1))
        harness = MenuHarness(agentmemory_refresh_seconds=600)
        harness._on_menu_show()
        assert len(workers) == 1
        harness._on_menu_show()
        assert len(workers) == 1


class TestCompressionToggleInMainMenu:
    def fake_server(self, monkeypatch, enabled=True):
        state = {"enabled": enabled, "sets": []}
        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats())
        monkeypatch.setattr(panel_module, "fetch_compression_enabled", lambda cfg: state["enabled"])

        def apply(cfg, wanted):
            state["sets"].append(wanted)
            state["enabled"] = wanted
            return wanted

        monkeypatch.setattr(panel_module, "set_compression_enabled", apply)
        monkeypatch.setattr(app_module, "CompressionToggleWorker", SyncToggleWorker)
        return state

    def test_the_action_reflects_the_flag_state(self, qapp, workers, monkeypatch):
        state = self.fake_server(monkeypatch, enabled=True)
        harness = MenuHarness()
        harness._on_menu_show()
        action = harness.agentmemory_compression_action
        assert action.isHidden() is False
        assert action.isEnabled() is True
        assert action.isChecked() is True

        state["enabled"] = False
        harness._am_fetched_at = None
        harness._on_menu_show()
        assert action.isChecked() is False

    def test_the_action_is_disabled_when_the_state_is_unknown(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ValueError("no flag")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", lambda cfg: QueueStats())
        monkeypatch.setattr(panel_module, "fetch_compression_enabled", boom)
        harness = MenuHarness()
        harness._on_menu_show()
        action = harness.agentmemory_compression_action
        assert action.isHidden() is False
        assert action.isEnabled() is False

    def test_the_action_is_disabled_when_agentmemory_is_unavailable(self, qapp, workers, monkeypatch):
        def boom(cfg):
            raise ConnectionError("agentmemory is not reachable")

        monkeypatch.setattr(panel_module, "fetch_queue_stats", boom)
        harness = MenuHarness()
        harness._on_menu_show()
        assert harness.agentmemory_compression_action.isEnabled() is False

    def test_triggering_the_action_switches_compression_and_re_reads(self, qapp, workers, monkeypatch):
        state = self.fake_server(monkeypatch, enabled=True)
        harness = MenuHarness()
        harness._on_menu_show()
        assert len(workers) == 1

        harness.agentmemory_compression_action.trigger()

        assert state["sets"] == [False]
        assert harness._am_compression is False
        assert harness.agentmemory_compression_action.isChecked() is False
        assert len(workers) == 2  # queue re-read after the switch

    def test_the_action_is_blocked_while_the_request_is_in_flight(self, qapp, workers, monkeypatch):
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
                pass

            def isRunning(self):
                return True

        monkeypatch.setattr(app_module, "CompressionToggleWorker", BusyToggle)
        harness = MenuHarness()
        harness._on_menu_show()
        harness.agentmemory_compression_action.trigger()

        assert len(started) == 1
        assert harness.agentmemory_compression_action.isEnabled() is False
        harness.agentmemory_compression_action.trigger()
        assert len(started) == 1

        state["enabled"] = False
        started[0].done.emit(True, False, "")
        assert harness.agentmemory_compression_action.isEnabled() is True
        assert harness.agentmemory_compression_action.isChecked() is False

    def test_a_failure_restores_the_action_and_warns(self, qapp, workers, monkeypatch):
        self.fake_server(monkeypatch, enabled=True)

        def boom(cfg, enabled):
            raise AgentmemoryError("agentmemory replied HTTP 500")

        monkeypatch.setattr(panel_module, "set_compression_enabled", boom)
        harness = MenuHarness()
        harness._on_menu_show()
        harness.agentmemory_compression_action.trigger()

        assert harness._am_compression is True
        assert harness.agentmemory_compression_action.isChecked() is True
        assert harness.agentmemory_compression_action.isEnabled() is True
        assert any("HTTP 500" in message for message in harness.messages)
