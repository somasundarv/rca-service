from __future__ import annotations

import json
from pathlib import Path

import click

from .service import generate_rca
from .usage import record_usage


@click.group()
def main() -> None:
    """Postmortem-as-a-Service: Slack app + offline demo for the RCA pipeline.

    `demo` drafts an RCA from a fixture channel with zero credentials;
    `serve` runs the Slack Socket Mode app (requires the 'slack' extra).
    """


@main.command()
@click.option(
    "--channel-dir",
    required=True,
    type=click.Path(exists=True, file_okay=False),
    help="Directory with messages.json (Slack history) and optional tickets.yaml, "
    "alerts.yaml, metrics_summary.yaml, logs.txt.",
)
@click.option("--name", "incident_name", default=None, help="Incident name (defaults to directory name).")
@click.option("--drafts-dir", type=click.Path(file_okay=False), default="drafts", show_default=True)
@click.option("--ledger", type=click.Path(dir_okay=False), default="usage/ledger.jsonl", show_default=True)
def demo(channel_dir: str, incident_name: str | None, drafts_dir: str, ledger: str) -> None:
    """Draft an RCA from a fixture channel — offline unless ANTHROPIC_API_KEY is set."""
    channel = Path(channel_dir)
    incident_name = incident_name or channel.name
    messages = json.loads((channel / "messages.json").read_text()).get("messages", [])

    result = generate_rca(incident_name, messages, evidence_dir=channel)
    entry = record_usage(ledger, workspace="demo", channel=incident_name, requested_by="cli", result=result)

    out_dir = Path(drafts_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    draft_path = out_dir / f"{incident_name}-rca.md"
    draft_path.write_text(result.draft + "\n")

    click.echo(f"Draft written to {draft_path}")
    click.echo(
        f"Gaps flagged: {result.gap_count} | tokens: {entry['input_tokens']} in / {entry['output_tokens']} out"
    )
    click.echo(f"Usage recorded in {ledger}")


@main.command()
def serve() -> None:
    """Start the Slack Socket Mode app (SLACK_BOT_TOKEN + SLACK_APP_TOKEN required)."""
    from .app import main as run_app

    run_app()


if __name__ == "__main__":
    main()
