"""Secret detection and masking. Raw values must never survive ingest."""

from codepilot.ingest.secrets import find_secrets, scan_and_mask, shannon_entropy

FAKE_AWS = "AKIA" + "Q7X2M9K4R8T1W6Z3"  # assembled so this file is not itself flagged
FAKE_GH = "ghp_" + "a" * 4 + "Zq8vL2pX9mR4tK7wN1cB6hJ3yT5sE0dF"


def test_provider_pattern_masked_with_same_length() -> None:
    text = f'const key = "{FAKE_AWS}";\n'
    masked, matches = scan_and_mask(text)
    assert FAKE_AWS not in masked
    assert len(masked) == len(text)
    assert "*" * len(FAKE_AWS) in masked
    assert matches and matches[0].line == 1


def test_high_entropy_assignment_flagged() -> None:
    text = "// config\nconst signingSecret = 'qsk_9fK2mLp8Rt4Vx7Zb1Nc6Hd0Jy5Wq2EsT';\n"
    matches = find_secrets(text)
    assert len(matches) == 1
    m = matches[0]
    assert m.kind == "generic-assignment"
    assert m.identifier == "signingSecret"
    assert m.line == 2
    assert m.entropy >= 3.5


def test_placeholder_values_ignored() -> None:
    text = 'const apiKey = "your-api-key-here";\nconst password = "changeme-example";\n'
    assert find_secrets(text) == []


def test_low_entropy_not_flagged() -> None:
    assert find_secrets('const token = "aaaaaaaaaaaaaaaaaaaa";') == []


def test_digest_does_not_contain_value() -> None:
    text = f"export const t = '{FAKE_GH}';"
    _masked, matches = scan_and_mask(text)
    assert matches
    for m in matches:
        assert FAKE_GH not in m.digest
        assert len(m.digest) == 24


def test_multiple_secrets_and_line_numbers() -> None:
    text = f"a\nb\nconst k1 = '{FAKE_AWS}';\nconst secret = 'Zq8vL2pX9mR4tK7wN1cB6hJ3';\n"
    masked, matches = scan_and_mask(text)
    assert [m.line for m in matches] == [3, 4]
    assert masked.count("\n") == text.count("\n")


def test_entropy_bounds() -> None:
    assert shannon_entropy("") == 0
    assert shannon_entropy("aaaa") == 0
    assert 3.9 < shannon_entropy("abcdefghijklmnop") < 4.1
