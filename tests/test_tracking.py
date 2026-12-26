from datetime import UTC, datetime

from parcels.tracking import parse_event


def test_event_has_a_time_and_a_status():
    event = parse_event("2026-03-01T09:30:00+02:00; delivered")

    assert event.at == datetime(2026, 3, 1, 7, 30, tzinfo=UTC)
    assert event.status == "delivered"
