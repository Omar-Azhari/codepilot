"""Diff rows carry exact old/new line numbers, and large diffs are truncated honestly."""

from codepilot.analysis.diffs import count_changes, diff_texts, parse_patch


def test_line_numbers_on_rows() -> None:
    old = "a\nb\nc\nd\n"
    new = "a\nB\nc\nd\ne\n"
    r = diff_texts(old, new, max_rows=100)
    adds = [(x["n"], x["s"]) for x in r.rows if x["t"] == "add"]
    dels = [(x["o"], x["s"]) for x in r.rows if x["t"] == "del"]
    assert adds == [(2, "B"), (5, "e")]
    assert dels == [(2, "b")]
    assert r.added_lines == {2, 5}
    assert (r.additions, r.deletions) == (2, 1)
    for row in r.rows:
        if row["t"] == "ctx":
            assert old.splitlines()[row["o"] - 1] == row["s"]
            assert new.splitlines()[row["n"] - 1] == row["s"]


def test_truncation_keeps_first_rows_and_reports_total() -> None:
    new = "\n".join(f"row {i}" for i in range(1, 1611))
    r = diff_texts("", new, max_rows=1200)
    assert r.truncated
    assert len(r.rows) == 1200
    assert r.total_rows == 1611  # 1 hunk header + 1,610 added rows
    assert r.additions == 1610


def test_parse_provider_patch() -> None:
    patch = "@@ -10,3 +10,4 @@ fn\n ctx\n-old\n+new\n+added\n ctx2\n\\ No newline at end of file"
    r = parse_patch(patch, max_rows=100)
    assert [(x["t"], x["o"], x["n"]) for x in r.rows] == [
        ("hunk", 10, 10),
        ("ctx", 10, 10),
        ("del", 11, None),
        ("add", None, 11),
        ("add", None, 12),
        ("ctx", 12, 13),
    ]


def test_count_changes() -> None:
    assert count_changes("a\nb\n", "a\nc\nd\n") == (2, 1)
