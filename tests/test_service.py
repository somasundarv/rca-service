import json
from pathlib import Path

from rca_generator.llm import TemplateClient

from rca_service.service import gather_evidence, generate_rca
from rca_service.usage import record_usage

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "inc-checkout-errors"


def _messages() -> list[dict]:
    return json.loads((FIXTURE / "messages.json").read_text())["messages"]


def test_generate_rca_from_fixture_channel_offline():
    result = generate_rca("inc-checkout-errors", _messages(), evidence_dir=FIXTURE, client=TemplateClient())

    assert result.incident == "inc-checkout-errors"
    assert result.gap_count == 0  # full fixture: every source available
    for heading in ("## Executive Summary", "## Root Cause", "## Data Gaps"):
        assert heading in result.draft
    assert "DRAFT — pending human review" in result.draft


def test_channel_only_run_flags_missing_sources():
    result = generate_rca("inc-slack-only", _messages(), evidence_dir=None, client=TemplateClient())

    assert result.gap_count > 0
    assert "[GAP:" in result.draft
    # slack itself came from the channel, so no slack gap
    assert not any("no slack data" in gap for gap in result.run.gaps)


def test_gather_evidence_prefers_live_channel_over_files():
    evidence = gather_evidence(_messages(), FIXTURE)

    # every registered connector present, however many the pipeline grows to
    from rca_generator.connectors import REGISTRY

    assert set(evidence) == {c.name for c in REGISTRY}
    assert {"slack", "jira", "monitoring", "logs", "runbooks"} <= set(evidence)
    assert evidence["slack"].available
    assert "@priya" in evidence["slack"].context  # from messages, not slack_thread.json
    assert evidence["jira"].available  # from fixture files


def test_usage_ledger_appends_jsonl(tmp_path):
    result = generate_rca("inc-1", _messages(), client=TemplateClient())
    ledger = tmp_path / "ledger.jsonl"

    record_usage(ledger, workspace="acme", channel="inc-1", requested_by="priya", result=result)
    record_usage(ledger, workspace="acme", channel="inc-1", requested_by="marco", result=result)

    lines = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert len(lines) == 2
    assert lines[0]["workspace"] == "acme"
    assert lines[0]["input_tokens"] > 0
    assert lines[1]["requested_by"] == "marco"
