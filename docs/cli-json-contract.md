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
`login_failed`, `keychain_unavailable`, `desktop_format_unknown` (a Claude
Desktop file exists in a shape we do not understand; nothing was written),
`desktop_running` (Claude Desktop is running and `--restart` was not given,
or it did not quit in time; nothing was written), `desktop_not_installed`,
`internal`.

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
  "claude_desktop": {
    "installed": true | false | null,
    "version": "1.2.3" | null,
    "running": true | false | null,
    "mode": "pro" | "gateway" | "other" | "unknown",
    "our_profile_applied": true | false,
    "message": "Human text when mode is unknown" | null
  },
  "version": "0.1.0"
}}
```

`claude_desktop.version` is the installed Claude Desktop version, best effort
(macOS `CFBundleShortVersionString` of Claude.app; Windows the newest
`%LOCALAPPDATA%\AnthropicClaude\app-<version>` folder; null elsewhere or when
unknown). It is shown only; nothing is enforced. Students must run the latest
Claude Desktop.
`claude_desktop` never makes `status` fail: read errors give `mode: "unknown"`
with a `message`. See "Claude Desktop switch" below for how `mode` is decided.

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

### `csu-ai --json prepare-uninstall [--restart]`

Runs `off` for Claude Code, then `desktop off` for Claude Desktop and deletes
our Desktop profile file (only the file at our fixed profile id). Used by the
Windows uninstaller and by the app's "Turn off and quit" / "Prepare to
uninstall" action.

```json
{"ok": true, "data": {"mode": "personal", "changed": true, "notes": [],
  "claude_desktop": {"mode": "pro", "changed": true, "skipped": null}}}
```

Exit 0 even when already off. The Desktop part never fails the command:
when Claude Desktop is running and `--restart` was not given, or a file has an
unknown shape, it is skipped and `skipped` holds the error code
(`desktop_running`, `desktop_format_unknown`, ...) with a line in `notes`. The
uninstaller never passes `--restart`.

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

### `csu-ai --json desktop export [--out PATH]`

Builds the Claude Desktop gateway profile (schema in README "Claude Desktop")
from the effective config, writes it atomically to PATH (default:
`csu-ai-gateway-profile.json` in the user's Downloads folder, falling back to
home), and returns the manual import steps. This is the fallback when the
switch below refuses. Fails with `not_configured` if any placeholder value
remains. The profile holds public configuration only. (The unreleased bare
`desktop --out PATH` form is gone.)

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
`scopes` (joined with spaces), `desktop_bearer_token_type`
(default `access_token`), `desktop_credential_kind` (default `external-idp`;
`interactive` still accepted), and the banner keys
below. `desktop_installed` is a best-effort check for the Claude Desktop app
on this OS; null when unknown.

The profile carries Claude Desktop's documented `banner` key
(https://claude.com/docs/third-party/claude-desktop/configuration#banner)
while `desktop_banner_enabled` is true (default):
`{"enabled": true, "text": <desktop_banner_text>, "backgroundColor":
<desktop_banner_color>, "textColor": "#FFFFFF"}`, plus `"linkUrl"` only when
`desktop_banner_link` is set. `deploymentDisplaySubtitle` is added only when
`desktop_display_subtitle` is set. Invalid values give `not_configured`:
banner text must be one line, 1-200 characters after trimming; the colour
`#RRGGBB`; the link `https://` with a host and no user name or password; the
subtitle one line, 1-60 characters. The banner lives only in our profile, so
it shows in gateway mode and is gone in Claude Pro mode.

### `csu-ai --json desktop status`

The `claude_desktop` object from `status`, plus where the files are:

```json
{"ok": true, "data": {
  "installed": true, "version": "1.2.3", "running": false, "mode": "pro", "our_profile_applied": false,
  "message": null,
  "config_dir": "/Users/x/Library/Application Support",
  "profile_id": "c5a1d5e0-6a7e-4c3b-9f1e-0c5a1ca7e9a1"
}}
```

### `csu-ai --json desktop on [--restart]` / `csu-ai --json desktop off [--restart]`

`on` switches Claude Desktop to the CSU AI Gateway; `off` switches it back to
Claude Pro (Anthropic sign-in).

```json
{"ok": true, "data": {
  "mode": "gateway" | "pro",
  "changed": true,
  "was_running": true,
  "restarted": true,
  "backup_dir": "/Users/x/Library/Application Support/csu-ai/claude-desktop-backups/20261128T101500" | null,
  "notes": ["..."]
}}
```

- Claude Desktop must not be running while its files change (it rewrites
  them on quit). Without `--restart`, a running Desktop gives
  `desktop_running` and nothing is written. With `--restart` the CLI quits it
  gracefully (macOS: AppleScript `quit` to bundle id
  `com.anthropic.claudefordesktop`, falling back to SIGTERM to the main
  process; Windows: `taskkill /PID` for `claude.exe` processes whose path is a Claude
  Desktop install (never the Claude Code CLI's `claude.exe`), then `/F /T` after
  the timeout;
  Linux: SIGTERM), waits up to 20 s, writes, and relaunches it. If it does not
  exit in time the command fails with `desktop_running` and nothing is
  written. Desktop is relaunched only if it was running before.
- `changed` is false when the files already say what we would write.
- `restarted` is true when Desktop was quit and relaunched. When relaunch
  fails, `restarted` is false and `notes` says to open Claude Desktop by hand.
- Fails with `desktop_not_installed` when Claude Desktop is known not to be
  installed, `desktop_format_unknown` when a file does not parse or has an
  unexpected shape, `not_configured` (on only) for placeholder config.

## Claude Desktop switch

Files, under the base dir (macOS `~/Library/Application Support`, Windows
`%LOCALAPPDATA%`, Linux `$XDG_CONFIG_HOME` if absolute, else `~/.config`;
`CSU_AI_CLAUDE_DESKTOP_DIR` overrides the base dir, used by tests):

| File | What `on` does | What `off` does |
|---|---|---|
| `Claude/claude_desktop_config.json` | set `deploymentMode` to `"3p"` | set `deploymentMode` to `"1p"` |
| `Claude-3p/claude_desktop_config.json` | set `deploymentMode` to `"3p"` | set `deploymentMode` to `"1p"` |
| `Claude-3p/configLibrary/<profile_id>.json` | write our keys fresh from the current config (the export profile plus `inferenceGatewayOidc.appendOfflineAccess: true`, which Desktop's own Import adds); our keys that the config no longer produces (e.g. a removed banner link or subtitle) are dropped; keys Desktop or the student added stay | leave the file (unregistered, Desktop ignores it); delete it if it was ours alone and unchanged |
| `Claude-3p/configLibrary/_meta.json` | add `{"id": <profile_id>, "name": "CSU AI Gateway"}` to `entries` (or rename ours in place); set `appliedId` to ours | remove our entry; restore the `appliedId` that was there before `on` if that entry still exists, else drop `appliedId` |

Every other key and every other entry is kept in place. Our profile id is
fixed (`c5a1d5e0-6a7e-4c3b-9f1e-0c5a1ca7e9a1`), distinct from cc-switch's.

- Before each write, every file about to change is copied into
  `<csu-ai config dir>/claude-desktop-backups/<timestamp>/` (mode 0600; the
  normal Desktop config can hold MCP server secrets). The last 10 are kept.
- Writes are atomic (temp file in the same folder, then rename), keep the
  file's mode bits, indentation and trailing-newline style (Desktop writes
  2-space indent and no trailing newline). If a later write fails, files
  already written are put back.
- Refused with `desktop_format_unknown`, nothing written: a file that is not
  valid UTF-8 JSON, a top-level value that is not an object, `entries` not a
  list or holding non-objects, an entry `id` that is not a string, `appliedId`
  or `deploymentMode` present but not a string.
- `<csu-ai config dir>/claude_desktop_state.json` records the `appliedId`
  before `on`, and per file whether it existed, its backup and the SHA-256 of
  what we wrote. `off` puts a file back byte for byte from that backup when it
  still holds exactly what we wrote and the original was not in 3p mode
  (meta: had no entry of ours; profile: did not exist). Otherwise `off`
  patches only the keys above.

`mode` in status, from `Claude/claude_desktop_config.json` (the file
Desktop reads at launch):
- `deploymentMode` missing or `"1p"`: `pro`.
- `"3p"` and `_meta.json` `appliedId` is our id: `gateway`.
- `"3p"` and anything else applied (another profile, or a CSU profile
  imported by hand under a random id): `other`.
- A file unreadable or in an unknown shape: `unknown`.
`our_profile_applied` is true when `appliedId` is our id, whatever the mode.
`running` is null where the check could not run.
