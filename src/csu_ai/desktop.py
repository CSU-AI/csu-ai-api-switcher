"""`csu-ai desktop`: the Claude Desktop gateway profile, built from the config.

Claude Desktop does not run apiKeyHelper. It signs in to the gateway itself
(browser SSO against CSU Entra) once the student imports a profile in its
in-app configuration editor. This module writes that profile; it holds public
configuration only (URLs and ids, no secrets).

Steps follow Anthropic's docs, read 2026-11-28:
https://claude.com/docs/third-party/claude-desktop/in-app-configuration#set-up-a-device-without-mdm
https://claude.com/docs/third-party/claude-desktop/gateway#set-up-single-sign-on
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from csu_ai.config import PLACEHOLDER_MARK, Config
from csu_ai.errors import NOT_CONFIGURED, CsuAiError

DISPLAY_NAME = "CSU AI Gateway"
PROFILE_FILENAME = "csu-ai-gateway-profile.json"
DOCS_URL = (
    "https://claude.com/docs/third-party/claude-desktop/in-app-configuration"
    "#set-up-a-device-without-mdm"
)
BEARER_TOKEN_TYPES = ("access_token", "id_token")
# "external-idp" is the current kind (students must run the latest Claude
# Desktop). "interactive" + inferenceGatewayOidc is deprecated: Desktop still
# reads it as "external-idp" but shows a warning.
CREDENTIAL_KINDS = ("interactive", "external-idp")

STEPS = [
    "Open Claude Desktop and turn on Developer mode. macOS: menu bar Help > Troubleshooting > "
    "Enable Developer Mode. Windows and Linux: the ☰ menu on the sign-in screen.",
    "Choose Developer > Configure Third-Party Inference…",
    "In the configuration picker at the top right, choose Import configuration… and select "
    "the profile file csu-ai wrote.",
    "Check that the name reads CSU AI Gateway, click Apply Changes, then Relaunch now.",
    "When Claude Desktop reopens it sends you to the CSU sign-in page in your browser. "
    "Sign in with your CSU account.",
]


# Every key build_profile can write. The switch replaces these in our saved
# profile (dropping ones no longer produced) and leaves any other key alone.
OWNED_KEYS = (
    "deploymentDisplayName",
    "deploymentDisplaySubtitle",
    "inferenceProvider",
    "inferenceGatewayBaseUrl",
    "inferenceCredentialKind",
    "inferenceGatewayOidc",
    "banner",
)
BANNER_TEXT_COLOR = "#FFFFFF"
HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _bad(key: str, why: str) -> CsuAiError:
    return CsuAiError(f"{key} {why}. Fix it in the config file (`csu-ai config`).", NOT_CONFIGURED)


def _one_line(key: str, value: str, max_len: int) -> str:
    text = value.strip()
    if "\n" in text or "\r" in text:
        raise _bad(key, "must be one line")
    if not 1 <= len(text) <= max_len:
        raise _bad(key, f"must be 1 to {max_len} characters")
    return text


def _https_link(key: str, value: str) -> str:
    link = value.strip()
    try:
        parts = urlsplit(link)
    except ValueError as exc:
        raise _bad(key, "is not a valid URL") from exc
    if parts.scheme != "https" or not parts.hostname:
        raise _bad(key, "must be an https:// URL")
    if parts.username is not None or parts.password is not None:
        raise _bad(key, "must not contain a user name or password")
    return link


def build_banner(cfg: Config) -> dict[str, Any] | None:
    """The `banner` key (Anthropic docs: configuration#banner), or None when turned off."""
    if not cfg.desktop_banner_enabled:
        return None
    color = cfg.desktop_banner_color.strip()
    if not HEX_COLOR.match(color):
        raise _bad("desktop_banner_color", "must look like #RRGGBB")
    banner: dict[str, Any] = {
        "enabled": True,
        "text": _one_line("desktop_banner_text", cfg.desktop_banner_text, 200),
        "backgroundColor": color,
        "textColor": BANNER_TEXT_COLOR,
    }
    if cfg.desktop_banner_link.strip():
        banner["linkUrl"] = _https_link("desktop_banner_link", cfg.desktop_banner_link)
    return banner


def gateway_base_url(url: str) -> str:
    """The gateway URL as Claude Desktop wants it: no trailing slash, no /v1."""
    base = url.strip().rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    return base


def build_profile(cfg: Config) -> dict[str, Any]:
    """The profile document. Refuses placeholder values (not_configured)."""
    cfg.require_real_values("tenant_id", "client_id", "gateway_url")
    if not cfg.scopes or any(PLACEHOLDER_MARK in s for s in cfg.scopes):
        raise CsuAiError(
            "Not configured yet: scopes. Run `csu-ai config` to see where the config file "
            "lives, or set CSU_AI_SCOPES.",
            NOT_CONFIGURED,
        )
    token_type = cfg.desktop_bearer_token_type
    if token_type not in BEARER_TOKEN_TYPES:
        raise CsuAiError(
            f"desktop_bearer_token_type must be one of {', '.join(BEARER_TOKEN_TYPES)}, "
            f"not {token_type!r}.",
            NOT_CONFIGURED,
        )
    kind = cfg.desktop_credential_kind
    if kind not in CREDENTIAL_KINDS:
        raise CsuAiError(
            f"desktop_credential_kind must be one of {', '.join(CREDENTIAL_KINDS)}, not {kind!r}.",
            NOT_CONFIGURED,
        )
    scopes = list(cfg.scopes)
    # Docs: with id_token and explicit scopes Desktop does not add offline_access,
    # so students would have to sign in again every hour.
    if token_type == "id_token" and "offline_access" not in {s.lower() for s in scopes}:
        scopes.append("offline_access")
    profile: dict[str, Any] = {"deploymentDisplayName": DISPLAY_NAME}
    if cfg.desktop_display_subtitle.strip():
        profile["deploymentDisplaySubtitle"] = _one_line(
            "desktop_display_subtitle", cfg.desktop_display_subtitle, 60
        )
    profile.update(
        {
            "inferenceProvider": "gateway",
            "inferenceGatewayBaseUrl": gateway_base_url(cfg.gateway_url),
            "inferenceCredentialKind": kind,
            "inferenceGatewayOidc": {
                "clientId": cfg.client_id,
                "issuer": f"https://login.microsoftonline.com/{cfg.tenant_id}/v2.0",
                "bearerTokenType": token_type,
                "scopes": " ".join(scopes),
            },
        }
    )
    banner = build_banner(cfg)
    if banner is not None:
        profile["banner"] = banner
    return profile


def default_profile_path() -> Path:
    """Downloads if it exists, else the home folder."""
    home = Path.home()
    downloads = home / "Downloads"
    return (downloads if downloads.is_dir() else home) / PROFILE_FILENAME


def write_profile(profile: dict[str, Any], path: Path) -> Path:
    """Write atomically: temp file in the same folder, then rename over the target."""
    path = path.expanduser()
    if path.is_dir():
        path = path / PROFILE_FILENAME
    path = path.absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(profile, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.chmod(tmp_name, 0o644)  # mkstemp makes it 0600; the profile is public config
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return path


def desktop_installed() -> bool | None:
    """Best effort: is Claude Desktop installed? None where we cannot tell (Linux)."""
    if sys.platform == "darwin":
        candidates = [
            Path("/Applications/Claude.app"),
            Path.home() / "Applications" / "Claude.app",
        ]
        return any(c.exists() for c in candidates)
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return None
        candidates = [
            Path(local) / "AnthropicClaude",
            Path(local) / "Programs" / "Claude",
        ]
        return any(c.exists() for c in candidates)
    return None
