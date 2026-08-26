import json
import shutil
import subprocess
import urllib.error
import urllib.request


class OllamaClient:
    """Cliente mínimo para la API HTTP local de Ollama (sin dependencias externas)."""

    def __init__(self, host):
        self.host = host.rstrip("/")

    def _get(self, path, timeout=3):
        with urllib.request.urlopen(f"{self.host}{path}", timeout=timeout) as r:
            return json.loads(r.read())

    def _post(self, path, payload, timeout=180):
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            f"{self.host}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()

    def is_reachable(self):
        try:
            self._get("/api/version", timeout=2)
            return True
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def running_models(self):
        try:
            data = self._get("/api/ps", timeout=3)
            return data.get("models", [])
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            return []

    def installed_models(self):
        try:
            data = self._get("/api/tags", timeout=3)
            return [m["name"] for m in data.get("models", [])]
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            return []

    def installed_models_detailed(self):
        """Igual que installed_models pero con size/modified_at/etc. crudos de /api/tags."""
        try:
            data = self._get("/api/tags", timeout=5)
            return data.get("models", [])
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            return []

    def pull_model(self, model, on_progress=None, timeout=3600, should_cancel=None):
        """Descarga un modelo, reportando cada evento de progreso NDJSON vía on_progress(dict).

        `should_cancel` es un callable sin argumentos que se consulta antes de cada
        evento; si devuelve True se corta la conexión y se sale. Devuelve True si la
        descarga terminó completa, False si se canceló.

        Ojo: la cancelación se atiende entre líneas del stream, así que depende de que
        Ollama siga emitiendo eventos de progreso (lo hace varias veces por segundo
        mientras baja). Si el servidor deja de responder, manda el `timeout`.
        """
        req = urllib.request.Request(
            f"{self.host}/api/pull",
            data=json.dumps({"model": model, "stream": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw_line in r:
                if should_cancel and should_cancel():
                    return False
                line = raw_line.decode("utf-8", "ignore").strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "error" in evt:
                    raise RuntimeError(evt["error"])
                if on_progress:
                    on_progress(evt)
                if evt.get("status") == "success":
                    return True
        return False

    def delete_model(self, model):
        req = urllib.request.Request(
            f"{self.host}/api/delete",
            data=json.dumps({"model": model}).encode(),
            headers={"Content-Type": "application/json"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()

    def load_model(self, model, keep_alive=-1):
        """Precarga el modelo en memoria.

        `keep_alive` en segundos; -1 lo mantiene cargado indefinidamente (el default
        histórico de esta app) y 0 lo descarga apenas termina.
        """
        self._post(
            "/api/generate",
            {"model": model, "prompt": "", "keep_alive": keep_alive},
            timeout=180,
        )

    def unload_model(self, model):
        """Descarga el modelo de memoria (equivalente a `ollama stop`)."""
        ollama_bin = shutil.which("ollama")
        if ollama_bin:
            subprocess.run([ollama_bin, "stop", model], capture_output=True, text=True, timeout=30)
            return
        self._post("/api/generate", {"model": model, "prompt": "", "keep_alive": 0}, timeout=30)


class ServiceManager:
    """Controla el servicio de Ollama vía systemd, si está configurado para hacerlo."""

    def __init__(self, service_name, scope):
        self.service_name = service_name
        self.scope = scope  # "user" | "system" | "none"

    def _systemctl(self, *args):
        cmd = []
        if self.scope == "system":
            cmd.append("pkexec")
        cmd.append("systemctl")
        if self.scope == "user":
            cmd.append("--user")
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    def is_active(self):
        if self.scope == "none":
            return None
        try:
            r = self._systemctl("is-active", "--quiet", self.service_name)
            return r.returncode == 0
        except (subprocess.SubprocessError, OSError):
            return None

    def start(self):
        if self.scope == "none":
            return False, "service_scope está en 'none': no hay servicio configurado."
        try:
            r = self._systemctl("start", self.service_name)
            return r.returncode == 0, r.stderr.strip()
        except (subprocess.SubprocessError, OSError) as e:
            return False, str(e)

    def stop(self):
        if self.scope == "none":
            return False, "service_scope está en 'none': no hay servicio configurado."
        try:
            r = self._systemctl("stop", self.service_name)
            return r.returncode == 0, r.stderr.strip()
        except (subprocess.SubprocessError, OSError) as e:
            return False, str(e)
