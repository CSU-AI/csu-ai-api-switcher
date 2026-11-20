"""The Haiku pin: `on` and `status` ask the gateway's /v1/models; `token` never does."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from csu_ai import claude_settings as cs
from csu_ai import cli, gateway
from csu_ai.config import msal_cache_file, state_file
from tests.conftest import CLIENT, SECRET, TENANT, msal_cache_json

OK_BODY = b'{"remaining_usd": 12.4, "currency": "USD", "state": "ok"}'
CONFIGURED = "claude-haiku-test"


def models_body(*ids: str) -> bytes:
    data = [
        {"type": "model", "id": i, "display_name": i, "created_at": "2026-11-01T00:00:00Z"}
        for i in ids
    ]
    return json.dumps(
        {
            "data": data,
            "has_more": False,
            "first_id": ids[0] if ids else None,
            "last_id": ids[-1] if ids else None,
        }
    ).encode()


class FakeResponse(io.BytesIO):
    def __init__(self, status, body=b""):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def route_http(monkeypatch, routes):
    """Answer by URL suffix. An outcome is (status, body) or an exception to raise."""
    seen = []

    def fake_urlopen(request, timeout):
        seen.append(request)
        for suffix, outcome in routes.items():
            if request.full_url.endswith(suffix):
                if isinstance(outcome, BaseException):
                    raise outcome
                status, body = outcome
                if status != 200:
                    raise urllib.error.HTTPError(request.full_url, status, "x", {}, io.BytesIO(b""))
                return FakeResponse(status, body)
        pytest.fail(f"unexpected request to {request.full_url}")

    monkeypatch.setattr(gateway.urllib.request, "urlopen", fake_urlopen)
    return seen


@pytest.fixture
def sign_in(monkeypatch):
    """A valid stored sign-in and the config via environment. Does not turn CSU on."""
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    monkeypatch.setenv("CSU_AI_HAIKU_MODEL", CONFIGURED)
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    msal_cache_file().parent.mkdir(parents=True, exist_ok=True)
    msal_cache_file().write_text(msal_cache_json(), encoding="utf-8")


def write_settings(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# Parsing and the HTTP call
# --------------------------------------------------------------------------


def test_pick_haiku_takes_the_first_haiku_in_gateway_order():
    body = models_body(
        "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-haiku-5-4"
    )
    assert gateway.pick_haiku(body) == "claude-haiku-5-5"


def test_pick_haiku_none_when_no_haiku_or_bad_body():
    assert gateway.pick_haiku(models_body("claude-opus-5-5")) is None
    assert gateway.pick_haiku(models_body()) is None
    assert gateway.pick_haiku(b"not json") is None
    assert gateway.pick_haiku(b'["claude-haiku-5-5"]') is None
    assert gateway.pick_haiku(b'{"data": [{"id": 7}, "haiku", {"id": "claude-haiku-5-5"}]}') == (
        "claude-haiku-5-5"
    )


def test_fetch_haiku_model_asks_v1_models_with_the_bearer_token(monkeypatch):
    seen = route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-5"))})
    assert gateway.fetch_haiku_model("https://g/", "tok") == "claude-haiku-5-5"
    assert seen[0].full_url == "https://g/v1/models"
    assert seen[0].get_header("Authorization") == "Bearer tok"


@pytest.mark.parametrize(
    "outcome",
    [
        (401, b""),
        (500, b""),
        (200, models_body()),
        (200, b"<html>proxy</html>"),
        urllib.error.URLError("down"),
        TimeoutError(),
    ],
)
def test_fetch_haiku_model_is_none_on_any_failure(monkeypatch, outcome):
    route_http(monkeypatch, {"/v1/models": outcome})
    assert gateway.fetch_haiku_model("https://g", "tok") is None


# --------------------------------------------------------------------------
# on
# --------------------------------------------------------------------------


def test_on_pins_the_gateways_haiku(sign_in, monkeypatch, settings_path):
    route_http(
        monkeypatch, {"/v1/models": (200, models_body("claude-opus-5-5", "claude-haiku-5-6"))}
    )
    assert cli.main(["on"]) == 0
    assert (
        json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"]
        == "claude-haiku-5-6"
    )


@pytest.mark.parametrize(
    "outcome",
    [(200, models_body()), urllib.error.URLError("down"), (401, b"")],
)
def test_on_falls_back_to_the_configured_haiku(sign_in, monkeypatch, settings_path, outcome):
    route_http(monkeypatch, {"/v1/models": outcome})
    assert cli.main(["on"]) == 0
    assert (
        json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == CONFIGURED
    )


def test_on_without_a_sign_in_uses_the_configured_haiku_and_makes_no_call(
    monkeypatch, settings_path
):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    monkeypatch.setenv("CSU_AI_HAIKU_MODEL", CONFIGURED)
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    seen = route_http(monkeypatch, {})
    assert cli.main(["on"]) == 0
    assert seen == []
    assert (
        json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == CONFIGURED
    )


def test_on_then_off_restores_the_prior_haiku(sign_in, monkeypatch, settings_path):
    original = write_settings(
        settings_path, {"env": {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "my-old-haiku", "KEEP": "1"}}
    )
    route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-6"))})
    cli.main(["on"])
    cli.main(["off"])
    assert settings_path.read_text(encoding="utf-8") == original


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------


def test_status_moves_a_changed_pin_and_off_still_restores_the_original(
    sign_in, monkeypatch, settings_path, capsys
):
    original = write_settings(settings_path, {"theme": "dark"})
    route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-5"))})
    cli.main(["on"])
    assert (
        json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"]
        == "claude-haiku-5-5"
    )

    # The gateway now lists a newer Haiku.
    route_http(
        monkeypatch,
        {
            "/v1/models": (200, models_body("claude-opus-5-5", "claude-haiku-5-6")),
            "/me/budget": (200, OK_BODY),
        },
    )
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "pinned to claude-haiku-5-6" in out
    state = json.loads(state_file().read_text())
    assert cs._entry_for(cs.HAIKU_MODEL, state)["added"] == "claude-haiku-5-6"
    assert (
        json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"]
        == "claude-haiku-5-6"
    )

    cli.main(["off"])
    assert settings_path.read_text(encoding="utf-8") == original


def test_status_leaves_an_unchanged_pin_alone(sign_in, monkeypatch, settings_path, capsys):
    route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-5"))})
    cli.main(["on"])
    before = settings_path.read_text(encoding="utf-8")
    route_http(
        monkeypatch,
        {"/v1/models": (200, models_body("claude-haiku-5-5")), "/me/budget": (200, OK_BODY)},
    )
    capsys.readouterr()
    cli.main(["status"])
    assert "pinned to" not in capsys.readouterr().out
    assert settings_path.read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    "models_response",
    [urllib.error.URLError("down"), (200, {"data": []})],
    ids=["unreachable", "no-haiku"],
)
def test_status_keeps_the_pin_when_the_lookup_fails(
    sign_in, monkeypatch, settings_path, models_response
):
    route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-6"))})
    cli.main(["on"])
    before = settings_path.read_text(encoding="utf-8")
    route_http(monkeypatch, {"/v1/models": models_response, "/me/budget": (200, OK_BODY)})
    cli.main(["status"])
    assert settings_path.read_text(encoding="utf-8") == before


def test_status_does_not_touch_the_pin_when_csu_is_off(sign_in, monkeypatch, settings_path):
    original = write_settings(settings_path, {"env": {"ANTHROPIC_DEFAULT_HAIKU_MODEL": "my-haiku"}})
    seen = route_http(monkeypatch, {"/me/budget": (200, OK_BODY)})
    cli.main(["status"])
    assert settings_path.read_text(encoding="utf-8") == original
    assert not any(r.full_url.endswith("/v1/models") for r in seen)


def test_status_leaves_a_pin_the_student_changed_by_hand(sign_in, monkeypatch, settings_path):
    route_http(monkeypatch, {"/v1/models": (200, models_body("claude-haiku-5-5"))})
    cli.main(["on"])
    data = json.loads(settings_path.read_text())
    data["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = "mine"
    settings_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    route_http(
        monkeypatch,
        {"/v1/models": (200, models_body("claude-haiku-5-6")), "/me/budget": (200, OK_BODY)},
    )
    cli.main(["status"])
    assert json.loads(settings_path.read_text())["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "mine"


# --------------------------------------------------------------------------
# Hot path and secrecy
# --------------------------------------------------------------------------


def test_token_never_calls_the_gateway(sign_in, monkeypatch, capsys):
    seen = route_http(monkeypatch, {})
    assert cli.main(["token"]) == 0
    assert seen == []


def test_on_and_status_output_never_shows_the_token(sign_in, monkeypatch, capsys):
    route_http(
        monkeypatch,
        {"/v1/models": (200, models_body("claude-haiku-5-5")), "/me/budget": (200, OK_BODY)},
    )
    cli.main(["on"])
    cli.main(["status"])
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
