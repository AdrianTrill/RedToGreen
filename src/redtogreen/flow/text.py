"""Prepares text for the model."""

import re
import secrets

HEAD_SHARE = 0.2
ESCAPE_CODES = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
TIMESTAMPS = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?", re.MULTILINE)


def clean_log(log: str) -> str:
    """Remove the colors and timestamps that GitHub adds to every line."""
    return TIMESTAMPS.sub("", ESCAPE_CODES.sub("", log)).replace("\r\n", "\n")


def excerpt(text: str, limit: int) -> str:
    """Shorten text by cutting out its middle. Most is kept at the end, where errors usually are."""
    if len(text) <= limit:
        return text
    head = int(limit * HEAD_SHARE)
    tail = limit - head
    return f"{text[:head]}\n[{len(text) - limit} characters left out]\n{text[-tail:]}"


def untrusted(name: str, text: str) -> str:
    """Mark text that comes from the project. Its author can't guess the marker and fake its end."""
    marker = f"{name}-{secrets.token_hex(4)}"
    return f"<{marker}>\n{text}\n</{marker}>"
