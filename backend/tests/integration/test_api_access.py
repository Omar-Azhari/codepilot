"""API contract: roles, workspace isolation, CSRF, payload and rate limits, errors, pagination."""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest
from sqlalchemy import select

from codepilot.db import session_scope
from codepilot.models import Credential

from .conftest import repo_id

pytestmark = pytest.mark.db


def _finding_id(api, rid: str) -> str:
    return api.get(f"/api/repositories/{rid}/findings", params={"page_size": 1}).json()["items"][0]["id"]


def test_unauthenticated_requests_rejected(anon) -> None:
    r = anon.get(f"/api/repositories/{repo_id()}")
    assert r.status_code == 401
    body = r.json()["error"]
    assert body["code"] == "unauthenticated"
    assert body["request_id"] and r.headers["x-request-id"] == body["request_id"]


def test_bad_password_is_generic(anon) -> None:
    r = anon.post("/api/auth/login", json={"email": "maya.chen@quayside.test", "password": "nope"})
    assert r.status_code == 401
    unknown = anon.post("/api/auth/login", json={"email": "nobody@quayside.test", "password": "nope"})
    assert unknown.status_code == 401
    assert r.json()["error"]["message"] == unknown.json()["error"]["message"]


def test_session_cookie_flags(anon) -> None:
    r = anon.post("/api/auth/login", json={"email": "theo.walsh@quayside.test", "password": "codepilot-demo"})
    cookie = r.headers["set-cookie"].lower()
    assert "cp_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    assert "csrf_token" in r.json()


@pytest.mark.parametrize(
    ("who", "status"),
    [("viewer", 403), ("reviewer", 200), ("maintainer", 200), ("owner", 200)],
)
def test_triage_needs_reviewer(login, who: str, status: int) -> None:
    api = login(who)
    rid = repo_id()
    fid = _finding_id(api, rid)
    r = api.post(f"/api/findings/{fid}/dispositions", json={"action": "acknowledge"})
    assert r.status_code == status, r.text
    if status == 403:
        assert "reviewer role" in r.json()["error"]["message"]
    else:
        api.post(f"/api/findings/{fid}/dispositions", json={"action": "undo"})


@pytest.mark.parametrize(("who", "status"), [("viewer", 403), ("reviewer", 403), ("maintainer", 202)])
def test_runs_need_maintainer(login, who: str, status: int) -> None:
    api = login(who)
    r = api.post(f"/api/repositories/{repo_id()}/runs", json={"pull_number": 44})
    assert r.status_code in (status, 200 if status == 202 else status), r.text
    if r.status_code in (200, 202):
        api.post(f"/api/runs/{r.json()['run']['id']}/cancel")


@pytest.mark.parametrize(("who", "status"), [("maintainer", 403), ("owner", 200)])
def test_workspace_settings_need_owner(login, who: str, status: int) -> None:
    api = login(who)
    ws = api.me["memberships"][0]["workspace_id"]
    r = api.patch(f"/api/workspaces/{ws}/settings", json={"advisory_lookup": False})
    assert r.status_code == status, r.text


def test_other_workspace_sees_404_not_403(login) -> None:
    quayside = login("reviewer")
    outsider = login("other")
    rid = repo_id()
    fid = _finding_id(quayside, rid)
    pr = quayside.get(f"/api/repositories/{rid}/pulls/42").json()["id"]
    run = quayside.get(f"/api/repositories/{rid}/runs").json()["items"][0]["id"]
    for path in (
        f"/api/repositories/{rid}",
        f"/api/findings/{fid}",
        f"/api/pulls/{pr}",
        f"/api/runs/{run}",
        f"/api/repositories/{rid}/graph",
        f"/api/repositories/{rid}/findings/export",
    ):
        r = outsider.get(path)
        assert r.status_code == 404, (path, r.status_code)
    r = outsider.post(f"/api/findings/{fid}/dispositions", json={"action": "acknowledge"})
    assert r.status_code == 404
    names = [w["name"] for w in outsider.get("/api/workspaces").json()]
    assert names == ["Northwind Labs"]


def test_csrf_required_for_writes(login) -> None:
    api = login("reviewer")
    fid = _finding_id(api, repo_id())
    r = api.post(f"/api/findings/{fid}/dispositions", json={"action": "acknowledge"}, csrf=False)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"
    r = api.client.post(
        f"/api/findings/{fid}/dispositions",
        json={"action": "acknowledge"},
        headers={"X-CSRF-Token": "forged"},
    )
    assert r.status_code == 403


def test_dismiss_requires_reason(login) -> None:
    api = login("reviewer")
    fid = _finding_id(api, repo_id())
    r = api.post(
        f"/api/findings/{fid}/dispositions", json={"action": "dismiss", "reason_code": "other", "reason": "x"}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "reason_required"


def test_payload_limit(login) -> None:
    api = login("reviewer")
    fid = _finding_id(api, repo_id())
    big = {"action": "dismiss", "reason_code": "other", "reason": "x" * 70_000}
    r = api.post(f"/api/findings/{fid}/dispositions", json=big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"


def test_login_rate_limit(anon) -> None:
    codes = [
        anon.post(
            "/api/auth/login", json={"email": "devon.price@quayside.test", "password": "wrong"}
        ).status_code
        for _ in range(10)
    ]
    assert codes[:8] == [401] * 8
    assert codes[-1] == 429
    r = anon.post("/api/auth/login", json={"email": "devon.price@quayside.test", "password": "wrong"})
    assert r.status_code == 429 and "retry-after" in {k.lower() for k in r.headers}


def test_pagination_and_validation(login) -> None:
    api = login("viewer")
    rid = repo_id()
    first = api.get(
        f"/api/repositories/{rid}/findings", params={"page_size": 5, "page": 1, "sort": "severity"}
    ).json()
    second = api.get(
        f"/api/repositories/{rid}/findings", params={"page_size": 5, "page": 2, "sort": "severity"}
    ).json()
    assert len(first["items"]) == 5 and first["total"] >= 10 and first["page_size"] == 5
    assert not {f["id"] for f in first["items"]} & {f["id"] for f in second["items"]}
    r = api.get(f"/api/repositories/{rid}/findings", params={"page_size": 0})
    assert r.status_code == 422
    r = api.get(f"/api/repositories/{rid}/findings", params={"severity": "catastrophic"})
    assert r.status_code == 422


def test_credentials_encrypted_and_never_returned(login) -> None:
    owner = login("owner")
    ws = owner.me["memberships"][0]["workspace_id"]
    token = "ghp_" + "T3stOnlyNotARealToken0000000000000000"
    r = owner.post(f"/api/workspaces/{ws}/credentials", json={"label": "ci", "token": token, "verify": False})
    assert r.status_code == 201, r.text
    assert token not in r.text and r.json()["last4"] == token[-4:]
    listed = owner.get(f"/api/workspaces/{ws}/credentials")
    assert token not in listed.text
    with session_scope() as db:
        stored = db.scalars(select(Credential.ciphertext)).all()
    assert stored and all(token.encode() not in c for c in stored)
    viewer = login("viewer")
    assert viewer.get(f"/api/workspaces/{ws}/credentials").status_code == 403


def test_webhook_signature_and_idempotency(anon) -> None:
    body = json.dumps({"zen": "Keep it logically awesome."}).encode()
    sig = "sha256=" + hmac.new(b"test-webhook-secret", body, hashlib.sha256).hexdigest()
    headers = {
        "x-github-event": "ping",
        "x-github-delivery": "delivery-0001",
        "content-type": "application/json",
    }
    bad = anon.post("/webhooks/github", content=body, headers={**headers, "x-hub-signature-256": "sha256=00"})
    assert bad.status_code in (401, 404)
    url = "/api/webhooks/github" if bad.status_code == 404 else "/webhooks/github"
    assert (
        anon.post(url, content=body, headers={**headers, "x-hub-signature-256": "sha256=00"}).status_code
        == 401
    )
    ok = anon.post(url, content=body, headers={**headers, "x-hub-signature-256": sig})
    assert ok.status_code == 202 and ok.json()["outcome"] == "ping"
    again = anon.post(url, content=body, headers={**headers, "x-hub-signature-256": sig})
    assert again.json() == {"accepted": False, "duplicate": True}


def test_health_and_readiness(anon) -> None:
    assert anon.get("/healthz").status_code == 200
    ready = anon.get("/readyz")
    assert ready.status_code == 200
    assert anon.get("/api/openapi.json").status_code == 200
