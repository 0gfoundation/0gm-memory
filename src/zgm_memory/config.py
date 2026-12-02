"""Settings from the environment, the wallet key, data directories and per-project rules."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP = "0gm-memory"
# Names used before the rename to 0gm-memory: still read, never written.
LEGACY_APP = "0gm-msa-memory"
DEFAULT_BASE_URL = "https://router-api.0g.ai/v1"
# The 0GM-2.0 preview id, until the 0GM-2.0 id is live on 0G Private Computer. ZGM_MEMORY_MODEL overrides it.
DEFAULT_MODEL = "0gm-msa-1.1-35b"
# The server archives a plain multi-turn call once it passes this many tokens (msa.auto_compact.threshold_tokens).
SERVER_THRESHOLD = 65_536
# Each archive is one memory; a wallet holds this many before further saves get 429 "quota reached".
MEMORY_QUOTA = 64
IGNORE_FILE = ".0gmmemoryignore"
LEGACY_IGNORE_FILE = ".msamemoryignore"

_TRUE = {"1", "true", "yes", "on"}


class ConfigError(Exception):
    """A setting is missing or wrong. The message is safe to show: it never contains the key."""


def legacy_name(name: str) -> str | None:
    """The pre-rename name of a ZGM_MEMORY_* variable: MSA_MEMORY_*, and MSA_KEY_SERVICE for the keychain item."""
    if name == "ZGM_MEMORY_KEY_SERVICE":
        return "MSA_KEY_SERVICE"
    if name.startswith("ZGM_MEMORY_"):
        return "MSA_MEMORY_" + name[len("ZGM_MEMORY_") :]
    return None


def env(name: str) -> str:
    """A setting from the environment, stripped: the ZGM_MEMORY_* name, else its old MSA_* name, else ""."""
    value = os.environ.get(name, "").strip()
    old = legacy_name(name)
    if not value and old:
        value = os.environ.get(old, "").strip()
    return value


def env_source(name: str) -> str:
    """Which of the two names `env(name)` read, for messages."""
    old = legacy_name(name)
    if os.environ.get(name, "").strip() or not old:
        return name
    return old if os.environ.get(old, "").strip() else name


def _env_int(name: str, default: int) -> int:
    raw = env(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as e:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from e


def env_flag(name: str) -> bool:
    return env(name).lower() in _TRUE


def keychain_lookup(service: str) -> str:
    """Read a generic password from the macOS keychain. Only used when ZGM_MEMORY_KEY_SERVICE names an item."""
    if sys.platform != "darwin":
        raise ConfigError(
            "ZGM_MEMORY_KEY_SERVICE reads the macOS keychain, which is only available on macOS."
        )
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-w"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ConfigError(f"could not read keychain item {service!r}: {e}") from e
    if out.returncode != 0 or not out.stdout.strip():
        raise ConfigError(f"keychain item {service!r} not found")
    return out.stdout.strip()


def resolve_key() -> tuple[str, str]:
    """The wallet key and where it came from. Order: ZGM_MEMORY_KEY, ZGM_MEMORY_KEY_SERVICE (macOS keychain), a key from
    plugin settings, ZG_API_KEY. ZGM_MEMORY_KEY comes first so a project can override a plugin-wide key."""
    if env("ZGM_MEMORY_KEY"):
        return env("ZGM_MEMORY_KEY"), env_source("ZGM_MEMORY_KEY")
    service = env("ZGM_MEMORY_KEY_SERVICE")
    if service:
        return keychain_lookup(service), f"keychain:{service}"
    # A key entered in an agent's plugin settings (Claude Code passes it to hooks as CLAUDE_PLUGIN_OPTION_*).
    for name in (
        "ZGM_MEMORY_PLUGIN_KEY",
        "CLAUDE_PLUGIN_OPTION_ZGM_MEMORY_KEY",
        "MSA_MEMORY_PLUGIN_KEY",
        "CLAUDE_PLUGIN_OPTION_MSA_MEMORY_KEY",
    ):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip(), "plugin settings"
    if os.environ.get("ZG_API_KEY", "").strip():
        return os.environ["ZG_API_KEY"].strip(), "ZG_API_KEY"
    raise ConfigError(
        "No wallet key. Set ZGM_MEMORY_KEY to an API key from https://pc.0g.ai for a wallet used only by this "
        "project (or ZGM_MEMORY_KEY_SERVICE to a macOS keychain item holding one)."
    )


def wallet_id(key: str) -> str:
    """A short, one-way name for a wallet, used for its local state folder. Never the key itself."""
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def data_root() -> Path:
    """Where local state lives: ZGM_MEMORY_HOME, else the platform's user data directory. On first use, state from
    the old `0gm-msa-memory` folder is copied across (see migrate_dir)."""
    override = env("ZGM_MEMORY_HOME")
    if override:
        return Path(override).expanduser()
    base = _platform_data_dir()
    return migrate_dir(base / LEGACY_APP, base / APP)


def _platform_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if os.name == "nt":
        return Path(
            os.environ.get("LOCALAPPDATA")
            or os.environ.get("APPDATA")
            or str(Path.home() / "AppData" / "Local")
        )
    return Path(os.environ.get("XDG_DATA_HOME", "").strip() or str(Path.home() / ".local" / "share"))


def migrate_dir(old: Path, new: Path) -> Path:
    """Copy `old` to `new` once, if `old` exists and `new` does not, and return `new`. The old folder is left as it
    was. The copy goes to a temporary sibling first and is renamed into place, so a process that starts during the
    copy never sees half a folder, and two processes migrating at once end with one complete copy."""
    try:
        if new.exists() or not old.is_dir():
            return new
        tmp = new.with_name(f"{new.name}.migrating-{os.getpid()}")
        shutil.copytree(old, tmp, symlinks=True)
        try:
            os.replace(tmp, new)
        except OSError:
            shutil.rmtree(tmp, ignore_errors=True)  # another process finished first
    except OSError:
        pass  # migration is best effort: a fresh folder still works
    return new


@dataclass
class Settings:
    key: str = field(repr=False)
    key_source: str = ""
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    home: Path = field(default_factory=data_root)
    flush_tokens: int = 70_000
    ask_timeout: int = 300
    save_timeout: int = 600
    tool_result_chars: int = 1500
    max_retries: int = 4
    redact_entropy: bool = True

    @property
    def wallet(self) -> str:
        return wallet_id(self.key)

    @property
    def wallet_dir(self) -> Path:
        return self.home / "wallets" / self.wallet

    @classmethod
    def from_env(cls, key: str | None = None) -> Settings:
        if key is None:
            key, source = resolve_key()
        else:
            source = "explicit"
        s = cls(
            key=key,
            key_source=source,
            base_url=(env("ZGM_MEMORY_BASE_URL") or DEFAULT_BASE_URL).rstrip("/"),
            model=env("ZGM_MEMORY_MODEL") or DEFAULT_MODEL,
            flush_tokens=_env_int("ZGM_MEMORY_FLUSH_TOKENS", 70_000),
            ask_timeout=_env_int("ZGM_MEMORY_ASK_TIMEOUT", 300),
            save_timeout=_env_int("ZGM_MEMORY_SAVE_TIMEOUT", 600),
            tool_result_chars=_env_int("ZGM_MEMORY_TOOL_RESULT_CHARS", 1500),
            max_retries=_env_int("ZGM_MEMORY_MAX_RETRIES", 4),
            redact_entropy=not env_flag("ZGM_MEMORY_NO_ENTROPY_REDACTION"),
        )
        if s.flush_tokens < SERVER_THRESHOLD:
            raise ConfigError(
                f"ZGM_MEMORY_FLUSH_TOKENS={s.flush_tokens} is below the server's archive threshold "
                f"({SERVER_THRESHOLD:,}); nothing would ever be saved."
            )
        if not s.base_url.startswith("https://") and not env_flag("ZGM_MEMORY_ALLOW_HTTP"):
            raise ConfigError(
                "ZGM_MEMORY_BASE_URL must be https:// (set ZGM_MEMORY_ALLOW_HTTP=1 for a local test server)."
            )
        return s


def disabled_globally() -> bool:
    return env_flag("ZGM_MEMORY_DISABLE")


# ---------- per-project rules ----------


@dataclass
class ProjectRules:
    """Rules from a project's .0gmmemoryignore. See README, "Privacy controls"."""

    root: Path | None = None
    opted_out: bool = False
    literals: list[str] = field(default_factory=list)
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    path_globs: list[str] = field(default_factory=list)

    def path_ignored(self, path: str) -> bool:
        if not path:
            return False
        p = path.replace("\\", "/")
        rel = p
        if self.root is not None:
            root = str(self.root).replace("\\", "/").rstrip("/") + "/"
            if p.startswith(root):
                rel = p[len(root) :]
        name = p.rsplit("/", 1)[-1]
        return any(
            fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(name, g) or fnmatch.fnmatch(p, g)
            for g in self.path_globs
        )


def parse_ignore(text: str, root: Path | None = None) -> ProjectRules:
    rules = ProjectRules(root=root)
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "*":
            rules.opted_out = True
        elif line.startswith("re:"):
            try:
                rules.patterns.append(re.compile(line[3:]))
            except re.error as e:
                raise ConfigError(f"{IGNORE_FILE}: bad regular expression {line[3:]!r}: {e}") from e
        elif line.startswith("path:"):
            rules.path_globs.append(line[5:].strip())
        else:
            rules.literals.append(line)
    return rules


def find_ignore_file(start: str | os.PathLike[str] | None) -> Path | None:
    """The nearest .0gmmemoryignore (or the older .msamemoryignore) in `start` or a parent folder."""
    if not start:
        return None
    try:
        here = Path(start).expanduser().resolve()
    except OSError:
        return None
    if here.is_file():
        here = here.parent
    for d in (here, *here.parents):
        for name in (IGNORE_FILE, LEGACY_IGNORE_FILE):
            candidate = d / name
            if candidate.is_file():
                return candidate
    return None


def load_project_rules(cwd: str | os.PathLike[str] | None) -> ProjectRules:
    path = find_ignore_file(cwd)
    if path is None:
        return ProjectRules(root=Path(cwd).expanduser() if cwd else None)
    return parse_ignore(path.read_text(encoding="utf-8", errors="replace"), root=path.parent)
