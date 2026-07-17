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

    click.echo(f"Draft written to {draft_path.resolve()}")
    click.echo(
        f"Gaps flagged: {result.gap_count} | tokens: {entry['input_tokens']} in / {entry['output_tokens']} out"
    )
    click.echo(f"Usage recorded in {Path(ledger).resolve()}")


@main.command()
def serve() -> None:
    """Start the Slack Socket Mode app (SLACK_BOT_TOKEN + SLACK_APP_TOKEN required)."""
    from .app import main as run_app

    run_app()


@main.command()
@click.argument("draft_path", type=click.Path(exists=True, dir_okay=False))
@click.option("--approved-by", required=True, help="Named reviewer signing off on the draft.")
@click.option("--ack-gaps", is_flag=True, help="Publish even though the draft still contains [GAP: ...] flags.")
@click.option("--published-dir", type=click.Path(file_okay=False), default="published", show_default=True)
def publish(draft_path: str, approved_by: str, ack_gaps: bool, published_dir: str) -> None:
    """Promote a reviewed draft to the published record (the human review gate).

    Same gate as `rca-generator publish`, surfaced here so draft-to-published
    is one tool's workflow."""
    from datetime import datetime, timezone

    text = Path(draft_path).read_text()
    if "[GAP:" in text and not ack_gaps:
        raise click.ClickException(
            "Draft still contains [GAP: ...] flags. Resolve them or pass --ack-gaps."
        )

    lines = [line for line in text.splitlines() if not line.startswith("> **DRAFT")]
    approved = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    body = "\n".join(lines).rstrip() + f"\n\n---\n_Reviewed and approved by {approved_by} on {approved}._\n"

    out_dir = Path(published_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / Path(draft_path).name
    out_path.write_text(body)
    click.echo(f"Published to {out_path} (approved by {approved_by})")


if __name__ == "__main__":
    main()
