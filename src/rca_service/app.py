"""Slack Bolt wiring: /rca in an incident channel drafts the postmortem.

Requires the 'slack' extra (pip install -e .[slack]) plus SLACK_BOT_TOKEN and
SLACK_APP_TOKEN (Socket Mode). All command logic lives in handlers.py, which
is SDK-free and fully tested; this module only adapts it to Bolt. Import
`slack-app-manifest.yaml` at api.slack.com to create the app in one step.
"""

from __future__ import annotations

import os
from pathlib import Path

from .handlers import handle_rca_command

DEFAULT_LEDGER = Path("usage") / "ledger.jsonl"


def create_app(evidence_root: str | Path | None = None, ledger_path: str | Path = DEFAULT_LEDGER):
    """Build the Bolt app. `evidence_root/<channel-name>/` may hold the
    non-Slack artifacts (tickets.yaml, alerts.yaml, ...) for an incident."""
    from slack_bolt import App

    app = App(token=os.environ["SLACK_BOT_TOKEN"])

    @app.command("/rca")
    def handle_rca(ack, command, client, respond):
        ack("Drafting the RCA from this channel's history — a few moments.")
        handle_rca_command(client, command, respond, evidence_root, ledger_path)

    return app


def main() -> None:
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    app = create_app(evidence_root=os.environ.get("RCA_EVIDENCE_ROOT"))
    SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"]).start()


if __name__ == "__main__":
    main()
