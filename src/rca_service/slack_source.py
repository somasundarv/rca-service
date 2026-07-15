"""Turn Slack channel history into rca-generator evidence.

Accepts both the Slack Web API message shape (epoch `ts`, user ids) and the
fixture/export shape (ISO `timestamp`, display names), so the same code path
serves live workspaces and offline demos. Produces the `Evidence` object the
rca-generator pipeline consumes — no intermediate files.

Live-fetch realities handled here, because incident channels are not tidy:
- The discussion lives in threads: `conversations_history` alone drops every
  reply, so each threaded parent gets a `conversations_replies` pass.
- Join/leave/topic noise is filtered out before it pollutes the timeline.
- Slack rate-limits (HTTP 429) are retried honoring Retry-After.
- Each live message gets an archive permalink appended, so every timeline
  entry in the draft is click-to-verify against the original message.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from rca_generator.connectors import Evidence
from rca_generator.timeline import TimelineEvent

# Housekeeping subtypes that carry no incident signal.
_SKIP_SUBTYPES = {
    "channel_join",
    "channel_leave",
    "channel_topic",
    "channel_purpose",
    "channel_name",
    "channel_archive",
    "channel_unarchive",
}

_MAX_RETRIES = 4


def _parse_ts(message: dict[str, Any]) -> datetime | None:
    if "timestamp" in message:  # export/fixture shape: ISO 8601
        return datetime.fromisoformat(str(message["timestamp"]).replace("Z", "+00:00"))
    if "ts" in message:  # Slack Web API shape: epoch seconds string
        return datetime.fromtimestamp(float(message["ts"]), tz=timezone.utc)
    return None


def _permalink(team_domain: str, channel_id: str, ts: str) -> str:
    return f"https://{team_domain}.slack.com/archives/{channel_id}/p{ts.replace('.', '')}"


def evidence_from_messages(
    messages: list[dict[str, Any]],
    channel_id: str | None = None,
    team_domain: str | None = None,
) -> Evidence:
    """Map channel messages to the slack Evidence the pipeline expects.

    With `channel_id` + `team_domain` (live mode), each event carries an
    archive permalink so draft reviewers can verify any cited message."""
    events: list[TimelineEvent] = []
    users: set[str] = set()
    for message in messages:
        if message.get("subtype") in _SKIP_SUBTYPES:
            continue
        ts = _parse_ts(message)
        text = message.get("text", "").strip()
        if ts is None or not text:
            continue
        user = str(message.get("user", message.get("bot_id", "unknown")))
        users.add(user)
        line = f"{user}: {text}"
        if channel_id and team_domain and "ts" in message:
            line += f" [link]({_permalink(team_domain, channel_id, message['ts'])})"
        events.append(TimelineEvent(timestamp=ts, source="slack", text=line))

    events.sort(key=lambda e: e.timestamp)
    context = f"Incident-channel participants: {', '.join(sorted(users))}" if users else ""
    return Evidence(source="slack", available=bool(events), events=events, context=context)


def _call_with_retry(method: Callable[..., Any], **kwargs: Any) -> Any:
    """Call a Slack API method, honoring Retry-After on HTTP 429."""
    for attempt in range(_MAX_RETRIES):
        try:
            return method(**kwargs)
        except Exception as error:
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None)
            if status != 429 or attempt == _MAX_RETRIES - 1:
                raise
            headers = getattr(response, "headers", {}) or {}
            time.sleep(int(headers.get("Retry-After", 1)))
    raise RuntimeError("unreachable")


def fetch_history(client: Any, channel_id: str, limit: int = 500) -> list[dict[str, Any]]:
    """Pull channel history plus every thread's replies, oldest first.

    `client` is a slack_sdk WebClient; typed as Any so offline installs never
    import the SDK.
    """
    messages: list[dict[str, Any]] = []
    cursor = None
    while True:
        response = _call_with_retry(
            client.conversations_history,
            channel=channel_id,
            cursor=cursor,
            limit=min(limit - len(messages), 200),
        )
        messages.extend(response["messages"])
        cursor = response.get("response_metadata", {}).get("next_cursor")
        if not cursor or len(messages) >= limit:
            break

    threaded = [m for m in messages if m.get("reply_count") and m.get("thread_ts") == m.get("ts")]
    for parent in threaded:
        response = _call_with_retry(
            client.conversations_replies, channel=channel_id, ts=parent["ts"], limit=200
        )
        # first reply entry repeats the parent — drop it
        messages.extend(m for m in response["messages"] if m.get("ts") != parent["ts"])

    messages = [m for m in messages if m.get("subtype") not in _SKIP_SUBTYPES]
    return sorted(messages, key=lambda m: float(m.get("ts", 0)))
