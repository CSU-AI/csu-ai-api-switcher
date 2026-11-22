"""`csu-ai token`: stdout is the token only; failures go to stderr with a nonzero exit."""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from csu_ai import auth, cli
from csu_ai.config import msal_cache_file, write_template
from csu_ai.errors import CsuAiError
from tests.conftest import CLIENT, SECRET, TENANT, msal_cache_json


@pytest.fixture
def configured(monkeypatch):
    """Config via environment variables, plaintext cache so tests need no OS keychain."""
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")


def store(text: str) -> None:
    path = msal_cache_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_token_prints_only_the_token(configured, capsys, monkeypatch):
    store(msal_cache_json())
    monkeypatch.setattr(auth, "_build_app", lambda cfg: pytest.fail("hot path built MSAL"))
    assert cli.main(["token"]) == 0
    out = capsys.readouterr()
    assert out.out == SECRET + "\n"
    assert out.err == ""


def test_id_token_mode_prints_the_id_token(configured, capsys, monkeypatch):
    monkeypatch.setenv("CSU_AI_TOKEN_TYPE", "id")
    store(msal_cache_json(token_type="id"))
    assert cli.main(["token"]) == 0
    out = capsys.readouterr().out
    assert out.count(".") == 2 and out != SECRET + "\n"


def test_token_near_expiry_is_not_served_from_cache(configured, capsys, monkeypatch):
    store(msal_cache_json(expires_in=60))  # under the 5-minute margin
    calls = []

    class FakeApp:
        def get_accounts(self):
            return [{"home_account_id": "x"}]

        def acquire_token_silent_with_error(self, scopes, account, force_refresh):
            calls.append(force_refresh)
            return {"access_token": "FRESH-TOKEN", "expires_in": 3600}

    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    assert cli.main(["token"]) == 0
    assert capsys.readouterr().out == "FRESH-TOKEN\n"
    assert calls == [True]


def test_not_signed_in_fails_on_stderr_without_stdout(configured, capsys, monkeypatch):
    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda cfg: EmptyApp())
    assert cli.main(["token"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "csu-ai login" in out.err


def test_refresh_failure_never_opens_a_browser(configured, capsys, monkeypatch):
    store(msal_cache_json(expires_in=10))

    class FailingApp:
        def get_accounts(self):
            return [{"home_account_id": "x"}]

        def acquire_token_silent_with_error(self, *args, **kwargs):
            return {"error": "invalid_grant", "error_description": "AADSTS70043: expired\nTrace ID"}

        def acquire_token_interactive(self, *args, **kwargs):
            pytest.fail("token must never be interactive")

    monkeypatch.setattr(auth, "_build_app", lambda cfg: FailingApp())
    assert cli.main(["token"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "AADSTS70043" in out.err and "csu-ai login" in out.err
    assert SECRET not in out.err


def test_placeholder_config_fails_clearly(capsys):
    assert cli.main(["token"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "Not configured" in out.err


def test_unexpected_error_prints_only_the_exception_type(configured, capsys, monkeypatch):
    def boom(cfg):
        raise RuntimeError(f"leaky message {SECRET}")

    monkeypatch.setattr(auth, "_build_app", boom)
    assert cli.main(["token"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "RuntimeError" in out.err
    assert SECRET not in out.err


def test_reserved_scopes_are_rejected(configured, monkeypatch):
    monkeypatch.setenv("CSU_AI_SCOPES", "openid api://x/y")
    from csu_ai.config import load_config

    with pytest.raises(CsuAiError, match="openid"):
        load_config()


def test_token_info_repr_hides_the_token():
    info = auth.TokenInfo(SECRET, time.time() + 100, "me@colostate.edu")
    assert SECRET not in repr(info)


def test_hot_path_runs_fast_in_a_fresh_process(tmp_path):
    """Manual-measurement stand-in: `csu-ai token` with a cached token, in a new interpreter.

    The bound is loose on purpose (spec target: well under a second). The real number
    on this machine is printed with `pytest -s` and recorded in the README.
    """
    config_dir = tmp_path / "hot"
    config_dir.mkdir()
    (config_dir / "msal_cache.bin").write_text(msal_cache_json(), encoding="utf-8")
    env = {
        **os.environ,
        "CSU_AI_CONFIG_DIR": str(config_dir),
        "CSU_AI_TENANT_ID": TENANT,
        "CSU_AI_CLIENT_ID": CLIENT,
        "CSU_AI_SCOPES": f"api://{CLIENT}/access_as_user",
        "CSU_AI_ALLOW_PLAINTEXT_CACHE": "true",
    }
    command = [sys.executable, "-m", "csu_ai", "token"]
    subprocess.run(command, env=env, capture_output=True)  # warm bytecode caches
    started = time.perf_counter()
    done = subprocess.run(command, env=env, capture_output=True, text=True)
    elapsed = time.perf_counter() - started
    print(f"\nhot-path `csu-ai token`: {elapsed * 1000:.0f} ms")
    assert done.stdout == SECRET + "\n"
    assert done.stderr == ""
    assert elapsed < 1.5


def test_write_template_then_load_defaults_are_placeholders():
    from csu_ai.config import load_config

    write_template()
    assert set(load_config().placeholder_keys()) == {"tenant_id", "client_id", "gateway_url"}


def test_tenant_must_be_a_guid(configured, monkeypatch):
    from csu_ai.config import load_config

    monkeypatch.setenv("CSU_AI_TENANT_ID", "colostate.edu")
    with pytest.raises(CsuAiError, match="GUID"):
        load_config()


def test_msal_app_gets_a_network_timeout(configured, monkeypatch):
    import msal

    seen = {}

    class Capture:
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)

    monkeypatch.setattr(msal, "PublicClientApplication", Capture)
    from csu_ai.config import load_config

    auth._build_app(load_config())
    assert seen["timeout"] == auth.HTTP_TIMEOUT_SECONDS <= 10


def test_offline_refresh_gives_a_plain_message(configured, capsys, monkeypatch):
    store(msal_cache_json(expires_in=10))

    class OfflineApp:
        def get_accounts(self):
            return [{"home_account_id": "x"}]

        def acquire_token_silent_with_error(self, *args, **kwargs):
            raise ConnectionError("no route")

    monkeypatch.setattr(auth, "_build_app", lambda cfg: OfflineApp())
    assert cli.main(["token"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "Could not reach Microsoft" in out.err


def test_keychain_style_errors_become_store_help(configured, capsys, monkeypatch):
    class BrokenStore:
        def load(self):
            raise OSError("keychain locked")

    monkeypatch.setattr(auth, "open_persistence", lambda cfg: BrokenStore())
    assert cli.main(["token"]) == 1
    assert "credential store" in capsys.readouterr().err
