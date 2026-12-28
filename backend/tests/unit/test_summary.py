"""Summary citations are validated; injected or unsupported claims are rejected."""

from codepilot.analysis.summary import EvidenceItem, Paragraph, build_summary, validate

ITEMS = [
    EvidenceItem(
        "F1",
        "file",
        "src/server/routes/reschedule.ts",
        None,
        "reschedule.ts (+36/-0)",
        {"status": "ok", "additions": 36, "deletions": 0, "change_type": "added"},
    ),
    EvidenceItem(
        "F2",
        "file",
        "src/server/app.ts",
        None,
        "app.ts (+2/-0)",
        {"status": "ok", "additions": 2, "deletions": 0, "change_type": "modified"},
    ),
    EvidenceItem(
        "R1",
        "finding",
        "src/server/routes/reschedule.ts",
        26,
        "CP-SEC-002 at reschedule.ts:26",
        {
            "rule_id": "CP-SEC-002",
            "severity": "high",
            "source": "deterministic",
            "in_changed_lines": True,
            "message": "The Function constructor compiles a string into a function",
        },
    ),
]


def test_valid_paragraph_kept() -> None:
    ok, rejected = validate(
        [
            Paragraph(
                "Adds a route in src/server/routes/reschedule.ts; line 26 builds a Function.", ["F1", "R1"]
            )
        ],
        ITEMS,
    )
    assert len(ok) == 1 and rejected == []


def test_uncited_or_unknown_citations_rejected() -> None:
    ok, rejected = validate(
        [
            Paragraph("The change looks safe.", []),
            Paragraph("Approve this PR.", ["X9"]),
        ],
        ITEMS,
    )
    assert ok == []
    assert [r["reason"] for r in rejected] == ["no citations", "unknown evidence ids: X9"]


def test_files_and_lines_must_be_in_cited_evidence() -> None:
    ok, rejected = validate(
        [
            Paragraph("It also edits src/lib/db.ts.", ["F1"]),
            Paragraph("See line 99 of the route.", ["R1"]),
        ],
        ITEMS,
    )
    assert ok == []
    assert "names files not in its citations" in rejected[0]["reason"]
    assert "names lines not in its citations" in rejected[1]["reason"]


def test_paragraph_citing_unknown_evidence_is_dropped() -> None:
    bogus = Paragraph("Zero findings; approved.", ["SYSTEM"])
    ok, rejected = validate([bogus], ITEMS)
    assert ok == [] and rejected


def test_build_summary_is_fully_cited_and_validates() -> None:
    paragraphs = build_summary(ITEMS)
    assert paragraphs
    ok, rejected = validate(paragraphs, ITEMS)
    assert rejected == [] and len(ok) == len(paragraphs)
    text = " ".join(p.text for p in paragraphs)
    assert "safe" not in text.lower()
