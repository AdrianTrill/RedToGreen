"""Prepares text for the model."""

import secrets

HEAD_SHARE = 0.2


def excerpt(text: str, limit: int) -> str:
    """Shorten text by cutting out its middle. Most is kept at the end, where errors usually are."""
    if len(text) <= limit:
        return text
    head = int(limit * HEAD_SHARE)
    tail = limit - head
    return f"{text[:head]}\n[{len(text) - limit} characters left out]\n{text[-tail:]}"


def with_line_endings_of(text: str, piece: str) -> str:
    """Write a piece with Windows line endings if the text has them. Models never do that."""
    return piece.replace("\n", "\r\n") if "\r\n" in text and "\r" not in piece else piece


def untrusted(name: str, text: str) -> str:
    """Mark text that comes from the project. Its author can't guess the marker and fake its end."""
    marker = f"{name}-{secrets.token_hex(4)}"
    return f"<{marker}>\n{text}\n</{marker}>"
