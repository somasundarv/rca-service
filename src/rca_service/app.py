"""Slack Bolt app: /rca in an incident channel drafts the postmortem.

Requires the 'slack' extra (pip install -e .[slack]) plus SLACK_BOT_TOKEN and
SLACK_APP_TOKEN (Socket Mode). Everything Slack-specific lives here; the
service core stays importable and testable without the SDK.
"""

from __future__ import annotations

import os
from pathlib import Path

from .service import generate_rca
from .slack_source import fetch_history
from .usage import record_usage

DEFAULT_LEDGER = Path("usage") / "ledger.jsonl"


def create_app(evidence_root: str | Path | None = None, ledger_path: str | Path = DEFAULT_LEDGER):
    """Build the Bolt app. `evidence_root/<channel-name>/` may hold the
    non-Slack artifacts (tickets.yaml, alerts.yaml, ...) for an incident."""
    from slack_bolt import App

    app = App(token=os.environ["SLACK_BOT_TOKEN"])

    @app.command("/rca")
    def handle_rca(ack, command, client, respond):
        ack("Drafting the RCA from this channel's history — a few moments.")

        channel_id = command["channel_id"]
        channel_name = command.get("channel_name", channel_id)
        messages = fetch_history(client, channel_id)
        if not messages:
            respond("No channel history found — nothing to draft from.")
            return

        evidence_dir = None
        if evidence_root is not None:
            candidate = Path(evidence_root) / channel_name
            evidence_dir = candidate if candidate.is_dir() else None

        try:
            result = generate_rca(channel_name, messages, evidence_dir=evidence_dir)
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

        client.files_upload_v2(
            channel=channel_id,
            filename=f"{channel_name}-rca.md",
            content=result.draft,
            initial_comment=(
                f"RCA draft for *{channel_name}* — {result.gap_count} gap(s) flagged. "
                "Review before publishing."
            ),
        )

    return app


def main() -> None:
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    app = create_app(evidence_root=os.environ.get("RCA_EVIDENCE_ROOT"))
    SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()


if __name__ == "__main__":
    main()
