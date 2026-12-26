"""Puts untrusted text into Markdown without letting it act.

The model writes explanations after reading logs that anyone may have influenced. So its text must
not notify people, close issues, add links or change the layout of a pull request.
"""

import re

INVISIBLE_SPACE = "\u200b"
CODE = re.compile(r"(`[^`\n]+`)")
MENTIONS_AND_LINKS = re.compile(r"@(?=\w)|#(?=\d)|\bGH-(?=\d)|://|\bwww\.")
LAYOUT = re.compile(r"^(\s*)(#|>|```|~~~|---|===)", re.MULTILINE)
MAX_PROSE = 2_000


def prose(text: str) -> str:
    """Show text as plain words. Code in `backticks` stays as it is, because it can't act."""
    parts = CODE.split(text.strip()[:MAX_PROSE])
    parts[::2] = [_disarm(part) for part in parts[::2]]
    return "".join(parts)


def _disarm(text: str) -> str:
    text = text.replace("<", "&lt;")
    text = MENTIONS_AND_LINKS.sub(lambda match: match.group() + INVISIBLE_SPACE, text)
    return LAYOUT.sub(r"\1\\\2", text)


def code_block(text: str, language: str = "") -> str:
    """Fence text with more backticks than it contains, so that it can't end the block."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def details(summary: str, body: str) -> str:
    return f"<details>\n<summary>{summary}</summary>\n\n{body}\n\n</details>"
