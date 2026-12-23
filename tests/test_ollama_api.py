import urllib.error

import pytest

from conftest import FakeResponse, UrlopenSpy
from ollama_toolbox import ollama_api
from ollama_toolbox.ollama_api import OllamaClient, ServiceManager

HOST = "http://127.0.0.1:11434"


@pytest.fixture
def spy(monkeypatch):
    def _install(responses):
        s = UrlopenSpy(responses)
        monkeypatch.setattr(ollama_api.urllib.request, "urlopen", s)
        return s

    return _install


class TestHostNormalization:
    def test_trailing_slash_is_stripped(self):
        assert OllamaClient("http://x:1234/").host == "http://x:1234"


class TestIsReachable:
    def test_true_when_it_responds(self, spy):
        spy({"/api/version": FakeResponse({"version": "0.1.0"})})
        assert OllamaClient(HOST).is_reachable() is True

    def test_false_when_connection_fails(self, spy):
        spy({"/api/version": urllib.error.URLError("no connection")})
        assert OllamaClient(HOST).is_reachable() is False


class TestListings:
    def test_installed_models_returns_only_names(self, spy):
        spy({"/api/tags": FakeResponse({"models": [{"name": "a:7b"}, {"name": "b:1b"}]})})
        assert OllamaClient(HOST).installed_models() == ["a:7b", "b:1b"]

    def test_installed_models_detailed_keeps_the_fields(self, spy):
        spy({"/api/tags": FakeResponse({"models": [{"name": "a:7b", "size": 42}]})})
        assert OllamaClient(HOST).installed_models_detailed() == [{"name": "a:7b", "size": 42}]

    def test_running_models_returns_empty_list_if_server_is_down(self, spy):
        spy({"/api/ps": urllib.error.URLError("down")})
        assert OllamaClient(HOST).running_models() == []

    def test_listings_tolerate_corrupt_json(self, spy):
        # A proxy or a half-started server may return something that is not JSON.
        spy({"/api/tags": FakeResponse(payload=None)})
        assert OllamaClient(HOST).installed_models() == []


class TestLoadModel:
    def test_default_keep_alive_is_forever(self, spy):
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).load_model("qwen:7b")
        assert s.last()["body"] == {"model": "qwen:7b", "prompt": "", "keep_alive": -1}

    def test_configurable_keep_alive_is_sent_as_is(self, spy):
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).load_model("qwen:7b", keep_alive=300)
        assert s.last()["body"]["keep_alive"] == 300


class TestUnloadModel:
    def test_uses_ollama_binary_if_available(self, monkeypatch):
        monkeypatch.setattr(ollama_api.shutil, "which", lambda _: "/usr/bin/ollama")
        executed = {}
        monkeypatch.setattr(
            ollama_api.subprocess,
            "run",
            lambda cmd, **kw: executed.setdefault("cmd", cmd),
        )
        OllamaClient(HOST).unload_model("qwen:7b")
        assert executed["cmd"] == ["/usr/bin/ollama", "stop", "qwen:7b"]

    def test_falls_back_to_api_with_keep_alive_zero_if_no_binary(self, monkeypatch, spy):
        monkeypatch.setattr(ollama_api.shutil, "which", lambda _: None)
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).unload_model("qwen:7b")
        assert s.last()["body"]["keep_alive"] == 0


class TestPullModel:
    def _stream(self, *events):
        return FakeResponse(lines=list(events))

    def test_returns_true_when_success_arrives(self, spy):
        spy({"/api/pull": self._stream({"status": "pulling"}, {"status": "success"})})
        assert OllamaClient(HOST).pull_model("a:7b") is True

    def test_reports_every_progress_event(self, spy):
        spy(
            {
                "/api/pull": self._stream(
                    {"status": "pulling", "completed": 10, "total": 100},
                    {"status": "success"},
                )
            }
        )
        seen = []
        OllamaClient(HOST).pull_model("a:7b", on_progress=seen.append)
        assert seen[0]["completed"] == 10
        assert len(seen) == 2

    def test_error_event_raises_RuntimeError(self, spy):
        spy({"/api/pull": self._stream({"error": "model not found"})})
        with pytest.raises(RuntimeError, match="model not found"):
            OllamaClient(HOST).pull_model("missing:1b")

    def test_ignores_empty_or_non_json_lines(self, spy):
        spy({"/api/pull": self._stream("", "this is not json", {"status": "success"})})
        assert OllamaClient(HOST).pull_model("a:7b") is True

    def test_cancelling_stops_and_returns_false(self, spy):
        spy(
            {
                "/api/pull": self._stream(
                    {"status": "pulling", "completed": 1, "total": 100},
                    {"status": "pulling", "completed": 2, "total": 100},
                    {"status": "success"},
                )
            }
        )
        seen = []
        # Cancel after the first event: subsequent ones should not be processed.
        ok = OllamaClient(HOST).pull_model(
            "a:7b",
            on_progress=seen.append,
            should_cancel=lambda: len(seen) >= 1,
        )
        assert ok is False
        assert len(seen) == 1

    def test_returns_false_without_success(self, spy):
        # The stream ended on its own, without a final event: not a full download.
        spy({"/api/pull": self._stream({"status": "pulling"})})
        assert OllamaClient(HOST).pull_model("a:7b") is False


class TestDeleteModel:
    def test_uses_DELETE_method(self, spy):
        s = spy({"/api/delete": FakeResponse({})})
        OllamaClient(HOST).delete_model("a:7b")
        assert s.last()["method"] == "DELETE"
        assert s.last()["body"] == {"model": "a:7b"}


class TestServiceManager:
    def _capture(self, monkeypatch, returncode=0, stderr=""):
        captured = {}

        class Result:
            def __init__(self):
                self.returncode = returncode
                self.stderr = stderr

        def fake_run(cmd, **kw):
            captured["cmd"] = cmd
            return Result()

        monkeypatch.setattr(ollama_api.subprocess, "run", fake_run)
        return captured

    def test_scope_user_adds_the_user_flag(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ServiceManager("ollama.service", "user").start()
        assert cap["cmd"] == ["systemctl", "--user", "start", "ollama.service"]

    def test_scope_system_uses_pkexec(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ServiceManager("ollama.service", "system").stop()
        assert cap["cmd"] == ["pkexec", "systemctl", "stop", "ollama.service"]

    def test_scope_none_runs_nothing(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ok, msg = ServiceManager("ollama.service", "none").start()
        assert ok is False
        assert "none" in msg
        assert "cmd" not in cap

    def test_is_active_returns_none_with_scope_none(self):
        assert ServiceManager("ollama.service", "none").is_active() is None

    def test_start_returns_stderr_on_failure(self, monkeypatch):
        self._capture(monkeypatch, returncode=1, stderr="  unit not found  ")
        ok, msg = ServiceManager("ollama.service", "user").start()
        assert ok is False
        assert msg == "unit not found"
