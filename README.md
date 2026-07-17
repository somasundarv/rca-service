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

- **Slack evidence is live and complete** — channel history **plus every
  thread's replies** (incident discussion lives in threads) is mapped straight
  to the pipeline's evidence model (`slack_source.py`), no export step. Both
  the Web API message shape and the export/fixture shape are accepted.
  Join/leave noise is filtered; rate limits are retried honoring Retry-After;
  every live message carries an **archive permalink**, so each timeline entry
  in the draft is click-to-verify.
- **Section regeneration** — `/rca root_cause` re-runs with current evidence
  and returns just that section inline: the "new evidence landed after the
  draft" loop without re-reviewing the whole document.
- **Concurrency-safe** — a per-channel in-flight guard stops double-billed
  duplicate runs; ledger appends take an exclusive lock.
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
Draft written to /home/you/rca-service/drafts/inc-checkout-errors-rca.md
Gaps flagged: 0 | tokens: 5348 in / 209 out
Usage recorded in /home/you/rca-service/usage/ledger.jsonl
```

Without `ANTHROPIC_API_KEY` a deterministic template client runs the identical
pipeline (same stages, same gap flags, same ledger) — which is what CI runs.
With the key set, stages run as real tool-use agent loops.

### Slack app

Create the app in one step: import `slack-app-manifest.yaml` at
https://api.slack.com/apps → *Create New App → From an app manifest*, install
to the workspace, then:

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
