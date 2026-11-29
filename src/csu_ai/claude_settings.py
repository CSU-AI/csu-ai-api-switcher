"""Editing Claude Code's settings.json for `csu-ai on` and `csu-ai off`.

What `on` changes (nothing else is touched):

    apiKeyHelper                        "<csu-ai> token"
    env.ANTHROPIC_BASE_URL              gateway URL
    env.ANTHROPIC_DEFAULT_HAIKU_MODEL   gateway's current Haiku model (else the configured name)
    statusLine                          {"type": "command", "command": "<csu-ai> statusline"}

For each of those keys we record in state.json the value we wrote and whatever
was there before. `off` puts every key back, but only if it still holds the
value we wrote. If the student changed it since, we leave it and say so.

Claude Code docs: settings files are strict JSON (no comments, no trailing
commas), so we parse with the standard json module and refuse files that do
not parse.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from csu_ai.config import Config, state_file
from csu_ai.errors import SETTINGS_CONFLICT, TRANSIENT_PATH, CsuAiError

Path_ = tuple[str, ...]

API_KEY_HELPER: Path_ = ("apiKeyHelper",)
BASE_URL: Path_ = ("env", "ANTHROPIC_BASE_URL")
HAIKU_MODEL: Path_ = ("env", "ANTHROPIC_DEFAULT_HAIKU_MODEL")
STATUS_LINE: Path_ = ("statusLine",)
MANAGED_KEYS: tuple[Path_, ...] = (API_KEY_HELPER, BASE_URL, HAIKU_MODEL, STATUS_LINE)

# Variables that outrank apiKeyHelper (docs: authentication precedence), so a
# stray one would send somebody's personal key or token to the CSU gateway.
OUTRANKING_ENV = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
PROVIDER_ENV = ("CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")

MODE_CSU = "csu"
MODE_PERSONAL = "personal"
MODE_MIXED = "mixed"

_MISSING = object()


# --------------------------------------------------------------------------
# Reading and writing the file
# --------------------------------------------------------------------------


@dataclass
class SettingsFile:
    path: Path
    data: dict[str, Any]
    existed: bool
    indent: int | str = 2
    trailing_newline: bool = True


def _detect_indent(text: str) -> int | str:
    """Use the file's own indentation so our edit does not reformat it."""
    for line in text.splitlines()[1:]:
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            lead = line[: len(line) - len(stripped)]
            return "\t" if lead.startswith("\t") else len(lead)
    return 2


def read_settings(path: Path) -> SettingsFile:
    """Parse settings.json. A missing file is an empty one. Invalid JSON is refused."""
    if not path.exists():
        return SettingsFile(path, {}, existed=False)
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return SettingsFile(path, {}, existed=True)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CsuAiError(
            f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}: {exc.msg}). "
            "Nothing was changed. Fix the file, then try again.",
            SETTINGS_CONFLICT,
        ) from exc
    if not isinstance(data, dict):
        raise CsuAiError(
            f"{path} does not contain a JSON object. Nothing was changed.", SETTINGS_CONFLICT
        )
    return SettingsFile(
        path,
        data,
        existed=True,
        indent=_detect_indent(text),
        trailing_newline=text.endswith("\n"),
    )


def make_backup(path: Path) -> Path | None:
    """Copy the settings file next to itself with a timestamp. None if it does not exist."""
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    backup = path.with_name(f"{path.name}.csu-ai-backup-{stamp}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.csu-ai-backup-{stamp}-{counter}")
        counter += 1
    shutil.copy2(path, backup)
    return backup


def write_settings(settings: SettingsFile) -> None:
    """Write atomically: temp file in the same folder, then rename over the original."""
    target = settings.path.resolve()  # follow a symlinked settings.json (dotfile managers)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(settings.data, indent=settings.indent, ensure_ascii=False)
    if settings.trailing_newline:
        text += "\n"
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        if target.exists():
            shutil.copymode(target, tmp_name)
        os.replace(tmp_name, target)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


# --------------------------------------------------------------------------
# Nested key helpers ("env.X" style paths)
# --------------------------------------------------------------------------


def _get(data: dict, path: Path_) -> Any:
    node: Any = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return _MISSING
        node = node[key]
    return node


def _set(data: dict, path: Path_, value: Any) -> None:
    node = data
    for key in path[:-1]:
        child = node.get(key)
        if not isinstance(child, dict):
            child = {}
            node[key] = child
        node = child
    node[path[-1]] = value


def _delete(data: dict, path: Path_) -> None:
    node: Any = data
    for key in path[:-1]:
        node = node.get(key) if isinstance(node, dict) else None
        if not isinstance(node, dict):
            return
    node.pop(path[-1], None)


# --------------------------------------------------------------------------
# Commands that go into the settings
# --------------------------------------------------------------------------


HELPER_PATH_ENV = "CSU_AI_HELPER_PATH"
_MEI_DIR = re.compile(r"^_MEI\d+$")


def helper_executable() -> list[str]:
    """Absolute command to run this program, as an argv list.

    Claude Code (especially from VS Code) may start with a thin PATH, so we
    store absolute paths. Order: CSU_AI_HELPER_PATH (set by the desktop app),
    the frozen executable, the script we were started as, then PATH, then
    `python -m csu_ai` with this interpreter.
    """
    override = os.environ.get(HELPER_PATH_ENV)
    if override:
        return [override]
    if getattr(sys, "frozen", False):
        return [sys.executable]  # `-m csu_ai` does not work inside a frozen build
    argv0 = Path(sys.argv[0]) if sys.argv and sys.argv[0] else None
    if argv0 and argv0.stem.lower() == "csu-ai" and argv0.exists():
        return [os.path.abspath(argv0)]
    found = shutil.which("csu-ai")
    if found:
        return [os.path.abspath(found)]
    return [sys.executable, "-m", "csu_ai"]


def _under(path: str, root: str) -> bool:
    path, root = os.path.normcase(path), os.path.normcase(root).rstrip("/\\")
    return path == root or path.startswith(root + os.sep) or path.startswith(root + "/")


def transient_reason(path: str) -> str | None:
    """Why `path` would stop working later (disk image, AppImage mount, temp dir), or None."""
    candidates = {path}
    with contextlib.suppress(OSError, ValueError):
        candidates.add(os.path.realpath(path))
    temp_roots = {tempfile.gettempdir()}
    with contextlib.suppress(OSError, ValueError):
        temp_roots.add(os.path.realpath(tempfile.gettempdir()))
    for candidate in candidates:
        unixish = candidate.replace("\\", "/")
        if unixish.startswith("/Volumes/"):
            return "it is on a mounted disk image or external volume (/Volumes)"
        if unixish.startswith("/tmp/.mount_") or "/tmp/.mount_" in unixish:
            return "it is inside a running AppImage mount"
        if "/AppTranslocation/" in unixish:
            return "macOS is running the app from a temporary copy (App Translocation)"
        parts = re.split(r"[\\/]", candidate)
        if any(_MEI_DIR.match(part) for part in parts):
            return "it is inside a PyInstaller temporary unpack folder"
        if any(_under(candidate, root) for root in temp_roots):
            return "it is in the system temporary folder"
    return None


def check_helper_path(exe: list[str]) -> None:
    """Refuse a helper that will vanish (DMG, AppImage, temp dir). Raises transient_path."""
    path = exe[0]
    if not os.path.isabs(path):
        raise CsuAiError(
            f"The helper path must be absolute, not {path!r}. Set {HELPER_PATH_ENV} to the "
            "full path of csu-ai.",
            TRANSIENT_PATH,
        )
    reason = transient_reason(path)
    if reason:
        raise CsuAiError(
            f"Not turning on: the helper {path} would stop working later because {reason}. "
            "Move the app to Applications (or install it), then try again.",
            TRANSIENT_PATH,
        )


def shell_command(argv: list[str]) -> str:
    """Join argv into one string the system shell (sh, or cmd on Windows) will split back."""
    if sys.platform.startswith("win"):
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def _split_command(command: str) -> list[str] | None:
    """argv of a shell command string, for POSIX sh or Windows cmd quoting. None if unparsable."""
    try:
        if sys.platform.startswith("win"):
            return [part.strip('"') for part in shlex.split(command, posix=False)]
        return shlex.split(command)
    except ValueError:
        return None


def _same_command(a: object, b: object) -> bool:
    if a == b:
        return True
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    split_a, split_b = _split_command(a), _split_command(b)
    return split_a is not None and split_a == split_b


def same_value(current: object, added: object) -> bool:
    """Is `current` the value `on` wrote? Commands match quoted or unquoted.

    A helper path with spaces is written quoted ('/Applications/CSU AI.app/…'
    on macOS, "C:\\…\\CSU AI\\csu-ai.exe" on Windows). A tool that rewrote the
    file with other but equivalent quoting must still count as ours, so
    `off`, `status` and a repointing `on` recognise it.
    """
    if current == added:
        return True
    if isinstance(current, dict) and isinstance(added, dict):
        if set(current) != set(added):
            return False
        return all(
            _same_command(current[k], added[k]) if k == "command" else current[k] == added[k]
            for k in added
        )
    return _same_command(current, added)


def desired_values(
    cfg: Config, haiku_model: str | None = None, exe: list[str] | None = None
) -> dict[Path_, Any]:
    """What `on` writes. haiku_model (the gateway's Haiku) wins over the configured name."""
    exe = exe or helper_executable()
    values: dict[Path_, Any] = {
        API_KEY_HELPER: shell_command([*exe, "token"]),
        BASE_URL: cfg.gateway_url.rstrip("/"),
        STATUS_LINE: {"type": "command", "command": shell_command([*exe, "statusline"])},
    }
    chosen = haiku_model or cfg.haiku_model
    if chosen:
        values[HAIKU_MODEL] = chosen
    return values


# --------------------------------------------------------------------------
# State file: what `on` did
# --------------------------------------------------------------------------


def load_state() -> dict | None:
    path = state_file()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CsuAiError(
            f"Cannot read {path}: {exc}. Delete it to start over.", SETTINGS_CONFLICT
        ) from exc
    return data if isinstance(data, dict) and "entries" in data else None


def _save_state(state: dict) -> None:
    path = state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def _entry_for(path: Path_, state: dict | None) -> dict | None:
    for entry in (state or {}).get("entries", []):
        if tuple(entry["path"]) == path:
            return entry
    return None


# --------------------------------------------------------------------------
# on / off
# --------------------------------------------------------------------------


@dataclass
class ChangeReport:
    backup: Path | None = None
    changed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Whether settings.json now differs from before (`changed` lists every key touched).
    settings_changed: bool = False


def turn_on(
    cfg: Config,
    settings_path: Path,
    haiku_model: str | None = None,
    scan_cwd: bool = True,
) -> ChangeReport:
    """Point Claude Code at the CSU gateway: URL and credential together.

    Running it again while on repoints the helper (for example after the app
    moved) and keeps the original pre-CSU values, so `off` still restores them.
    """
    exe = helper_executable()
    check_helper_path(exe)
    settings = read_settings(settings_path)  # refuses invalid JSON before anything changes
    state = load_state()
    previous_same_file = state is not None and state.get("settings_path") == str(settings_path)
    if state is not None and not previous_same_file:
        raise CsuAiError(
            f"csu-ai is already on for {state.get('settings_path')}. "
            "Run `csu-ai off` there first (unset CLAUDE_CONFIG_DIR changes if needed).",
            SETTINGS_CONFLICT,
        )

    report = ChangeReport()
    report.backup = make_backup(settings_path)
    env_existed = isinstance(settings.data.get("env"), dict)
    entries = []
    before = json.dumps(settings.data, sort_keys=True)
    for path, value in desired_values(cfg, haiku_model, exe).items():
        current = _get(settings.data, path)
        old = _entry_for(path, state) if previous_same_file else None
        if old is not None and same_value(current, old["added"]):
            # Running `on` again: keep the original prior value, not our own.
            had_prior, prior = old["had_prior"], old.get("prior")
        else:
            had_prior, prior = current is not _MISSING, (None if current is _MISSING else current)
        entries.append({"path": list(path), "added": value, "had_prior": had_prior, "prior": prior})
        _set(settings.data, path, value)
        report.changed.append(".".join(path))

    # Remember that *we* created env / the file, across repeated `on` runs.
    created_env = bool(previous_same_file and state.get("created_env")) or not env_existed
    created_file = bool(previous_same_file and state.get("created_file")) or not settings.existed
    _save_state(
        {
            "version": 1,
            "settings_path": str(settings_path),
            "backup": str(report.backup) if report.backup else None,
            "created_file": created_file,
            "created_env": created_env,
            "applied_at": datetime.now().isoformat(timespec="seconds"),
            "helper": exe,
            "entries": entries,
        }
    )
    report.settings_changed = json.dumps(settings.data, sort_keys=True) != before
    write_settings(settings)
    report.notes.extend(find_conflicts(settings.data, scan_cwd=scan_cwd))
    return report


def refresh_haiku_pin(settings_path: Path, haiku_model: str | None) -> str | None:
    """Move the Haiku pin to haiku_model if CSU mode is on and the value changed.

    Only the value we wrote is replaced, and the recorded value moves with it, so
    `off` still restores what was there before `on`. If the student changed the
    pin since `on`, it is left alone. Returns the new value, or None if nothing changed.
    """
    if not haiku_model:
        return None
    state = load_state()
    if state is None or state.get("settings_path") != str(settings_path):
        return None
    if detect_mode(settings_path) != MODE_CSU:
        return None
    entry = _entry_for(HAIKU_MODEL, state)
    if entry is None or entry["added"] == haiku_model:
        return None
    settings = read_settings(settings_path)
    if _get(settings.data, HAIKU_MODEL) != entry["added"]:
        return None
    _set(settings.data, HAIKU_MODEL, haiku_model)
    write_settings(settings)
    entry["added"] = haiku_model
    _save_state(state)
    return haiku_model


def turn_off(settings_path: Path | None = None) -> ChangeReport:
    """Undo `turn_on`. Restores prior values; leaves keys the student changed since."""
    state = load_state()
    report = ChangeReport()
    if state is None:
        report.notes.append("Nothing to undo: csu-ai on has not been run (no saved state).")
        return report
    settings_path = Path(state["settings_path"]) if settings_path is None else settings_path
    settings = read_settings(settings_path)
    report.backup = make_backup(settings_path)

    for entry in state["entries"]:
        path = tuple(entry["path"])
        name = ".".join(path)
        current = _get(settings.data, path)
        if same_value(current, entry["added"]):
            if entry["had_prior"]:
                _set(settings.data, path, entry["prior"])
            else:
                _delete(settings.data, path)
            report.changed.append(name)
            report.settings_changed = True
        elif current is not _MISSING:
            report.notes.append(f"Left {name} alone: it was changed after csu-ai on.")

    env = settings.data.get("env")
    if state.get("created_env") and env == {}:
        del settings.data["env"]
    if state.get("created_file") and settings.data == {}:
        if settings_path.exists():
            settings_path.unlink()
    elif settings.existed:
        write_settings(settings)
    state_file().unlink(missing_ok=True)
    return report


# --------------------------------------------------------------------------
# Which mode is active, and what could get in the way
# --------------------------------------------------------------------------


def detect_mode(settings_path: Path) -> str:
    """CSU if our apiKeyHelper and gateway URL are both in place, personal if neither."""
    try:
        data = read_settings(settings_path).data
    except CsuAiError:
        return MODE_PERSONAL
    state = load_state()
    if state is None:
        return MODE_PERSONAL
    present = []
    for entry in state["entries"]:
        if tuple(entry["path"]) in (API_KEY_HELPER, BASE_URL):
            present.append(same_value(_get(data, tuple(entry["path"])), entry["added"]))
    if present and all(present):
        return MODE_CSU
    if any(present):
        return MODE_MIXED
    return MODE_PERSONAL


def helper_path(settings_path: Path) -> str | None:
    """The helper path `on` recorded, exactly as given, if CSU mode is on. Else None."""
    if detect_mode(settings_path) != MODE_CSU:
        return None
    try:
        state = load_state()
    except CsuAiError:
        return None
    helper = (state or {}).get("helper")
    if isinstance(helper, list) and helper and isinstance(helper[0], str):
        return helper[0]
    return None


def find_conflicts(
    user_settings: dict, project_dir: Path | None = None, scan_cwd: bool = True
) -> list[str]:
    """Things that would make Claude Code ignore or bypass the CSU credential.

    Project settings are checked in project_dir, else in the current folder
    unless scan_cwd is False (the desktop app's cwd means nothing).
    """
    notes: list[str] = []
    for name in OUTRANKING_ENV:
        if os.environ.get(name):
            notes.append(
                f"{name} is set in your shell. It outranks the CSU credential, so Claude Code "
                f"would send that value to the gateway instead. Run: unset {name}"
            )
        if _get(user_settings, ("env", name)) not in (_MISSING, ""):
            notes.append(
                f"env.{name} is set in your Claude settings and outranks the CSU credential."
            )
    for name in PROVIDER_ENV:
        if os.environ.get(name):
            notes.append(f"{name} is set in your shell and sends traffic to a cloud provider.")
    base = project_dir or (Path.cwd() if scan_cwd else None)
    if base is None:
        return notes
    for filename in ("settings.json", "settings.local.json"):
        project_file = base / ".claude" / filename
        if not project_file.is_file():
            continue
        try:
            project = json.loads(project_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(project, dict):
            continue
        for path in (API_KEY_HELPER, BASE_URL):
            if _get(project, path) is not _MISSING:
                notes.append(
                    f"{project_file} sets {'.'.join(path)}, which overrides your user settings "
                    "in this folder."
                )
    return notes
