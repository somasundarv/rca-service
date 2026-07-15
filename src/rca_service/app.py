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


def parse_workspace_tokens(raw: str | None) -> dict[str, str]:
    """WORKSPACE_TOKENS='{"T123": "xoxb-…", …}' — per-team bot tokens for
    multi-workspace deployments. Empty/unset means single-workspace mode."""
    import json

    if not raw:
        return {}
    tokens = json.loads(raw)
    if not isinstance(tokens, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in tokens.items()
    ):
        raise ValueError("WORKSPACE_TOKENS must be a JSON object of team_id -> bot token")
    return tokens


def create_app(evidence_root: str | Path | None = None, ledger_path: str | Path = DEFAULT_LEDGER):
    """Build the Bolt app. `evidence_root/<channel-name>/` may hold the
    non-Slack artifacts (tickets.yaml, alerts.yaml, ...) for an incident.

    Single-workspace: SLACK_BOT_TOKEN. Multi-workspace: WORKSPACE_TOKENS maps
    team_id -> bot token and requests are authorized per team."""
    from slack_bolt import App

    workspace_tokens = parse_workspace_tokens(os.environ.get("WORKSPACE_TOKENS"))
    if workspace_tokens:
        from slack_bolt.authorization import AuthorizeResult
        from slack_sdk import WebClient

        def authorize(enterprise_id, team_id, logger):
            token = workspace_tokens.get(team_id)
            if token is None:
                raise PermissionError(f"No bot token configured for workspace {team_id}")
            auth = WebClient(token=token).auth_test()
            return AuthorizeResult.from_auth_test_response(auth_test_response=auth, bot_token=token)

        app = App(authorize=authorize)
    else:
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
