# rca-service

Postmortem-as-a-Service: a Slack app that turns an incident channel into a
structured, reviewed RCA draft in minutes. Type `/rca` in the incident channel;
the bot pulls the channel history, runs the
[rca-generator](https://github.com/somasundarv/rca-generator) agentic pipeline
over it (plus any ticket/monitoring/log artifacts), and posts the draft back to
the channel with every evidence gap flagged.

## Why this exists

Writing the postmortem after a P1 takes engineers 24–48 hours, and the
information already exists in the incident channel, the tickets, and the
dashboards. rca-generator solved the assembly problem as a CLI; this service
puts it where incidents actually live — Slack — and adds the seams a paid
product needs (per-workspace usage metering, per-channel evidence layout).

## Architecture

```mermaid
flowchart LR
    A["/rca in incident channel"] --> B["Bolt app (Socket Mode)"]
    B --> C["channel history → slack evidence"]
    B --> D["evidence_root/&lt;channel&gt;/<br/>tickets.yaml, alerts.yaml, logs.txt"]
    C & D --> E["rca-generator pipeline<br/>5 staged agents + gap flags"]
    E --> F["draft .md posted to channel<br/>+ usage ledger entry"]
```

- **Slack evidence is live** — the channel history is mapped straight to the
  pipeline's evidence model (`slack_source.py`), no export step. Both the Web
  API message shape and the export/fixture shape are accepted.
- **Other sources are drop-in files** — put `tickets.yaml`, `alerts.yaml`,
  `metrics_summary.yaml`, `logs.txt` under `evidence_root/<channel-name>/` and
  the pipeline's own connectors pick them up. Missing files become explicit
  `[GAP: …]` flags in the draft, never fabricated sections.
- **Usage metering from day one** — every draft appends a JSON line
  (workspace, channel, requester, tokens, gaps) to `usage/ledger.jsonl`
  (`usage.py`). That is the billing seed: aggregate it, don't re-architect.
- **Slack stays at the edge** — `service.py` is importable and fully testable
  with zero Slack SDK, credentials, or network. The Bolt app (`app.py`) is a
  thin adapter behind the `slack` extra.

## Usage

### Offline demo (no credentials)

```bash
pip install -e .
rca-service demo --channel-dir fixtures/inc-checkout-errors
```

```
Draft written to drafts/inc-checkout-errors-rca.md
Gaps flagged: 0 | tokens: 4220 in / 177 out
Usage recorded in usage/ledger.jsonl
```

Without `ANTHROPIC_API_KEY` a deterministic template client runs the identical
pipeline (same stages, same gap flags, same ledger) — which is what CI runs.
With the key set, stages run as real tool-use agent loops.

### Slack app

```bash
pip install -e .[slack,anthropic]
export SLACK_BOT_TOKEN=xoxb-…   # scopes: commands, channels:history, files:write
export SLACK_APP_TOKEN=xapp-…   # Socket Mode
export ANTHROPIC_API_KEY=…
export RCA_EVIDENCE_ROOT=./evidence   # optional per-channel artifacts
rca-service serve
```

Then `/rca` in any channel the bot is in. The draft lands as a markdown file in
the channel thread with the gap count in the comment.

## Tests

```bash
pip install -e .[dev]
pytest -q
ruff check .
```
