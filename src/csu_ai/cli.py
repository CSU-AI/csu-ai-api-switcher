"""Command line entry point: `csu-ai <command>`.

`token` and `statusline` run inside Claude Code on a timer, so they are handled
before argparse is even imported and import only what they need.
"""

from __future__ import annotations

import contextlib
import sys

USAGE = """\
usage: csu-ai <command>

  login      sign in with CSU Entra (browser; --device-code if no browser)
  token      print a token for Claude Code's apiKeyHelper (used by `on`)
  on         switch Claude Code to the CSU AI Gateway
  off        switch back to your personal Claude login
  status     show which mode is active and whether the gateway accepts you
  logout     delete the stored sign-in
  config     show the configuration (--init creates the config file)
"""


def _fail(message: str) -> int:
    print(f"csu-ai: {message}", file=sys.stderr)
    return 1


def _utf8_stdout() -> None:
    """Status text uses '·'. Make sure Windows code pages cannot choke on it."""
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")


def _forget_balance() -> None:
    """Drop the cached balance so the status line re-checks right after a mode change."""
    from csu_ai.config import balance_cache_file

    balance_cache_file().unlink(missing_ok=True)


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


def cmd_login(args) -> int:
    from csu_ai import auth
    from csu_ai.config import load_config, set_config_value

    if args.allow_plaintext_cache:
        set_config_value("allow_plaintext_cache", True)
        print("Plaintext sign-in cache enabled (allow_plaintext_cache = true in config).")
    cfg = load_config()
    info = auth.login(cfg, device_code=args.device_code)
    _forget_balance()
    who = f" as {info.username}" if info.username else ""
    print(f"Signed in{who}. Next: csu-ai on")
    return 0


def cmd_logout() -> int:
    from csu_ai import auth
    from csu_ai.config import load_config

    removed = auth.logout(load_config())
    _forget_balance()
    print("Signed out." if removed else "You were not signed in.")
    return 0


def _gateway_haiku(cfg) -> str | None:
    """The gateway's current Haiku model, or None (use the configured name). Never raises.

    Uses only the stored sign-in (get_token never opens a browser). Not called from `token`.
    """
    from csu_ai import auth, gateway

    try:
        info = auth.get_token(cfg)
    except Exception:  # not signed in, or credential store trouble: fall back to the config
        return None
    return gateway.fetch_haiku_model(cfg.gateway_url, info.token)


def cmd_on() -> int:
    from csu_ai import claude_settings as cs
    from csu_ai.config import claude_settings_path, load_config

    cfg = load_config()
    cfg.require_real_values("gateway_url")
    path = claude_settings_path()
    report = cs.turn_on(cfg, path, haiku_model=_gateway_haiku(cfg))
    _forget_balance()
    print(f"CSU AI Gateway is ON in {path}")
    if report.backup:
        print(f"Backup of the previous file: {report.backup}")
    for note in report.notes:
        print(f"WARNING: {note}")
    print("Not signed in yet? Run: csu-ai login")
    print("Restart any running Claude Code sessions, then run `csu-ai status`.")
    return 0


def cmd_off() -> int:
    from csu_ai import claude_settings as cs

    report = cs.turn_off()
    _forget_balance()
    if report.changed:
        print("CSU AI Gateway is OFF. Claude Code will use your personal login again.")
        if report.backup:
            print(f"Backup of the previous file: {report.backup}")
    for note in report.notes:
        print(note)
    return 0


def cmd_status() -> int:
    from csu_ai import auth, gateway
    from csu_ai import claude_settings as cs
    from csu_ai.config import claude_settings_path, load_config
    from csu_ai.errors import CsuAiError

    cfg = load_config()
    path = claude_settings_path()
    mode = cs.detect_mode(path)
    labels = {
        cs.MODE_CSU: "CSU AI Gateway (csu-ai on)",
        cs.MODE_PERSONAL: "Personal (csu-ai is off)",
        cs.MODE_MIXED: "Mixed: only part of the CSU setup is in place. Run `csu-ai on` again.",
    }
    print(f"Mode:      {labels[mode]}")
    print(f"Settings:  {path}")

    info = None
    try:
        info = auth.get_token(cfg)
    except CsuAiError as exc:
        print(f"Signed in: no ({exc})")
    if info is not None:
        who = f" as {info.username}" if info.username else ""
        minutes = max(0, int(info.seconds_left() // 60))
        print(f"Signed in: yes{who}; token valid for about {minutes} min")
        if cfg.placeholder_keys() and "gateway_url" in cfg.placeholder_keys():
            print("Gateway:   not configured (gateway_url is a placeholder)")
        else:
            result = gateway.fetch_budget(cfg.effective_budget_url, info.token, timeout=5)
            print(f"Gateway:   {result.message}")
            if mode == cs.MODE_CSU:
                haiku = gateway.fetch_haiku_model(cfg.gateway_url, info.token, timeout=5)
                # On a failed or empty lookup keep the current pin: a transient
                # outage must not reset a good gateway Haiku to the config name.
                new_pin = cs.refresh_haiku_pin(path, haiku) if haiku else None
                if new_pin:
                    print(f"Haiku:     pinned to {new_pin}. Restart Claude Code to use it.")

    for note in cs.find_conflicts(_user_settings(path)):
        print(f"WARNING:   {note}")
    return 0


def _user_settings(path) -> dict:
    from csu_ai import claude_settings as cs
    from csu_ai.errors import CsuAiError

    try:
        return cs.read_settings(path).data
    except CsuAiError:
        return {}


def cmd_config(args) -> int:
    from dataclasses import asdict

    from csu_ai.config import config_file, load_config, write_template

    if args.init:
        print(f"Wrote {write_template()}")
        return 0
    cfg = load_config()
    path = config_file()
    state = "found" if path.exists() else "not created; run: csu-ai config --init"
    print(f"Config file: {path} ({state})")
    for key, value in asdict(cfg).items():
        print(f"  {key} = {value}")
    missing = cfg.placeholder_keys()
    if missing:
        print(f"Still placeholders: {', '.join(missing)}")
    return 0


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

        import argparse

        parser = argparse.ArgumentParser(prog="csu-ai", usage=USAGE, add_help=True)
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
        config = sub.add_parser("config")
        config.add_argument("--init", action="store_true", help="create config.toml")
        args = parser.parse_args(argv)

        handlers = {
            "login": lambda: cmd_login(args),
            "token": cmd_token,
            "on": cmd_on,
            "off": cmd_off,
            "status": cmd_status,
            "logout": cmd_logout,
            "config": lambda: cmd_config(args),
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
