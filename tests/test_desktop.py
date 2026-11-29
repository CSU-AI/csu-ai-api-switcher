"""`csu-ai desktop`: the Claude Desktop gateway profile."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from csu_ai import api, cli, desktop
from csu_ai.config import Config
from csu_ai.errors import CsuAiError
from tests.conftest import CLIENT, SCOPE, TENANT


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", SCOPE)
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu/")


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


def test_profile_shape(cfg):
    assert desktop.build_profile(cfg) == {
        "deploymentDisplayName": "CSU AI Gateway",
        "inferenceProvider": "gateway",
        "inferenceGatewayBaseUrl": "https://gateway.example.edu",
        "inferenceCredentialKind": "external-idp",
        "inferenceGatewayOidc": {
            "clientId": CLIENT,
            "issuer": f"https://login.microsoftonline.com/{TENANT}/v2.0",
            "bearerTokenType": "access_token",
            "scopes": SCOPE,
        },
        "banner": {
            "enabled": True,
            "text": "You're using Claude through the CSU AI Gateway",
            "backgroundColor": "#1E4D2B",
            "textColor": "#FFFFFF",
        },
    }


def test_banner_link_and_subtitle_are_optional(cfg):
    cfg.desktop_banner_link = " https://ai.colostate.edu/help "
    cfg.desktop_display_subtitle = "  Colorado State University "
    profile = desktop.build_profile(cfg)
    assert profile["banner"]["linkUrl"] == "https://ai.colostate.edu/help"
    assert profile["deploymentDisplaySubtitle"] == "Colorado State University"
    assert list(profile)[:2] == ["deploymentDisplayName", "deploymentDisplaySubtitle"]


def test_banner_can_be_turned_off(cfg):
    cfg.desktop_banner_enabled = False
    assert "banner" not in desktop.build_profile(cfg)


def test_banner_text_is_trimmed(cfg):
    cfg.desktop_banner_text = "  Hello  "
    assert desktop.build_profile(cfg)["banner"]["text"] == "Hello"


@pytest.mark.parametrize(
    "key,value",
    [
        ("desktop_banner_text", ""),
        ("desktop_banner_text", "   "),
        ("desktop_banner_text", "two\nlines"),
        ("desktop_banner_text", "x" * 201),
        ("desktop_banner_color", "1E4D2B"),
        ("desktop_banner_color", "#1E4D2"),
        ("desktop_banner_color", "#GGGGGG"),
        ("desktop_banner_color", "green"),
        ("desktop_banner_link", "http://ai.colostate.edu"),
        ("desktop_banner_link", "https://user:pw@ai.colostate.edu"),
        ("desktop_banner_link", "https://user@ai.colostate.edu"),
        ("desktop_banner_link", "javascript:alert(1)"),
        ("desktop_banner_link", "https://"),
        ("desktop_display_subtitle", "x" * 61),
        ("desktop_display_subtitle", "a\rb"),
    ],
)
def test_bad_banner_values_are_not_configured(cfg, key, value):
    setattr(cfg, key, value)
    with pytest.raises(CsuAiError) as info:
        desktop.build_profile(cfg)
    assert info.value.code == "not_configured"
    assert key in str(info.value)


def test_banner_limits_are_inclusive(cfg):
    cfg.desktop_banner_text = "x" * 200
    cfg.desktop_display_subtitle = "y" * 60
    profile = desktop.build_profile(cfg)
    assert len(profile["banner"]["text"]) == 200
    assert len(profile["deploymentDisplaySubtitle"]) == 60


def test_banner_settings_come_from_env(monkeypatch):
    from csu_ai.config import load_config

    monkeypatch.setenv("CSU_AI_DESKTOP_BANNER_ENABLED", "false")
    monkeypatch.setenv("CSU_AI_DESKTOP_BANNER_COLOR", "#000000")
    cfg = load_config()
    assert cfg.desktop_banner_enabled is False and cfg.desktop_banner_color == "#000000"


def test_gateway_url_loses_v1_and_slash(cfg):
    cfg.gateway_url = "https://gateway.example.edu/v1/"
    assert desktop.build_profile(cfg)["inferenceGatewayBaseUrl"] == "https://gateway.example.edu"


def test_scopes_are_joined_with_spaces(cfg):
    cfg.scopes = ["api://a/x", "api://a/y"]
    assert desktop.build_profile(cfg)["inferenceGatewayOidc"]["scopes"] == "api://a/x api://a/y"


def test_id_token_mode_adds_offline_access(cfg):
    cfg.desktop_bearer_token_type = "id_token"
    oidc = desktop.build_profile(cfg)["inferenceGatewayOidc"]
    assert oidc["bearerTokenType"] == "id_token"
    assert oidc["scopes"] == f"{SCOPE} offline_access"


def test_bad_bearer_token_type_is_refused(cfg):
    cfg.desktop_bearer_token_type = "bearer"
    with pytest.raises(CsuAiError) as info:
        desktop.build_profile(cfg)
    assert info.value.code == "not_configured"


@pytest.mark.parametrize("key", ["tenant_id", "client_id", "gateway_url"])
def test_placeholders_are_refused(cfg, key):
    setattr(cfg, key, "REPLACE-ME")
    with pytest.raises(CsuAiError) as info:
        desktop.build_profile(cfg)
    assert info.value.code == "not_configured"
    assert key in str(info.value)


def test_placeholder_scope_is_refused(cfg):
    cfg.scopes = Config().scopes
    with pytest.raises(CsuAiError, match="scopes") as info:
        desktop.build_profile(cfg)
    assert info.value.code == "not_configured"


def test_default_path_prefers_downloads(home):
    assert desktop.default_profile_path() == home / desktop.PROFILE_FILENAME
    (home / "Downloads").mkdir()
    assert desktop.default_profile_path() == home / "Downloads" / desktop.PROFILE_FILENAME


def test_write_is_atomic_and_leaves_no_temp_files(tmp_path, cfg):
    target = tmp_path / "out" / "profile.json"
    target.parent.mkdir()
    target.write_text("old", encoding="utf-8")
    written = desktop.write_profile(desktop.build_profile(cfg), target)
    assert written == target
    assert json.loads(target.read_text())["deploymentDisplayName"] == "CSU AI Gateway"
    assert sorted(p.name for p in target.parent.iterdir()) == ["profile.json"]


def test_failed_write_keeps_the_old_file(tmp_path, cfg, monkeypatch):
    target = tmp_path / "profile.json"
    target.write_text("old", encoding="utf-8")

    def fail(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(desktop.os, "replace", fail)
    with pytest.raises(OSError):
        desktop.write_profile(desktop.build_profile(cfg), target)
    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["profile.json"]


def test_out_may_be_a_directory(tmp_path, cfg):
    written = desktop.write_profile(desktop.build_profile(cfg), tmp_path)
    assert written == tmp_path / desktop.PROFILE_FILENAME


def test_desktop_installed_on_macos(home, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    real_exists = Path.exists
    monkeypatch.setattr(
        Path, "exists", lambda p: False if str(p) == "/Applications/Claude.app" else real_exists(p)
    )
    assert desktop.desktop_installed() is False
    (home / "Applications" / "Claude.app").mkdir(parents=True)
    assert desktop.desktop_installed() is True


def test_desktop_installed_on_windows_and_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert desktop.desktop_installed() is False
    (tmp_path / "AnthropicClaude").mkdir()
    assert desktop.desktop_installed() is True
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    assert desktop.desktop_installed() is None


def test_api_desktop_result(configured, home):
    result = api.desktop_export().to_dict()
    assert set(result) == {"path", "profile", "steps", "docs_url", "desktop_installed"}
    assert result["path"] == str(home / desktop.PROFILE_FILENAME)
    assert json.loads(Path(result["path"]).read_text()) == result["profile"]
    assert result["steps"] and result["docs_url"].startswith("https://claude.com/docs/")


def test_cli_desktop_human_and_json(configured, home, tmp_path, capsys):
    out = tmp_path / "x.json"
    assert cli.main(["desktop", "export", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert str(out) in text and "Import configuration" in text
    assert cli.main(["--json", "desktop", "export", "--out", str(out)]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["ok"] is True and body["data"]["path"] == str(out)


def test_cli_desktop_refuses_placeholders_and_writes_nothing(home, capsys):
    assert cli.main(["--json", "desktop", "export"]) == 1
    body = json.loads(capsys.readouterr().out)
    assert body["error"]["code"] == "not_configured"
    assert not (home / desktop.PROFILE_FILENAME).exists()
    assert os.listdir(home) == []


def test_credential_kind_can_still_be_interactive(cfg):
    cfg.desktop_credential_kind = "interactive"
    assert desktop.build_profile(cfg)["inferenceCredentialKind"] == "interactive"


def test_bad_credential_kind_is_refused(cfg):
    cfg.desktop_credential_kind = "password"
    with pytest.raises(CsuAiError) as info:
        desktop.build_profile(cfg)
    assert info.value.code == "not_configured"
