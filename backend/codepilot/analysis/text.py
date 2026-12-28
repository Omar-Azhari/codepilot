"""Small helpers for human-readable rule messages."""

from __future__ import annotations

import re

_TICKS = re.compile(r"`+")


def code_span(text: str) -> str:
    """Wrap `text` as a Markdown inline code span that survives backticks inside it.

    Repository content (template literals, shell commands) often contains backticks; a plain
    single-backtick span would end early. Following CommonMark, the fence is one backtick
    longer than the longest run inside, padded with a space when the text starts or ends with one.
    """
    longest = max((len(m.group(0)) for m in _TICKS.finditer(text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"
