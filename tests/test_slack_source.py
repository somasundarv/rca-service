from rca_service.slack_source import evidence_from_messages


def test_fixture_shape_iso_timestamps():
    messages = [
        {"timestamp": "2026-03-04T09:13:00Z", "user": "@oncall-bot", "text": "Paging payments-team."},
        {"timestamp": "2026-03-04T09:15:00Z", "user": "@priya", "text": "Acking."},
    ]
    evidence = evidence_from_messages(messages)

    assert evidence.available
    assert [e.text for e in evidence.events] == ["@oncall-bot: Paging payments-team.", "@priya: Acking."]
    assert "@oncall-bot, @priya" in evidence.context


def test_slack_api_shape_epoch_ts_and_ordering():
    messages = [
        {"ts": "1740000120.000200", "user": "U02", "text": "second"},
        {"ts": "1740000060.000100", "user": "U01", "text": "first"},
    ]
    evidence = evidence_from_messages(messages)

    assert [e.text for e in evidence.events] == ["U01: first", "U02: second"]


def test_empty_and_malformed_messages_skipped():
    messages = [
        {"user": "U01", "text": "no timestamp"},
        {"ts": "1740000060.0", "user": "U01", "text": "   "},
        {"ts": "1740000060.0", "user": "U01", "text": "kept"},
    ]
    evidence = evidence_from_messages(messages)

    assert len(evidence.events) == 1
    assert evidence.events[0].text == "U01: kept"


def test_no_messages_means_unavailable():
    evidence = evidence_from_messages([])
    assert not evidence.available
    assert evidence.events == []
