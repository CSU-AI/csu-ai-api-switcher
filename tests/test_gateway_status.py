"""Gateway answers (200/401/402/403/404/unreachable) as seen by status and the status line."""

from __future__ import annotations

import io
import json
import time
import urllib.error

import pytest

from csu_ai import auth, cli, gateway, statusline
from csu_ai import claude_settings as cs
from csu_ai.config import balance_cache_file, msal_cache_file
from tests.conftest import CLIENT, SECRET, TENANT, msal_cache_json


@pytest.mark.parametrize(
    ("code", "state", "needle"),
    [
        (200, gateway.OK, "accepts"),
        (401, gateway.UNAUTHORIZED, "csu-ai login"),
        (402, gateway.EXHAUSTED, "used up"),
        (403, gateway.NO_ALLOCATION, "no CSU AI budget"),
        (404, gateway.NO_ENDPOINT, "balance"),
        (500, gateway.ERROR, "500"),
    ],
)
def test_interpret_maps_status_codes(code, state, needle):
    result = gateway.interpret(code, b'{"remaining_usd": 12.4}')
    assert result.state == state
    assert needle in result.message


def test_interpret_200_reads_the_balance():
    result = gateway.interpret(200, b'{"remaining_usd": 12.4}')
    assert result.balance_usd == 12.4
    assert "$12.40" in result.message
    assert gateway.interpret(200, b"not json").balance_usd is None


class FakeResponse(io.BytesIO):
    def __init__(self, status, body=b""):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def patch_http(monkeypatch, status=200, body=b'{"remaining_usd": 12.4}', error=None):
    seen = []

    def fake_urlopen(request, timeout):
        seen.append(request)
        if error is not None:
            raise error
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b""))
        return FakeResponse(status, body)

    monkeypatch.setattr(gateway.urllib.request, "urlopen", fake_urlopen)
    return seen


def test_fetch_budget_sends_bearer_and_maps_errors(monkeypatch):
    seen = patch_http(monkeypatch)
    assert gateway.fetch_budget("https://g/me/budget", "tok").balance_usd == 12.4
    assert seen[0].get_header("Authorization") == "Bearer tok"
    for code in (401, 402, 403, 404):
        patch_http(monkeypatch, status=code)
        assert gateway.fetch_budget("https://g/me/budget", "tok").state != gateway.OK
    patch_http(monkeypatch, error=urllib.error.URLError("down"))
    assert gateway.fetch_budget("https://g/me/budget", "tok").state == gateway.UNREACHABLE
    patch_http(monkeypatch, error=TimeoutError())
    assert gateway.fetch_budget("https://g/me/budget", "tok").state == gateway.UNREACHABLE


@pytest.fixture
def signed_in(cfg, monkeypatch, settings_path):
    """CSU mode on, a valid token in the cache, config through the environment."""
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    msal_cache_file().parent.mkdir(parents=True, exist_ok=True)
    msal_cache_file().write_text(msal_cache_json(), encoding="utf-8")
    cs.turn_on(cfg, settings_path)


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (200, "CSU AI GATEWAY · $12.40 left"),
        (401, "run csu-ai login"),
        (402, "budget used up"),
        (403, "no budget assigned"),
    ],
)
def test_statusline_text(signed_in, monkeypatch, capsys, code, expected):
    patch_http(monkeypatch, status=code)
    assert cli.main(["statusline"]) == 0
    out = capsys.readouterr().out
    assert expected in out
    assert SECRET not in out
    assert out.endswith("\n")


def test_statusline_balance_is_green(signed_in, monkeypatch, capsys):
    patch_http(monkeypatch)
    cli.main(["statusline"])
    assert capsys.readouterr().out.startswith("\033[32m")


def test_statusline_offline_is_neutral_and_cached(signed_in, monkeypatch, capsys):
    seen = patch_http(monkeypatch, error=urllib.error.URLError("down"))
    cli.main(["statusline"])
    assert "offline" in capsys.readouterr().out
    cli.main(["statusline"])  # second call must not retry the network
    assert len(seen) == 1


def test_statusline_caches_balance_for_a_minute(signed_in, monkeypatch, capsys):
    seen = patch_http(monkeypatch)
    cli.main(["statusline"])
    cli.main(["statusline"])
    assert len(seen) == 1
    # Age the cache past 60 s: the gateway is asked again.
    cache = json.loads(balance_cache_file().read_text())
    cache["fetched_at"] = time.time() - 120
    balance_cache_file().write_text(json.dumps(cache))
    cli.main(["statusline"])
    assert len(seen) == 2


def test_statusline_prints_nothing_when_csu_is_off(signed_in, monkeypatch, capsys):
    cs.turn_off()
    seen = patch_http(monkeypatch)
    assert cli.main(["statusline"]) == 0
    assert capsys.readouterr().out == ""
    assert seen == []


def test_statusline_drains_stdin(signed_in, monkeypatch):
    patch_http(monkeypatch)
    stdin = io.StringIO('{"model": {"id": "x"}}')
    from csu_ai.config import load_config

    statusline.run(load_config(), stdin=stdin)
    assert stdin.read() == ""


def test_statusline_without_a_cached_token_does_not_refresh(signed_in, monkeypatch, capsys):
    msal_cache_file().write_text(msal_cache_json(expires_in=5), encoding="utf-8")
    monkeypatch.setattr(auth, "_build_app", lambda cfg: pytest.fail("status line refreshed"))
    seen = patch_http(monkeypatch)
    cli.main(["statusline"])
    assert "csu-ai login" in capsys.readouterr().out
    assert seen == []


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (200, "$12.40 left"),
        (401, "rejected your token"),
        (402, "used up"),
        (403, "no CSU AI budget"),
        (404, "does not offer a balance endpoint"),
    ],
)
def test_status_command(signed_in, monkeypatch, capsys, code, expected):
    patch_http(monkeypatch, status=code)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "CSU AI Gateway (csu-ai on)" in out
    assert "student@colostate.edu" in out
    assert expected in out
    assert SECRET not in out


def test_status_unreachable_and_personal_mode(signed_in, monkeypatch, capsys):
    patch_http(monkeypatch, error=urllib.error.URLError("down"))
    cli.main(["status"])
    assert "Could not reach the gateway" in capsys.readouterr().out
    cs.turn_off()
    cli.main(["status"])
    assert "Personal" in capsys.readouterr().out


def test_status_when_not_signed_in(cfg, monkeypatch, capsys):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")

    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda c: EmptyApp())
    assert cli.main(["status"]) == 0
    assert "Signed in: no" in capsys.readouterr().out


def test_no_token_in_logs(signed_in, monkeypatch, capsys, caplog):
    caplog.set_level("DEBUG")
    patch_http(monkeypatch)
    for command in (["status"], ["statusline"], ["config"]):
        cli.main(command)
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert SECRET not in caplog.text


def test_mode_changes_clear_the_balance_cache(signed_in, monkeypatch):
    patch_http(monkeypatch)
    cli.main(["statusline"])
    assert balance_cache_file().exists()
    cli.main(["off"])
    assert not balance_cache_file().exists()
    cli.main(["statusline"])  # nothing printed, nothing cached while off
    cli.main(["on"])
    assert not balance_cache_file().exists()
