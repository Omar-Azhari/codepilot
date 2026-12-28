"""Stable identity: line moves keep the fingerprint, evidence changes do not."""

from codepilot.analysis.fingerprint import assign_fingerprints, fingerprint
from codepilot.analysis.rules import Candidate


def _c(line: int, key: str = "eval(x)", path: str = "src/a.ts", **kw) -> Candidate:
    return Candidate("CP-SEC-002", path, line, line, "msg", key, "high", **kw)


def test_line_number_not_part_of_identity() -> None:
    a = dict((c.start_line, fp) for fp, c in assign_fingerprints([_c(10)]))
    b = dict((c.start_line, fp) for fp, c in assign_fingerprints([_c(42)]))
    assert a[10] == b[42]


def test_whitespace_normalised() -> None:
    assert fingerprint("R", "p", "eval(  x )", 0) == fingerprint("R", "p", "eval( x )", 0)
    assert fingerprint("R", "p", "eval(x)", 0) != fingerprint("R", "p", "eval(y)", 0)


def test_repeated_evidence_uses_occurrence_index() -> None:
    fps = assign_fingerprints([_c(30), _c(5)])
    assert len({fp for fp, _ in fps}) == 2
    by_line = {c.start_line: fp for fp, c in fps}
    assert by_line[5] == fingerprint("CP-SEC-002", "src/a.ts", "eval(x)", 0)
    assert by_line[30] == fingerprint("CP-SEC-002", "src/a.ts", "eval(x)", 1)


def test_message_text_not_part_of_identity() -> None:
    a = _c(1)
    b = _c(1)
    b.message = "reworded"
    assert assign_fingerprints([a])[0][0] == assign_fingerprints([b])[0][0]


def test_path_independent_rules_ignore_anchor_path() -> None:
    a = _c(1, key="cycle:a|b", path="src/a.ts", path_independent=True)
    b = _c(1, key="cycle:a|b", path="src/b.ts", path_independent=True)
    assert assign_fingerprints([a])[0][0] == assign_fingerprints([b])[0][0]
