"""Where csu-ai keeps its files, and the settings it reads.

Everything the helper writes lives in one per-user directory:

    macOS    ~/Library/Application Support/csu-ai
    Windows  %APPDATA%\\csu-ai
    Linux    $XDG_CONFIG_HOME/csu-ai  (default ~/.config/csu-ai)

Set CSU_AI_CONFIG_DIR to use a different directory (tests do this).

Settings come from three layers, lowest precedence first:

    defaults.toml   baked into release builds (next to the frozen executable or
                    in sys._MEIPASS), or the file named by CSU_AI_DEFAULTS_FILE
    config.toml     in the directory above
    CSU_AI_<KEY>    environment variables, for example CSU_AI_GATEWAY_URL

A config.toml value that still holds a REPLACE placeholder counts as unset, so
the template written by `config --init` cannot hide the release defaults.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from csu_ai.errors import NOT_CONFIGURED, SETTINGS_CONFLICT, CsuAiError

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

# Token Claude Desktop sends to the gateway after its own CSU sign-in
# (`csu-ai desktop`): "access_token" or "id_token".
desktop_bearer_token_type = "access_token"

# How Claude Desktop signs in: "interactive" (read by every Desktop release;
# newer releases show a deprecation warning) or "external-idp" (newer
# releases only). Switch once students' Claude Desktop is up to date.
desktop_credential_kind = "interactive"

# Banner Claude Desktop shows while it uses the CSU AI Gateway profile (it is
# part of our profile only, so it disappears in Claude Pro mode). Text: one
# line, 1-200 characters. Colour: #RRGGBB. Link: optional https:// URL.
desktop_banner_enabled = true
desktop_banner_text = "You're using Claude through the CSU AI Gateway"
desktop_banner_color = "#1E4D2B"
desktop_banner_link = ""

# Optional second line under the profile name in Claude Desktop (1-60 characters).
desktop_display_subtitle = ""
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
    desktop_bearer_token_type: str = "access_token"
    desktop_credential_kind: str = "interactive"
    desktop_banner_enabled: bool = True
    desktop_banner_text: str = "You're using Claude through the CSU AI Gateway"
    desktop_banner_color: str = "#1E4D2B"
    desktop_banner_link: str = ""
    desktop_display_subtitle: str = ""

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
                f"or set CSU_AI_{bad[0].upper()}.",
                NOT_CONFIGURED,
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
            f"not {cfg.tenant_id!r}.",
            NOT_CONFIGURED,
        )
    if cfg.token_type not in TOKEN_TYPES:
        raise CsuAiError(
            f"token_type must be one of {', '.join(TOKEN_TYPES)}, not {cfg.token_type!r}.",
            NOT_CONFIGURED,
        )
    reserved = [s for s in cfg.scopes if s.lower() in RESERVED_SCOPES]
    if reserved:
        raise CsuAiError(
            f"Remove {', '.join(reserved)} from scopes. MSAL adds openid, profile and "
            "offline_access by itself.",
            NOT_CONFIGURED,
        )


DEFAULTS_NAME = "defaults.toml"

SOURCE_BUILTIN = "builtin"
SOURCE_DEFAULTS = "defaults"
SOURCE_FILE = "config.toml"
SOURCE_ENV = "env"


def defaults_file() -> Path | None:
    """The release defaults file, or None in a dev checkout.

    CSU_AI_DEFAULTS_FILE wins. Otherwise, only in a frozen (PyInstaller) build,
    look next to the executable, then in sys._MEIPASS (onedir's _internal/).
    """
    override = os.environ.get("CSU_AI_DEFAULTS_FILE")
    if override:
        return Path(override)
    if not getattr(sys, "frozen", False):
        return None
    candidates = [Path(sys.executable).parent / DEFAULTS_NAME]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / DEFAULTS_NAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _read_toml(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise CsuAiError(f"Cannot read {path}: {exc}", NOT_CONFIGURED) from exc


def _is_placeholder(raw: object) -> bool:
    """True for template placeholders and empty strings: both mean "not set here"."""
    if isinstance(raw, str):
        return not raw or PLACEHOLDER_MARK in raw
    if isinstance(raw, list):
        return any(isinstance(item, str) and PLACEHOLDER_MARK in item for item in raw)
    return False


def load_config_with_sources() -> tuple[Config, dict[str, str]]:
    """Merge defaults.toml < config.toml < CSU_AI_* env. Also says where each key came from."""
    cfg = Config()
    sources = {f.name: SOURCE_BUILTIN for f in fields(cfg)}
    layers: list[tuple[str, dict[str, object]]] = []
    defaults = defaults_file()
    if defaults is not None and defaults.is_file():
        layers.append((SOURCE_DEFAULTS, _read_toml(defaults)))
    path = config_file()
    if path.exists():
        user = _read_toml(path)
        # The template's placeholders must not outrank real release defaults.
        layers.append((SOURCE_FILE, {k: v for k, v in user.items() if not _is_placeholder(v)}))
    for f in fields(cfg):
        for source, values in layers:
            raw = values.get(f.name)
            if raw is not None:
                setattr(cfg, f.name, _coerce(f.name, raw, getattr(cfg, f.name)))
                sources[f.name] = source
        env = os.environ.get(f"CSU_AI_{f.name.upper()}")
        if env is not None:
            setattr(cfg, f.name, _coerce(f.name, env, getattr(cfg, f.name)))
            sources[f.name] = SOURCE_ENV
    validate(cfg)
    return cfg, sources


def load_config() -> Config:
    """Read defaults.toml and config.toml (if present), then apply CSU_AI_* overrides."""
    return load_config_with_sources()[0]


def _commented_template() -> str:
    """The template with every setting commented out, for builds that ship defaults."""
    lines = []
    for line in CONFIG_TEMPLATE.splitlines():
        if re.match(r"^[a-z_]+\s*=", line):
            line = "# " + line
        lines.append(line)
    header = "# This build ships CSU's settings. Uncomment a line only to override it.\n"
    return header + "\n".join(lines) + "\n"


def write_template(force: bool = False) -> Path:
    """Create config.toml from the template. Refuses to overwrite unless forced.

    When a defaults.toml is in use, every setting is written commented out so the
    file does not pin the template values over the release defaults.
    """
    path = config_file()
    if path.exists() and not force:
        raise CsuAiError(f"{path} already exists. Edit it directly.", SETTINGS_CONFLICT)
    path.parent.mkdir(parents=True, exist_ok=True)
    defaults = defaults_file()
    text = _commented_template() if defaults is not None and defaults.is_file() else CONFIG_TEMPLATE
    path.write_text(text, encoding="utf-8")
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
