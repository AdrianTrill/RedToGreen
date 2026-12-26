"""Tracking events from carrier feeds."""

from dataclasses import dataclass
from datetime import datetime

from dateutil import parser


@dataclass(frozen=True)
class Event:
    at: datetime
    status: str


def parse_event(line: str) -> Event:
    """Parse one feed line, such as `1 March 2026 09:30 +0200;delivered`."""
    at, status = line.split(";", maxsplit=1)
    return Event(at=parser.parse(at), status=status.strip())
