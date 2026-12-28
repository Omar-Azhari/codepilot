"""Small security helpers: webhook signatures, CSV formula guard, code spans, credential crypto."""

import hashlib
import hmac

import pytest

from codepilot.analysis.text import code_span
from codepilot.api.routes.findings import _csv_cell
from codepilot.api.routes.webhooks import verify_signature
from codepilot.security import crypto
from codepilot.security.passwords import hash_password, verify_password


def test_webhook_signature() -> None:
    body = b'{"action":"opened"}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert verify_signature("s3cret", body, good)
    assert not verify_signature("s3cret", body + b" ", good)
    assert not verify_signature("other", body, good)
    assert not verify_signature("s3cret", body, None)
    assert not verify_signature("s3cret", body, good.replace("sha256=", "sha1="))


@pytest.mark.parametrize("value", ['=HYPERLINK("x")', "+1+1", "-2", "@SUM(A1)", "\tx"])
def test_csv_formula_guard(value: str) -> None:
    assert _csv_cell(value).startswith("'")


def test_csv_plain_values_unchanged() -> None:
    assert _csv_cell("src/a.ts") == "src/a.ts"
    assert _csv_cell(None) == ""


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("date-fns", "`date-fns`"),
        ("a`b", "``a`b``"),
        ("`a`", "`` `a` ``"),
        ("new Function(`x`)", "``new Function(`x`)``"),
    ],
)
def test_code_span(text: str, expected: str) -> None:
    assert code_span(text) == expected


def test_credentials_round_trip_and_tamper() -> None:
    token = crypto.encrypt("ghp_example_value")
    assert b"ghp_example_value" not in token
    assert crypto.decrypt(token) == "ghp_example_value"
    with pytest.raises(ValueError):
        crypto.decrypt(token[:-4] + b"AAAA")


def test_password_hash() -> None:
    h = hash_password("codepilot-demo")
    assert h.startswith("$argon2")
    assert verify_password(h, "codepilot-demo")
    assert not verify_password(h, "wrong")
    assert not verify_password(None, "codepilot-demo")
