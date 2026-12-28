import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";

/** Reset and re-seed the database behind the stack under test (refused in production by the CLI). */
export default function globalSetup() {
  if (process.env.CODEPILOT_E2E_SKIP_RESET === "1") return;
  const backend = path.resolve(__dirname, "..", "backend");
  const venv = path.join(backend, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
  const python = process.env.CODEPILOT_E2E_PYTHON ?? (existsSync(venv) ? venv : "python3");
  const r = spawnSync(python, ["-m", "codepilot.cli", "reset", "--yes"], {
    cwd: backend,
    env: { ...process.env, PYTHONPATH: backend, PYTHONIOENCODING: "utf-8" },
    encoding: "utf-8",
  });
  if (r.status !== 0) {
    throw new Error(`database reset failed (exit ${r.status}):\n${r.stderr || r.stdout}`);
  }
}
