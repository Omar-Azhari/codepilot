from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text

from codepilot.analysis.config import ANALYZER_VERSION
from codepilot.analysis.parser_bridge import ParserError, parser_version
from codepilot.api import schemas as s
from codepilot.api.deps import Principal, get_principal
from codepilot.config import get_settings
from codepilot.coordination import redis_status
from codepilot.db import get_engine

router = APIRouter(tags=["system"])


def _db_status() -> str:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            head = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        return f"ok ({head})"
    except Exception as exc:
        return f"error: {type(exc).__name__}"


def _parser_status() -> str:
    try:
        return parser_version()
    except (ParserError, OSError) as exc:
        return f"error: {type(exc).__name__}"


@router.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """Liveness: the process answers. No dependencies are touched."""
    return {"status": "ok"}


@router.get("/readyz", include_in_schema=False)
def readyz() -> JSONResponse:
    """Readiness: the database answers and migrations are applied. Redis is optional."""
    db = _db_status()
    body = {"database": db, "redis": redis_status()}
    ok = db.startswith("ok")
    return JSONResponse({"status": "ready" if ok else "not_ready", **body}, status_code=200 if ok else 503)


@router.get("/api/system/status", response_model=s.SystemStatus, tags=["system"])
def system_status(_principal: Principal = Depends(get_principal)) -> s.SystemStatus:
    st = get_settings()
    return s.SystemStatus(
        demo_mode=st.demo_mode,
        environment=st.env,
        database=_db_status(),
        redis=redis_status(),
        parser=_parser_status(),
        analyzer_version=ANALYZER_VERSION,
        github_token_configured=bool(st.github_token),
        advisory_source=st.advisory_source,
        limits={
            "max_file_bytes": st.max_file_bytes,
            "max_files": st.max_files,
            "max_total_bytes": st.max_total_bytes,
            "max_diff_rows_per_file": st.max_diff_rows_per_file,
            "analysis_timeout_seconds": st.analysis_timeout_seconds,
            "max_request_bytes": st.max_request_bytes,
        },
    )
