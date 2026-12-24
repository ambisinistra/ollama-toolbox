"""Reads the agentmemory observation-compression queue for the tray panel.

This module is deliberately free of PyQt6: the GitHub "tests" job installs no
desktop bindings on purpose, so everything that decides *what* is shown (counts,
cutoff, error breakdown, rendered text) lives here as plain functions and is
unit-testable, while panel.py only paints the result.

Data source is agentmemory's REST API (default http://127.0.0.1:3111), protected
by a bearer token read from disk at call time. The token itself is never put in
an exception message, a log line or a repr.
"""

import json
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Recorded observations carry an explicit "n/a" / empty value when the unit has
# never been active; treating those as text dates would raise inside strptime.
EMPTY_VALUES = ("", "n/a", "none", "null", "-")

# Statuses of observation.compression.status.
PENDING = "pending"
COMPLETE = "complete"
FAILED = "failed"

SECRET_FILE = Path.home() / ".agentmemory" / "secret"

# systemd prints "Sun 2026-12-24 09:12:18 +07": a localized weekday, a possibly
# fractional time and a numeric offset. Python's %z does not accept the bare
# "+07" form on every supported version, so the offset is split off and parsed by
# hand; the weekday is optional in every format below.
_OFFSET_RE = re.compile(r"(?:[T ])(?P<offset>Z|z|[+-]\d{2}(?::?\d{2})?)$")
_DATE_FORMATS = (
    "%a %Y-%m-%d %H:%M:%S.%f",
    "%a %Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
)

# Feature flag that controls LLM observation compression.
COMPRESSION_FLAG = "AGENTMEMORY_AUTO_COMPRESS"

# Keys whose presence means a payload is data, not a server-side error report.
_PAYLOAD_KEYS = ("observations", "sessions", "items", "flags", "enabled")

# Reason keys as agentmemory spells them -> shorter labels for the panel.
ERROR_LABELS = {
    "compression_timeout": "timeout",
    "timeout": "timeout",
    "compression_failed": "compression_failed",
    "parse_failed": "parse_failed",
}


class AgentmemoryError(Exception):
    """Any reason the queue cannot be read. Messages are safe to display."""


class _Truncated(Exception):
    """Internal: the scan reached a configured page/record cap."""


class QueueStats:
    """The numbers shown in the panel, plus how they were obtained."""

    def __init__(
        self,
        pending=0,
        failed=0,
        completed=0,
        other=0,
        in_flight=0,
        in_flight_known=False,
        errors=None,
        cutoff=None,
        cutoff_source="none",
        sessions=0,
        observations=0,
        unreadable_sessions=0,
        truncated=False,
    ):
        self.pending = pending
        self.failed = failed
        self.completed = completed
        self.other = other
        self.in_flight = in_flight
        self.in_flight_known = in_flight_known
        self.errors = dict(errors or {})
        self.cutoff = cutoff
        self.cutoff_source = cutoff_source
        self.sessions = sessions
        self.observations = observations
        self.unreadable_sessions = unreadable_sessions
        self.truncated = truncated

    @property
    def queued(self):
        """Pending already includes the items being compressed right now."""
        return self.pending

    @property
    def idle(self):
        """Nothing waiting and nothing that went wrong in this window."""
        return not (self.pending or self.failed)

    def top_error(self):
        if not self.errors:
            return ""
        return max(self.errors.items(), key=lambda kv: (kv[1], kv[0]))[0]

    def __repr__(self):
        return (
            f"QueueStats(pending={self.pending}, failed={self.failed}, "
            f"completed={self.completed}, cutoff_source={self.cutoff_source!r})"
        )


def read_token(secret_file=None):
    """Reads the bearer token from ~/.agentmemory/secret.

    The file holds nothing but the token. Only surrounding whitespace is
    stripped and the value is returned, never echoed into an error message.
    """
    path = Path(secret_file) if secret_file else SECRET_FILE
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        # A generic message instead of the OSError's own text: it is cheap to be
        # sure no incidental detail of the filesystem ends up in the GUI.
        raise AgentmemoryError(f"Cannot read the agentmemory token file: {path}")
    token = raw.strip()
    if not token:
        raise AgentmemoryError(f"The agentmemory token file is empty: {path}")
    return token


def _tz_info(offset):
    """Parses 'Z', '+07', '+07:00', '-0730' into a tzinfo; None when unusable."""
    if not offset:
        return None
    if offset in ("Z", "z"):
        return timezone.utc
    sign = -1 if offset[0] == "-" else 1
    digits = offset[1:].replace(":", "")
    if not digits.isdigit():
        return None
    hours = int(digits[:2])
    minutes = int(digits[2:4]) if len(digits) > 2 else 0
    if hours > 23 or minutes > 59:
        return None
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def parse_timestamp(value):
    """Normalizes an agentmemory/systemd timestamp to an aware UTC datetime.

    Accepts ISO-8601 ("2026-12-24T02:48:48.104Z"), systemd's own rendering
    ("Sun 2026-12-24 09:12:18 +07"), epoch seconds, and the placeholder strings
    systemd prints for a unit that never started. Returns None when there is
    nothing usable. Naive wall-clock values are read as local machine time,
    which is exactly what systemctl prints.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    text = str(value).strip()
    if not text or text.lower() in EMPTY_VALUES:
        return None
    # /proc/stat reports btime as bare digits, and some JSON encoders hand over
    # epoch seconds as a string rather than a number.
    if re.fullmatch(r"-?\d{9,11}", text):
        return parse_timestamp(int(text))

    offset = None
    match = _OFFSET_RE.search(text)
    if match:
        candidate = _tz_info(match.group("offset"))
        if candidate is not None:
            offset = candidate
            text = text[: match.start()]

    parsed = None
    try:
        parsed = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", text))
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in _DATE_FORMATS:
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None

    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc)
    if offset is not None:
        return parsed.replace(tzinfo=offset).astimezone(timezone.utc)
    return parsed.astimezone(timezone.utc)


def boot_time(proc_stat_path="/proc/stat"):
    """Fallback cutoff: the moment the machine booted, from /proc/stat btime."""
    try:
        with open(proc_stat_path, "r") as f:
            for line in f:
                if line.startswith("btime"):
                    return parse_timestamp(line.split()[1])
    except (OSError, IndexError, ValueError):
        pass
    return None


def _run(cmd):
    """Runs a read-only systemctl query.

    Deliberately not ServiceManager._systemctl: that adds pkexec for the system
    scope, which would pop a polkit password dialog every few seconds just to
    read a timestamp. Unprivileged `systemctl show` sees unit properties anyway.
    """
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10)


def service_start_time(scope, service_name, runner=_run):
    """When the Ollama service entered the active state, as aware UTC."""
    if scope not in ("user", "system") or not service_name:
        return None
    cmd = ["systemctl"]
    if scope == "user":
        cmd.append("--user")
    cmd += ["show", "-p", "ActiveEnterTimestamp", service_name]
    try:
        result = runner(cmd)
    except (subprocess.SubprocessError, OSError):
        return None
    for line in (getattr(result, "stdout", "") or "").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "ActiveEnterTimestamp":
            return parse_timestamp(value)
    return None


def resolve_cutoff(cfg, runner=_run, proc_stat_path="/proc/stat"):
    """(moment, source) from which the current work session is counted.

    "Session" is the user's definition: everything queued or running since the
    machine booted and Ollama came up, not one Qwen conversation. Preferred
    cutoff is the service activation time, then the boot time, then nothing.
    """
    moment = service_start_time(cfg.get("service_scope"), cfg.get("service_name"), runner=runner)
    if moment is not None:
        return moment, "service"
    moment = boot_time(proc_stat_path)
    if moment is not None:
        return moment, "boot"
    return None, "none"


class AgentmemoryClient:
    """Small client for the agentmemory REST API."""

    def __init__(self, base_url, token, timeout=2.0, opener=None):
        self.base_url = (base_url or "").rstrip("/")
        self._token = token
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def get_json(self, path, params=None):
        return self._request("GET", path, params=params)

    def post_json(self, path, payload):
        return self._request("POST", path, payload=payload)

    def _request(self, method, path, params=None, payload=None):
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"Authorization": f"Bearer {self._token}"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                body = resp.read()
        except urllib.error.HTTPError as exc:
            raise AgentmemoryError(f"agentmemory replied HTTP {exc.code}")
        except (urllib.error.URLError, OSError) as exc:
            raise AgentmemoryError(f"agentmemory is not reachable: {getattr(exc, 'reason', exc)}")
        try:
            data = json.loads(body.decode("utf-8", "replace") or "{}")
        except ValueError:
            raise AgentmemoryError("agentmemory returned something that is not JSON")
        if not isinstance(data, dict):
            raise AgentmemoryError("agentmemory returned an unexpected payload")
        if "error" in data and not any(k in data for k in _PAYLOAD_KEYS):
            message = data.get("error")
            if isinstance(message, dict):
                message = message.get("message") or "error"
            raise AgentmemoryError(f"agentmemory error: {message}")
        return data

    def config_flags(self):
        return self.get_json("/agentmemory/config/flags")

    def set_compression_enabled(self, enabled):
        """Flips AGENTMEMORY_AUTO_COMPRESS through the REST override endpoint.

        Returns the state agentmemory confirmed in its reply.
        """
        data = self.post_json("/agentmemory/compression/enabled", {"enabled": bool(enabled)})
        state = data.get("enabled")
        if not isinstance(state, bool):
            raise AgentmemoryError("agentmemory did not confirm the compression state")
        return state

    def iter_sessions(self, page_size=100, max_pages=20):
        """Yields session objects, following nextCursor until exhausted or capped."""
        return self._paginate("/agentmemory/sessions", "sessions", {}, page_size, max_pages)

    def iter_observations(self, session_id, page_size=200, max_pages=25):
        """Yields one session's observations, walking every page of nextCursor."""
        return self._paginate(
            "/agentmemory/observations", "observations", {"sessionId": session_id}, page_size, max_pages
        )

    def iter_compression(self, session_id, page_size=100, max_pages=10):
        """Yields the open (pending/failed) queue items of one session.

        This endpoint rejects a limit above 100, so the page size is clamped and
        nextCursor is followed instead of asking for everything at once.
        """
        return self._paginate(
            "/agentmemory/compression",
            "items",
            {"sessionId": session_id},
            min(int(page_size), 100),
            max_pages,
        )

    def _paginate(self, path, key, params, page_size, max_pages):
        cursor = None
        for _ in range(max(1, int(max_pages))):
            page = dict(params)
            page["limit"] = page_size
            if cursor:
                page["cursor"] = cursor
            data = self.get_json(path, page)
            rows = data.get(key)
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        yield row
            cursor = data.get("nextCursor")
            if not cursor:
                return
        # A cursor is still pending: the cap was hit and the view is incomplete.
        raise _Truncated()


def in_flight_count(client, session_ids, max_sessions=5):
    """How many queued items are being compressed right now.

    /agentmemory/compression lists only open items and carries an inFlight flag,
    but has no timestamps, so it is used for this one number rather than for the
    cutoff-filtered counts. When it is unavailable the panel simply drops the
    "(N running)" suffix instead of reporting a failure.
    """
    running = 0
    found = False
    for session_id in list(session_ids)[:max_sessions]:
        items = []
        try:
            # One pass over a session's own queue; the cap keeps a pathological
            # backlog from turning the panel refresh into a long scan, in which
            # case whatever was already read is still counted.
            for item in client.iter_compression(session_id):
                items.append(item)
        except AgentmemoryError:
            continue
        except _Truncated:
            pass
        found = True
        running += sum(1 for it in items if isinstance(it, dict) and it.get("inFlight"))
    return running if found else None


def _status_of(observation):
    compression = observation.get("compression")
    if not isinstance(compression, dict):
        return "", {}
    return str(compression.get("status") or "").lower(), compression


def _when(observation, compression, *keys):
    """First parseable timestamp among `keys`, looking inside compression then the record.

    agentmemory keeps `compressedAt` at the top level of the observation and
    `lastAttemptAt` inside the compression block, so both places are tried for
    each name instead of assuming one layout.
    """
    for key in keys:
        for source in (compression, observation):
            moment = parse_timestamp(source.get(key))
            if moment is not None:
                return moment
    return None


def _failed_moment(observation, compression):
    """When this item last actually tried and failed.

    lastAttemptAt is authoritative; compressedAt is the documented fallback. An
    item with no time at all stays out of a filtered window rather than being
    guessed into it.
    """
    return _when(observation, compression, "lastAttemptAt", "compressedAt")


def error_label(error):
    key = str(error or "").strip()
    if not key:
        return "unknown"
    return ERROR_LABELS.get(key, key)


def collect_queue_stats(
    client,
    cutoff=None,
    page_size=200,
    max_observations=5000,
    max_sessions=200,
    session_page_size=100,
    with_in_flight=True,
):
    """Counts the compression queue across every session agentmemory reports.

    pending   — everything still in the queue now, whenever it was created: a
                queued job may legitimately predate the cutoff and is still
                blocking, so it must be shown.
    failed    — last attempt at or after `cutoff`.
    completed — compressed at or after `cutoff`.

    With cutoff=None nothing is filtered by time, the documented behaviour when
    neither the service start nor the boot time can be read.
    """
    stats = QueueStats(cutoff=cutoff)
    pending_sessions = []
    seen = set()
    truncated = False

    session_pages = max(1, max_sessions // max(1, session_page_size) + 1)
    sessions = []
    try:
        for session in client.iter_sessions(page_size=session_page_size, max_pages=session_pages):
            sessions.append(session)
    except _Truncated:
        # Capped, but the sessions already listed are still worth counting.
        truncated = True

    stats.sessions = len(sessions)
    scanned = 0

    for session in sessions[:max_sessions]:
        session_id = session.get("id") or session.get("sessionId")
        if not session_id:
            continue
        session_pending = 0
        try:
            for observation in client.iter_observations(session_id, page_size=page_size):
                if scanned >= max_observations:
                    truncated = True
                    break
                scanned += 1
                obs_id = observation.get("id")
                if obs_id and obs_id in seen:
                    continue
                if obs_id:
                    seen.add(obs_id)
                stats.observations += 1

                status, compression = _status_of(observation)
                if status == PENDING:
                    stats.pending += 1
                    session_pending += 1
                elif status == FAILED:
                    moment = _failed_moment(observation, compression)
                    if cutoff is None or (moment is not None and moment >= cutoff):
                        stats.failed += 1
                        label = error_label(compression.get("error"))
                        stats.errors[label] = stats.errors.get(label, 0) + 1
                elif status == COMPLETE:
                    moment = _when(observation, compression, "compressedAt", "lastAttemptAt")
                    if cutoff is None or (moment is not None and moment >= cutoff):
                        stats.completed += 1
                else:
                    stats.other += 1
        except _Truncated:
            truncated = True
        except AgentmemoryError:
            # One unreadable session must not blank out the rest of the panel.
            stats.unreadable_sessions += 1

        if session_pending:
            pending_sessions.append(session_id)

    if with_in_flight and pending_sessions:
        running = in_flight_count(client, pending_sessions)
        if running is not None:
            # queued includes in flight, so the suffix can never exceed it.
            stats.in_flight = min(running, stats.pending)
            stats.in_flight_known = True

    stats.truncated = truncated
    return stats


def format_cutoff(stats):
    """Human hint about the window the numbers cover, in the machine's timezone."""
    if stats.cutoff is None:
        return "Window: no cutoff found, counting everything"
    local = stats.cutoff.astimezone()
    label = {"service": "Ollama service start", "boot": "system boot"}.get(stats.cutoff_source, "cutoff")
    return f"Window: since {local:%a %H:%M} ({label})"


def summary_lines(stats):
    """The lines the panel renders, one string per row."""
    queue = str(stats.pending)
    if stats.in_flight_known and stats.in_flight:
        queue += f" ({stats.in_flight} running)"
    lines = [f"In queue {queue} · Failed {stats.failed} · Completed {stats.completed}"]

    if stats.errors:
        parts = [
            f"{label} {count}"
            for label, count in sorted(stats.errors.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        lines.append("Failed: " + " · ".join(parts))
    lines.append(format_cutoff(stats))

    if stats.truncated or stats.unreadable_sessions:
        notes = []
        if stats.truncated:
            notes.append("queue larger than the scan cap, counts are partial")
        if stats.unreadable_sessions:
            notes.append(f"{stats.unreadable_sessions} session(s) unreadable")
        lines.append("Note: " + ", ".join(notes))
    return lines


def compression_enabled_from_flags(data):
    """The AGENTMEMORY_AUTO_COMPRESS boolean out of a /agentmemory/config/flags reply."""
    flags = data.get("flags") if isinstance(data, dict) else None
    if not isinstance(flags, list):
        raise AgentmemoryError("agentmemory did not report any configuration flags")
    for flag in flags:
        if isinstance(flag, dict) and flag.get("key") == COMPRESSION_FLAG:
            enabled = flag.get("enabled")
            if not isinstance(enabled, bool):
                raise AgentmemoryError("agentmemory reported an invalid state for the compression flag")
            return enabled
    raise AgentmemoryError(f"agentmemory does not expose the {COMPRESSION_FLAG} flag")


def _client_from_cfg(cfg, secret_file=None, opener=None):
    token = read_token(secret_file or cfg.get("agentmemory_secret_file"))
    return AgentmemoryClient(
        cfg.get("agentmemory_url") or "http://127.0.0.1:3111",
        token,
        timeout=float(cfg.get("agentmemory_timeout_seconds", 2)),
        opener=opener,
    )


def fetch_queue_stats(cfg, runner=_run, secret_file=None, proc_stat_path="/proc/stat", opener=None):
    """End-to-end read for one panel refresh. Raises AgentmemoryError on failure."""
    if not cfg.get("agentmemory_enabled", True):
        raise AgentmemoryError("Agentmemory section is disabled in settings.")
    cutoff, source = resolve_cutoff(cfg, runner=runner, proc_stat_path=proc_stat_path)
    client = _client_from_cfg(cfg, secret_file=secret_file, opener=opener)
    stats = collect_queue_stats(
        client,
        cutoff=cutoff,
        page_size=int(cfg.get("agentmemory_page_size", 200)),
        max_observations=int(cfg.get("agentmemory_max_observations", 5000)),
    )
    stats.cutoff_source = source
    return stats


def fetch_compression_enabled(cfg, secret_file=None, opener=None):
    """Reads whether LLM compression is currently switched on. Raises AgentmemoryError."""
    if not cfg.get("agentmemory_enabled", True):
        raise AgentmemoryError("Agentmemory section is disabled in settings.")
    client = _client_from_cfg(cfg, secret_file=secret_file, opener=opener)
    return compression_enabled_from_flags(client.config_flags())


def set_compression_enabled(cfg, enabled, secret_file=None, opener=None):
    """Switches LLM compression on or off; returns the confirmed state.

    Takes effect immediately in agentmemory, no restart needed. Raises
    AgentmemoryError on any failure, with a message safe to display.
    """
    if not cfg.get("agentmemory_enabled", True):
        raise AgentmemoryError("Agentmemory section is disabled in settings.")
    if not isinstance(enabled, bool):
        raise AgentmemoryError("Compression toggle needs a true/false state")
    client = _client_from_cfg(cfg, secret_file=secret_file, opener=opener)
    return client.set_compression_enabled(enabled)
