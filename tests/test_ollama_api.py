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
    def test_se_quita_la_barra_final(self):
        assert OllamaClient("http://x:1234/").host == "http://x:1234"


class TestIsReachable:
    def test_true_si_responde(self, spy):
        spy({"/api/version": FakeResponse({"version": "0.1.0"})})
        assert OllamaClient(HOST).is_reachable() is True

    def test_false_si_la_conexion_falla(self, spy):
        spy({"/api/version": urllib.error.URLError("sin conexión")})
        assert OllamaClient(HOST).is_reachable() is False


class TestListados:
    def test_installed_models_devuelve_solo_nombres(self, spy):
        spy({"/api/tags": FakeResponse({"models": [{"name": "a:7b"}, {"name": "b:1b"}]})})
        assert OllamaClient(HOST).installed_models() == ["a:7b", "b:1b"]

    def test_installed_models_detailed_conserva_los_campos(self, spy):
        spy({"/api/tags": FakeResponse({"models": [{"name": "a:7b", "size": 42}]})})
        assert OllamaClient(HOST).installed_models_detailed() == [{"name": "a:7b", "size": 42}]

    def test_running_models_lista_vacia_si_el_servidor_no_esta(self, spy):
        spy({"/api/ps": urllib.error.URLError("caído")})
        assert OllamaClient(HOST).running_models() == []

    def test_listados_toleran_json_corrupto(self, spy):
        # Un proxy o un servidor a medio arrancar puede devolver algo que no es JSON.
        spy({"/api/tags": FakeResponse(payload=None)})
        assert OllamaClient(HOST).installed_models() == []


class TestLoadModel:
    def test_keep_alive_por_defecto_es_para_siempre(self, spy):
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).load_model("qwen:7b")
        assert s.last()["body"] == {"model": "qwen:7b", "prompt": "", "keep_alive": -1}

    def test_keep_alive_configurable_se_manda_tal_cual(self, spy):
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).load_model("qwen:7b", keep_alive=300)
        assert s.last()["body"]["keep_alive"] == 300


class TestUnloadModel:
    def test_usa_el_binario_ollama_si_esta_disponible(self, monkeypatch):
        monkeypatch.setattr(ollama_api.shutil, "which", lambda _: "/usr/bin/ollama")
        ejecutado = {}
        monkeypatch.setattr(
            ollama_api.subprocess,
            "run",
            lambda cmd, **kw: ejecutado.setdefault("cmd", cmd),
        )
        OllamaClient(HOST).unload_model("qwen:7b")
        assert ejecutado["cmd"] == ["/usr/bin/ollama", "stop", "qwen:7b"]

    def test_cae_a_la_api_con_keep_alive_cero_si_no_hay_binario(self, monkeypatch, spy):
        monkeypatch.setattr(ollama_api.shutil, "which", lambda _: None)
        s = spy({"/api/generate": FakeResponse({})})
        OllamaClient(HOST).unload_model("qwen:7b")
        assert s.last()["body"]["keep_alive"] == 0


class TestPullModel:
    def _stream(self, *events):
        return FakeResponse(lines=list(events))

    def test_devuelve_true_al_llegar_a_success(self, spy):
        spy({"/api/pull": self._stream({"status": "pulling"}, {"status": "success"})})
        assert OllamaClient(HOST).pull_model("a:7b") is True

    def test_reporta_cada_evento_de_progreso(self, spy):
        spy(
            {
                "/api/pull": self._stream(
                    {"status": "pulling", "completed": 10, "total": 100},
                    {"status": "success"},
                )
            }
        )
        vistos = []
        OllamaClient(HOST).pull_model("a:7b", on_progress=vistos.append)
        assert vistos[0]["completed"] == 10
        assert len(vistos) == 2

    def test_un_evento_de_error_levanta_RuntimeError(self, spy):
        spy({"/api/pull": self._stream({"error": "modelo inexistente"})})
        with pytest.raises(RuntimeError, match="modelo inexistente"):
            OllamaClient(HOST).pull_model("noexiste:1b")

    def test_ignora_lineas_vacias_o_no_json(self, spy):
        spy({"/api/pull": self._stream("", "esto no es json", {"status": "success"})})
        assert OllamaClient(HOST).pull_model("a:7b") is True

    def test_cancelar_corta_y_devuelve_false(self, spy):
        spy(
            {
                "/api/pull": self._stream(
                    {"status": "pulling", "completed": 1, "total": 100},
                    {"status": "pulling", "completed": 2, "total": 100},
                    {"status": "success"},
                )
            }
        )
        vistos = []
        # Se cancela después del primer evento: no debería procesar los siguientes.
        ok = OllamaClient(HOST).pull_model(
            "a:7b",
            on_progress=vistos.append,
            should_cancel=lambda: len(vistos) >= 1,
        )
        assert ok is False
        assert len(vistos) == 1

    def test_sin_success_devuelve_false(self, spy):
        # El stream se cortó solo, sin evento final: no es una descarga completa.
        spy({"/api/pull": self._stream({"status": "pulling"})})
        assert OllamaClient(HOST).pull_model("a:7b") is False


class TestDeleteModel:
    def test_usa_el_metodo_DELETE(self, spy):
        s = spy({"/api/delete": FakeResponse({})})
        OllamaClient(HOST).delete_model("a:7b")
        assert s.last()["method"] == "DELETE"
        assert s.last()["body"] == {"model": "a:7b"}


class TestServiceManager:
    def _capture(self, monkeypatch, returncode=0, stderr=""):
        capturado = {}

        class Result:
            def __init__(self):
                self.returncode = returncode
                self.stderr = stderr

        def fake_run(cmd, **kw):
            capturado["cmd"] = cmd
            return Result()

        monkeypatch.setattr(ollama_api.subprocess, "run", fake_run)
        return capturado

    def test_scope_user_agrega_la_bandera_user(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ServiceManager("ollama.service", "user").start()
        assert cap["cmd"] == ["systemctl", "--user", "start", "ollama.service"]

    def test_scope_system_usa_pkexec(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ServiceManager("ollama.service", "system").stop()
        assert cap["cmd"] == ["pkexec", "systemctl", "stop", "ollama.service"]

    def test_scope_none_no_ejecuta_nada(self, monkeypatch):
        cap = self._capture(monkeypatch)
        ok, msg = ServiceManager("ollama.service", "none").start()
        assert ok is False
        assert "none" in msg
        assert "cmd" not in cap

    def test_is_active_devuelve_none_con_scope_none(self):
        assert ServiceManager("ollama.service", "none").is_active() is None

    def test_start_devuelve_el_stderr_al_fallar(self, monkeypatch):
        self._capture(monkeypatch, returncode=1, stderr="  unit not found  ")
        ok, msg = ServiceManager("ollama.service", "user").start()
        assert ok is False
        assert msg == "unit not found"
