// Formatting helpers. All timestamps arrive as UTC ISO strings and are shown in the viewer's locale.

const nf = new Intl.NumberFormat("en-GB");

export function num(n: number | null | undefined): string {
  return n === null || n === undefined ? "–" : nf.format(n);
}

export function shortSha(sha: string | null | undefined, n = 7): string {
  return sha ? sha.slice(0, n) : "–";
}

export function absoluteTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  const d = new Date(iso);
  return d.toLocaleString("en-GB", {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "never";
  const diff = (now - new Date(iso).getTime()) / 1000;
  if (diff < 0) return "just now";
  if (diff < 45) return "just now";
  if (diff < 90) return "1 min ago";
  if (diff < 3600) return `${Math.round(diff / 60)} min ago`;
  if (diff < 86400) {
    const h = Math.round(diff / 3600);
    return `${h} h ago`;
  }
  const days = Math.round(diff / 86400);
  if (days < 30) return `${days} d ago`;
  return shortDate(iso);
}

export function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 2 : 1)} s`;
  const m = Math.floor(s / 60);
  return `${m} min ${Math.round(s - m * 60)} s`;
}

export function plural(n: number, one: string, many?: string): string {
  return `${num(n)} ${n === 1 ? one : (many ?? `${one}s`)}`;
}

export const SEVERITY_LABEL: Record<string, string> = {
  high: "High",
  medium: "Medium",
  low: "Low",
  info: "Info",
};
export const SEVERITIES = ["high", "medium", "low", "info"] as const;
export const STATUS_LABEL: Record<string, string> = {
  open: "Open",
  acknowledged: "Acknowledged",
  dismissed: "Dismissed",
  resolved: "Resolved",
};
export const CATEGORY_LABEL: Record<string, string> = {
  "secret-hygiene": "Secret hygiene",
  "code-safety": "Code safety",
  correctness: "Correctness",
  security: "Security",
  maintainability: "Maintainability",
  architecture: "Architecture",
  dependencies: "Dependencies",
  testing: "Testing",
};
export const DISMISS_REASONS: { code: string; label: string; hint: string }[] = [
  {
    code: "false_positive",
    label: "False positive",
    hint: "The rule matched, but the code does not have this problem.",
  },
  {
    code: "test_fixture",
    label: "Test fixture or sample data",
    hint: "Deliberate sample values used only by tests.",
  },
  { code: "accepted_risk", label: "Accepted risk", hint: "Real, understood, and accepted for now." },
  { code: "wont_fix", label: "Won't fix", hint: "Out of scope or scheduled for removal." },
  { code: "other", label: "Other", hint: "Explain below." },
];
export const DIFF_STATUS_LABEL: Record<string, string> = {
  ok: "Rendered",
  binary: "Binary",
  skipped: "Skipped",
  truncated: "Truncated",
  too_large: "Too large",
};
export const SKIP_REASON_LABEL: Record<string, string> = {
  generated: "generated file",
  ignored_directory: "ignored directory",
  unsupported_type: "unsupported file type",
  binary: "binary content",
  too_large: "over the file size limit",
  excluded_by_config: "excluded by repository settings",
  minified: "minified file",
  not_utf8: "not UTF-8 text",
  symlink: "symbolic link (not followed)",
  submodule: "submodule (not fetched)",
  file_limit: "over the repository file-count limit",
  byte_budget: "over the repository byte budget",
  unsafe_path: "path failed safety validation",
  lockfile_too_large: "lockfile over the size limit",
  diff_row_budget: "pull request diff row budget used up",
  diff_rows_per_file: "per-file diff row limit",
};

export function dirOf(path: string): string {
  const i = path.lastIndexOf("/");
  return i === -1 ? "" : path.slice(0, i);
}

export function baseName(path: string): string {
  const i = path.lastIndexOf("/");
  return i === -1 ? path : path.slice(i + 1);
}
