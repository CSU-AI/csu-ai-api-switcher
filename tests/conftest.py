"""Shared fixtures. Every test gets its own csu-ai and Claude config directories."""

from __future__ import annotations

import json
import time

import pytest

from csu_ai.config import Config

SECRET = "SECRET-TOKEN-do-not-print-0123456789"
TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
SCOPE = "api://22222222-2222-2222-2222-222222222222/access_as_user"


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    """Point csu-ai and Claude Code config at temp folders; clear conflicting env vars."""
    monkeypatch.setenv("CSU_AI_CONFIG_DIR", str(tmp_path / "csu-ai"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    for name in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    ):
        monkeypatch.delenv(name, raising=False)
    for key in (
        "TENANT_ID",
        "CLIENT_ID",
        "SCOPES",
        "GATEWAY_URL",
        "TOKEN_TYPE",
        "BUDGET_URL",
        "HAIKU_MODEL",
        "ALLOW_PLAINTEXT_CACHE",
        "DESKTOP_BEARER_TOKEN_TYPE",
        "HELPER_PATH",
        "DEFAULTS_FILE",
    ):
        monkeypatch.delenv(f"CSU_AI_{key}", raising=False)
    monkeypatch.chdir(tmp_path)  # so project-level .claude/ lookups see nothing
    return tmp_path


@pytest.fixture
def cfg() -> Config:
    return Config(
        tenant_id=TENANT,
        client_id=CLIENT,
        scopes=[SCOPE],
        gateway_url="https://gateway.example.edu",
        haiku_model="claude-haiku-test",
        allow_plaintext_cache=True,
    )


@pytest.fixture
def settings_path(tmp_path):
    return tmp_path / "claude" / "settings.json"


def msal_cache_json(token: str = SECRET, expires_in: float = 3600, token_type: str = "access"):
    """A cache document shaped like the one MSAL persists."""
    now = time.time()
    document = {
        "Account": {"acct": {"username": "student@colostate.edu"}},
        "AccessToken": {
            "k1": {
                "client_id": CLIENT,
                "realm": TENANT,
                "target": SCOPE.lower() + " openid profile",
                "secret": token,
                "expires_on": str(int(now + expires_in)),
            }
        },
        "IdToken": {},
    }
    if token_type == "id":
        document["IdToken"]["k2"] = {
            "client_id": CLIENT,
            "realm": TENANT,
            "secret": fake_jwt(now + expires_in),
        }
    return json.dumps(document)


def fake_jwt(exp: float) -> str:
    import base64

    def part(obj):
        raw = json.dumps(obj).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"
