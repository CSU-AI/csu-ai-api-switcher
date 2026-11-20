"""Where csu-ai keeps its files, and the settings it reads.

Everything the helper writes lives in one per-user directory:

    macOS    ~/Library/Application Support/csu-ai
    Windows  %APPDATA%\\csu-ai
    Linux    $XDG_CONFIG_HOME/csu-ai  (default ~/.config/csu-ai)

Set CSU_AI_CONFIG_DIR to use a different directory (tests do this).

Settings come from `config.toml` in that directory. Environment variables
named CSU_AI_<KEY> override the file, for example CSU_AI_GATEWAY_URL.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from csu_ai.errors import CsuAiError

PLACEHOLDER_MARK = "REPLACE"

# MSAL adds these itself and raises ValueError if we pass them.
RESERVED_SCOPES = {"openid", "profile", "offline_access"}

TOKEN_TYPES = ("access", "id")

CONFIG_TEMPLATE = """\
# csu-ai configuration. Values below are placeholders until CSU publishes real ones.
# Any value can be overridden with an environment variable named CSU_AI_<KEY>,
# for example CSU_AI_GATEWAY_URL. List values are space separated in the variable.

# Microsoft Entra tenant (directory) id of CSU.
tenant_id = "REPLACE-WITH-TENANT-ID"

# Application (client) id of the public-client app registration.
client_id = "REPLACE-WITH-CLIENT-ID"

# Scopes to request. Do not list openid, profile or offline_access; MSAL adds them.
scopes = ["api://REPLACE-WITH-CLIENT-ID/access_as_user"]

# Which token `csu-ai token` prints: "access" (access token for the scopes above)
# or "id" (the ID token, whose audience is the client id).
token_type = "access"

# Base URL of the CSU AI Gateway, no trailing slash.
gateway_url = "https://REPLACE-WITH-GATEWAY-HOST"

# Optional. Full URL of the balance endpoint if it is not <gateway_url>/me/budget.
budget_url = ""

# Model name Claude Code uses for background requests. Must be a model name
# the gateway accepts.
haiku_model = "claude-haiku-5-5"

# Store the sign-in cache in a plain file instead of the OS credential store.
# Only for machines where the credential store is unavailable (some Linux).
# `csu-ai login --allow-plaintext-cache` sets this for you.
allow_plaintext_cache = false
"""


def config_dir() -> Path:
    """The per-user directory for csu-ai's own files."""
    override = os.environ.get("CSU_AI_CONFIG_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "csu-ai"
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "csu-ai"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "csu-ai"


def config_file() -> Path:
    return config_dir() / "config.toml"


def state_file() -> Path:
    """Record of what `csu-ai on` changed, so `off` can undo exactly that."""
    return config_dir() / "state.json"


def balance_cache_file() -> Path:
    return config_dir() / "balance_cache.json"


def msal_cache_file() -> Path:
    """Location handed to msal-extensions. Holds the cache itself only in plaintext mode."""
    return config_dir() / "msal_cache.bin"


def claude_settings_path() -> Path:
    """Claude Code's user settings file, honoring CLAUDE_CONFIG_DIR."""
    override = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(override).expanduser() if override else Path.home() / ".claude"
    return base / "settings.json"


@dataclass
class Config:
    tenant_id: str = "REPLACE-WITH-TENANT-ID"
    client_id: str = "REPLACE-WITH-CLIENT-ID"
    scopes: list[str] = field(
        default_factory=lambda: ["api://REPLACE-WITH-CLIENT-ID/access_as_user"]
    )
    token_type: str = "access"
    gateway_url: str = "https://REPLACE-WITH-GATEWAY-HOST"
    budget_url: str = ""
    haiku_model: str = "claude-haiku-5-5"
    allow_plaintext_cache: bool = False

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"

    @property
    def effective_budget_url(self) -> str:
        return self.budget_url or f"{self.gateway_url.rstrip('/')}/me/budget"

    def placeholder_keys(self) -> list[str]:
        """Names of required settings that still hold the shipped placeholders."""
        required = {
            "tenant_id": self.tenant_id,
            "client_id": self.client_id,
            "gateway_url": self.gateway_url,
        }
        return [k for k, v in required.items() if not v or PLACEHOLDER_MARK in v]

    def require_real_values(self, *keys: str) -> None:
        """Raise a clear error if any of the named settings is still a placeholder."""
        bad = [k for k in self.placeholder_keys() if k in keys]
        if bad:
            raise CsuAiError(
                f"Not configured yet: {', '.join(bad)}. "
                f"Run `csu-ai config` to see where the config file lives, "
                f"or set CSU_AI_{bad[0].upper()}."
            )


def _coerce(name: str, raw: object, current: object) -> object:
    """Turn a TOML or environment value into the type the field expects."""
    if isinstance(current, bool):
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(current, list):
        if isinstance(raw, list):
            return [str(item) for item in raw]
        return str(raw).split()
    return str(raw)


GUID = re.compile(r"^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")


def validate(cfg: Config) -> None:
    # MSAL stores the tenant GUID as the token's realm. A domain name such as
    # colostate.edu would still sign in but never match the cache on the hot
    # path, so every `token` call would hit the network.
    if PLACEHOLDER_MARK not in cfg.tenant_id and not GUID.match(cfg.tenant_id):
        raise CsuAiError(
            f"tenant_id must be the tenant's GUID (xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx), "
            f"not {cfg.tenant_id!r}."
        )
    if cfg.token_type not in TOKEN_TYPES:
        raise CsuAiError(
            f"token_type must be one of {', '.join(TOKEN_TYPES)}, not {cfg.token_type!r}."
        )
    reserved = [s for s in cfg.scopes if s.lower() in RESERVED_SCOPES]
    if reserved:
        raise CsuAiError(
            f"Remove {', '.join(reserved)} from scopes. MSAL adds openid, profile and "
            "offline_access by itself."
        )


def load_config() -> Config:
    """Read config.toml (if present), then apply CSU_AI_* environment overrides."""
    cfg = Config()
    path = config_file()
    values: dict[str, object] = {}
    if path.exists():
        try:
            values = tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError) as exc:
            raise CsuAiError(f"Cannot read {path}: {exc}") from exc
    for f in fields(cfg):
        raw = values.get(f.name)
        env = os.environ.get(f"CSU_AI_{f.name.upper()}")
        if env is not None:
            raw = env
        if raw is not None:
            setattr(cfg, f.name, _coerce(f.name, raw, getattr(cfg, f.name)))
    validate(cfg)
    return cfg


def write_template(force: bool = False) -> Path:
    """Create config.toml from the template. Refuses to overwrite unless forced."""
    path = config_file()
    if path.exists() and not force:
        raise CsuAiError(f"{path} already exists. Edit it directly.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONFIG_TEMPLATE, encoding="utf-8")
    return path


def set_config_value(key: str, value: bool | str) -> None:
    """Set one simple `key = value` line in config.toml, creating the file if needed."""
    path = config_file()
    if not path.exists():
        write_template()
    text = path.read_text(encoding="utf-8")
    rendered = ("true" if value else "false") if isinstance(value, bool) else f'"{value}"'
    line = f"{key} = {rendered}"
    pattern = re.compile(rf"^{re.escape(key)}\s*=.*$", re.MULTILINE)
    if pattern.search(text):
        text = pattern.sub(line, text, count=1)
    else:
        text = text.rstrip("\n") + f"\n{line}\n"
    path.write_text(text, encoding="utf-8")
