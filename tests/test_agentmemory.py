import os
import urllib.error
from datetime import timezone

import pytest
from conftest import FakeAgentmemory, FakeResponse
from ollama_toolbox import agentmemory as am

TOKEN = "tok-for-tests-only"
BASE = "http://127.0.0.1:3111"


def dt(text):
    """Aware UTC datetime from an ISO string, for writing cutoffs in tests."""
    return am.parse_timestamp(text)


def observation(obs_id, status, *, compressed_at=None, last_attempt=None, error=None, created=None, in_block=False):
    """Builds an observation the way agentmemory returns it.

    compressedAt normally sits at the top level and lastAttemptAt inside the
    compression block; in_block puts both inside, which the reader must tolerate.
    """
    compression = {"status": status, "attempts": 1}
    if error:
        compression["error"] = error
    top = {"id": obs_id, "sessionId": "s", "timestamp": created or "2026-12-24T00:00:00Z"}
    if compressed_at:
        (compression if in_block else top)["compressedAt"] = compressed_at
    if last_attempt:
        compression["lastAttemptAt"] = last_attempt
    top["compression"] = compression if status else None
    return top


class TestReadToken:
    def test_returns_the_file_content_stripped(self, tmp_path):
        secret = tmp_path / "secret"
        secret.write_text("  abc123\n")
        assert am.read_token(secret) == "abc123"

    def test_missing_file_raises_without_leaking_anything(self, tmp_path):
        with pytest.raises(am.AgentmemoryError) as exc:
            am.read_token(tmp_path / "nope")
        assert "Cannot read" in str(exc.value)

    def test_empty_file_raises(self, tmp_path):
        secret = tmp_path / "secret"
        secret.write_text("\n   \n")
        with pytest.raises(am.AgentmemoryError, match="empty"):
            am.read_token(secret)

    def test_error_message_never_contains_the_token(self, tmp_path):
        # A failure path must not echo what it just read.
        secret = tmp_path / "secret"
        secret.write_text("SUPERSecretValue")
        secret.chmod(0)
        if os.access(secret, os.R_OK):
            pytest.skip("running as a user that ignores file permissions")
        with pytest.raises(am.AgentmemoryError) as exc:
            am.read_token(secret)
        assert "SUPERSecretValue" not in str(exc.value)

    def test_a_blank_path_falls_back_to_the_default_location(self, tmp_path, monkeypatch):
        # cfg stores "" when the user did not override the location.
        monkeypatch.setattr(am, "SECRET_FILE", tmp_path / "default-secret")
        am.SECRET_FILE.write_text("fallback-token")
        assert am.read_token("") == "fallback-token"


class TestParseTimestamp:
    def test_iso_with_zulu_and_milliseconds(self):
        assert dt("2026-12-24T02:48:48.104Z") == datetime_utc("2026-12-24T02:48:48.104")

    def test_systemd_format_with_weekday_and_short_offset(self):
        # "Sun 2026-12-24 09:12:18 +07" is 02:12:18 in UTC.
        parsed = dt("Sun 2026-12-24 09:12:18 +07")
        assert parsed == datetime_utc("2026-12-24T02:12:18")
        assert parsed.tzinfo == timezone.utc

    def test_systemd_format_with_fractional_seconds_and_offset(self):
        assert dt("Thu 2026-12-24 09:12:24.123456 +0700") == datetime_utc("2026-12-24T02:12:24.123456")

    def test_negative_offset(self):
        assert dt("Wed 2026-12-23 23:30:00 -05") == datetime_utc("2026-12-24T04:30:00")

    def test_explicit_offset_in_iso(self):
        assert dt("2026-12-24T02:48:48.104+07:00") == datetime_utc("2026-12-23T19:48:48.104")

    def test_naive_value_is_read_as_local_time(self):
        # systemctl prints local time, so a value without an offset must not be
        # mistaken for UTC on a machine that is not on UTC.
        naive = am.parse_timestamp("Thu 2026-12-24 09:12:24")
        expected = dt("2026-12-24T09:12:24").astimezone(timezone.utc)
        assert naive == expected

    def test_epoch_number_and_numeric_string(self):
        assert am.parse_timestamp(1798078329) == datetime_utc("2026-12-24T02:12:09")
        assert am.parse_timestamp("1798078329") == datetime_utc("2026-12-24T02:12:09")

    @pytest.mark.parametrize("value", [None, "", "n/a", "-", "N/ A".replace(" ", ""), "not a date", {}, True, "12345"])
    def test_placeholders_and_junk_become_none(self, value):
        # "n/a" is what systemctl prints for a unit that never started.
        assert am.parse_timestamp(value) is None


def datetime_utc(text):
    from datetime import datetime

    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


class TestServiceStartTime:
    def _runner(self, stdout, calls=None):
        def run(cmd, **kwargs):
            if calls is not None:
                calls.append(cmd)

            class Result:
                pass

            result = Result()
            result.stdout = stdout
            result.returncode = 0
            return result

        return run

    def test_user_scope_adds_the_user_flag(self):
        calls = []
        runner = self._runner("ActiveEnterTimestamp=Thu 2026-12-24 09:12:24 +07\n", calls)
        assert am.service_start_time("user", "ollama.service", runner=runner) == datetime_utc("2026-12-24T02:12:24")
        assert calls[0] == ["systemctl", "--user", "show", "-p", "ActiveEnterTimestamp", "ollama.service"]

    def test_system_scope_needs_no_pkexec_for_reading(self):
        # Reading a property is unprivileged; pkexec would prompt on every poll.
        calls = []
        runner = self._runner("ActiveEnterTimestamp=Thu 2026-12-24 09:12:24 +07\n", calls)
        am.service_start_time("system", "ollama.service", runner=runner)
        assert "pkexec" not in calls[0]
        assert "--user" not in calls[0]

    def test_scope_none_or_missing_name_asks_nothing(self):
        calls = []
        runner = self._runner("ActiveEnterTimestamp=x\n", calls)
        assert am.service_start_time("none", "ollama.service", runner=runner) is None
        assert am.service_start_time("system", "", runner=runner) is None
        assert calls == []

    def test_not_active_yet_is_not_a_time(self):
        runner = self._runner("ActiveEnterTimestamp=n/a\n")
        assert am.service_start_time("system", "ollama.service", runner=runner) is None

    def test_unrelated_output_is_ignored(self):
        runner = self._runner("MainPID=1\n")
        assert am.service_start_time("system", "ollama.service", runner=runner) is None

    def test_failing_command_is_not_fatal(self):
        def run(cmd, **kwargs):
            raise OSError("systemctl not installed")

        assert am.service_start_time("system", "ollama.service", runner=run) is None


class TestResolveCutoff:
    def test_service_start_is_preferred(self, tmp_path):
        proc = tmp_path / "stat"
        proc.write_text("btime 1798078000\n")
        runner = self._service_runner("ActiveEnterTimestamp=Thu 2026-12-24 09:12:24 +07\n")
        moment, source = am.resolve_cutoff({"service_scope": "system", "service_name": "ollama.service"}, runner, proc)
        assert (source, moment) == ("service", datetime_utc("2026-12-24T02:12:24"))

    def test_falls_back_to_boot_time(self, tmp_path):
        proc = tmp_path / "stat"
        proc.write_text("cpu 1 2 3\nbtime 1798078329\n")
        runner = self._service_runner("ActiveEnterTimestamp=n/a\n")
        moment, source = am.resolve_cutoff({"service_scope": "none", "service_name": "x"}, runner, proc)
        assert (source, moment) == ("boot", datetime_utc("2026-12-24T02:12:09"))

    def test_no_proc_file_gives_no_cutoff(self, tmp_path):
        runner = self._service_runner("")
        moment, source = am.resolve_cutoff({"service_scope": "none"}, runner, tmp_path / "missing")
        assert (moment, source) == (None, "none")

    def test_malformed_proc_file_is_tolerated(self, tmp_path):
        proc = tmp_path / "stat"
        proc.write_text("btime not-a-number\n")
        moment, source = am.resolve_cutoff({"service_scope": "none"}, self._service_runner(""), proc)
        assert (moment, source) == (None, "none")

    @staticmethod
    def _service_runner(stdout):
        def run(cmd, **kwargs):
            class Result:
                pass

            result = Result()
            result.stdout = stdout
            result.returncode = 0
            return result

        return run


class TestClient:
    def client(self, server, timeout=2.0):
        return am.AgentmemoryClient(BASE, TOKEN, timeout, opener=server)

    def test_sends_the_bearer_header_and_a_short_timeout(self):
        server = FakeAgentmemory(sessions=[{"id": "s1"}])
        list(self.client(server).iter_sessions())
        call = server.calls[0]
        assert call["auth"] == f"Bearer {TOKEN}"
        assert call["timeout"] == 2.0

    def test_observations_are_requested_per_session(self):
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": [observation("o1", "pending")]})
        rows = list(self.client(server).iter_observations("s1"))
        assert [r["id"] for r in rows] == ["o1"]
        assert server.calls[0]["params"]["sessionId"] == "s1"

    def test_nextcursor_is_followed_until_the_last_page(self):
        # Seven rows in pages of two: a client that stops after page one loses
        # five of them, which is exactly the bug this guards.
        rows = [observation(f"o{i}", "pending") for i in range(7)]
        server = FakeAgentmemory(observations={"s1": rows})
        got = list(self.client(server).iter_observations("s1", page_size=2))
        assert [r["id"] for r in got] == [f"o{i}" for i in range(7)]
        assert server.count_for("/agentmemory/observations") == 4
        # Only the first request is uncursored; the rest continue from the cursor.
        assert [c["params"].get("cursor") for c in server.calls] == [None, "2", "4", "6"]

    def test_sessions_are_paginated_too(self):
        server = FakeAgentmemory(sessions=[{"id": f"s{i}"} for i in range(5)])
        got = list(self.client(server).iter_sessions(page_size=2))
        assert len(got) == 5

    def test_hitting_the_page_cap_is_reported_as_truncated(self):
        rows = [observation(f"o{i}", "pending") for i in range(10)]
        server = FakeAgentmemory(observations={"s1": rows})
        with pytest.raises(am._Truncated):
            list(self.client(server).iter_observations("s1", page_size=2, max_pages=2))

    def test_connection_refused_becomes_a_clean_error(self):
        server = FakeAgentmemory(errors={"/agentmemory/sessions": urllib.error.URLError("connection refused")})
        with pytest.raises(am.AgentmemoryError, match="not reachable"):
            list(self.client(server).iter_sessions())

    def test_http_error_keeps_the_status_code(self):
        server = FakeAgentmemory(errors={"/agentmemory/sessions": urllib.error.HTTPError(BASE, 401, "x", None, None)})
        with pytest.raises(am.AgentmemoryError, match="HTTP 401"):
            list(self.client(server).iter_sessions())

    def test_payload_that_is_not_json_is_an_error(self):
        class Garbage:
            def read(self):
                return b"<html>proxy error</html>"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with pytest.raises(am.AgentmemoryError, match="not JSON"):
            am.AgentmemoryClient(BASE, TOKEN, opener=lambda req, timeout=None: Garbage()).get_json("/x")

    def test_server_side_error_payload_is_surfaced(self):
        server = FakeAgentmemory(errors={"/agentmemory/observations": {"error": "sessionId is required"}})
        with pytest.raises(am.AgentmemoryError, match="sessionId is required"):
            list(self.client(server).iter_observations("missing"))

    def test_token_is_not_part_of_any_error_text(self):
        server = FakeAgentmemory(errors={"/agentmemory/sessions": urllib.error.URLError("no route to host")})
        with pytest.raises(am.AgentmemoryError) as exc:
            list(self.client(server).iter_sessions())
        assert TOKEN not in str(exc.value)

    def test_the_token_never_appears_in_a_repr(self):
        # Anything printed by an unexpected traceback stays safe.
        client = am.AgentmemoryClient(BASE, TOKEN, opener=FakeAgentmemory())
        assert TOKEN not in repr(client)
        assert TOKEN not in str(client)
        assert TOKEN not in repr(am.QueueStats())


class TestCollectQueueStats:
    def counts(self, stats):
        return (stats.pending, stats.failed, stats.completed)

    def test_every_session_is_walked_and_totals_add_up(self):
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}, {"id": "s2"}, {"id": "s3"}],
            observations={
                "s1": [observation("a", "pending"), observation("b", "failed", last_attempt="2026-12-24T10:00:00Z", error="parse_failed")],
                "s2": [observation("c", "complete", compressed_at="2026-12-24T10:30:00Z")],
                "s3": [observation("d", "pending")],
            },
        )
        stats = am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"))
        assert self.counts(stats) == (2, 1, 1)
        assert stats.sessions == 3
        assert stats.observations == 4

    def test_counts_survive_pagination_inside_a_session(self):
        rows = [
            observation(f"p{i}", "pending") for i in range(3)
        ] + [
            observation(f"f{i}", "failed", last_attempt="2026-12-24T10:00:00Z", error="compression_timeout") for i in range(4)
        ] + [
            observation(f"c{i}", "complete", compressed_at="2026-12-24T10:00:00Z") for i in range(5)
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server),
            cutoff=dt("2026-12-24T09:00:00Z"),
            page_size=2,
        )
        assert self.counts(stats) == (3, 4, 5)
        assert stats.truncated is False

    def test_pending_is_counted_whatever_its_age(self):
        # A job queued before Ollama started is still blocking the queue now.
        rows = [
            observation("old", "pending", created="2020-01-01T00:00:00Z"),
            observation("new", "pending", created="2026-12-24T10:00:00Z"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.pending == 2

    def test_failed_boundary_is_inclusive(self):
        rows = [
            observation("exactly", "failed", last_attempt="2026-12-24T09:00:00Z", error="parse_failed"),
            observation("one_ms_before", "failed", last_attempt="2026-12-24T08:59:59.999Z", error="parse_failed"),
            observation("after", "failed", last_attempt="2026-12-24T09:00:00.001Z", error="parse_failed"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.failed == 2

    def test_completed_boundary_is_inclusive(self):
        rows = [
            observation("exactly", "complete", compressed_at="2026-12-24T09:00:00Z"),
            observation("before", "complete", compressed_at="2026-12-24T08:59:59Z"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.completed == 1

    def test_failed_falls_back_to_compressed_at_without_last_attempt(self):
        rows = [
            observation("only_compressed", "failed", compressed_at="2026-12-24T10:00:00Z", error="compression_timeout"),
            observation("too_old", "failed", compressed_at="2026-12-24T08:00:00Z", error="compression_timeout"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.failed == 1

    def test_last_attempt_wins_over_an_older_compressed_at(self):
        # compressedAt (08:00) is outside the window, the retry at 10:00 is inside:
        # reading the wrong field would drop a failure that really just happened.
        rows = [
            observation(
                "retried",
                "failed",
                compressed_at="2026-12-24T08:00:00Z",
                last_attempt="2026-12-24T10:00:00Z",
                error="parse_failed",
            )
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.failed == 1

    def test_completed_ignores_a_later_last_attempt(self):
        # For a finished item the compression time is what matters.
        rows = [
            observation(
                "done",
                "complete",
                compressed_at="2026-12-24T08:00:00Z",
                last_attempt="2026-12-24T10:00:00Z",
            )
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.completed == 0

    def test_failed_without_any_time_stays_out_of_a_filtered_window(self):
        rows = [observation("undated", "failed", error="parse_failed")]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.failed == 0

    def test_without_cutoff_everything_is_counted(self):
        rows = [
            observation("f1", "failed", last_attempt="2020-01-01T00:00:00Z", error="parse_failed"),
            observation("c1", "complete", compressed_at="2019-01-01T00:00:00Z"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None, with_in_flight=False)
        assert self.counts(stats) == (0, 1, 1)

    def test_timestamps_nested_inside_the_compression_block_also_count(self):
        rows = [
            observation("c", "complete", compressed_at="2026-12-24T10:00:00Z", in_block=True),
            observation("f", "failed", compressed_at="2026-12-24T10:00:00Z", error="parse_failed", in_block=True),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert (stats.completed, stats.failed) == (1, 1)

    def test_failed_are_broken_down_by_reason(self):
        rows = [
            observation("a", "failed", last_attempt="2026-12-24T10:00:00Z", error="compression_timeout"),
            observation("b", "failed", last_attempt="2026-12-24T10:00:00Z", error="compression_timeout"),
            observation("c", "failed", last_attempt="2026-12-24T10:00:00Z", error="parse_failed"),
            observation("d", "failed", last_attempt="2026-12-24T10:00:00Z", error="compression_failed"),
            observation("e", "failed", last_attempt="2026-12-24T10:00:00Z"),
            # An old failure must not dilute the current window's breakdown.
            observation("old", "failed", last_attempt="2020-01-01T00:00:00Z", error="parse_failed"),
        ]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert stats.errors == {"timeout": 2, "parse_failed": 1, "compression_failed": 1, "unknown": 1}
        assert stats.failed == 5
        assert stats.top_error() == "timeout"

    def test_reason_labels_are_kept_when_unrecognised(self):
        assert am.error_label("provider_on_fire") == "provider_on_fire"
        assert am.error_label("compression_timeout") == "timeout"
        assert am.error_label(None) == "unknown"

    def test_statuses_without_a_compression_block_are_not_guessed(self):
        rows = [{"id": "n", "sessionId": "s1"}, observation("u", "queued"), observation("p", "pending")]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=dt("2026-12-24T09:00:00Z"), with_in_flight=False
        )
        assert (stats.pending, stats.other) == (1, 2)

    def test_a_repeated_observation_id_is_counted_once(self):
        # Sessions can share records; double counting would invent queue pressure.
        dup = observation("same", "pending")
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}, {"id": "s2"}], observations={"s1": [dup], "s2": [dict(dup)]}
        )
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None, with_in_flight=False
        )
        assert stats.pending == 1

    def test_one_unreadable_session_does_not_blank_the_others(self):
        class FlakyServer(FakeAgentmemory):
            def __call__(self, req, timeout=None):
                url = req.full_url
                if "sessionId=s2" in url:
                    raise urllib.error.URLError("boom")
                return super().__call__(req, timeout=timeout)

        server = FlakyServer(
            sessions=[{"id": "s1"}, {"id": "s2"}],
            observations={"s1": [observation("a", "pending")], "s2": [observation("b", "pending")]},
        )
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None, with_in_flight=False
        )
        assert stats.pending == 1
        assert stats.unreadable_sessions == 1

    def test_a_dead_server_raises_rather_than_reporting_zero(self):
        # Reporting 0/0/0 would look like an empty queue, which is a lie.
        server = FakeAgentmemory(errors={"/agentmemory/sessions": urllib.error.URLError("refused")})
        with pytest.raises(am.AgentmemoryError):
            am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None)

    def test_the_record_cap_is_marked_as_partial(self):
        rows = [observation(f"p{i}", "pending") for i in range(10)]
        server = FakeAgentmemory(sessions=[{"id": "s1"}], observations={"s1": rows})
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server),
            cutoff=None,
            page_size=2,
            max_observations=4,
            with_in_flight=False,
        )
        assert stats.truncated is True
        assert stats.observations == 4

    def test_session_ids_without_a_field_are_skipped(self):
        server = FakeAgentmemory(sessions=[{"id": "s1"}, {"id": ""}, {}])
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None, with_in_flight=False
        )
        assert stats.sessions == 3  # listed
        assert stats.observations == 0  # but none of them readable


class TestInFlight:
    def test_running_items_are_reported_from_the_queue_endpoint(self):
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}],
            observations={"s1": [observation("a", "pending"), observation("b", "pending"), observation("c", "pending")]},
            compression={"s1": [
                {"observationId": "a", "status": "pending", "inFlight": True},
                {"observationId": "b", "status": "pending", "inFlight": False},
                {"observationId": "c", "status": "failed", "inFlight": True, "error": "parse_failed"},
            ]},
        )
        stats = am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None)
        assert (stats.pending, stats.in_flight, stats.in_flight_known) == (3, 2, True)

    def test_the_request_stays_inside_the_limit_the_server_accepts(self):
        # FakeAgentmemory answers 400 above 100, like the real endpoint does.
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}],
            observations={"s1": [observation("a", "pending")]},
            compression={"s1": [{"observationId": "a", "inFlight": True}]},
        )
        stats = am.collect_queue_stats(
            am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None, page_size=200
        )
        queue_calls = [c for c in server.calls if c["path"] == "/agentmemory/compression"]
        assert [c["params"]["limit"] for c in queue_calls] == ["100"]
        assert stats.in_flight == 1

    def test_an_unavailable_queue_endpoint_only_drops_the_suffix(self):
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}],
            observations={"s1": [observation("a", "pending")]},
            errors={"/agentmemory/compression": urllib.error.URLError("refused")},
        )
        stats = am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None)
        assert stats.pending == 1
        assert stats.in_flight_known is False

    def test_it_is_not_queried_when_nothing_is_queued(self):
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}],
            observations={"s1": [observation("c", "complete", compressed_at="2026-12-24T10:00:00Z")]},
        )
        am.collect_queue_stats(am.AgentmemoryClient(BASE, TOKEN, opener=server), cutoff=None)
        assert server.count_for("/agentmemory/compression") == 0


class TestSummaryLines:
    def stats(self, **kwargs):
        defaults = dict(cutoff=dt("2026-12-24T09:00:00Z"), cutoff_source="service")
        defaults.update(kwargs)
        return am.QueueStats(**defaults)

    def test_the_three_groups_are_always_named(self):
        lines = am.summary_lines(self.stats(pending=4, failed=2, completed=9))
        assert lines[0] == "In queue 4 · Failed 2 · Completed 9"
        assert lines[1].startswith("Window: since")
        assert "Ollama service start" in lines[1]

    def test_running_items_appear_in_parentheses_only_when_known(self):
        with_run = self.stats(pending=4, in_flight=3, in_flight_known=True)
        assert "In queue 4 (3 running)" in am.summary_lines(with_run)[0]
        without = self.stats(pending=4)
        assert "running" not in am.summary_lines(without)[0]

    def test_zero_running_is_not_shown_as_a_suffix(self):
        stats = self.stats(pending=4, in_flight=0, in_flight_known=True)
        assert am.summary_lines(stats)[0].startswith("In queue 4 ")

    def test_failure_reasons_are_listed_from_the_most_frequent(self):
        stats = self.stats(failed=5, errors={"timeout": 3, "parse_failed": 2})
        assert "Failed: timeout 3 · parse_failed 2" in am.summary_lines(stats)

    def test_boot_fallback_is_labelled_as_such(self):
        stats = self.stats(cutoff_source="boot", cutoff=dt("2026-12-24T02:12:09"))
        assert "system boot" in am.summary_lines(stats)[-1]

    def test_no_cutoff_says_so(self):
        stats = self.stats(cutoff=None, cutoff_source="none")
        assert "no cutoff found" in am.summary_lines(stats)[-1]

    def test_partial_scan_is_disclosed(self):
        stats = self.stats(truncated=True, unreadable_sessions=2)
        note = [line for line in am.summary_lines(stats) if line.startswith("Note:")]
        assert "partial" in note[0] and "2 session(s) unreadable" in note[0]

    def test_an_empty_queue_reads_as_zero_and_not_as_a_failure(self):
        stats = self.stats()
        assert am.summary_lines(stats)[0] == "In queue 0 · Failed 0 · Completed 0"
        assert stats.idle is True


class TestFetchQueueStats:
    def cfg(self, tmp_path, **over):
        secret = tmp_path / "secret"
        secret.write_text(TOKEN)
        cfg = {
            "agentmemory_enabled": True,
            "agentmemory_url": BASE,
            "agentmemory_secret_file": str(secret),
            "agentmemory_timeout_seconds": 2,
            "service_scope": "system",
            "service_name": "ollama.service",
        }
        cfg.update(over)
        return cfg

    def test_it_glues_token_cutoff_and_counts_together(self, tmp_path):
        server = FakeAgentmemory(
            sessions=[{"id": "s1"}],
            observations={"s1": [observation("a", "pending"), observation("b", "complete", compressed_at="2026-12-24T10:00:00Z")]},
        )
        runner = TestResolveCutoff._service_runner("ActiveEnterTimestamp=Thu 2026-12-24 09:12:24 +07\n")
        stats = am.fetch_queue_stats(self.cfg(tmp_path), runner=runner, proc_stat_path="/nonexistent", opener=server)
        assert (stats.pending, stats.completed, stats.cutoff_source) == (1, 1, "service")
        assert server.calls[0]["auth"] == f"Bearer {TOKEN}"

    def test_a_disabled_section_says_so_instead_of_calling_the_network(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="disabled"):
            am.fetch_queue_stats(self.cfg(tmp_path, agentmemory_enabled=False), opener=server)
        assert server.calls == []

    def test_a_missing_token_file_is_reported_without_touching_the_network(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="Cannot read"):
            am.fetch_queue_stats(
                self.cfg(tmp_path, agentmemory_secret_file=str(tmp_path / "absent")), opener=server
            )
        assert server.calls == []

    def test_server_down_propagates_as_unavailable(self, tmp_path):
        server = FakeAgentmemory(errors={"/agentmemory": urllib.error.URLError("refused")})
        with pytest.raises(am.AgentmemoryError, match="not reachable"):
            am.fetch_queue_stats(
                self.cfg(tmp_path),
                runner=TestResolveCutoff._service_runner("ActiveEnterTimestamp=n/a\n"),
                proc_stat_path="/nonexistent",
                opener=server,
            )

    def test_an_empty_url_falls_back_to_the_default_port(self, tmp_path):
        server = FakeAgentmemory()
        am.fetch_queue_stats(self.cfg(tmp_path, agentmemory_url=""), opener=server)
        assert server.calls[0]["url"].startswith(BASE)


class TestCompressionFlag:
    def cfg(self, tmp_path, **over):
        secret = tmp_path / "secret"
        secret.write_text(TOKEN)
        cfg = {
            "agentmemory_enabled": True,
            "agentmemory_url": BASE,
            "agentmemory_secret_file": str(secret),
            "agentmemory_timeout_seconds": 2,
        }
        cfg.update(over)
        return cfg

    def test_reads_an_enabled_flag(self, tmp_path):
        server = FakeAgentmemory(compression_enabled=True)
        assert am.fetch_compression_enabled(self.cfg(tmp_path), opener=server) is True
        call = server.calls[0]
        assert call["method"] == "GET"
        assert call["path"] == "/agentmemory/config/flags"
        assert call["auth"] == f"Bearer {TOKEN}"

    def test_reads_a_disabled_flag(self, tmp_path):
        server = FakeAgentmemory(compression_enabled=False)
        assert am.fetch_compression_enabled(self.cfg(tmp_path), opener=server) is False

    def test_a_missing_flag_is_an_error(self, tmp_path):
        server = FakeAgentmemory(flags=[{"key": "SOMETHING_ELSE", "enabled": True}])
        with pytest.raises(am.AgentmemoryError, match="does not expose"):
            am.fetch_compression_enabled(self.cfg(tmp_path), opener=server)

    def test_an_invalid_flag_value_is_an_error(self, tmp_path):
        server = FakeAgentmemory(flags=[{"key": "AGENTMEMORY_AUTO_COMPRESS", "enabled": "yes"}])
        with pytest.raises(am.AgentmemoryError, match="invalid state"):
            am.fetch_compression_enabled(self.cfg(tmp_path), opener=server)

    def test_flags_that_are_not_a_list_are_an_error(self, tmp_path):
        server = FakeAgentmemory(errors={"/agentmemory/config/flags": {"flags": {"key": "x"}}})
        with pytest.raises(am.AgentmemoryError, match="configuration flags"):
            am.fetch_compression_enabled(self.cfg(tmp_path), opener=server)

    def test_an_unexpected_payload_is_an_error(self, tmp_path):
        server = FakeAgentmemory(errors={"/agentmemory/config/flags": ["not", "a", "dict"]})
        with pytest.raises(am.AgentmemoryError, match="unexpected payload"):
            am.fetch_compression_enabled(self.cfg(tmp_path), opener=server)

    def test_a_disabled_section_never_touches_the_network(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="disabled"):
            am.fetch_compression_enabled(self.cfg(tmp_path, agentmemory_enabled=False), opener=server)
        assert server.calls == []

    def test_a_missing_token_file_never_touches_the_network(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="Cannot read"):
            am.fetch_compression_enabled(
                self.cfg(tmp_path, agentmemory_secret_file=str(tmp_path / "absent")), opener=server
            )
        assert server.calls == []

    def test_http_error_and_network_error_are_clean_and_token_free(self, tmp_path):
        for failure in (
            urllib.error.HTTPError(BASE, 401, "Unauthorized", None, None),
            urllib.error.URLError("connection refused"),
        ):
            server = FakeAgentmemory(errors={"/agentmemory/config/flags": failure})
            with pytest.raises(am.AgentmemoryError) as exc:
                am.fetch_compression_enabled(self.cfg(tmp_path), opener=server)
            assert TOKEN not in str(exc.value)

    def test_a_non_json_reply_is_an_error(self, tmp_path):
        def opener(req, timeout=None):
            resp = FakeResponse()
            resp.read = lambda: b"<html>proxy error</html>"
            return resp

        with pytest.raises(am.AgentmemoryError, match="not JSON"):
            am.fetch_compression_enabled(self.cfg(tmp_path), opener=opener)


class TestSetCompressionEnabled:
    def cfg(self, tmp_path, **over):
        secret = tmp_path / "secret"
        secret.write_text(TOKEN)
        cfg = {
            "agentmemory_enabled": True,
            "agentmemory_url": BASE,
            "agentmemory_secret_file": str(secret),
            "agentmemory_timeout_seconds": 2,
        }
        cfg.update(over)
        return cfg

    def test_pausing_sends_a_post_with_the_state_and_returns_the_confirmation(self, tmp_path):
        server = FakeAgentmemory(compression_enabled=True)
        assert am.set_compression_enabled(self.cfg(tmp_path), False, opener=server) is False
        call = server.calls[0]
        assert call["method"] == "POST"
        assert call["path"] == "/agentmemory/compression/enabled"
        assert call["body"] == {"enabled": False}
        assert call["auth"] == f"Bearer {TOKEN}"
        # The fake persists the override, so the flag reads back as off.
        assert am.fetch_compression_enabled(self.cfg(tmp_path), opener=server) is False

    def test_resuming_sends_true(self, tmp_path):
        server = FakeAgentmemory(compression_enabled=False)
        assert am.set_compression_enabled(self.cfg(tmp_path), True, opener=server) is True
        assert server.calls[0]["body"] == {"enabled": True}

    def test_http_errors_are_reported_without_the_token(self, tmp_path):
        for code in (400, 401, 405, 500):
            failure = urllib.error.HTTPError(BASE, code, "x", None, None)
            server = FakeAgentmemory(errors={"/agentmemory/compression/enabled": failure})
            with pytest.raises(am.AgentmemoryError, match=f"HTTP {code}") as exc:
                am.set_compression_enabled(self.cfg(tmp_path), False, opener=server)
            assert TOKEN not in str(exc.value)

    def test_network_failure_and_invalid_json_are_clean_errors(self, tmp_path):
        server = FakeAgentmemory(errors={"/agentmemory/compression/enabled": urllib.error.URLError("down")})
        with pytest.raises(am.AgentmemoryError, match="not reachable") as exc:
            am.set_compression_enabled(self.cfg(tmp_path), False, opener=server)
        assert TOKEN not in str(exc.value)

        def opener(req, timeout=None):
            resp = FakeResponse()
            resp.read = lambda: b"not json"
            return resp

        with pytest.raises(am.AgentmemoryError, match="not JSON"):
            am.set_compression_enabled(self.cfg(tmp_path), False, opener=opener)

    def test_an_unconfirmed_state_is_an_error(self, tmp_path):
        server = FakeAgentmemory(errors={"/agentmemory/compression/enabled": {"enabled": "false"}})
        with pytest.raises(am.AgentmemoryError, match="did not confirm"):
            am.set_compression_enabled(self.cfg(tmp_path), False, opener=server)

    def test_a_non_boolean_argument_is_rejected_before_any_request(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="true/false"):
            am.set_compression_enabled(self.cfg(tmp_path), "off", opener=server)
        assert server.calls == []

    def test_a_disabled_section_never_touches_the_network(self, tmp_path):
        server = FakeAgentmemory()
        with pytest.raises(am.AgentmemoryError, match="disabled"):
            am.set_compression_enabled(self.cfg(tmp_path, agentmemory_enabled=False), False, opener=server)
        assert server.calls == []
