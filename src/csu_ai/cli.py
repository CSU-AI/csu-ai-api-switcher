"""Command line entry point: `csu-ai [--json] <command>`.

`token` and `statusline` run inside Claude Code on a timer, so they are handled
before argparse is even imported and import only what they need.

`--json` (docs/cli-json-contract.md) is for the desktop app: stdout carries one
JSON object (NDJSON for `login`), everything else goes to stderr.
"""

from __future__ import annotations

import contextlib
import sys

USAGE = """\
csu-ai [--json] <command>

  login              sign in with CSU Entra (browser; --device-code if no browser)
  token              print a token for Claude Code's apiKeyHelper (used by `on`)
  on                 switch Claude Code to the CSU AI Gateway
  off                switch back to your personal Claude login
  status             show which mode is active and whether the gateway accepts you
  logout             delete the stored sign-in
  config             show the configuration (--init creates the config file)
  desktop status     show whether Claude Desktop uses Claude Pro or the CSU AI Gateway
  desktop on|off     switch Claude Desktop to the gateway / back to Claude Pro
                     (--restart quits and reopens Claude Desktop if it is running)
  desktop export     write the profile for manual import and show the steps
  prepare-uninstall  turn CSU mode off (Claude Code and Claude Desktop) before removal

  --json             machine-readable output for the desktop app (not for token/statusline)
"""


def _fail(message: str) -> int:
    print(f"csu-ai: {message}", file=sys.stderr)
    return 1


def _utf8_stdout() -> None:
    """Status text uses '·'. Make sure Windows code pages cannot choke on it."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")


# --------------------------------------------------------------------------
# Hot paths (no argparse, no api module)
# --------------------------------------------------------------------------


def cmd_token() -> int:
    """Print the token and nothing else. Errors go to stderr with a nonzero exit."""
    from csu_ai import auth
    from csu_ai.config import load_config

    info = auth.get_token(load_config())
    sys.stdout.write(info.token + "\n")
    return 0


def cmd_statusline() -> int:
    from csu_ai import statusline
    from csu_ai.config import load_config

    text = statusline.run(load_config())
    if text:
        sys.stdout.write(text + "\n")
    return 0


# --------------------------------------------------------------------------
# Human output
# --------------------------------------------------------------------------


def cmd_login(args) -> int:
    from csu_ai import api

    if args.allow_plaintext_cache:
        # Said before sign-in starts, as before the refactor.
        from csu_ai.config import set_config_value

        set_config_value("allow_plaintext_cache", True)
        print("Plaintext sign-in cache enabled (allow_plaintext_cache = true in config).")
    result = api.login(device_code=args.device_code)
    who = f" as {result.username}" if result.username else ""
    print(f"Signed in{who}. Next: csu-ai on")
    return 0


def cmd_logout() -> int:
    from csu_ai import api

    result = api.logout()
    print("Signed out." if result.removed else "You were not signed in.")
    return 0


def cmd_on() -> int:
    from csu_ai import api

    result = api.on()
    print(f"CSU AI Gateway is ON in {result.settings_path}")
    if result.backup:
        print(f"Backup of the previous file: {result.backup}")
    for note in result.notes:
        print(f"WARNING: {note}")
    print("Not signed in yet? Run: csu-ai login")
    print("Restart any running Claude Code sessions, then run `csu-ai status`.")
    return 0


def _print_off(result) -> None:
    if result.changed:
        print("CSU AI Gateway is OFF. Claude Code will use your personal login again.")
        if result.backup:
            print(f"Backup of the previous file: {result.backup}")
    for note in result.notes:
        print(note)


def cmd_off() -> int:
    from csu_ai import api

    _print_off(api.off())
    return 0


def cmd_prepare_uninstall(args) -> int:
    from csu_ai import api

    result = api.prepare_uninstall(restart=args.restart)
    if result.changed:
        print("CSU AI Gateway is OFF. Claude Code will use your personal login again.")
    for note in result.notes:
        print(note)
    if result.desktop_changed:
        print("Claude Desktop is back on Claude Pro and the CSU profile is removed.")
    if not result.changed and not result.desktop_changed:
        print("CSU AI Gateway is off. Nothing else to do before uninstalling.")
    return 0


def cmd_status() -> int:
    from csu_ai import api
    from csu_ai import claude_settings as cs

    result = api.status()
    labels = {
        cs.MODE_CSU: "CSU AI Gateway (csu-ai on)",
        cs.MODE_PERSONAL: "Personal (csu-ai is off)",
        cs.MODE_MIXED: "Mixed: only part of the CSU setup is in place. Run `csu-ai on` again.",
    }
    print(f"Mode:      {labels[result.mode]}")
    print(f"Settings:  {result.settings_path}")
    if not result.signed_in:
        print(f"Signed in: no ({result.sign_in_error})")
    else:
        who = f" as {result.username}" if result.username else ""
        print(f"Signed in: yes{who}; token valid for about {result.token_minutes_left} min")
        if result.gateway is not None:
            print(f"Gateway:   {result.gateway.message}")
        if result.haiku_repinned:
            print(f"Haiku:     pinned to {result.haiku_repinned}. Restart Claude Code to use it.")
    for note in result.conflicts:
        print(f"WARNING:   {note}")
    return 0


def cmd_config(args) -> int:
    from csu_ai import api

    if args.init:
        print(f"Wrote {api.write_config_template()}")
        return 0
    result = api.config()
    state = "found" if result.file_exists else "not created; run: csu-ai config --init"
    print(f"Config file: {result.config_file} ({state})")
    for key, value in result.values.items():
        print(f"  {key} = {value}")
    if result.placeholders:
        print(f"Still placeholders: {', '.join(result.placeholders)}")
    return 0


DESKTOP_MODE_LABELS = {
    "pro": "Claude Pro (your Anthropic sign-in)",
    "gateway": "CSU AI Gateway",
    "other": "another third-party profile",
    "unknown": "unknown",
}


def cmd_desktop(args) -> int:
    from csu_ai import api

    action = args.desktop_command or "status"
    if action == "export":
        result = api.desktop_export(out=args.out)
        print(f"Wrote the Claude Desktop profile to {result.path}")
        if result.desktop_installed is False:
            print("Claude Desktop does not seem to be installed here. Install it first.")
        print("\nTo import it:")
        for number, step in enumerate(result.steps, 1):
            print(f"  {number}. {step}")
        print(f"\nAnthropic's instructions: {result.docs_url}")
        return 0
    if action == "status":
        s = api.desktop_status()
        print(f"Claude Desktop: {DESKTOP_MODE_LABELS[s.mode]}")
        if s.installed is False:
            print("Installed:      no")
        if s.running is not None:
            print(f"Running:        {'yes' if s.running else 'no'}")
        if s.message:
            print(s.message)
        return 0
    switch = api.desktop_on if action == "on" else api.desktop_off
    result = switch(restart=args.restart)
    target = DESKTOP_MODE_LABELS[result.mode]
    if not result.changed:
        print(f"Claude Desktop already uses {target}.")
    else:
        print(f"Claude Desktop now uses {target}.")
        if result.backup_dir:
            print(f"Backup of the previous files: {result.backup_dir}")
        if result.restarted:
            print("Claude Desktop was restarted.")
        elif not result.was_running:
            print("Open Claude Desktop to use it.")
    for note in result.notes:
        print(note)
    return 0


# --------------------------------------------------------------------------
# JSON output
# --------------------------------------------------------------------------


class _JsonOut:
    """Owns the real stdout while a --json command runs.

    Anything else that writes to stdout (a library print, a browser launcher
    child process that inherits fd 1) is sent to stderr instead, so stdout holds
    only our JSON lines.
    """

    def __init__(self):
        self._sink = None
        self._saved_fd: int | None = None
        self._redirect = None

    def __enter__(self):
        import os

        sys.stdout.flush()
        try:
            fd = sys.stdout.fileno()
        except (AttributeError, OSError, ValueError):
            fd = None  # in-process test capture: Python-level redirect only
        if fd is not None:
            self._saved_fd = os.dup(fd)
            self._sink = os.fdopen(os.dup(fd), "w", encoding="utf-8", newline="\n")
            sys.stderr.flush()
            os.dup2(sys.stderr.fileno(), fd)
        else:
            self._sink = sys.stdout
        self._redirect = contextlib.redirect_stdout(sys.stderr)
        self._redirect.__enter__()
        return self

    def emit(self, obj: dict) -> None:
        import json

        self._sink.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._sink.flush()

    def __exit__(self, *exc):
        import os

        self._redirect.__exit__(*exc)
        if self._saved_fd is not None:
            sys.stdout.flush()
            os.dup2(self._saved_fd, sys.stdout.fileno())
            os.close(self._saved_fd)
            self._sink.close()
        return False


def _error_obj(exc: BaseException, cancelled_code: str = "internal") -> dict:
    from csu_ai.errors import INTERNAL, CsuAiError

    if isinstance(exc, CsuAiError):
        return {"code": exc.code, "message": str(exc)}
    if isinstance(exc, KeyboardInterrupt):
        return {"code": cancelled_code, "message": "Interrupted."}
    # The type only: the message of an unexpected error could carry anything.
    return {"code": INTERNAL, "message": f"Unexpected error ({type(exc).__name__})."}


def _json_login(out: _JsonOut, args) -> int:
    from csu_ai import api
    from csu_ai.errors import LOGIN_CANCELLED

    def on_device_code(user_code: str, verification_uri: str, message: str) -> None:
        out.emit(
            {
                "event": "device_code",
                "user_code": user_code,
                "verification_uri": verification_uri,
                "message": message,
            }
        )

    out.emit({"event": "started", "method": "device_code" if args.device_code else "browser"})
    try:
        result = api.login(
            device_code=args.device_code,
            allow_plaintext_cache=args.allow_plaintext_cache,
            on_device_code=on_device_code,
        )
    except (Exception, KeyboardInterrupt) as exc:
        out.emit({"event": "done", "ok": False, "error": _error_obj(exc, LOGIN_CANCELLED)})
        return 1
    out.emit({"event": "done", "ok": True, "username": result.username})
    return 0


def _json_command(args):
    """Run one non-login command for --json and return its data object."""
    from csu_ai import api

    if args.command == "status":
        return api.status(scan_cwd=False).to_dict()
    if args.command == "on":
        return api.on(scan_cwd=False).to_dict()
    if args.command == "off":
        return api.off().to_dict()
    if args.command == "prepare-uninstall":
        return api.prepare_uninstall(restart=args.restart).to_dict()
    if args.command == "logout":
        return api.logout().to_dict()
    if args.command == "config":
        if args.init:
            api.write_config_template()
        return api.config().to_dict()
    if args.command == "desktop":
        action = args.desktop_command or "status"
        if action == "export":
            return api.desktop_export(out=args.out).to_dict()
        if action == "status":
            return api.desktop_status().to_full_dict()
        if action == "on":
            return api.desktop_on(restart=args.restart).to_dict()
        return api.desktop_off(restart=args.restart).to_dict()
    raise AssertionError(args.command)


def run_json(args) -> int:
    with _JsonOut() as out:
        if args.command == "login":
            return _json_login(out, args)
        try:
            data = _json_command(args)
        except (Exception, KeyboardInterrupt) as exc:
            out.emit({"ok": False, "error": _error_obj(exc)})
            return 1
        out.emit({"ok": True, "data": data})
        return 0


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def _parser():
    import argparse

    parser = argparse.ArgumentParser(prog="csu-ai", usage=USAGE, add_help=True)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)
    login = sub.add_parser("login", help="sign in")
    login.add_argument("--device-code", action="store_true", help="use device code sign-in")
    login.add_argument(
        "--allow-plaintext-cache",
        action="store_true",
        help="store the sign-in in a private file if the OS credential store is unavailable",
    )
    for name in ("token", "on", "off", "status", "logout"):
        sub.add_parser(name)
    restart_help = "quit Claude Desktop first if it is running, and reopen it after"
    uninstall = sub.add_parser("prepare-uninstall")
    uninstall.add_argument("--restart", action="store_true", help=restart_help)
    config = sub.add_parser("config")
    config.add_argument("--init", action="store_true", help="create config.toml")
    desktop = sub.add_parser("desktop", help="Claude Desktop: Claude Pro or the CSU AI Gateway")
    dsub = desktop.add_subparsers(dest="desktop_command")
    dsub.add_parser("status", help="which mode Claude Desktop uses")
    for name, text in (("on", "use the CSU AI Gateway"), ("off", "use Claude Pro")):
        p = dsub.add_parser(name, help=text)
        p.add_argument("--restart", action="store_true", help=restart_help)
    export = dsub.add_parser("export", help="write the profile for manual import")
    export.add_argument("--out", metavar="PATH", help="where to write the profile JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    _utf8_stdout()
    from csu_ai.errors import CsuAiError

    command = argv[0] if argv else ""
    try:
        # Hot paths first: no argparse import.
        if command == "token" and len(argv) == 1:
            return cmd_token()
        if command == "statusline":
            return cmd_statusline()

        parser = _parser()
        args = parser.parse_args(argv)
        if args.json:
            if args.command == "token":
                parser.error("token does not take --json")
            return run_json(args)

        handlers = {
            "login": lambda: cmd_login(args),
            "token": cmd_token,
            "on": cmd_on,
            "off": cmd_off,
            "status": cmd_status,
            "logout": cmd_logout,
            "config": lambda: cmd_config(args),
            "desktop": lambda: cmd_desktop(args),
            "prepare-uninstall": lambda: cmd_prepare_uninstall(args),
        }
        return handlers[args.command]()
    except CsuAiError as exc:
        return _fail(str(exc))
    except KeyboardInterrupt:
        return _fail("interrupted")
    except Exception as exc:
        # Print the type only: the message of an unexpected error could carry anything.
        return _fail(f"unexpected error ({type(exc).__name__}). Run `csu-ai status` for details.")


if __name__ == "__main__":
    sys.exit(main())
