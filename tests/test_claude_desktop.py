"""`csu-ai desktop on|off|status`: switching Claude Desktop between Claude Pro and the gateway.

Every test runs against a temp base dir with a space in it (conftest sets
CSU_AI_CLAUDE_DESKTOP_DIR) and a fake Desktop process (conftest `fake_desktop`).
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from csu_ai import api, cli
from csu_ai import claude_desktop as cd
from csu_ai.errors import CsuAiError
from tests.conftest import CLIENT, SCOPE, TENANT

OTHER_ID = "13b5d76a-bc57-4474-8ec9-eff000e2476b"
DEFAULT_ID = "1538e295-3dc2-4a5e-9545-7565c52e851c"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("CSU_AI_TENANT_ID", TENANT)
    monkeypatch.setenv("CSU_AI_CLIENT_ID", CLIENT)
    monkeypatch.setenv("CSU_AI_SCOPES", SCOPE)
    monkeypatch.setenv("CSU_AI_GATEWAY_URL", "https://gateway.example.edu/")


@pytest.fixture
def paths() -> cd.DesktopPaths:
    p = cd.desktop_paths()
    assert " " in str(p.base)
    return p


def desktop_write(path: Path, data) -> bytes:
    """Write the way Claude Desktop does: 2-space indent, no trailing newline, 0600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, indent=2, ensure_ascii=False).encode()
    path.write_bytes(raw)
    os.chmod(path, 0o600)
    return raw


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def snapshot(paths: cd.DesktopPaths) -> dict[str, bytes | None]:
    out = {}
    for key in cd.FILE_KEYS:
        p = paths.file(key)
        out[key] = p.read_bytes() if p.exists() else None
    return out


def seed_like_real(paths: cd.DesktopPaths) -> dict[str, bytes | None]:
    """Shaped like a student's Mac after a manual import: Pro selected, other profiles saved."""
    desktop_write(
        paths.file(cd.NORMAL),
        {
            "mcpServers": {"x": {"command": "x", "env": {"API_KEY": "do-not-leak"}}},
            "deploymentMode": "1p",
            "preferences": {"sidebarMode": "chat", "ünïcode": "✓"},
        },
    )
    desktop_write(paths.file(cd.THREEP), {"deploymentMode": "1p", "preferences": {"a": 1}})
    desktop_write(
        paths.file(cd.META),
        {
            "appliedId": OTHER_ID,
            "entries": [
                {"id": DEFAULT_ID, "name": "Default"},
                {"id": OTHER_ID, "name": "csu-ai-gateway-profile"},
            ],
        },
    )
    desktop_write(paths.library / f"{OTHER_ID}.json", {"inferenceProvider": "gateway"})
    return snapshot(paths)


# --------------------------------------------------------------------------
# on / off round trips
# --------------------------------------------------------------------------


def test_on_writes_profile_meta_and_mode(configured, paths):
    seed_like_real(paths)
    result = api.desktop_on()
    assert result.changed is True and result.mode == "gateway"
    assert read(paths.file(cd.NORMAL))["deploymentMode"] == "3p"
    assert read(paths.file(cd.THREEP))["deploymentMode"] == "3p"
    meta = read(paths.file(cd.META))
    assert meta["appliedId"] == cd.PROFILE_ID
    assert meta["entries"] == [
        {"id": DEFAULT_ID, "name": "Default"},
        {"id": OTHER_ID, "name": "csu-ai-gateway-profile"},
        {"id": cd.PROFILE_ID, "name": "CSU AI Gateway"},
    ]
    profile = read(paths.file(cd.PROFILE))
    assert profile["deploymentDisplayName"] == "CSU AI Gateway"
    assert profile["inferenceProvider"] == "gateway"
    assert profile["inferenceGatewayBaseUrl"] == "https://gateway.example.edu"
    assert profile["inferenceGatewayOidc"]["clientId"] == CLIENT
    assert profile["inferenceGatewayOidc"]["appendOfflineAccess"] is True
    # Other keys of the normal config are untouched.
    normal = read(paths.file(cd.NORMAL))
    assert normal["mcpServers"]["x"]["env"]["API_KEY"] == "do-not-leak"
    assert normal["preferences"] == {"sidebarMode": "chat", "ünïcode": "✓"}
    s = cd.status()
    assert (s.mode, s.our_profile_applied) == ("gateway", True)


def test_on_then_off_restores_every_file_byte_for_byte(configured, paths):
    before = seed_like_real(paths)
    modes = {k: stat.S_IMODE(paths.file(k).stat().st_mode) for k in before if before[k]}
    api.desktop_on()
    assert snapshot(paths) != before
    result = api.desktop_off()
    assert result.changed is True and result.mode == "pro"
    assert snapshot(paths) == before
    for key, mode in modes.items():
        assert stat.S_IMODE(paths.file(key).stat().st_mode) == mode
    assert not paths.file(cd.PROFILE).exists()
    assert not cd.state_path().exists()
    assert cd.status().mode == "pro"


def test_round_trip_from_empty_removes_what_it_created(configured, paths):
    paths.normal_dir.mkdir(parents=True)  # Desktop installed, never configured
    api.desktop_on()
    assert paths.file(cd.META).exists()
    api.desktop_off()
    for key in cd.FILE_KEYS:
        assert not paths.file(key).exists(), key


def test_off_from_3p_world_sets_1p_and_keeps_other_entries(configured, paths):
    """Like the real Mac: Claude-3p says 3p and another profile is applied."""
    seed_like_real(paths)
    desktop_write(paths.file(cd.THREEP), {"deploymentMode": "3p", "preferences": {"a": 1}})
    api.desktop_on()
    api.desktop_off()
    assert read(paths.file(cd.THREEP)) == {"deploymentMode": "1p", "preferences": {"a": 1}}
    meta = read(paths.file(cd.META))
    assert meta["appliedId"] == OTHER_ID  # the previous one is back
    assert [e["id"] for e in meta["entries"]] == [DEFAULT_ID, OTHER_ID]


def test_off_after_desktop_changed_files_patches_only_our_keys(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    # Desktop ran in gateway mode and rewrote its files.
    normal = read(paths.file(cd.NORMAL))
    normal["preferences"]["new"] = True
    desktop_write(paths.file(cd.NORMAL), normal)
    meta = read(paths.file(cd.META))
    meta["entries"].append({"id": "added-later", "name": "Later"})
    desktop_write(paths.file(cd.META), meta)
    api.desktop_off()
    normal = read(paths.file(cd.NORMAL))
    assert normal["deploymentMode"] == "1p" and normal["preferences"]["new"] is True
    meta = read(paths.file(cd.META))
    assert [e["id"] for e in meta["entries"]] == [DEFAULT_ID, OTHER_ID, "added-later"]
    assert meta["appliedId"] == OTHER_ID


def test_previous_applied_entry_gone_drops_applied_id(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    meta = read(paths.file(cd.META))
    meta["entries"] = [e for e in meta["entries"] if e["id"] != OTHER_ID]
    desktop_write(paths.file(cd.META), meta)
    api.desktop_off()
    meta = read(paths.file(cd.META))
    assert "appliedId" not in meta
    assert meta["entries"] == [{"id": DEFAULT_ID, "name": "Default"}]


def test_off_without_state_still_unregisters_ours(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    cd.state_path().unlink()  # e.g. csu-ai config dir wiped
    api.desktop_off()
    meta = read(paths.file(cd.META))
    assert cd.PROFILE_ID not in {e["id"] for e in meta["entries"]}
    assert "appliedId" not in meta
    assert read(paths.file(cd.NORMAL))["deploymentMode"] == "1p"


def test_user_settings_in_our_profile_survive_off_and_on(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    profile = read(paths.file(cd.PROFILE))
    profile["autoModeEnabled"] = True  # toggled inside Desktop
    desktop_write(paths.file(cd.PROFILE), profile)
    api.desktop_off()
    assert paths.file(cd.PROFILE).exists()  # changed by the user: kept, just unregistered
    api.desktop_on()
    profile = read(paths.file(cd.PROFILE))
    assert profile["autoModeEnabled"] is True
    assert profile["inferenceProvider"] == "gateway"


def test_switch_rewrites_our_keys_from_current_config(configured, paths, monkeypatch):
    """An upgrade (new banner, removed link) must reach the saved profile on the next `on`."""
    seed_like_real(paths)
    monkeypatch.setenv("CSU_AI_DESKTOP_BANNER_LINK", "https://ai.example.edu/help")
    monkeypatch.setenv("CSU_AI_DESKTOP_DISPLAY_SUBTITLE", "Old subtitle")
    api.desktop_on()
    profile = read(paths.file(cd.PROFILE))
    assert profile["banner"]["linkUrl"] == "https://ai.example.edu/help"
    profile["autoModeEnabled"] = True  # added inside Desktop: must stay
    profile["banner"]["text"] = "edited by hand"
    desktop_write(paths.file(cd.PROFILE), profile)
    monkeypatch.delenv("CSU_AI_DESKTOP_BANNER_LINK")
    monkeypatch.delenv("CSU_AI_DESKTOP_DISPLAY_SUBTITLE")
    monkeypatch.setenv("CSU_AI_DESKTOP_BANNER_TEXT", "New banner text")
    assert api.desktop_on().changed is True
    profile = read(paths.file(cd.PROFILE))
    assert profile["banner"] == {
        "enabled": True,
        "text": "New banner text",
        "backgroundColor": "#1E4D2B",
        "textColor": "#FFFFFF",
    }
    assert "deploymentDisplaySubtitle" not in profile
    assert profile["autoModeEnabled"] is True


def test_banner_only_in_our_profile(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    for key in (cd.NORMAL, cd.THREEP, cd.META):
        assert "banner" not in read(paths.file(key))
    assert read(paths.file(cd.PROFILE))["banner"]["enabled"] is True


def test_on_after_switching_away_in_desktop_does_not_restore_stale_files(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    # The student picks Claude Pro inside Desktop, which rewrites its config.
    normal = read(paths.file(cd.NORMAL))
    normal["deploymentMode"] = "1p"
    normal["preferences"]["changedInBetween"] = True
    desktop_write(paths.file(cd.NORMAL), normal)
    api.desktop_on()
    api.desktop_off()
    normal = read(paths.file(cd.NORMAL))
    assert normal["deploymentMode"] == "1p"
    assert normal["preferences"]["changedInBetween"] is True


def test_on_twice_is_a_no_op_and_keeps_previous_applied_id(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    state = cd.load_state()
    second = api.desktop_on()
    assert second.changed is False and second.backup_dir is None
    assert cd.load_state() == state
    assert state["previous_applied_id"] == OTHER_ID


def test_off_when_already_pro_writes_nothing(paths):
    before = seed_like_real(paths)
    result = api.desktop_off()
    assert result.changed is False
    assert snapshot(paths) == before
    assert not cd.backups_root().exists()


def test_off_on_untouched_machine_creates_no_files(paths):
    assert api.desktop_off().changed is False
    assert not paths.base.exists()


def test_on_refuses_placeholders_before_writing(paths):
    before = seed_like_real(paths)
    with pytest.raises(CsuAiError) as info:
        api.desktop_on()
    assert info.value.code == "not_configured"
    assert snapshot(paths) == before


def test_not_installed_is_refused(configured, paths, fake_desktop):
    fake_desktop.is_installed = False
    with pytest.raises(CsuAiError) as info:
        api.desktop_on()
    assert info.value.code == "desktop_not_installed"
    assert not paths.base.exists()


# --------------------------------------------------------------------------
# Unknown formats
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key,content",
    [
        (cd.META, b"[]"),
        (cd.META, b'{"entries": {"a": 1}}'),
        (cd.META, b'{"entries": [{"name": "no id"}]}'),
        (cd.META, b'{"entries": ["x"]}'),
        (cd.META, b'{"appliedId": 3, "entries": []}'),
        (cd.NORMAL, b'{"deploymentMode": 3}'),
        (cd.THREEP, b"{not json"),
        (cd.NORMAL, b"\xff\xfe\x00"),
        (cd.PROFILE, b'"a string"'),
    ],
)
def test_unknown_shapes_are_refused_and_nothing_changes(
    configured, paths, fake_desktop, key, content
):
    seed_like_real(paths)
    paths.file(key).parent.mkdir(parents=True, exist_ok=True)
    paths.file(key).write_bytes(content)
    before = snapshot(paths)
    fake_desktop.is_running = True
    for action in (lambda: api.desktop_on(restart=True), lambda: api.desktop_off(restart=True)):
        with pytest.raises(CsuAiError) as info:
            action()
        assert info.value.code == "desktop_format_unknown"
        assert "desktop export" in str(info.value)
    assert snapshot(paths) == before
    assert fake_desktop.calls == []  # refused before quitting anything
    assert not cd.backups_root().exists()
    s = cd.status()
    assert s.mode == "unknown" and s.message


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


def test_status_modes(paths):
    assert cd.status().mode == "pro"  # nothing on disk yet
    seed_like_real(paths)
    assert cd.status().mode == "pro"
    desktop_write(paths.file(cd.NORMAL), {"deploymentMode": "3p"})
    s = cd.status()
    # A CSU profile imported by hand lives under a random id: not ours.
    assert (s.mode, s.our_profile_applied) == ("other", False)
    meta = read(paths.file(cd.META))
    meta["appliedId"] = cd.PROFILE_ID
    desktop_write(paths.file(cd.META), meta)
    assert cd.status().mode == "gateway"


def test_status_reports_running_installed_and_version(paths, fake_desktop):
    fake_desktop.is_running = True
    fake_desktop.is_installed = None
    fake_desktop.app_version = "7.37095.0"
    s = cd.status()
    assert s.running is True and s.installed is None
    assert s.to_dict()["version"] == "7.37095.0"
    paths.normal_dir.mkdir(parents=True)
    assert cd.status().installed is True  # the data dir counts


# --------------------------------------------------------------------------
# Running Desktop
# --------------------------------------------------------------------------


def test_running_without_restart_is_refused(configured, paths, fake_desktop):
    before = seed_like_real(paths)
    fake_desktop.is_running = True
    with pytest.raises(CsuAiError) as info:
        api.desktop_on()
    assert info.value.code == "desktop_running"
    assert snapshot(paths) == before
    assert fake_desktop.calls == []


def test_restart_quits_writes_and_relaunches(configured, paths, fake_desktop):
    seed_like_real(paths)
    fake_desktop.is_running = True
    seen = {}

    def desktop_rewrites_on_quit():
        # Desktop saves its preferences while quitting; we must read after that.
        normal = read(paths.file(cd.NORMAL))
        normal["preferences"]["savedOnQuit"] = True
        desktop_write(paths.file(cd.NORMAL), normal)
        seen["quit"] = True

    fake_desktop.on_quit = desktop_rewrites_on_quit
    result = api.desktop_on(restart=True)
    assert fake_desktop.calls == ["quit", "launch"]
    assert result.was_running and result.restarted
    normal = read(paths.file(cd.NORMAL))
    assert normal["deploymentMode"] == "3p" and normal["preferences"]["savedOnQuit"] is True


def test_restart_when_not_running_does_not_launch(configured, paths, fake_desktop):
    seed_like_real(paths)
    result = api.desktop_on(restart=True)
    assert fake_desktop.calls == []
    assert not result.was_running and not result.restarted


def test_desktop_that_will_not_quit_aborts_without_writing(configured, paths, fake_desktop):
    before = seed_like_real(paths)
    fake_desktop.is_running = True
    fake_desktop.quits = False
    with pytest.raises(CsuAiError) as info:
        api.desktop_on(restart=True)
    assert info.value.code == "desktop_running"
    assert snapshot(paths) == before
    assert fake_desktop.calls == ["quit", "force_quit"]  # and no launch


def test_failed_relaunch_is_a_note(configured, paths, fake_desktop):
    seed_like_real(paths)
    fake_desktop.is_running = True
    fake_desktop.launches = False
    result = api.desktop_on(restart=True)
    assert result.changed and not result.restarted
    assert any("Open it yourself" in n for n in result.notes)


def test_unknown_running_state_is_a_note(configured, paths, fake_desktop):
    seed_like_real(paths)
    fake_desktop.is_running = None
    result = api.desktop_on()
    assert result.changed
    assert any("Could not check" in n for n in result.notes)


def test_relaunch_happens_even_if_the_write_fails(configured, paths, fake_desktop, monkeypatch):
    seed_like_real(paths)
    fake_desktop.is_running = True
    monkeypatch.setattr(cd, "apply_changes", _boom)
    with pytest.raises(OSError):
        api.desktop_on(restart=True)
    assert fake_desktop.calls == ["quit", "launch"]


def _boom(*a, **k):
    raise OSError("disk full")


# --------------------------------------------------------------------------
# Backups and atomic writes
# --------------------------------------------------------------------------


def test_backups_are_private_and_outside_desktop_dirs(configured, paths):
    before = seed_like_real(paths)
    result = api.desktop_on()
    backup = result.backup_dir
    assert backup and backup.is_dir()
    assert not str(backup).startswith(str(paths.base))
    copy = backup / paths.file(cd.NORMAL).relative_to(paths.base)
    assert copy.read_bytes() == before[cd.NORMAL]
    if os.name == "posix":
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600


def test_only_ten_backups_are_kept(configured, paths):
    seed_like_real(paths)
    for _ in range(7):
        api.desktop_on()
        api.desktop_off()
    assert len(list(cd.backups_root().iterdir())) == cd.KEEP_BACKUPS


def test_failed_write_puts_earlier_files_back(configured, paths, monkeypatch):
    before = seed_like_real(paths)
    real = cd._atomic_write

    def fail_on_normal(path, raw, mode):
        if path == paths.file(cd.NORMAL):
            raise OSError("boom")
        real(path, raw, mode)

    monkeypatch.setattr(cd, "_atomic_write", fail_on_normal)
    with pytest.raises(OSError):
        api.desktop_on()
    assert snapshot(paths) == before
    assert not cd.state_path().exists()


def test_no_temp_files_left_behind(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    api.desktop_off()
    leftovers = [p for p in paths.base.rglob("*") if p.name.endswith(".tmp")]
    assert leftovers == []


# --------------------------------------------------------------------------
# prepare-uninstall
# --------------------------------------------------------------------------


def test_prepare_uninstall_switches_back_and_removes_our_profile(configured, paths):
    seed_like_real(paths)
    api.desktop_on()
    profile = read(paths.file(cd.PROFILE))
    profile["autoModeEnabled"] = True
    desktop_write(paths.file(cd.PROFILE), profile)  # user-changed: off alone would keep it
    data = api.prepare_uninstall().to_dict()
    assert data["claude_desktop"] == {"mode": "pro", "changed": True, "skipped": None}
    assert not paths.file(cd.PROFILE).exists()
    assert (paths.library / f"{OTHER_ID}.json").exists()  # not ours: kept
    assert cd.status().mode == "pro"


def test_prepare_uninstall_skips_desktop_while_running(configured, paths, fake_desktop, capsys):
    seed_like_real(paths)
    api.desktop_on()
    fake_desktop.is_running = True
    assert cli.main(["--json", "prepare-uninstall"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["ok"] is True
    assert body["data"]["claude_desktop"] == {
        "mode": "gateway",
        "changed": False,
        "skipped": "desktop_running",
    }
    assert any("Claude Desktop" in n for n in body["data"]["notes"])
    assert fake_desktop.calls == []


def test_prepare_uninstall_with_restart(configured, paths, fake_desktop):
    seed_like_real(paths)
    api.desktop_on()
    fake_desktop.is_running = True
    data = api.prepare_uninstall(restart=True).to_dict()
    assert data["claude_desktop"]["changed"] is True
    assert fake_desktop.calls == ["quit", "launch"]


def test_prepare_uninstall_leaves_a_foreign_file_alone(paths):
    seed_like_real(paths)
    data = api.prepare_uninstall().to_dict()
    assert data["claude_desktop"]["changed"] is False


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def test_cli_json_status_on_off(configured, paths, capsys):
    seed_like_real(paths)
    assert cli.main(["--json", "desktop", "status"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["mode"] == "pro" and data["profile_id"] == cd.PROFILE_ID
    assert data["config_dir"] == str(paths.base)
    assert cli.main(["--json", "desktop", "on"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert set(data) == {"mode", "changed", "was_running", "restarted", "backup_dir", "notes"}
    assert data["mode"] == "gateway" and data["changed"] is True
    assert cli.main(["--json", "status"]) == 0
    status = json.loads(capsys.readouterr().out)["data"]
    assert status["claude_desktop"]["mode"] == "gateway"
    assert cli.main(["--json", "desktop", "off", "--restart"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["mode"] == "pro"


def test_cli_json_running_error(configured, paths, fake_desktop, capsys):
    seed_like_real(paths)
    fake_desktop.is_running = True
    assert cli.main(["--json", "desktop", "on"]) == 1
    body = json.loads(capsys.readouterr().out)
    assert body["error"]["code"] == "desktop_running"


def test_cli_human(configured, paths, capsys):
    seed_like_real(paths)
    assert cli.main(["desktop"]) == 0
    assert "Claude Pro" in capsys.readouterr().out
    assert cli.main(["desktop", "on"]) == 0
    assert "now uses CSU AI Gateway" in capsys.readouterr().out
    assert cli.main(["desktop", "on"]) == 0
    assert "already uses" in capsys.readouterr().out
    assert cli.main(["desktop", "off"]) == 0
    assert "Claude Pro" in capsys.readouterr().out


def test_json_output_never_contains_desktop_config_secrets(configured, paths, capsys):
    seed_like_real(paths)
    for argv in (["desktop", "on"], ["desktop", "status"], ["status"], ["desktop", "off"]):
        cli.main(["--json", *argv])
    assert "do-not-leak" not in capsys.readouterr().out


# --------------------------------------------------------------------------
# Paths and process detection (pure functions; nothing real is touched)
# --------------------------------------------------------------------------


def test_base_dir_per_platform(monkeypatch, tmp_path):
    monkeypatch.delenv("CSU_AI_CLAUDE_DESKTOP_DIR")
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(cd.sys, "platform", "darwin")
    assert cd.base_dir() == home / "Library" / "Application Support"
    monkeypatch.setattr(cd.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local AppData"))
    assert cd.base_dir() == tmp_path / "Local AppData"
    monkeypatch.setattr(cd.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert cd.base_dir() == tmp_path / "xdg"
    monkeypatch.setenv("XDG_CONFIG_HOME", "relative/ignored")
    assert cd.base_dir() == home / ".config"


def test_windows_variant_dir_names(monkeypatch, tmp_path):
    monkeypatch.setattr(cd.sys, "platform", "win32")
    (tmp_path / "Claude-Beta").mkdir()
    (tmp_path / "Claude-Beta-3p").mkdir()
    assert cd._pick_dir(tmp_path, False) == tmp_path / "Claude-Beta"
    assert cd._pick_dir(tmp_path, True) == tmp_path / "Claude-Beta-3p"
    (tmp_path / "Claude").mkdir()
    assert cd._pick_dir(tmp_path, False) == tmp_path / "Claude"


def test_mac_detection_ignores_helpers_and_claude_code():
    ps = "\n".join(
        [
            "  101 /Applications/Claude.app/Contents/MacOS/Claude",
            "  102 /Applications/Claude.app/Contents/Frameworks/Claude Helper (Renderer).app/"
            "Contents/MacOS/Claude Helper (Renderer)",
            "  103 /Applications/Claude.app/Contents/Helpers/chrome-native-host",
            "  104 /Users/s/.local/bin/claude",
            "  105 claude",
            "  106 /Users/s/Applications/Claude.app/Contents/MacOS/Claude",
        ]
    )
    assert cd.mac_main_pids(ps) == [101, 106]
    assert cd.mac_main_pids("") == []


def test_windows_detection_ignores_claude_code_cli():
    out = "\n".join(
        [
            r"11|C:\Users\s\AppData\Local\AnthropicClaude\app-1.2.3\claude.exe",
            r"12|C:\Users\s\.local\bin\claude.exe",
            r"13|C:\Program Files\WindowsApps\Claude_1.2.3.0_x64__abc\app\claude.exe",
            r"14|",
        ]
    )
    assert [pid for pid, _ in cd.windows_main_pids(out)] == [11, 13]


def test_linux_detection_main_process_only():
    ps = "\n".join(
        [
            " 21 /usr/lib/claude-desktop/claude-desktop",
            " 22 /usr/lib/claude-desktop/claude-desktop --type=renderer",
            " 23 /home/s/.local/bin/claude",
            " 24 /opt/Claude/claude --no-sandbox",
        ]
    )
    assert [pid for pid, _ in cd.linux_main_pids(ps)] == [21, 24]


def test_windows_version_from_squirrel_folders(tmp_path):
    for name in ("app-1.9.0", "app-1.10.2", "app-x", "packages", "app-1.10.10"):
        (tmp_path / name).mkdir()
    assert cd.newest_app_version(tmp_path) == "1.10.10"
    assert cd.newest_app_version(tmp_path / "missing") is None


def test_mac_version_reads_info_plist(monkeypatch, tmp_path):
    import plistlib

    app = tmp_path / "Apps" / "Claude.app"
    plist = app / "Contents" / "Info.plist"
    plist.parent.mkdir(parents=True)
    plist.write_bytes(plistlib.dumps({"CFBundleShortVersionString": "9.1.0"}))
    monkeypatch.setattr(cd, "mac_app_candidates", lambda: [tmp_path / "missing.app", app])
    assert cd.MacDesktopProcess().version() == "9.1.0"
    monkeypatch.setattr(cd, "mac_app_candidates", lambda: [tmp_path / "missing.app"])
    assert cd.MacDesktopProcess().version() is None
