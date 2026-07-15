"""The /rca command logic, SDK-free so it is fully testable with fakes.

`app.py` wires this into Bolt; everything observable about the command —
in-flight guard, evidence fetch, generation, metering, delivery, failure
reporting — lives here.

`/rca` drafts the full RCA. `/rca <section>` (problem_statement, timeline,
root_cause, action_items, executive_summary) still runs the full pipeline —
later sections depend on earlier ones — but delivers just that section, for
the "regenerate root cause after new evidence landed" loop.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable

from .service import ServiceResult, generate_rca
from .slack_source import evidence_from_messages, fetch_history
from .usage import record_usage

_inflight: set[str] = set()
_inflight_lock = threading.Lock()

SECTIONS = ("problem_statement", "timeline", "root_cause", "action_items", "executive_summary")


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
            client.files_upload_v2(
                channel=channel_id,
                filename=f"{channel_name}-rca.md",
                content=result.draft,
                initial_comment=_summary_comment(result),
            )
    finally:
        with _inflight_lock:
            _inflight.discard(channel_id)
