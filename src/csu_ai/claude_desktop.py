"""`csu-ai desktop on|off|status`: switch Claude Desktop between Claude Pro and the gateway.

Claude Desktop keeps a local configuration library (Anthropic docs, "Data
storage": `Claude-3p/configLibrary/`, where `_meta.json` records which saved
configuration is applied and each one is `<id>.json` beside it). Which world
it boots into is `deploymentMode` ("1p" Anthropic sign-in, "3p" third-party
inference) in `claude_desktop_config.json`.

`on` writes our profile under a fixed id, registers it in `_meta.json`,
applies it and sets `deploymentMode` to "3p" in both `Claude/` and `Claude-3p/`.
`off` sets "1p", unregisters ours and restores the previously applied entry.
Only those keys change; every other key and entry stays where it was.

The file layout and the shape of the `_meta.json` edit follow cc-switch
(MIT, https://github.com/farion1231/cc-switch, src-tauri/src/claude_desktop_config.rs);
see desktop/THIRD_PARTY_NOTICES.md. The process handling, backups, byte-exact
round trip and state file are ours.

Claude Desktop rewrites its files when it quits, so nothing is written while
it runs. `restart=True` quits it, waits, writes and relaunches it.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from csu_ai.config import config_dir
from csu_ai.errors import (
    DESKTOP_FORMAT_UNKNOWN,
    DESKTOP_NOT_INSTALLED,
    DESKTOP_RUNNING,
    CsuAiError,
)

PROFILE_ID = "c5a1d5e0-6a7e-4c3b-9f1e-0c5a1ca7e9a1"
ENTRY_NAME = "CSU AI Gateway"
MAC_BUNDLE_ID = "com.anthropic.claudefordesktop"
CONFIG_FILE = "claude_desktop_config.json"
KEEP_BACKUPS = 10
QUIT_TIMEOUT = 20.0

MODE_PRO = "pro"
MODE_GATEWAY = "gateway"
MODE_OTHER = "other"
MODE_UNKNOWN = "unknown"

NORMAL, THREEP, META, PROFILE = "normal", "threep", "meta", "profile"
FILE_KEYS = (PROFILE, META, THREEP, NORMAL)  # write order: the mode flip comes last


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------


def base_dir() -> Path:
    """The folder holding `Claude/` and `Claude-3p/`."""
    override = os.environ.get("CSU_AI_CLAUDE_DESKTOP_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) if local else Path.home() / "AppData" / "Local"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg)
    return Path.home() / ".config"


def _pick_dir(base: Path, threep: bool) -> Path:
    """`Claude` / `Claude-3p`, or on Windows a variant name if only that exists (cc-switch)."""
    exact = base / ("Claude-3p" if threep else "Claude")
    if exact.exists() or not sys.platform.startswith("win"):
        return exact
    with contextlib.suppress(OSError):
        names = sorted(
            p
            for p in base.iterdir()
            if p.is_dir() and p.name.startswith("Claude") and ("-3p" in p.name) == threep
        )
        if names:
            return names[0]
    return exact


@dataclass(frozen=True)
class DesktopPaths:
    base: Path
    normal_dir: Path
    threep_dir: Path

    @property
    def library(self) -> Path:
        return self.threep_dir / "configLibrary"

    def file(self, key: str) -> Path:
        return {
            NORMAL: self.normal_dir / CONFIG_FILE,
            THREEP: self.threep_dir / CONFIG_FILE,
            META: self.library / "_meta.json",
            PROFILE: self.library / f"{PROFILE_ID}.json",
        }[key]


def desktop_paths() -> DesktopPaths:
    base = base_dir()
    return DesktopPaths(base, _pick_dir(base, False), _pick_dir(base, True))


def state_path() -> Path:
    return config_dir() / "claude_desktop_state.json"


def backups_root() -> Path:
    return config_dir() / "claude-desktop-backups"


# --------------------------------------------------------------------------
# Reading files without guessing
# --------------------------------------------------------------------------


@dataclass
class JsonFile:
    path: Path
    raw: bytes | None  # None: the file does not exist
    data: dict[str, Any]
    indent: int | str = 2
    trailing_newline: bool = False  # Desktop writes none

    @property
    def exists(self) -> bool:
        return self.raw is not None


def _unknown(path: Path, why: str) -> CsuAiError:
    return CsuAiError(
        f"{path} is in a format csu-ai does not recognise ({why}). Nothing was changed. "
        "Use the manual set-up instead (csu-ai desktop export).",
        DESKTOP_FORMAT_UNKNOWN,
    )


def _detect_indent(text: str) -> int | str:
    for line in text.splitlines()[1:]:
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            lead = line[: len(line) - len(stripped)]
            return "\t" if lead.startswith("\t") else len(lead)
    return 2


def read_json(path: Path) -> JsonFile:
    """Parse one Desktop file. Missing or empty is an empty object; anything odd is refused."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return JsonFile(path, None, {})
    except OSError as exc:
        raise _unknown(path, f"cannot be read: {type(exc).__name__}") from exc
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise _unknown(path, "not UTF-8") from exc
    if not text.strip():
        return JsonFile(path, raw, {})
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise _unknown(path, f"invalid JSON at line {exc.lineno}") from exc
    if not isinstance(data, dict):
        raise _unknown(path, "not a JSON object")
    return JsonFile(path, raw, data, _detect_indent(text), text.endswith("\n"))


def _check_config(f: JsonFile) -> None:
    mode = f.data.get("deploymentMode")
    if mode is not None and not isinstance(mode, str):
        raise _unknown(f.path, "deploymentMode is not a string")


def _check_meta(f: JsonFile) -> None:
    entries = f.data.get("entries")
    if entries is not None:
        if not isinstance(entries, list):
            raise _unknown(f.path, "entries is not a list")
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                raise _unknown(f.path, "an entry has no string id")
    applied = f.data.get("appliedId")
    if applied is not None and not isinstance(applied, str):
        raise _unknown(f.path, "appliedId is not a string")


def load_files(paths: DesktopPaths) -> dict[str, JsonFile]:
    files = {key: read_json(paths.file(key)) for key in FILE_KEYS}
    _check_config(files[NORMAL])
    _check_config(files[THREEP])
    _check_meta(files[META])
    return files


def serialize(f: JsonFile, data: dict[str, Any]) -> bytes:
    """Same style as the file had (Desktop: 2 spaces, no trailing newline)."""
    text = json.dumps(data, indent=f.indent, ensure_ascii=False)
    return (text + ("\n" if f.trailing_newline else "")).encode("utf-8")


def _sha(raw: bytes | None) -> str | None:
    return hashlib.sha256(raw).hexdigest() if raw is not None else None


def _entries(meta: dict[str, Any]) -> list[dict[str, Any]]:
    return list(meta.get("entries") or [])


def _has_our_entry(meta: dict[str, Any]) -> bool:
    return any(e.get("id") == PROFILE_ID for e in _entries(meta))


# --------------------------------------------------------------------------
# Writing: backups, atomic replace, rollback
# --------------------------------------------------------------------------


def _private_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    with contextlib.suppress(OSError):
        os.chmod(dst, 0o600)


def make_backup(paths: DesktopPaths, files: dict[str, JsonFile], keys: list[str]) -> Path | None:
    """Copy every existing file about to change into a fresh timestamped folder."""
    existing = [k for k in keys if files[k].exists]
    if not existing:
        return None
    root = backups_root()
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    target = root / stamp
    counter = 1
    while target.exists():
        target = root / f"{stamp}-{counter}"
        counter += 1
    target.mkdir(parents=True)
    with contextlib.suppress(OSError):
        os.chmod(root, 0o700)
        os.chmod(target, 0o700)
    for key in existing:
        src = files[key].path
        _private_copy(src, target / src.relative_to(paths.base))
    _prune_backups(root)
    return target


def _prune_backups(root: Path) -> None:
    dirs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in dirs[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)


def _atomic_write(path: Path, raw: bytes, mode: int | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        os.chmod(tmp, mode if mode is not None else 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _file_mode(path: Path) -> int | None:
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        return None


def apply_changes(files: dict[str, JsonFile], new: dict[str, bytes | None]) -> None:
    """Write (or delete, for None) each file in FILE_KEYS order. Undo all on failure."""
    done: list[str] = []
    try:
        for key in FILE_KEYS:
            if key not in new:
                continue
            f = files[key]
            if new[key] is None:
                f.path.unlink(missing_ok=True)
            else:
                _atomic_write(f.path, new[key], _file_mode(f.path))
            done.append(key)
    except BaseException:
        for key in reversed(done):
            f = files[key]
            with contextlib.suppress(OSError):
                if f.raw is None:
                    f.path.unlink(missing_ok=True)
                else:
                    _atomic_write(f.path, f.raw, _file_mode(f.path))
        raise


# --------------------------------------------------------------------------
# State: what `on` changed, so `off` can undo exactly that
# --------------------------------------------------------------------------


def load_state() -> dict[str, Any] | None:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _save_state(state: dict[str, Any]) -> None:
    path = state_path()
    _atomic_write(path, (json.dumps(state, indent=2) + "\n").encode("utf-8"), 0o600)


def _clear_state() -> None:
    state_path().unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Process handling
# --------------------------------------------------------------------------


def _run(cmd: list[str], timeout: float = 10) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
            **_no_window(),
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _no_window() -> dict[str, Any]:
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def mac_main_pids(ps_output: str) -> list[int]:
    """PIDs of Claude Desktop's main process from `ps -axo pid=,comm=` (full paths on macOS).

    Only `<something>/Claude.app/Contents/MacOS/Claude` counts: not its helpers
    (`Contents/Helpers/...`, `Claude Helper (Renderer)`) and not the Claude Code CLI.
    """
    pids = []
    for line in ps_output.splitlines():
        pid, _, comm = line.strip().partition(" ")
        if pid.isdigit() and comm.strip().endswith("Claude.app/Contents/MacOS/Claude"):
            pids.append(int(pid))
    return pids


# Install locations seen for Claude Desktop on Windows (Squirrel, MSIX). The
# Claude Code CLI is also claude.exe (~\.local\bin), so match the path, not the name.
WINDOWS_MARKERS = ("\\anthropicclaude\\", "\\windowsapps\\claude", "\\programs\\claude\\")


def windows_main_pids(output: str) -> list[tuple[int, str]]:
    """`<pid>|<path>` lines from PowerShell Get-Process claude."""
    found = []
    for line in output.splitlines():
        pid, _, path = line.strip().partition("|")
        if pid.isdigit() and any(m in path.lower() for m in WINDOWS_MARKERS):
            found.append((int(pid), path))
    return found


LINUX_NAMES = ("claude-desktop",)


def linux_main_pids(ps_output: str) -> list[tuple[int, str]]:
    """From `ps -eo pid=,args=`: the Electron main process (no --type= flag) of Claude Desktop."""
    found = []
    for line in ps_output.splitlines():
        pid, _, args = line.strip().partition(" ")
        args = args.strip()
        if not pid.isdigit() or "--type=" in args:
            continue
        exe = args.split(" ", 1)[0]
        name = exe.rsplit("/", 1)[-1]
        if name in LINUX_NAMES or "/opt/Claude/" in exe or "/claude-desktop/" in exe:
            found.append((int(pid), exe))
    return found


def newest_app_version(folder: Path) -> str | None:
    """Highest `app-1.2.3` folder name in a Squirrel install, as "1.2.3"."""
    best: tuple[tuple[int, ...], str] | None = None
    try:
        names = [p.name for p in folder.iterdir() if p.is_dir()]
    except OSError:
        return None
    for name in names:
        if not name.startswith("app-"):
            continue
        version = name[4:]
        parts = version.split(".")
        if not all(part.isdigit() for part in parts):
            continue
        key = tuple(int(part) for part in parts)
        if best is None or key > best[0]:
            best = (key, version)
    return best[1] if best else None


class DesktopProcess:
    """Detect, quit and launch Claude Desktop. Tests replace this with a fake."""

    def installed(self) -> bool | None:
        from csu_ai.desktop import desktop_installed

        return desktop_installed()

    def version(self) -> str | None:
        """Installed Claude Desktop version, best effort. None when unknown."""
        return None

    def running(self) -> bool | None:
        pids = self._pids()
        return None if pids is None else bool(pids)

    def _pids(self) -> list[int] | None:
        return None

    def quit(self) -> None:
        """Ask Claude Desktop to quit (graceful)."""

    def force_quit(self) -> bool:
        """Last resort after the timeout. False where we never force (macOS, Linux)."""
        return False

    def launch(self) -> bool:
        return False


def mac_app_candidates() -> list[Path]:
    return [Path("/Applications/Claude.app"), Path.home() / "Applications" / "Claude.app"]


class MacDesktopProcess(DesktopProcess):
    def version(self) -> str | None:
        import plistlib

        for app in mac_app_candidates():
            try:
                with (app / "Contents" / "Info.plist").open("rb") as handle:
                    value = plistlib.load(handle).get("CFBundleShortVersionString")
            except (OSError, ValueError):
                continue
            if isinstance(value, str) and value:
                return value
        return None

    def _pids(self) -> list[int] | None:
        out = _run(["ps", "-axo", "pid=,comm="])
        return mac_main_pids(out.stdout) if out and out.returncode == 0 else None

    def quit(self) -> None:
        script = f'tell application id "{MAC_BUNDLE_ID}" to quit'
        out = _run(["osascript", "-e", script], timeout=QUIT_TIMEOUT)
        if out is None or out.returncode != 0:
            # e.g. -1743: CSU AI is not allowed to send Apple Events. SIGTERM
            # makes Electron quit normally (before-quit handlers still run).
            for pid in self._pids() or []:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)

    def launch(self) -> bool:
        out = _run(["open", "-b", MAC_BUNDLE_ID])
        return out is not None and out.returncode == 0


class WindowsDesktopProcess(DesktopProcess):
    _last_paths: list[str]

    def __init__(self):
        self._last_paths = []

    def _found(self) -> list[tuple[int, str]] | None:
        cmd = (
            "Get-Process -Name claude -ErrorAction SilentlyContinue | "
            'ForEach-Object { "$($_.Id)|$($_.Path)" }'
        )
        out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], timeout=15)
        return windows_main_pids(out.stdout) if out and out.returncode == 0 else None

    def _pids(self) -> list[int] | None:
        found = self._found()
        if found is None:
            return None
        if found:
            self._last_paths = [p for _, p in found]
        return [pid for pid, _ in found]

    def version(self) -> str | None:
        """Squirrel installs keep one `app-<version>` folder per version."""
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return None
        return newest_app_version(Path(local) / "AnthropicClaude")

    def installed(self) -> bool | None:
        local = os.environ.get("LOCALAPPDATA")
        if local and (Path(local) / "AnthropicClaude").exists():
            return True
        return super().installed()

    def _taskkill(self, force: bool) -> None:
        pids = self._pids() or []
        if not pids:
            return
        cmd = ["taskkill", *(["/F", "/T"] if force else [])]
        for pid in pids:
            cmd += ["/PID", str(pid)]
        _run(cmd, timeout=15)

    def quit(self) -> None:
        self._taskkill(force=False)

    def force_quit(self) -> bool:
        self._taskkill(force=True)
        return True

    def launch(self) -> bool:
        local = os.environ.get("LOCALAPPDATA")
        candidates = []
        if local:
            candidates.append(Path(local) / "AnthropicClaude" / "claude.exe")
        candidates += [Path(p) for p in self._last_paths]
        for exe in candidates:
            if exe.is_file():
                with contextlib.suppress(OSError):
                    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
                    )
                    subprocess.Popen([str(exe)], creationflags=flags, close_fds=True)
                    return True
        return False


class LinuxDesktopProcess(DesktopProcess):
    def __init__(self):
        self._last_exe: str | None = None

    def installed(self) -> bool | None:
        if any(shutil.which(n) for n in LINUX_NAMES):
            return True
        return None

    def _pids(self) -> list[int] | None:
        out = _run(["ps", "-eo", "pid=,args="])
        if not out or out.returncode != 0:
            return None
        found = linux_main_pids(out.stdout)
        if found:
            self._last_exe = found[0][1]
        return [pid for pid, _ in found]

    def quit(self) -> None:
        for pid in self._pids() or []:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)

    def launch(self) -> bool:
        exe = self._last_exe or next((w for n in LINUX_NAMES if (w := shutil.which(n))), None)
        if not exe:
            return False
        try:
            subprocess.Popen(
                [exe],
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return False
        return True


def process_controller() -> DesktopProcess:
    if sys.platform == "darwin":
        return MacDesktopProcess()
    if sys.platform.startswith("win"):
        return WindowsDesktopProcess()
    if sys.platform.startswith("linux"):
        return LinuxDesktopProcess()
    return DesktopProcess()


def _sleep(seconds: float) -> None:  # patched in tests
    time.sleep(seconds)


@dataclass
class _Stop:
    was_running: bool = False
    restarted: bool = False
    notes: list[str] = field(default_factory=list)


@contextlib.contextmanager
def desktop_stopped(proc: DesktopProcess, restart: bool) -> Iterator[_Stop]:
    """Make sure Claude Desktop is not running for the body; relaunch it after if we quit it."""
    stop = _Stop()
    running = proc.running()
    if running is None:
        stop.notes.append(
            "Could not check whether Claude Desktop is running. If it is open, quit and "
            "reopen it for the change to take effect."
        )
    if running:
        if not restart:
            raise CsuAiError(
                "Claude Desktop is running. Quit it first, or let CSU AI restart it.",
                DESKTOP_RUNNING,
            )
        stop.was_running = True
        proc.quit()
        if not _wait_exit(proc, QUIT_TIMEOUT) and not (proc.force_quit() and _wait_exit(proc, 5)):
            raise CsuAiError(
                "Claude Desktop did not quit (it may be asking about unsaved work). "
                "Nothing was changed. Quit it yourself and try again.",
                DESKTOP_RUNNING,
            )
    try:
        yield stop
    finally:
        if stop.was_running:
            stop.restarted = proc.launch()
            if not stop.restarted:
                stop.notes.append("Could not reopen Claude Desktop. Open it yourself.")


def _wait_exit(proc: DesktopProcess, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        if proc.running() is False:
            return True
        if time.monotonic() >= deadline:
            return False
        _sleep(0.25)


# --------------------------------------------------------------------------
# Status
# --------------------------------------------------------------------------


@dataclass
class DesktopStatus:
    installed: bool | None
    running: bool | None
    mode: str
    our_profile_applied: bool
    message: str | None = None
    config_dir: Path | None = None
    version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "installed": self.installed,
            "version": self.version,
            "running": self.running,
            "mode": self.mode,
            "our_profile_applied": self.our_profile_applied,
            "message": self.message,
        }

    def to_full_dict(self) -> dict[str, Any]:
        return {
            **self.to_dict(),
            "config_dir": str(self.config_dir) if self.config_dir else None,
            "profile_id": PROFILE_ID,
        }


def _mode(files: dict[str, JsonFile]) -> tuple[str, bool]:
    applied = files[META].data.get("appliedId") == PROFILE_ID
    if files[NORMAL].data.get("deploymentMode", "1p") != "3p":
        return MODE_PRO, applied
    return (MODE_GATEWAY if applied else MODE_OTHER), applied


def _installed(proc: DesktopProcess, paths: DesktopPaths) -> bool | None:
    try:
        found = proc.installed()
    except Exception:
        found = None
    if found:
        return True
    if paths.normal_dir.is_dir() or paths.threep_dir.is_dir():
        return True
    return found


def status() -> DesktopStatus:
    """Never raises: problems give mode `unknown` with a message."""
    paths = desktop_paths()
    proc = process_controller()
    try:
        running = proc.running()
    except Exception:
        running = None
    installed = _installed(proc, paths)
    try:
        version = proc.version()
    except Exception:
        version = None
    try:
        mode, applied = _mode(load_files(paths))
        message = None
    except CsuAiError as exc:
        mode, applied, message = MODE_UNKNOWN, False, str(exc)
    except Exception as exc:
        mode, applied = MODE_UNKNOWN, False
        message = f"Could not read Claude Desktop's files ({type(exc).__name__})."
    return DesktopStatus(installed, running, mode, applied, message, paths.base, version)


# --------------------------------------------------------------------------
# on / off
# --------------------------------------------------------------------------


@dataclass
class DesktopSwitchResult:
    mode: str
    changed: bool
    was_running: bool
    restarted: bool
    backup_dir: Path | None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "changed": self.changed,
            "was_running": self.was_running,
            "restarted": self.restarted,
            "backup_dir": str(self.backup_dir) if self.backup_dir else None,
            "notes": list(self.notes),
        }


def direct_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """The export profile as Desktop stores it after Import (it adds appendOfflineAccess)."""
    out = copy.deepcopy(profile)
    oidc = out.get("inferenceGatewayOidc")
    if isinstance(oidc, dict):
        oidc.setdefault("appendOfflineAccess", True)
    return out


def _with_mode(f: JsonFile, mode: str) -> bytes | None:
    """The file with deploymentMode set, or None when it already says so."""
    if f.data.get("deploymentMode") == mode:
        return None
    data = dict(f.data)
    data["deploymentMode"] = mode
    return serialize(f, data)


def _meta_on(f: JsonFile) -> bytes | None:
    data = dict(f.data)
    entries = [dict(e) for e in _entries(data)]
    for entry in entries:
        if entry["id"] == PROFILE_ID:
            entry["name"] = ENTRY_NAME
            break
    else:
        entries.append({"id": PROFILE_ID, "name": ENTRY_NAME})
    if not f.exists:
        data = {"appliedId": PROFILE_ID, "entries": entries}
    else:
        data["appliedId"] = PROFILE_ID
        data["entries"] = entries
    return None if f.exists and data == f.data else serialize(f, data)


def _profile_on(f: JsonFile, profile: dict[str, Any]) -> bytes | None:
    """Our keys always come fresh from build_profile; keys Desktop or the student added stay."""
    from csu_ai.desktop import OWNED_KEYS

    data = {k: v for k, v in f.data.items() if k not in OWNED_KEYS or k in profile}
    data.update(profile)
    return None if f.exists and data == f.data else serialize(f, data)


def _guard_installed(proc: DesktopProcess, paths: DesktopPaths) -> None:
    if _installed(proc, paths) is False:
        raise CsuAiError(
            "Claude Desktop is not installed on this computer. Install it from "
            "https://claude.ai/download, open it once, then try again.",
            DESKTOP_NOT_INSTALLED,
        )


def turn_on(profile: dict[str, Any], restart: bool = False) -> DesktopSwitchResult:
    """Write and apply our profile, then switch Desktop to 3p."""
    paths = desktop_paths()
    proc = process_controller()
    _guard_installed(proc, paths)
    load_files(paths)  # refuse unknown shapes before quitting anything
    wanted = direct_profile(profile)
    with desktop_stopped(proc, restart) as stop:
        files = load_files(paths)  # again: Desktop may have rewritten them on quit
        new = {
            PROFILE: _profile_on(files[PROFILE], wanted),
            META: _meta_on(files[META]),
            THREEP: _with_mode(files[THREEP], "3p"),
            NORMAL: _with_mode(files[NORMAL], "3p"),
        }
        new = {k: v for k, v in new.items() if v is not None}
        backup = None
        if new:
            backup = make_backup(paths, files, list(new))
            # Reuse the recorded originals only while our profile is still the
            # applied one; otherwise (switched away inside Desktop) they are stale.
            state = load_state() if _mode(files) == (MODE_GATEWAY, True) else None
            apply_changes(files, new)
            _save_state(_state_after_on(state, files, new, backup, paths))
    return DesktopSwitchResult(
        MODE_GATEWAY, bool(new), stop.was_running, stop.restarted, backup, stop.notes
    )


def _restorable(key: str, f: JsonFile) -> bool:
    """Would putting this original back leave Desktop in Claude Pro mode, without us?"""
    if key in (NORMAL, THREEP):
        return f.data.get("deploymentMode") != "3p"
    if key == META:
        return not _has_our_entry(f.data)
    return not f.exists  # profile: only a file we created


def _state_after_on(
    state: dict[str, Any] | None,
    files: dict[str, JsonFile],
    new: dict[str, bytes | None],
    backup: Path | None,
    paths: DesktopPaths,
) -> dict[str, Any]:
    if state is None or state.get("base") != str(paths.base):
        applied = files[META].data.get("appliedId")
        state = {
            "base": str(paths.base),
            "previous_applied_id": applied if applied != PROFILE_ID else None,
            "files": {},
        }
    for key, raw in new.items():
        entry = state["files"].get(key)
        if entry is None:  # first time we touch it: remember the original
            f = files[key]
            entry = {
                "existed": f.exists,
                "backup": (
                    str(backup / f.path.relative_to(paths.base)) if backup and f.exists else None
                ),
                "restorable": _restorable(key, f),
            }
        entry["written_sha256"] = _sha(raw)
        state["files"][key] = entry
    return state


def _original_bytes(entry: dict[str, Any]) -> tuple[bool, bytes | None]:
    """(ok, bytes): bytes None means "the file did not exist"."""
    if not entry.get("existed"):
        return True, None
    backup = entry.get("backup")
    if not backup:
        return False, None
    try:
        return True, Path(backup).read_bytes()
    except OSError:
        return False, None


def _restore(key: str, f: JsonFile, state: dict[str, Any] | None) -> tuple[bool, bytes | None]:
    """Byte-for-byte undo, if this file still holds exactly what `on` wrote."""
    entry = (state or {}).get("files", {}).get(key)
    if not entry or not entry.get("restorable"):
        return False, None
    if _sha(f.raw) != entry.get("written_sha256"):
        return False, None
    return _original_bytes(entry)


def _meta_off(f: JsonFile, previous: str | None) -> bytes | None:
    data = dict(f.data)
    if "entries" in data:
        data["entries"] = [e for e in _entries(data) if e.get("id") != PROFILE_ID]
    if data.get("appliedId") == PROFILE_ID:
        ids = {e.get("id") for e in data.get("entries") or []}
        if previous and previous in ids:
            data["appliedId"] = previous
        else:
            data.pop("appliedId")
    return None if data == f.data else serialize(f, data)


def _off_changes(
    files: dict[str, JsonFile], state: dict[str, Any] | None, remove_profile: bool
) -> dict[str, bytes | None]:
    new: dict[str, bytes | None] = {}
    for key in (NORMAL, THREEP):
        f = files[key]
        ok, raw = _restore(key, f, state)
        if ok:
            new[key] = raw
        elif f.exists and f.data.get("deploymentMode", "1p") != "1p":
            new[key] = _with_mode(f, "1p")
        # A missing file needs nothing: Desktop then starts in Claude Pro mode.
    meta = files[META]
    ok, raw = _restore(META, meta, state)
    if ok:
        new[META] = raw
    elif meta.exists:
        previous = (state or {}).get("previous_applied_id")
        patched = _meta_off(meta, previous)
        if patched is not None:
            new[META] = patched
    prof = files[PROFILE]
    if prof.exists:
        ok, raw = _restore(PROFILE, prof, state)
        if remove_profile or (ok and raw is None):
            new[PROFILE] = None
    # Skip writes that would not change anything.
    return {k: v for k, v in new.items() if v != files[k].raw}


def turn_off(restart: bool = False, remove_profile: bool = False) -> DesktopSwitchResult:
    """Back to Claude Pro (1p). Unregisters ours; other profiles stay. Safe when already off."""
    paths = desktop_paths()
    proc = process_controller()
    files = load_files(paths)
    state = load_state()
    if state is not None and state.get("base") != str(paths.base):
        state = None
    if not _off_changes(files, state, remove_profile):
        if state is not None:
            _clear_state()
        return DesktopSwitchResult(MODE_PRO, False, False, False, None)
    with desktop_stopped(proc, restart) as stop:
        files = load_files(paths)
        new = _off_changes(files, state, remove_profile)
        backup = None
        if new:
            backup = make_backup(paths, files, list(new))
            apply_changes(files, new)
        _clear_state()
    return DesktopSwitchResult(
        MODE_PRO, bool(new), stop.was_running, stop.restarted, backup, stop.notes
    )
