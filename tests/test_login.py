"""login / logout / config, with MSAL mocked. No browser, no network."""

from __future__ import annotations

import stat
import sys

import pytest

from csu_ai import auth, cli
from csu_ai.config import config_file, load_config, msal_cache_file
from tests.conftest import CLIENT, SECRET, TENANT


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")


class FakeApp:
    def __init__(self):
        self.calls = []
        self.removed = []

    def acquire_token_interactive(self, scopes, prompt=None, **kwargs):
        self.calls.append(("interactive", scopes))
        return self._result()

    def initiate_device_flow(self, scopes):
        self.calls.append(("device_start", scopes))
        return {"user_code": "ABC", "message": "Go to https://microsoft.com/devicelogin: ABC"}

    def acquire_token_by_device_flow(self, flow):
        self.calls.append(("device_finish", flow["user_code"]))
        return self._result()

    def get_accounts(self):
        return [{"home_account_id": "a"}, {"home_account_id": "b"}]

    def remove_account(self, account):
        self.removed.append(account)

    @staticmethod
    def _result():
        return {
            "access_token": SECRET,
            "expires_in": 3600,
            "id_token_claims": {"preferred_username": "student@colostate.edu"},
        }


def test_login_uses_browser_by_default_and_never_prints_the_token(configured, monkeypatch, capsys):
    app = FakeApp()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    assert cli.main(["login"]) == 0
    out = capsys.readouterr()
    assert app.calls[0][0] == "interactive"
    assert "student@colostate.edu" in out.out
    assert SECRET not in out.out + out.err


def test_login_device_code_flag(configured, monkeypatch, capsys):
    app = FakeApp()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    assert cli.main(["login", "--device-code"]) == 0
    assert [c[0] for c in app.calls] == ["device_start", "device_finish"]
    assert "microsoft.com/devicelogin" in capsys.readouterr().out


def test_login_failure_reports_error_code(configured, monkeypatch, capsys):
    class Denied(FakeApp):
        def acquire_token_interactive(self, *a, **k):
            return {"error": "access_denied", "error_description": "AADSTS53003: blocked\nmore"}

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Denied())
    assert cli.main(["login"]) == 1
    err = capsys.readouterr().err
    assert "AADSTS53003" in err


def test_allow_plaintext_flag_is_remembered_in_the_config_file(configured, monkeypatch):
    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    assert not load_config().allow_plaintext_cache
    cli.main(["login", "--allow-plaintext-cache"])
    assert "allow_plaintext_cache = true" in config_file().read_text()
    assert load_config().allow_plaintext_cache  # so `token` needs no flag


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX permissions")
def test_plaintext_cache_file_is_private(configured, monkeypatch):
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    auth.open_persistence(load_config())
    mode = stat.S_IMODE(msal_cache_file().stat().st_mode)
    assert mode == 0o600


def test_missing_credential_store_fails_clearly_instead_of_writing_plaintext(
    configured, monkeypatch, capsys
):
    import msal_extensions

    def no_libsecret(*args, **kwargs):
        raise ImportError("No module named 'gi'")

    monkeypatch.setattr(auth.sys, "platform", "linux")
    monkeypatch.setattr(msal_extensions, "LibsecretPersistence", no_libsecret)
    monkeypatch.setattr(auth, "SecretStoragePersistence", no_libsecret)  # no keyring either
    assert cli.main(["token"]) == 1
    err = capsys.readouterr().err
    assert "--allow-plaintext-cache" in err
    assert not msal_cache_file().exists()  # nothing was written


def test_logout_removes_all_accounts(configured, monkeypatch, capsys):
    app = FakeApp()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    assert cli.main(["logout"]) == 0
    assert len(app.removed) == 2
    assert "Signed out" in capsys.readouterr().out


def test_config_init_and_show(capsys):
    assert cli.main(["config", "--init"]) == 0
    assert config_file().exists()
    assert cli.main(["config", "--init"]) == 1  # refuses to overwrite
    capsys.readouterr()
    assert cli.main(["config"]) == 0
    assert "Still placeholders" in capsys.readouterr().out


def test_env_overrides_file(monkeypatch):
    cli.main(["config", "--init"])
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://real.example.edu")
    monkeypatch.setenv("CSU_AI_SCOPES", "api://a/b api://c/d")
    cfg = load_config()
    assert cfg.gateway_url == "https://real.example.edu"
    assert cfg.scopes == ["api://a/b", "api://c/d"]
    assert cfg.effective_budget_url == "https://real.example.edu/me/budget"


def test_on_refuses_placeholder_gateway(capsys, settings_path):
    assert cli.main(["on"]) == 1
    assert "gateway_url" in capsys.readouterr().err
    assert not settings_path.exists()


def test_on_off_commands_end_to_end(monkeypatch, capsys, settings_path):
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    assert cli.main(["on"]) == 0
    assert settings_path.exists()
    assert cli.main(["off"]) == 0
    assert not settings_path.exists()


def test_login_drops_other_accounts_so_refresh_uses_the_new_one(configured, monkeypatch):
    old = {"home_account_id": "old.tenant", "local_account_id": "old", "realm": "tenant"}
    # A B2B guest: home_account_id names the home tenant, not this one.
    new = {"home_account_id": "new.home", "local_account_id": "NEW", "realm": "tenant"}

    class Switch(FakeApp):
        def get_accounts(self):
            return [old, new]

        @staticmethod
        def _result():
            return {**FakeApp._result(), "id_token_claims": {"oid": "new", "tid": "tenant"}}

    app = Switch()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    assert cli.main(["login"]) == 0
    assert app.removed == [old]


def test_login_keeps_accounts_when_none_matches_the_sign_in(configured, monkeypatch):
    class NoMatch(FakeApp):
        @staticmethod
        def _result():
            return {**FakeApp._result(), "id_token_claims": {"oid": "x", "tid": "y"}}

    app = NoMatch()
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    assert cli.main(["login"]) == 0
    assert app.removed == []


def test_id_token_mode_without_scopes_still_requests_a_refresh_token(configured, monkeypatch):
    monkeypatch.setenv("CSU_AI_TOKEN_TYPE", "id")
    monkeypatch.setenv("CSU_AI_SCOPES", "")
    app = FakeApp()
    app._result = lambda: {"id_token": "a.b.c", "id_token_claims": {}}
    monkeypatch.setattr(auth, "_build_app", lambda cfg: app)
    monkeypatch.setattr(auth, "_jwt_expiry", lambda token: 9_999_999_999.0)
    assert cli.main(["login"]) == 0
    # MSAL adds offline_access only when at least one scope is passed.
    assert app.calls[0] == ("interactive", list(auth.ID_MODE_DEFAULT_SCOPES))
