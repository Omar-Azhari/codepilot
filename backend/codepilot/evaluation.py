"""Measured precision and recall of the rule set on the labelled synthetic fixture.

The evaluation runs the real pipeline (fixture provider, TypeScript parser subprocess,
rules, persistence) against a separate database, then compares each run's reported
findings with hand-written labels in fixtures/expected/<repo>.json.

Counting, per snapshot and in total:

  true positive    reported, and matches a labelled issue
  false positive   reported, and matches a label saying it is not an issue
  unlabelled       reported, matches no label; counted as a false positive (conservative)
                   and listed so the labels or the rule can be fixed
  false negative   a labelled issue that was not reported

precision = TP / (TP + FP + unlabelled), recall = TP / (TP + FN).

The numbers describe this fixture only. It is small and written by the same author as
the rules, so it measures regressions and known blind spots, not real-world accuracy.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.engine import make_url

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_DIR = REPO_ROOT / "fixtures" / "expected"


@dataclass(frozen=True)
class Reported:
    rule: str
    path: str
    line: int
    source: str
    message: str


def _matches(label: dict[str, Any], f: Reported) -> bool:
    if label.get("rule") not in ("*", f.rule):
        return False
    if label.get("path") and label["path"] != f.path:
        return False
    line = label.get("line")
    return line is None or abs(int(line) - f.line) <= 1


def _expand(items: list[Any], shared: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, str) and item.startswith("@"):
            out.extend(shared[item[1:].split(":", 1)[0]])
        else:
            out.append(item)
    return out


def score(
    reported: list[Reported], issues: list[dict[str, Any]], not_issues: list[dict[str, Any]]
) -> dict[str, Any]:
    """Pure scoring, separated from the pipeline so it can be unit-tested."""
    tp: list[dict[str, Any]] = []
    fp: list[dict[str, Any]] = []
    unlabelled: list[dict[str, Any]] = []
    matched_issue = [False] * len(issues)
    for f in reported:
        hit = next((i for i, lab in enumerate(issues) if not matched_issue[i] and _matches(lab, f)), None)
        if hit is None:
            hit = next((i for i, lab in enumerate(issues) if _matches(lab, f)), None)
        row = {"rule": f.rule, "path": f.path, "line": f.line, "source": f.source}
        if hit is not None:
            matched_issue[hit] = True
            tp.append(row)
        elif any(_matches(lab, f) for lab in not_issues):
            fp.append({**row, "why": next(lab["why"] for lab in not_issues if _matches(lab, f))})
        else:
            unlabelled.append({**row, "message": f.message[:160]})
    fn = [
        {k: lab.get(k) for k in ("rule", "path", "line", "why")}
        for i, lab in enumerate(issues)
        if not matched_issue[i]
    ]
    return {"tp": tp, "fp": fp, "unlabelled": unlabelled, "fn": fn}


def _ratio(num: int, den: int) -> float | None:
    return round(num / den, 3) if den else None


def _eval_database_url(base: str) -> str:
    explicit = os.environ.get("CODEPILOT_EVAL_DATABASE_URL")
    if explicit:
        return explicit
    url = make_url(base)
    return url.set(database=f"{url.database}_eval").render_as_string(hide_password=False)


def _prepare_database(url: str) -> None:
    import psycopg

    u = make_url(url)
    name = u.database or ""
    if not name.replace("_", "").isalnum():
        raise SystemExit(f"refusing unusual evaluation database name {name!r}")
    conninfo = f"host={u.host} port={u.port or 5432} user={u.username} password={u.password} dbname=postgres"
    with psycopg.connect(conninfo, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(f"CREATE DATABASE \"{name}\" ENCODING 'UTF8' TEMPLATE template0")


def _use_database(url: str) -> None:
    """Point settings and the engine at the evaluation database for this process."""
    from codepilot.config import get_settings
    from codepilot.db import get_engine

    os.environ["CODEPILOT_DATABASE_URL"] = url
    get_settings.cache_clear()
    get_engine.cache_clear()


def run_evaluation(repos: list[str] | None = None) -> dict[str, Any]:
    from codepilot.config import get_settings

    base_url = get_settings().database_url
    eval_url = _eval_database_url(base_url)
    if make_url(eval_url).database == make_url(base_url).database:
        raise SystemExit("the evaluation database must differ from the application database")
    _prepare_database(eval_url)
    _use_database(eval_url)
    try:
        return _run(repos)
    finally:
        _use_database(base_url)


def _run(repos: list[str] | None) -> dict[str, Any]:
    from alembic import command

    from codepilot.cli import _alembic_config
    from codepilot.db import get_engine, session_scope
    from codepilot.ingest.providers.fixture import FixtureProvider
    from codepilot.models import AnalysisRun, Finding, FindingOccurrence, Repository, Workspace
    from codepilot.services.repositories import sync_repository
    from codepilot.services.runs import request_run
    from codepilot.worker.main import process_one

    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(_alembic_config(), "head")

    files = sorted(EXPECTED_DIR.glob("*.json"))
    report: dict[str, Any] = {"repositories": [], "totals": {}}
    totals = {"tp": 0, "fp": 0, "unlabelled": 0, "fn": 0}
    per_rule: dict[str, dict[str, int]] = {}

    for path in files:
        spec = json.loads(path.read_text(encoding="utf-8"))
        key = spec["repository"]
        if repos and key not in repos:
            continue
        provider = FixtureProvider(key)
        with session_scope() as db:
            ws = Workspace(
                slug=f"eval-{key}"[:60],
                name=f"Evaluation: {key}",
                synthetic=True,
                settings={"advisory_lookup": False},
            )
            db.add(ws)
            db.flush()
            repo = Repository(
                workspace_id=ws.id,
                provider="fixture",
                provider_ref=key,
                name=key,
                synthetic=True,
                settings={"analysis": {}},
            )
            db.add(repo)
            db.flush()
            sync_repository(db, repo)
            repo_id = repo.id

        snapshots = []
        for snap in spec["snapshots"]:
            target = snap["target"]
            commit = provider.resolve(target["commit"]).sha if "commit" in target else None
            with session_scope() as db:
                repo_row = db.get(Repository, repo_id)
                assert repo_row is not None
                result = request_run(
                    db, repo_row, commit=commit, pull_number=target.get("pull"), actor=None, trigger="eval"
                )
                run_id = result.run.id
            while process_one("eval", threading.Event()):
                pass
            with session_scope() as db:
                run = db.get(AnalysisRun, run_id)
                assert run is not None
                if run.status != "completed":
                    raise SystemExit(
                        f"evaluation run for {snap['name']} ended {run.status}: {run.error_message}"
                    )
                rows = db.execute(
                    select(FindingOccurrence, Finding.rule_id, Finding.source)
                    .join(Finding, Finding.id == FindingOccurrence.finding_id)
                    .where(FindingOccurrence.run_id == run_id)
                ).all()
                reported = [
                    Reported(rule, o.path, o.start_line, source, o.message) for o, rule, source in rows
                ]
                sha = run.commit_sha
            issues = _expand(snap["issues"], spec.get("shared", {}))
            not_issues = _expand(snap["not_issues"], spec.get("shared", {}))
            s = score(reported, issues, not_issues)
            counts = {k: len(v) for k, v in s.items()}
            for k, v in counts.items():
                totals[k] += v
            for bucket in ("tp", "fp", "unlabelled", "fn"):
                for row in s[bucket]:
                    per_rule.setdefault(row["rule"], {"tp": 0, "fp": 0, "unlabelled": 0, "fn": 0})[
                        bucket
                    ] += 1
            snapshots.append(
                {
                    "name": snap["name"],
                    "sha": sha,
                    "reported": len(reported),
                    **counts,
                    "precision": _ratio(counts["tp"], counts["tp"] + counts["fp"] + counts["unlabelled"]),
                    "recall": _ratio(counts["tp"], counts["tp"] + counts["fn"]),
                    "false_positives": s["fp"],
                    "unlabelled_findings": s["unlabelled"],
                    "false_negatives": s["fn"],
                }
            )
        report["repositories"].append(
            {"repository": key, "labels": str(path.relative_to(REPO_ROOT)), "snapshots": snapshots}
        )

    t = totals
    report["totals"] = {
        **t,
        "precision": _ratio(t["tp"], t["tp"] + t["fp"] + t["unlabelled"]),
        "recall": _ratio(t["tp"], t["tp"] + t["fn"]),
    }
    report["per_rule"] = {
        rule: {
            **c,
            "precision": _ratio(c["tp"], c["tp"] + c["fp"] + c["unlabelled"]),
            "recall": _ratio(c["tp"], c["tp"] + c["fn"]),
        }
        for rule, c in sorted(per_rule.items())
    }
    from codepilot.analysis.parser_bridge import parser_version
    from codepilot.analysis.rules import RULESET_VERSION

    report["analyser"] = {"ruleset": RULESET_VERSION, "parser": parser_version()}
    report["caveat"] = (
        "Synthetic fixture labelled by the rule author. Counts are exact for this corpus and say "
        "nothing about accuracy on other code."
    )
    return report


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v * 100:.1f}%"


def render_markdown(report: dict[str, Any]) -> str:
    t = report["totals"]
    lines = [
        "# CodePilot rule evaluation",
        "",
        f"Analyser: ruleset {report['analyser']['ruleset']}, parser {report['analyser']['parser']}.",
        "",
        f"**Totals:** {t['tp']} true positives, {t['fp']} labelled false positives, {t['unlabelled']} unlabelled, "
        f"{t['fn']} false negatives. Precision {_pct(t['precision'])}, recall {_pct(t['recall'])}.",
        "",
        "| Snapshot | Commit | Reported | TP | FP | Unlabelled | FN | Precision | Recall |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for repo in report["repositories"]:
        for s in repo["snapshots"]:
            lines.append(
                f"| {repo['repository']}: {s['name']} | `{s['sha'][:7]}` | {s['reported']} | {s['tp']} | {s['fp']} | "
                f"{s['unlabelled']} | {s['fn']} | {_pct(s['precision'])} | {_pct(s['recall'])} |"
            )
    lines += [
        "",
        "## Per rule",
        "",
        "| Rule | TP | FP | Unlabelled | FN | Precision | Recall |",
        "|---|---|---|---|---|---|---|",
    ]
    for rule, c in report["per_rule"].items():
        lines.append(
            f"| {rule} | {c['tp']} | {c['fp']} | {c['unlabelled']} | {c['fn']} | {_pct(c['precision'])} | {_pct(c['recall'])} |"
        )
    misses: dict[tuple[Any, ...], str] = {}
    fps: dict[tuple[Any, ...], str] = {}
    other: list[str] = []
    for repo in report["repositories"]:
        for s in repo["snapshots"]:
            for f in s["false_negatives"]:
                misses[(f["rule"], f["path"], f["line"])] = f["why"]
            for f in s["false_positives"]:
                fps[(f["rule"], f["path"])] = f["why"]
            for f in s["unlabelled_findings"]:
                other.append(f"- {s['name']}: {f['rule']} `{f['path']}:{f['line']}` {f['message']}")
    lines += ["", "## Known misses (false negatives)", ""]
    lines += [f"- {r} `{p}{':' + str(ln) if ln else ''}`: {why}" for (r, p, ln), why in misses.items()] or [
        "None."
    ]
    lines += ["", "## False positives", ""]
    lines += [f"- {r} `{p}`: {why}" for (r, p), why in fps.items()] or ["None."]
    lines += ["", "## Unlabelled findings", ""] + (other or ["None."])
    lines += ["", f"_{report['caveat']}_", ""]
    return "\n".join(lines)
