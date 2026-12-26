"""Tracking events from carrier feeds."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Event:
    at: datetime
    status: str


def parse_event(line: str) -> Event:
    """Parse one feed line, such as `2026-03-01T09:30:00+02:00;delivered`."""
    at, status = line.split(";", maxsplit=1)
    return Event(at=datetime.fromisoformat(at), status=status.strip())
