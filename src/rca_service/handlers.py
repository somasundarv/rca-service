"""The /rca command logic, SDK-free so it is fully testable with fakes.

`app.py` wires this into Bolt; everything observable about the command —
in-flight guard, evidence fetch, generation, metering, delivery, failure
reporting — lives here.

`/rca` drafts the full RCA. `/rca <section>` (any pipeline stage name, e.g.
root_cause or runbook_updates) still runs the full pipeline — later sections
depend on earlier ones — but delivers just that section, for the "regenerate
root cause after new evidence landed" loop.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable

from rca_generator.stages import STAGES

from .service import ServiceResult, generate_rca
from .slack_source import evidence_from_messages, fetch_history
from .usage import record_usage

_inflight: set[str] = set()
_inflight_lock = threading.Lock()

# Derived from the pipeline so new stages (e.g. runbook_updates) are
# addressable via `/rca <section>` without touching this service.
SECTIONS = tuple(stage.name for stage in STAGES)


def _summary_comment(result: ServiceResult) -> str:
    ledger = result.run.ledger
    excerpt = result.run.section("executive_summary").text.strip().replace("\n", " ")
    if len(excerpt) > 280:
        excerpt = excerpt[:277] + "…"
    return (
        f"RCA draft for *{result.incident}* — {result.gap_count} gap(s) flagged, "
        f"{ledger.total_input + ledger.total_output} tokens.\n> {excerpt}\n"
        "Review every section (evidence permalinks inline) before publishing."
    )


def _deliver_draft(
    client: Any, channel_id: str, channel_name: str, result: ServiceResult, respond: Callable[[str], Any]
) -> None:
    """Prefer a channel Canvas (renders natively in Slack); fall back to a
    markdown file upload when the workspace/token can't create canvases."""
    comment = _summary_comment(result)
    try:
        client.conversations_canvases_create(
            channel_id=channel_id,
            document_content={"type": "markdown", "markdown": result.draft},
        )
        respond(comment + "\nDraft added as this channel's canvas.")
    except Exception:
        client.files_upload_v2(
            channel=channel_id,
            filename=f"{channel_name}-rca.md",
            content=result.draft,
            initial_comment=comment,
        )


def handle_rca_command(
    client: Any,
    command: dict[str, Any],
    respond: Callable[[str], Any],
    evidence_root: str | Path | None,
    ledger_path: str | Path,
    llm_client: Any | None = None,
) -> None:
    channel_id = command["channel_id"]
    channel_name = command.get("channel_name", channel_id)
    section = command.get("text", "").strip() or None
    if section and section not in SECTIONS:
        respond(f"Unknown section '{section}'. One of: {', '.join(SECTIONS)} — or no argument for the full draft.")
        return

    with _inflight_lock:
        if channel_id in _inflight:
            respond("An RCA run is already in progress for this channel — hang tight.")
            return
        _inflight.add(channel_id)

    try:
        messages = fetch_history(client, channel_id)
        if not messages:
            respond("No channel history found — nothing to draft from.")
            return
        # Heartbeat: generation takes minutes with a real model; the requester
        # should know the run is alive and what it's working with.
        replies = sum(1 for m in messages if m.get("thread_ts") and m.get("thread_ts") != m.get("ts"))
        respond(
            f"Pulled {len(messages)} messages ({replies} thread replies). "
            f"Generating the {'full draft' if not section else section + ' section'} — a few minutes with a live model."
        )

        evidence_dir = None
        if evidence_root is not None:
            candidate = Path(evidence_root) / channel_name
            evidence_dir = candidate if candidate.is_dir() else None

        team_domain = command.get("team_domain")
        slack_evidence = evidence_from_messages(messages, channel_id=channel_id, team_domain=team_domain)

        try:
            result = generate_rca(
                channel_name,
                messages,
                evidence_dir=evidence_dir,
                client=llm_client,
                slack_evidence=slack_evidence,
            )
        except Exception as error:  # surface failure to the requester, never silence it
            respond(f"RCA generation failed: {error}")
            raise

        record_usage(
            ledger_path,
            workspace=command.get("team_domain", "unknown"),
            channel=channel_name,
            requested_by=command.get("user_name", "unknown"),
            result=result,
        )

        if section:
            picked = result.run.section(section)
            respond(f"*{picked.stage.title}* (regenerated with current evidence)\n\n{picked.text}")
        else:
            _deliver_draft(client, channel_id, channel_name, result, respond)
    finally:
        with _inflight_lock:
            _inflight.discard(channel_id)
