import json
import shutil
import subprocess
import urllib.error
import urllib.request


class OllamaClient:
    """Minimal client for Ollama's local HTTP API (no external dependencies)."""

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
        """Same as installed_models but with raw size/modified_at/etc. from /api/tags."""
        try:
            data = self._get("/api/tags", timeout=5)
            return data.get("models", [])
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            return []

    def pull_model(self, model, on_progress=None, timeout=3600, should_cancel=None):
        """Downloads a model, reporting each NDJSON progress event via on_progress(dict).

        `should_cancel` is a zero-argument callable checked before each event; if
        it returns True the connection is closed and the call returns. Returns True
        if the download completed fully, False if it was cancelled.

        Note: cancellation is handled between stream lines, so it depends on Ollama
        continuing to emit progress events (it does so several times per second
        while downloading). If the server stops responding, `timeout` decides.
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
        """Preloads the model into memory.

        `keep_alive` in seconds; -1 keeps it loaded indefinitely (this app's
        historical default) and 0 unloads it as soon as it finishes.
        """
        self._post(
            "/api/generate",
            {"model": model, "prompt": "", "keep_alive": keep_alive},
            timeout=180,
        )

    def unload_model(self, model):
        """Unloads the model from memory (equivalent to `ollama stop`)."""
        ollama_bin = shutil.which("ollama")
        if ollama_bin:
            subprocess.run([ollama_bin, "stop", model], capture_output=True, text=True, timeout=30)
            return
        self._post("/api/generate", {"model": model, "prompt": "", "keep_alive": 0}, timeout=30)


class ServiceManager:
    """Controls the Ollama service via systemd, if configured to do so."""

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
            return False, "service_scope is set to 'none': no service configured."
        try:
            r = self._systemctl("start", self.service_name)
            return r.returncode == 0, r.stderr.strip()
        except (subprocess.SubprocessError, OSError) as e:
            return False, str(e)

    def stop(self):
        if self.scope == "none":
            return False, "service_scope is set to 'none': no service configured."
        try:
            r = self._systemctl("stop", self.service_name)
            return r.returncode == 0, r.stderr.strip()
        except (subprocess.SubprocessError, OSError) as e:
            return False, str(e)
