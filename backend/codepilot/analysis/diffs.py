"""Pull request diffs as bounded row lists.

Row format (stored as JSON): {"t": "hunk"|"ctx"|"add"|"del", "o": old_line, "n": new_line, "s": text}
Text is always the masked text. Limits are enforced per file and in total; a truncated
file keeps its first rows and says so.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
CONTEXT_LINES = 3


@dataclass
class DiffResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    additions: int = 0
    deletions: int = 0
    total_rows: int = 0
    truncated: bool = False
    added_lines: set[int] = field(default_factory=set)
    first_added_line: int | None = None


def _finalise(result: DiffResult, max_rows: int) -> DiffResult:
    result.total_rows = len(result.rows)
    if len(result.rows) > max_rows:
        result.rows = result.rows[:max_rows]
        result.truncated = True
    return result


def diff_texts(old: str, new: str, max_rows: int) -> DiffResult:
    old_lines = old.splitlines()
    new_lines = new.splitlines()
    result = DiffResult()
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=False)
    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        o1, o2 = group[0][1], group[-1][2]
        n1, n2 = group[0][3], group[-1][4]
        result.rows.append(
            {"t": "hunk", "o": o1 + 1, "n": n1 + 1, "s": f"@@ -{o1 + 1},{o2 - o1} +{n1 + 1},{n2 - n1} @@"}
        )
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    result.rows.append({"t": "ctx", "o": i1 + k + 1, "n": j1 + k + 1, "s": old_lines[i1 + k]})
                continue
            if tag in ("replace", "delete"):
                for k in range(i1, i2):
                    result.rows.append({"t": "del", "o": k + 1, "n": None, "s": old_lines[k]})
                    result.deletions += 1
            if tag in ("replace", "insert"):
                for k in range(j1, j2):
                    result.rows.append({"t": "add", "o": None, "n": k + 1, "s": new_lines[k]})
                    result.additions += 1
                    result.added_lines.add(k + 1)
    if result.added_lines:
        result.first_added_line = min(result.added_lines)
    return _finalise(result, max_rows)


def parse_patch(patch: str, max_rows: int) -> DiffResult:
    """Parse a provider-supplied unified diff body (GitHub `patch` field)."""
    result = DiffResult()
    old_no = new_no = 0
    for line in patch.splitlines():
        m = _HUNK.match(line)
        if m:
            old_no, new_no = int(m.group(1)), int(m.group(3))
            result.rows.append({"t": "hunk", "o": old_no, "n": new_no, "s": line})
            continue
        if line.startswith("\\"):
            continue  # "\ No newline at end of file"
        if line.startswith("+"):
            result.rows.append({"t": "add", "o": None, "n": new_no, "s": line[1:]})
            result.added_lines.add(new_no)
            result.additions += 1
            new_no += 1
        elif line.startswith("-"):
            result.rows.append({"t": "del", "o": old_no, "n": None, "s": line[1:]})
            result.deletions += 1
            old_no += 1
        else:
            result.rows.append(
                {"t": "ctx", "o": old_no, "n": new_no, "s": line[1:] if line.startswith(" ") else line}
            )
            old_no += 1
            new_no += 1
    if result.added_lines:
        result.first_added_line = min(result.added_lines)
    return _finalise(result, max_rows)


def count_changes(old: str, new: str) -> tuple[int, int]:
    added = deleted = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0):
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            deleted += 1
    return added, deleted
