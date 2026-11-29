"""defaults.toml < config.toml < CSU_AI_* env, and where release builds find defaults.toml."""

from __future__ import annotations

import sys

import pytest

from csu_ai import auth, cli, config
from csu_ai.config import config_file, load_config, load_config_with_sources, write_template
from tests.conftest import CLIENT, TENANT
from tests.test_login import FakeApp

DEFAULTS = f"""\
tenant_id = "{TENANT}"
client_id = "{CLIENT}"
scopes = ["api://{CLIENT}/access_as_user"]
gateway_url = "https://gateway.colostate.example"
haiku_model = "claude-haiku-release"
"""


@pytest.fixture
def defaults(tmp_path, monkeypatch):
    path = tmp_path / "defaults.toml"
    path.write_text(DEFAULTS, encoding="utf-8")
    monkeypatch.setenv("CSU_AI_DEFAULTS_FILE", str(path))
    return path


def write_user(text: str) -> None:
    config_file().parent.mkdir(parents=True, exist_ok=True)
    config_file().write_text(text, encoding="utf-8")


def test_defaults_are_the_lowest_layer(defaults):
    cfg, sources = load_config_with_sources()
    assert cfg.gateway_url == "https://gateway.colostate.example"
    assert cfg.placeholder_keys() == []
    assert sources["gateway_url"] == "defaults"
    assert sources["token_type"] == "builtin"


def test_config_file_beats_defaults_and_env_beats_both(defaults, monkeypatch):
    write_user('gateway_url = "https://from-file.example"\n')
    cfg, sources = load_config_with_sources()
    assert cfg.gateway_url == "https://from-file.example"
    assert sources["gateway_url"] == "config.toml"
    assert sources["tenant_id"] == "defaults"
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://from-env.example")
    cfg, sources = load_config_with_sources()
    assert cfg.gateway_url == "https://from-env.example"
    assert sources["gateway_url"] == "env"


def test_placeholders_in_config_file_do_not_hide_defaults(defaults, monkeypatch):
    monkeypatch.delenv("CSU_AI_DEFAULTS_FILE")
    write_template()  # the full placeholder template, as an older `config --init` wrote it
    monkeypatch.setenv("CSU_AI_DEFAULTS_FILE", str(defaults))
    cfg, sources = load_config_with_sources()
    assert cfg.placeholder_keys() == []
    assert cfg.tenant_id == TENANT
    assert sources["tenant_id"] == "defaults"
    assert sources["budget_url"] == "builtin"  # empty string in the file counts as unset


def test_plaintext_opt_in_keeps_release_defaults(defaults, monkeypatch):
    monkeypatch.setattr(auth, "_build_app", lambda cfg: FakeApp())
    assert cli.main(["login", "--allow-plaintext-cache"]) == 0
    cfg = load_config()
    assert cfg.allow_plaintext_cache is True
    assert cfg.haiku_model == "claude-haiku-release"  # not the template's value
    assert cfg.gateway_url == "https://gateway.colostate.example"


def test_config_init_with_defaults_writes_everything_commented(defaults):
    write_template()
    text = config_file().read_text(encoding="utf-8")
    assert "\ntenant_id" not in text and "# tenant_id" in text
    assert load_config_with_sources()[1]["haiku_model"] == "defaults"


def test_dev_build_has_no_defaults_file(tmp_path, monkeypatch):
    monkeypatch.delenv("CSU_AI_DEFAULTS_FILE", raising=False)
    (tmp_path / "defaults.toml").write_text(DEFAULTS, encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python"))
    assert config.defaults_file() is None
    assert "gateway_url" in load_config().placeholder_keys()


def test_frozen_build_finds_defaults_next_to_the_executable(tmp_path, monkeypatch):
    monkeypatch.delenv("CSU_AI_DEFAULTS_FILE", raising=False)
    bundle = tmp_path / "csu-ai-cli"
    bundle.mkdir()
    (bundle / "defaults.toml").write_text(DEFAULTS, encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle / "csu-ai"))
    assert config.defaults_file() == bundle / "defaults.toml"
    assert load_config().gateway_url == "https://gateway.colostate.example"


def test_frozen_build_finds_defaults_in_meipass(tmp_path, monkeypatch):
    monkeypatch.delenv("CSU_AI_DEFAULTS_FILE", raising=False)
    internal = tmp_path / "csu-ai-cli" / "_internal"
    internal.mkdir(parents=True)
    (internal / "defaults.toml").write_text(DEFAULTS, encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "csu-ai-cli" / "csu-ai"))
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    assert config.defaults_file() == internal / "defaults.toml"


def test_broken_defaults_file_is_not_configured(tmp_path, monkeypatch):
    bad = tmp_path / "defaults.toml"
    bad.write_text("gateway_url = ", encoding="utf-8")
    monkeypatch.setenv("CSU_AI_DEFAULTS_FILE", str(bad))
    with pytest.raises(config.CsuAiError) as info:
        load_config()
    assert info.value.code == "not_configured"
