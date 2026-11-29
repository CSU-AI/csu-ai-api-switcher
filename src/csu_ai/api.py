"""Structured commands for the CLI and the desktop app.

Each function does one command's work and returns a dataclass whose to_dict()
is the `data` object of docs/cli-json-contract.md. Nothing here prints or
exits. Expected failures raise CsuAiError with a stable `code`.

Not imported by the `token` / `statusline` hot paths.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from csu_ai import claude_settings as cs
from csu_ai.errors import CsuAiError


def version() -> str:
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as dist_version

    try:
        return dist_version("csu-ai")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def _forget_balance() -> None:
    """Drop the cached balance so the status line re-checks right after a change."""
    from csu_ai.config import balance_cache_file

    balance_cache_file().unlink(missing_ok=True)


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------


@dataclass
class GatewayInfo:
    configured: bool
    state: str
    message: str
    balance_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StatusResult:
    mode: str
    settings_path: Path
    signed_in: bool
    username: str | None
    token_minutes_left: int | None
    gateway: GatewayInfo | None
    haiku_pin: str | None
    conflicts: list[str]
    helper_path: str | None
    version: str
    claude_desktop: Any = None  # claude_desktop.DesktopStatus
    # For human output only; not part of the JSON contract.
    sign_in_error: str | None = None
    haiku_repinned: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "settings_path": str(self.settings_path),
            "signed_in": self.signed_in,
            "username": self.username,
            "token_minutes_left": self.token_minutes_left,
            "gateway": self.gateway.to_dict() if self.gateway else None,
            "haiku_pin": self.haiku_pin,
            "conflicts": list(self.conflicts),
            "helper_path": self.helper_path,
            "claude_desktop": self.claude_desktop.to_dict() if self.claude_desktop else None,
            "version": self.version,
        }


def _user_settings(path: Path) -> dict:
    try:
        return cs.read_settings(path).data
    except CsuAiError:
        return {}


def _current_haiku_pin(path: Path, mode: str) -> str | None:
    if mode != cs.MODE_CSU:
        return None
    value = cs._get(_user_settings(path), cs.HAIKU_MODEL)
    return value if isinstance(value, str) and value else None


def status(project_dir: Path | None = None, scan_cwd: bool = True) -> StatusResult:
    """Mode, sign-in, gateway answer and conflicts. May move the Haiku pin (as before)."""
    from csu_ai import auth, gateway
    from csu_ai import claude_desktop as cd
    from csu_ai.config import claude_settings_path, load_config

    cfg = load_config()
    path = claude_settings_path()
    mode = cs.detect_mode(path)
    desktop_status = cd.status()  # never raises

    info = None
    sign_in_error = None
    try:
        info = auth.get_token(cfg)
    except CsuAiError as exc:
        sign_in_error = str(exc)
    except Exception as exc:  # status must still report mode and conflicts
        sign_in_error = f"could not check the sign-in ({type(exc).__name__})"

    gateway_info = None
    repinned = None
    if info is not None:
        if "gateway_url" in cfg.placeholder_keys():
            gateway_info = GatewayInfo(
                configured=False,
                state=gateway.ERROR,
                message="not configured (gateway_url is a placeholder)",
            )
        else:
            result = gateway.fetch_budget(cfg.effective_budget_url, info.token, timeout=5)
            balance_text = None
            if result.state == gateway.OK and result.balance_usd is not None:
                balance_text = f"${result.balance_usd:,.2f} left"
            gateway_info = GatewayInfo(True, result.state, result.message, balance_text)
            if mode == cs.MODE_CSU:
                haiku = gateway.fetch_haiku_model(cfg.gateway_url, info.token, timeout=5)
                # On a failed or empty lookup keep the current pin: a transient
                # outage must not reset a good gateway Haiku to the config name.
                repinned = cs.refresh_haiku_pin(path, haiku) if haiku else None

    return StatusResult(
        mode=mode,
        settings_path=path,
        signed_in=info is not None,
        username=(info.username or None) if info else None,
        token_minutes_left=max(0, int(info.seconds_left() // 60)) if info else None,
        gateway=gateway_info,
        haiku_pin=_current_haiku_pin(path, mode),
        conflicts=cs.find_conflicts(_user_settings(path), project_dir, scan_cwd=scan_cwd),
        helper_path=cs.helper_path(path),
        version=version(),
        claude_desktop=desktop_status,
        sign_in_error=sign_in_error,
        haiku_repinned=repinned,
    )


# --------------------------------------------------------------------------
# on / off / prepare-uninstall
# --------------------------------------------------------------------------


@dataclass
class SwitchResult:
    mode: str
    changed: bool
    settings_path: Path
    backup: Path | None
    notes: list[str] = field(default_factory=list)

    @property
    def restart_needed(self) -> bool:
        return self.changed

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "changed": self.changed,
            "settings_path": str(self.settings_path),
            "backup": str(self.backup) if self.backup else None,
            "notes": list(self.notes),
            "restart_needed": self.restart_needed,
        }


def _gateway_haiku(cfg) -> str | None:
    """The gateway's current Haiku model, or None (use the configured name). Never raises.

    Uses only the stored sign-in (get_token never opens a browser).
    """
    from csu_ai import auth, gateway

    try:
        info = auth.get_token(cfg)
    except Exception:  # not signed in, or credential store trouble: fall back to the config
        return None
    return gateway.fetch_haiku_model(cfg.gateway_url, info.token)


def on(scan_cwd: bool = True) -> SwitchResult:
    """Switch Claude Code to the gateway. Re-running it repoints the helper path."""
    from csu_ai.config import claude_settings_path, load_config

    cfg = load_config()
    cfg.require_real_values("gateway_url")
    path = claude_settings_path()
    cs.check_helper_path(cs.helper_executable())  # before any network call
    report = cs.turn_on(cfg, path, haiku_model=_gateway_haiku(cfg), scan_cwd=scan_cwd)
    _forget_balance()
    return SwitchResult(
        mode=cs.detect_mode(path),
        changed=report.settings_changed,
        settings_path=path,
        backup=report.backup,
        notes=list(report.notes),
    )


def off() -> SwitchResult:
    """Switch back to the personal login. Safe to run when already off."""
    from csu_ai.config import claude_settings_path

    state = cs.load_state()
    path = Path(state["settings_path"]) if state else claude_settings_path()
    report = cs.turn_off()
    _forget_balance()
    return SwitchResult(
        mode=cs.detect_mode(path),
        changed=report.settings_changed,
        settings_path=path,
        backup=report.backup,
        notes=list(report.notes),
    )


@dataclass
class PrepareUninstallResult:
    mode: str
    changed: bool
    notes: list[str] = field(default_factory=list)
    desktop_mode: str | None = None
    desktop_changed: bool = False
    desktop_skipped: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "changed": self.changed,
            "notes": list(self.notes),
            "claude_desktop": {
                "mode": self.desktop_mode,
                "changed": self.desktop_changed,
                "skipped": self.desktop_skipped,
            },
        }


def prepare_uninstall(restart: bool = False) -> PrepareUninstallResult:
    """Run `off` for Claude Code and Claude Desktop before the app goes away.

    Succeeds when already off. The Desktop part never fails the command: if it
    cannot run (Desktop open, unknown file shape) it is skipped with a note.
    """
    from csu_ai import claude_desktop as cd
    from csu_ai.errors import INTERNAL

    result = off()
    out = PrepareUninstallResult(mode=result.mode, changed=result.changed, notes=result.notes)
    try:
        desk = cd.turn_off(restart=restart, remove_profile=True)
    except CsuAiError as exc:
        out.desktop_skipped = exc.code
        out.desktop_mode = cd.status().mode
        out.notes.append(f"Claude Desktop was not switched back: {exc}")
    except Exception as exc:
        out.desktop_skipped = INTERNAL
        out.notes.append(f"Claude Desktop was not switched back ({type(exc).__name__}).")
    else:
        out.desktop_mode = desk.mode
        out.desktop_changed = desk.changed
        out.notes.extend(desk.notes)
    return out


# --------------------------------------------------------------------------
# login / logout
# --------------------------------------------------------------------------


@dataclass
class LoginResult:
    username: str | None
    plaintext_cache_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"username": self.username}


def login(
    device_code: bool = False,
    allow_plaintext_cache: bool = False,
    on_device_code=None,
) -> LoginResult:
    """Interactive sign-in. on_device_code(user_code, verification_uri, message) if given."""
    from csu_ai import auth
    from csu_ai.config import load_config, set_config_value

    if allow_plaintext_cache:
        set_config_value("allow_plaintext_cache", True)
    cfg = load_config()
    info = auth.login(cfg, device_code=device_code, on_device_code=on_device_code)
    _forget_balance()
    return LoginResult(info.username or None, plaintext_cache_enabled=allow_plaintext_cache)


@dataclass
class LogoutResult:
    removed: int

    @property
    def signed_out(self) -> bool:
        return True  # after logout there is no stored sign-in, whether or not there was one

    def to_dict(self) -> dict[str, Any]:
        return {"signed_out": self.signed_out}


def logout() -> LogoutResult:
    from csu_ai import auth
    from csu_ai.config import load_config

    removed = auth.logout(load_config())
    _forget_balance()
    return LogoutResult(removed)


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------


@dataclass
class ConfigResult:
    config_dir: Path
    config_file: Path
    file_exists: bool
    values: dict[str, Any]
    placeholders: list[str]
    sources: dict[str, str]
    wrote: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_dir": str(self.config_dir),
            "values": dict(self.values),
            "placeholders": list(self.placeholders),
            "sources": dict(self.sources),
        }


def write_config_template() -> Path:
    from csu_ai.config import write_template

    return write_template()


def config() -> ConfigResult:
    from csu_ai.config import config_dir, config_file, load_config_with_sources

    cfg, sources = load_config_with_sources()
    path = config_file()
    return ConfigResult(
        config_dir=config_dir(),
        config_file=path,
        file_exists=path.exists(),
        values=asdict(cfg),
        placeholders=cfg.placeholder_keys(),
        sources=sources,
    )


# --------------------------------------------------------------------------
# desktop (Claude Desktop: switch and manual profile export)
# --------------------------------------------------------------------------


@dataclass
class DesktopResult:
    path: Path
    profile: dict[str, Any]
    steps: list[str]
    docs_url: str
    desktop_installed: bool | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "profile": self.profile,
            "steps": list(self.steps),
            "docs_url": self.docs_url,
            "desktop_installed": self.desktop_installed,
        }


def desktop_export(out: str | Path | None = None) -> DesktopResult:
    """Write the Claude Desktop gateway profile and return the import steps."""
    from csu_ai import desktop as dk
    from csu_ai.config import load_config

    profile = dk.build_profile(load_config())  # refuses placeholders before writing
    target = Path(out) if out else dk.default_profile_path()
    path = dk.write_profile(profile, target)
    return DesktopResult(
        path=path,
        profile=profile,
        steps=list(dk.STEPS),
        docs_url=dk.DOCS_URL,
        desktop_installed=dk.desktop_installed(),
    )


def desktop_status():
    from csu_ai import claude_desktop as cd

    return cd.status()


def desktop_on(restart: bool = False):
    """Switch Claude Desktop to the gateway (writes and applies our profile)."""
    from csu_ai import claude_desktop as cd
    from csu_ai import desktop as dk
    from csu_ai.config import load_config

    profile = dk.build_profile(load_config())  # refuses placeholders before anything else
    return cd.turn_on(profile, restart=restart)


def desktop_off(restart: bool = False):
    """Switch Claude Desktop back to Claude Pro."""
    from csu_ai import claude_desktop as cd

    return cd.turn_off(restart=restart)
