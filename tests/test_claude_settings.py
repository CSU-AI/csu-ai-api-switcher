"""`csu-ai on` / `off`: exact round trips, refusal on bad JSON, backups, drift."""

from __future__ import annotations

import json

import pytest

from csu_ai import claude_settings as cs
from csu_ai.config import state_file
from csu_ai.errors import CsuAiError


def write(path, data, indent=2):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=indent) + "\n", encoding="utf-8")
    return path.read_text(encoding="utf-8")


def test_on_adds_exactly_the_csu_keys_and_off_restores_the_file_text(cfg, settings_path):
    original = write(
        settings_path,
        {
            "theme": "dark",
            "permissions": {"allow": ["Bash(ls)"]},
            "env": {"FOO": "bar"},
            "model": "opus",
        },
    )
    cs.turn_on(cfg, settings_path)
    after = json.loads(settings_path.read_text())
    assert after["theme"] == "dark"
    assert after["permissions"] == {"allow": ["Bash(ls)"]}
    assert after["env"]["FOO"] == "bar"
    assert after["env"]["ANTHROPIC_BASE_URL"] == "https://gateway.example.edu"
    assert after["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "claude-haiku-test"
    assert after["apiKeyHelper"].endswith(" token")
    assert after["statusLine"]["type"] == "command"
    assert after["statusLine"]["command"].endswith(" statusline")
    assert cs.detect_mode(settings_path) == cs.MODE_CSU

    cs.turn_off()
    assert settings_path.read_text(encoding="utf-8") == original
    assert not state_file().exists()
    assert cs.detect_mode(settings_path) == cs.MODE_PERSONAL


def test_off_restores_prior_values_exactly(cfg, settings_path):
    prior_status = {"type": "command", "command": "~/mine.sh", "padding": 1}
    original = write(
        settings_path,
        {
            "apiKeyHelper": "~/bin/my-vault-key",
            "env": {
                "ANTHROPIC_BASE_URL": "https://old.example.com",
                "ANTHROPIC_DEFAULT_HAIKU_MODEL": "old-haiku",
                "KEEP": "1",
            },
            "statusLine": prior_status,
        },
    )
    cs.turn_on(cfg, settings_path)
    assert json.loads(settings_path.read_text())["apiKeyHelper"] != "~/bin/my-vault-key"
    cs.turn_off()
    assert settings_path.read_text(encoding="utf-8") == original


def test_running_on_twice_keeps_the_original_prior_values(cfg, settings_path):
    original = write(settings_path, {"apiKeyHelper": "~/bin/mine", "other": 1})
    cs.turn_on(cfg, settings_path)
    cs.turn_on(cfg, settings_path)
    cs.turn_off()
    assert settings_path.read_text(encoding="utf-8") == original


def test_on_creates_missing_settings_file_and_off_removes_it(cfg, settings_path):
    assert not settings_path.exists()
    cs.turn_on(cfg, settings_path)
    assert settings_path.exists()
    cs.turn_off()
    assert not settings_path.exists()


def test_off_removes_env_dict_it_created(cfg, settings_path):
    original = write(settings_path, {"theme": "dark"})
    cs.turn_on(cfg, settings_path)
    cs.turn_off()
    assert settings_path.read_text(encoding="utf-8") == original
    assert "env" not in json.loads(settings_path.read_text())


def test_invalid_json_is_refused_and_nothing_changes(cfg, settings_path):
    settings_path.parent.mkdir(parents=True)
    broken = '{"theme": "dark",}\n'  # trailing comma: strict JSON rejects it
    settings_path.write_text(broken, encoding="utf-8")
    with pytest.raises(CsuAiError, match="not valid JSON"):
        cs.turn_on(cfg, settings_path)
    assert settings_path.read_text(encoding="utf-8") == broken
    assert not state_file().exists()
    assert list(settings_path.parent.glob("*.csu-ai-backup-*")) == []


def test_non_object_json_is_refused(cfg, settings_path):
    settings_path.parent.mkdir(parents=True)
    settings_path.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(CsuAiError, match="JSON object"):
        cs.turn_on(cfg, settings_path)


def test_backup_is_created_with_the_old_content(cfg, settings_path):
    original = write(settings_path, {"theme": "dark"})
    report = cs.turn_on(cfg, settings_path)
    assert report.backup is not None
    assert report.backup.read_text(encoding="utf-8") == original
    # `off` makes its own backup of the CSU-mode file.
    off_report = cs.turn_off()
    assert off_report.backup is not None
    assert off_report.backup != report.backup
    assert len(list(settings_path.parent.glob("*.csu-ai-backup-*"))) == 2


def test_indentation_is_preserved(cfg, settings_path):
    write(settings_path, {"theme": "dark"}, indent=4)
    cs.turn_on(cfg, settings_path)
    assert '\n    "theme"' in settings_path.read_text(encoding="utf-8")


def test_off_leaves_keys_the_student_changed_since(cfg, settings_path):
    write(settings_path, {"apiKeyHelper": "~/bin/mine"})
    cs.turn_on(cfg, settings_path)
    data = json.loads(settings_path.read_text())
    data["apiKeyHelper"] = "~/bin/edited-later"
    settings_path.write_text(json.dumps(data))
    report = cs.turn_off()
    assert json.loads(settings_path.read_text())["apiKeyHelper"] == "~/bin/edited-later"
    assert any("apiKeyHelper" in note for note in report.notes)


def test_off_without_state_does_nothing(settings_path):
    original = write(settings_path, {"theme": "dark"})
    report = cs.turn_off()
    assert report.changed == []
    assert report.notes
    assert settings_path.read_text(encoding="utf-8") == original


def test_helper_command_with_spaces_is_quoted(monkeypatch):
    monkeypatch.setattr(cs, "helper_executable", lambda: ["/Users/Jane Doe/bin/csu-ai"])
    monkeypatch.setattr(cs.sys, "platform", "darwin")
    assert cs.shell_command(["/Users/Jane Doe/bin/csu-ai", "token"]) == (
        "'/Users/Jane Doe/bin/csu-ai' token"
    )
    monkeypatch.setattr(cs.sys, "platform", "win32")
    assert cs.shell_command([r"C:\Users\Jane Doe\csu-ai.exe", "token"]) == (
        r'"C:\Users\Jane Doe\csu-ai.exe" token'
    )


def test_symlinked_settings_file_stays_a_symlink(cfg, tmp_path, settings_path):
    real = tmp_path / "dotfiles" / "settings.json"
    write(real, {"theme": "dark"})
    settings_path.parent.mkdir(parents=True)
    settings_path.symlink_to(real)
    cs.turn_on(cfg, settings_path)
    assert settings_path.is_symlink()
    assert "apiKeyHelper" in json.loads(real.read_text())


def test_conflicts_warn_about_outranking_credentials(cfg, settings_path, monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-personal")
    project = tmp_path / ".claude"
    project.mkdir()
    (project / "settings.json").write_text(json.dumps({"apiKeyHelper": "x"}))
    notes = cs.find_conflicts({"env": {"ANTHROPIC_AUTH_TOKEN": "t"}})
    text = "\n".join(notes)
    assert "ANTHROPIC_API_KEY" in text
    assert "env.ANTHROPIC_AUTH_TOKEN" in text
    assert "apiKeyHelper" in text
    assert "sk-personal" not in text  # never echo the personal key itself


def test_partial_setup_is_reported_as_mixed(cfg, settings_path):
    write(settings_path, {})
    cs.turn_on(cfg, settings_path)
    data = json.loads(settings_path.read_text())
    del data["apiKeyHelper"]
    settings_path.write_text(json.dumps(data))
    assert cs.detect_mode(settings_path) == cs.MODE_MIXED
