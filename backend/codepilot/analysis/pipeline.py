"""The analysis pipeline for one run.

Stages (each recorded in run_stages with status, duration and counts):

  resolve       resolve the exact commit through the provider
  ingest        index the snapshot (and the PR base snapshot) with bounds and masking
  diff          PR runs: bounded per-file diffs from the two masked snapshots
  parse         TypeScript compiler API in the bounded Node subprocess
  graph         import resolution and cycle detection
  dependencies  package.json + lockfile, optional advisory lookup
  rules         deterministic rules -> fingerprinted candidates
  persist       one transaction: graph, dependencies, diffs, findings lifecycle, stats
  summarize     PR runs: evidence-linked summary

Only `persist` writes analysis results, so a failed or cancelled run leaves no partial
results behind (snapshots are immutable and safe to keep).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select

from codepilot.analysis import parser_bridge
from codepilot.analysis.advisories import AdvisoryResult
from codepilot.analysis.advisories import provider_for as advisory_provider_for
from codepilot.analysis.config import AnalysisConfig
from codepilot.analysis.dependencies import ManifestResult, analyse_manifests
from codepilot.analysis.diffs import diff_texts
from codepilot.analysis.fingerprint import assign_fingerprints
from codepilot.analysis.graph import Graph, build_graph
from codepilot.analysis.imports import AliasConfig, Resolver, make_alias_config
from codepilot.analysis.lifecycle import EvidenceScope, apply_findings
from codepilot.analysis.rules import (
    RULES,
    Candidate,
    complexity_candidates,
    cycle_candidates,
    dynamic_code_candidates,
    secret_candidates,
    test_change_candidate,
    todo_candidates,
    unresolved_import_candidates,
)
from codepilot.analysis.summary import build_summary, evidence_for, persist_summary, validate
from codepilot.config import get_settings
from codepilot.db import session_scope
from codepilot.ingest.filters import language_for
from codepilot.ingest.providers.base import ProviderError, PullInfo
from codepilot.ingest.providers.factory import provider_for
from codepilot.ingest.secrets import SecretMatch
from codepilot.ingest.snapshot import Snapshot, ingest_snapshot
from codepilot.models import (
    AnalysisRun,
    DependencyRecord,
    DiffFile,
    ImportEdge,
    ModuleNode,
    PullRequest,
    Repository,
    RunStage,
    SnapshotFile,
    Workspace,
    utcnow,
)

STAGES = ["resolve", "ingest", "diff", "parse", "graph", "dependencies", "rules", "persist", "summarize"]


class RunCancelled(Exception):
    pass


class RunTimedOut(Exception):
    pass


class WorkerShutdown(Exception):
    pass


class PipelineError(Exception):
    def __init__(
        self, code: str, message: str, transient: bool = False, retry_after: float | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.transient = transient
        self.retry_after = retry_after


@dataclass
class RunContext:
    run_id: Any
    attempt: int = 1
    deadline: float = field(
        default_factory=lambda: time.monotonic() + get_settings().analysis_timeout_seconds
    )
    is_cancelled: Callable[[], bool] = lambda: False
    is_shutting_down: Callable[[], bool] = lambda: False

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def checkpoint(self) -> None:
        if self.is_cancelled():
            raise RunCancelled()
        if self.is_shutting_down():
            raise WorkerShutdown()
        if self.remaining() <= 0:
            raise RunTimedOut()


class StageTracker:
    """Writes stage progress in short independent transactions so the UI can follow along."""

    def __init__(self, run_id: Any) -> None:
        self.run_id = run_id
        with session_scope() as db:
            db.execute(delete(RunStage).where(RunStage.run_id == run_id))
            for i, name in enumerate(STAGES):
                db.add(RunStage(run_id=run_id, name=name, position=i, status="pending"))

    def _update(self, name: str, **values: Any) -> None:
        with session_scope() as db:
            stage = db.scalars(
                select(RunStage).where(RunStage.run_id == self.run_id, RunStage.name == name)
            ).one()
            for k, v in values.items():
                setattr(stage, k, v)

    @contextmanager
    def stage(self, name: str) -> Iterator[dict[str, Any]]:
        detail: dict[str, Any] = {}
        started = time.monotonic()
        self._update(name, status="running", started_at=utcnow())
        try:
            yield detail
        except BaseException as exc:
            status = "cancelled" if isinstance(exc, (RunCancelled, WorkerShutdown)) else "failed"
            messages: dict[type[BaseException], str] = {
                RunCancelled: "cancelled",
                WorkerShutdown: "interrupted by worker shutdown",
                RunTimedOut: "analysis time limit reached",
            }
            message = messages.get(type(exc), str(exc)[:500])
            self._update(
                name,
                status=status,
                finished_at=utcnow(),
                duration_ms=int((time.monotonic() - started) * 1000),
                detail=detail,
                error=message,
            )
            raise
        self._update(
            name,
            status="completed",
            finished_at=utcnow(),
            duration_ms=int((time.monotonic() - started) * 1000),
            detail=detail,
        )

    def skip(self, name: str, reason: str) -> None:
        self._update(name, status="skipped", detail={"reason": reason})


def _secret_matches(f_secrets: list[dict[str, Any]]) -> list[SecretMatch]:
    return [SecretMatch(**s) for s in f_secrets]


def execute_run(ctx: RunContext) -> dict[str, Any]:
    settings = get_settings()
    with session_scope() as db:
        run = db.get(AnalysisRun, ctx.run_id)
        if run is None:
            raise PipelineError("run_missing", "run no longer exists")
        repo = db.get(Repository, run.repository_id)
        assert repo is not None
        workspace = db.get(Workspace, repo.workspace_id)
        assert workspace is not None
        config = AnalysisConfig(**run.config)
        pr = db.get(PullRequest, run.pull_request_id) if run.pull_request_id else None
        repo_id, default_branch, commit_ref = repo.id, repo.default_branch, run.commit_sha
        is_pr = pr is not None
        pull = (
            PullInfo(
                pr.number,
                pr.title,
                pr.body,
                pr.author,
                pr.state,
                pr.base_branch,
                pr.head_branch,
                pr.base_sha,
                pr.head_sha,
                pr.created_at,
            )
            if pr
            else None
        )
        advisory_enabled = settings.advisory_source != "none" and bool(
            (workspace.settings or {}).get("advisory_lookup")
        )

    tracker = StageTracker(ctx.run_id)
    enabled = {r for r in RULES if config.rule_enabled(r)}

    # ---------------------------------------------------------------- resolve
    with tracker.stage("resolve") as d, session_scope() as db:
        ctx.checkpoint()
        repo = db.get(Repository, repo_id)
        assert repo is not None
        try:
            provider = provider_for(db, repo, attempt=ctx.attempt)
            info = provider.resolve(commit_ref)
            base_info = provider.resolve(pull.base_sha) if pull else None
        except ProviderError as exc:
            raise PipelineError(
                exc.code, str(exc), transient=exc.transient, retry_after=exc.retry_after
            ) from exc
        d.update(provider=repo.provider, sha=info.sha, message=info.message[:200], author=info.author)

    # ---------------------------------------------------------------- ingest
    with tracker.stage("ingest") as d:
        try:
            with session_scope() as db:
                repo = db.get(Repository, repo_id)
                assert repo is not None
                head = ingest_snapshot(db, repo, provider, info, settings, ctx.checkpoint)
            base: Snapshot | None = None
            if base_info is not None:
                with session_scope() as db:
                    repo = db.get(Repository, repo_id)
                    assert repo is not None
                    base = ingest_snapshot(db, repo, provider, base_info, settings, ctx.checkpoint)
        except ProviderError as exc:
            raise PipelineError(
                exc.code, str(exc), transient=exc.transient, retry_after=exc.retry_after
            ) from exc
        indexed = head.indexed()
        d.update(
            files_total=len(head.files),
            files_indexed=len(indexed),
            skipped=head.skip_counts(),
            reused_snapshot=head.reused,
            tree_truncated=head.tree_truncated,
            masked_literals=sum(len(f.secrets) for f in indexed.values()),
        )

    # ---------------------------------------------------------------- diff
    diff_rows: list[dict[str, Any]] = []
    changed_lines: dict[str, set[int]] | None = None
    changed_meta: list[dict[str, Any]] = []
    if pull is not None and base is not None:
        with tracker.stage("diff") as d:
            changed, list_truncated = provider.changed_files(pull, settings.max_diff_files)
            changed_lines = {}
            remaining_rows = settings.max_diff_rows_total
            for cf in changed:
                ctx.checkpoint()
                head_f = head.files.get(cf.path)
                base_f = base.files.get(cf.old_path or cf.path)
                sides = [x for x in (head_f, base_f) if x is not None]
                reasons = {x.skip_reason for x in sides if x.status == "skipped" and x.skip_reason}
                entry: dict[str, Any] = {
                    "path": cf.path,
                    "old_path": cf.old_path if cf.old_path != cf.path else None,
                    "change_type": cf.change_type,
                    "language": language_for(cf.path),
                    "additions": 0,
                    "deletions": 0,
                    "total_rows": 0,
                    "rows": [],
                    "skip_reason": None,
                    "status": "ok",
                }
                if reasons & {"binary", "not_utf8"}:
                    entry.update(status="binary", skip_reason=sorted(reasons)[0])
                elif reasons & {"too_large", "lockfile_too_large"}:
                    entry.update(status="too_large", skip_reason="too_large")
                elif reasons:
                    entry.update(status="skipped", skip_reason=sorted(reasons)[0])
                elif remaining_rows <= 0:
                    entry.update(status="truncated", skip_reason="diff_row_budget")
                else:
                    old_text = base_f.text if base_f and base_f.text is not None else ""
                    new_text = head_f.text if head_f and head_f.text is not None else ""
                    dr = diff_texts(old_text, new_text, min(settings.max_diff_rows_per_file, remaining_rows))
                    remaining_rows -= len(dr.rows)
                    changed_lines[cf.path] = dr.added_lines
                    entry.update(
                        rows=dr.rows,
                        additions=dr.additions,
                        deletions=dr.deletions,
                        total_rows=dr.total_rows,
                        status="truncated" if dr.truncated else "ok",
                        skip_reason="diff_rows_per_file" if dr.truncated else None,
                        first_added_line=dr.first_added_line,
                    )
                diff_rows.append(entry)
                changed_meta.append(
                    {
                        "path": cf.path,
                        "change_type": cf.change_type,
                        "additions": entry["additions"],
                        "parseable": bool(head_f and head_f.parseable)
                        or (cf.change_type == "deleted" and bool(base_f and base_f.parseable)),
                        "first_added_line": entry.get("first_added_line"),
                    }
                )
            d.update(
                files=len(diff_rows),
                file_list_truncated=list_truncated,
                statuses={
                    s: sum(1 for x in diff_rows if x["status"] == s) for s in {x["status"] for x in diff_rows}
                },
                additions=sum(x["additions"] for x in diff_rows),
                deletions=sum(x["deletions"] for x in diff_rows),
            )
    else:
        tracker.skip("diff", "branch run: no pull request")

    # ---------------------------------------------------------------- parse
    with tracker.stage("parse") as d:
        ctx.checkpoint()
        parse_inputs = [
            (p, f.text or "") for p, f in indexed.items() if f.parseable and not config.is_excluded(p)
        ]
        try:
            parse_results = parser_bridge.analyze(
                parse_inputs, timeout=max(1.0, min(settings.parser_timeout_seconds, ctx.remaining()))
            )
        except parser_bridge.ParserTimeout as exc:
            raise RunTimedOut() from exc
        except parser_bridge.ParserError as exc:
            raise PipelineError(exc.code, str(exc)) from exc
        aliases: list[AliasConfig] = []
        for p, f in indexed.items():
            if p.rsplit("/", 1)[-1] in ("tsconfig.json", "jsconfig.json") and f.text:
                cfg = parser_bridge.parse_tsconfig(p, f.text)
                if cfg.get("ok"):
                    aliases.append(
                        make_alias_config(p, cfg.get("baseUrl"), cfg.get("paths") or {}, cfg.get("extends"))
                    )
        ok = sum(1 for r in parse_results.values() if r.get("ok") and not r.get("diagnostics"))
        with_errors = sum(1 for r in parse_results.values() if r.get("ok") and r.get("diagnostics"))
        failed = sum(1 for r in parse_results.values() if not r.get("ok"))
        with session_scope() as db:
            for sf in db.scalars(
                select(SnapshotFile).where(
                    SnapshotFile.commit_id == head.commit_id, SnapshotFile.parse_status == "pending"
                )
            ):
                r = parse_results.get(sf.path)
                if r is None:
                    continue
                sf.parse_status = (
                    "failed" if not r.get("ok") else ("errors" if r.get("diagnostics") else "ok")
                )
                sf.parse_diagnostics = r.get("diagnostics") or (
                    [{"line": 1, "column": 1, "message": r.get("error")}] if not r.get("ok") else []
                )
        d.update(
            files=len(parse_inputs),
            ok=ok,
            syntax_errors=with_errors,
            failed=failed,
            excluded=sum(1 for p, f in indexed.items() if f.parseable and config.is_excluded(p)),
            tsconfigs=[a.config_dir or "." for a in aliases],
            parser=parser_bridge.parser_version(),
        )

    # ---------------------------------------------------------------- graph
    with tracker.stage("graph") as d:
        ctx.checkpoint()
        resolver = Resolver(set(head.files), aliases)
        graph: Graph = build_graph(parse_results, set(head.files), resolver)
        d.update(
            modules=len(graph.files),
            edges=len(graph.edges),
            packages=len(graph.packages),
            cycles=len(graph.cycles),
            unresolved=sum(1 for e in graph.edges if e.resolution == "unresolved"),
            limitations=sum(len(v) for v in graph.limitations.values()),
        )

    # ---------------------------------------------------------------- dependencies
    advisories: dict[tuple[str, str], AdvisoryResult] = {}
    with tracker.stage("dependencies") as d:
        ctx.checkpoint()
        manifest_texts = {
            p: f.text
            for p, f in indexed.items()
            if p.rsplit("/", 1)[-1] in ("package.json", "package-lock.json")
            and f.text is not None
            and not config.is_excluded(p)
        }
        try:
            manifests: ManifestResult = analyse_manifests(manifest_texts)
        except parser_bridge.ParserError as exc:
            raise PipelineError(exc.code, str(exc)) from exc
        source = settings.advisory_source if advisory_enabled else "none"
        packages = sorted({(r.name, r.resolved_version) for r in manifests.rows if r.resolved_version})
        with session_scope() as db:
            advisories = advisory_provider_for(source, settings.osv_api_url).lookup(db, packages)
        d.update(
            manifests=sorted({r.manifest_path for r in manifests.rows}),
            direct=len(manifests.rows),
            transitive=manifests.transitive_count,
            errors=manifests.errors,
            advisory_source=source,
        )

    # ---------------------------------------------------------------- rules
    with tracker.stage("rules") as d:
        ctx.checkpoint()
        candidates: list[Candidate] = []
        for p, f in indexed.items():
            if config.is_excluded(p):
                continue
            if f.secrets:
                candidates += secret_candidates(p, _secret_matches(f.secrets))
            r = parse_results.get(p)
            if r and r.get("ok"):
                candidates += dynamic_code_candidates(p, r)
                candidates += complexity_candidates(p, r, config.complexity_threshold)
                candidates += todo_candidates(p, r)
                candidates += unresolved_import_candidates(p, graph.edges)
        candidates += cycle_candidates(graph.cycles, graph.edges)
        candidates += manifests.candidates
        if pull is not None:
            tc = test_change_candidate(pull.number, changed_meta)
            if tc:
                candidates.append(tc)
        candidates = [c for c in candidates if c.rule_id in enabled and not config.is_excluded(c.path)]
        fingerprinted = assign_fingerprints(candidates)
        by_rule: dict[str, int] = {}
        for _, c in fingerprinted:
            by_rule[c.rule_id] = by_rule.get(c.rule_id, 0) + 1
        d.update(candidates=len(fingerprinted), by_rule=by_rule, disabled_rules=sorted(set(RULES) - enabled))

    # ---------------------------------------------------------------- persist
    with tracker.stage("persist") as d:
        ctx.checkpoint()
        with session_scope() as db:
            run = db.get(AnalysisRun, ctx.run_id, with_for_update=True)
            assert run is not None
            if run.cancel_requested_at is not None:
                raise RunCancelled()
            node_ids: dict[str, Any] = {}
            cycle_members = {m for c in graph.cycles for m in c}
            for path in graph.files:
                r = parse_results.get(path, {})
                status = "failed" if not r.get("ok") else ("errors" if r.get("diagnostics") else "ok")
                node = ModuleNode(
                    run_id=run.id,
                    key=path,
                    kind="file",
                    path=path,
                    language=language_for(path),
                    parse_status=status,
                    limitations=graph.limitations.get(path, []),
                    in_cycle=path in cycle_members,
                )
                db.add(node)
                db.flush()
                node_ids[path] = node.id
            for pkg in sorted(graph.packages):
                node = ModuleNode(run_id=run.id, key=f"pkg:{pkg}", kind="package", path=None)
                db.add(node)
                db.flush()
                node_ids[f"pkg:{pkg}"] = node.id
            for b in sorted(graph.builtins):
                node = ModuleNode(run_id=run.id, key=f"builtin:{b}", kind="builtin", path=None)
                db.add(node)
                db.flush()
                node_ids[f"builtin:{b}"] = node.id
            for e in graph.edges:
                if e.resolution == "local":
                    target_key = e.target
                    if target_key not in node_ids:  # resolved to a skipped/non-parsed file
                        target_file = head.files.get(e.target or "")
                        node = ModuleNode(
                            run_id=run.id,
                            key=e.target or "",
                            kind="file",
                            path=e.target,
                            language=language_for(e.target or ""),
                            parse_status="not_parsed",
                            limitations=[
                                {
                                    "kind": "not_analysed",
                                    "detail": f"skipped: {target_file.skip_reason}"
                                    if target_file and target_file.skip_reason
                                    else "not a parseable file",
                                }
                            ],
                        )
                        db.add(node)
                        db.flush()
                        node_ids[target_key or ""] = node.id
                elif e.resolution == "external":
                    target_key = f"pkg:{e.target}"
                elif e.resolution == "builtin":
                    target_key = f"builtin:{e.target}"
                else:
                    target_key = None
                db.add(
                    ImportEdge(
                        run_id=run.id,
                        source_id=node_ids[e.source],
                        target_id=node_ids.get(target_key) if target_key else None,
                        specifier=e.specifier[:1024],
                        resolution=e.resolution,
                        import_kind=e.import_kind,
                        line=e.line,
                        reason=e.reason,
                    )
                )
            for row in manifests.rows:
                adv = advisories.get((row.name, row.resolved_version or ""))
                db.add(
                    DependencyRecord(
                        run_id=run.id,
                        ecosystem="npm",
                        manifest_path=row.manifest_path,
                        manifest_line=row.manifest_line,
                        name=row.name,
                        dependency_type=row.dependency_type,
                        declared=row.declared,
                        resolved_version=row.resolved_version,
                        lockfile_path=row.lockfile_path,
                        resolution_status=row.resolution_status,
                        advisory_status=adv.status if adv else "unknown",
                        advisory_ids=list(adv.ids) if adv else [],
                        advisory_source=adv.source if adv else None,
                        advisory_fetched_at=adv.fetched_at if adv else None,
                        advisory_note=(
                            adv.note if adv else "No resolved version, so no advisory lookup was possible."
                        ),
                    )
                )
            if pr is not None:
                pr_row = db.get(PullRequest, pr.id)
                assert pr_row is not None
                db.execute(
                    delete(DiffFile).where(
                        DiffFile.pull_request_id == pr_row.id, DiffFile.head_sha == run.commit_sha
                    )
                )
                for entry in diff_rows:
                    db.add(
                        DiffFile(
                            pull_request_id=pr_row.id,
                            head_sha=run.commit_sha,
                            path=entry["path"],
                            old_path=entry["old_path"],
                            change_type=entry["change_type"],
                            status=entry["status"],
                            skip_reason=entry["skip_reason"],
                            language=entry["language"],
                            additions=entry["additions"],
                            deletions=entry["deletions"],
                            total_rows=entry["total_rows"],
                            rows=entry["rows"],
                        )
                    )
                pr_row.additions = sum(x["additions"] for x in diff_rows)
                pr_row.deletions = sum(x["deletions"] for x in diff_rows)
                pr_row.changed_files = len(diff_rows)
            excluded = {p for p in head.files if config.is_excluded(p)}
            scope = EvidenceScope(
                tree_paths=set(head.files),
                text_complete={p for p in indexed if p not in excluded},
                ast_complete={
                    p
                    for p, r in parse_results.items()
                    if r.get("ok") and not r.get("diagnostics") and p not in excluded
                },
                manifest_complete={
                    p
                    for p in manifest_texts
                    if p.endswith("package.json") and not any(e["path"] == p for e in manifests.errors)
                },
                enabled_rules=enabled,
                is_pr_run=is_pr,
            )
            lifecycle = apply_findings(db, run, default_branch, fingerprinted, scope, changed_lines)
            severity_counts: dict[str, int] = {}
            for _, c in fingerprinted:
                severity_counts[c.severity] = severity_counts.get(c.severity, 0) + 1
            run.stats = {
                "files": {
                    "total": len(head.files),
                    "indexed": len(indexed),
                    "skipped": head.skip_counts(),
                    "tree_truncated": head.tree_truncated,
                },
                "parse": {
                    "files": len(parse_inputs),
                    "ok": ok,
                    "syntax_errors": with_errors,
                    "failed": failed,
                },
                "graph": {
                    "modules": len(graph.files),
                    "edges": len(graph.edges),
                    "cycles": len(graph.cycles),
                    "unresolved": sum(1 for e in graph.edges if e.resolution == "unresolved"),
                },
                "dependencies": {
                    "direct": len(manifests.rows),
                    "transitive": manifests.transitive_count,
                    "advisory_source": source,
                },
                "findings": {
                    "total": len(fingerprinted),
                    "by_severity": severity_counts,
                    **lifecycle.as_dict(),
                },
                "diff": {
                    "files": len(diff_rows),
                    "additions": sum(x["additions"] for x in diff_rows),
                    "deletions": sum(x["deletions"] for x in diff_rows),
                }
                if is_pr
                else None,
            }
            if not is_pr and run.ref == default_branch and lifecycle.lifecycle_applied:
                repo = db.get(Repository, repo_id)
                assert repo is not None
                repo.last_indexed_at = utcnow()
                repo.last_indexed_sha = run.commit_sha
            d.update(
                findings=len(fingerprinted),
                **{k: v for k, v in lifecycle.as_dict().items() if k != "not_reevaluated_reasons"},
            )

    # ---------------------------------------------------------------- summarize
    if pr is not None:
        with tracker.stage("summarize") as d, session_scope() as db:
            pr_row = db.get(PullRequest, pr.id)
            run = db.get(AnalysisRun, ctx.run_id)
            assert pr_row is not None and run is not None
            items = evidence_for(db, pr_row, run)
            accepted, rejected = validate(build_summary(items), items)
            persist_summary(db, pr=pr_row, run=run, items=items, accepted=accepted, rejected=rejected)
            d.update(paragraphs=len(accepted), rejected=len(rejected), evidence_items=len(items))
    else:
        tracker.skip("summarize", "branch run: summaries are per pull request")

    return run.stats if run is not None else {}
