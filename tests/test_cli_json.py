"""`csu-ai --json ...`: one JSON line on stdout (NDJSON for login), per the contract."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from csu_ai import api, auth, cli
from tests.conftest import CLIENT, SECRET, TENANT
from tests.test_login import FakeApp

APP = "/Applications/CSU AI.app/Contents/Resources/csu-ai-cli/csu-ai"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", f"api://{CLIENT}/access_as_user")
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu")
    monkeypatch.setenv("CSU_AI_ALLOW_PLAINTEXT_CACHE", "true")
    monkeypatch.setenv("CSU_AI_HELPER_PATH", APP)
    monkeypatch.setattr(api, "_gateway_haiku", lambda cfg: None)


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def one_object(stdout: str) -> dict:
    assert stdout.endswith("\n") and stdout.count("\n") == 1, stdout
    return json.loads(stdout)


def events(stdout: str) -> list[dict]:
    return [json.loads(line) for line in stdout.splitlines()]


def test_status_is_one_json_line(configured, capsys, monkeypatch):
    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda cfg: EmptyApp())
    code, out, _ = run(capsys, "status")
    body = one_object(out)
    assert code == 0
    assert body["ok"] is True
    assert body["data"]["signed_in"] is False
    assert body["data"]["mode"] == "personal"


def test_status_json_conflicts_ignore_cwd(configured, capsys, tmp_path, monkeypatch):
    class EmptyApp:
        def get_accounts(self):
            return []

    monkeypatch.setattr(auth, "_build_app", lambda cfg: EmptyApp())
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"apiKeyHelper": "x"}))
    _, out, _ = run(capsys, "status")
    assert one_object(out)["data"]["conflicts"] == []
    cli.main(["status"])  # human mode still warns about the project file
    assert "apiKeyHelper" in capsys.readouterr().out


def test_error_envelope_and_exit_code(capsys):
    code, out, _ = run(capsys, "on")
    body = one_object(out)
    assert code == 1
    assert body["ok"] is False
    assert body["error"]["code"] == "not_configured"
    assert "gateway_url" in body["error"]["message"]


def test_unexpected_error_is_internal_and_shows_only_the_type(configured, capsys, monkeypatch):
    def boom(**kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(api, "status", boom)
    code, out, err = run(capsys, "status")
    body = one_object(out)
    assert code == 1
    assert body["error"] == {"code": "internal", "message": "Unexpected error (RuntimeError)."}
    assert SECRET not in out + err


def test_stray_prints_go_to_stderr(configured, capsys, monkeypatch):
    def noisy():
        print("library chatter")
        return api.LogoutResult(0)

    monkeypatch.setattr(api, "logout", noisy)
    code, out, err = run(capsys, "logout")
    assert one_object(out) == {"ok": True, "data": {"signed_out": True}}
    assert "library chatter" in err


def test_on_off_prepare_uninstall(configured, capsys, settings_path):
    _, out, _ = run(capsys, "on")
    on = one_object(out)["data"]
    assert on["mode"] == "csu" and on["changed"] is True
    _, out, _ = run(capsys, "prepare-uninstall")
    data = one_object(out)["data"]
    assert data["mode"] == "personal" and data["changed"] is True
    code, out, _ = run(capsys, "prepare-uninstall")
    assert code == 0
    assert one_object(out)["data"]["changed"] is False


def test_on_transient_path(configured, capsys, monkeypatch):
    monkeypatch.setenv("CSU_AI_HELPER_PATH", "/tmp/.mount_CSUAI/usr/bin/csu-ai")
    code, out, _ = run(capsys, "on")
    assert code == 1
    assert one_object(out)["error"]["code"] == "transient_path"


def test_config_json(capsys, monkeypatch):
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://real.example.edu")
    _, out, _ = run(capsys, "config")
    data = one_object(out)["data"]
    assert data["sources"]["gateway_url"] == "env"
    assert data["values"]["gateway_url"] == "https://real.example.edu"


def test_login_browser_ndjson(configured, capsys, monkeypatch):
    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    code, out, err = run(capsys, "login")
    assert code == 0
    assert events(out) == [
        {"event": "started", "method": "browser"},
        {"event": "done", "ok": True, "username": "student@colostate.edu"},
    ]
    assert SECRET not in out + err


def test_login_device_code_ndjson(configured, capsys, monkeypatch):
    class Device(FakeApp):
        def initiate_device_flow(self, scopes):
            return {
                "user_code": "ABCD-EFGH",
                "verification_uri": "https://microsoft.com/devicelogin",
                "message": "To sign in, use a web browser to open the page ...",
            }

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Device())
    code, out, _ = run(capsys, "login", "--device-code")
    got = events(out)
    assert code == 0
    assert got[0] == {"event": "started", "method": "device_code"}
    assert got[1]["event"] == "device_code"
    assert got[1]["user_code"] == "ABCD-EFGH"
    assert got[1]["verification_uri"] == "https://microsoft.com/devicelogin"
    assert got[-1] == {"event": "done", "ok": True, "username": "student@colostate.edu"}


def test_login_failure_ends_with_done(configured, capsys, monkeypatch):
    class Denied(FakeApp):
        def acquire_token_interactive(self, *a, **k):
            return {"error": "access_denied", "error_description": "AADSTS53003: blocked"}

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Denied())
    code, out, _ = run(capsys, "login")
    last = events(out)[-1]
    assert code == 1
    assert last["event"] == "done" and last["ok"] is False
    assert last["error"]["code"] == "login_failed"
    assert "AADSTS53003" in last["error"]["message"]


def test_login_interrupted_is_cancelled(configured, capsys, monkeypatch):
    class Interrupted(FakeApp):
        def acquire_token_interactive(self, *a, **k):
            raise KeyboardInterrupt

    monkeypatch.setattr(auth, "_build_app", lambda cfg: Interrupted())
    code, out, _ = run(capsys, "login")
    assert code == 1
    assert events(out)[-1]["error"]["code"] == "login_cancelled"


def test_login_unconfigured_still_ends_with_done(capsys):
    code, out, _ = run(capsys, "login")
    got = events(out)
    assert code == 1
    assert got[0]["event"] == "started"
    assert got[-1]["error"]["code"] == "not_configured"


def test_login_plaintext_opt_in_keeps_stdout_clean(configured, capsys, monkeypatch):
    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    code, out, _ = run(capsys, "login", "--allow-plaintext-cache")
    assert code == 0
    assert all("event" in e for e in events(out))


def test_logout_json(configured, capsys, monkeypatch):
    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    _, out, _ = run(capsys, "logout")
    assert one_object(out) == {"ok": True, "data": {"signed_out": True}}


def test_token_rejects_json(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--json", "token"])
    assert info.value.code == 2
    assert capsys.readouterr().out == ""


def _subprocess_env(tmp_path) -> dict:
    return {
        **os.environ,
        "CSU_AI_CONFIG_DIR": str(tmp_path / "sub-csu"),
        "CLAUDE_CONFIG_DIR": str(tmp_path / "sub-claude"),
    }


def test_fresh_process_stdout_is_exactly_one_line(tmp_path):
    done = subprocess.run(
        [sys.executable, "-m", "csu_ai", "--json", "config"],
        env=_subprocess_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("\n") == 1
    assert json.loads(done.stdout)["ok"] is True


def test_fresh_process_fd1_writes_are_diverted_to_stderr(tmp_path):
    """A child process or C library writing to fd 1 must not corrupt the JSON."""
    script = (
        "import os, sys\n"
        "from csu_ai import api, cli\n"
        "def noisy():\n"
        "    os.write(1, b'raw fd noise\\n')\n"
        "    os.system('echo child noise')\n"
        "    return api.LogoutResult(0)\n"
        "api.logout = noisy\n"
        "sys.exit(cli.main(['--json', 'logout']))\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        env=_subprocess_env(tmp_path),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"ok": True, "data": {"signed_out": True}}
    assert done.stdout.count("\n") == 1
    assert "raw fd noise" in done.stderr and "child noise" in done.stderr
