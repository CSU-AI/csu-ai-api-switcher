# csu-ai JSON contract (desktop app <-> CLI)

The desktop app (Tauri, `desktop/`) never imports Python. It runs the bundled
`csu-ai` executable with `--json` and parses stdout. This file is the contract
between the two. Change it here first, then in both sides.

## Rules

- `--json` is a global flag placed before the subcommand: `csu-ai --json status`.
- With `--json`, stdout carries exactly one JSON object (one line, UTF-8), except
  `login`, which streams NDJSON (one object per line). Nothing else on stdout.
- Human text, warnings and tracebacks go to stderr only.
- No token, refresh token or secret ever appears in JSON output.
- Exit code 0 when `ok` is true, 1 when `ok` is false, 2 for usage errors
  (argparse). The app trusts the JSON body over the exit code.
- `token` and `statusline` are unchanged and do not accept `--json`. They stay
  ahead of the argparse import (hot path for Claude Code).

## Envelope

Success:

```json
{"ok": true, "data": { ... }}
```

Failure:

```json
{"ok": false, "error": {"code": "not_signed_in", "message": "Human sentence for the UI."}}
```

Error codes (stable strings): `not_signed_in`, `not_configured` (placeholder
values), `gateway_unreachable`, `transient_path` (helper path is on a DMG,
AppImage mount, temp dir), `settings_conflict`, `login_cancelled`,
`login_failed`, `keychain_unavailable`, `internal`.

## Commands

### `csu-ai --json status`

```json
{"ok": true, "data": {
  "mode": "csu" | "personal" | "mixed",
  "settings_path": "/Users/x/.claude/settings.json",
  "signed_in": true,
  "username": "student@colostate.edu" | null,
  "token_minutes_left": 52 | null,
  "gateway": {
    "configured": true,
    "state": "ok" | "exhausted" | "no_allocation" | "no_endpoint" | "unauthorized" | "unreachable" | "error",
    "message": "Human text from gateway.fetch_budget",
    "balance_text": "$12.40 left" | null
  } | null,
  "haiku_pin": "claude-haiku-..." | null,
  "conflicts": ["ANTHROPIC_API_KEY is set in settings env ..."],
  "helper_path": "/Applications/CSU AI.app/.../csu-ai" | null,
  "version": "0.1.0"
}}
```

`gateway` is null when not signed in. `state` maps from the existing
`gateway.py` status mapping; add values only by editing this file. When
`gateway_url` is still a placeholder, `gateway` is
`{"configured": false, "state": "error", "message": "...", "balance_text": null}`.
`helper_path` is the path `on` was given (`CSU_AI_HELPER_PATH`), byte for
byte, and null unless mode is `csu`.

### `csu-ai --json on` / `csu-ai --json off`

```json
{"ok": true, "data": {
  "mode": "csu" | "personal",
  "changed": true,
  "settings_path": "...",
  "backup": "/path/to/backup" | null,
  "notes": ["..."],
  "restart_needed": true
}}
```

`on` fails with `transient_path` when the helper path is temporary.
`changed` is true only when `settings.json` actually changed, so re-running
`on` with the same helper path gives `changed: false` and
`restart_needed: false`.

### `csu-ai --json login [--device-code]`

NDJSON on stdout, one event per line:

```json
{"event": "started", "method": "browser" | "device_code"}
{"event": "device_code", "user_code": "ABCD-EFGH", "verification_uri": "https://microsoft.com/devicelogin", "message": "..."}
{"event": "done", "ok": true, "username": "student@colostate.edu"}
{"event": "done", "ok": false, "error": {"code": "login_failed", "message": "..."}}
```

`device_code` only appears with `--device-code`. The last line is always a
`done` event. The app may kill the process to cancel.

### `csu-ai --json logout`

```json
{"ok": true, "data": {"signed_out": true}}
```

### `csu-ai --json config`

```json
{"ok": true, "data": {"config_dir": "...", "values": {"gateway_url": "...", "tenant_id": "...", "client_id": "...", "scopes": ["..."]}, "placeholders": ["gateway_url"], "sources": {"gateway_url": "builtin" | "defaults" | "config.toml" | "env"}}}
```

`values` and `sources` have one entry per config key (including
`desktop_bearer_token_type`). `builtin` means no layer set the key and the
compiled-in default is used. A `config.toml` value that still holds a
`REPLACE` placeholder, or is an empty string, counts as unset there.

### `csu-ai --json prepare-uninstall`

Runs `off`, then reports. Used by the Windows uninstaller and by the app's
"Turn off and quit" / "Prepare to uninstall" action.

```json
{"ok": true, "data": {"mode": "personal", "changed": true, "notes": []}}
```

Exit 0 even when already off.

## Helper path

- `CSU_AI_HELPER_PATH`: absolute path the desktop app passes to every CLI call.
  `on` writes it into `apiKeyHelper` (`<path> token`) and `statusLine`
  (`<path> statusline`). Without it, the CLI keeps today's behaviour
  (`helper_executable()`).
- `on` refuses (`transient_path`) when the resolved path is under `/Volumes/`,
  `/tmp/.mount_`, a macOS App Translocation folder (`/AppTranslocation/`), a
  PyInstaller `_MEI` dir, or the OS temp dir. The path must be absolute.
- The path may contain spaces. `on` quotes it for the shell Claude Code uses
  (POSIX `shlex` quoting on macOS/Linux, `"..."` on Windows) and recognises
  equivalent quoting when checking mode, repointing and turning off.
- On every app start the app runs `csu-ai --json status`; when mode is `csu`
  and `helper_path` differs from the app's current path, it runs
  `csu-ai --json on` again to repoint the helper (the CLI must keep the
  original pre-CSU values in `state.json` so `off` still restores them).

## Defaults

Release builds ship `defaults.toml` next to the frozen executable (or in
`sys._MEIPASS`). Precedence, lowest first: `defaults.toml`, `config.toml`,
`CSU_AI_*` env vars. Dev builds have no defaults file and behave as today.

### `csu-ai --json desktop [--out PATH]`

Builds the Claude Desktop gateway profile (schema in README "Claude Desktop
pilot") from the effective config, writes it atomically to PATH (default:
`csu-ai-gateway-profile.json` in the user's Downloads folder, falling back to
home), and returns the import steps. Fails with `not_configured` if any
placeholder value remains. The profile holds public configuration only.

```json
{"ok": true, "data": {
  "path": "/Users/x/Downloads/csu-ai-gateway-profile.json",
  "profile": {"deploymentDisplayName": "CSU AI Gateway", "inferenceProvider": "gateway", "...": "..."},
  "steps": ["Open Claude Desktop ...", "..."],
  "docs_url": "https://claude.com/docs/third-party/claude-desktop/in-app-configuration#set-up-a-device-without-mdm",
  "desktop_installed": true | false | null
}}
```

Config keys used: `gateway_url` (base URL without `/v1`), `client_id`,
`tenant_id` (issuer `https://login.microsoftonline.com/<tenant>/v2.0`),
`scopes` (joined with spaces), and `desktop_bearer_token_type`
(default `access_token`). `desktop_installed` is a best-effort check for the
Claude Desktop app on this OS; null when unknown.
