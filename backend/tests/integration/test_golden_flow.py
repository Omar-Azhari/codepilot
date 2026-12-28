"""The demo walkthrough against real PostgreSQL, the real parser subprocess and the worker.

c1 (seeded, run #1) -> dismiss a false positive -> analyse c3 -> new/resolved/unchanged and
triage persists -> export. Fixture finding counts are asserted exactly.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select

from codepilot.db import session_scope
from codepilot.ingest.providers.fixture import FixtureProvider
from codepilot.models import AnalysisRun, Blob, Finding, FindingOccurrence

from .conftest import drain_worker, repo_id

pytestmark = pytest.mark.db

RAW_SECRET = "qsk_9fK2mLp8Rt4Vx7Zb1Nc6Hd0Jy5Wq2EsT"
FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def _run_findings(run_number: int, repo: str = "quayside-dock") -> list[tuple[str, str, int]]:
    rid = repo_id(repo)
    with session_scope() as db:
        run = db.scalars(
            select(AnalysisRun).where(AnalysisRun.repository_id == rid, AnalysisRun.number == run_number)
        ).one()
        rows = db.execute(
            select(Finding.rule_id, FindingOccurrence.path, FindingOccurrence.start_line)
            .join(Finding, Finding.id == FindingOccurrence.finding_id)
            .where(FindingOccurrence.run_id == run.id)
        ).all()
    return sorted((r[0], r[1], r[2]) for r in rows)


def test_seeded_fixture_counts(seeded: None) -> None:
    found = _run_findings(1)
    assert len(found) == 11
    assert Counter(r for r, _, _ in found) == {
        "CP-DEP-001": 2,
        "CP-SEC-001": 2,
        "CP-ARC-001": 1,
        "CP-ARC-002": 1,
        "CP-DEP-002": 1,
        "CP-DEP-003": 1,
        "CP-MNT-001": 1,
        "CP-MNT-002": 1,
        "CP-SEC-002": 1,
    }
    assert ("CP-SEC-002", "src/legacy/rules-engine.js", 11) in found
    assert ("CP-SEC-001", "src/lib/config.ts", 11) in found
    # The known miss: the password assembled from fragments in src/lib/db.ts is not reported.
    assert not any(p == "src/lib/db.ts" for _, p, _ in found)
    # PR #42 (run #2): generated and binary files are skipped, the big catalogue is truncated
    assert len(_run_findings(2)) == 12


def test_golden_flow(login) -> None:
    reviewer, maintainer = login("reviewer"), login("maintainer")
    rid = repo_id()

    # 1. dismiss the test-fixture token as a false positive
    page = reviewer.get(
        f"/api/repositories/{rid}/findings", params={"rule_id": "CP-SEC-001", "q": "tokens.ts"}
    ).json()
    assert page["total"] == 1
    fid = page["items"][0]["id"]
    r = reviewer.post(
        f"/api/findings/{fid}/dispositions",
        json={
            "action": "dismiss",
            "reason_code": "false_positive",
            "reason": "Deterministic test value, not a credential.",
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "dismissed"

    # 2. analyse main at c3, where eval was replaced
    c3 = FixtureProvider("quayside-dock").resolve("c3").sha
    r = maintainer.post(f"/api/repositories/{rid}/runs", json={"commit": c3})
    assert r.status_code == 202, r.text
    run_id = r.json()["run"]["id"]
    assert drain_worker() >= 1
    run = maintainer.get(f"/api/runs/{run_id}").json()
    assert run["status"] == "completed", run
    assert [s["status"] for s in run["stages"]][:2] == ["completed", "completed"]
    lifecycle = run["stats"]["findings"]
    # new = first seen anywhere in the repository. The FIXME in rules-engine.js is new. The
    # carriers.ts TODO came in with c2 and was already seen by the seeded PR #42 run (based on
    # c2), so it counts as unchanged and its home ref is promoted to main.
    assert (lifecycle["new"], lifecycle["resolved"], lifecycle["unchanged"]) == (1, 1, 11)
    todo = reviewer.get(
        f"/api/repositories/{rid}/findings", params={"rule_id": "CP-MNT-002", "q": "carriers"}
    ).json()
    assert [(f["home_ref"], f["first_seen_ref"]) for f in todo["items"]] == [
        ("main", "chore/berth-catalogue")
    ]

    # 3. statuses: eval resolved, triage kept on the dismissed finding
    eval_page = reviewer.get(f"/api/repositories/{rid}/findings", params={"rule_id": "CP-SEC-002"}).json()
    assert [f["status"] for f in eval_page["items"]] == ["resolved"]
    detail = reviewer.get(f"/api/findings/{fid}").json()
    assert detail["status"] == "dismissed"
    assert detail["last_seen_sha"] == c3
    assert any(d["reason"] == "Deterministic test value, not a credential." for d in detail["dispositions"])

    # 4. while a run is queued, an identical request returns that run instead of a second one
    a = maintainer.post(f"/api/repositories/{rid}/runs", json={"commit": c3})
    b = maintainer.post(f"/api/repositories/{rid}/runs", json={"commit": c3})
    assert a.status_code == 202 and b.status_code == 200
    assert b.json()["deduplicated"] is True and b.json()["run"]["id"] == a.json()["run"]["id"]
    drain_worker()
    # an unchanged commit re-analysed changes nothing and keeps the dismissal
    assert reviewer.get(f"/api/findings/{fid}").json()["status"] == "dismissed"


def test_pr_export_and_summary(login) -> None:
    reviewer = login("reviewer")
    rid = repo_id()
    pr = reviewer.get(f"/api/repositories/{rid}/pulls/42").json()
    r = reviewer.get(f"/api/pulls/{pr['id']}/report", params={"format": "md"})
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    body = r.text
    assert "#42" in body and "671e1d7" in body
    files = reviewer.get(f"/api/pulls/{pr['id']}/files").json()
    statuses = {f["path"]: f["status"] for f in files}
    assert statuses["assets/dock-map.png"] == "binary"
    assert statuses["src/generated/api-types.ts"] == "skipped"
    assert statuses["src/data/berth-catalog.ts"] == "truncated"
    report = reviewer.get(f"/api/pulls/{pr['id']}/report", params={"format": "json"}).json()
    assert report["summary"]["paragraphs"]
    assert all(p["citations"] for p in report["summary"]["paragraphs"])


def test_secret_never_stored_or_served(login) -> None:
    viewer, reviewer = login("viewer"), login("reviewer")
    rid = repo_id()
    with session_scope() as db:
        contents = db.scalars(select(Blob.content)).all()
    assert contents and not any(RAW_SECRET in c for c in contents)
    c1 = FixtureProvider("quayside-dock").resolve("c1").sha
    lines = viewer.get(
        f"/api/repositories/{rid}/source", params={"path": "src/lib/config.ts", "commit": c1}
    ).json()
    line11 = next(x for x in lines if x["n"] == 11)
    assert RAW_SECRET not in line11["s"] and "*" * len(RAW_SECRET) in line11["s"]
    for fmt in ("csv", "json"):
        out = reviewer.get(f"/api/repositories/{rid}/findings/export", params={"format": fmt})
        assert out.status_code == 200 and RAW_SECRET not in out.text


def test_postinstall_script_never_ran() -> None:
    assert not list(FIXTURES.rglob("CANARY_EXECUTED"))
