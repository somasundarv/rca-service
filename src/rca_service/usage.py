"""Per-workspace usage ledger — the metering seed for a paid service.

One JSON line per generated draft: who ran it, where, token cost, gap count.
Append-only file so a cron/billing job can aggregate without a database.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .service import ServiceResult


def record_usage(
    ledger_path: str | Path,
    workspace: str,
    channel: str,
    requested_by: str,
    result: ServiceResult,
) -> dict:
    entry = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "workspace": workspace,
        "channel": channel,
        "requested_by": requested_by,
        "incident": result.incident,
        "input_tokens": result.run.ledger.total_input,
        "output_tokens": result.run.ledger.total_output,
        "gaps": result.gap_count,
    }
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        handle.write(json.dumps(entry) + "\n")
    return entry
