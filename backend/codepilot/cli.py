"""Operational commands: `python -m codepilot.cli <command>`.

ensure-databases NAME...   create databases if missing (local dev only)
migrate                    alembic upgrade head
seed [--if-empty]          load synthetic demo workspaces, users and fixture repositories
reset --yes                drop every table, migrate, seed (demo data only!)
prune                      apply the run-retention policy
eval [--json]              run the evaluation corpus and print measured precision/recall
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url

from codepilot.config import get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _alembic_config():
    from alembic.config import Config

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url.replace("%", "%%"))
    return cfg


def cmd_ensure_databases(names: list[str]) -> None:
    import psycopg

    url = make_url(get_settings().database_url)
    conninfo = (
        f"host={url.host} port={url.port or 5432} user={url.username} password={url.password} dbname=postgres"
    )
    with psycopg.connect(conninfo, autocommit=True) as conn:
        for name in names:
            if not name.replace("_", "").isalnum():
                raise SystemExit(f"refusing unusual database name {name!r}")
            exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
            if not exists:
                conn.execute(f"CREATE DATABASE \"{name}\" ENCODING 'UTF8' TEMPLATE template0")
                print(f"created database {name}")


def cmd_migrate() -> None:
    from alembic import command

    command.upgrade(_alembic_config(), "head")


def cmd_seed(if_empty: bool) -> None:
    from codepilot.seed import seed_demo

    created = seed_demo(only_if_empty=if_empty)
    print("seeded demo data" if created else "database already has data; seed skipped")


def cmd_reset(confirmed: bool) -> None:
    settings = get_settings()
    if not confirmed:
        raise SystemExit("reset drops every CodePilot table; pass --yes to confirm")
    if settings.is_production:
        raise SystemExit("reset is disabled when CODEPILOT_ENV=production")
    from codepilot.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    cmd_migrate()
    cmd_seed(if_empty=False)


def cmd_prune() -> None:
    from codepilot.db import session_scope
    from codepilot.services.retention import prune_runs

    with session_scope() as db:
        removed = prune_runs(db)
    print(f"pruned {removed} analysis runs beyond the retention limit")


def cmd_eval(as_json: bool) -> None:
    from codepilot.evaluation import run_evaluation

    report = run_evaluation()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        from codepilot.evaluation import render_markdown

        print(render_markdown(report))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="codepilot")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("ensure-databases")
    p.add_argument("names", nargs="+")
    sub.add_parser("migrate")
    p = sub.add_parser("seed")
    p.add_argument("--if-empty", action="store_true")
    p = sub.add_parser("reset")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("prune")
    p = sub.add_parser("eval")
    p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "ensure-databases":
        cmd_ensure_databases(args.names)
    elif args.command == "migrate":
        cmd_migrate()
    elif args.command == "seed":
        cmd_seed(args.if_empty)
    elif args.command == "reset":
        cmd_reset(args.yes)
    elif args.command == "prune":
        cmd_prune()
    elif args.command == "eval":
        cmd_eval(args.json)


if __name__ == "__main__":
    main(sys.argv[1:])
