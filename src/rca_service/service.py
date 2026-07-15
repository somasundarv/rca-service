"""Core service: channel messages in, reviewed-ready RCA draft out.

Wraps the rca-generator pipeline: slack evidence comes straight from the
channel messages, and the remaining sources (jira, monitoring, logs) come from
an optional evidence directory using rca-generator's own file connectors — a
missing source becomes a [GAP] flag in the draft, exactly as in the pipeline.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rca_generator.connectors import REGISTRY, Evidence
from rca_generator.llm import TemplateClient
from rca_generator.pipeline import RunResult, run_pipeline
from rca_generator.report import render_draft

from .slack_source import evidence_from_messages


@dataclass
class ServiceResult:
    incident: str
    draft: str
    run: RunResult

    @property
    def gap_count(self) -> int:
        return len(self.run.gaps)


def build_client(model: str = "claude-sonnet-5") -> Any:
    """AnthropicClient when a key is configured, deterministic template otherwise."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if api_key:
        from rca_generator.llm import AnthropicClient

        return AnthropicClient(model=model, api_key=api_key)
    return TemplateClient()


def gather_evidence(
    messages: list[dict[str, Any]],
    evidence_dir: str | Path | None,
    slack_evidence: Evidence | None = None,
) -> dict[str, Evidence]:
    """Slack from the live channel; every other connector from files if present.

    `slack_evidence` lets the caller supply pre-built slack evidence (e.g. with
    permalinks attached); otherwise it is derived from `messages`."""
    evidence: dict[str, Evidence] = {}
    directory = Path(evidence_dir) if evidence_dir else None
    for connector in REGISTRY:
        if connector.name == "slack":
            evidence["slack"] = slack_evidence or evidence_from_messages(messages)
        elif directory is not None:
            evidence[connector.name] = connector.fetch(directory)
        else:
            evidence[connector.name] = Evidence(source=connector.name, available=False)
    return evidence


def generate_rca(
    incident: str,
    messages: list[dict[str, Any]],
    evidence_dir: str | Path | None = None,
    client: Any | None = None,
    slack_evidence: Evidence | None = None,
) -> ServiceResult:
    evidence = gather_evidence(messages, evidence_dir, slack_evidence=slack_evidence)
    run = run_pipeline(incident, evidence, client or build_client())
    return ServiceResult(incident=incident, draft=render_draft(run), run=run)
