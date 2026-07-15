# rca-service — Service Specification

Spec-first, like the pipeline it wraps: this file pins down what the service
does before code. `src/rca_service/` implements this spec; behavior not
described here is out of scope.

## Problem statement

rca-generator produces evidence-grounded RCA drafts, but as a CLI it lives
outside the incident workflow. Engineers run incidents in Slack; the RCA
should start there too, with zero export/copy steps.

## Goals

1. `/rca` in an incident channel produces the draft in that channel, minutes
   after resolution, from the history that is already there.
2. Non-Slack evidence (tickets, alerts, metrics, logs) attaches per channel by
   convention (`evidence_root/<channel>/`), not per-request configuration.
3. Every run is metered per workspace/channel/requester — the billing seed.
4. The service core runs and tests offline: Slack and Anthropic are optional
   extras at the edges, never requirements of the core.

## Non-goals

- Re-implementing any pipeline logic: stages, gap detection, the report
  contract, and the review gate belong to rca-generator.
- Multi-tenant auth/billing UI. The ledger records what billing needs;
  aggregation and payment are later work.
- Publishing workflow (Confluence/Drive). The draft lands in Slack; promotion
  still goes through `rca-generator publish`.

## Behavior

| Step | What happens |
|---|---|
| `/rca` received | ACK immediately (Slack 3s deadline), then work |
| Fetch | Channel history via `conversations_history`, oldest-first, ≤500 messages |
| Evidence | History → slack evidence in-memory; other connectors read `evidence_root/<channel>/` if present, else `available=False` → structural `[GAP]` |
| Generate | `run_pipeline` with AnthropicClient (key set) or TemplateClient |
| Deliver | Draft uploaded to the channel as `<channel>-rca.md`, gap count in comment |
| Meter | JSONL entry appended: at, workspace, channel, requested_by, incident, tokens in/out, gaps |

## Quality gates

- Empty channel → explicit "nothing to draft from" response, no empty draft.
- Malformed messages (no timestamp, blank text) are skipped, never crash a run.
- Offline determinism: full test suite and demo run with no network, no
  credentials, no Slack SDK installed.

## Money model (seed)

Per-seat or per-incident. The ledger already captures per-incident token cost
and volume per workspace — enough to price either way from real usage data.
