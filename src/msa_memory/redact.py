"""Strip secrets from text before it is buffered or sent.

Redaction runs twice: when a transcript is read into the local buffer, and again on the final request body, so a
secret never reaches the 0G router or the buffer on disk. Each match becomes ``[REDACTED:<kind>]``. It is a filter,
not a guarantee: see SECURITY.md for what it cannot catch.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

# A name is sensitive when one of its parts (split on _ . - and camelCase) is in _SENSITIVE_PARTS, or its parts
# joined contain one of _SENSITIVE_JOINED. So OPENAI_API_KEY and dbPassword count; author and max_tokens do not.
_SENSITIVE_PARTS = {
    "secret", "secrets", "token", "password", "passwd", "passphrase", "pwd", "pass", "apikey", "credential",
    "credentials", "auth", "authorization", "cookie", "mnemonic", "dsn", "privatekey", "accesskey", "sas",
}  # fmt: skip
_SENSITIVE_JOINED = (
    "apikey", "privatekey", "accesskey", "secretkey", "sessionkey", "signingkey", "encryptionkey", "masterkey",
    "seedphrase", "connectionstring", "connstring", "clientsecret", "webhookurl",
)  # fmt: skip


# Names that measure a secret-ish thing rather than hold one: token_count, max_tokens_limit, password_length.
_MEASURE_PARTS = {
    "count",
    "counts",
    "limit",
    "length",
    "len",
    "size",
    "usage",
    "estimate",
    "estimated",
    "budget",
}


def sensitive_name(name: str) -> bool:
    name = name.strip("\"'")
    parts = [p.lower() for p in re.split(r"[_.\-]+|(?<=[a-z0-9])(?=[A-Z])", name) if p]
    if any(p in _MEASURE_PARTS for p in parts):
        return False
    if any(p in _SENSITIVE_PARTS for p in parts):
        return True
    joined = "".join(parts)
    return any(j in joined for j in _SENSITIVE_JOINED)


# Ordered: specific token formats first, then structural forms, then the entropy sweep.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private-key",
        re.compile(
            r"-----BEGIN[ A-Z0-9]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END[ A-Z0-9]*PRIVATE KEY(?: BLOCK)?-----|\Z)",
            re.S,
        ),
    ),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("gitlab-token", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("aws-access-key-id", re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|AGPA|AIDA|AROA)[A-Z0-9]{16}\b")),
    ("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("slack-webhook", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("stripe-key", re.compile(r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("huggingface-token", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}")),
    ("pypi-token", re.compile(r"\bpypi-[A-Za-z0-9_\-]{40,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    # 0x + 64 hex is how EVM private keys are usually written. Transaction hashes look the same and go too.
    ("hex-private-key", re.compile(r"\b0x[0-9a-fA-F]{64}\b")),
    ("bearer-token", re.compile(r"(?i)\b(bearer|token)\s+([A-Za-z0-9_\-.=+/]{16,})")),
    # "the wifi password is hunter-2291": a secret said in a sentence. The value must mix letters and digits (or
    # cases and symbols) so ordinary words ("the token is expired") are kept.
    (
        "secret-phrase",
        re.compile(
            r"(?i)\b(?P<word>password|passphrase|passcode|passwd|pwd|pin|api[ -]?key|secret|token)"
            r"(?P<sep>\s+(?:is|was)\s*:?\s+)(?P<q>[`\"']?)(?P<value>[^\s`\"',;]{6,})"
        ),
    ),
    ("url-credentials", re.compile(r"\b([a-zA-Z][a-zA-Z0-9+.-]*://)([^\s:/@]+):([^\s@/]+)@")),
    # KEY=VALUE (shell, .env), KEY: VALUE (YAML), "key": "value" (JSON), key = "value" (TOML).
    (
        "secret-assignment",
        re.compile(
            r"""(?x)
            (?P<name>["']?\b[A-Za-z_][A-Za-z0-9_.\-]*\b["']?)
            (?P<sep>[ \t]*(?::=|=|:)[ \t]*)
            (?:
                (?P<q>["'])(?P<qvalue>[^"'\n]{4,})(?P=q)
              | (?P<value>[^\s,;"'`}\])]{4,})
            )
            """
        ),
    ),
]

_ENTROPY_TOKEN = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")
_PLACEHOLDER = re.compile(r"\[REDACTED:[a-z-]+\]")
# Values that look like assignments of a secret but are not one.
_BENIGN_VALUES = {
    "true", "false", "null", "none", "undefined", "required", "optional", "string", "str", "int",
    "redacted", "changeme", "xxx", "xxxx", "****", "<redacted>", "your-key-here", "env", "bearer", "basic",
}  # fmt: skip


def _benign_value(value: str, *, quoted: bool) -> bool:
    """Values in a secret-looking assignment that are clearly not the secret itself."""
    v = value.strip()
    if v.lower() in _BENIGN_VALUES or _PLACEHOLDER.search(v) or v.startswith(("${", "$(", "{{", "<")):
        return True
    if not quoted:
        # Code, not a literal: os.environ["X"], get_token(), self.token, process.env.TOKEN, $VAR
        if (
            any(c in v for c in "([")
            or v.startswith("$")
            or re.fullmatch(r"[a-z_][a-z0-9_]*(\.[A-Za-z0-9_]+)+", v)
        ):
            return True
    return False


def shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in Counter(s).values())


def _looks_random(tok: str) -> bool:
    """True for strings that look like generated credentials rather than words, paths, hashes or UUIDs."""
    if _PLACEHOLDER.fullmatch(tok):
        return False
    if not (any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok)):
        return False
    if re.fullmatch(r"[0-9a-fA-F\-]+", tok):  # hex digests, git SHAs, UUIDs: low entropy, rarely secret
        return False
    if tok.count("/") >= 2 and re.search(r"/[a-z]{3,}/", tok):  # path-like
        return False
    if tok.count("_") >= 3 and re.fullmatch(r"[a-z0-9_]+|[A-Z0-9_]+", tok):  # snake_case identifiers
        return False
    return shannon_entropy(tok) >= 4.3


@dataclass
class Redactor:
    """Redacts built-in secret patterns plus a project's own literals and patterns."""

    literals: Iterable[str] = ()
    patterns: Iterable[re.Pattern[str]] = ()
    entropy: bool = True
    counts: Counter = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.literals = sorted({s for s in self.literals if s}, key=len, reverse=True)
        self.patterns = list(self.patterns)

    def redact(self, text: str) -> str:
        if not text:
            return text
        for lit in self.literals:
            if lit in text:
                self.counts["custom"] += text.count(lit)
                text = text.replace(lit, "[REDACTED:custom]")
        for pat in self.patterns:
            text, n = pat.subn("[REDACTED:custom]", text)
            self.counts["custom"] += n
        for kind, pat in _PATTERNS:
            text = pat.sub(lambda m, k=kind: self._replace(k, m), text)
        if self.entropy:
            text = _ENTROPY_TOKEN.sub(self._entropy_replace, text)
        return text

    def _replace(self, kind: str, m: re.Match[str]) -> str:
        if kind == "secret-assignment":
            if not sensitive_name(m.group("name")):
                return m.group(0)
            q = m.group("q") or ""
            value = m.group("qvalue") if q else m.group("value")
            if _benign_value(value, quoted=bool(q)):
                return m.group(0)
            self.counts[kind] += 1
            return f"{m.group('name')}{m.group('sep')}{q}[REDACTED:secret]{q}"
        if kind == "bearer-token":
            if _PLACEHOLDER.fullmatch(m.group(2)):
                return m.group(0)
            self.counts[kind] += 1
            return f"{m.group(1)} [REDACTED:token]"
        if kind == "secret-phrase":
            v = m.group("value").rstrip(".!?)")
            mixed = (any(c.isdigit() for c in v) and any(c.isalpha() for c in v)) or (
                any(c.isupper() for c in v)
                and any(c.islower() for c in v)
                and any(not c.isalnum() for c in v)
            )
            if not mixed or _PLACEHOLDER.search(v):
                return m.group(0)
            self.counts[kind] += 1
            tail = m.group("value")[len(v) :]
            return f"{m.group('word')}{m.group('sep')}{m.group('q')}[REDACTED:secret]{tail}"
        if kind == "url-credentials":
            self.counts[kind] += 1
            return f"{m.group(1)}{m.group(2)}:[REDACTED:password]@"
        self.counts[kind] += 1
        return f"[REDACTED:{kind}]"

    def _entropy_replace(self, m: re.Match[str]) -> str:
        tok = m.group(0)
        if _looks_random(tok):
            self.counts["high-entropy"] += 1
            return "[REDACTED:high-entropy]"
        return tok

    def redact_obj(self, obj):
        """Redact every string inside a JSON-like value."""
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, list):
            return [self.redact_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.redact_obj(v) for k, v in obj.items()}
        return obj


def redact(text: str) -> str:
    """Redact with the built-in patterns only."""
    return Redactor().redact(text)
