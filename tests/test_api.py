"""csu_ai.api: structured results and stable error codes. No printing, no network."""

from __future__ import annotations

import json

import pytest

from csu_ai import api, auth
from csu_ai.config import msal_cache_file
from csu_ai.errors import CsuAiError
from tests.conftest import CLIENT, SECRET, TENANT, msal_cache_json
from tests.test_haiku_pin import OK_BODY, models_body, route_http

APP = "/Applications/CSU AI.app/Contents/Resources/csu-ai-cli/csu-ai"

STATUS_KEYS = {
    "mode",
    "settings_path",
    "signed_in",
    "username",
    "token_minutes_left",
    "gateway",
    "claude_desktop",
    "haiku_pin",
    "conflicts",
    "helper_path",
    "version",
}


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    monkeypatch.setenv("CSU_AI_HAIKU_MODEL", "claude-haiku-test")
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    monkeypatch.setenv("CSU_AI_HELPER_PATH", APP)


@pytest.fixture
def signed_in(configured):
    msal_cache_file().parent.mkdir(parents=True, exist_ok=True)
    msal_cache_file().write_text(msal_cache_json(), encoding="utf-8")


def test_status_signed_out(configured, monkeypatch):
    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda cfg: EmptyApp())
    data = api.status().to_dict()
    assert set(data) == STATUS_KEYS
    assert data["mode"] == "personal"
    assert data["signed_in"] is False
    assert data["username"] is None
    assert data["token_minutes_left"] is None
    assert data["gateway"] is None
    assert data["helper_path"] is None
    assert data["claude_desktop"] == {
        "installed": True,
        "version": None,
        "running": False,
        "mode": "pro",
        "our_profile_applied": False,
        "message": None,
    }
    json.dumps(data)  # serializable


def test_status_signed_in_and_on(signed_in, monkeypatch, settings_path):
    route_http(
        monkeypatch,
        {"/v1/models": (200, models_body("claude-haiku-gw")), "/me/budget": (200, OK_BODY)},
    )
    api.on()
    data = api.status().to_dict()
    assert data["mode"] == "csu"
    assert data["signed_in"] is True
    assert data["username"] == "student@colostate.edu"
    assert 50 <= data["token_minutes_left"] <= 60
    assert data["gateway"] == {
        "configured": True,
        "state": "ok",
        "message": "The gateway accepts your token. $12.40 left.",
        "balance_text": "$12.40 left",
    }
    assert data["haiku_pin"] == "claude-haiku-gw"
    assert data["helper_path"] == APP
    assert SECRET not in json.dumps(data)


def test_status_unconfigured_gateway(signed_in, monkeypatch):
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://REPLACE-WITH-GATEWAY-HOST")
    gw = api.status().to_dict()["gateway"]
    assert gw["configured"] is False


def test_on_and_off_results(configured, monkeypatch, settings_path):
    route_http(monkeypatch, {})  # not signed in: no gateway call expected
    monkeypatch.setattr(auth, "get_token", lambda cfg: (_ for _ in ()).throw(CsuAiError("x")))
    on = api.on().to_dict()
    assert on["mode"] == "csu" and on["changed"] is True and on["restart_needed"] is True
    assert on["settings_path"] == str(settings_path)
    again = api.on().to_dict()
    assert again["changed"] is False and again["restart_needed"] is False
    off = api.off().to_dict()
    assert off["mode"] == "personal" and off["changed"] is True
    assert set(off) == {"mode", "changed", "settings_path", "backup", "notes", "restart_needed"}
    second = api.off().to_dict()
    assert second["changed"] is False and second["notes"]


def test_on_refuses_placeholder_gateway_with_code(monkeypatch):
    with pytest.raises(CsuAiError) as info:
        api.on()
    assert info.value.code == "not_configured"


def test_on_refuses_transient_helper(configured, monkeypatch):
    monkeypatch.setenv("CSU_AI_HELPER_PATH", "/Volumes/CSU AI/csu-ai")
    monkeypatch.setattr(api, "_gateway_haiku", lambda cfg: pytest.fail("network before check"))
    with pytest.raises(CsuAiError) as info:
        api.on()
    assert info.value.code == "transient_path"


def test_prepare_uninstall_when_already_off(configured):
    data = api.prepare_uninstall().to_dict()
    assert data == {
        "mode": "personal",
        "changed": False,
        "notes": data["notes"],
        "claude_desktop": {"mode": "pro", "changed": False, "skipped": None},
    }


def test_not_signed_in_code(configured, monkeypatch):
    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda cfg: EmptyApp())
    with pytest.raises(CsuAiError) as info:
        auth.get_token(_cfg())
    assert info.value.code == "not_signed_in"


def _cfg():
    from csu_ai.config import load_config

    return load_config()


def test_keychain_unavailable_code(configured, monkeypatch):
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "false")

    def broken(cfg):
        raise CsuAiError(auth.STORE_HELP, "keychain_unavailable")

    monkeypatch.setattr(auth, "open_persistence", broken)
    with pytest.raises(CsuAiError) as info:
        auth.read_cached_token(_cfg())
    assert info.value.code == "keychain_unavailable"


def test_store_errors_map_oserror_to_keychain_unavailable():
    with pytest.raises(CsuAiError) as info, auth.store_errors():
        raise PermissionError("keychain locked")
    assert info.value.code == "keychain_unavailable"


def test_login_device_code_callback_and_result(configured, monkeypatch):
    from tests.test_login import FakeApp

    app = FakeApp()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    seen = []
    result = api.login(device_code=True, on_device_code=lambda *a: seen.append(a))
    assert seen == [("ABC", "", "Go to https://microsoft.com/devicelogin: ABC")]
    assert result.to_dict() == {"username": "student@colostate.edu"}


def test_login_passes_timeout_and_pages_to_msal(configured, monkeypatch):
    from tests.test_login import FakeApp

    got = {}

    class Recording(FakeApp):
        def acquire_token_interactive(self, scopes, prompt=None, **kwargs):
            got.update(kwargs)
            return self._result()

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Recording())
    api.login()
    assert got["timeout"] == auth.LOGIN_TIMEOUT_SECONDS
    assert "Signed in" in got["success_template"]
    assert "$error" in got["error_template"]


def test_login_failure_code(configured, monkeypatch):
    from tests.test_login import FakeApp

    class Denied(FakeApp):
        def acquire_token_interactive(self, *a, **k):
            return {"error": "access_denied"}

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Denied())
    with pytest.raises(CsuAiError) as info:
        api.login()
    assert info.value.code == "login_failed"


def test_logout_result(configured, monkeypatch):
    from tests.test_login import FakeApp

    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    result = api.logout()
    assert result.removed == 2
    assert result.to_dict() == {"signed_out": True}


def test_config_result_reports_sources(monkeypatch):
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://real.example.edu")
    data = api.config().to_dict()
    assert set(data) == {"config_dir", "values", "placeholders", "sources"}
    assert data["values"]["gateway_url"] == "https://real.example.edu"
    assert data["sources"]["gateway_url"] == "env"
    assert data["sources"]["tenant_id"] == "builtin"
    assert "gateway_url" not in data["placeholders"]
    assert "tenant_id" in data["placeholders"]


def test_unknown_tenant_is_not_configured():
    with pytest.raises(CsuAiError) as info, auth.store_errors():
        raise ValueError("Unable to get authority configuration for https://login...")
    assert info.value.code == "not_configured"


def test_status_survives_an_unexpected_sign_in_error(configured, monkeypatch):
    def boom(cfg):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(auth, "get_token", boom)
    result = api.status()
    assert result.signed_in is False
    assert "RuntimeError" in result.sign_in_error and SECRET not in result.sign_in_error


def test_login_timeout_is_login_failed(configured, monkeypatch):
    from msal.oauth2cli.oauth2 import BrowserInteractionTimeoutError

    from tests.test_login import FakeApp

    class Slow(FakeApp):
        def acquire_token_interactive(self, *a, **k):
            raise BrowserInteractionTimeoutError("User did not complete the flow in time")

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Slow())
    with pytest.raises(CsuAiError) as info:
        api.login()
    assert info.value.code == "login_failed"
    assert "timed out" in str(info.value)
