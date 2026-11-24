"""Redaction. Fake secrets are assembled at run time so no secret-shaped string sits in the repository."""

from __future__ import annotations

import random
import string

import pytest

from msa_memory.redact import Redactor, redact, sensitive_name

rng = random.Random(7)


def rand(n: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(rng.choice(alphabet) for _ in range(n))


UPPER = string.ascii_uppercase + string.digits
HEX = "0123456789abcdef"


def fake_secrets() -> dict[str, str]:
    return {
        "openai": "sk-" + "proj-" + rand(40),
        "anthropic": "sk-" + "ant-api03-" + rand(60),
        "zg_router": "sk-" + rand(36),
        "github_classic": "gh" + "p_" + rand(36),
        "github_fine": "github_" + "pat_" + rand(22) + "_" + rand(59),
        "aws_id": "AK" + "IA" + rand(16, UPPER),
        "slack": "xo" + "xb-" + rand(12, string.digits) + "-" + rand(24),
        "google": "AI" + "za" + rand(35),
        "stripe": "sk" + "_live_" + rand(24),
        "jwt": "ey" + "J" + rand(20) + ".ey" + "J" + rand(30) + "." + rand(43),
        "evm_private": "0x" + rand(64, HEX),
        "hf": "h" + "f_" + rand(34),
    }


@pytest.mark.parametrize("kind", sorted(fake_secrets()))
def test_known_token_formats_are_removed(kind):
    secret = fake_secrets()[kind]
    out = redact(f"here it is: {secret} ok")
    assert secret not in out
    assert "[REDACTED:" in out


def test_private_key_block():
    body = "\n".join(rand(64) for _ in range(5))
    pem = "-----BEGIN " + "OPENSSH PRIVATE KEY-----\n" + body + "\n-----END " + "OPENSSH PRIVATE KEY-----"
    out = redact(f"cat ~/.ssh/id_ed25519\n{pem}\ndone")
    assert body.splitlines()[2] not in out
    assert out.endswith("done")


@pytest.mark.parametrize(
    "line",
    [
        "DB_PASSWORD={v}",
        "export STRIPE_SECRET={v}",
        'api_key: "{v}"',
        '{{"client_secret": "{v}"}}',
        "token = '{v}'",
        "dbPassword={v}",
        "AWS_SECRET_ACCESS_KEY={v}",
        "MNEMONIC='{v}'",
    ],
)
def test_sensitive_assignments(line):
    v = "plainish" + rand(6, string.ascii_lowercase)  # low entropy: only the name gives it away
    out = redact(line.format(v=v))
    assert v not in out
    assert "[REDACTED:secret]" in out


def test_url_credentials_and_bearer():
    pw = rand(12)
    tok = rand(32)
    out = redact(f"postgres://admin:{pw}@db.internal:5432/app and Authorization: Bearer {tok}")
    assert pw not in out and tok not in out
    assert "db.internal:5432/app" in out


def test_high_entropy_string():
    s = rand(40)
    out = redact(f"value {s} end")
    assert s not in out


@pytest.mark.parametrize(
    "text",
    [
        "commit 3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
        "id 123e4567-e89b-12d3-a456-426614174000",
        "sha256 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "listen_port = 7431",
        "author: Ada Lovelace",
        "max_tokens: 4000",
        "tokenizer = tiktoken",
        "password = get_password()",
        "token = os.environ['TOKEN']",
        "API_KEY=${API_KEY}",
        "src/msa_memory/transcripts/claude_code_session_reader.py",
        "test_reconcile_manifest_batch_handles_two_workers_at_once",
        "def reconcile_manifest_batch(batch_cursor, *, limit=100):",
    ],
)
def test_ordinary_text_is_kept(text):
    assert redact(text) == text


def test_sensitive_name():
    assert sensitive_name("OPENAI_API_KEY")
    assert sensitive_name("dbPassword")
    assert sensitive_name("client-secret")
    assert not sensitive_name("author")
    assert not sensitive_name("max_tokens")
    assert not sensitive_name("tokenizer")


def test_project_literals_and_patterns():
    import re

    r = Redactor(literals=["Project Nightjar"], patterns=[re.compile(r"CUST-\d{6}")])
    out = r.redact("Project Nightjar shipped for CUST-123456.")
    assert out == "[REDACTED:custom] shipped for [REDACTED:custom]."
    assert r.counts["custom"] == 2


def test_entropy_opt_out_keeps_random_strings_but_not_tokens():
    s = rand(40)
    gh = "gh" + "p_" + rand(36)
    out = Redactor(entropy=False).redact(f"{s} {gh}")
    assert s in out and gh not in out


def test_idempotent():
    text = "key " + fake_secrets()["openai"] + " DB_PASSWORD=" + rand(12)
    once = redact(text)
    assert redact(once) == once


def test_password_said_in_a_sentence():
    pw = "forklift-" + rand(6) + "-" + rand(4, string.digits)
    out = redact(f"Note: the dock wifi password is {pw}, don't write it down.")
    assert pw not in out and "[REDACTED:secret]" in out
    assert redact(f"The API key was `{rand(10)}9x`.").count("[REDACTED:secret]") == 1


@pytest.mark.parametrize(
    "text",
    [
        "The password is required.",
        "the token is expired",
        "This secret is safe with me",
        "the pin is missing",
    ],
)
def test_ordinary_sentences_about_secrets_are_kept(text):
    assert redact(text) == text


@pytest.mark.parametrize("name", ["original_token_count", "tokenLimit", "password_length", "auth_usage"])
def test_names_that_measure_a_secret_are_not_secret(name):
    assert not sensitive_name(name)
    text = f'"{name}": 48213'
    assert redact(text) == text
