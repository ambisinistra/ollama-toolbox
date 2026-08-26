import json


class FakeResponse:
    """Sustituto de lo que devuelve urllib.request.urlopen.

    Soporta las dos formas en que el cliente lo consume: `.read()` para las
    respuestas de una sola pieza y la iteración línea por línea del stream NDJSON
    de /api/pull.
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
    """Reemplaza urlopen y registra cada petición para poder afirmar sobre ellas."""

    def __init__(self, responses):
        # responses: dict {path_substring: FakeResponse o callable o Exception}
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
        raise AssertionError(f"petición inesperada a {url}")

    def last(self):
        return self.calls[-1]
