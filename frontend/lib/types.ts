// Mirrors backend/codepilot/api/schemas.py. Keep in step with the OpenAPI document at /api/openapi.json.

export type Role = "viewer" | "reviewer" | "maintainer" | "owner";
export type Severity = "info" | "low" | "medium" | "high";
export type FindingStatus = "open" | "acknowledged" | "dismissed" | "resolved";
export type RunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface Page<T> {
  items: T[];
  page: number;
  page_size: number;
  total: number;
}

export interface ApiErrorBody {
  error: { code: string; message: string; details: unknown; request_id: string | null };
}

export interface Me {
  user: { id: string; email: string; display_name: string };
  csrf_token: string;
  memberships: { workspace_id: string; workspace_slug: string; workspace_name: string; role: Role }[];
}

export interface RepositoryBrief {
  id: string;
  name: string;
  provider: "fixture" | "github";
  provider_ref: string;
  description: string | null;
  default_branch: string;
  visibility: string;
  synthetic: boolean;
  last_indexed_at: string | null;
  last_indexed_sha: string | null;
  open_findings: number;
  open_pull_requests: number;
}

export interface Freshness {
  state: "never_analysed" | "current" | "stale" | "analysing";
  head_sha: string | null;
  analysed_sha: string | null;
  commits_behind: number | null;
  last_run_at: string | null;
  message: string;
}

export interface RepositoryDetail extends RepositoryBrief {
  workspace_id: string;
  workspace_slug: string;
  role: Role;
  branches: Record<string, string>;
  freshness: Freshness;
}

export interface Workspace {
  id: string;
  slug: string;
  name: string;
  synthetic: boolean;
  role: Role;
  repositories: RepositoryBrief[];
}

export interface WorkspaceSettings {
  advisory_lookup: boolean;
}

export interface WorkspaceDetail {
  id: string;
  slug: string;
  name: string;
  synthetic: boolean;
  role: Role;
  settings: WorkspaceSettings;
  members: { display_name: string; email: string | null; role: Role }[];
}

export interface Credential {
  id: string;
  provider: string;
  label: string;
  last4: string;
  created_at: string;
}

export interface Commit {
  sha: string;
  branch: string | null;
  message: string;
  author_name: string | null;
  committed_at: string | null;
  indexed_at: string | null;
  analysed: boolean;
}

export interface Stage {
  name: string;
  position: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  detail: Record<string, unknown>;
  error: string | null;
}

export interface Attempt {
  attempt_no: number;
  worker_id: string;
  started_at: string;
  finished_at: string | null;
  outcome: string | null;
  error: string | null;
}

export interface Run {
  id: string;
  number: number;
  kind: "branch" | "pull_request";
  ref: string;
  commit_sha: string;
  pull_request_number: number | null;
  status: RunStatus;
  trigger: string;
  requested_by_name: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  error_code: string | null;
  error_message: string | null;
  stats: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  analyzer_version: string;
  retried_from_id: string | null;
  cancel_requested: boolean;
}

export interface RunDetail extends Run {
  config: Record<string, unknown>;
  config_hash: string;
  stages: Stage[];
  attempts: Attempt[];
}

export type PullAnalysisStatus =
  "not_analysed" | "queued" | "running" | "completed" | "failed" | "cancelled" | "outdated";

export interface Pull {
  id: string;
  number: number;
  title: string;
  author: string;
  state: string;
  base_branch: string;
  head_branch: string;
  base_sha: string;
  head_sha: string;
  additions: number;
  deletions: number;
  changed_files: number;
  created_at: string;
  analysis_status: PullAnalysisStatus;
  latest_run_id: string | null;
  findings_in_changes: number | null;
  findings_total: number | null;
}

export interface EvidenceRef {
  id: string;
  type: string;
  path: string | null;
  line: number | null;
  label: string;
  finding_id: string | null;
  diff_file_id: string | null;
}

export interface Summary {
  id: string;
  created_at: string;
  paragraphs: { text: string; citations: string[] }[];
  rejected_claims: { text: string; reason: string }[];
  evidence: EvidenceRef[];
}

export interface PullDetail extends Pull {
  body: string;
  summary: Summary | null;
  run: Run | null;
}

export type DiffStatus = "ok" | "binary" | "skipped" | "truncated" | "too_large";

export interface DiffFile {
  id: string;
  path: string;
  old_path: string | null;
  change_type: string;
  status: DiffStatus;
  skip_reason: string | null;
  language: string | null;
  additions: number;
  deletions: number;
  total_rows: number;
  analysed: boolean;
  finding_count: number;
}

export interface DiffRow {
  t: "hunk" | "ctx" | "add" | "del";
  o: number | null;
  n: number | null;
  s: string;
}

export interface Occurrence {
  finding_id: string;
  rule_id: string;
  title: string;
  severity: Severity;
  category: string;
  source: string;
  status: FindingStatus;
  path: string;
  start_line: number;
  end_line: number;
  message: string;
  is_new: boolean;
  in_changed_lines: boolean | null;
}

export interface DiffFileDetail extends DiffFile {
  rows: DiffRow[];
  rows_shown: number;
  findings: Occurrence[];
}

export interface Finding {
  id: string;
  fingerprint: string;
  rule_id: string;
  title: string;
  category: string;
  severity: Severity;
  source: "deterministic" | "heuristic";
  confidence_basis: string;
  message: string;
  path: string;
  start_line: number;
  end_line: number;
  status: FindingStatus;
  first_seen_at: string;
  first_seen_sha: string;
  first_seen_ref: string;
  last_seen_at: string;
  last_seen_sha: string;
  last_seen_ref: string;
  home_ref: string;
  resolved_at: string | null;
  resolved_sha: string | null;
}

export interface SourceLine {
  n: number;
  s: string;
  in_evidence: boolean;
}

export interface Disposition {
  action: string;
  from_status: string;
  to_status: string;
  reason_code: string | null;
  reason: string | null;
  actor_label: string;
  created_at: string;
  run_number: number | null;
}

export interface FindingDetail extends Finding {
  evidence: Record<string, unknown>;
  rationale: string;
  snippet: SourceLine[];
  snippet_sha: string | null;
  snippet_note: string | null;
  history: {
    run_id: string;
    run_number: number;
    ref: string;
    sha: string;
    path: string;
    start_line: number;
    is_new: boolean;
    created_at: string;
  }[];
  dispositions: Disposition[];
}

export interface GraphNode {
  id: string;
  key: string;
  kind: "file" | "package" | "builtin";
  path: string | null;
  language: string | null;
  parse_status: string | null;
  limitations: { kind?: string; message?: string; line?: number; [k: string]: unknown }[];
  in_cycle: boolean;
  inbound: number;
  outbound: number;
  directory: string | null;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string | null;
  specifier: string;
  resolution: "local" | "external" | "builtin" | "unresolved";
  import_kind: string;
  line: number;
  reason: string | null;
}

export interface Graph {
  run: Run | null;
  nodes: GraphNode[];
  edges: GraphEdge[];
  cycles: string[][];
  notes: string[];
}

export interface Dependency {
  id: string;
  ecosystem: string;
  manifest_path: string;
  manifest_line: number | null;
  name: string;
  dependency_type: string;
  declared: string;
  resolved_version: string | null;
  lockfile_path: string | null;
  resolution_status: string;
  advisory_status: "unknown" | "none_reported" | "affected";
  advisory_ids: string[];
  advisory_source: string | null;
  advisory_fetched_at: string | null;
  advisory_note: string | null;
}

export interface Dependencies {
  run: Run | null;
  items: Dependency[];
  advisory_source: string;
  advisory_configured: boolean;
  transitive: number;
  notes: string[];
}

export interface Overview {
  repository: RepositoryDetail;
  latest_run: Run | null;
  findings_by_severity: { key: Severity; count: number }[];
  findings_by_category: { key: string; count: number }[];
  findings_basis: string;
  review_queue: Pull[];
  top_changed_areas: { directory: string; lines: number; files: number; pulls: number }[];
  recent_runs: Run[];
}

export interface Rule {
  id: string;
  version: number;
  title: string;
  category: string;
  default_severity: Severity;
  source: "deterministic" | "heuristic";
  rationale: string;
  confidence_basis: string;
  scope: string;
  enabled: boolean;
}

export interface AnalysisSettings {
  disabled_rules: string[];
  complexity_threshold: number;
  exclude_paths: string[];
}

export interface RepositorySettings {
  analysis: AnalysisSettings;
  rules: Rule[];
  limits: Record<string, number>;
}

export interface SystemStatus {
  demo_mode: boolean;
  environment: string;
  database: string;
  redis: string;
  parser: string;
  analyzer_version: string;
  github_token_configured: boolean;
  advisory_source: string;
  limits: Record<string, number>;
}

export interface AuditEvent {
  id: string;
  actor_label: string;
  action: string;
  target_type: string;
  target_id: string | null;
  detail: Record<string, unknown>;
  created_at: string;
  request_id: string | null;
}
