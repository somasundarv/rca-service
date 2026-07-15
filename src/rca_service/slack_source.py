"""Turn Slack channel history into rca-generator evidence.

Accepts both the Slack Web API message shape (epoch `ts`, user ids) and the
fixture/export shape (ISO `timestamp`, display names), so the same code path
serves live workspaces and offline demos. Produces the `Evidence` object the
rca-generator pipeline consumes — no intermediate files.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from rca_generator.connectors import Evidence
from rca_generator.timeline import TimelineEvent


def _parse_ts(message: dict[str, Any]) -> datetime | None:
    if "timestamp" in message:  # export/fixture shape: ISO 8601
        return datetime.fromisoformat(str(message["timestamp"]).replace("Z", "+00:00"))
    if "ts" in message:  # Slack Web API shape: epoch seconds string
        return datetime.fromtimestamp(float(message["ts"]), tz=timezone.utc)
    return None


def evidence_from_messages(messages: list[dict[str, Any]]) -> Evidence:
    """Map channel messages to the slack Evidence the pipeline expects."""
    events: list[TimelineEvent] = []
    users: set[str] = set()
    for message in messages:
        ts = _parse_ts(message)
        text = message.get("text", "").strip()
        if ts is None or not text:
            continue
        user = str(message.get("user", "unknown"))
        users.add(user)
        events.append(TimelineEvent(timestamp=ts, source="slack", text=f"{user}: {text}"))

    events.sort(key=lambda e: e.timestamp)
    context = f"Incident-channel participants: {', '.join(sorted(users))}" if users else ""
    return Evidence(source="slack", available=bool(events), events=events, context=context)


def fetch_history(client: Any, channel_id: str, limit: int = 500) -> list[dict[str, Any]]:
    """Pull channel history via a Slack WebClient (oldest first).

    `client` is a slack_sdk WebClient; typed as Any so offline installs never
    import the SDK.
    """
    messages: list[dict[str, Any]] = []
    cursor = None
    while True:
        response = client.conversations_history(
            channel=channel_id, cursor=cursor, limit=min(limit - len(messages), 200)
        )
        messages.extend(response["messages"])
        cursor = response.get("response_metadata", {}).get("next_cursor")
        if not cursor or len(messages) >= limit:
            break
    return list(reversed(messages))  # Slack returns newest first
