import json
import threading
from pathlib import Path

import pytest
from rca_generator.llm import TemplateClient

from rca_service import handlers
from rca_service.handlers import handle_rca_command
from rca_service.slack_source import fetch_history

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "inc-checkout-errors"


class FakeSlackClient:
    """Slack WebClient stand-in: canned history/replies, records uploads."""

    def __init__(self, messages=None, replies=None, rate_limit_first=False):
        self._messages = messages if messages is not None else _api_messages()
        self._replies = replies or {}
        self._rate_limited = rate_limit_first
        self.uploads = []
        self.history_calls = 0

    def conversations_history(self, channel, cursor=None, limit=200):
        self.history_calls += 1
        if self._rate_limited:
            self._rate_limited = False
            raise _RateLimited()
        return {"messages": list(reversed(self._messages))}  # Slack: newest first

    def conversations_replies(self, channel, ts, limit=200):
        return {"messages": self._replies.get(ts, [])}

    def files_upload_v2(self, **kwargs):
        self.uploads.append(kwargs)


class _Response:
    status_code = 429
    headers = {"Retry-After": "0"}


class _RateLimited(Exception):
    response = _Response()


def _api_messages():
    return [
        {"ts": "1740000000.000100", "user": "U_BOT", "text": "CheckoutHighErrorRate firing."},
        {
            "ts": "1740000060.000200",
            "user": "U_PRIYA",
            "text": "Acking, checking deploys.",
            "reply_count": 1,
            "thread_ts": "1740000060.000200",
        },
        {"ts": "1740000400.000300", "user": "U_BOT", "text": "Resolved."},
        {"ts": "1740000500.000400", "user": "U_NEW", "subtype": "channel_join", "text": "joined"},
    ]


def _replies():
    # real conversations_replies entries always carry thread_ts
    return {
        "1740000060.000200": [
            {"ts": "1740000060.000200", "thread_ts": "1740000060.000200", "user": "U_PRIYA", "text": "Acking, checking deploys."},
            {"ts": "1740000120.000250", "thread_ts": "1740000060.000200", "user": "U_PRIYA", "text": "Found it: bad timeout in 09:05 deploy."},
        ]
    }


def _command(**overrides):
    command = {
        "channel_id": "C123",
        "channel_name": "inc-test",
        "team_domain": "acme",
        "user_name": "priya",
        "text": "",
    }
    command.update(overrides)
    return command


def test_fetch_history_includes_thread_replies_and_filters_noise():
    client = FakeSlackClient(replies=_replies())
    messages = fetch_history(client, "C123")

    texts = [m["text"] for m in messages]
    assert "Found it: bad timeout in 09:05 deploy." in texts  # thread reply pulled in
    assert "joined" not in texts  # channel_join filtered
    assert texts == sorted(texts, key=lambda t: [m["ts"] for m in messages if m["text"] == t][0])
    assert [m["ts"] for m in messages] == sorted(m["ts"] for m in messages)


def test_fetch_history_retries_rate_limit():
    client = FakeSlackClient(rate_limit_first=True)
    messages = fetch_history(client, "C123")

    assert client.history_calls == 2  # 429 then success
    assert messages


def test_happy_path_uploads_draft_with_cost_summary(tmp_path):
    client = FakeSlackClient(replies=_replies())
    responses = []
    ledger = tmp_path / "ledger.jsonl"

    handle_rca_command(client, _command(), responses.append, None, ledger, llm_client=TemplateClient())

    assert len(client.uploads) == 1
    upload = client.uploads[0]
    assert upload["filename"] == "inc-test-rca.md"
    assert "tokens" in upload["initial_comment"]  # cost surfaced to the channel
    assert "gap(s) flagged" in upload["initial_comment"]
    # permalinks attached to live messages
    assert "https://acme.slack.com/archives/C123/p1740000000000100" in upload["content"]
    entry = json.loads(ledger.read_text().splitlines()[0])
    assert entry["workspace"] == "acme" and entry["requested_by"] == "priya"


def test_section_argument_returns_single_section_no_upload(tmp_path):
    client = FakeSlackClient()
    responses = []

    handle_rca_command(
        client, _command(text="root_cause"), responses.append, None, tmp_path / "l.jsonl", llm_client=TemplateClient()
    )

    assert client.uploads == []
    assert any("Root Cause" in r for r in responses)


def test_unknown_section_rejected_before_any_work(tmp_path):
    client = FakeSlackClient()
    responses = []

    handle_rca_command(client, _command(text="bogus"), responses.append, None, tmp_path / "l.jsonl")

    assert client.history_calls == 0
    assert any("Unknown section" in r for r in responses)


def test_empty_channel_reports_nothing_to_draft(tmp_path):
    client = FakeSlackClient(messages=[])
    responses = []

    handle_rca_command(client, _command(), responses.append, None, tmp_path / "l.jsonl", llm_client=TemplateClient())

    assert any("nothing to draft" in r for r in responses)
    assert client.uploads == []


def test_generation_failure_reported_and_reraised(tmp_path):
    class ExplodingClient:
        def run_agent(self, *args, **kwargs):
            raise RuntimeError("model unavailable")

        complete = run_agent  # cover both pipeline client protocols

    responses = []
    with pytest.raises(RuntimeError):
        handle_rca_command(
            FakeSlackClient(), _command(), responses.append, None, tmp_path / "l.jsonl", llm_client=ExplodingClient()
        )
    assert any("failed: model unavailable" in r for r in responses)
    assert "C123" not in handlers._inflight  # guard released on failure


def test_inflight_guard_blocks_concurrent_run(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class SlowClient(FakeSlackClient):
        def conversations_history(self, channel, cursor=None, limit=200):
            started.set()
            release.wait(timeout=5)
            return super().conversations_history(channel, cursor, limit)

    slow, responses_a, responses_b = SlowClient(), [], []
    thread = threading.Thread(
        target=handle_rca_command,
        args=(slow, _command(), responses_a.append, None, tmp_path / "l.jsonl"),
        kwargs={"llm_client": TemplateClient()},
    )
    thread.start()
    started.wait(timeout=5)

    handle_rca_command(FakeSlackClient(), _command(), responses_b.append, None, tmp_path / "l.jsonl")
    release.set()
    thread.join(timeout=10)

    assert any("already in progress" in r for r in responses_b)
    assert len(slow.uploads) == 1  # first run completed normally


class CanvasClient(FakeSlackClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.canvases = []

    def conversations_canvases_create(self, **kwargs):
        self.canvases.append(kwargs)


def test_canvas_preferred_file_fallback(tmp_path):
    canvas_client = CanvasClient()
    responses = []
    handle_rca_command(canvas_client, _command(), responses.append, None, tmp_path / "l.jsonl", llm_client=TemplateClient())
    assert len(canvas_client.canvases) == 1
    assert canvas_client.canvases[0]["document_content"]["type"] == "markdown"
    assert canvas_client.uploads == []
    assert any("canvas" in r for r in responses)

    plain_client = FakeSlackClient()  # no canvas API -> file upload fallback
    handle_rca_command(plain_client, _command(channel_id="C999"), (lambda _: None), None, tmp_path / "l.jsonl", llm_client=TemplateClient())
    assert len(plain_client.uploads) == 1


def test_heartbeat_reports_message_and_reply_counts(tmp_path):
    responses = []
    handle_rca_command(FakeSlackClient(replies=_replies()), _command(), responses.append, None, tmp_path / "l.jsonl", llm_client=TemplateClient())
    assert any("Pulled 4 messages (1 thread replies)" in r for r in responses)


def test_workspace_token_parsing():
    from rca_service.app import parse_workspace_tokens

    assert parse_workspace_tokens(None) == {}
    assert parse_workspace_tokens('{"T1": "xoxb-a", "T2": "xoxb-b"}') == {"T1": "xoxb-a", "T2": "xoxb-b"}
    with pytest.raises(ValueError):
        parse_workspace_tokens('["not", "a", "map"]')


def test_publish_gate_and_promotion(tmp_path):
    from click.testing import CliRunner

    from rca_service.cli import main as cli_main

    draft = tmp_path / "inc-1-rca.md"
    draft.write_text("# RCA: inc-1\n\n> **DRAFT — pending human review.** x\n\nBody.\n\n[GAP: logs missing]\n")
    runner = CliRunner()

    blocked = runner.invoke(cli_main, ["publish", str(draft), "--approved-by", "priya", "--published-dir", str(tmp_path / "pub")])
    assert blocked.exit_code != 0 and "GAP" in blocked.output

    ok = runner.invoke(cli_main, ["publish", str(draft), "--approved-by", "priya", "--ack-gaps", "--published-dir", str(tmp_path / "pub")])
    assert ok.exit_code == 0
    published = (tmp_path / "pub" / "inc-1-rca.md").read_text()
    assert "approved by priya" in published and "DRAFT" not in published
