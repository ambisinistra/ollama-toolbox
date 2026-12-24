import json
import urllib.error
import urllib.parse


class FakeResponse:
    """Stand-in for what urllib.request.urlopen returns.

    Supports both ways the client consumes it: `.read()` for single-piece
    responses and line-by-line iteration of the NDJSON stream from /api/pull.
    """

    def __init__(self, payload=None, lines=None):
        self._body = b"" if payload is None else json.dumps(payload).encode()
        self._lines = lines or []
        self.closed = False

    def read(self):
        return self._body

    def __iter__(self):
        for line in self._lines:
            if isinstance(line, (dict, list)):
                yield (json.dumps(line) + "\n").encode()
            elif isinstance(line, str):
                yield (line + "\n").encode()
            else:
                yield line

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False


class UrlopenSpy:
    """Replaces urlopen and records every request so we can assert on them."""

    def __init__(self, responses):
        # responses: dict {path_substring: FakeResponse or callable or Exception}
        self.responses = responses
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        body = None
        method = "GET"
        if not isinstance(req, str):
            method = req.get_method()
            if req.data:
                body = json.loads(req.data.decode())
        self.calls.append({"url": url, "method": method, "body": body, "timeout": timeout})

        for key, resp in self.responses.items():
            if key in url:
                if isinstance(resp, Exception):
                    raise resp
                if callable(resp):
                    return resp()
                return resp
        raise AssertionError(f"unexpected request to {url}")

    def last(self):
        return self.calls[-1]


class FakeAgentmemory:
    """Stand-in for the agentmemory REST API, used as the client's `opener`.

    Serves the three endpoints the panel reads and paginates the way the real
    server does: a page of `limit` rows plus a `nextCursor` while rows remain, so
    a client that forgets to follow the cursor gets an incomplete count and a
    test can see it.

    sessions:     list of session dicts (only `id` matters)
    observations: {session_id: [observation dicts]}
    compression:  {session_id: [queue item dicts]}
    errors:       {path substring: exception to raise, or payload dict to return}
    """

    MAX_COMPRESSION_LIMIT = 100  # the real endpoint answers 400 above this

    def __init__(
        self,
        sessions=None,
        observations=None,
        compression=None,
        errors=None,
        flags=None,
        compression_enabled=True,
    ):
        self.sessions = sessions or []
        self.observations = observations or {}
        self.compression = compression or {}
        self.errors = errors or {}
        if flags is None:
            flags = [{"key": "AGENTMEMORY_AUTO_COMPRESS", "enabled": bool(compression_enabled)}]
        self.flags = flags
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        parsed = urllib.parse.urlsplit(url)
        params = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        auth = None if isinstance(req, str) else req.get_header("Authorization")
        method = "GET" if isinstance(req, str) else req.get_method()
        body = None
        if not isinstance(req, str) and req.data:
            body = json.loads(req.data.decode("utf-8"))
        self.calls.append(
            {
                "url": url,
                "path": parsed.path,
                "params": params,
                "auth": auth,
                "timeout": timeout,
                "method": method,
                "body": body,
            }
        )

        for fragment, failure in self.errors.items():
            if fragment in parsed.path:
                if isinstance(failure, Exception):
                    raise failure
                return FakeResponse(failure)

        if parsed.path == "/agentmemory/config/flags":
            return FakeResponse({"flags": self.flags})

        if parsed.path == "/agentmemory/compression/enabled":
            if method != "POST":
                raise urllib.error.HTTPError(url, 405, "Method Not Allowed", None, None)
            enabled = body.get("enabled") if isinstance(body, dict) else None
            if not isinstance(enabled, bool):
                raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
            for flag in self.flags:
                if isinstance(flag, dict) and flag.get("key") == "AGENTMEMORY_AUTO_COMPRESS":
                    flag["enabled"] = enabled
            return FakeResponse({"enabled": enabled, "flag": "AGENTMEMORY_AUTO_COMPRESS"})

        if parsed.path == "/agentmemory/sessions":
            return self._page(self.sessions, params, "sessions")
        if parsed.path == "/agentmemory/observations":
            if "sessionId" not in params:
                return FakeResponse({"error": "sessionId is required"})
            return self._page(self.observations.get(params["sessionId"], []), params, "observations")
        if parsed.path == "/agentmemory/compression":
            if int(params.get("limit", 10)) > self.MAX_COMPRESSION_LIMIT:
                raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
            return self._page(self.compression.get(params.get("sessionId"), []), params, "items")
        raise AssertionError(f"unexpected request to {url}")

    def _page(self, rows, params, key):
        limit = max(1, int(params.get("limit", 10)))
        start = int(params["cursor"]) if params.get("cursor") else 0
        chunk = rows[start : start + limit]
        nxt = start + limit if start + limit < len(rows) else None
        return FakeResponse({key: chunk, "total": len(rows), "nextCursor": str(nxt) if nxt else None})

    def paths(self):
        return [call["path"] for call in self.calls]

    def count_for(self, path):
        return sum(1 for call in self.calls if call["path"] == path)
